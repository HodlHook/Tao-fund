import { useEffect, useMemo, useState } from "react";
import { fetchBacktestPortfolio } from "../api";
import type { BacktestPortfolioResponse } from "../api";

type StrategyFilter = "all" | "A" | "N2" | "C" | "C1";
type ScenarioKey = "current" | "risk-capped" | "core-only" | "no-c1" | "no-n2" | "equal-0.5" | "equal-1.0" | "robust-v1";
type CapKey = "none" | "10" | "25" | "50";

const STRATEGIES: { value: StrategyFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "A", label: "A" },
  { value: "N2", label: "B" },
  { value: "C", label: "C" },
  { value: "C1", label: "C1" },
];

const SCENARIOS: { value: ScenarioKey; label: string }[] = [
  { value: "current", label: "Current" },
  { value: "risk-capped", label: "Risk capped" },
  { value: "core-only", label: "Core only" },
  { value: "no-c1", label: "No C1" },
  { value: "no-n2", label: "No B" },
  { value: "robust-v1", label: "Robust v1" },
  { value: "equal-0.5", label: "All 0.5" },
  { value: "equal-1.0", label: "All 1.0" },
];

const CAPS: { value: CapKey; label: string }[] = [
  { value: "none", label: "No cap" },
  { value: "10", label: "Cap 10x" },
  { value: "25", label: "Cap 25x" },
  { value: "50", label: "Cap 50x" },
];

function tao(value: number | null | undefined, digits = 2) {
  if (value == null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)} TAO`;
}

function pct(value: number | null | undefined, digits = 1) {
  if (value == null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)}%`;
}

function plainTao(value: number | null | undefined, digits = 2) {
  if (value == null) return "—";
  return `${value.toFixed(digits)} TAO`;
}

function pnlColor(value: number | null | undefined) {
  if (value == null) return "text-gray-500";
  return value >= 0 ? "text-emerald-400" : "text-red-400";
}

function StrategyBadge({ strategy }: { strategy: string }) {
  const badge =
    strategy === "A" ? "bg-emerald-950 text-emerald-300 ring-emerald-700/60" :
    strategy === "N2" ? "bg-blue-950 text-blue-300 ring-blue-700/60" :
    strategy === "C" ? "bg-orange-950 text-orange-300 ring-orange-700/60" :
    strategy === "C1" ? "bg-yellow-950 text-yellow-300 ring-yellow-700/60" :
    "bg-gray-800 text-gray-300 ring-gray-700";
  return (
    <span className={`inline-flex rounded px-1.5 py-0.5 text-[11px] font-semibold ring-1 ${badge}`}>
      {strategy === "N2" ? "B" : strategy}
    </span>
  );
}

