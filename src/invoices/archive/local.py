import fcntl
import hashlib
import os
import re
import stat
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_ORIGINAL_NAME = re.compile(r"([0-9a-f]{32})\.pdf")


class ArchiveError(Exception):
    pass


class _IssuerMissing(FileNotFoundError):
    pass


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _require_uuid(value: object, message: str) -> UUID:
    if not isinstance(value, UUID):
        raise ArchiveError(message)
    return value


def _require_bytes(value: object, message: str) -> bytes:
    if not isinstance(value, bytes):
        raise ArchiveError(message)
    return value


def _check_private(fd: int, *, directory: bool, links: int = 1) -> None:
    info = os.fstat(fd)
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not correct_type or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ArchiveError("Archive storage must be private and owned by the service user")
    if not directory and (stat.S_IMODE(info.st_mode) != 0o400 or info.st_nlink != links):
        raise ArchiveError("Original must be read-only and have a single link")


def _open_child(parent: int, name: str, *, create: bool) -> int:
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
        else:
            os.fsync(parent)
    return os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)


@contextmanager
def _issuer_directory(root: Path, issuer_id: UUID, *, create: bool) -> Generator[int]:
    if not isinstance(issuer_id, UUID) or ".." in root.parts:
        raise ArchiveError("Invalid archive path")
    path = root.absolute()
    fd = os.open(path.anchor, _DIRECTORY_FLAGS)
    try:
        # Directory descriptors keep every operation anchored even if a path is replaced.
        for part in path.parts[1:]:
            child = _open_child(fd, part, create=create)
            os.close(fd)
            fd = child
        _check_private(fd, directory=True)
        try:
            child = _open_child(fd, issuer_id.hex, create=create)
        except FileNotFoundError as exc:
            if not create:
                raise _IssuerMissing from exc
            raise
        os.close(fd)
        fd = child
        _check_private(fd, directory=True)
        yield fd
    finally:
        os.close(fd)


def _filename(invoice_id: UUID) -> str:
    invoice_id = _require_uuid(invoice_id, "Invalid invoice identifier")
    return f"{invoice_id.hex}.pdf"


def _read_file(directory: int, name: str) -> bytes:
    fd = os.open(name, _FILE_FLAGS, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        _check_private(source.fileno(), directory=False)
        content = source.read()
        _check_private(source.fileno(), directory=False)
        return content


def _same_file(directory: int, name: str, info: os.stat_result) -> bool:
    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    return (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino)


def _temporary_pattern(invoice_id: UUID) -> re.Pattern[str]:
    return re.compile(rf"\.{invoice_id.hex}\.[0-9a-f]{{32}}\.tmp")


def _remove_temporary(directory: int, name: str, info: os.stat_result) -> None:
    if not _same_file(directory, name, info):
        raise ArchiveError("Temporary original has changed")
    os.unlink(name, dir_fd=directory)
    os.fsync(directory)


def _create_temporary(
    directory: int, invoice_id: UUID, pdf: bytes
) -> tuple[str, os.stat_result, int]:
    name = f".{invoice_id.hex}.{uuid4().hex}.tmp"
    fd = os.open(
        name,
        os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        mode=0o600,
        dir_fd=directory,
    )
    info = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb", closefd=False) as target:
            target.write(pdf)
            target.flush()
            os.fchmod(fd, 0o400)
            os.fsync(fd)
    except BaseException:
        try:
            _remove_temporary(directory, name, info)
        finally:
            os.close(fd)
        raise
    return name, info, fd


def _recoverable_temporary(
    directory: int, invoice_id: UUID, pdf: bytes
) -> tuple[str, os.stat_result, int] | None:
    """Find a unique, complete temporary file left before publication."""
    pattern = _temporary_pattern(invoice_id)
    name = None
    with os.scandir(directory) as entries:
        for entry in entries:
            if pattern.fullmatch(entry.name):
                # Even an incomplete second candidate makes recovery ambiguous.
                if name is not None:
                    return None
                name = entry.name
    if name is None:
        return None
    keep_open = False
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=directory)
    except OSError:
        return None
    try:
        try:
            _check_private(fd, directory=False)
            info = os.fstat(fd)
            if info.st_size != len(pdf):
                return None
            with os.fdopen(fd, "rb", closefd=False) as source:
                if source.read(len(pdf) + 1) != pdf:
                    return None
            _check_private(fd, directory=False)
            if not _same_file(directory, name, info):
                return None
        except OSError, ArchiveError:
            # Leave unrecognized or unsafe entries untouched for the inventory.
            return None
        # A previous process may have stopped before its file sync completed.
        os.fsync(fd)
        keep_open = True
        return name, info, fd
    finally:
        if not keep_open:
            os.close(fd)


