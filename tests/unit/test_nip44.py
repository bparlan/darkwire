"""NIP-44 v2 against the reference vectors (paulmillr/nip44; checksum below)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from autonomedia.apis import nip44

VECTORS_FILE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "nip44" / "nip44.vectors.json"
)
#: The checksum NIP-44 publishes for the vectors file.
VECTORS_SHA256 = "269ed0f69e4c192512cc779e78c555090cebc7c785b609e338a62afc3ce25040"
VECTORS = json.loads(VECTORS_FILE.read_text(encoding="utf-8"))["v2"]


def test_the_vectors_file_is_the_published_one():
    assert hashlib.sha256(VECTORS_FILE.read_bytes()).hexdigest() == VECTORS_SHA256


@pytest.mark.parametrize("case", VECTORS["valid"]["get_conversation_key"])
def test_conversation_key(case):
    key = nip44.conversation_key(
        bytes.fromhex(case["sec1"]), bytes.fromhex(case["pub2"])
    )
    assert key.hex() == case["conversation_key"]


@pytest.mark.parametrize("case", VECTORS["valid"]["get_message_keys"]["keys"])
def test_message_keys(case):
    conv = bytes.fromhex(VECTORS["valid"]["get_message_keys"]["conversation_key"])
    chacha_key, chacha_nonce, hmac_key = nip44.message_keys(
        conv, bytes.fromhex(case["nonce"])
    )
    assert (chacha_key.hex(), chacha_nonce.hex(), hmac_key.hex()) == (
        case["chacha_key"],
        case["chacha_nonce"],
        case["hmac_key"],
    )


@pytest.mark.parametrize(("length", "padded"), VECTORS["valid"]["calc_padded_len"])
def test_calc_padded_len(length, padded):
    assert nip44.calc_padded_len(length) == padded


@pytest.mark.parametrize("case", VECTORS["valid"]["encrypt_decrypt"])
def test_encrypt_matches_the_reference_payload_and_decrypts(case):
    from coincurve import PrivateKey

    sec1 = bytes.fromhex(case["sec1"])
    pub2 = PrivateKey(bytes.fromhex(case["sec2"])).public_key.format()[1:]
    conv = nip44.conversation_key(sec1, pub2)
    assert conv.hex() == case["conversation_key"]

    payload = nip44.encrypt(case["plaintext"], conv, bytes.fromhex(case["nonce"]))

    assert payload == case["payload"]
    assert nip44.decrypt(payload, conv) == case["plaintext"]


@pytest.mark.parametrize("case", VECTORS["invalid"]["decrypt"])
def test_invalid_payloads_are_refused(case):
    with pytest.raises(nip44.Nip44Error):
        nip44.decrypt(case["payload"], bytes.fromhex(case["conversation_key"]))
