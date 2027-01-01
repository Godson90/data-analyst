"""ES256 run tokens: scoped to case, run, role and tools; short-lived; verified by kid (A3)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import typing
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

from agents import run_token
from agents.run_token import (
    InvalidRunToken,
    KeyVaultSigner,
    LocalEcSigner,
    mint,
    public_keys_from_env,
    run_token_ttl,
    signer_from_env,
    verify,
)

CASE = "c" * 64
TOOLS = ("list_documents", "get_payment")


def _pair(kid: str = "k1"):
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return LocalEcSigner(pem, kid), key.public_key()


def _pub_pem(pub) -> str:
    return pub.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@pytest.fixture
def keys():
    signer, pub = _pair()
    return signer, {"k1": pub}


def test_roundtrip_carries_role_tools_and_jti(keys):
    signer, pubs = keys
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=signer, ttl_seconds=600, now=1000.0)
    header = jwt.get_unverified_header(tok)
    assert header == {"alg": "ES256", "typ": "run+jwt", "kid": "k1"}
    claims = json.loads(_unb64(tok.split(".")[1]))
    assert set(claims) == {"case_id", "run_id", "role", "tools", "jti", "iat", "exp"}
    assert claims["tools"] == sorted(TOOLS)
    assert (claims["iat"], claims["exp"]) == (1000, 1600)
    assert len(claims["jti"]) == 32 and int(claims["jti"], 16) >= 0
    scope = verify(tok, public_keys=pubs, now=1100.0)
    assert (scope.case_id, scope.run_id, scope.role) == (CASE, "run-1", "triage")
    assert scope.tools == frozenset(TOOLS)
    assert scope.jti == claims["jti"]
    other = mint(CASE, "run-1", "triage", TOOLS, signer=signer, ttl_seconds=600, now=1000.0)
    assert verify(other, public_keys=pubs, now=1100.0).jti != scope.jti


def test_signature_is_raw_r_s(keys):
    signer, _ = keys
    assert len(signer.sign(b"abc")) == 64


def test_expired_token_rejected(keys):
    signer, pubs = keys
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=signer, ttl_seconds=60, now=1000.0)
    verify(tok, public_keys=pubs, now=1059.0)
    with pytest.raises(InvalidRunToken, match="expired"):
        verify(tok, public_keys=pubs, now=1060.0)


def test_token_issued_in_the_future_rejected(keys):
    signer, pubs = keys
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=signer, ttl_seconds=60, now=2000.0)
    with pytest.raises(InvalidRunToken):
        verify(tok, public_keys=pubs, now=1000.0)


def test_scope_fields_cannot_be_changed(keys):
    """Wrong case, run, role or tools: any edit to the payload breaks the signature."""
    signer, pubs = keys
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=signer, now=1000.0)
    head, body, sig = tok.split(".")
    claims = json.loads(_unb64(body))
    for field, value in (
        ("case_id", "d" * 64), ("run_id", "run-2"), ("role", "vendor"),
        ("tools", sorted([*TOOLS, "read_document"])), ("exp", claims["exp"] + 3600),
    ):
        forged = _b64(json.dumps({**claims, field: value}).encode())
        with pytest.raises(InvalidRunToken):
            verify(f"{head}.{forged}.{sig}", public_keys=pubs, now=1100.0)
    for bad in (f"{head}.{body}.{sig[:-4]}AAAA", f"{head}.{body}", "", "a.b.c", "!!.!!.!!", 7):
        with pytest.raises(InvalidRunToken):
            verify(bad, public_keys=pubs, now=1100.0)


def test_token_signed_by_another_key_rejected(keys):
    _, pubs = keys
    stranger, _ = _pair("k1")  # same kid, different key
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=stranger, now=1000.0)
    with pytest.raises(InvalidRunToken):
        verify(tok, public_keys=pubs, now=1100.0)


def _claims(now=1000):
    return {"case_id": CASE, "run_id": "run-1", "role": "triage", "tools": sorted(TOOLS),
            "jti": "a" * 32, "iat": now, "exp": now + 600}


def test_alg_none_rejected(keys):
    _, pubs = keys
    head = _b64(json.dumps({"alg": "none", "typ": "run+jwt", "kid": "k1"}).encode())
    body = _b64(json.dumps(_claims()).encode())
    for tok in (f"{head}.{body}.", f"{head}.{body}"):
        with pytest.raises(InvalidRunToken):
            verify(tok, public_keys=pubs, now=1100.0)


def test_hs256_with_public_key_as_secret_rejected(keys):
    _, pubs = keys
    secret = _pub_pem(pubs["k1"]).encode()
    head = _b64(json.dumps({"alg": "HS256", "typ": "run+jwt", "kid": "k1"}).encode())
    body = _b64(json.dumps(_claims()).encode())
    sig = _b64(hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest())
    with pytest.raises(InvalidRunToken):
        verify(f"{head}.{body}.{sig}", public_keys=pubs, now=1100.0)


def test_wrong_typ_rejected(keys):
    signer, pubs = keys
    head = _b64(json.dumps({"alg": "ES256", "typ": "JWT", "kid": "k1"}).encode())
    body = _b64(json.dumps(_claims()).encode())
    sig = _b64(signer.sign(f"{head}.{body}".encode()))
    with pytest.raises(InvalidRunToken):
        verify(f"{head}.{body}.{sig}", public_keys=pubs, now=1100.0)


def test_missing_or_mistyped_claims_rejected(keys):
    signer, pubs = keys
    head = _b64(json.dumps({"alg": "ES256", "typ": "run+jwt", "kid": "k1"}).encode())
    good = _claims()
    variants = [{k: v for k, v in good.items() if k != drop} for drop in good]
    variants += [{**good, "tools": "get_payment"}, {**good, "tools": [1]},
                 {**good, "role": 3}, {**good, "jti": ""}, {**good, "exp": "never"},
                 {**good, "exp": good["iat"] + 3601}]
    for claims in variants:
        body = _b64(json.dumps(claims).encode())
        sig = _b64(signer.sign(f"{head}.{body}".encode()))
        with pytest.raises(InvalidRunToken):
            verify(f"{head}.{body}.{sig}", public_keys=pubs, now=1100.0)


def test_unknown_kid_rejected(keys):
    _, pubs = keys
    other, _ = _pair("k2")
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=other, now=1000.0)
    with pytest.raises(InvalidRunToken, match="unknown key"):
        verify(tok, public_keys=pubs, now=1100.0)


def test_rotation_with_two_keys():
    old, old_pub = _pair("2026-12")
    new, new_pub = _pair("2027-01")
    both = {"2026-12": old_pub, "2027-01": new_pub}
    t_old = mint(CASE, "run-1", "triage", TOOLS, signer=old, now=1000.0)
    t_new = mint(CASE, "run-1", "triage", TOOLS, signer=new, now=1000.0)
    assert verify(t_old, public_keys=both, now=1100.0).run_id == "run-1"
    assert verify(t_new, public_keys=both, now=1100.0).run_id == "run-1"
    with pytest.raises(InvalidRunToken, match="unknown key"):  # old key removed after max TTL
        verify(t_old, public_keys={"2027-01": new_pub}, now=1100.0)


def test_ttl_config_bounds(monkeypatch):
    monkeypatch.delenv("MCP_RUN_TOKEN_TTL_SECONDS", raising=False)
    assert run_token_ttl() == 900
    for ok in ("1", "60", "3600"):
        monkeypatch.setenv("MCP_RUN_TOKEN_TTL_SECONDS", ok)
        assert run_token_ttl() == int(ok)
    for bad in ("0", "-5", "3601", "86400", "abc", "1.5"):
        monkeypatch.setenv("MCP_RUN_TOKEN_TTL_SECONDS", bad)
        with pytest.raises(ValueError):
            run_token_ttl()


def test_mint_uses_configured_ttl_and_refuses_long_ttl(keys, monkeypatch):
    signer, _ = keys
    monkeypatch.setenv("MCP_RUN_TOKEN_TTL_SECONDS", "120")
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=signer, now=1000.0)
    assert json.loads(_unb64(tok.split(".")[1]))["exp"] == 1120
    for bad in (0, -1, 3601):
        with pytest.raises(ValueError):
            mint(CASE, "run-1", "triage", TOOLS, signer=signer, ttl_seconds=bad, now=1000.0)


def test_local_signer_refuses_other_curves_and_rsa():
    p384 = ec.generate_private_key(ec.SECP384R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption())
    with pytest.raises(ValueError):
        LocalEcSigner(p384, "k")
    with pytest.raises(ValueError):
        LocalEcSigner(b"not a pem", "k")


class _FakeSignResult:
    def __init__(self, signature: bytes):
        self.signature = signature


class _FakeCryptographyClient:
    """Stands in for azure.keyvault.keys.crypto.CryptographyClient: signs a digest with a
    local key and returns the raw r||s signature, as Key Vault does for ES256."""

    instances: typing.ClassVar[list] = []
    key = ec.generate_private_key(ec.SECP256R1())

    def __init__(self, key_id, credential, **kwargs):
        self.key_id, self.credential = key_id, credential
        self.digests: list[bytes] = []
        _FakeCryptographyClient.instances.append(self)

    def sign(self, algorithm, digest):
        from azure.keyvault.keys.crypto import SignatureAlgorithm

        assert algorithm == SignatureAlgorithm.es256
        assert len(digest) == 32
        self.digests.append(digest)
        der = self.key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        r, s = utils.decode_dss_signature(der)
        return _FakeSignResult(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def test_key_vault_signer_produces_tokens_verify_accepts(monkeypatch):
    import azure.keyvault.keys.crypto as kv

    monkeypatch.setattr(kv, "CryptographyClient", _FakeCryptographyClient)
    key_id = "https://audit-kv.vault.azure.net/keys/run-token/0123456789abcdef"
    cred = object()
    signer = KeyVaultSigner(key_id, cred)
    assert signer.kid == key_id
    client = _FakeCryptographyClient.instances[-1]
    assert (client.key_id, client.credential) == (key_id, cred)
    tok = mint(CASE, "run-1", "vendor", ("vendor_record",), signer=signer, now=1000.0)
    head, body, _ = tok.split(".")
    assert client.digests == [hashlib.sha256(f"{head}.{body}".encode()).digest()]
    pubs = {key_id: _FakeCryptographyClient.key.public_key()}
    scope = verify(tok, public_keys=pubs, now=1100.0)
    assert (scope.role, scope.tools) == ("vendor", frozenset({"vendor_record"}))


def test_key_vault_signer_rejects_bad_signature_length(monkeypatch):
    import azure.keyvault.keys.crypto as kv

    class Short(_FakeCryptographyClient):
        def sign(self, algorithm, digest):
            return _FakeSignResult(b"\x01" * 70)

    monkeypatch.setattr(kv, "CryptographyClient", Short)
    signer = KeyVaultSigner("https://x.vault.azure.net/keys/k/v1", object())
    with pytest.raises(RuntimeError):
        mint(CASE, "run-1", "triage", TOOLS, signer=signer, now=1000.0)


def test_signer_from_env(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode("ascii")
    for name in ("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "MCP_RUN_TOKEN_SIGNING_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError):
        signer_from_env()
    monkeypatch.setenv("MCP_RUN_TOKEN_SIGNING_KEY", pem)
    local = signer_from_env()
    assert isinstance(local, LocalEcSigner)
    assert local.kid == run_token.key_thumbprint(pub)
    tok = mint(CASE, "run-1", "triage", TOOLS, signer=local, now=1000.0)
    assert verify(tok, public_keys={local.kid: pub}, now=1100.0).role == "triage"

    import azure.identity
    import azure.keyvault.keys.crypto as kv

    monkeypatch.setattr(kv, "CryptographyClient", _FakeCryptographyClient)
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: "cred")
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "https://x.vault.azure.net/keys/k/v2")
    remote = signer_from_env()  # Key Vault wins over a local key
    assert isinstance(remote, KeyVaultSigner)
    assert _FakeCryptographyClient.instances[-1].credential == "cred"


def test_public_keys_from_env(monkeypatch):
    _, a = _pair()
    _, b = _pair()
    monkeypatch.delenv("MCP_RUN_TOKEN_PUBLIC_KEYS", raising=False)
    with pytest.raises(RuntimeError):
        public_keys_from_env()
    monkeypatch.setenv("MCP_RUN_TOKEN_PUBLIC_KEYS",
                       json.dumps({"old": _pub_pem(a), "new": _pub_pem(b)}))
    keys = public_keys_from_env()
    assert set(keys) == {"old", "new"}
    assert keys["old"].public_numbers() == a.public_numbers()
    for bad in ("{}", "[]", "not json", json.dumps({"k": "not a pem"}),
                json.dumps({"k": 5})):
        monkeypatch.setenv("MCP_RUN_TOKEN_PUBLIC_KEYS", bad)
        with pytest.raises(RuntimeError):
            public_keys_from_env()
    rsa_priv = ec.generate_private_key(ec.SECP384R1())
    monkeypatch.setenv("MCP_RUN_TOKEN_PUBLIC_KEYS",
                       json.dumps({"k": _pub_pem(rsa_priv.public_key())}))
    with pytest.raises(RuntimeError):
        public_keys_from_env()


def test_no_shared_secret_remains():
    assert not hasattr(run_token, "secret_from_env")
    assert "MCP_RUN_TOKEN_SECRET" not in Path(run_token.__file__).read_text(encoding="utf-8")


# ---- Key Vault public keys (tool servers) ----

class _Props:
    def __init__(self, version, enabled=True):
        self.version, self.enabled = version, enabled


class _Jwk:
    def __init__(self, pub, crv="P-256"):
        n = pub.public_numbers()
        self.crv, self.x, self.y = crv, n.x.to_bytes(32, "big"), n.y.to_bytes(32, "big")


class _Fetched:
    def __init__(self, key_id, pub, crv="P-256"):
        self.id = key_id
        self.key = _Jwk(pub, crv)


class _FakeKeyClient:
    BASE = "https://audit-kv.vault.azure.net/keys/run-token/"

    def __init__(self):
        self.versions: dict[str, tuple[bool, object, str]] = {}
        self.lists = 0

    def add(self, version, enabled=True, crv="P-256"):
        pub = ec.generate_private_key(ec.SECP256R1()).public_key()
        self.versions[version] = (enabled, pub, crv)
        return self.BASE + version, pub

    def list_properties_of_key_versions(self, name):
        assert name == "run-token"
        self.lists += 1
        return [_Props(v, e) for v, (e, _, _) in self.versions.items()]

    def get_key(self, name, version):
        _, pub, crv = self.versions[version]
        return _Fetched(self.BASE + version, pub, crv)


class _Clock:
    now = 0.0

    def __call__(self):
        return self.now


URL = "https://audit-kv.vault.azure.net/keys/run-token"


def test_keyvault_keys_loads_enabled_versions_only():
    c = _FakeKeyClient()
    v1, pub1 = c.add("v1")
    c.add("v2", enabled=False)
    c.add("v3", crv="P-384")
    keys = run_token.KeyVaultPublicKeys(URL, object(), client=c)
    assert keys.get(v1).public_numbers() == pub1.public_numbers()
    assert keys.get(c.BASE + "v2") is None and keys.get(c.BASE + "v3") is None


def test_keyvault_kid_matches_signer_kid_and_verifies(monkeypatch):
    import azure.keyvault.keys.crypto as kv

    monkeypatch.setattr(kv, "CryptographyClient", _FakeCryptographyClient)
    c = _FakeKeyClient()
    kid = c.BASE + "v1"
    c.versions["v1"] = (True, _FakeCryptographyClient.key.public_key(), "P-256")
    keys = run_token.KeyVaultPublicKeys(URL, object(), client=c)
    tok = mint(CASE, "run-1", "vendor", ("vendor_record",), signer=KeyVaultSigner(kid, object()),
               now=1000.0)
    assert verify(tok, public_keys=keys, now=1100.0).run_id == "run-1"


def test_unknown_kid_triggers_one_refresh():
    c, clock = _FakeKeyClient(), _Clock()
    c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), client=c, clock=clock)
    assert c.lists == 1
    v3, pub3 = c.add("v3")
    clock.now = 5
    assert keys.get(v3).public_numbers() == pub3.public_numbers()
    assert c.lists == 2
    clock.now = 10
    assert keys.get(c.BASE + "other") is None  # second unknown within 30 s: no refresh
    assert c.lists == 2
    clock.now = 40
    assert keys.get(c.BASE + "other") is None  # past 30 s: one more refresh
    assert c.lists == 3


def test_known_kid_refreshes_only_after_interval_and_failure_keeps_keys():
    c, clock = _FakeKeyClient(), _Clock()
    v1, _ = c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)
    clock.now = 599
    assert keys.get(v1) is not None and c.lists == 1

    def down(name):
        raise OSError("down")

    clock.now = 601
    c.list_properties_of_key_versions = down
    assert keys.get(v1) is not None  # refresh failed; old keys still trusted


def test_failed_periodic_refresh_is_not_retried_within_interval():
    c, clock = _FakeKeyClient(), _Clock()
    v1, _ = c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)

    def down(name):
        c.lists += 1
        raise OSError("down")

    c.list_properties_of_key_versions = down
    clock.now = 601
    assert keys.get(v1) is not None and c.lists == 2  # one failed attempt
    clock.now = 700
    assert keys.get(v1) is not None and c.lists == 2  # within the interval: no retry
    clock.now = 1202
    assert keys.get(v1) is not None and c.lists == 3  # interval passed: tries again


def test_failed_reload_on_unknown_kid_is_rate_limited():
    c, clock = _FakeKeyClient(), _Clock()
    c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)

    def down(name):
        c.lists += 1
        raise OSError("down")

    c.list_properties_of_key_versions = down
    clock.now = 5
    assert keys.get(c.BASE + "x") is None and c.lists == 2
    clock.now = 20
    assert keys.get(c.BASE + "y") is None and c.lists == 2
    clock.now = 40
    assert keys.get(c.BASE + "y") is None and c.lists == 3


def test_concurrent_get_does_not_wait_on_in_progress_reload():
    import threading

    c, clock = _FakeKeyClient(), _Clock()
    v1, _ = c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)
    entered, release = threading.Event(), threading.Event()
    orig = c.list_properties_of_key_versions

    def slow(name):
        entered.set()
        assert release.wait(10)
        return orig(name)

    c.list_properties_of_key_versions = slow
    t = threading.Thread(target=keys.get, args=(c.BASE + "unknown",))
    t.start()
    try:
        assert entered.wait(10)
        results = []
        t2 = threading.Thread(target=lambda: results.append(keys.get(v1)))
        t2.start()
        t2.join(2)  # must finish while the first reload is still blocked
        assert not t2.is_alive() and results[0] is not None
    finally:
        release.set()
        t.join(10)


def test_keyvault_disabled_version_dropped_on_refresh():
    c, clock = _FakeKeyClient(), _Clock()
    v1, _ = c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)
    c.versions["v1"] = (False, c.versions["v1"][1], "P-256")
    c.add("v2")
    clock.now = 601
    assert keys.get(v1) is None


def test_keyvault_requires_an_enabled_key_and_a_key_url():
    with pytest.raises(RuntimeError):
        run_token.KeyVaultPublicKeys(URL, object(), client=_FakeKeyClient())
    for bad in ("", "http://v/keys/n", "https://v/keys/n/ver", "https://v/secrets/n"):
        with pytest.raises(ValueError):
            run_token.KeyVaultPublicKeys(bad, object(), client=_FakeKeyClient())


def test_public_keys_from_env_uses_key_vault_when_set(monkeypatch):
    import azure.identity as ident

    seen = {}

    class Cred:
        def __init__(self, **kw):
            seen["cred"] = kw

    class Keys:
        def __init__(self, url, cred):
            seen["url"] = url

    monkeypatch.setattr(ident, "ManagedIdentityCredential", Cred)
    monkeypatch.setattr(run_token, "KeyVaultPublicKeys", Keys)
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY", URL)
    monkeypatch.setenv("AZURE_CLIENT_ID", "cid")
    monkeypatch.delenv("MCP_RUN_TOKEN_PUBLIC_KEYS", raising=False)
    assert isinstance(run_token.public_keys_from_env(), Keys)
    assert seen["url"] == URL and seen["cred"] == {"client_id": "cid"}


def test_signer_from_env_uses_the_managed_identity_by_client_id(monkeypatch):
    import azure.identity
    import azure.keyvault.keys.crypto as kv

    made = []
    monkeypatch.setattr(kv, "CryptographyClient", _FakeCryptographyClient)
    monkeypatch.setattr(azure.identity, "ManagedIdentityCredential",
                        lambda **kw: made.append(kw) or "mi-cred")
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential",
                        lambda: pytest.fail("pilot must not use DefaultAzureCredential"))
    monkeypatch.setenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", "https://x.vault.azure.net/keys/k/v2")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-guid")
    monkeypatch.setenv("APP_ENV", "pilot")
    assert isinstance(signer_from_env(), KeyVaultSigner)
    assert made == [{"client_id": "client-guid"}]
    assert _FakeCryptographyClient.instances[-1].credential == "mi-cred"
    monkeypatch.delenv("AZURE_CLIENT_ID")
    with pytest.raises(RuntimeError, match="AZURE_CLIENT_ID"):
        signer_from_env()  # no fallback to a broad credential chain in pilot/prod


def test_keyvault_reloading_flag_is_cleared_when_a_reload_is_interrupted():
    class Interrupt(BaseException):
        pass

    c, clock = _FakeKeyClient(), _Clock()
    v1, _ = c.add("v1")
    keys = run_token.KeyVaultPublicKeys(URL, object(), 600, client=c, clock=clock)
    real = c.list_properties_of_key_versions

    def boom(name):
        raise Interrupt

    c.list_properties_of_key_versions = boom
    clock.now = 601
    with pytest.raises(Interrupt):
        keys.get(v1)
    assert keys._reloading is False
    c.list_properties_of_key_versions = real
    clock.now = 1300
    assert keys.get(v1) is not None  # a later caller can reload; none is stuck behind the claim
    assert c.lists == 2
