"""
Authenticated encryption for short-lived credentials.

Uses Fernet (AES-128-CBC + HMAC-SHA256). The key is derived from
CREDENTIAL_ENCRYPTION_KEY in settings, which is loaded from .env.
"""

import base64
import hashlib
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_FERNET = None


def _fernet():
    global _FERNET
    if _FERNET is None:
        raw = getattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "")
        if not raw:
            raise ImproperlyConfigured("CREDENTIAL_ENCRYPTION_KEY is not set.")
        key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest())
        _FERNET = Fernet(key)
    return _FERNET


def encrypt(plaintext: str) -> str:
    if plaintext is None or plaintext == "":
        return ""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        # Key rotated or ciphertext corrupted; never echo ciphertext.
        raise ValueError("Cannot decrypt stored credential (invalid token).") from exc


def clear_secret_reference(plaintext: str) -> str:
    """Return a redacted marker for logs; never the value."""
    return "***REDACTED***" if plaintext else ""