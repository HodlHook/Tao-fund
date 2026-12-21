import type { BacktestTradeOut } from "../../api";

interface Props {
  trades: BacktestTradeOut[];
  strategyFilter: "all" | "A" | "N2" | "C" | "C1";
  hiddenTradeIds: Set<number>;
  onToggleVisibility: (id: number) => void;
}

const BADGE: Record<string, string> = {
  A:  "bg-emerald-900 text-emerald-300",
  N2: "bg-violet-900 text-violet-300",
  C:  "bg-orange-900 text-orange-300",
  C1: "bg-yellow-900 text-yellow-300",
};

const LABEL: Record<string, string> = { N2: "B" };

export function TradeList({ trades, strategyFilter, hiddenTradeIds, onToggleVisibility }: Props) {
  const visible = trades.filter(
    t => strategyFilter === "all" || t.strategy === strategyFilter,
  );

  if (visible.length === 0) {
    return (
      <p className="text-gray-500 text-sm text-center py-6">No trades for this filter.</p>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm text-left">
        <thead>
          <tr className="border-b border-gray-800 text-gray-400 text-xs uppercase tracking-wide">
            <th className="py-2 pr-2 w-8" title="Toggle trade visibility on chart" />
            <th className="py-2 pr-4">Strategy</th>
            <th className="py-2 pr-4">Entry</th>
            <th className="py-2 pr-4">Exit</th>
            <th className="py-2 pr-4 text-right">Entry Price</th>
            <th className="py-2 pr-4 text-right">Exit Price</th>
            <th className="py-2 pr-4 text-right">Return</th>
            <th className="py-2 pr-4 text-right">P&L (TAO)</th>
            <th className="py-2">Status</th>
          </tr>
        </thead>
        <tbody>
          {visible.map(t => {
            const ret = t.return_pct;
            const retColor = ret == null ? "text-gray-400" : ret >= 0 ? "text-emerald-400" : "text-red-400";
            const retStr   = ret == null ? "—" : `${ret >= 0 ? "+" : ""}${(ret * 100).toFixed(1)}%`;
            const pnlStr   = t.pnl == null ? "—" : `${t.pnl >= 0 ? "+" : ""}${t.pnl.toFixed(3)}`;

            const hidden = hiddenTradeIds.has(t.id);
            return (
              <tr key={t.id} className={`border-b border-gray-800/50 hover:bg-gray-800/30 ${hidden ? "opacity-40" : ""}`}>
                <td className="py-2 pr-2">
                  <button
                    onClick={() => onToggleVisibility(t.id)}
                    className="text-gray-500 hover:text-gray-200 transition-colors"
                    title={hidden ? "Show on chart" : "Hide from chart"}
                  >
                    {hidden ? (
                      <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M3.98 8.223A10.477 10.477 0 001.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.45 10.45 0 0112 4.5c4.756 0 8.773 3.162 10.065 7.498a10.523 10.523 0 01-4.293 5.774M6.228 6.228L3 3m3.228 3.228l3.65 3.65m7.894 7.894L21 21m-3.228-3.228l-3.65-3.65m0 0a3 3 0 10-4.243-4.243m4.242 4.242L9.88 9.88" />
                      </svg>
                    ) : (
                      <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z" />
                        <path strokeLinecap="round" strokeLinejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                      </svg>
                    )}
                  </button>
                </td>
                <td className="py-2 pr-4">
                  <span className={`px-2 py-0.5 rounded text-xs font-medium ${BADGE[t.strategy] ?? "bg-gray-800 text-gray-300"}`}>
                    {LABEL[t.strategy] ?? t.strategy}
                  </span>
                </td>
                <td className="py-2 pr-4 text-gray-300 font-mono text-xs">{t.entry_date}</td>
                <td className="py-2 pr-4 text-gray-400 font-mono text-xs">
                  {t.status === "Open" ? <span className="text-amber-600 italic">open at end</span> : (t.exit_date ?? "—")}
                </td>
                <td className="py-2 pr-4 text-right text-gray-300 font-mono text-xs">
                  {t.entry_price < 0.001 ? t.entry_price.toExponential(3) : t.entry_price.toPrecision(4)}
                </td>
                <td className="py-2 pr-4 text-right text-gray-400 font-mono text-xs">
                  {t.exit_price == null ? "—" : t.exit_price < 0.001 ? t.exit_price.toExponential(3) : t.exit_price.toPrecision(4)}
                </td>
                <td className={`py-2 pr-4 text-right font-mono text-xs ${retColor}`}>{retStr}</td>
                <td className={`py-2 pr-4 text-right font-mono text-xs ${t.pnl != null && t.pnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                  {pnlStr}
                </td>
                <td className="py-2">
                  <span className={`text-xs ${t.status === "Open" ? "text-amber-400" : "text-gray-500"}`}>
                    {t.status}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
