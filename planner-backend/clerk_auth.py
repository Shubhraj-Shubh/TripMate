# clerk_auth.py
"""
Verifies Clerk session tokens (RS256 JWTs) so the Python services trust only
identities that Clerk actually signed.

Where the signing keys come from, in order:
  1. CLERK_JWKS_URL                 e.g. https://<your-app>.clerk.accounts.dev/.well-known/jwks.json
  2. CLERK_SECRET_KEY               Clerk Backend API: https://api.clerk.com/v1/jwks
  3. CLERK_PUBLISHABLE_KEY          the Frontend API host is base64-encoded inside the key

Optional:
  CLERK_AUTHORIZED_PARTIES          comma-separated origins allowed in the `azp` claim
  AUTH_DEV_MODE=true                local development only: accept unsigned tokens when
                                    no Clerk key is configured (never set this in production)
"""
import base64
import logging
import os
from dataclasses import dataclass
from typing import Optional

import jwt
from dotenv import load_dotenv
from fastapi import Header, HTTPException

load_dotenv()

log = logging.getLogger("clerk_auth")

CLERK_JWKS_URL = os.getenv("CLERK_JWKS_URL", "").strip()
CLERK_SECRET_KEY = os.getenv("CLERK_SECRET_KEY", "").strip()
CLERK_PUBLISHABLE_KEY = os.getenv("CLERK_PUBLISHABLE_KEY", "").strip()
AUTHORIZED_PARTIES = [p.strip().rstrip("/") for p in os.getenv("CLERK_AUTHORIZED_PARTIES", "").split(",") if p.strip()]
AUTH_DEV_MODE = os.getenv("AUTH_DEV_MODE", "").lower() == "true"


@dataclass
class AuthUser:
    user_id: str      # Clerk user id (the `sub` claim)
    token: str        # raw bearer token, forwarded to SplitMate
    verified: bool    # False only in AUTH_DEV_MODE


def _is_placeholder(value: str) -> bool:
    return not value or "your_" in value or value.endswith("_here")


def _frontend_api_from_publishable_key(key: str) -> Optional[str]:
    try:
        encoded = key.split("_", 2)[2]
        encoded += "=" * (-len(encoded) % 4)
        host = base64.b64decode(encoded).decode().rstrip("$")
        return host or None
    except Exception:
        return None


def _build_jwk_client() -> Optional[jwt.PyJWKClient]:
    if CLERK_JWKS_URL:
        return jwt.PyJWKClient(CLERK_JWKS_URL, cache_keys=True, lifespan=3600)
    if not _is_placeholder(CLERK_SECRET_KEY):
        return jwt.PyJWKClient(
            "https://api.clerk.com/v1/jwks",
            cache_keys=True,
            lifespan=3600,
            headers={"Authorization": f"Bearer {CLERK_SECRET_KEY}"},
        )
    if not _is_placeholder(CLERK_PUBLISHABLE_KEY):
        host = _frontend_api_from_publishable_key(CLERK_PUBLISHABLE_KEY)
        if host:
            return jwt.PyJWKClient(f"https://{host}/.well-known/jwks.json", cache_keys=True, lifespan=3600)
    return None


_jwk_client = _build_jwk_client()
if _jwk_client is None:
    if AUTH_DEV_MODE:
        log.warning("clerk_auth: no Clerk key configured, AUTH_DEV_MODE accepts UNVERIFIED tokens")
    else:
        log.warning("clerk_auth: no Clerk key configured, every authenticated request will be rejected. "
                    "Set CLERK_SECRET_KEY (or CLERK_JWKS_URL).")


def _clean(token_or_header: Optional[str]) -> str:
    token = (token_or_header or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if token.lower() in ("", "null", "undefined"):
        return ""
    return token


def verify_token(token_or_header: Optional[str]) -> AuthUser:
    """Returns the verified user or raises HTTPException(401)."""
    token = _clean(token_or_header)
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")

    if _jwk_client is None:
        if not AUTH_DEV_MODE:
            raise HTTPException(status_code=401, detail="Authentication is not configured on this service")
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError:
            raise HTTPException(status_code=401, detail="Malformed token")
        if not claims.get("sub"):
            raise HTTPException(status_code=401, detail="Token has no subject")
        return AuthUser(user_id=str(claims["sub"]), token=token, verified=False)

    try:
        signing_key = _jwk_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            options={"require": ["exp", "iat", "sub"]},
            leeway=10,
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session token expired")
    except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
        raise HTTPException(status_code=401, detail=f"Invalid session token: {exc}")

    azp = str(claims.get("azp", "")).rstrip("/")
    if AUTHORIZED_PARTIES and azp and azp not in AUTHORIZED_PARTIES:
        raise HTTPException(status_code=401, detail="Token issued for an unknown origin")

    return AuthUser(user_id=str(claims["sub"]), token=token, verified=True)


def require_user(authorization: Optional[str] = Header(None)) -> AuthUser:
    """FastAPI dependency: `user: AuthUser = Depends(require_user)`."""
    return verify_token(authorization)
