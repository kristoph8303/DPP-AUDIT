"""Operator authentication helpers for the hosted app."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

security = HTTPBasic(auto_error=False)


def hash_password(password: str, salt: str | None = None) -> str:
    """Create a scrypt hash suitable for OPERATOR_PASSWORD_HASH."""
    actual_salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=actual_salt.encode("utf-8"),
        n=2**14,
        r=8,
        p=1,
    ).hex()
    return f"scrypt${actual_salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    _, salt, expected_hex = parts
    try:
        candidate = hash_password(password, salt).split("$", 2)[2]
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected_hex)


def require_operator(
    credentials: HTTPBasicCredentials | None = Depends(security),
) -> str:
    expected_user = os.getenv("OPERATOR_USERNAME", "").strip()
    stored_hash = os.getenv("OPERATOR_PASSWORD_HASH", "").strip()
    if not expected_user or not stored_hash:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator authentication is not configured.",
        )
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": 'Basic realm="Backed Claims Operator"'},
        )
    user_ok = hmac.compare_digest(credentials.username, expected_user)
    pass_ok = verify_password(credentials.password, stored_hash)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operator credentials.",
            headers={"WWW-Authenticate": 'Basic realm="Backed Claims Operator"'},
        )
    return credentials.username
