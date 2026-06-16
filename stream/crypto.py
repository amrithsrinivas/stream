import os
from functools import lru_cache

from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()

_KEY = os.environ.get("STREAM_ENCRYPTION_KEY")
if not _KEY:
    raise RuntimeError("STREAM_ENCRYPTION_KEY must be set in .env")


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    return Fernet(_KEY.encode())


def encrypt(plaintext: str) -> str:
    """Encrypt a plaintext string and return a base64-encoded token."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    """Decrypt a base64-encoded Fernet token back to the plaintext string."""
    return _fernet().decrypt(token.encode()).decode()
