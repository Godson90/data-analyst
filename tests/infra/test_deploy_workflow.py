"""Static checks of the pilot deploy workflow, parameter file and start/stop scripts.

These read files only (no Azure CLI), so they run in the normal pytest suite.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"
PARAMS = ROOT / "infra" / "main.parameters.pilot.json"
SHA_REF = re.compile(r"^[\w.\-]+/[\w.\-/]+@[0-9a-f]{40}$")
SECURE = {"authSecret", "entraWebClientSecret", "tlsCert"}


def _wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _triggers(wf: dict) -> dict:
    return wf.get("on", wf.get(True))  # PyYAML reads the bare key `on` as boolean True


def _steps(job: dict) -> list[dict]:
    return job["steps"]


def test_only_manual_dispatch_with_a_ref_input():
    trig = _triggers(_wf())
    assert set(trig) == {"workflow_dispatch"}
    inputs = trig["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"ref"}
    assert inputs["ref"]["default"] == "main"


def test_permissions_are_oidc_and_read_only():
    wf = _wf()
    perms = wf["permissions"]
    assert perms["id-token"] == "write"
    assert perms["contents"] == "read"
    assert perms["attestations"] == "read"
    assert "write" not in {v for k, v in perms.items() if k != "id-token"}
    for job in wf["jobs"].values():
        assert (
            "contents" not in job.get("permissions", {})
            or job["permissions"]["contents"] != "write"
        )


def test_deploy_is_gated_by_the_pilot_environment_and_plan_is_not():
    jobs = _wf()["jobs"]
    assert set(jobs) == {"plan", "deploy"}
    assert jobs["deploy"]["environment"] == "pilot"
    assert jobs["deploy"]["needs"] == "plan"
    # plan reads its own variables/secrets from an ungated environment so reviewers only gate deploy
    assert jobs["plan"]["environment"] == "pilot-plan"


def test_every_action_is_pinned_to_a_commit_sha():
    uses = [s["uses"] for j in _wf()["jobs"].values() for s in _steps(j) if "uses" in s]
    assert uses
    for u in uses:
        assert SHA_REF.match(u), u
    text = WORKFLOW.read_text()
    for line in text.splitlines():
        if "uses:" in line:
            assert re.search(r"#\s*v\d", line), f"missing version comment: {line}"


def test_secrets_appear_only_in_the_what_if_and_create_steps():
    wf = _wf()
    allowed = {"plan": {"What-if"}, "deploy": {"Create deployment"}}
    for jname, job in wf["jobs"].items():
        for step in _steps(job):
            blob = json.dumps(step)
            if "secrets." in blob:
                assert step["name"] in allowed[jname], (jname, step["name"])
                assert "secrets." not in step.get("run", ""), "secrets only via env:"
    assert "secrets." not in json.dumps({k: v for k, v in wf.items() if k != "jobs"})
    names = {
        s["name"] for j in wf["jobs"].values() for s in _steps(j) if "secrets." in json.dumps(s)
    }
    assert names == {"What-if", "Create deployment"}


def test_secure_values_are_never_echoed():
    for line in WORKFLOW.read_text().splitlines():
        if re.search(r"\becho\b|\bprintf\b", line):
            assert not re.search(
                r"AUTH_SECRET|ENTRA_WEB_CLIENT_SECRET|TLS_CERT_PFX_BASE64", line
            ), line


def test_plan_never_creates_and_deploy_creates_once():
    jobs = _wf()["jobs"]
    plan_runs = "\n".join(s.get("run", "") for s in _steps(jobs["plan"]))
    assert "deployment group create" not in plan_runs
    assert "deployment group what-if" in plan_runs
    deploy_runs = "\n".join(s.get("run", "") for s in _steps(jobs["deploy"]))
    assert deploy_runs.count("deployment group create") == 1
    assert "what-if" not in deploy_runs


def test_plan_refuses_unreplaced_placeholders_before_anything_else_runs():
    steps = _steps(_wf()["jobs"]["plan"])
    idx = next(i for i, s in enumerate(steps) if "REPLACE-" in s.get("run", ""))
    assert idx <= 1  # after checkout only
    assert "exit 1" in steps[idx]["run"]
    assert not any("uses" in s and "login" in s["uses"] for s in steps[:idx])


def test_deploy_uses_the_digests_resolved_by_plan():
    jobs = _wf()["jobs"]
    assert "images" in jobs["plan"]["outputs"]
    deploy = json.dumps(jobs["deploy"])
    assert "needs.plan.outputs.images" in deploy
    assert "imagetools" not in deploy
    plan_runs = "\n".join(s.get("run", "") for s in _steps(jobs["plan"]))
    assert "gh attestation verify" in plan_runs
    assert "-R Godson90/data-analyst" in plan_runs


def test_deploy_runs_bootstrap_then_waits_for_health():
    runs = "\n".join(s.get("run", "") for s in _steps(_wf()["jobs"]["deploy"]))
    assert "az containerapp job start" in runs
    assert runs.index("job start") > runs.index("deployment group create")
    assert "/healthz" in runs
    assert "pilot-load" not in runs


def test_pilot_parameters_are_placeholders_and_hold_no_secure_values():
    params = json.loads(PARAMS.read_text())["parameters"]
    assert not SECURE & set(params)
    assert params["location"]["value"] == "eastus"
    assert params["env"]["value"] == "pilot"
    assert params["prefix"]["value"] == "saa"
    assert "foundryHost" not in params
    user_values = [
        "postgresAdminObjectId",
        "postgresAdminName",
        "alertEmail",
        "publicHostName",
        "dnsLabel",
        "foundryResourceEndpoint",
        "entraTenantId",
        "entraApiAudience",
        "entraApiScope",
        "entraWebClientId",
        "userDirectoryJson",
        "budgetStartDate",
        "runTokenKeyExpiry",
    ]
    for name in user_values:
        assert str(params[name]["value"]).startswith("REPLACE-"), name
    for role, dep in params["foundryDeployments"]["value"].items():
        assert dep.startswith("REPLACE-"), role


def test_main_parameters_json_uses_the_commercial_region():
    p = json.loads((ROOT / "infra" / "main.parameters.json").read_text())["parameters"]
    assert p["location"]["value"] == "eastus"
    assert "foundryHost" not in p


def test_psrule_parameters_cover_every_required_parameter_with_fakes():
    ps = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())["parameters"]
    assert "foundryHost" not in ps
    pilot = json.loads(PARAMS.read_text())["parameters"]
    assert (set(pilot) | SECURE) <= set(ps)


def _run(script: str, *args: str, tmp_path: Path) -> subprocess.CompletedProcess:
    """Run a script with stub az/pwsh that record any call; dry-run must make none."""
    marker = tmp_path / "called"
    for tool in ("az", "pwsh"):
        stub = tmp_path / tool
        stub.write_text(f'#!/bin/sh\necho "{tool} $@" >> "{marker}"\nexit 1\n')
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    out = subprocess.run(
        ["bash", str(ROOT / "scripts" / "azure" / script), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert not marker.exists(), marker.read_text()
    return out


def test_stop_and_start_scripts_dry_run_makes_no_azure_call(tmp_path):
    for script, needle in (("pilot-stop.sh", "stop"), ("pilot-start.sh", "start")):
        res = _run(script, "rg-dummy", "--dry-run", tmp_path=tmp_path)
        assert res.returncode == 0, res.stderr
        assert "agw-saa-pilot" in res.stdout
        assert "afw-saa-pilot" in res.stdout
        assert needle in res.stdout
        assert "rg-dummy" in res.stdout


def test_scripts_require_a_resource_group_and_state_who_runs_them(tmp_path):
    for script in ("pilot-stop.sh", "pilot-start.sh"):
        text = (ROOT / "scripts" / "azure" / script).read_text()
        assert "set -euo pipefail" in text
        assert "Claude never runs" in text
        assert _run(script, tmp_path=tmp_path).returncode != 0
