"""Adversarial checks on token handling and password hashing."""

import pytest
from fastapi import HTTPException

from backend.core.security import decode_token, hash_password, verify_password


class TestTier5SecurityAdversarialPenetration:
    """Tier 5: JWT forgery, payload manipulation, and role tampering."""

    def test_jwt_none_algorithm_rejected(self):
        """Token with alg=none or unsigned payload is rejected."""
        tampered_token = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJhZG1pbiJ9."
        with pytest.raises(HTTPException):
            decode_token(tampered_token)

    def test_bcrypt_long_password_safety(self):
        """Long passwords (> 72 characters) are safely truncated and verified without crash."""
        long_pass = "A" * 150 + "SecretPassword123!"
        hashed = hash_password(long_pass)
        assert verify_password(long_pass, hashed) is True
        assert verify_password("WrongPassword", hashed) is False
