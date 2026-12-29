"""Shared fixtures for the case API: a local RSA keypair, a token factory and an app."""

from __future__ import annotations

import time
from decimal import Decimal

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from api.audit import AuditLog
from api.auth import JwtVerifier
from api.cases import CaseStore
from api.main import create_app
from detection.models import Finding

ISSUER = "https://login.example.test/tenant/v2.0"
AUDIENCE = "api://state-audit-test"


@pytest.fixture(scope="session")
def rsa_keys() -> tuple[bytes, bytes]:
    """(private PEM, public PEM) generated locally for the test session only."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_pem, public_pem


@pytest.fixture(scope="session")
def make_token(rsa_keys):
    private_pem, _ = rsa_keys

    def _make(user: str, *roles: str, drop: tuple[str, ...] = (), **overrides) -> str:
        now = int(time.time())
        claims = {
            "sub": user,
            "oid": user,
            "scp": "access_as_user",
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + 300,
            "roles": list(roles),
        }
        claims.update(overrides)
        for name in drop:
            claims.pop(name, None)
        return jwt.encode(claims, private_pem, algorithm="RS256")

    return _make


@pytest.fixture(scope="session")
def auth(make_token):
    def _auth(user: str, *roles: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {make_token(user, *roles)}"}

    return _auth


@pytest.fixture
def verifier(rsa_keys) -> JwtVerifier:
    return JwtVerifier(rsa_keys[1].decode(), audience=AUDIENCE, issuer=ISSUER)


def _finding(n: int, amount: str) -> Finding:
    return Finding(
        rule_id="duplicate_payment",
        rule_version="1.0.0",
        domain="payments",
        entity_key=f"vendor-{n}",
        evidence_ids=(f"pay-{n}a", f"pay-{n}b"),
        amount_at_risk=Decimal(amount),
        reason="Two payments share vendor, invoice and amount within 30 days.",
        score=0.9,
    )


@pytest.fixture
def findings() -> list[Finding]:
    return [_finding(1, "2600.00"), _finding(2, "150.10"), _finding(3, "99.99")]


@pytest.fixture
def case_ids(findings) -> dict[str, str]:
    """a1 -> auditor-1 only, a2 -> auditor-2 only, both -> both auditors."""
    return {"a1": findings[0].finding_id, "a2": findings[1].finding_id,
            "both": findings[2].finding_id}


@pytest.fixture
def store(clean_db, findings, case_ids) -> CaseStore:
    from tests.extracts import make_extract

    return CaseStore.from_findings(
        clean_db,
        findings,
        {
            case_ids["a1"]: {"auditor-1"},
            case_ids["a2"]: {"auditor-2"},
            case_ids["both"]: {"auditor-1", "auditor-2"},
        },
        make_extract(clean_db),
    )


@pytest.fixture
def audit(clean_db) -> AuditLog:
    return AuditLog(clean_db)


@pytest.fixture
def client(store, audit, verifier, monkeypatch) -> TestClient:
    monkeypatch.delenv("WEB_ORIGIN", raising=False)
    return TestClient(create_app(store, audit, verifier))


INDEPENDENT_USERS = ("auditor-1", "auditor-2", "sup-1", "sup-2", "s-1", "s-2", "q-1", "q-2")


def record_independence(pool, case_ids, users=INDEPENDENT_USERS) -> None:
    """Record an independence statement for each user on each case (directly, unaudited)."""
    with pool.connection() as conn:
        for case_id in case_ids:
            for user in users:
                conn.execute(
                    "INSERT INTO independence_statements (case_id, user_id, statement,"
                    " parties_checked) VALUES (%s, %s, 'No conflict.', '[\"vendor\"]')"
                    " ON CONFLICT DO NOTHING", (case_id, user))


@pytest.fixture
def independent(clean_db, case_ids) -> None:
    """The usual test users have recorded independence on the three test cases.

    Modules whose tests disposition, verify claims or edit workpapers use this via
    ``pytestmark = pytest.mark.usefixtures("independent")``; the gate itself is tested
    without it."""
    record_independence(clean_db, case_ids.values())
