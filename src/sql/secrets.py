"""Fernet encryption helpers for saved database connection passwords."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from src.core.config import settings


class SecretKeyError(RuntimeError):
    """Raised when DB_SECRET_KEY is missing, invalid, or cannot decrypt a secret."""


def _get_fernet() -> Fernet:
    key = (settings.db_secret_key or "").strip()
    if not key:
        raise SecretKeyError(
            "DB_SECRET_KEY is not configured. Set a Fernet key in .env to save "
            "or use saved database connections."
        )
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise SecretKeyError("DB_SECRET_KEY is not a valid Fernet key.") from exc


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a password string with Fernet. Empty string stays empty."""
    if not plaintext:
        return ""
    fernet = _get_fernet()
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a Fernet-encrypted password string. Empty string stays empty."""
    if not ciphertext:
        return ""
    fernet = _get_fernet()
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretKeyError(
            "Stored database password could not be decrypted with the current DB_SECRET_KEY."
        ) from exc
