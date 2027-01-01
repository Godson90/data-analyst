"""Fixtures for the infra property tests (compiled ARM of infra/main.bicep).

Skipped unless RUN_INFRA_TESTS=1 (except test_deploy_workflow.py, which needs no Azure CLI): they need the Azure CLI with Bicep (local compile only, no
subscription), which the normal python CI job and local suites do not have.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NESTED = "Microsoft.Resources/deployments"


def pytest_collection_modifyitems(config, items):
    if os.environ.get("RUN_INFRA_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="set RUN_INFRA_TESTS=1 to run the infra ARM tests")
    for item in items:
        path = Path(str(item.fspath))
        if path.name == "test_deploy_workflow.py":
            continue  # reads files only (no Azure CLI), so it runs in the normal suite
        if path.is_relative_to(Path(__file__).parent):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def arm() -> dict:
    out = subprocess.run(
        ["az", "bicep", "build", "--file", str(ROOT / "infra" / "main.bicep"), "--stdout"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


def _walk(template: dict):
    res = template.get("resources", [])
    if isinstance(res, dict):  # languageVersion 2.0 templates key resources by symbolic name
        res = list(res.values())
    for r in res:
        yield r
        if r.get("type") == NESTED:
            inner = r.get("properties", {}).get("template")
            if inner:
                yield from _walk(inner)


def resources(arm: dict, type_: str) -> list[dict]:
    """Every resource of `type_` in the template, including inside nested deployments."""
    want = type_.lower()
    return [r for r in _walk(arm) if r.get("type", "").lower() == want]
