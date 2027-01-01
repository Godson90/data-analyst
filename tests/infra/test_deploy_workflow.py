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


def test_only_the_deploy_job_reads_secrets_and_only_in_the_create_step():
    wf = _wf()
    # the plan job holds no credential; its only secret is the (masked) parameters blob
    plan_secrets = set(re.findall(r"secrets\.(\w+)", json.dumps(wf["jobs"]["plan"])))
    assert plan_secrets == {"PILOT_PARAMETERS_B64"}
    assert "secrets." not in json.dumps({k: v for k, v in wf.items() if k != "jobs"})
    holders = [s["name"] for s in _steps(wf["jobs"]["deploy"]) if "secrets." in json.dumps(s)]
    assert holders == ["Render parameters and verify they match the plan", "Create deployment"]
    render = next(s for s in _steps(wf["jobs"]["deploy"]) if "render-pilot-params.sh" in s.get("run", ""))
    assert set(re.findall(r"secrets\.(\w+)", json.dumps(render))) == {"PILOT_PARAMETERS_B64"}
    for step in _steps(wf["jobs"]["deploy"]):
        assert "secrets." not in step.get("run", ""), "secrets only via env:"


def test_header_documents_separate_plan_identity_and_main_only_environments():
    header = "\n".join(ln for ln in WORKFLOW.read_text().splitlines() if ln.startswith("#"))
    assert "separate" in header and "identity" in header
    assert "Reader" in header and "Microsoft.Resources/deployments/whatIf/action" in header
    assert "deployment branch" in header and "main" in header
    assert "required reviewers" in header.lower()


def test_what_if_runs_read_only_with_dummy_secure_values():
    plan = "\n".join(s.get("run", "") for s in _steps(_wf()["jobs"]["plan"]))
    assert "--validation-level ProviderNoRbac" in plan
    assert "dummy" in plan.lower()


def test_attestation_is_bound_to_this_repos_ci_build_of_this_commit():
    plan = "\n".join(s.get("run", "") for s in _steps(_wf()["jobs"]["plan"]))
    assert "--signer-workflow Godson90/data-analyst/.github/workflows/ci.yml" in plan
    assert '--source-digest "$commit"' in plan


def test_secure_values_are_not_passed_as_argv_and_no_run_uses_inputs():
    text = WORKFLOW.read_text()
    assert not re.search(r"\b(authSecret|entraWebClientSecret|tlsCert)=", text)
    for job in _wf()["jobs"].values():
        for step in _steps(job):
            assert "inputs." not in step.get("run", ""), step.get("name")


def test_wait_phases_have_separate_deadlines_and_fail_fast():
    run = "\n".join(s.get("run", "") for s in _steps(_wf()["jobs"]["deploy"]))
    for d in ("deadline=$((SECONDS + 1200))", "revision_deadline", "health_deadline"):
        assert d in run
    waits = run.split("revision_deadline", 1)[1]
    for state in ("Failed", "Degraded", "ActivationFailed"):
        assert state in waits
    assert "CNAME" in run
    # the per-app deadline is set inside the app loop, so one slow app cannot starve the next
    loop = run.split("for app in", 1)[1]
    assert loop.index("revision_deadline=$((SECONDS") < loop.index("while true")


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
    # the gate runs on the RENDERED file (committed placeholders + the environment variable)
    assert "render-pilot-params.sh" in steps[idx]["run"]
    assert 'grep -o \'REPLACE-[A-Za-z0-9-]*\' "$EFFECTIVE_PARAMS"' in steps[idx]["run"]
    assert steps[idx]["env"]["PILOT_PARAMETERS_B64"] == "${{ secrets.PILOT_PARAMETERS_B64 }}"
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
    # api (prod_app) refuses to start without a data extract, so the load runs before the app wait
    assert runs.index("-bootstrap") < runs.index("-pilot-load") < runs.index("for app in")
    assert "--args" not in runs  # --if-empty is in the job's own Bicep args (test_main_arm)