export function BacktestPortfolio() {
  const [strategy, setStrategy] = useState<StrategyFilter>("all");
  const [scenario, setScenario] = useState<ScenarioKey>("current");
  const [cap, setCap] = useState<CapKey>("none");
  const [closedOnly, setClosedOnly] = useState(false);
  const [data, setData] = useState<BacktestPortfolioResponse | null>(null);
  const [dataKey, setDataKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorKey, setErrorKey] = useState<string | null>(null);

  const queryKey = `${strategy}:${scenario}:${cap}:${closedOnly ? "closed" : "all"}`;
  const capReturn = cap === "none" ? null : Number(cap);

  useEffect(() => {
    let active = true;
    const requestedKey = queryKey;
    fetchBacktestPortfolio(strategy, scenario, capReturn, closedOnly)
      .then(d => {
        if (!active) return;
        if (!d) {
          setError("No backtest portfolio data found.");
          setErrorKey(requestedKey);
          return;
        }
        setData(d);
        setDataKey(requestedKey);
        setError(null);
        setErrorKey(null);
      })
      .catch(() => {
        if (!active) return;
        setError("Failed to load backtest portfolio data.");
        setErrorKey(requestedKey);
      });
    return () => {
      active = false;
    };
  }, [capReturn, closedOnly, queryKey, scenario, strategy]);

  const loading = dataKey !== queryKey && errorKey !== queryKey;
  const visibleData = dataKey === queryKey ? data : null;
  const visibleError = errorKey === queryKey ? error : null;
  const bestSubnet = useMemo(() => visibleData?.subnet_summaries[0], [visibleData]);
  const worstSubnet = useMemo(() => {
    if (!visibleData || visibleData.subnet_summaries.length === 0) return null;
    return [...visibleData.subnet_summaries].sort((a, b) => a.total_pnl_tao - b.total_pnl_tao)[0];
  }, [visibleData]);

  return (
    <div className="max-w-[1800px] mx-auto px-4 sm:px-6 py-7 text-white">
      <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <p className="text-xs uppercase tracking-[0.22em] text-emerald-500/80">Backtest capital map</p>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight">Subnet Allocation & Position Profit</h1>
          <p className="mt-2 max-w-3xl text-sm leading-relaxed text-gray-400">
            Gross capital deployed by subnet, total profit, ROI, and every individual A/B/C/C1 position from the populated backtest.
          </p>
        </div>

        <div className="flex flex-col gap-2 lg:items-end">
          <div className="flex rounded-lg border border-gray-800 bg-gray-950 p-1">
            {STRATEGIES.map(opt => (
              <button
                key={opt.value}
                onClick={() => setStrategy(opt.value)}
                className={`rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                  strategy === opt.value
                    ? "bg-emerald-600 text-white"
                    : "text-gray-400 hover:bg-gray-900 hover:text-white"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              value={scenario}
              onChange={e => setScenario(e.target.value as ScenarioKey)}
              className="rounded-lg border border-gray-800 bg-gray-950 px-3 py-2 text-sm text-gray-200"
            >
              {SCENARIOS.map(opt => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
            </select>
            <select
              value={cap}
              onChange={e => setCap(e.target.value as CapKey)}
              className="rounded-lg border border-gray-800 bg-gray-950 px-3 py-2 text-sm text-gray-200"
            >
              {CAPS.map(opt => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
            </select>
            <button
              onClick={() => setClosedOnly(v => !v)}
              className={`rounded-lg border px-3 py-2 text-sm font-medium ${
                closedOnly
                  ? "border-amber-700 bg-amber-950 text-amber-300"
                  : "border-gray-800 bg-gray-950 text-gray-400 hover:text-white"
              }`}
            >
              {closedOnly ? "Closed only" : "All positions"}
            </button>
          </div>
        </div>
      </div>

      {loading && <div className="rounded-xl border border-gray-800 bg-gray-900 p-10 text-center text-gray-500">Loading…</div>}
      {visibleError && !loading && <div className="rounded-xl border border-red-900/60 bg-red-950/20 p-10 text-center text-red-300">{visibleError}</div>}

      {!loading && !visibleError && visibleData && (
        <>
          <div className="mb-5 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-5">
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4">
              <div className="text-xs text-gray-500">Gross put in</div>
              <div className="mt-2 font-mono text-xl text-white">{plainTao(visibleData.total_invested_tao)}</div>
            </div>
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4">
              <div className="text-xs text-gray-500">Net profit</div>
              <div className={`mt-2 font-mono text-xl ${pnlColor(visibleData.total_pnl_tao)}`}>{tao(visibleData.total_pnl_tao)}</div>
            </div>
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4">
              <div className="text-xs text-gray-500">ROI on gross</div>
              <div className={`mt-2 font-mono text-xl ${pnlColor(visibleData.roi_pct)}`}>{pct(visibleData.roi_pct)}</div>
            </div>
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4">
              <div className="text-xs text-gray-500">Subnets / positions</div>
              <div className="mt-2 font-mono text-xl text-white">{visibleData.total_subnets} / {visibleData.total_positions}</div>
            </div>
            <div className="rounded-xl border border-gray-800 bg-gray-900/70 p-4">
              <div className="text-xs text-gray-500">Best / worst subnet</div>
              <div className="mt-2 truncate text-sm text-gray-300">
                {bestSubnet ? `#${bestSubnet.netuid} ${tao(bestSubnet.total_pnl_tao, 1)}` : "—"}
              </div>
              <div className="mt-1 truncate text-sm text-gray-500">
                {worstSubnet ? `#${worstSubnet.netuid} ${tao(worstSubnet.total_pnl_tao, 1)}` : "—"}
              </div>
            </div>
          </div>

          <section className="mb-5 rounded-xl border border-gray-800 bg-gray-900/70">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-800 px-4 py-3">
              <h2 className="text-sm font-semibold text-gray-200">Strategy robustness</h2>
              <p className="text-xs text-gray-500">Core approval requires positive closed P&L, ex-top P&L, profit factor, and no top-trade domination.</p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[1120px] text-left text-sm">
                <thead>
                  <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                    <th className="px-4 py-2">Strategy</th>
                    <th className="px-4 py-2 text-right">Trades</th>
                    <th className="px-4 py-2 text-right">Gross</th>
                    <th className="px-4 py-2 text-right">P&L</th>
                    <th className="px-4 py-2 text-right">Closed</th>
                    <th className="px-4 py-2 text-right">Open</th>
                    <th className="px-4 py-2 text-right">Win</th>
                    <th className="px-4 py-2 text-right">Median</th>
                    <th className="px-4 py-2 text-right">PF</th>
                    <th className="px-4 py-2 text-right">Top1</th>
                    <th className="px-4 py-2 text-right">Ex top1</th>
                    <th className="px-4 py-2">Gate</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleData.strategy_summaries.map(row => (
                    <tr key={row.strategy} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                      <td className="px-4 py-2"><StrategyBadge strategy={row.strategy} /></td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{row.trades} <span className="text-gray-600">({row.open_trades} open)</span></td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{plainTao(row.total_invested_tao)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.total_pnl_tao)}`}>{tao(row.total_pnl_tao)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.closed_pnl_tao)}`}>{tao(row.closed_pnl_tao)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.open_pnl_tao)}`}>{tao(row.open_pnl_tao)}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{row.win_rate_pct == null ? "—" : `${row.win_rate_pct.toFixed(0)}%`}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.median_return_pct)}`}>{pct(row.median_return_pct)}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{row.profit_factor == null ? "—" : row.profit_factor.toFixed(2)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${(row.top1_share_pct ?? 0) > 40 ? "text-red-400" : "text-gray-300"}`}>{row.top1_share_pct == null ? "—" : `${row.top1_share_pct.toFixed(0)}%`}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.pnl_ex_top1_tao)}`}>{tao(row.pnl_ex_top1_tao)}</td>
                      <td className="px-4 py-2">
                        {row.approved_core ? (
                          <span className="rounded bg-emerald-950 px-2 py-1 text-xs font-semibold text-emerald-300 ring-1 ring-emerald-700/60">core</span>
                        ) : (
                          <span className="text-xs text-amber-400">{row.gate_failures.join(", ")}</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="mb-5 rounded-xl border border-gray-800 bg-gray-900/70">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-800 px-4 py-3">
              <h2 className="text-sm font-semibold text-gray-200">By subnet</h2>
              <p className="text-xs text-gray-500">Sorted by total profit. “Put in” is gross size across all historical positions.</p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[980px] text-left text-sm">
                <thead>
                  <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                    <th className="px-4 py-2">Subnet</th>
                    <th className="px-4 py-2">Strategies</th>
                    <th className="px-4 py-2 text-right">Put in</th>
                    <th className="px-4 py-2 text-right">Open</th>
                    <th className="px-4 py-2 text-right">Profit</th>
                    <th className="px-4 py-2 text-right">ROI</th>
                    <th className="px-4 py-2 text-right">Trades</th>
                    <th className="px-4 py-2 text-right">Win rate</th>
                    <th className="px-4 py-2 text-right">Avg return</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleData.subnet_summaries.map(row => (
                    <tr key={row.netuid} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                      <td className="px-4 py-2">
                        <div className="font-medium text-gray-100">#{row.netuid}</div>
                        <div className="max-w-[220px] truncate text-xs text-gray-500">{row.name ?? "Unnamed subnet"}</div>
                      </td>
                      <td className="px-4 py-2">
                        <div className="flex flex-wrap gap-1">
                          {row.strategies.map(s => <StrategyBadge key={s} strategy={s} />)}
                        </div>
                      </td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{plainTao(row.total_invested_tao)}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-amber-400">{row.open_invested_tao > 0 ? plainTao(row.open_invested_tao) : "—"}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.total_pnl_tao)}`}>{tao(row.total_pnl_tao)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.roi_pct)}`}>{pct(row.roi_pct)}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{row.trade_count}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{row.win_rate_pct == null ? "—" : `${row.win_rate_pct.toFixed(0)}%`}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(row.avg_return_pct)}`}>{pct(row.avg_return_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="rounded-xl border border-gray-800 bg-gray-900/70">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-800 px-4 py-3">
              <h2 className="text-sm font-semibold text-gray-200">Every position</h2>
              <p className="text-xs text-gray-500">Sorted newest first.</p>
            </div>
            <div className="max-h-[720px] overflow-auto">
              <table className="w-full min-w-[1040px] text-left text-sm">
                <thead className="sticky top-0 bg-gray-950">
                  <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                    <th className="px-4 py-2">Subnet</th>
                    <th className="px-4 py-2">Strategy</th>
                    <th className="px-4 py-2">Entry</th>
                    <th className="px-4 py-2">Exit</th>
                    <th className="px-4 py-2 text-right">Size</th>
                    <th className="px-4 py-2 text-right">Profit</th>
                    <th className="px-4 py-2 text-right">Return</th>
                    <th className="px-4 py-2 text-right">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleData.positions.map(pos => (
                    <tr key={pos.id} className="border-b border-gray-800/60 hover:bg-gray-800/30">
                      <td className="px-4 py-2">
                        <div className="font-medium text-gray-100">#{pos.netuid}</div>
                        <div className="max-w-[220px] truncate text-xs text-gray-500">{pos.name ?? "Unnamed subnet"}</div>
                      </td>
                      <td className="px-4 py-2"><StrategyBadge strategy={pos.strategy} /></td>
                      <td className="px-4 py-2 font-mono text-xs text-gray-300">{pos.entry_date}</td>
                      <td className="px-4 py-2 font-mono text-xs text-gray-500">{pos.exit_date ?? "—"}</td>
                      <td className="px-4 py-2 text-right font-mono text-xs text-gray-300">{plainTao(pos.size_tao, 2)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(pos.pnl_tao)}`}>{tao(pos.pnl_tao, 3)}</td>
                      <td className={`px-4 py-2 text-right font-mono text-xs ${pnlColor(pos.return_pct)}`}>{pct(pos.return_pct)}</td>
                      <td className={`px-4 py-2 text-right text-xs ${pos.status === "Open" ? "text-amber-400" : "text-gray-500"}`}>{pos.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
