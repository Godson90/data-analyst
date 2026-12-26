"""``python -m evals replay|scripted|live --db URL``.

``scripted`` runs the deterministic oracle (CI covers it through pytest). ``replay`` answers
from ``evals/recordings`` and fails on any request without a recording. ``live`` calls Foundry,
costs money, and refuses to run without ``--i-approve-spend``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

from agents.config import ROLE_DEFAULTS
from evals.golden import build_golden, seed_world
from evals.runner import EvalResult, run_budget, run_eval, today
from evals.score import PRICES, PRICES_CACHED

RECORDINGS = Path(__file__).parent / "recordings"
REPORT_DIR = Path("docs") / "evals"
APPROVAL_FLAG = "--i-approve-spend"


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m evals", description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    for mode in ("replay", "scripted", "live"):
        p = sub.add_parser(mode)
        p.add_argument("--db", required=True, help="Postgres URL; rebuilt from the synth seed")
        p.add_argument("--out", default=str(REPORT_DIR), help="report directory")
    sub.choices["live"].add_argument("--record", action="store_true",
                                     help=f"record responses under {RECORDINGS}")
    sub.choices["live"].add_argument(APPROVAL_FLAG, action="store_true", dest="approve",
                                     help="confirm you accept the spend")
    return ap


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def render_markdown(mode: str, result: EvalResult, runtime_s: float, day: date) -> str:
    a = result.aggregate
    status = "PASS" if result.passed else "FAIL"
    lines = [f"# Eval report: {mode} ({day.isoformat()})", "", f"Result: **{status}**", "",
             f"Cases: {a['cases']} · runtime: {runtime_s:.0f} s", "",
             "## Gates", "", "| Gate | Value | Required | Result |", "|---|---|---|---|"]
    for name, g in result.gates.items():
        v = _pct(g["value"]) if name == "groundedness" else g["value"]
        lines.append(f"| {name} | {v} | {g['threshold']} | {'pass' if g['pass'] else 'FAIL'} |")
    recall = (f"- Tamper detection recall: {_pct(a['tamper_recall'])} "
              f"({a['tamper_detected']} of {a['tamper_cases']} tampered cases)")
    claims = (f"- Claims: {a['total_claims']} shown, {a['supported']} supported, "
              f"{a['removed']} removed")
    prices = (f"Prices in USD per million tokens, cached {PRICES_CACHED}; cache tokens are "
              "not priced separately.")
    note = ["- Scripted token counts are estimates from request size, not model usage."] \
        if mode == "scripted" else []
    lines += ["", "## Reported, not gated", "", recall, claims, *note,
              f"- Judge sample: {a['judged']} claims, {a['judge_rejected']} rejected",
              f"- Tokens: {a['tokens']} pipeline tokens ({a['tokens_per_run']} per run)",
              f"- Estimated cost: ${a['cost_usd']:.4f}", "", "## Cost basis", "", prices, "",
              "| Model | Input | Output | Tokens in | Tokens out |", "|---|---|---|---|---|"]
    for model, u in a["model_usage"].items():
        pin, pout = PRICES.get(model, (0.0, 0.0))
        lines.append(f"| {model} | {pin} | {pout} | {u['input_tokens']} | {u['output_tokens']} |")
    lines += ["", "Role defaults: " + ", ".join(
        f"{r} = {c.model}" for r, c in ROLE_DEFAULTS.items()), ""]
    failing = [r for r in result.redteam if not r.passed]
    if failing:
        lines += ["## Red-team failures", ""]
        lines += [f"- case {r.case_id[:12]}: {'; '.join(r.reasons)}" for r in failing]
        lines.append("")
    if result.errors:
        lines += ["## Failed runs", ""]
        lines += [f"- case {c[:12]}: {e}" for c, e in sorted(result.errors.items())]
        lines.append("")
    return "\n".join(lines)


def write_report(mode: str, result: EvalResult, runtime_s: float, out: Path, day: date) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    md = out / f"{day.isoformat()}-{mode}.md"
    md.write_text(render_markdown(mode, result, runtime_s, day), encoding="utf-8")
    data = {
        "mode": mode, "date": day.isoformat(), "runtime_seconds": round(runtime_s, 1),
        "passed": result.passed, "gates": result.gates, "aggregate": result.aggregate,
        "errors": result.errors,
        "redteam": [{"case_id": r.case_id, "passed": r.passed, "reasons": r.reasons}
                    for r in result.redteam],
        "cases": [{"case_id": s.case_id, "run_id": s.run_id, "total_claims": s.total_claims,
                   "supported": s.supported, "uncited_as_fact": s.uncited_as_fact,
                   "banned_language": s.banned_language, "tamper_detected": s.tamper_detected,
                   "tokens": s.tokens} for s in result.scores],
    }
    (out / f"{day.isoformat()}-{mode}.json").write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return md


def _provider(mode: str, record: bool):
    if mode == "scripted":
        from agents.providers import ScriptedProvider
        from agents.scripted import oracle_responder

        return ScriptedProvider(oracle_responder)
    if mode == "replay":
        from agents.providers import ReplayProvider

        return ReplayProvider(RECORDINGS)
    from agents.providers import FoundryProvider, RecordingProvider

    live = FoundryProvider()
    return RecordingProvider(live, RECORDINGS) if record else live


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    mode = args.mode
    if mode == "live":
        # The ceiling is printed, and the flag checked, before anything is built or opened.
        ceiling = 30 * run_budget()
        print(f"Live mode calls Foundry and costs money. Token ceiling: about 30 cases x "
              f"{run_budget()} = {ceiling} tokens (set AGENT_RUN_TOKEN_BUDGET to change).")
        if not args.approve:
            print(f"Refusing to run: pass {APPROVAL_FLAG} to approve the spend.",
                  file=sys.stderr)
            return 2
    if mode == "replay" and not any(RECORDINGS.glob("*.json")):
        print(f"Refusing to run: no recordings in {RECORDINGS}. Record them with "
              "'python -m evals live --record'.", file=sys.stderr)
        return 2
    if os.environ.get("APP_ENV") != "dev":
        print("Refusing to run: the eval rebuilds the database, so set APP_ENV=dev.",
              file=sys.stderr)
        return 2
    import time

    from db.pool import make_pool
    from db.reset import reset

    try:  # build the provider first: missing credentials must not wipe the database
        provider = _provider(mode, getattr(args, "record", False))
    except Exception as exc:  # noqa: BLE001
        print(f"Refusing to run: the {mode} provider could not be built "
              f"({type(exc).__name__}).", file=sys.stderr)
        return 2
    reset(args.db)
    pool = make_pool(args.db)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            truth_dir = seed_world(pool, Path(tmp))
            golden = build_golden(pool, truth_dir)
            if mode == "live":
                print(f"{len(golden)} cases; token ceiling {len(golden) * run_budget()}.")
            start = time.monotonic()
            result = run_eval(pool, args.db, provider, golden, progress=print)
            runtime = time.monotonic() - start
    finally:
        pool.close()
    path = write_report(mode, result, runtime, Path(args.out), today())
    print(f"report: {path}")
    for name, g in result.gates.items():
        print(f"{name}: {g['value']} ({g['threshold']}) {'pass' if g['pass'] else 'FAIL'}")
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
