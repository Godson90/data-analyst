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
    # A third supervisor, so a referral confirmed by a supervisor can still get two sign-offs
    # from supervisors other than the one who confirmed it.
    "supervisor-3": {"display_name": "Morgan Ellis", "roles": ["supervisor"]},
    "qa-1": {"display_name": "Jordan Blake", "roles": ["qa"]},
}


_FIRST = ("Alex", "Blake", "Casey", "Drew", "Emery", "Finley", "Gray", "Harper", "Indigo", "Jules")
_LAST = ("Adler", "Brooks", "Cole", "Dunn", "Ellis", "Frost", "Grant", "Hayes", "Ivers", "Joyce")


def make_users(n: int | None = None) -> dict[str, dict]:
    """The dev users: ``DEV_USERS`` when ``n`` is None, else ``n`` generated users.

    ``round(0.8n)`` auditors, ``round(0.13n)`` supervisors, the rest oversight; ids are
    ``auditor-001``, ``supervisor-001``, ``oversight-001`` ...; names are deterministic.
    """
    if n is None:
        return DEV_USERS
    if n < 1:
        raise ValueError("n must be at least 1")
    n_aud = round(0.8 * n)
    n_sup = min(round(0.13 * n), n - n_aud)
    plan = [("auditor", n_aud), ("supervisor", n_sup), ("oversight", n - n_aud - n_sup)]
    users: dict[str, dict] = {}
    i = 0
    for role, count in plan:
        for k in range(1, count + 1):
            name = f"{_FIRST[i % len(_FIRST)]} {_LAST[(i // len(_FIRST)) % len(_LAST)]}-{i + 1}"
            users[f"{role}-{k:03d}"] = {"display_name": name, "roles": [role]}
            i += 1
    return users


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Write dev tokens, public key and users.")
    ap.add_argument("--out", default="out/dev")
    ap.add_argument("--users", type=int, default=None,
                    help="number of generated dev users (default: the named DEV_USERS)")
    args = ap.parse_args(argv)
    users = make_users(args.users)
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
        for user_id, info in users.items()
    }
    (out / "dev_public.txt").write_bytes(public_pem)
    (out / "tokens.json").write_text(json.dumps(tokens, indent=2) + "\n")
    (out / "users.json").write_text(json.dumps(users, indent=2) + "\n")
    print(f"wrote dev_public.txt, tokens.json and users.json to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
