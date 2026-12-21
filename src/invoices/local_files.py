"""Confine CLI file access to an operator-selected directory."""

import os
import secrets
import stat
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO


def _root() -> Path | None:
    configured = os.environ.get("INVOICE_FILE_ROOT")
    if configured is None:
        return None
    root = Path(configured)
    if not root.is_absolute() or ".." in root.parts:
        raise PermissionError("The file root must be absolute without parent traversal")
    return root


@contextmanager
def _parent(path: Path) -> Generator[tuple[int, str]]:
    root = _root()
    base = root if root is not None else Path.cwd()
    if ".." in path.parts:
        raise PermissionError("Parent traversal is forbidden")
    if path.is_absolute():
        try:
            path = path.relative_to(base)
        except ValueError:
            raise PermissionError("The path is outside the file root") from None
    if not path.parts or path.name in ("", ".", ".."):
        raise PermissionError("A file name is required")

    # Pin every component, including the configured root's ancestors, without following links.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/" if root is not None else ".", flags)
    try:
        root_parts = root.parts[1:] if root is not None else ()
        for component in (*root_parts, *path.parts[:-1]):
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory, path.name
    finally:
        os.close(directory)


def open_input(path: Path) -> BinaryIO:
    with _parent(path) as (directory, name):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(descriptor)
        # A hard link can expose a file outside the permitted directory.
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PermissionError("The input must be a regular, unlinked file")
    except BaseException:
        os.close(descriptor)
        raise
    return os.fdopen(descriptor, "rb")


def read_input(path: Path) -> bytes:
    with open_input(path) as stream:
        return stream.read()


@contextmanager
def new_output(path: Path) -> Generator[BinaryIO]:
    with _parent(path) as (directory, name):
        staging = ".invoice-" + secrets.token_hex(24)
        os.mkdir(staging, 0o700, dir_fd=directory)
        created = os.stat(staging, dir_fd=directory, follow_symlinks=False)
        try:
            private = os.open(
                staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            try:
                info = os.fstat(private)
                if (
                    (info.st_dev, info.st_ino) != (created.st_dev, created.st_ino)
                    or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077
                ):
                    raise PermissionError("The staging directory must be private")
                descriptor = os.open(
                    "data",
                    os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=private,
                )
                try:
                    with os.fdopen(descriptor, "w+b") as stream:
                        yield stream
                        stream.flush()
                        # The private directory protects the source name on shared filesystems.
                        os.link(
                            "data",
                            name,
                            src_dir_fd=private,
                            dst_dir_fd=directory,
                            follow_symlinks=False,
                        )
                finally:
                    os.unlink("data", dir_fd=private)
            finally:
                os.close(private)
        finally:
            try:
                current = os.stat(staging, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                if stat.S_ISDIR(current.st_mode) and (current.st_dev, current.st_ino) == (
                    created.st_dev,
                    created.st_ino,
                ):
                    os.rmdir(staging, dir_fd=directory)
