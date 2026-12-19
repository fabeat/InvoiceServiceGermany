import re
from hashlib import sha256
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from nacl.exceptions import CryptoError
from nacl.secret import Aead
from nacl.utils import random

from invoices.archive.local import ArchiveError, _require_bytes, _require_uuid

_MAGIC = b"ISGE"
_VERSION = b"\x01"
_KEY_ID = re.compile(r"[a-zA-Z0-9_-]{1,32}", re.ASCII)
_SALT = b"invoice-service-germany/archive/envelope/v1"
_WRAPPED_KEY_SIZE = Aead.NONCE_SIZE + Aead.KEY_SIZE + Aead.MACBYTES
_MIN_PAYLOAD_SIZE = Aead.NONCE_SIZE + Aead.MACBYTES
_FAILURE_MESSAGE = "Archive encryption operation failed"


def _failure() -> ArchiveError:
    return ArchiveError(_FAILURE_MESSAGE)


class Envelope:
    def __init__(self, active_key: str, keys: dict[str, bytes], target: str) -> None:
        if (
            not isinstance(active_key, str)
            or not isinstance(keys, dict)
            or active_key not in keys
            or not isinstance(target, str)
            or not target
            or any(
                not isinstance(key_id, str)
                or not _KEY_ID.fullmatch(key_id)
                or not isinstance(key, bytes)
                or len(key) != Aead.KEY_SIZE
                for key_id, key in keys.items()
            )
        ):
            raise _failure()
        try:
            self._target = target.encode("utf-8")
            len(self._target).to_bytes(4, "big")
        except UnicodeError, OverflowError:
            raise _failure() from None
        self._active_key = active_key
        self._keys = keys.copy()

    def _context(self, header: bytes, issuer_id: UUID, invoice_id: UUID) -> bytes:
        issuer_id = _require_uuid(issuer_id, _FAILURE_MESSAGE)
        invoice_id = _require_uuid(invoice_id, _FAILURE_MESSAGE)
        return (
            header
            + len(self._target).to_bytes(4, "big")
            + self._target
            + issuer_id.bytes
            + invoice_id.bytes
        )

    def _issuer_key(self, key_id: str, issuer_id: UUID) -> bytes:
        return HKDF(
            algorithm=hashes.SHA256(),
            length=Aead.KEY_SIZE,
            salt=_SALT,
            info=b"issuer-kek\0" + issuer_id.bytes,
        ).derive(self._keys[key_id])

    def key_checks(self, issuer_id: UUID) -> dict[str, str]:
        return {
            key_id: sha256(self._issuer_key(key_id, issuer_id)).hexdigest() for key_id in self._keys
        }

    def encrypt(self, issuer_id: UUID, invoice_id: UUID, pdf: bytes) -> bytes:
        """Encrypt the original with a fresh data key and wrap that key for the issuer."""
        pdf = _require_bytes(pdf, _FAILURE_MESSAGE)
        try:
            key_id = self._active_key.encode("ascii")
            header = _MAGIC + _VERSION + bytes([len(key_id)]) + key_id
            context = self._context(header, issuer_id, invoice_id)
            data_key = random(Aead.KEY_SIZE)
            wrapped = Aead(self._issuer_key(self._active_key, issuer_id)).encrypt(
                data_key, b"wrap\0" + context
            )
            payload = Aead(data_key).encrypt(pdf, b"payload\0" + context)
            return header + bytes(wrapped) + bytes(payload)
        except CryptoError, KeyError, TypeError, ValueError:
            raise _failure() from None

    def decrypt(self, issuer_id: UUID, invoice_id: UUID, blob: bytes) -> bytes:
        """Authenticate the entire envelope and recover the original bytes."""
        if not isinstance(blob, bytes) or len(blob) < len(_MAGIC) + 2:
            raise _failure()
        try:
            if blob[:4] != _MAGIC or blob[4:5] != _VERSION:
                raise _failure()
            key_size = blob[5]
            header_size = 6 + key_size
            if (
                not 1 <= key_size <= 32
                or len(blob) < header_size + _WRAPPED_KEY_SIZE + _MIN_PAYLOAD_SIZE
            ):
                raise _failure()
            key_id = blob[6:header_size].decode("ascii")
            if not _KEY_ID.fullmatch(key_id) or key_id not in self._keys:
                raise _failure()
            context = self._context(blob[:header_size], issuer_id, invoice_id)
            wrapped = blob[header_size : header_size + _WRAPPED_KEY_SIZE]
            data_key = Aead(self._issuer_key(key_id, issuer_id)).decrypt(
                wrapped, b"wrap\0" + context
            )
            return Aead(data_key).decrypt(
                blob[header_size + _WRAPPED_KEY_SIZE :], b"payload\0" + context
            )
        except CryptoError, KeyError, TypeError, ValueError:
            raise _failure() from None
