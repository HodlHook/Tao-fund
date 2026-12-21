import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { fetchLeaderboardList, fetchSubnetChart } from "../api";
import type { ChartResponse } from "../api";
import { PricePanel } from "../components/charts/PricePanel";
import { TradeList } from "../components/charts/TradeList";

type StratFilter = "all" | "A" | "N2" | "C" | "C1";
type ChartRange = "7D" | "1M" | "3M" | "6M" | "1Y" | "ALL";

const STRAT_OPTS: { value: StratFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "A",   label: "A" },
  { value: "N2",  label: "B" },
  { value: "C",   label: "C" },
  { value: "C1",  label: "C1" },
];

const RANGE_OPTS: ChartRange[] = ["7D", "1M", "3M", "6M", "1Y", "ALL"];
const RANGE_DAYS: Record<ChartRange, number | null> = {
  "7D": 7, "1M": 30, "3M": 90, "6M": 180, "1Y": 365, "ALL": null,
};

export function Charts() {
  const [searchParams] = useSearchParams();
  const [subnets, setSubnets] = useState<{ netuid: number; name: string | null }[]>([]);
  const initialNetuid = Number(searchParams.get("subnet") ?? "1") || 1;
  const [selectedNetuid, setSelectedNetuid] = useState<number>(initialNetuid);
  const [stratFilter, setStratFilter] = useState<StratFilter>("all");
  const [chartRange, setChartRange] = useState<ChartRange>("ALL");
  const [logScale, setLogScale] = useState(false);
  const [data, setData] = useState<ChartResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hiddenTradeIds, setHiddenTradeIds] = useState<Set<number>>(new Set());

  function toggleTradeVisibility(id: number) {
    setHiddenTradeIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  }

  useEffect(() => {
    fetchLeaderboardList().then(list => {
      const sorted = [...list].sort((a, b) => a.netuid - b.netuid);
      setSubnets(sorted);
    });
  }, []);

  useEffect(() => {
    setHiddenTradeIds(new Set());
    setLoading(true);
    setError(null);
    fetchSubnetChart(selectedNetuid)
      .then(d => {
        if (!d) { setError("No data available for this subnet."); return; }
        setData(d);
      })
      .catch(() => setError("Failed to load chart data."))
      .finally(() => setLoading(false));
  }, [selectedNetuid]);

  // Compute brush start index from range preset — passed to PricePanel as initial position
  const brushStartIndex = useMemo(() => {
    if (!data) return 0;
    const days = RANGE_DAYS[chartRange];
    if (days === null) return 0;
    return Math.max(0, data.price_series.length - days);
  }, [data, chartRange]);

  const tradesForStats = useMemo(() => {
    if (!data) return [];
    return stratFilter === "all"
      ? data.trades
      : data.trades.filter(t => t.strategy === stratFilter);
  }, [data, stratFilter]);

  const winCount    = tradesForStats.filter(t => t.status === "Closed" && (t.pnl ?? 0) > 0).length;
  const closedCount = tradesForStats.filter(t => t.status === "Closed").length;
  const totalPnl    = tradesForStats.reduce((s, t) => s + (t.pnl ?? 0), 0);

  return (
    <div className="max-w-[1920px] mx-auto px-4 py-8 text-white">
      <h1 className="text-xl font-semibold mb-6 text-white">Backtest Charts</h1>

      {/* Controls row: subnet + strategy + scale */}
      <div className="flex flex-wrap items-end gap-4 mb-3">
        {/* Subnet selector */}
        <div className="flex flex-col gap-1">
          <label className="text-xs text-gray-400">Subnet</label>
          <select
            value={selectedNetuid}
            onChange={e => setSelectedNetuid(Number(e.target.value))}
            className="bg-gray-900 border border-gray-700 text-white text-sm rounded px-3 py-2 focus:outline-none focus:border-emerald-500"
          >
            {subnets.map(s => (
              <option key={s.netuid} value={s.netuid}>
                {s.netuid}{s.name ? ` — ${s.name}` : ""}
              </option>
            ))}
          </select>
        </div>

        {/* Strategy toggle */}
        <div className="flex flex-col gap-1">
          <label className="text-xs text-gray-400">Strategy</label>
          <div className="flex rounded overflow-hidden border border-gray-700">
            {STRAT_OPTS.map(opt => (
              <button
                key={opt.value}
                onClick={() => setStratFilter(opt.value)}
                className={`px-4 py-2 text-sm font-medium transition-colors ${
                  stratFilter === opt.value
                    ? "bg-emerald-600 text-white"
                    : "bg-gray-900 text-gray-400 hover:text-white"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {/* Log / Lin toggle */}
        <div className="flex flex-col gap-1">
          <label className="text-xs text-gray-400">Scale</label>
          <div className="flex rounded overflow-hidden border border-gray-700">
            {(["Lin", "Log"] as const).map(s => (
              <button
                key={s}
                onClick={() => setLogScale(s === "Log")}
                className={`px-3 py-2 text-sm font-medium transition-colors ${
                  logScale === (s === "Log")
                    ? "bg-emerald-600 text-white"
                    : "bg-gray-900 text-gray-400 hover:text-white"
                }`}
              >
                {s}
              </button>
            ))}
          </div>
        </div>

        {/* Summary stats */}
        {data && (
          <div className="ml-auto flex gap-6 text-sm">
            <div>
              <span className="text-gray-400">Trades </span>
              <span className="text-white font-medium">{tradesForStats.length}</span>
            </div>
            <div>
              <span className="text-gray-400">Win rate </span>
              <span className="text-white font-medium">
                {closedCount > 0 ? `${((winCount / closedCount) * 100).toFixed(0)}%` : "—"}
              </span>
            </div>
            <div>
              <span className="text-gray-400">P&L </span>
              <span className={`font-medium ${totalPnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                {totalPnl >= 0 ? "+" : ""}{totalPnl.toFixed(2)} TAO
              </span>
            </div>
          </div>
        )}
      </div>

      {/* Chart panel */}
      <div className="bg-gray-900 rounded-lg border border-gray-800 p-4 mb-4">
        {/* Legend + range buttons on same row */}
        <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
          <div className="text-xs text-gray-500 flex items-center gap-3 flex-wrap">
            <span className="flex items-center gap-1">
              <span className="inline-block w-3 h-0.5 bg-emerald-500" /> Price
            </span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-3" style={{ borderTop: "2px dashed #fbbf24" }} /> Trail-25
            </span>
            {(stratFilter === "all" || stratFilter === "C1") && (
              <span className="flex items-center gap-1">
                <span className="inline-block w-3" style={{ borderTop: "2px dashed #eab308" }} /> C1 floor
              </span>
            )}
            <span className="flex items-center gap-1">
              <span className="inline-block w-px h-3 bg-emerald-400" /> Entry (A/B/C/C1)
            </span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-px h-3 bg-red-400" /> Exit (Ax/Bx…)
            </span>
          </div>

          {/* Range preset buttons — set brush initial position */}
          <div className="flex rounded overflow-hidden border border-gray-800">
            {RANGE_OPTS.map(r => (
              <button
                key={r}
                onClick={() => setChartRange(r)}
                className={`px-3 py-1 text-xs font-medium transition-colors ${
                  chartRange === r
                    ? "bg-gray-700 text-white"
                    : "bg-gray-900 text-gray-500 hover:text-gray-300"
                }`}
              >
                {r}
              </button>
            ))}
          </div>
        </div>

        {loading && (
          <div className="h-80 flex items-center justify-center text-gray-500 text-sm">Loading…</div>
        )}
        {error && (
          <div className="h-80 flex items-center justify-center text-red-400 text-sm">{error}</div>
        )}
        {!loading && !error && data && (
          <PricePanel
            priceSeries={data.price_series}
            trades={(stratFilter === "all" ? data.trades : data.trades.filter(t => t.strategy === stratFilter)).filter(t => !hiddenTradeIds.has(t.id))}
            strategyFilter={stratFilter}
            logScale={logScale}
            c1FloorSeries={data.c1_floor_series}
            brushStartIndex={brushStartIndex}
          />
        )}
      </div>

      {/* Trade table */}
      {!loading && !error && data && (
        <div className="bg-gray-900 rounded-lg border border-gray-800 p-4">
          <h2 className="text-sm font-semibold text-gray-300 mb-3">
            Trades — {data.name ?? `Subnet ${data.netuid}`}
          </h2>
          <TradeList
            trades={data.trades}
            strategyFilter={stratFilter}
            hiddenTradeIds={hiddenTradeIds}
            onToggleVisibility={toggleTradeVisibility}
          />
        </div>
      )}
    </div>
  );
}
