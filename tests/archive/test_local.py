"""Tests for private, create-only local invoice storage."""

import hashlib
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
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
        archive.store("../issuer", invoice, PDF)  # type: ignore[arg-type]
    with pytest.raises(ArchiveError):
        archive.store(issuer, "../invoice", PDF)  # type: ignore[arg-type]
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, "bad")  # type: ignore[arg-type]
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
        archive.inventory("../issuer")  # type: ignore[arg-type]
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

    def pause_after_link(*args: object, **kwargs: object) -> None:
        link(*args, **kwargs)  # type: ignore[arg-type]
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
