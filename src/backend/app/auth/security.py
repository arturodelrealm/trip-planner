import hashlib
import secrets
from functools import cache

from pwdlib import PasswordHash

_password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hasher.verify(password, password_hash)


@cache
def dummy_password_hash() -> str:
    """Verified against when the username does not exist, so a login for an unknown
    user costs the same time as one with a wrong password."""
    return hash_password(secrets.token_urlsafe(16))


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    # Tokens are long random values, so a fast hash is enough; a slow password hash
    # would only add latency to every authenticated request.
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_username(username: str) -> str:
    return username.strip().lower()
