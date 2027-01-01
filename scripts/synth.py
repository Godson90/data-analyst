"""Deterministic synthetic dataset with injected, labelled test cases."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

FIRST = ["Alma", "Brent", "Carla", "Dev", "Elena", "Frank", "Gita", "Hugo", "Ines", "Jamal",
         "Kira", "Liam", "Mona", "Nate", "Olga", "Pablo", "Quinn", "Rosa", "Sam", "Tara"]
LAST = ["Abbott", "Brooks", "Chen", "Diaz", "Ellis", "Foster", "Grant", "Hayes", "Ito",
        "Jones", "Kumar", "Lopez", "Meyer", "Nolan", "Ortiz", "Patel", "Reed", "Singh",
        "Turner", "Wu"]
BIZ = ["Supply", "Services", "Consulting", "Industries", "Partners", "Logistics", "Systems",
       "Maintenance", "Group", "Solutions"]
STREETS = ["Main St", "Oak Ave", "Maple St", "Cedar Ave", "Pine St", "Lake Ave", "Hill St"]
AGENCIES = ["DOT", "DHS", "DOE", "DOH", "DPS", "DNR", "DOC", "DOR"]
START = date(2025, 1, 1)
PAY_COLS = ["payment_id", "vendor_id", "invoice_no", "invoice_date", "pay_date", "amount",
            "agency", "po_id", "cardholder_id"]


class _Gen:
    def __init__(self, seed: int) -> None:
        self.rng = np.random.default_rng(seed)
        self.vendors: list[dict] = []
        self.employees: list[dict] = []
        self.exclusions: list[dict] = []
        self.payments: list[dict] = []
        self.truth: list[tuple[str, list[str]]] = []
        self._inv = 100000
        self._uniq = 0

    def pick(self, seq):
        return seq[int(self.rng.integers(len(seq)))]

    def uniq(self) -> int:
        self._uniq += 1
        return self._uniq

    def day(self, lo: int = 0, hi: int = 330) -> date:
        return START + timedelta(days=int(self.rng.integers(lo, hi)))

    def cents(self, lo: float, hi: float) -> str:
        return f"{int(self.rng.integers(int(lo * 100), int(hi * 100))) / 100:.2f}"

    def contact(self) -> dict:
        n = self.uniq()
        return {
            "address": f"{100 + n} {self.pick(STREETS)}",
            "bank_account": f"{200000000 + n * 7919}",
            "phone": f"555-{(n * 37) % 900 + 100:03d}-{n % 10000:04d}",
        }

    def vendor(self, **over) -> str:
        n = self.uniq()
        vid = f"V{len(self.vendors) + 1:05d}"
        row = {"vendor_id": vid, "name": f"{self.pick(LAST)} {self.pick(BIZ)} {n}",
               "tin": f"{10 + n % 80}-{3000000 + n * 13:07d}", **self.contact()}
        row.update(over)
        self.vendors.append(row)
        return vid

    def employee(self, **over) -> str:
        eid = f"E{len(self.employees) + 1:05d}"
        row = {"employee_id": eid, "name": f"{self.pick(FIRST)} {self.pick(LAST)}",
               **self.contact()}
        row.update(over)
        self.employees.append(row)
        return eid

    def pay(self, vid, inv, pay_date, amount, agency=None, po=None, card=None) -> str:
        pid = f"P{len(self.payments) + 1:06d}"
        self.payments.append({
            "payment_id": pid, "vendor_id": vid, "invoice_no": inv,
            "invoice_date": (pay_date - timedelta(days=int(self.rng.integers(1, 30)))).isoformat(),
            "pay_date": pay_date.isoformat(), "amount": amount,
            "agency": agency or self.pick(AGENCIES), "po_id": po, "cardholder_id": card,
        })
        return pid

    def new_inv(self) -> str:
        self._inv += int(self.rng.integers(1, 5))
        return f"INV-{self._inv:08d}" if self.rng.random() < 0.5 else str(self._inv)

    def background(self, n_payments: int) -> None:
        vids = []
        for i in range(150):
            v = self.vendor()
            vids.append(v)
            row = self.vendors[-1]
            # Null-safety: some background vendors lack identifiers.
            if i % 10 == 0:
                row["tin"] = None
            if i % 7 == 0:
                row["bank_account"] = None
            if i % 9 == 0:
                row["address"] = None
            if i % 11 == 0:
                row["phone"] = None
        for i in range(60):
            self.employee()
            row = self.employees[-1]
            if i % 6 == 0:
                row["bank_account"] = None
            if i % 8 == 0:
                row["address"] = None
            if i % 5 == 0:
                row["phone"] = None
        for i in range(30):
            n = self.uniq()
            self.exclusions.append({
                "source": self.pick(["OIG-LEIE", "SAM", "STATE-DEBAR"]),
                "name": f"Barred {self.pick(LAST)} {n}",
                "tin": None if i % 5 == 0 else f"{90 + n % 9}-{7000000 + n * 11:07d}",
                "excluded_on": (date(2024, 1, 1) + timedelta(days=int(self.rng.integers(0, 300)))
                                ).isoformat(),
            })
        for _ in range(n_payments):
            card = f"C{int(self.rng.integers(1, 40)):03d}" if self.rng.random() < 0.2 else None
            po = f"PO{int(self.rng.integers(1, 10**6)):06d}" if self.rng.random() < 0.5 else None
            amt = self.cents(20, 2500) if self.rng.random() < 0.97 else self.cents(5000, 40000)
            self.pay(self.pick(vids), self.new_inv(), self.day(), amt, po=po, card=card)

    def inject(self) -> None:
        for i in range(25):
            v = self.vendor()
            amt = self.cents(500, 4500)
            d1 = self.day(0, 250)
            d2 = d1 + timedelta(days=int(self.rng.integers(1, 80)))
            n = int(self.rng.integers(10000, 99999))
            a, b = (f"INV-{n:05d}", str(n)) if i % 2 else (f"INV-{n:05d}", f"INV-{n:05d}")
            ids = [self.pay(v, a, d1, amt), self.pay(v, b, d2, amt)]
            if i % 5 == 0:
                ids.append(self.pay(v, f"inv {n}", d2, amt))
            self.truth.append(("DUP_PAY", ids))
        for i in range(10):
            v = self.vendor()
            agency = self.pick(AGENCIES)
            card = f"C9{i:02d}" if i % 2 == 0 else None
            while True:
                k = int(self.rng.integers(2, 5))
                amts = [float(self.cents(1300 if k > 2 else 2600, 4900)) for _ in range(k)]
                if sum(amts) >= 5000:
                    break
            d0 = self.day(0, 300)
            ids = [self.pay(v, self.new_inv(), d0 + timedelta(days=int(self.rng.integers(0, 7))),
                            f"{a:.2f}", agency=agency, card=card) for a in amts]
            self.truth.append(("SPLIT_PO", ids))
        for i in range(5):
            shared = self.contact()
            kind = ("bank_account", "address", "phone")[i % 3]
            vend = self.vendor(**{kind: shared[kind]})
            self.employee(**{kind: shared[kind]})
            ids = [self.pay(vend, self.new_inv(), self.day(), self.cents(300, 3000))
                   for _ in range(2)]
            self.truth.append(("VEND_EMP", ids))
        for i in range(5):
            tin = f"98-{5000000 + i * 17:07d}"
            vend = self.vendor(tin=tin)
            self.exclusions.append({
                "source": self.pick(["OIG-LEIE", "SAM", "STATE-DEBAR"]),
                "name": self.vendors[-1]["name"], "tin": tin,
                "excluded_on": date(2024, 6, 1 + i).isoformat(),
            })
            ids = [self.pay(vend, self.new_inv(), self.day(), self.cents(300, 3000))
                   for _ in range(2)]
            self.truth.append(("EXCL_MATCH", ids))
        for _ in range(20):
            v = self.vendor()
            amt = self.cents(100, 4000)
            inv = self.new_inv()
            d = self.day(0, 300)
            ids = [self.pay(v, inv, d, amt),
                   self.pay(v, inv, d + timedelta(days=int(self.rng.integers(1, 20))), f"-{amt}")]
            self.truth.append(("REVERSAL_NOT_FLAGGED", ids))


def generate(seed: int = 7, n_payments: int = 5000) -> dict[str, pd.DataFrame]:
    g = _Gen(seed)
    g.background(n_payments)
    g.inject()
    return {
        "payments": pd.DataFrame(g.payments, columns=PAY_COLS),
        "vendors": pd.DataFrame(g.vendors),
        "employees": pd.DataFrame(g.employees),
        "exclusions": pd.DataFrame(g.exclusions),
        "truth": pd.DataFrame(
            [(r, ",".join(ids)) for r, ids in g.truth], columns=["rule_id", "payment_ids"]
        ),
    }


def control_totals(data: dict[str, pd.DataFrame]) -> dict[str, dict]:
    """Per input table: row count and, where there is an amount column, its decimal sum."""
    out: dict[str, dict] = {}
    for name in ("payments", "vendors", "employees", "exclusions"):
        df = data[name]
        total = None
        if name == "payments":
            amounts = [Decimal(a) for a in df["amount"].dropna()]
            total = f"{sum(amounts, Decimal(0)):.2f}"
        out[name] = {"rows": len(df), "amount_total": total}
    return out


MANIFEST_FILE = "generator_manifest.json"


_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def _git_short_sha() -> str:
    # Container images have no .git: CI bakes the commit in as APP_GIT_SHA (as detection/run.py).
    baked = os.environ.get("APP_GIT_SHA", "")
    if _FULL_SHA.fullmatch(baked):
        return baked[:7]
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], check=False,
                           capture_output=True, text=True, timeout=10, cwd=Path(__file__).parent)
        return r.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def write_generator_manifest(out: Path, *, name: str, seed: int | None,
                             row_counts: dict[str, int]) -> None:
    """Write ``generator_manifest.json``: generator, version (git short SHA), seed, row counts
    and the SHA-256 of every other file in ``out`` (rerun after adding files to the directory)."""
    out = Path(out)
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())
             if p.is_file() and p.name not in (MANIFEST_FILE, "attestation.json")}
    (out / MANIFEST_FILE).write_text(json.dumps(
        {"generator": name, "version": _git_short_sha(), "seed": seed,
         "row_counts": row_counts, "file_sha256": files}, sort_keys=True, indent=2) + "\n")


def write_dataset(data: dict[str, pd.DataFrame], out: Path, *, seed: int | None = None) -> None:
    """Write every table as CSV plus ``control_totals.json`` and the generator manifest."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in data.items():
        df.to_csv(out / f"{name}.csv", index=False)
    (out / "control_totals.json").write_text(
        json.dumps(control_totals(data), sort_keys=True, indent=2) + "\n")
    write_generator_manifest(out, name="scripts.synth", seed=seed,
                             row_counts={k: len(v) for k, v in data.items()})


