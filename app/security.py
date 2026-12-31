"""Khóa quản trị, mã website và mã hóa API key của LLM."""
import base64
import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_VERSION = "v1"


def new_admin_key() -> str:
    return "adm_" + secrets.token_urlsafe(32)


def new_site_key() -> str:
    return "site_" + secrets.token_urlsafe(18)


def hash_key(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def _master() -> AESGCM:
    return AESGCM(base64.b64decode(os.environ["MASTER_KEY"]))


def encrypt(secret: str, site_id) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + _master().encrypt(nonce, secret.encode(), str(site_id).encode())


def decrypt(blob: bytes, site_id) -> str:
    blob = bytes(blob)
    return _master().decrypt(blob[:12], blob[12:], str(site_id).encode()).decode()


def hash_ip(ip: str) -> str:
    return hmac.new(os.environ["IP_HASH_SECRET"].encode(), ip.encode(), hashlib.sha256).hexdigest()[:24]
