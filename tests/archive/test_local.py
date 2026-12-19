"""Tests for private, create-only local invoice storage."""

import hashlib
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from typing import cast
from uuid import UUID, uuid4

import pytest

from invoices.archive import ArchiveError, LocalArchive, local

PDF = b"%PDF-1.7\nSynthetic invoice\n%%EOF"


def checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def archive(tmp_path: Path) -> LocalArchive:
    return LocalArchive(tmp_path.resolve() / "archive")


def original_path(archive: LocalArchive, issuer: UUID, invoice: UUID) -> Path:
    return archive.root / issuer.hex / f"{invoice.hex}.pdf"


def test_original_wird_geprueft_und_ist_privat(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)

    assert receipt == checksum(PDF)
    assert archive.read(issuer, invoice, receipt) == PDF
    assert stat.S_IMODE(archive.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(original.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(original.stat().st_mode) == 0o400
    assert list(original.parent.iterdir()) == [original]


def test_wiederholung_ersetzt_keine_datei(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    inode = original.stat().st_ino

    assert archive.store(issuer, invoice, PDF) == receipt
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, b"different")
    assert original.stat().st_ino == inode
    assert archive.read(issuer, invoice, receipt) == PDF
    assert list(original.parent.iterdir()) == [original]


def test_parallele_gleiche_auftraege_sind_idempotent(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    barrier = Barrier(12)

    def store() -> str:
        barrier.wait()
        return archive.store(issuer, invoice, PDF)

    with ThreadPoolExecutor(max_workers=12) as executor:
        receipts = list(executor.map(lambda _: store(), range(12)))
    assert receipts == [checksum(PDF)] * 12
    original = original_path(archive, issuer, invoice)
    assert list(original.parent.iterdir()) == [original]
    assert archive.read(issuer, invoice, receipts[0]) == PDF


def test_parallele_abweichende_auftraege_ersetzen_sich_nicht(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    barrier = Barrier(2)

    def store(content: bytes) -> str | None:
        barrier.wait()
        try:
            return archive.store(issuer, invoice, content)
        except ArchiveError:
            return None

    contents = [PDF, b"other synthetic invoice"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts = list(executor.map(store, contents))
    assert receipts.count(None) == 1
    winner = next(index for index, receipt in enumerate(receipts) if receipt is not None)
    assert archive.read(issuer, invoice, checksum(contents[winner])) == contents[winner]
    original = original_path(archive, issuer, invoice)
    assert list(original.parent.iterdir()) == [original]


def test_aussteller_sind_getrennt(archive: LocalArchive) -> None:
    first, second, invoice = uuid4(), uuid4(), uuid4()
    receipt = archive.store(first, invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.read(second, invoice, receipt)
    assert not (archive.root / second.hex).exists()
    other = b"other issuer"
    assert archive.store(second, invoice, other) == checksum(other)
    assert archive.read(first, invoice, receipt) == PDF
    with pytest.raises(ArchiveError):
        archive.read(second, invoice, receipt)


def test_manipulation_und_falsche_quittung_werden_erkannt(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    original.chmod(0o600)
    original.write_bytes(b"tampered")
    original.chmod(0o400)

    with pytest.raises(ArchiveError, match="checksum"):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert original.read_bytes() == b"tampered"
    for invalid in ("", "A" * 64, "0" * 63, "../" + "0" * 64):
        with pytest.raises(ArchiveError):
            archive.read(issuer, invoice, invalid)


@pytest.mark.parametrize("level", ["root", "issuer", "file"])
def test_symlinks_werden_abgewiesen(archive: LocalArchive, tmp_path: Path, level: str) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    victim = {"root": archive.root, "issuer": original.parent, "file": original}[level]
    moved = tmp_path.resolve() / "moved"
    victim.rename(moved)
    victim.symlink_to(moved, target_is_directory=level != "file")

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert victim.is_symlink()


@pytest.mark.parametrize("level", ["root", "issuer", "file"])
def test_oeffentliche_rechte_werden_abgewiesen(archive: LocalArchive, level: str) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    target = {"root": archive.root, "issuer": original.parent, "file": original}[level]
    target.chmod(0o755 if level != "file" else 0o644)

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)


def test_fifo_wird_ohne_blockieren_abgewiesen(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    original.unlink()
    os.mkfifo(original, mode=0o600)
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)


def test_aufraeumen_bei_fehlgeschlagener_veroeffentlichung(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()

    def fail_link(*args: object, **kwargs: object) -> None:
        raise OSError("Simulated storage failure")

    monkeypatch.setattr(local.os, "link", fail_link)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert list((archive.root / issuer.hex).iterdir()) == []


def test_aufraeumen_bei_fehlgeschlagenem_synchronisieren(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)

    def fail_fsync(fd: int) -> None:
        raise OSError("Simulated sync failure")

    monkeypatch.setattr(local.os, "fsync", fail_fsync)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert not original_path(archive, issuer, invoice).exists()
    assert not list((archive.root / issuer.hex).glob("*.tmp"))


def test_ungueltige_pfade_und_eingaben(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    with pytest.raises(ArchiveError):
        LocalArchive(archive.root / ".." / "other").store(issuer, invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.store(cast(UUID, "../issuer"), invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.store(issuer, cast(UUID, "../invoice"), PDF)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, cast(bytes, "bad"))
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, checksum(PDF))


@pytest.mark.parametrize("mode", [0o600, 0o500, 0o000, 0o440, 0o644, 0o700])
def test_original_muss_exakt_0400_haben(archive: LocalArchive, mode: int) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    original.chmod(mode)

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert stat.S_IMODE(original.stat().st_mode) == mode


def test_zusaetzliche_hardlinks_werden_abgewiesen(archive: LocalArchive, tmp_path: Path) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    other_link = tmp_path / "additional"
    os.link(original, other_link)

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert other_link.exists()
    assert original.stat().st_nlink == 2


def test_unterbrochene_veroeffentlichung_wird_beim_retry_repariert(
    archive: LocalArchive,
) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    temporary = original.parent / f".{invoice.hex}.{uuid4().hex}.tmp"
    os.link(original, temporary)

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, b"different")
    assert temporary.exists()
    assert archive.inventory(issuer) == ({invoice}, 1)

    assert archive.store(issuer, invoice, PDF) == receipt
    assert not temporary.exists()
    assert original.stat().st_nlink == 1
    assert archive.read(issuer, invoice, receipt) == PDF


def test_fremder_temporaerer_link_wird_nicht_entfernt(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    temporary = original.parent / f".{uuid4().hex}.{uuid4().hex}.tmp"
    os.link(original, temporary)

    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    assert temporary.exists()


def test_drei_links_werden_auch_mit_passendem_temporaeren_namen_abgewiesen(
    archive: LocalArchive,
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    for _ in range(2):
        os.link(original, original.parent / f".{invoice.hex}.{uuid4().hex}.tmp")

    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert original.stat().st_nlink == 3


def test_inventar_zaehlt_nur_kanonische_namen_des_ausstellers(
    archive: LocalArchive,
) -> None:
    issuer, other, invoice, second = uuid4(), uuid4(), uuid4(), uuid4()
    archive.store(issuer, invoice, PDF)
    archive.store(other, uuid4(), PDF)
    directory = archive.root / issuer.hex
    (directory / f"{second.hex}.pdf").symlink_to("missing")
    (directory / f".{invoice.hex}.{uuid4().hex}.tmp").write_bytes(b"partial")
    (directory / "unexpected").mkdir()
    (directory / f"{invoice}.pdf").write_bytes(b"unexpected")
    before = sorted(path.name for path in directory.iterdir())

    assert archive.inventory(issuer) == ({invoice, second}, 3)
    assert sorted(path.name for path in directory.iterdir()) == before
    with pytest.raises(ArchiveError):
        archive.read(issuer, second, checksum(PDF))


def test_fehlender_aussteller_wird_nicht_angelegt(archive: LocalArchive) -> None:
    issuer = uuid4()
    archive.store(uuid4(), uuid4(), PDF)
    assert archive.inventory(issuer) == (set(), 0)
    assert not (archive.root / issuer.hex).exists()


@pytest.mark.parametrize("level", ["root", "issuer"])
def test_inventar_weist_unsichere_verzeichnisse_ab(archive: LocalArchive, level: str) -> None:
    issuer = uuid4()
    archive.store(issuer, uuid4(), PDF)
    target = archive.root if level == "root" else archive.root / issuer.hex
    target.chmod(0o755)
    with pytest.raises(ArchiveError):
        archive.inventory(issuer)


@pytest.mark.parametrize("level", ["root", "issuer"])
def test_inventar_folgt_keinen_symlinks(archive: LocalArchive, tmp_path: Path, level: str) -> None:
    issuer = uuid4()
    archive.store(issuer, uuid4(), PDF)
    target = archive.root if level == "root" else archive.root / issuer.hex
    moved = tmp_path / "moved"
    target.rename(moved)
    target.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ArchiveError):
        archive.inventory(issuer)


def test_inventar_meldet_ungueltige_pfade_und_fehlen_aktiver_wurzel(
    archive: LocalArchive,
) -> None:
    with pytest.raises(ArchiveError):
        archive.inventory(uuid4())
    archive.store(uuid4(), uuid4(), PDF)
    with pytest.raises(ArchiveError):
        archive.inventory(cast(UUID, "../issuer"))
    with pytest.raises(ArchiveError):
        LocalArchive(archive.root / "..").inventory(uuid4())


def test_fehlgeschlagenes_entfernen_wird_durch_retry_aufgeloest(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()

    def fail_unlink(*args: object, **kwargs: object) -> None:
        raise OSError("Simulated interruption after publication")

    with monkeypatch.context() as patch:
        patch.setattr(local.os, "unlink", fail_unlink)
        with pytest.raises(ArchiveError):
            archive.store(issuer, invoice, PDF)

    original = original_path(archive, issuer, invoice)
    assert original.stat().st_nlink == 2
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, checksum(PDF))
    assert archive.store(issuer, invoice, PDF) == checksum(PDF)
    assert original.stat().st_nlink == 1
    assert archive.read(issuer, invoice, checksum(PDF)) == PDF
    assert list(original.parent.iterdir()) == [original]


def test_lesen_wartet_auf_abgeschlossene_veroeffentlichung(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()
    published, resume, reading = Event(), Event(), Event()
    link = os.link

    def pause_after_link(
        src: str, dst: str, *, src_dir_fd: int, dst_dir_fd: int, follow_symlinks: bool
    ) -> None:
        link(
            src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd, follow_symlinks=follow_symlinks
        )
        published.set()
        if not resume.wait(5):
            raise OSError("Publication timed out")

    def read() -> bytes:
        reading.set()
        return archive.read(issuer, invoice, checksum(PDF))

    monkeypatch.setattr(local.os, "link", pause_after_link)
    with ThreadPoolExecutor(max_workers=2) as executor:
        writer = executor.submit(archive.store, issuer, invoice, PDF)
        try:
            assert published.wait(5)
            reader = executor.submit(read)
            assert reading.wait(5)
            with pytest.raises(TimeoutError):
                reader.result(timeout=0.05)
        finally:
            resume.set()
        assert writer.result(timeout=5) == checksum(PDF)
        assert reader.result(timeout=5) == PDF


@pytest.mark.parametrize("zeitpunkt", ["vor_link", "nach_link"])
def test_prozessabbruch_und_parallele_wiederholung(archive: LocalArchive, zeitpunkt: str) -> None:
    issuer, invoice = uuid4(), uuid4()
    script = """
import os
import sys
from pathlib import Path
from uuid import UUID
from invoices.archive import LocalArchive

link = os.link
def interrupt(*args, **kwargs):
    if sys.argv[4] == 'nach_link':
        link(*args, **kwargs)
    os._exit(73)

os.link = interrupt
LocalArchive(Path(sys.argv[1])).store(
    UUID(sys.argv[2]), UUID(sys.argv[3]), b'%PDF-1.7\\nSynthetic invoice\\n%%EOF'
)
"""
    process = subprocess.run(
        [sys.executable, "-c", script, str(archive.root), str(issuer), str(invoice), zeitpunkt],
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert process.returncode == 73, process.stderr.decode()
    directory = archive.root / issuer.hex
    temporaries = list(directory.glob(f".{invoice.hex}.*.tmp"))
    assert len(temporaries) == 1
    temporary = temporaries[0]
    inode = temporary.stat().st_ino
    assert stat.S_IMODE(temporary.stat().st_mode) == 0o400
    assert temporary.stat().st_nlink == (2 if zeitpunkt == "nach_link" else 1)
    before = archive.inventory(issuer)
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, checksum(PDF))
    assert archive.inventory(issuer) == before
    assert temporary.exists()

    barrier = Barrier(8)

    def store() -> str:
        barrier.wait()
        return archive.store(issuer, invoice, PDF)

    with ThreadPoolExecutor(max_workers=8) as executor:
        receipts = list(executor.map(lambda _: store(), range(8)))
    original = original_path(archive, issuer, invoice)
    assert receipts == [checksum(PDF)] * 8
    assert original.stat().st_ino == inode
    assert original.stat().st_nlink == 1
    assert not temporary.exists()
    assert archive.inventory(issuer) == ({invoice}, 0)
    assert archive.read(issuer, invoice, receipts[0]) == PDF


@pytest.mark.parametrize(
    "zustand",
    ["anders", "teilweise", "rechte", "hardlink", "symlink", "verzeichnis", "fifo", "gross"],
)
def test_unsichere_temporaere_datei_bleibt_unveraendert(
    archive: LocalArchive, tmp_path: Path, zustand: str
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)
    directory = archive.root / issuer.hex
    temporary = directory / f".{invoice.hex}.{uuid4().hex}.tmp"
    if zustand == "symlink":
        target = tmp_path / "ziel"
        target.write_bytes(PDF)
        target.chmod(0o400)
        temporary.symlink_to(target)
    elif zustand == "verzeichnis":
        temporary.mkdir()
    elif zustand == "fifo":
        os.mkfifo(temporary, mode=0o400)
    else:
        temporary.write_bytes(
            b"x" if zustand == "teilweise" else b"x" * len(PDF) if zustand == "anders" else PDF
        )
        if zustand == "gross":
            with temporary.open("r+b") as output:
                output.truncate(1024 * 1024 * 1024)
        temporary.chmod(0o600 if zustand == "rechte" else 0o400)
        if zustand == "hardlink":
            os.link(temporary, tmp_path / "zusatz")
    before = temporary.lstat()
    receipt = archive.store(issuer, invoice, PDF)
    after = temporary.lstat()
    assert (after.st_ino, after.st_mode, after.st_nlink, after.st_size) == (
        before.st_ino,
        before.st_mode,
        before.st_nlink,
        before.st_size,
    )
    assert original_path(archive, issuer, invoice).stat().st_ino != before.st_ino
    assert archive.read(issuer, invoice, receipt) == PDF
    assert archive.inventory(issuer)[1] == 1


def test_mehrdeutige_und_fremde_temporaere_dateien_bleiben_erhalten(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)
    directory = archive.root / issuer.hex
    paths = [
        directory / f".{invoice.hex}.{uuid4().hex}.tmp",
        directory / f".{invoice.hex}.{uuid4().hex}.tmp",
        directory / f".{uuid4().hex}.{uuid4().hex}.tmp",
        directory / f".{invoice.hex}.{'A' * 32}.tmp",
    ]
    for path in paths:
        path.write_bytes(PDF)
        path.chmod(0o400)
    inodes = [path.stat().st_ino for path in paths]

    receipt = archive.store(issuer, invoice, PDF)
    assert [path.stat().st_ino for path in paths] == inodes
    assert original_path(archive, issuer, invoice).stat().st_ino not in inodes
    assert archive.read(issuer, invoice, receipt) == PDF
    assert archive.inventory(issuer)[1] == 4


def test_wiederaufnahme_synchronisiert_vor_veroeffentlichung(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)
    temporary = (archive.root / issuer.hex) / f".{invoice.hex}.{uuid4().hex}.tmp"
    temporary.write_bytes(PDF)
    temporary.chmod(0o400)
    inode = temporary.stat().st_ino
    fsync = os.fsync

    def fail_sync(fd: int) -> None:
        if os.fstat(fd).st_ino == inode:
            raise OSError("Simulated sync failure")
        fsync(fd)

    monkeypatch.setattr(local.os, "fsync", fail_sync)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert temporary.stat().st_ino == inode
    assert not original_path(archive, issuer, invoice).exists()


@pytest.mark.parametrize("vorhanden", [False, True])
def test_ersetzte_temporaere_datei_wird_nicht_entfernt(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch, vorhanden: bool
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)
    directory = archive.root / issuer.hex
    if vorhanden:
        temporary = directory / f".{invoice.hex}.{uuid4().hex}.tmp"
        temporary.write_bytes(PDF)
        temporary.chmod(0o400)

    def replace_before_link(source: str, *args: object, **kwargs: object) -> None:
        path = directory / source
        path.unlink()
        path.write_bytes(b"unrelated replacement")
        raise OSError("Simulated replacement")

    monkeypatch.setattr(local.os, "link", replace_before_link)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    remaining = list(directory.glob(f".{invoice.hex}.*.tmp"))
    assert len(remaining) == 1
    assert remaining[0].read_bytes() == b"unrelated replacement"
    assert not original_path(archive, issuer, invoice).exists()