def _verify_temporary(fd: int, info: os.stat_result, pdf: bytes, *, links: int) -> None:
    _check_private(fd, directory=False, links=links)
    current = os.fstat(fd)
    if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
        raise ArchiveError("Temporary original has changed")
    if current.st_size != len(pdf):
        raise ArchiveError("Temporary original has changed")
    with os.fdopen(fd, "rb", closefd=False) as source:
        source.seek(0)
        if source.read(len(pdf) + 1) != pdf:
            raise ArchiveError("Temporary original has changed")
    _check_private(fd, directory=False, links=links)


def _existing_original(directory: int, invoice_id: UUID, pdf: bytes) -> bool:
    """Verify an existing original and recover an interrupted publication if safe."""
    name = _filename(invoice_id)
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=directory)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        # A crash between link and unlink leaves precisely the original and its temporary name.
        links = 2 if info.st_nlink == 2 else 1
        _check_private(source.fileno(), directory=False, links=links)
        temporary = None
        if links == 2:
            pattern = _temporary_pattern(invoice_id)
            for entry in os.listdir(directory):
                if not pattern.fullmatch(entry):
                    continue
                candidate = os.stat(entry, dir_fd=directory, follow_symlinks=False)
                if (candidate.st_dev, candidate.st_ino) == (info.st_dev, info.st_ino):
                    temporary = entry
                    break
            if temporary is None:
                raise ArchiveError("Original has an unexpected additional link")
        if source.read() != pdf:
            raise ArchiveError("An existing original has different content")
        _check_private(source.fileno(), directory=False, links=links)
        if temporary is not None:
            _remove_temporary(directory, temporary, info)
            _check_private(source.fileno(), directory=False)
    return True


class LocalArchive:
    def __init__(self, root: Path) -> None:
        self.root = root

    def store(self, issuer_id: UUID, invoice_id: UUID, pdf: bytes) -> str:
        """Create an original or verify an identical previous write."""
        pdf = _require_bytes(pdf, "Invalid archive content")
        name = _filename(invoice_id)
        expected = _digest(pdf)
        try:
            with _issuer_directory(self.root, issuer_id, create=True) as directory:
                # The lock also prevents readers from observing the temporary hard link.
                fcntl.flock(directory, fcntl.LOCK_EX)
                if _existing_original(directory, invoice_id, pdf):
                    os.fsync(directory)
                    return expected
                recovered = _recoverable_temporary(directory, invoice_id, pdf)
                temporary, info, pinned = recovered or _create_temporary(directory, invoice_id, pdf)
                try:
                    # Keep the inode alive through cleanup so a replacement cannot reuse it.
                    _verify_temporary(pinned, info, pdf, links=1)
                    if not _same_file(directory, temporary, info):
                        raise ArchiveError("Temporary original has changed")
                    try:
                        os.link(
                            temporary,
                            name,
                            src_dir_fd=directory,
                            dst_dir_fd=directory,
                            follow_symlinks=False,
                        )
                    except FileExistsError:
                        pass
                    else:
                        if not _same_file(directory, name, info) or not _same_file(
                            directory, temporary, info
                        ):
                            raise ArchiveError("Temporary original has changed")
                        if recovered is not None:
                            _verify_temporary(pinned, info, pdf, links=2)
                            _remove_temporary(directory, temporary, info)
                finally:
                    try:
                        if recovered is None:
                            _remove_temporary(directory, temporary, info)
                    finally:
                        os.close(pinned)
                if _read_file(directory, name) != pdf:
                    raise ArchiveError("An existing original has different content")
        except (OSError, ValueError, TypeError) as exc:
            raise ArchiveError("Could not store the original securely") from exc
        return expected

    def read(self, issuer_id: UUID, invoice_id: UUID, expected_hash: str) -> bytes:
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise ArchiveError("Invalid archive checksum")
        name = _filename(invoice_id)
        try:
            with _issuer_directory(self.root, issuer_id, create=False) as directory:
                fcntl.flock(directory, fcntl.LOCK_SH)
                content = _read_file(directory, name)
                if _digest(content) != expected_hash:
                    raise ArchiveError("Archive checksum does not match")
                return content
        except (OSError, ValueError, TypeError) as exc:
            raise ArchiveError("Could not read the original securely") from exc

    def inventory(self, issuer_id: UUID) -> tuple[set[UUID], int]:
        """List canonical original identifiers and count other entries without changing storage."""
        try:
            with _issuer_directory(self.root, issuer_id, create=False) as directory:
                fcntl.flock(directory, fcntl.LOCK_SH)
                identifiers: set[UUID] = set()
                unexpected = 0
                for entry in os.listdir(directory):
                    match = _ORIGINAL_NAME.fullmatch(entry)
                    if match:
                        identifiers.add(UUID(hex=match[1]))
                    else:
                        unexpected += 1
                return identifiers, unexpected
        except _IssuerMissing:
            return set(), 0
        except (OSError, ValueError, TypeError) as exc:
            raise ArchiveError("Could not inspect the archive securely") from exc
