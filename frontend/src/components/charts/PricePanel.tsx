import {
  ComposedChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
  ResponsiveContainer,
  Brush,
} from "recharts";
import type { BacktestTradeOut, FloorPoint, PricePoint } from "../../api";

interface Props {
  priceSeries: PricePoint[];
  trades: BacktestTradeOut[];
  strategyFilter: "all" | "A" | "N2" | "C" | "C1";
  logScale?: boolean;
  c1FloorSeries?: FloorPoint[];
  brushStartIndex?: number;
}

const ENTRY_COLOR: Record<string, string> = {
  A:  "#10b981",
  N2: "#a78bfa",
  C:  "#f97316",
  C1: "#eab308",
};

// Display label for strategy (N2 shown as B)
function stratLabel(s: string) {
  return s === "N2" ? "B" : s;
}

export function PricePanel({
  priceSeries,
  trades,
  strategyFilter,
  logScale = false,
  c1FloorSeries = [],
  brushStartIndex,
}: Props) {
  // Merge trail series + C1 floor into chart data keyed by date
  const trailByDate: Record<string, Record<string, number>> = {};
  trades.forEach(trade => {
    trade.trail_series.forEach(tp => {
      if (!trailByDate[tp.date]) trailByDate[tp.date] = {};
      trailByDate[tp.date][`trail_${trade.id}`] = tp.stop;
    });
  });

  const showFloor = strategyFilter === "all" || strategyFilter === "C1";
  const floorByDate: Record<string, number> = {};
  if (showFloor) {
    c1FloorSeries.forEach(fp => { floorByDate[fp.date] = fp.floor; });
  }

  const data = priceSeries.map(p => ({
    date: p.date,
    price: p.alpha_price_tao ?? undefined,
    ...(trailByDate[p.date] ?? {}),
    ...(showFloor && floorByDate[p.date] != null ? { c1_floor: floorByDate[p.date] } : {}),
  }));

  const formatPrice = (v: number) =>
    v < 0.001 ? v.toExponential(2) : v.toPrecision(4);

  const formatDate = (s: string) => s.slice(5); // MM-DD

  const defaultStart = brushStartIndex ?? Math.max(0, data.length - 90);

  return (
    <div className="w-full" style={{ height: 340 }}>
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#1f2937" strokeDasharray="3 3" />
          <XAxis
            dataKey="date"
            tickFormatter={formatDate}
            tick={{ fill: "#6b7280", fontSize: 11 }}
            minTickGap={40}
          />
          <YAxis
            tickFormatter={formatPrice}
            tick={{ fill: "#6b7280", fontSize: 11 }}
            width={72}
            scale={logScale ? "log" : "linear"}
            domain={["auto", "auto"]}
            allowDataOverflow
          />
          <Tooltip
            contentStyle={{ background: "#111827", border: "1px solid #374151", fontSize: 12 }}
            labelStyle={{ color: "#9ca3af" }}
            formatter={(val, name) => [
              typeof val === "number" ? formatPrice(val) : String(val),
              name,
            ]}
          />

          {/* Brush — drag handles to zoom into any time window */}
          <Brush
            dataKey="date"
            startIndex={defaultStart}
            height={28}
            stroke="#374151"
            fill="#0f172a"
            travellerWidth={8}
            tickFormatter={formatDate}
          />

          {/* Price line */}
          <Line
            type="monotone"
            dataKey="price"
            stroke="#10b981"
            dot={false}
            strokeWidth={2}
            name="Price (TAO)"
            connectNulls
          />

          {/* C1 floor line */}
          {showFloor && (
            <Line
              type="monotone"
              dataKey="c1_floor"
              stroke="#065f46"
              dot={false}
              strokeDasharray="6 3"
              strokeWidth={1.5}
              name="C1 floor (30d min EMA)"
              connectNulls
            />
          )}

          {/* Trail-25 stop lines per trade */}
          {trades.map(trade => (
            <Line
              key={`trail_${trade.id}`}
              type="monotone"
              dataKey={`trail_${trade.id}`}
              stroke="#ffffff"
              dot={false}
              strokeDasharray="4 2"
              strokeWidth={1}
              name={`Trail-25 (${stratLabel(trade.strategy)} ${trade.entry_date})`}
              connectNulls
            />
          ))}

          {/* Entry markers */}
          {trades.map(trade => (
            <ReferenceLine
              key={`entry_${trade.id}`}
              x={trade.entry_date}
              stroke={ENTRY_COLOR[trade.strategy] ?? "#10b981"}
              strokeDasharray="6 3"
              strokeWidth={1.5}
              label={{
                value: stratLabel(trade.strategy),
                fill: ENTRY_COLOR[trade.strategy] ?? "#10b981",
                fontSize: 10,
                position: "insideTopRight",
              }}
            />
          ))}

          {/* Exit markers — only for truly closed trades, not open-at-backtest-end */}
          {trades
            .filter(t => t.exit_date && t.status === "Closed")
            .map(trade => (
              <ReferenceLine
                key={`exit_${trade.id}`}
                x={trade.exit_date!}
                stroke="#ef4444"
                strokeDasharray="6 3"
                strokeWidth={1.5}
                label={{
                  value: `${stratLabel(trade.strategy)}x`,
                  fill: "#ef4444",
                  fontSize: 10,
                  position: "insideTopLeft",
                }}
              />
            ))}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
