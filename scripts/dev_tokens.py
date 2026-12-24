"""Write dev-only credentials for the workbench: public key, per-user tokens, user list.

``python -m scripts.dev_tokens --out out/dev`` generates an ephemeral RSA key, signs an
8-hour RS256 token for each dev user and writes ``dev_public.txt`` (PEM public key),
``tokens.json`` and ``users.json``. The private key lives in memory only: it is never
written to disk or printed, so tokens cannot be re-minted after this process exits.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

AUDIENCE = "api://state-audit-dev"
ISSUER = "https://dev.local/issuer"
TOKEN_TTL_SECONDS = 8 * 3600
DEV_USERS = {
    "auditor-1": {"display_name": "Dana Reyes", "roles": ["auditor"]},
    "auditor-2": {"display_name": "Sam Okafor", "roles": ["auditor"]},
    "supervisor-1": {"display_name": "Priya Nair", "roles": ["supervisor"]},
    "supervisor-2": {"display_name": "Lee Chen", "roles": ["supervisor"]},
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write dev tokens, public key and users.")
    ap.add_argument("--out", default="out/dev")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    now = int(time.time())
    tokens = {
        user_id: jwt.encode(
            {
                "sub": user_id,
                "oid": user_id,
                "scp": "access_as_user",
                "roles": info["roles"],
                "aud": AUDIENCE,
                "iss": ISSUER,
                "iat": now,
                "nbf": now,
                "exp": now + TOKEN_TTL_SECONDS,
            },
            key,
            algorithm="RS256",
        )
        for user_id, info in DEV_USERS.items()
    }
    (out / "dev_public.txt").write_bytes(public_pem)
    (out / "tokens.json").write_text(json.dumps(tokens, indent=2) + "\n")
    (out / "users.json").write_text(json.dumps(DEV_USERS, indent=2) + "\n")
    print(f"wrote dev_public.txt, tokens.json and users.json to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
