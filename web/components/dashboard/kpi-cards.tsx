import { confirmRateLabel } from "@/lib/charts";
import { safeMoney } from "@/lib/format";
import type { Stats } from "@/lib/api";
import { ExposureTrend } from "./exposure-trend";

const BIG = "text-2xl font-semibold tabular-nums";

export function AmountAtRiskKpi({ totals, monthly }: { totals: Stats["totals"]; monthly: Stats["monthly"] }) {
  return (
    <div className="space-y-1">
      <p className={BIG}>{safeMoney(totals.amount_at_risk)}</p>
      {monthly.length > 1 ? (
        <ExposureTrend data={monthly} compact />
      ) : (
        <p className="text-xs text-muted-foreground">Open and follow-up cases</p>
      )}
    </div>
  );
}

export function OpenCasesKpi({ totals }: { totals: Stats["totals"] }) {
  return <p className={BIG}>{totals.by_state.open + totals.by_state.needs_follow_up}</p>;
}

export function ConfirmRateKpi({ totals }: { totals: Stats["totals"] }) {
  const rate = totals.confirm_rate;
  const pct = rate === null ? 0 : Math.round(rate * 100);
  return (
    <div className="space-y-2">
      <p className={BIG}>{confirmRateLabel(rate)}</p>
      <div
        role="progressbar"
        aria-label="Confirm rate"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        className="h-1.5 rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-chart-2" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export function ReferralsKpi({ totals }: { totals: Stats["totals"] }) {
  const confirmed =
    totals.by_state.confirmed + (totals.by_state.referral_pending_second ?? 0) + totals.by_state.referral_approved;
  return (
    <p>
      <span className={BIG}>{totals.referrals_approved}</span>{" "}
      <span className="text-sm text-muted-foreground">of {confirmed} confirmed</span>
    </p>
  );
}
