"""Bearer-token authentication: Entra ID (Azure AD) JWTs verified with RS256 only.

Roles come from the token's ``roles`` claim (Entra app roles). Unknown roles are
ignored. Only delegated (user) tokens are accepted: ``oid`` (the user id, stable per
tenant) and ``scp`` must be present and ``idtyp`` must not be ``app``, so an app-only
token carrying app roles can never act as a person.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

ALGORITHMS = ["RS256"]  # never derived from the token header
REQUIRED_CLAIMS = ["exp", "aud", "iss", "sub"]


class Role(StrEnum):
    auditor = "auditor"
    supervisor = "supervisor"
    data_steward = "data_steward"
    admin = "admin"
    oversight = "oversight"
    qa = "qa"  # may verify claims; granted nothing else until Task 10


@dataclass(frozen=True)
class Principal:
    user_id: str
    roles: frozenset[Role]


class AuthError(Exception):
    """Token missing or invalid. The message is generic and never contains the token."""


class MfaRequired(AuthError):
    """The token is valid but was not issued after multi-factor authentication."""


class TokenVerifier(Protocol):
    def verify(self, token: str) -> Principal: ...


def _roles(claim: object) -> frozenset[Role]:
    if not isinstance(claim, list):
        return frozenset()
    known = {r.value for r in Role}
    return frozenset(Role(r) for r in claim if isinstance(r, str) and r in known)


class JwtVerifier:
    """Verify RS256 JWTs against a PEM public key or a JWKS URL (``https://...``)."""

    def __init__(self, public_key_or_jwks_url: str, audience: str, issuer: str,
                 require_mfa: bool = False) -> None:
        self._require_mfa = require_mfa
        self._audience = audience
        self._issuer = issuer
        self._jwks: jwt.PyJWKClient | None = None
        self._key: RSAPublicKey | None = None
        if public_key_or_jwks_url.startswith("https://"):
            self._jwks = jwt.PyJWKClient(public_key_or_jwks_url)
        else:
            key = load_pem_public_key(public_key_or_jwks_url.encode())
            if not isinstance(key, RSAPublicKey):
                raise ValueError("public key must be an RSA public key")
            self._key = key

    def verify(self, token: str) -> Principal:
        try:
            if self._jwks is not None:
                key = self._jwks.get_signing_key_from_jwt(token).key
            else:
                key = self._key
            claims = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience=self._audience,
                issuer=self._issuer,
                options={"require": REQUIRED_CLAIMS},
            )
        except (jwt.PyJWTError, ValueError, TypeError):
            raise AuthError("invalid token") from None
        user_id = claims.get("oid")
        scp = claims.get("scp")
        if (not isinstance(user_id, str) or not user_id.strip()
                or not isinstance(scp, str) or not scp.strip()
                or claims.get("idtyp") == "app"):
            raise AuthError("invalid token")
        if self._require_mfa:
            amr = claims.get("amr")
            if not isinstance(amr, list) or "mfa" not in amr:
                raise MfaRequired("mfa required")
        return Principal(user_id=user_id, roles=_roles(claims.get("roles")))
