"""Short-lived ES256 run token binding an agent step to one case, run, role and tool list (A3).

The token travels in the ``Authorization: Bearer`` header of every MCP request and is never a
tool argument, so the model never sees it. It is a compact JWS:

- header ``{"alg": "ES256", "typ": "run+jwt", "kid": <key id>}``
- claims ``{case_id, run_id, role, tools: [sorted tool names], jti, iat, exp}``

Signing is asymmetric. The worker signs, with Azure Key Vault (``KeyVaultSigner``) or, in dev
and CI, a local P-256 key (``LocalEcSigner``). Tool servers hold public keys only, looked up by
``kid``, so several keys can be valid at once during a rotation
(``docs/runbooks/run-token-rotation.md``). The lifetime comes from
``MCP_RUN_TOKEN_TTL_SECONDS`` (default 900, at most 3600). The MCP wrapper also refuses a token
whose run has finished, so a token dies with its run.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

LOG = logging.getLogger(__name__)

ALG = "ES256"
TYP = "run+jwt"
TTL_ENV = "MCP_RUN_TOKEN_TTL_SECONDS"
SIGNING_KEY_ENV = "MCP_RUN_TOKEN_SIGNING_KEY"
KEY_VAULT_KEY_ID_ENV = "MCP_RUN_TOKEN_KEY_VAULT_KEY_ID"
PUBLIC_KEYS_ENV = "MCP_RUN_TOKEN_PUBLIC_KEYS"
KEY_VAULT_KEY_NAME_ENV = "MCP_RUN_TOKEN_KEY_VAULT_KEY"
DEFAULT_TTL = 900
MAX_TTL = 3600
CLOCK_SKEW = 30  # seconds a token's iat may be ahead of the verifier's clock
CLAIMS = ("case_id", "run_id", "role", "tools", "jti", "iat", "exp")


class InvalidRunToken(Exception):
    """The token is malformed, forged, tampered with, expired or signed by an unknown key."""


@dataclass(frozen=True)
class RunScope:
    case_id: str
    run_id: str
    role: str
    tools: frozenset[str]
    jti: str


class TokenSigner(Protocol):
    kid: str

    def sign(self, signing_input: bytes) -> bytes:
        """ES256 signature of ``signing_input``: raw 64-byte r||s."""
        ...


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def key_thumbprint(public_key: ec.EllipticCurvePublicKey) -> str:
    """RFC 7638 JWK thumbprint of a P-256 public key: the local signer's ``kid``."""
    nums = public_key.public_numbers()
    jwk = {"crv": "P-256", "kty": "EC", "x": _b64(nums.x.to_bytes(32, "big")),
           "y": _b64(nums.y.to_bytes(32, "big"))}
    return _b64(hashlib.sha256(_json(jwk)).digest())


def _p256(key: Any, what: str) -> None:
    if not (isinstance(key, ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey)
            and isinstance(key.curve, ec.SECP256R1)):
        # A wrong key is a bad configuration value, hence ValueError.
        raise ValueError(f"{what} must be a P-256 (secp256r1) EC key")  # noqa: TRY004


class LocalEcSigner:
    """Signs with a P-256 private key held in memory (dev and CI only)."""

    def __init__(self, private_pem: bytes, kid: str) -> None:
        try:
            key = serialization.load_pem_private_key(private_pem, password=None)
        except (ValueError, TypeError) as exc:
            raise ValueError("run-token signing key is not a readable PEM private key") from exc
        _p256(key, "run-token signing key")
        if not kid:
            raise ValueError("a key id is required")
        self._key = key
        self.kid = kid

    def sign(self, signing_input: bytes) -> bytes:
        der = self._key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = utils.decode_dss_signature(der)
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")


class KeyVaultSigner:
    """Signs with an Azure Key Vault EC P-256 key; the private key never leaves the vault.

    ``key_id`` is the versioned key identifier (``https://<vault>.vault.azure.net/keys/<name>/
    <version>``) and is used as the token's ``kid``, so each key version is its own kid."""

    def __init__(self, key_id: str, credential: Any) -> None:
        from azure.keyvault.keys.crypto import CryptographyClient, SignatureAlgorithm

        if not key_id:
            raise ValueError("a Key Vault key id is required")
        self.kid = key_id
        self._alg = SignatureAlgorithm.es256
        self._client = CryptographyClient(key_id, credential)

    def sign(self, signing_input: bytes) -> bytes:
        digest = hashlib.sha256(signing_input).digest()
        sig = self._client.sign(self._alg, digest).signature
        if not isinstance(sig, bytes | bytearray) or len(sig) != 64:
            raise RuntimeError("Key Vault returned an unexpected ES256 signature")
        return bytes(sig)


