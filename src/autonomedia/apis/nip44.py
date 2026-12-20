"""NIP-44 version 2: the encryption NIP-46 remote signing uses (M28S2).

secp256k1 ECDH (the unhashed x coordinate) and HKDF give a conversation key
per pair of keys; each message gets a random 32-byte nonce, from which HKDF
derives a ChaCha20 key, a ChaCha20 nonce and an HMAC key. The plaintext is
length-prefixed and padded, encrypted with ChaCha20 (counter 0), and
authenticated with HMAC-SHA256 over the nonce and the ciphertext. The payload
is base64 of ``0x02 || nonce || ciphertext || mac``.

Checked against the reference vectors (``tests/fixtures/nip44``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from coincurve import PublicKey
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

VERSION = 2
SALT = b"nip44-v2"
MIN_PLAINTEXT = 1
MAX_PLAINTEXT = 65535  # NIP-46 messages are small; longer needs the 6-byte prefix
MIN_PAYLOAD_CHARS = 132
MIN_PAYLOAD_BYTES = 99
#: Reject before base64-decoding anything larger (NIP-44 asks for an early cap).
MAX_PAYLOAD_CHARS = 180_000


class Nip44Error(ValueError):
    """A payload that is malformed, unsupported or fails authentication."""


def conversation_key(private_key: bytes, public_key_x: bytes) -> bytes:
    """HKDF-extract(salt "nip44-v2", ECDH x coordinate); symmetric per pair."""
    if len(private_key) != 32 or len(public_key_x) != 32:
        raise Nip44Error("keys must be 32 bytes")
    point = PublicKey(b"\x02" + public_key_x).multiply(private_key)
    shared_x = point.format(compressed=True)[1:]
    return hmac.new(SALT, shared_x, hashlib.sha256).digest()


def message_keys(conv_key: bytes, nonce: bytes) -> tuple[bytes, bytes, bytes]:
    """(chacha key, chacha nonce, hmac key) for one message."""
    if len(conv_key) != 32 or len(nonce) != 32:
        raise Nip44Error("conversation key and nonce must be 32 bytes")
    keys = HKDFExpand(algorithm=hashes.SHA256(), length=76, info=nonce).derive(conv_key)
    return keys[0:32], keys[32:44], keys[44:76]


def calc_padded_len(length: int) -> int:
    """The padded size of a plaintext of ``length`` bytes (without the prefix)."""
    if length <= 32:
        return 32
    next_power = 1 << ((length - 1).bit_length())
    chunk = 32 if next_power <= 256 else next_power // 8
    return chunk * ((length - 1) // chunk + 1)


def _pad(plaintext: str) -> bytes:
    raw = plaintext.encode("utf-8")
    if not MIN_PLAINTEXT <= len(raw) <= MAX_PLAINTEXT:
        raise Nip44Error(f"plaintext must be {MIN_PLAINTEXT} to {MAX_PLAINTEXT} bytes")
    padding = calc_padded_len(len(raw)) - len(raw)
    return len(raw).to_bytes(2, "big") + raw + b"\x00" * padding


def _unpad(padded: bytes) -> str:
    length = int.from_bytes(padded[:2], "big")
    body = padded[2 : 2 + length]
    if (
        length < MIN_PLAINTEXT
        or len(body) != length
        or len(padded) != 2 + calc_padded_len(length)
    ):
        raise Nip44Error("invalid padding")
    return body.decode("utf-8")


def _chacha(key: bytes, nonce: bytes, data: bytes) -> bytes:
    counter = (0).to_bytes(4, "little")
    cipher = Cipher(algorithms.ChaCha20(key, counter + nonce), mode=None)
    return cipher.encryptor().update(data)


def encrypt(plaintext: str, conv_key: bytes, nonce: bytes | None = None) -> str:
    """Encrypt ``plaintext``; ``nonce`` only for tests (default: 32 random bytes)."""
    nonce = os.urandom(32) if nonce is None else nonce
    chacha_key, chacha_nonce, hmac_key = message_keys(conv_key, nonce)
    ciphertext = _chacha(chacha_key, chacha_nonce, _pad(plaintext))
    mac = hmac.new(hmac_key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.b64encode(bytes([VERSION]) + nonce + ciphertext + mac).decode()


def decrypt(payload: str, conv_key: bytes) -> str:
    """Authenticate and decrypt ``payload``; ``Nip44Error`` on any failure."""
    if not payload or payload.startswith("#"):
        raise Nip44Error("unsupported encryption version")
    if not MIN_PAYLOAD_CHARS <= len(payload) <= MAX_PAYLOAD_CHARS:
        raise Nip44Error("invalid payload size")
    try:
        raw = base64.b64decode(payload, validate=True)
    except ValueError:
        raise Nip44Error("invalid base64") from None
    if len(raw) < MIN_PAYLOAD_BYTES:
        raise Nip44Error("invalid data size")
    if raw[0] != VERSION:
        raise Nip44Error(f"unknown encryption version {raw[0]}")
    nonce, ciphertext, mac = raw[1:33], raw[33:-32], raw[-32:]
    chacha_key, chacha_nonce, hmac_key = message_keys(conv_key, nonce)
    expected = hmac.new(hmac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, mac):
        raise Nip44Error("invalid MAC")
    return _unpad(_chacha(chacha_key, chacha_nonce, ciphertext))
