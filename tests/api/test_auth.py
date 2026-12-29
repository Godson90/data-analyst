import base64
import hashlib
import hmac
import json
import time

import pytest
from conftest import AUDIENCE, ISSUER

from api.auth import AuthError, JwtVerifier, Principal, Role


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(**overrides) -> dict:
    now = int(time.time())
    claims = {"sub": "sup-1", "iss": ISSUER, "aud": AUDIENCE, "iat": now, "exp": now + 300,
              "roles": ["supervisor"]}
    claims.update(overrides)
    return claims


def _unsigned(header: dict, claims: dict) -> str:
    return _b64(json.dumps(header).encode()) + "." + _b64(json.dumps(claims).encode())


# --- JwtVerifier unit tests -------------------------------------------------------------


def test_valid_token_gives_principal(verifier, make_token):
    p = verifier.verify(make_token("auditor-1", "auditor", "made_up_role"))
    assert p == Principal(user_id="auditor-1", roles=frozenset({Role.auditor}))


def test_oid_claim_is_identity_not_sub(verifier, make_token):
    p = verifier.verify(make_token("sub-x", "supervisor", oid="oid-123"))
    assert p.user_id == "oid-123"


def test_app_only_token_rejected(verifier, make_token):
    with pytest.raises(AuthError):
        verifier.verify(make_token("app-1", "supervisor", idtyp="app"))


def test_token_without_scp_rejected(verifier, make_token):
    with pytest.raises(AuthError):
        verifier.verify(make_token("u", "supervisor", drop=("scp",)))


def test_token_without_oid_rejected(verifier, make_token):
    with pytest.raises(AuthError):
        verifier.verify(make_token("u", "supervisor", drop=("oid",)))


def test_same_oid_different_sub_is_same_person(verifier, make_token):
    a = verifier.verify(make_token("sub-a", "supervisor", oid="oid-1"))
    b = verifier.verify(make_token("sub-b", "supervisor", oid="oid-1"))
    assert a.user_id == b.user_id == "oid-1"


def test_multiple_roles(verifier, make_token):
    p = verifier.verify(make_token("u", "auditor", "oversight"))
    assert p.roles == frozenset({Role.auditor, Role.oversight})


@pytest.mark.parametrize("claim", ["exp", "aud", "iss", "sub"])
def test_required_claims(verifier, make_token, claim):
    with pytest.raises(AuthError):
        verifier.verify(make_token("u", "auditor", drop=(claim,)))


def test_roles_claim_not_a_list_gives_no_roles(verifier, make_token):
    p = verifier.verify(make_token("u", roles="supervisor"))
    assert p.roles == frozenset()


def test_jwks_url_mode_uses_pyjwkclient(monkeypatch):
    import api.auth as auth_mod

    seen = {}

    class FakeClient:
        def __init__(self, url):
            seen["url"] = url

    monkeypatch.setattr(auth_mod.jwt, "PyJWKClient", FakeClient)
    JwtVerifier("https://login.example.test/keys", audience=AUDIENCE, issuer=ISSUER)
    assert seen["url"] == "https://login.example.test/keys"


def test_non_rsa_or_garbage_key_rejected():
    with pytest.raises(ValueError):
        JwtVerifier("not a pem", audience=AUDIENCE, issuer=ISSUER)


# --- HTTP-level 401s ----------------------------------------------------------------


def test_missing_token_401(client, audit):
    r = client.get("/cases")
    assert r.status_code == 401
    assert r.headers.get("www-authenticate") == "Bearer"
    rec = audit.read(limit=1)[0]
    assert rec["actor"] == "anonymous" and rec["action"] == "auth_failed"
    assert rec["detail"] == {"outcome": 401}


def test_non_bearer_scheme_401(client):
    assert client.get("/cases", headers={"Authorization": "Basic Zm9vOmJhcg=="}).status_code == 401


def test_wrong_audience_401(client, make_token):
    tok = make_token("sup-1", "supervisor", aud="api://someone-else")
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_wrong_issuer_401(client, make_token):
    tok = make_token("sup-1", "supervisor", iss="https://evil.example/")
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_expired_token_401(client, make_token):
    past = int(time.time()) - 3600
    tok = make_token("sup-1", "supervisor", iat=past - 300, exp=past)
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_alg_none_401(client):
    tok = _unsigned({"alg": "none", "typ": "JWT"}, _claims()) + "."
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_hs256_token_rejected(client, rsa_keys):
    """Algorithm confusion: HS256 'signed' with the RSA public key bytes as the secret."""
    signing_input = _unsigned({"alg": "HS256", "typ": "JWT"}, _claims())
    sig = hmac.new(rsa_keys[1], signing_input.encode(), hashlib.sha256).digest()
    tok = signing_input + "." + _b64(sig)
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_token_signed_by_other_key_401(client):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = other.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
    tok = jwt.encode(_claims(), pem, algorithm="RS256")
    assert client.get("/cases", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_401_audit_never_contains_token(client, make_token, audit):
    tok = make_token("sup-1", "supervisor", aud="wrong")
    client.get("/cases", headers={"Authorization": f"Bearer {tok}"})
    assert tok not in json.dumps(audit.read(limit=200))


# --- MFA enforcement ----------------------------------------------------------------------


@pytest.fixture
def mfa_verifier(rsa_keys) -> JwtVerifier:
    return JwtVerifier(rsa_keys[1].decode(), audience=AUDIENCE, issuer=ISSUER, require_mfa=True)


def test_mfa_token_accepted(mfa_verifier, make_token):
    assert mfa_verifier.verify(make_token("u", "auditor", amr=["pwd", "mfa"])).user_id == "u"


@pytest.mark.parametrize("amr", [["pwd"], "mfa", None, []])
def test_mfa_required_rejects_without_mfa_amr(mfa_verifier, make_token, amr):
    kwargs = {"drop": ("amr",)} if amr is None else {"amr": amr}
    with pytest.raises(AuthError, match="mfa required"):
        mfa_verifier.verify(make_token("u", "auditor", **kwargs))


def test_mfa_not_required_by_default(verifier, make_token):
    assert verifier.verify(make_token("u", "auditor", amr=["pwd"])).user_id == "u"
