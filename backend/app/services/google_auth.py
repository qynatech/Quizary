"""Verifikasi Google ID token (Google Identity Services) pakai public key Google."""
import logging

import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientError

logger = logging.getLogger("quizary")

GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
_jwk_client = PyJWKClient(GOOGLE_CERTS_URL, cache_keys=True, lifespan=300, timeout=10)


def verify_google_id_token(id_token: str, client_id: str) -> dict | None:
    """Kembalikan claims bila token sah untuk client_id ini; None bila tidak."""
    if not client_id:
        return None
    try:
        signing_key = _jwk_client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=client_id,
            options={"require": ["exp", "iat", "aud", "iss", "sub", "email"]},
        )
    except (InvalidTokenError, PyJWKClientError):
        return None
    except Exception:
        # Jaringan ke Google gagal / cert tidak bisa diambil — jangan 500.
        logger.exception("Gagal memverifikasi Google ID token")
        return None
    if claims.get("iss") not in _GOOGLE_ISSUERS:
        return None
    if claims.get("email_verified") is not True:
        return None
    if not isinstance(claims.get("sub"), str) or not isinstance(claims.get("email"), str):
        return None
    return claims