class KeyVaultPublicKeys:
    """Run-token public keys read from Azure Key Vault (public material only).

    ``key_url`` is the unversioned key URL (``https://<vault>.vault.azure.net/keys/<name>``).
    The mapping holds every enabled P-256 version, keyed by the versioned key id, which is the
    ``kid`` that ``KeyVaultSigner`` puts in its tokens. ``get(kid)`` reloads at most every
    ``refresh_seconds``, and once on an unknown ``kid`` (at most one such reload per 30 s), so
    a new key version is trusted without a restart. A failed reload keeps the keys already
    loaded; only the first load must succeed."""

    UNKNOWN_KID_REFRESH_SECONDS = 30

    def __init__(
        self,
        key_url: str,
        credential: Any,
        refresh_seconds: int = 600,
        *,
        client: Any = None,
        clock: Any = time.monotonic,
    ) -> None:
        from urllib.parse import urlsplit

        parts = urlsplit((key_url or "").strip())
        segments = [p for p in parts.path.split("/") if p]
        if parts.scheme != "https" or not parts.netloc or len(segments) != 2 \
                or segments[0] != "keys":
            raise ValueError(f"{KEY_VAULT_KEY_NAME_ENV} must be https://<vault>/keys/<name>")
        self._name = segments[1]
        if client is None:
            from azure.keyvault.keys import KeyClient

            client = KeyClient(f"https://{parts.netloc}", credential)
        self._client = client
        self._refresh_seconds = refresh_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._unknown_refresh_at: float | None = None
        self._reloading = False
        self._keys = self._fetch()  # fail at start, not on the first request
        self._attempt_at = self._clock()
        if not self._keys:
            raise RuntimeError(f"Key Vault key {self._name!r} has no enabled P-256 version")

    def _fetch(self) -> dict[str, ec.EllipticCurvePublicKey]:
        keys: dict[str, ec.EllipticCurvePublicKey] = {}
        for props in self._client.list_properties_of_key_versions(self._name):
            if not props.enabled or not props.version:
                continue
            fetched = self._client.get_key(self._name, props.version)
            jwk = fetched.key
            if str(getattr(jwk.crv, "value", jwk.crv)) != "P-256" or not jwk.x or not jwk.y:
                continue
            numbers = ec.EllipticCurvePublicNumbers(
                int.from_bytes(jwk.x, "big"), int.from_bytes(jwk.y, "big"), ec.SECP256R1())
            keys[fetched.id] = numbers.public_key()
        return keys

    def get(self, kid: str, default: Any = None) -> Any:
        with self._lock:
            now = self._clock()
            periodic = now - self._attempt_at >= self._refresh_seconds
            if kid in self._keys and not periodic:
                return self._keys[kid]
            if self._reloading:  # another caller is refreshing; use the cached keys meanwhile
                return self._keys.get(kid, default)
            if not periodic and self._unknown_refresh_at is not None \
                    and now - self._unknown_refresh_at < self.UNKNOWN_KID_REFRESH_SECONDS:
                return default  # an unknown kid reloaded recently; do not hammer Key Vault
            # Claim the reload; the attempt counts whether or not it succeeds.
            self._reloading = True
            self._attempt_at = now
            if kid not in self._keys:
                self._unknown_refresh_at = now
        fresh = None
        try:
            fresh = self._fetch()  # Key Vault I/O happens outside the lock
        except Exception:  # keep trusting the keys already loaded
            LOG.exception("run-token public key refresh failed")
        finally:  # also on BaseException (cancellation, interrupt): never leave the claim set
            with self._lock:
                if fresh is not None:
                    self._keys = fresh
                self._reloading = False
        with self._lock:
            return self._keys.get(kid, default)

    def __bool__(self) -> bool:
        return bool(self._keys)