def test_what_if_and_create_use_the_same_rendered_parameters():
    jobs = _wf()["jobs"]
    text = WORKFLOW.read_text()
    assert "PARAMS_FILE" not in text and "main.parameters.pilot.json" not in text.split("jobs:")[1]
    assert jobs["plan"]["outputs"]["params_sha"] == "${{ steps.render.outputs.params_sha }}"
    deploy = _steps(jobs["deploy"])
    render = next(s for s in deploy if "render-pilot-params.sh" in s.get("run", ""))
    assert render["env"]["PLAN_PARAMS_SHA"] == "${{ needs.plan.outputs.params_sha }}"
    assert render["env"]["PILOT_PARAMETERS_B64"] == "${{ secrets.PILOT_PARAMETERS_B64 }}"
    assert 'if [ "$sha" != "$PLAN_PARAMS_SHA" ]' in render["run"] and "exit 1" in render["run"]
    # rendered before any Azure login or create
    names = [s.get("name", s.get("uses", "")) for s in deploy]
    assert names.index(render["name"]) < next(i for i, n in enumerate(names) if "login" in n)
    for job in jobs.values():
        runs = "\n".join(s.get("run", "") for s in _steps(job))
        assert runs.count('"@${EFFECTIVE_PARAMS}"') == 1
    assert "PILOT_PARAMETERS_B64" in "\n".join(
        ln for ln in text.splitlines() if ln.startswith("#"))


def test_parameters_never_travel_as_an_unmasked_variable_and_are_masked_in_both_jobs():
    text = WORKFLOW.read_text()
    assert "vars.PILOT_PARAMETERS_JSON" not in text
    assert "PILOT_PARAMETERS_JSON:" not in text  # no step env carries the decoded values
    for name in ("plan", "deploy"):
        render = next(s for s in _steps(_wf()["jobs"][name]) if "render-pilot-params.sh" in s.get("run", ""))
        assert render["env"]["PILOT_PARAMETERS_B64"] == "${{ secrets.PILOT_PARAMETERS_B64 }}"
        run = render["run"]
        assert "base64 -d" in run and "jq" in run and "::error::" in run
        assert "::add-mask::" in run
        # masks are registered after decoding and before the render script sees the values
        assert run.index("base64 -d") < run.index("::add-mask::") < run.index("render-pilot-params.sh")
        assert "set -x" not in run and "cat " not in run
        assert not re.search(r"echo[^\n]*\$\{?(PILOT_PARAMETERS_B64|decoded)", run)
    assert "set -x" not in text


def test_what_if_goes_to_a_file_and_only_a_summary_is_printed():
    plan = _steps(_wf()["jobs"]["plan"])
    step = next(s for s in plan if s.get("name") == "What-if")
    run = step["run"]
    assert '"$RUNNER_TEMP/whatif.json"' in run and "--no-pretty-print" in run
    assert re.search(r"--no-pretty-print[^\n]*>\s*\"\$RUNNER_TEMP/whatif.json\"", run)
    assert "changeType" in run and "resourceType" in run  # counts and type list only
    assert "cat whatif" not in run and 'cat "$RUNNER_TEMP/whatif.json' not in run
    assert "GITHUB_STEP_SUMMARY" in run
    # nothing prints resource ids/names: the id is only used to derive the type
    printed = [ln for ln in run.splitlines() if "resourceId" in ln]
    assert printed and all("capture" in ln or "split" in ln for ln in printed)
    assert not any("upload-artifact" in s.get("uses", "") for s in plan)
    assert "whatif.txt" not in WORKFLOW.read_text()


RENDER = ROOT / "scripts" / "azure" / "render-pilot-params.sh"


def _render(tmp_path, override, *, raw=None):
    out = tmp_path / "effective.json"
    env = {**os.environ,
           "PILOT_PARAMETERS_JSON": raw if raw is not None else json.dumps(override)}
    res = subprocess.run(["bash", str(RENDER), str(out)], capture_output=True, text=True,
                         env=env, check=False)
    return res, out


