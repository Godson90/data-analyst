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