def run_token_ttl() -> int:
    """``MCP_RUN_TOKEN_TTL_SECONDS``: default 900; must be an integer in 1..3600."""
    raw = os.environ.get(TTL_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_TTL
    try:
        ttl = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{TTL_ENV} must be an integer number of seconds") from exc
    if not 0 < ttl <= MAX_TTL:
        raise ValueError(f"{TTL_ENV} must be between 1 and {MAX_TTL}")
    return ttl


def signer_from_env() -> TokenSigner:
    """Key Vault when ``MCP_RUN_TOKEN_KEY_VAULT_KEY_ID`` is set, else the local PEM key in
    ``MCP_RUN_TOKEN_SIGNING_KEY``; neither is an error."""
    key_id = (os.environ.get(KEY_VAULT_KEY_ID_ENV) or "").strip()
    if key_id:
        client_id = (os.environ.get("AZURE_CLIENT_ID") or "").strip()
        if client_id:
            from azure.identity import ManagedIdentityCredential

            credential: Any = ManagedIdentityCredential(client_id=client_id)
        elif os.environ.get("APP_ENV") in ("pilot", "prod"):
            raise RuntimeError("AZURE_CLIENT_ID is required to sign with Key Vault in pilot/prod")
        else:  # dev only: a developer's own `az login`
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        return KeyVaultSigner(key_id, credential)
    pem = os.environ.get(SIGNING_KEY_ENV)
    if pem and pem.strip():
        key = serialization.load_pem_private_key(pem.strip().encode("ascii"), password=None)
        _p256(key, "run-token signing key")
        return LocalEcSigner(pem.strip().encode("ascii"), key_thumbprint(key.public_key()))
    raise RuntimeError(f"set {KEY_VAULT_KEY_ID_ENV} or {SIGNING_KEY_ENV} to sign run tokens")


def public_keys_from_env() -> Any:
    """Key Vault public keys when ``MCP_RUN_TOKEN_KEY_VAULT_KEY`` is set (every enabled version,
    refreshed), else ``MCP_RUN_TOKEN_PUBLIC_KEYS``: JSON ``{kid: public key PEM}``, at least
    one key."""
    key_url = (os.environ.get(KEY_VAULT_KEY_NAME_ENV) or "").strip()
    if key_url:
        from azure.identity import ManagedIdentityCredential

        return KeyVaultPublicKeys(
            key_url, ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"]))
    raw = os.environ.get(PUBLIC_KEYS_ENV)
    if not raw:
        raise RuntimeError(f"{PUBLIC_KEYS_ENV} is not set")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"{PUBLIC_KEYS_ENV} is not valid JSON") from exc
    if not isinstance(data, dict) or not data:
        raise RuntimeError(f"{PUBLIC_KEYS_ENV} must be a non-empty JSON object {{kid: pem}}")
    keys: dict[str, ec.EllipticCurvePublicKey] = {}
    for kid, pem in data.items():
        if not kid or not isinstance(pem, str):
            raise RuntimeError(f"{PUBLIC_KEYS_ENV}: each entry must map a kid to a PEM string")
        try:
            key = serialization.load_pem_public_key(pem.encode("ascii"))
            _p256(key, f"public key {kid!r}")
        except (ValueError, TypeError, UnicodeEncodeError) as exc:
            raise RuntimeError(f"{PUBLIC_KEYS_ENV}: key {kid!r} is not a P-256 public key") \
                from exc
        keys[kid] = key
    return keys


def mint(
    case_id: str,
    run_id: str,
    role: str,
    tools: Iterable[str],
    *,
    signer: TokenSigner,
    ttl_seconds: int | None = None,
    now: float | None = None,
) -> str:
    ttl = run_token_ttl() if ttl_seconds is None else int(ttl_seconds)
    if not 0 < ttl <= MAX_TTL:
        raise ValueError(f"run-token TTL must be between 1 and {MAX_TTL} seconds")
    iat = int(time.time() if now is None else now)
    claims = {
        "case_id": case_id, "run_id": str(run_id), "role": role, "tools": sorted(set(tools)),
        "jti": uuid.uuid4().hex, "iat": iat, "exp": iat + ttl,
    }
    header = {"alg": ALG, "typ": TYP, "kid": signer.kid}
    signing_input = f"{_b64(_json(header))}.{_b64(_json(claims))}"
    sig = signer.sign(signing_input.encode("ascii"))
    if len(sig) != 64:
        raise RuntimeError("ES256 signature must be 64 bytes (r||s)")
    return f"{signing_input}.{_b64(sig)}"


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def verify(
    token: str,
    *,
    public_keys: Any,
    now: float | None = None,
) -> RunScope:
    if not isinstance(token, str) or token.count(".") != 2:
        raise InvalidRunToken("malformed token")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise InvalidRunToken("malformed token") from exc
    if header.get("alg") != ALG or header.get("typ") != TYP:
        raise InvalidRunToken("malformed token")
    kid = header.get("kid")
    key = public_keys.get(kid) if isinstance(kid, str) else None
    if key is None:
        raise InvalidRunToken("unknown key")
    try:
        claims = jwt.decode(
            token, key, algorithms=[ALG],
            # exp and iat are checked below against ``now``; presence is required here.
            options={"require": list(CLAIMS), "verify_exp": False, "verify_iat": False,
                     "verify_nbf": False, "verify_aud": False, "verify_iss": False},
        )
    except jwt.InvalidSignatureError as exc:
        raise InvalidRunToken("bad signature") from exc
    except jwt.PyJWTError as exc:
        raise InvalidRunToken("malformed token") from exc
    case_id, run_id, role = claims["case_id"], claims["run_id"], claims["role"]
    tools, jti, iat, exp = claims["tools"], claims["jti"], claims["iat"], claims["exp"]
    if not (all(isinstance(v, str) and v for v in (case_id, run_id, role, jti))
            and isinstance(tools, list) and all(isinstance(t, str) for t in tools)
            and _is_int(iat) and _is_int(exp) and 0 < exp - iat <= MAX_TTL):
        raise InvalidRunToken("malformed token")
    t = time.time() if now is None else now
    if iat > t + CLOCK_SKEW:
        raise InvalidRunToken("token not yet valid")
    if t >= exp:
        raise InvalidRunToken("token expired")
    return RunScope(case_id=case_id, run_id=run_id, role=role, tools=frozenset(tools), jti=jti)