def test_render_overlays_the_variable_on_the_committed_placeholders(tmp_path):
    res, out = _render(tmp_path, {"parameters": {"alertEmail": {"value": "ops@example.invalid"},
                                                 "foundryDeployments": {"value": {"triage": "t"}}}})
    assert res.returncode == 0, res.stderr
    assert re.fullmatch(r"[0-9a-f]{64}", res.stdout.strip())
    assert "ops@example.invalid" not in res.stdout + res.stderr  # values are never printed
    rendered = json.loads(out.read_text())["parameters"]
    assert rendered["alertEmail"]["value"] == "ops@example.invalid"
    assert rendered["foundryDeployments"]["value"] == {"triage": "t"}
    assert rendered["prefix"]["value"] == "saa"  # untouched committed values stay
    assert rendered["postgresAdminName"]["value"].startswith("REPLACE-")  # not yet filled
    assert (out.stat().st_mode & 0o077) == 0
    again, _ = _render(tmp_path, {"parameters": {"alertEmail": {"value": "ops@example.invalid"},
                                                    "foundryDeployments": {"value": {"triage": "t"}}}})
    assert again.stdout == res.stdout  # deterministic, so plan and deploy hashes can match


def test_render_refuses_bad_or_dangerous_variables(tmp_path):
    ok = {"alertEmail": {"value": "x"}}
    for bad in ({"parameters": {"images": {"value": {}}}},
                {"parameters": {"authSecret": {"value": "x"}}},
                {"parameters": {"notAParameter": {"value": "x"}}},
                {"parameters": {"alertEmail": "x"}},
                {"alertEmail": "x"}):
        res, _ = _render(tmp_path, bad)
        assert res.returncode != 0, bad
    res, _ = _render(tmp_path, None, raw="not json")
    assert res.returncode != 0
    res, _ = _render(tmp_path, {"parameters": ok}, raw="")
    assert res.returncode != 0 and "PILOT_PARAMETERS_JSON" in res.stderr


def test_filled_local_parameter_files_are_git_ignored():
    res = subprocess.run(["git", "check-ignore", "-q", "infra/main.parameters.pilot.local.json"],
                         cwd=ROOT, check=False)
    assert res.returncode == 0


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
        "signerExpiry",
        "runTokenReaderRoleId",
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


def test_deploy_identity_has_no_role_definition_writer():
    for path in (
        WORKFLOW,
        ROOT / "docs" / "runbooks" / "pilot-deploy.md",
        ROOT / "docs" / "threat-model.md",
        ROOT / "docs" / "system-boundary.md",
    ):
        text = path.read_text()
        assert "roleDefinitions/write" not in text, path
        assert "role-definition writer" not in text, path


def test_images_publish_waits_for_every_gating_job():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    jobs = ci["jobs"]
    gates = {"python", "secrets", "codeql", "web", "infra", "sbom", "iac-scan"}
    assert gates <= set(jobs)
    assert gates <= set(jobs["images-publish"]["needs"])


def test_runbook_covers_package_visibility_parameters_and_role_rights():
    text = (ROOT / "docs" / "runbooks" / "pilot-deploy.md").read_text()
    assert "PILOT_PARAMETERS_JSON" not in text
    assert text.count("gh secret set PILOT_PARAMETERS_B64") == 2
    assert "--env pilot-plan" in text and "--env pilot " in text
    assert "tr -d '\\n'" in text and "identical" in text
    assert "Never commit the filled values" in text
    assert "docker manifest inspect" in text and "Change visibility" in text
    assert "User Access Administrator" in text
    assert "urllib.request.urlopen('https://example.com', timeout=10)" in text
    assert "curl -" not in text.split("Optional egress test", 1)[1].split("\n- [ ]", 1)[0]
    assert "commit it to `main`" not in text