def attest_outputs(out: Path, docs_out: Path | None = None) -> dict:
    """Attest the generated files and write ``attestation.json`` into ``out``.

    Raises ``RuntimeError`` (after writing the failed attestation) if any check finds anything.
    Call after every file has been written; loaders refuse data without a passing attestation.
    """
    from common.attestation import ATTESTATION_FILE
    from scripts.attest_synthetic import attest, write_attestation

    att = attest(out, docs_out)
    write_attestation(att, Path(out) / ATTESTATION_FILE)
    if docs_out is not None:  # the document loader looks beside the documents
        write_attestation(att, Path(docs_out) / ATTESTATION_FILE)
    if not att["passed"]:
        raise RuntimeError(f"synthetic-data attestation failed: {len(att['findings'])} finding(s)")
    return att


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/synth")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--payments", type=int, default=5000, help="background payment rows")
    ap.add_argument("--docs-out", default=None,
                    help="also write invoice PDFs here (and truth_documents.csv under --out)")
    args = ap.parse_args(argv)
    out = Path(args.out)
    data = generate(args.seed, args.payments)
    write_dataset(data, out, seed=args.seed)
    docs_out = Path(args.docs_out) if args.docs_out else None
    if docs_out:
        from scripts.synth_docs import generate_documents

        truth_docs = generate_documents(data, seed=args.seed, out_dir=docs_out)
        truth_docs.to_csv(out / "truth_documents.csv", index=False)
        write_generator_manifest(out, name="scripts.synth", seed=args.seed,
                                 row_counts={k: len(v) for k, v in data.items()})
    attest_outputs(out, docs_out)


if __name__ == "__main__":
    main()
