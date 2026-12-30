import json

import jwt

from scripts.dev_tokens import AUDIENCE, DEV_USERS, ISSUER, main


def test_dev_tokens_writes_files_and_tokens_verify(tmp_path):
    out = tmp_path / "dev"
    assert main(["--out", str(out)]) == 0
    public = (out / "dev_public.txt").read_text()
    tokens = json.loads((out / "tokens.json").read_text())
    assert json.loads((out / "users.json").read_text()) == DEV_USERS
    assert set(tokens) == set(DEV_USERS)
    for user_id, tok in tokens.items():
        claims = jwt.decode(tok, public, algorithms=["RS256"], audience=AUDIENCE, issuer=ISSUER)
        assert claims["sub"] == claims["oid"] == user_id
        assert claims["scp"] == "access_as_user"
        assert claims["roles"] == DEV_USERS[user_id]["roles"]
        assert claims["exp"] - claims["iat"] == 28800


def test_dev_tokens_never_writes_private_key(tmp_path, capsys):
    out = tmp_path / "dev"
    main(["--out", str(out)])
    for f in out.iterdir():
        assert "PRIVATE KEY" not in f.read_text()
    assert "PRIVATE KEY" not in capsys.readouterr().out


def test_make_users_default_is_dev_users():
    from scripts.dev_tokens import make_users

    assert make_users() == DEV_USERS


def test_dev_users_allow_two_signoffs_besides_a_confirming_supervisor():
    supervisors = [u for u, info in DEV_USERS.items() if info["roles"] == ["supervisor"]]
    assert len(supervisors) >= 3
    assert any(info["roles"] == ["qa"] for info in DEV_USERS.values())


def test_make_users_300_split():
    from collections import Counter

    from scripts.dev_tokens import make_users

    users = make_users(300)
    assert len(users) == 300
    roles = Counter(u["roles"][0] for u in users.values())
    assert roles == {"auditor": 240, "supervisor": 39, "oversight": 21}
    for user_id, info in users.items():
        assert user_id.startswith(info["roles"][0] + "-")
        assert len(info["roles"]) == 1
        assert info["display_name"]
    assert "auditor-001" in users and "auditor-240" in users
    assert "supervisor-039" in users and "oversight-021" in users
    assert make_users(300) == users  # deterministic


def test_dev_tokens_users_flag(tmp_path):
    out = tmp_path / "dev"
    assert main(["--out", str(out), "--users", "50"]) == 0
    assert len(json.loads((out / "tokens.json").read_text())) == 50
