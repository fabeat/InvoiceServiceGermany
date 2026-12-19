import hashlib
import hmac
import traceback
from typing import cast
from uuid import UUID

import pytest
from nacl.bindings import (
    crypto_aead_xchacha20poly1305_ietf_decrypt,
    crypto_aead_xchacha20poly1305_ietf_encrypt,
)

from invoices.archive.envelope import Envelope
from invoices.archive.local import ArchiveError

ISSUER = UUID("11111111-1111-4111-8111-111111111111")
INVOICE = UUID("22222222-2222-4222-8222-222222222222")
OTHER = UUID("33333333-3333-4333-8333-333333333333")
MASTER = bytes(range(32))
OLD_MASTER = bytes(range(32, 64))
TARGET = "https://storage.example.org/bucket/originals/"
PDF = b"%PDF-1.7\nSynthetic invoice with XML and attachments\x00\xff"


def _reference_kek(master: bytes, issuer: UUID) -> bytes:
    salt = b"invoice-service-germany/archive/envelope/v1"
    extracted = hmac.new(salt, master, hashlib.sha256).digest()
    return hmac.new(extracted, b"issuer-kek\0" + issuer.bytes + b"\x01", hashlib.sha256).digest()


def _reference_context(header: bytes, target: str, issuer: UUID, invoice: UUID) -> bytes:
    encoded = target.encode("utf-8")
    return header + len(encoded).to_bytes(4, "big") + encoded + issuer.bytes + invoice.bytes


def test_unabhaengiges_lesen_und_schreiben() -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    header = b"ISGE\x01\x07current"
    assert blob.startswith(header)
    context = _reference_context(header, TARGET, ISSUER, INVOICE)
    start = len(header)
    wrapped = blob[start : start + 72]
    data_key = crypto_aead_xchacha20poly1305_ietf_decrypt(
        wrapped[24:], b"wrap\0" + context, wrapped[:24], _reference_kek(MASTER, ISSUER)
    )
    payload = blob[start + 72 :]
    assert (
        crypto_aead_xchacha20poly1305_ietf_decrypt(
            payload[24:], b"payload\0" + context, payload[:24], data_key
        )
        == PDF
    )

    # Construct an envelope independently of the production encoder.
    reference_key = b"D" * 32
    wrap_nonce, payload_nonce = b"W" * 24, b"P" * 24
    reference = (
        header
        + wrap_nonce
        + crypto_aead_xchacha20poly1305_ietf_encrypt(
            reference_key, b"wrap\0" + context, wrap_nonce, _reference_kek(MASTER, ISSUER)
        )
        + payload_nonce
        + crypto_aead_xchacha20poly1305_ietf_encrypt(
            PDF, b"payload\0" + context, payload_nonce, reference_key
        )
    )
    assert envelope.decrypt(ISSUER, INVOICE, reference) == PDF


def test_jede_verschluesselung_verwendet_frische_schluessel_und_noncen() -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    first = envelope.encrypt(ISSUER, INVOICE, PDF)
    second = envelope.encrypt(ISSUER, INVOICE, PDF)
    header = b"ISGE\x01\x07current"
    context = _reference_context(header, TARGET, ISSUER, INVOICE)

    def unpack(blob: bytes) -> tuple[bytes, bytes, bytes]:
        wrapped = blob[len(header) : len(header) + 72]
        payload = blob[len(header) + 72 :]
        key = crypto_aead_xchacha20poly1305_ietf_decrypt(
            wrapped[24:], b"wrap\0" + context, wrapped[:24], _reference_kek(MASTER, ISSUER)
        )
        return key, wrapped[:24], payload[:24]

    assert all(a != b for a, b in zip(unpack(first), unpack(second), strict=True))
    assert envelope.decrypt(ISSUER, INVOICE, first) == PDF
    assert envelope.decrypt(ISSUER, INVOICE, second) == PDF


