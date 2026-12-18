from base64 import b64encode
from hashlib import sha256


def content_digest(body: bytes) -> str:
    return f"sha-256=:{b64encode(sha256(body).digest()).decode('ascii')}:"
