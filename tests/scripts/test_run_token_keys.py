from __future__ import annotations

import json
import os
import stat

from agents.run_token import (
    key_thumbprint,
    mint,
    public_keys_from_env,
    signer_from_env,
    verify,
)
from scripts.run_token_keys import main


def test_writes_key_pair_and_prints_only_public_material(tmp_path, capsys, monkeypatch):
    out = tmp_path / "keys"
    assert main(["--out", str(out)]) == 0
    printed = capsys.readouterr().out
    private = out / "run_token_signing.pem"
    assert stat.S_IMODE(os.stat(private).st_mode) == 0o600
    pem = private.read_text()
    assert "PRIVATE KEY" in pem
    assert "PRIVATE KEY" not in printed and pem.splitlines()[1] not in printed
    public_json = (out / "run_token_public_keys.json").read_text()
    assert "PRIVATE" not in public_json
    assert "MCP_RUN_TOKEN_PUBLIC_KEYS=" in printed and "MCP_RUN_TOKEN_SIGNING_KEY=" in printed

    monkeypatch.delenv("MCP_RUN_TOKEN_KEY_VAULT_KEY_ID", raising=False)
    monkeypatch.setenv("MCP_RUN_TOKEN_SIGNING_KEY", pem)
    monkeypatch.setenv("MCP_RUN_TOKEN_PUBLIC_KEYS", public_json)
    signer, keys = signer_from_env(), public_keys_from_env()
    assert list(keys) == [signer.kid] == [key_thumbprint(keys[signer.kid])]
    assert json.loads(public_json).keys() == keys.keys()
    tok = mint("c" * 64, "run-1", "triage", ["get_payment"], signer=signer)
    assert verify(tok, public_keys=keys).role == "triage"


def test_refuses_to_overwrite(tmp_path, capsys):
    assert main(["--out", str(tmp_path)]) == 0
    assert main(["--out", str(tmp_path)]) == 1
