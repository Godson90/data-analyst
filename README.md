# State Audit Analytics

Fraud and improper-payment analytics for a State Auditor's office:
deterministic detection rules plus a secure case API. Findings use neutral,
non-accusatory language and always carry evidence ids.

See `docs/architecture.md` for the design and `docs/threat-model.md` for the threat model.

## Development

```
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
.venv/bin/ruff check .
```
