import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { fetchScannerDryRun } from "../api";
import type { ScannerDryRunResponse } from "../api";

interface ScannerSignal {
  netuid: number;
  name: string | null;
  price: number;
  pool_tao: number;
  pchg7: number | null;
  rchg7: number | null;
  range30: number | null;
  price_pct_of_ath: number | null;
  parabolic_score: number | null;
  flow_score: number | null;
  signals: string[];
  days_active: number | null;
}

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000/api/v1";

const BADGE: Record<string, string> = {
  A:  "bg-emerald-900 text-emerald-300 border border-emerald-700",
  B:  "bg-violet-900 text-violet-300 border border-violet-700",
  C:  "bg-orange-900 text-orange-300 border border-orange-700",
  C1: "bg-yellow-900 text-yellow-300 border border-yellow-700",
};

const SIGNAL_ORDER = ["A", "B", "C", "C1"];

function SignalBadge({ signal }: { signal: string }) {
  return (
    <span className={`px-1.5 py-0.5 rounded text-xs font-semibold ${BADGE[signal] ?? "bg-gray-800 text-gray-300"}`}>
      {signal}
    </span>
  );
}

function fmt(v: number | null, decimals = 1, suffix = "") {
  if (v == null) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(decimals)}${suffix}`;
}

function fmtPrice(v: number) {
  return v < 0.001 ? v.toExponential(2) : v.toPrecision(4);
}

function fmtPool(tao: number) {
  if (tao >= 1_000) return `${(tao / 1_000).toFixed(1)}k`;
  return tao.toFixed(0);
}

function fmtTao(v: number | null | undefined, decimals = 2) {
  if (v == null) return "—";
  return `${v.toFixed(decimals)} TAO`;
}

function ColTh({ label, tooltip }: { label: string; tooltip: string }) {
  return (
    <th className="py-3 px-3 text-right cursor-help" title={tooltip}>
      <span className="border-b border-dashed border-gray-600">{label}</span>
    </th>
  );
}

export function Scanner() {
  const [rows, setRows] = useState<ScannerSignal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dryRun, setDryRun] = useState<ScannerDryRunResponse | null>(null);
  const [dryRunError, setDryRunError] = useState<string | null>(null);
  const [filter, setFilter] = useState<string>("all");
  const navigate = useNavigate();

  useEffect(() => {
    let active = true;
    fetch(`${BASE}/scanner`)
      .then(r => r.ok ? r.json() : Promise.reject(r.status))
      .then(data => {
        if (!active) return;
        setRows(data);
        setLoading(false);
      })
      .catch(() => {
        if (!active) return;
        setError("Failed to load scanner data.");
        setLoading(false);
      });
    fetchScannerDryRun()
      .then(data => {
        if (!active) return;
        if (!data) {
          setDryRunError("Dry-run report unavailable.");
          return;
        }
        setDryRun(data);
      })
      .catch(() => {
        if (!active) return;
        setDryRunError("Dry-run report unavailable.");
      });
    return () => {
      active = false;
    };
  }, []);

  const visible = filter === "all"
    ? rows
    : rows.filter(r => r.signals.includes(filter));

  const newToday = visible.filter(r => r.days_active === 0);
  const hasScores = visible.some(r => r.parabolic_score != null || r.flow_score != null);

  return (
    <div className="max-w-[1920px] mx-auto px-4 py-8 text-white">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h1 className="text-xl font-semibold text-white">Live Signal Scanner</h1>
          <p className="text-xs text-gray-500 mt-1">
            Subnets currently meeting A / B / C / C1 entry criteria · refreshes on page load
          </p>
        </div>
        {!loading && !error && (
          <span className="text-sm text-gray-400">{visible.length} signal{visible.length !== 1 ? "s" : ""}</span>
        )}
      </div>

      <section className="mb-5 rounded-xl border border-gray-800 bg-gray-950/80">
        <div className="flex flex-col gap-3 border-b border-gray-800 px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <h2 className="text-sm font-semibold text-gray-100">Promoted insert dry-run</h2>
            <p className="mt-1 text-xs text-gray-500">
              What the scanner would add as tracked open trades. This view is read-only; inserts require the guarded CLI.
            </p>
          </div>
          {dryRun && (
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-full bg-gray-900 px-3 py-1 text-gray-300 ring-1 ring-gray-800">
                {dryRun.total_signal_rows} rows
              </span>
              <span className="rounded-full bg-emerald-950 px-3 py-1 text-emerald-300 ring-1 ring-emerald-800">
                {dryRun.would_insert_rows} pending
              </span>
              {dryRun.blocked_by_risk_rows > 0 && (
                <span className="rounded-full bg-red-950 px-3 py-1 text-red-300 ring-1 ring-red-800">
                  {dryRun.blocked_by_risk_rows} risk blocked
                </span>
              )}
              <span className="rounded-full bg-amber-950 px-3 py-1 text-amber-300 ring-1 ring-amber-800">
                {fmtTao(dryRun.required_tao)}
              </span>
            </div>
          )}
        </div>

        {dryRunError && !dryRun && (
          <div className="px-5 py-5 text-sm text-red-300">{dryRunError}</div>
        )}
        {!dryRunError && !dryRun && (
          <div className="px-5 py-5 text-sm text-gray-500">Loading dry-run report…</div>
        )}
        {dryRun && (
          <>
            <div className="grid grid-cols-1 gap-px bg-gray-800 md:grid-cols-4">
              <div className="bg-gray-950 px-5 py-4">
                <div className="text-xs text-gray-500">Would insert</div>
                <div className="mt-1 font-mono text-2xl text-emerald-300">{dryRun.would_insert_rows}</div>
              </div>
              <div className="bg-gray-950 px-5 py-4">
                <div className="text-xs text-gray-500">New / open capital</div>
                <div className="mt-1 font-mono text-2xl text-amber-300">{fmtTao(dryRun.required_tao)}</div>
                <div className="mt-1 text-[11px] text-gray-600">
                  open {fmtTao(dryRun.open_tao, 1)} · max new {fmtTao(dryRun.limits.max_new_tao, 1)}
                </div>
              </div>
              <div className="bg-gray-950 px-5 py-4">
                <div className="text-xs text-gray-500">Already open</div>
                <div className="mt-1 font-mono text-2xl text-gray-200">{dryRun.already_open_rows}</div>
              </div>
              <div className="bg-gray-950 px-5 py-4">
                <div className="text-xs text-gray-500">Guarded command</div>
                <code className="mt-2 block truncate text-xs text-gray-400">
                  --apply-open-signals --confirm-insert --operator NAME
                </code>
              </div>
            </div>

            {dryRun.risk_messages.length > 0 && (
              <div className="border-t border-red-900/50 bg-red-950/20 px-5 py-3 text-xs text-red-300">
                Risk blocked: {dryRun.risk_messages.join(" · ")}
              </div>
            )}

            <div className="grid grid-cols-1 gap-px bg-gray-800 lg:grid-cols-[320px_1fr]">
              <div className="bg-gray-950 p-5">
                <div className="mb-3 text-xs uppercase tracking-wide text-gray-500">By strategy</div>
                <div className="space-y-2">
                  {dryRun.by_strategy.map(row => (
                    <div key={row.strategy} className="rounded-lg border border-gray-800 bg-gray-900/60 px-3 py-2">
                      <div className="flex items-center justify-between">
                        <SignalBadge signal={row.strategy === "N2" ? "B" : row.strategy} />
                        <span className="font-mono text-xs text-gray-300">{fmtTao(row.required_tao, 1)}</span>
                      </div>
                      <div className="mt-2 grid grid-cols-3 gap-2 text-center text-[11px] text-gray-500">
                        <div><span className="block font-mono text-gray-300">{row.signals}</span>signals</div>
                        <div><span className="block font-mono text-gray-300">{row.already_open}</span>open</div>
                        <div><span className="block font-mono text-emerald-300">{row.would_insert}</span>insert</div>
                      </div>
                      {row.blocked_by_risk > 0 && (
                        <div className="mt-2 text-[11px] text-red-300">{row.blocked_by_risk} blocked by risk</div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="bg-gray-950">
                <div className="border-b border-gray-800 px-5 py-3 text-xs uppercase tracking-wide text-gray-500">
                  Pending inserts first
                </div>
                <div className="max-h-[360px] overflow-auto">
                  <table className="w-full min-w-[920px] text-left text-sm">
                    <thead className="sticky top-0 bg-gray-950">
                      <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                        <th className="px-4 py-2">Subnet</th>
                        <th className="px-3 py-2">Strategy</th>
                        <th className="px-3 py-2 text-right">Size</th>
                        <th className="px-3 py-2 text-right">Price</th>
                        <th className="px-3 py-2 text-right">7d price</th>
                        <th className="px-3 py-2 text-right">Slope</th>
                        <th className="px-3 py-2 text-right">Open P&L</th>
                        <th className="px-4 py-2">State</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dryRun.candidates.map(row => (
                        <tr
                          key={`${row.strategy}-${row.netuid}`}
                          onClick={() => navigate(`/charts?subnet=${row.netuid}`)}
                          className={`cursor-pointer border-b border-gray-800/60 hover:bg-gray-800/30 ${row.would_insert ? "bg-emerald-950/20" : ""} ${row.risk_status === "blocked" ? "bg-red-950/10" : ""}`}
                        >
                          <td className="px-4 py-2">
                            <div className="font-medium text-gray-100">#{row.netuid}</div>
                            <div className="max-w-[200px] truncate text-xs text-gray-500">{row.name ?? "Unnamed subnet"}</div>
                          </td>
                          <td className="px-3 py-2"><SignalBadge signal={row.scanner_label} /></td>
                          <td className="px-3 py-2 text-right font-mono text-xs text-gray-300">{fmtTao(row.size_tao, 1)}</td>
                          <td className="px-3 py-2 text-right font-mono text-xs text-gray-300">{fmtPrice(row.entry_price)}</td>
                          <td className={`px-3 py-2 text-right font-mono text-xs ${(row.pchg7 ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{fmt(row.pchg7, 1, "%")}</td>
                          <td className={`px-3 py-2 text-right font-mono text-xs ${(row.score_slope ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{fmt(row.score_slope, 3)}</td>
                          <td className={`px-3 py-2 text-right font-mono text-xs ${(row.open_pnl_tao ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{row.open_pnl_tao == null ? "—" : fmtTao(row.open_pnl_tao, 3)}</td>
                          <td className="px-4 py-2">
                            {row.would_insert ? (
                              <span className="rounded bg-emerald-950 px-2 py-1 text-xs font-semibold text-emerald-300 ring-1 ring-emerald-700/60">would insert</span>
                            ) : row.risk_status === "blocked" ? (
                              <span className="rounded bg-red-950 px-2 py-1 text-xs font-semibold text-red-300 ring-1 ring-red-800/70" title={row.risk_reason ?? undefined}>
                                risk blocked
                              </span>
                            ) : (
                              <span className="rounded bg-gray-900 px-2 py-1 text-xs text-gray-400 ring-1 ring-gray-800">
                                open since {row.open_entry_date ?? "—"}
                              </span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </>
        )}
      </section>

      {/* OPENED TODAY banner */}
      {!loading && !error && newToday.length > 0 && (
        <div className="mb-5 rounded-xl border border-emerald-600/50 bg-emerald-950/40 px-5 py-4">
          <div className="flex items-center gap-2 mb-3">
            <span className="text-emerald-400 font-bold text-sm tracking-wide">OPENED TODAY</span>
            <span className="text-emerald-700 text-xs">— these signals fired for the first time today, position not yet open</span>
          </div>
          <div className="flex flex-wrap gap-3">
            {newToday.map(r => (
              <button
                key={r.netuid}
                onClick={() => navigate(`/charts?subnet=${r.netuid}`)}
                className="flex items-center gap-2 rounded-lg bg-emerald-900/40 border border-emerald-700/50 px-3 py-2 hover:bg-emerald-800/50 transition-colors text-left"
              >
                <span className="text-white font-semibold text-sm">#{r.netuid}</span>
                {r.name && <span className="text-emerald-300 text-xs">{r.name}</span>}
                <div className="flex gap-1 ml-1">
                  {r.signals.map(s => <SignalBadge key={s} signal={s} />)}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Column explanations */}
      <div className="mb-5 rounded-lg border border-gray-800 bg-gray-900/50 px-4 py-3 text-xs text-gray-500 leading-relaxed space-y-1">
        <div>
          <span className="text-gray-300 font-medium">Para (Parabolic Score)</span>
          {" — "}composite score 0–100 built from Flow (15%), Liquidity (65%), Quality (20%), percentile-ranked across all subnets. Top subnets score ~55–65, not 100. Setup A requires ≥55, Setup B requires ≥50.
          {!hasScores && (
            <span className="text-amber-500 ml-2">Blank because pipeline scores are older than 7 days — pipeline needs a successful run to refresh.</span>
          )}
        </div>
        <div>
          <span className="text-gray-300 font-medium">Flow</span>
          {" — "}net TAO inflows over 30d/7d/24h, weighted by momentum and acceleration. Measures whether capital is actively moving into the subnet. Setup A/B both require ≥60.
          {!hasScores && (
            <span className="text-amber-500 ml-2">Blank for the same reason as Para.</span>
          )}
        </div>
        <div>
          <span className="text-gray-300 font-medium">% vs Floor</span>
          {" — "}how far the current price is above its recent EMA floor (30-day rolling minimum smoothed with a 7-day EMA). 0% means price is exactly at floor. Setup C1 requires this to be 0–30% — the subnet must be just starting to bounce off the bottom, not already well into a recovery.
        </div>
        <div>
          <span className="text-gray-300 font-medium">30d range</span>
          {" — "}(max − min) / min over the prior 30 days. Low range = price was tightly compressed before this week's move. Setup C requires &lt;40%, C1 requires &lt;50% — confirms the breakout is from a stable base, not just continued volatility.
        </div>
      </div>

      {/* Filter */}
      <div className="flex items-center gap-2 mb-5">
        <div className="flex rounded overflow-hidden border border-gray-700">
          {(["all", ...SIGNAL_ORDER] as const).map(opt => (
            <button
              key={opt}
              onClick={() => setFilter(opt)}
              className={`px-4 py-2 text-sm font-medium transition-colors ${
                filter === opt
                  ? "bg-emerald-600 text-white"
                  : "bg-gray-900 text-gray-400 hover:text-white"
              }`}
            >
              {opt === "all" ? "All" : opt}
            </button>
          ))}
        </div>
      </div>

      {loading && (
        <div className="text-gray-500 text-sm py-12 text-center">Computing signals…</div>
      )}
      {error && (
        <div className="text-red-400 text-sm py-12 text-center">{error}</div>
      )}
      {!loading && !error && visible.length === 0 && (
        <div className="text-gray-500 text-sm py-12 text-center">No active signals right now.</div>
      )}

      {!loading && !error && visible.length > 0 && (
        <div className="bg-gray-900 rounded-lg border border-gray-800 overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead>
              <tr className="border-b border-gray-800 text-gray-400 text-xs uppercase tracking-wide">
                <th className="py-3 px-4">Subnet</th>
                <th className="py-3 px-3 text-right">Price</th>
                <th className="py-3 px-3 text-right">Pool</th>
                <ColTh label="7d price" tooltip="Price change over the last 7 days. Setup C requires >+8%, C1 requires >+5% — the bounce must already be happening." />
                <ColTh label="7d pool" tooltip="TAO reserve change over the last 7 days. Confirms capital is returning, not just price noise. Setup C/C1 both require >+5%." />
                <ColTh label="30d range" tooltip="(max − min) / min over the prior 30 days. Measures how compressed/stable price was before this week's move. Setup C requires <40%, C1 <50%." />
                <ColTh label="% vs floor" tooltip="How far current price is above its recent EMA floor (30d rolling minimum, 7d EMA smoothed). 0% = at floor. Setup C1 requires 0–30% — just starting to bounce, not already recovered." />
                <ColTh label="Para" tooltip="Parabolic Score (0–100): composite of Flow 15% + Liquidity 65% + Quality 20%, percentile-ranked across all subnets. Top subnets score ~55–65. Setup A requires ≥55, Setup B ≥50. Blank = pipeline scores not refreshed yet." />
                <ColTh label="Flow" tooltip="Flow Score (0–100): net TAO inflows over 30d/7d/24h, weighted by momentum and acceleration. High flow = capital actively moving in. Setup A/B require ≥60. Blank = pipeline scores not refreshed yet." />
                <th className="py-3 px-3 text-right text-xs uppercase tracking-wide" title="How many consecutive days this signal has been active. 0 = fired today for the first time.">Active</th>
                <th className="py-3 px-4 text-xs uppercase tracking-wide">Signals</th>
              </tr>
            </thead>
            <tbody>
              {visible.map(row => {
                const isNew = row.days_active === 0;
                return (
                  <tr
                    key={row.netuid}
                    onClick={() => navigate(`/charts?subnet=${row.netuid}`)}
                    className={`border-b border-gray-800/50 hover:bg-gray-800/40 cursor-pointer ${isNew ? "bg-emerald-950/20" : ""}`}
                  >
                    <td className="py-3 px-4">
                      <div className="flex items-center gap-2">
                        <span className="text-white font-medium">{row.netuid}</span>
                        {row.name && <span className="text-gray-400 text-xs">{row.name}</span>}
                        {isNew && (
                          <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-900/60 text-emerald-300 ring-1 ring-emerald-700/50 whitespace-nowrap">
                            NEW TODAY
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-300">
                      {fmtPrice(row.price)}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-300">
                      {fmtPool(row.pool_tao)} TAO
                    </td>
                    <td className={`py-3 px-3 text-right font-mono text-xs ${row.pchg7 != null && row.pchg7 > 0 ? "text-emerald-400" : "text-red-400"}`}>
                      {fmt(row.pchg7, 1, "%")}
                    </td>
                    <td className={`py-3 px-3 text-right font-mono text-xs ${row.rchg7 != null && row.rchg7 > 0 ? "text-emerald-400" : "text-red-400"}`}>
                      {fmt(row.rchg7, 1, "%")}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-400">
                      {row.range30 != null ? `${row.range30.toFixed(1)}%` : "—"}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-400">
                      {row.price_pct_of_ath != null ? `+${row.price_pct_of_ath.toFixed(1)}%` : "—"}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-300">
                      {row.parabolic_score != null ? row.parabolic_score.toFixed(0) : <span className="text-gray-700">—</span>}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs text-gray-300">
                      {row.flow_score != null ? row.flow_score.toFixed(0) : <span className="text-gray-700">—</span>}
                    </td>
                    <td className="py-3 px-3 text-right font-mono text-xs">
                      {row.days_active == null ? (
                        <span className="text-gray-700">—</span>
                      ) : row.days_active === 0 ? (
                        <span className="text-emerald-400 font-semibold">today</span>
                      ) : (
                        <span className="text-gray-500">{row.days_active}d</span>
                      )}
                    </td>
                    <td className="py-3 px-4">
                      <div className="flex gap-1">
                        {row.signals.map(s => <SignalBadge key={s} signal={s} />)}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
