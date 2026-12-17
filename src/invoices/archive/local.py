import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class ArchiveError(Exception):
    pass


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _check_private(fd: int, *, directory: bool) -> None:
    info = os.fstat(fd)
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not correct_type or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ArchiveError("Archive storage must be private and owned by the service user")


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
def _issuer_directory(root: Path, issuer_id: UUID, *, create: bool) -> Iterator[int]:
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
        child = _open_child(fd, issuer_id.hex, create=create)
        os.close(fd)
        fd = child
        _check_private(fd, directory=True)
        yield fd
    finally:
        os.close(fd)


def _filename(invoice_id: UUID) -> str:
    if not isinstance(invoice_id, UUID):
        raise ArchiveError("Invalid invoice identifier")
    return f"{invoice_id.hex}.pdf"


def _read_file(directory: int, name: str) -> bytes:
    fd = os.open(name, _FILE_FLAGS, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        _check_private(source.fileno(), directory=False)
        return source.read()


class LocalArchive:
    def __init__(self, root: Path) -> None:
        self.root = root

    def store(self, issuer_id: UUID, invoice_id: UUID, pdf: bytes) -> str:
        """Create an original or verify an identical previous write."""
        if not isinstance(pdf, bytes):
            raise ArchiveError("Invalid archive content")
        name = _filename(invoice_id)
        expected = _digest(pdf)
        try:
            with _issuer_directory(self.root, issuer_id, create=True) as directory:
                temporary = f".{invoice_id.hex}.{uuid4().hex}.tmp"
                fd = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    mode=0o600,
                    dir_fd=directory,
                )
                try:
                    with os.fdopen(fd, "wb") as target:
                        target.write(pdf)
                        target.flush()
                        os.fchmod(target.fileno(), 0o400)
                        os.fsync(target.fileno())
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
                    stored = _read_file(directory, name)
                    if stored != pdf or _digest(stored) != expected:
                        raise ArchiveError("An existing original has different content")
                    os.fsync(directory)
                finally:
                    os.unlink(temporary, dir_fd=directory)
                    os.fsync(directory)
        except (OSError, ValueError, TypeError) as exc:
            raise ArchiveError("Could not store the original securely") from exc
        return expected

    def read(self, issuer_id: UUID, invoice_id: UUID, expected_hash: str) -> bytes:
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise ArchiveError("Invalid archive checksum")
        name = _filename(invoice_id)
        try:
            with _issuer_directory(self.root, issuer_id, create=False) as directory:
                content = _read_file(directory, name)
                if _digest(content) != expected_hash:
                    raise ArchiveError("Archive checksum does not match")
                return content
        except (OSError, ValueError, TypeError) as exc:
            raise ArchiveError("Could not read the original securely") from exc
