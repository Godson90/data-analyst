"""Generate a local P-256 key pair for run tokens (dev and CI only; pilot and prod use Key Vault).

``python -m scripts.run_token_keys --out out/dev`` writes ``run_token_signing.pem`` (the private
key, mode 0600) and ``run_token_public_keys.json`` (``{kid: public PEM}``), then prints the
environment lines to set. The private key is never printed. The kid is the key's RFC 7638
thumbprint, which ``agents.run_token.signer_from_env`` derives from the private key.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from agents.run_token import key_thumbprint

PRIVATE_NAME = "run_token_signing.pem"
PUBLIC_NAME = "run_token_public_keys.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write a dev run-token key pair.")
    ap.add_argument("--out", default="out/dev")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    private_path, public_path = out / PRIVATE_NAME, out / PUBLIC_NAME
    if private_path.exists() or public_path.exists():
        print(f"{private_path} or {public_path} exists; remove them to make a new pair")
        return 1
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    kid = key_thumbprint(key.public_key())
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")
    public_path.write_text(json.dumps({kid: public_pem}), encoding="utf-8")
    print(f"kid: {kid}")
    print("Worker (signs):")
    print(f'  MCP_RUN_TOKEN_SIGNING_KEY="$(cat {shlex.quote(str(private_path))})"')
    print("MCP servers (verify; never give them the signing key):")
    print(f'  MCP_RUN_TOKEN_PUBLIC_KEYS="$(cat {shlex.quote(str(public_path))})"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