def test_manipulation_jedes_bytes_wird_erkannt() -> None:
    # The alias deliberately has the same master key to test key-ID authentication.
    envelope = Envelope("a", {"a": MASTER, "b": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    for index in range(len(blob)):
        changed = blob[:index] + bytes([blob[index] ^ 3]) + blob[index + 1 :]
        with pytest.raises(ArchiveError, match="Archive encryption operation failed"):
            envelope.decrypt(ISSUER, INVOICE, changed)
    for length in range(len(blob)):
        with pytest.raises(ArchiveError):
            envelope.decrypt(ISSUER, INVOICE, blob[:length])
    with pytest.raises(ArchiveError):
        envelope.decrypt(ISSUER, INVOICE, blob + b"extra")


def test_konto_beleg_und_ziel_sind_gebunden() -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    with pytest.raises(ArchiveError):
        envelope.decrypt(OTHER, INVOICE, blob)
    with pytest.raises(ArchiveError):
        envelope.decrypt(ISSUER, OTHER, blob)
    for target in (TARGET + "other/", "https://other.example.org/bucket/originals/"):
        with pytest.raises(ArchiveError):
            Envelope("current", {"current": MASTER}, target).decrypt(ISSUER, INVOICE, blob)


def test_rotation_und_verlorene_schluessel() -> None:
    old = Envelope("old", {"old": OLD_MASTER}, TARGET).encrypt(ISSUER, INVOICE, PDF)
    rotated = Envelope("current", {"old": OLD_MASTER, "current": MASTER}, TARGET)
    new = rotated.encrypt(ISSUER, INVOICE, PDF)
    assert rotated.decrypt(ISSUER, INVOICE, old) == PDF
    assert rotated.decrypt(ISSUER, INVOICE, new) == PDF
    with pytest.raises(ArchiveError):
        Envelope("current", {"current": MASTER}, TARGET).decrypt(ISSUER, INVOICE, old)
    with pytest.raises(ArchiveError):
        Envelope("old", {"old": MASTER}, TARGET).decrypt(ISSUER, INVOICE, old)


def test_beide_lagen_binden_den_header() -> None:
    envelope = Envelope("a", {"a": MASTER, "b": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    header = b"ISGE\x01\x01a"
    context = _reference_context(header, TARGET, ISSUER, INVOICE)
    wrapped = blob[len(header) : len(header) + 72]
    data_key = crypto_aead_xchacha20poly1305_ietf_decrypt(
        wrapped[24:], b"wrap\0" + context, wrapped[:24], _reference_kek(MASTER, ISSUER)
    )
    other_header = b"ISGE\x01\x01b"
    other_context = _reference_context(other_header, TARGET, ISSUER, INVOICE)
    nonce = b"N" * 24
    rewrapped = nonce + crypto_aead_xchacha20poly1305_ietf_encrypt(
        data_key, b"wrap\0" + other_context, nonce, _reference_kek(MASTER, ISSUER)
    )
    with pytest.raises(ArchiveError):
        envelope.decrypt(ISSUER, INVOICE, other_header + rewrapped + blob[len(header) + 72 :])


@pytest.mark.parametrize(
    ("active", "keys", "target"),
    [
        ("missing", {"current": MASTER}, TARGET),
        ("bad id", {"bad id": MASTER}, TARGET),
        ("ä", {"ä": MASTER}, TARGET),
        ("a", {"a": b"short"}, TARGET),
        ("a", {"a": MASTER}, ""),
        ("a", {"a": MASTER}, "\ud800"),
    ],
)
def test_ungueltige_konfiguration_wird_abgelehnt(
    active: str, keys: dict[str, bytes], target: str
) -> None:
    with pytest.raises(ArchiveError, match="Archive encryption operation failed"):
        Envelope(active, keys, target)


def test_fehler_und_darstellung_enthalten_keine_geheimnisse() -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    assert repr(MASTER) not in repr(envelope)
    assert MASTER.hex() not in repr(envelope)
    try:
        envelope.decrypt(OTHER, INVOICE, envelope.encrypt(ISSUER, INVOICE, PDF))
    except ArchiveError as error:
        rendered = "".join(traceback.format_exception(error))
        assert repr(MASTER) not in rendered
        assert MASTER.hex() not in rendered
        assert PDF.decode("latin1") not in rendered
        assert TARGET not in rendered
        assert str(error) == "Archive encryption operation failed"
    else:
        pytest.fail("Expected archive authentication to fail")


def test_leere_nutzdaten_und_unabhaengige_schluesselliste() -> None:
    keys = {"current": MASTER}
    envelope = Envelope("current", keys, TARGET)
    keys.clear()
    blob = envelope.encrypt(ISSUER, INVOICE, b"")
    assert envelope.decrypt(ISSUER, INVOICE, blob) == b""


def test_ungueltige_eingabetypen_werden_generisch_abgelehnt() -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    with pytest.raises(ArchiveError):
        envelope.encrypt(ISSUER, INVOICE, cast(bytes, None))
    with pytest.raises(ArchiveError):
        envelope.encrypt(cast(UUID, None), INVOICE, PDF)
    with pytest.raises(ArchiveError):
        envelope.decrypt(ISSUER, INVOICE, cast(bytes, None))
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    with pytest.raises(ArchiveError):
        envelope.decrypt(ISSUER, cast(UUID, None), blob)


@pytest.mark.parametrize("ungueltige_kennung", [None, "not-a-uuid", 42])
def test_beide_kennungen_werden_beim_lesen_und_schreiben_geprueft(
    ungueltige_kennung: object,
) -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)
    invalid = cast(UUID, ungueltige_kennung)
    for issuer, invoice in ((invalid, INVOICE), (ISSUER, invalid)):
        with pytest.raises(ArchiveError, match="Archive encryption operation failed"):
            envelope.encrypt(issuer, invoice, PDF)
        with pytest.raises(ArchiveError, match="Archive encryption operation failed"):
            envelope.decrypt(issuer, invoice, blob)


def test_interne_fehler_geben_keine_schluessel_weiter(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope = Envelope("current", {"current": MASTER}, TARGET)
    blob = envelope.encrypt(ISSUER, INVOICE, PDF)

    def broken_key(self: Envelope, key_id: str, issuer_id: UUID) -> bytes:
        raise ValueError(MASTER.hex())

    monkeypatch.setattr(Envelope, "_issuer_key", broken_key)
    for operation in (
        lambda: envelope.encrypt(ISSUER, INVOICE, PDF),
        lambda: envelope.decrypt(ISSUER, INVOICE, blob),
    ):
        with pytest.raises(ArchiveError) as error:
            operation()
        rendered = "".join(traceback.format_exception(error.value))
        assert MASTER.hex() not in rendered
        assert str(error.value) == "Archive encryption operation failed"
