"""Small values the server must be able to read back, but nobody else.

WHY NOT JUST HASH IT
====================
A hash is right for a secret the server only ever has to CHECK -- a
password, the delivery PIN at the moment the marketer types it. It is
wrong for a secret somebody has to be shown again: the customer who lost
the WhatsApp message needs the same PIN resent, and reissuing a new one
silently kills the code already sitting in their phone.

So the delivery code is kept twice: a hash, which is what the delivery
screen checks against, and a sealed copy, which the admin or the sales
person who created the order can be shown. The hash is still the thing
that authorises; the sealed copy only exists so the code can be resent.

WHY NOT JUST A PLAIN COLUMN
===========================
Because then a copy of the database is a list of every delivery code in
the company, and the whole chain of custody rests on those codes being
known only to the customer.

THE KEY
=======
Derived from SECRET_KEY, which already protects the session tokens. If
SECRET_KEY is missing or is the development placeholder, sealing REFUSES
rather than falling back to plaintext: a silent downgrade to storing
secrets in the clear is exactly the kind of thing nobody notices until it
matters.
"""
from __future__ import annotations

import base64
import os
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Values that mean "nobody has configured this yet".
_PLACEHOLDERS = {
    "", "change-me", "changeme", "secret", "your-secret-key",
    "test-secret-key-for-local-harness-only",
}


class NotConfigured(RuntimeError):
    """No usable SECRET_KEY, so nothing may be sealed."""


def _key(purpose: str) -> bytes:
    secret = (os.getenv("SECRET_KEY") or "").strip()
    if secret.lower() in _PLACEHOLDERS or len(secret) < 16:
        raise NotConfigured(
            "SECRET_KEY is not set to a real value, so sealed storage is "
            "unavailable.")
    # A separate key per purpose, so a flaw in one use cannot be replayed
    # against another.
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=f"astroaxis.sealed.{purpose}".encode()
                ).derive(secret.encode())


def available() -> bool:
    try:
        _key("probe")
        return True
    except NotConfigured:
        return False


def seal(value: str, *, purpose: str) -> str:
    """Encrypt a short string. Returns base64 text, safe for a TEXT column."""
    if value is None:
        raise ValueError("nothing to seal")
    nonce = os.urandom(12)
    ct = AESGCM(_key(purpose)).encrypt(nonce, value.encode(),
                                       purpose.encode())
    return base64.b64encode(nonce + ct).decode()


def unseal(blob: Optional[str], *, purpose: str) -> Optional[str]:
    """Decrypt what seal() produced. None if there is nothing stored.

    A blob that will not open returns None rather than raising: an old row
    sealed under a key that has since changed is a value that cannot be
    shown, not a reason to fail the screen around it.
    """
    if not blob:
        return None
    try:
        raw = base64.b64decode(blob)
        return AESGCM(_key(purpose)).decrypt(
            raw[:12], raw[12:], purpose.encode()).decode()
    except Exception:
        return None
