"""Tests for F3 portable password-encrypted backup keys and DPAPI helpers."""

import pytest

from core.secret import (
    decrypt_with_password, encrypt, decrypt,
    encrypt_with_password, is_password_encrypted,
)


class TestPasswordEncryption:
    def test_roundtrip(self):
        token = encrypt_with_password("sk-secret-value", "correct horse battery")
        assert token.startswith("pbgcm1:")
        assert is_password_encrypted(token)
        assert "sk-secret-value" not in token
        assert decrypt_with_password(token, "correct horse battery") == "sk-secret-value"

    def test_wrong_password_returns_none(self):
        token = encrypt_with_password("sk-secret-value", "right-password")
        assert decrypt_with_password(token, "wrong-password") is None
        assert decrypt_with_password(token, "") is None

    def test_tampered_or_malformed_returns_none(self):
        assert decrypt_with_password("not-a-token", "pw") is None
        assert decrypt_with_password("pbgcm1:ABC", "pw") is None
        token = encrypt_with_password("data", "pw")
        tampered = token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB")
        assert decrypt_with_password(tampered, "pw") is None

    def test_empty_plain_or_password(self):
        assert encrypt_with_password("", "pw") == ""
        with pytest.raises(ValueError):
            encrypt_with_password("data", "")

    def test_random_nonce_produces_different_tokens(self):
        a = encrypt_with_password("same", "pw")
        b = encrypt_with_password("same", "pw")
        assert a != b
        assert decrypt_with_password(a, "pw") == decrypt_with_password(b, "pw") == "same"


class TestDPAPI:
    def test_dpapi_roundtrip(self):
        enc = encrypt("sk-dpapi-secret")
        assert enc and enc != "sk-dpapi-secret"
        assert decrypt(enc) == "sk-dpapi-secret"

    def test_dpapi_empty_and_invalid(self):
        assert encrypt("") == ""
        assert decrypt("") is None
        assert decrypt("invalid-base64!") is None
