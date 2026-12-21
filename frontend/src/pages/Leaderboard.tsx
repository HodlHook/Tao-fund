import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { ConsensusInfo, SubnetSummary } from "../api";
import { fetchLeaderboard } from "../api";
import { ScoreBadge } from "../components/ScoreBadge";
import { PctChange } from "../components/PctChange";
import { ColHeader } from "../components/ColHeader";

function formatApy(apy: number): string {
  if (apy >= 10_000) return `${(apy / 1000).toFixed(0)}k%`;
  if (apy >= 1_000)  return `${(apy / 1000).toFixed(1)}k%`;
  if (apy >= 100)    return `${apy.toFixed(0)}%`;
  return `${apy.toFixed(1)}%`;
}

function ApyCell({ apy }: { apy: number | null | undefined }) {
  if (apy == null) return <span className="text-gray-700">—</span>;
  // Very high APY (>1000%) = tiny pool, high risk — show in amber as a caution
  const color = apy >= 1000 ? "text-amber-400" : apy >= 50 ? "text-emerald-400" : apy >= 10 ? "text-emerald-600" : "text-gray-500";
  const title = apy >= 1000
    ? `${apy.toFixed(0)}% APY — very small pool, high yield but elevated exit risk`
    : `${apy.toFixed(0)}% annualised staking yield (30d trailing)`;
  return (
    <span className={`font-mono text-xs font-medium ${color}`} title={title}>
      {formatApy(apy)}
    </span>
  );
}

/** Taoflow EMA slope arrow. Slope units: TAO/day change in smoothed inflow. */
function EmaSlopeArrow({ slope }: { slope: number | null | undefined }) {
  if (slope == null) return null;
  // Meaningful threshold: ±50 TAO/day change is signal, below that is noise
  if (slope > 50)  return <span className="text-emerald-400 text-xs ml-1" title={`Flow EMA accelerating +${slope.toFixed(0)} TAO/day`}>↑</span>;
  if (slope < -50) return <span className="text-red-400 text-xs ml-1" title={`Flow EMA decelerating ${slope.toFixed(0)} TAO/day`}>↓</span>;
  return <span className="text-gray-600 text-xs ml-1" title={`Flow EMA flat (${slope.toFixed(0)} TAO/day)`}>→</span>;
}

/** vtrust indicator dot next to quality score. */
function VtrustDot({ vtrust }: { vtrust: number | null | undefined }) {
  if (vtrust == null) return null;
  if (vtrust < 0.3)  return <span className="text-red-400 text-[10px] ml-1 font-bold" title={`Low vtrust: ${vtrust.toFixed(2)} — weight copying risk`}>⚠</span>;
  if (vtrust < 0.7)  return <span className="text-yellow-500 text-[10px] ml-1" title={`vtrust: ${vtrust.toFixed(2)}`}>●</span>;
  return <span className="text-emerald-500 text-[10px] ml-1" title={`High vtrust: ${vtrust.toFixed(2)}`}>●</span>;
}

/** Shows how long ago a subnet crossed entry thresholds. Color-codes by freshness. */
function EntryAgeBadge({ days }: { days: number | null }) {
  if (days === null) return null;
  const label = days === 0 ? "today" : `${days}d ago`;
  // Fresh (0-2d) = green, Recent (3-4d) = yellow, Stale (5+d) = amber warning
  const color =
    days <= 2 ? "text-emerald-400 bg-emerald-950/60 ring-emerald-700/50" :
    days <= 4 ? "text-yellow-400 bg-yellow-950/60 ring-yellow-700/40" :
                "text-amber-500 bg-amber-950/60 ring-amber-700/40";
  const title =
    days === 0 ? "Entry criteria crossed today — fresh signal" :
    days <= 2  ? `Entry criteria crossed ${days} day${days > 1 ? "s" : ""} ago — still fresh` :
    days <= 4  ? `Entry criteria crossed ${days} days ago — entry window narrowing` :
                 `Entry criteria crossed ${days} days ago — price may have already moved`;
  return (
    <span
      className={`ml-2 inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 ${color}`}
      title={title}
    >
      {label}
    </span>
  );
}

function ConsensusBadge({ consensus }: { consensus: ConsensusInfo | null }) {
  if (!consensus || consensus.validator_count < 2) return <span className="text-gray-700">—</span>;
  const count = consensus.validator_count;
  const strong = count >= 3;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-semibold ${
        strong
          ? "bg-purple-900/50 text-purple-300 ring-1 ring-purple-700/60"
          : "bg-yellow-900/40 text-yellow-400 ring-1 ring-yellow-700/40"
      }`}
      title={`${count} top validator${count > 1 ? "s" : ""} staked here. Signal strength: ${consensus.signal_strength.toFixed(0)}`}
    >
      {strong ? "◈" : "◇"} {count}v
    </span>
  );
}

const TOOLTIPS = {
  score: "Parabolic Score: Composite of Flow (15%) + Liquidity (65%) + Quality (20%). Weights calibrated via backtest grid search — Liquidity is the dominant signal. Scores are percentile-ranked relative to all active subnets — the #1 subnet scores highest, not necessarily 100. Top subnets typically land 55–65. Green badge = top tier.",
  flow: "Flow Score (0–100): Net TAO inflows over 30d, 7d, and 24h, weighted by momentum, acceleration, and sustainability. High flow = capital is moving into this subnet. Arrow shows Taoflow EMA direction: ↑ accelerating, ↓ decelerating, → flat.",
  liquidity: "Liquidity Score (0–100): Pool size, trend vs 30d average, and slippage impact of a 1k TAO swap. Smaller pools score higher because they have more upside from new capital.",
  quality: "Quality Score (0–100): Validator independence (low root-network proportion = more self-staked validators), alpha reserve size, and distance from deregistration. Higher = more established and safer subnet.",
  price: "Latest alpha token price in TAO. This is the dTAO AMM spot price: tao_reserve / alpha_reserve.",
  change7d: "Price change over the last 7 days. '—' means no pool data exists from 7 days ago — either the subnet launched recently or the backfill doesn't cover it yet. This is NOT a flat price; it's missing data.",
  change30d: "Price change over the last 30 days. '—' means the subnet didn't exist or has no data from 30 days ago. Flat or negative 30d + high flow score = the parabolic setup (price hasn't moved yet but capital is flowing in).",
  pool: "TAO reserve in the AMM pool. Smaller pools (<50k TAO) amplify price impact of new capital flows.",
  consensus: "Smart Money Consensus: number of top-ranked validators (by alpha rank) who are currently staked in this subnet. ≥2 validators = yellow signal. ≥3 validators = strong confirmation that informed participants are positioned here.",
  apy: "Staking APY (30d trailing): annualised yield from subnet emissions relative to TAO staked in the pool. Formula: avg(daily_emission_TAO) × 365 / tao_reserve × 100. This is what you earn in emission rewards while holding a position — on top of any price appreciation.",
};

// Setup A — Quality bucket. Validated: 155 trades · 56.8% WR · Sharpe 2.67
function isSetupA(s: SubnetSummary): boolean {
  return (
    s.parabolic_score >= 55 &&
    s.flow_score >= 60 &&
    (s.tao_reserve == null || s.tao_reserve < 50_000) &&
    (s.price_change_30d == null || s.price_change_30d <= 5)
  );
}

// Setup B — Momentum bucket. Validated: 395 trades · 43% WR · Sharpe 1.40 (0.5 TAO/trade)
// No 30d flat gate — enters when price is already starting to move. Must NOT also pass Setup A.
function isSetupB(s: SubnetSummary): boolean {
  return (
    !isSetupA(s) &&
    s.parabolic_score >= 50 &&
    s.flow_score >= 60 &&
    (s.tao_reserve == null || s.tao_reserve < 50_000)
  );
}

export function Leaderboard() {
  const [rows, setRows] = useState<SubnetSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    fetchLeaderboard(200).then(setRows).finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="p-8 text-gray-400">Loading…</div>;

  const setupA = rows
    .filter(isSetupA)
    .sort((a, b) => (a.entry_signal_days ?? 999) - (b.entry_signal_days ?? 999));
  const setupB = rows
    .filter(isSetupB)
    .sort((a, b) => (a.entry_signal_days_b ?? 999) - (b.entry_signal_days_b ?? 999));
  const rest = rows.filter(s => !isSetupA(s) && !isSetupB(s));

  return (
    <div className="p-6">

      {/* ── Hero / explanation ─────────────────────────────────────── */}
      <div className="mb-6 rounded-2xl border border-gray-800 bg-gray-900/60 p-7">

        {/* Description */}
        <div className="flex-1 min-w-0 mb-8">
          <h1 className="text-xl font-semibold text-white mb-1 tracking-tight">TAO Fund — Parabolic Subnet Tracker</h1>
          <p className="text-gray-400 text-sm mb-6 leading-relaxed max-w-prose">
            Identifies Bittensor subnets with the highest probability of a price "parabolic" —
            a rapid, sustained price increase driven by capital inflows into a small AMM pool.
          </p>
          <div className="flex flex-col sm:flex-row gap-5 mb-6">
            {[
              { icon: "↑", color: "text-blue-400", borderColor: "border-blue-500/40", label: "Flow Score", desc: "Net TAO flowing INTO the subnet pool. High flow = capital momentum." },
              { icon: "⬡", color: "text-amber-400", borderColor: "border-amber-500/40", label: "Liquidity Score", desc: "Small pool + growing reserves = higher price impact per new TAO." },
              { icon: "✦", color: "text-emerald-400", borderColor: "border-emerald-500/40", label: "Quality Score", desc: "Validator independence, alpha participation, deregistration safety." },
            ].map(({ icon, color, borderColor, label, desc }) => (
              <div key={label} className={`flex-1 border-l-2 ${borderColor} pl-3`}>
                <div className={`text-sm font-semibold ${color} mb-1`}>{icon} {label}</div>
                <div className="text-gray-400 text-xs leading-relaxed">{desc}</div>
              </div>
            ))}
          </div>
          <div className="rounded-lg bg-gray-800/40 border border-gray-700/50 px-3 py-2 text-xs text-gray-400 leading-relaxed">
            <span className="text-gray-300 font-medium">Score range note: </span>
            Scores are <strong className="text-gray-200">percentile-ranked relative to all active subnets</strong> — not absolute. The #1 subnet earns the highest score, which typically lands between <strong className="text-gray-200">55–65</strong>, not 100, because no single subnet dominates all three dimensions at once.{" "}
            <span className="text-emerald-400">Green</span> = top tier (≥55) · <span className="text-yellow-400">Yellow</span> = mid range (45–55) · <span className="text-gray-500">Gray</span> = below average.
          </div>
        </div>

        {/* Setup panels — full width grid below description */}
        <div className="border-t border-gray-700/50 pt-6 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-5">

          {/* Setup A */}
          <div className="rounded-xl border border-emerald-800/40 bg-emerald-950/20 p-4">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-900/60 text-emerald-300 ring-1 ring-emerald-700/50">SETUP A</span>
              <span className="text-gray-400 text-[11px]">Quality · 1.0 TAO/trade</span>
            </div>
            <p className="text-gray-500 text-[11px] mb-3">
              155 trades · 56.8% win rate · <span className="text-emerald-400 font-medium">Sharpe 2.67</span>
            </p>
            <ul className="space-y-1 text-[11px] text-gray-400 mb-3">
              <li><span className="text-emerald-500 mr-1">①</span><strong className="text-gray-200">Parabolic ≥ 55</strong> — top composite rank</li>
              <li><span className="text-emerald-500 mr-1">②</span><strong className="text-gray-200">Flow ≥ 60</strong> — capital actively arriving</li>
              <li><span className="text-emerald-500 mr-1">③</span><strong className="text-gray-200">Pool &lt; 50k TAO</strong> — small pool, high price impact</li>
              <li><span className="text-emerald-500 mr-1">④</span><strong className="text-gray-200">30d price flat/down</strong> — enter before the move</li>
            </ul>
            <p className="text-gray-500 text-[11px] leading-relaxed mb-3">
              The highest-conviction signal — only fires when all three scoring dimensions align and the price hasn't moved yet, meaning you're buying before the crowd notices.
              Backtested as the best risk-adjusted setup with a median trade return of +4.7% and consistent performance across 13 months.
            </p>
            <div className="text-[11px]">
              {setupA.length > 0
                ? <span className="text-emerald-400 font-medium">{setupA.length} active now</span>
                : <span className="text-gray-600">None active — check back next epoch</span>}
            </div>
          </div>

          {/* Setup B */}
          <div className="rounded-xl border border-blue-800/40 bg-blue-950/20 p-4">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-blue-900/60 text-blue-300 ring-1 ring-blue-700/50">SETUP B</span>
              <span className="text-gray-400 text-[11px]">Momentum · 0.5 TAO/trade</span>
            </div>
            <p className="text-gray-500 text-[11px] mb-3">
              395 trades · 43.0% win rate · <span className="text-blue-400 font-medium">Sharpe 1.40</span>
            </p>
            <ul className="space-y-1 text-[11px] text-gray-400 mb-3">
              <li><span className="text-blue-500 mr-1">①</span><strong className="text-gray-200">Parabolic ≥ 50</strong> — broader universe</li>
              <li><span className="text-blue-500 mr-1">②</span><strong className="text-gray-200">Flow ≥ 60</strong> — capital actively arriving</li>
              <li><span className="text-blue-500 mr-1">③</span><strong className="text-gray-200">Pool &lt; 50k TAO</strong> — small pool</li>
              <li><span className="text-gray-600 mr-1">✕</span><span className="text-gray-600">No 30d flat gate — enters as price starts moving</span></li>
              <li><span className="text-gray-600 mr-1">✕</span><span className="text-gray-600">Excludes anything already in Setup A</span></li>
            </ul>
            <p className="text-gray-500 text-[11px] leading-relaxed mb-3">
              Relaxes Setup A's "price hasn't moved" requirement to catch subnets that are already starting to run — the tradeoff is a lower win rate but 3× the trade frequency.
              Used at half position size versus Setup A; together they form the hybrid strategy with a blended walk-forward Sharpe of 2.27.
            </p>
            <div className="text-[11px]">
              {setupB.length > 0
                ? <span className="text-blue-400 font-medium">{setupB.length} active now</span>
                : <span className="text-gray-600">None active</span>}
            </div>
          </div>

          {/* Setup C */}
          <div className="rounded-xl border border-orange-800/40 bg-orange-950/20 p-4">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-orange-900/60 text-orange-300 ring-1 ring-orange-700/50">SETUP C</span>
              <span className="text-gray-400 text-[11px]">Sleeping Giant · 0.25 TAO/trade</span>
            </div>
            <p className="text-gray-500 text-[11px] mb-3">
              115 trades · 53.9% win rate · <span className="text-orange-400 font-medium">Sharpe 2.39</span>
            </p>
            <ul className="space-y-1 text-[11px] text-gray-400 mb-3">
              <li><span className="text-orange-500 mr-1">①</span><strong className="text-gray-200">7d price &gt; +8%</strong> — early price ignition</li>
              <li><span className="text-orange-500 mr-1">②</span><strong className="text-gray-200">7d pool &gt; +5%</strong> — capital confirming move</li>
              <li><span className="text-orange-500 mr-1">③</span><strong className="text-gray-200">30d range &lt; 40%</strong> — was compressed/stable before</li>
              <li><span className="text-orange-500 mr-1">④</span><strong className="text-gray-200">Pool &lt; 3k TAO</strong> — micro pool, max amplification</li>
            </ul>
            <p className="text-gray-500 text-[11px] leading-relaxed mb-3">
              Targets micro-pool subnets that have been quietly flat for a month and then suddenly break upward in both price and pool size simultaneously — a classic hockey-stick ignition pattern.
              The tiny pool size means even a small surge in capital can produce outsized price moves; position size is kept small to match the higher volatility.
            </p>
            <p className="text-gray-600 text-[10px]">Signals shown on the Scanner page.</p>
          </div>

          {/* Setup C1 */}
          <div className="rounded-xl border border-yellow-800/40 bg-yellow-950/20 p-4">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-yellow-900/60 text-yellow-300 ring-1 ring-yellow-700/50">SETUP C1</span>
              <span className="text-gray-400 text-[11px]">Crashed Giant · 0.5 TAO/trade</span>
            </div>
            <p className="text-gray-500 text-[11px] mb-3">
              40 trades · 52.5% win rate · <span className="text-yellow-400 font-medium">Sharpe 3.09</span>
            </p>
            <ul className="space-y-1 text-[11px] text-gray-400 mb-3">
              <li><span className="text-yellow-500 mr-1">①</span><strong className="text-gray-200">Price &lt; 20% of 90d ATH</strong> — down ≥80% from peak</li>
              <li><span className="text-yellow-500 mr-1">②</span><strong className="text-gray-200">7d price &gt; +5%</strong> — revival starting</li>
              <li><span className="text-yellow-500 mr-1">③</span><strong className="text-gray-200">7d pool &gt; +5%</strong> — capital returning</li>
              <li><span className="text-yellow-500 mr-1">④</span><strong className="text-gray-200">30d range &lt; 50%</strong> — stabilised at floor</li>
              <li><span className="text-yellow-500 mr-1">⑤</span><strong className="text-gray-200">Pool &lt; 50k TAO</strong> — any size subnet</li>
            </ul>
            <p className="text-gray-500 text-[11px] leading-relaxed mb-3">
              Looks for established subnets that crashed hard from their launch highs — down 80% or more — and are now showing the first signs of a genuine floor and reversal, confirmed by both price and pool size ticking up together.
              Unlike Setup C, the floor is defined relatively (vs. each subnet's own 90-day ATH), so it catches both tiny new subnets and large established ones that have collapsed to near-zero.
            </p>
            <p className="text-gray-600 text-[10px]">Signals shown on the Scanner page.</p>
          </div>

        </div>

        <div className="mt-4 text-[10px] text-gray-600 leading-relaxed">
          Badge shows days since signal first fired. <span className="text-emerald-500">Green</span> = fresh (0–2d). <span className="text-amber-500">Amber</span> = 5+ days — price may have moved.
        </div>
      </div>

      {/* ── Table ─────────────────────────────────────────────────── */}
      <div className="overflow-x-auto rounded-xl border border-gray-800">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-gray-800 bg-gray-900 text-gray-400 text-left">
              <th className="px-4 py-2.5 w-10">#</th>
              <th className="px-4 py-2.5">Subnet</th>
              <th className="px-4 py-2.5"><ColHeader label="Score" tooltip={TOOLTIPS.score} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Flow" tooltip={TOOLTIPS.flow} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Liquidity" tooltip={TOOLTIPS.liquidity} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Quality" tooltip={TOOLTIPS.quality} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Price (TAO)" tooltip={TOOLTIPS.price} /></th>
              <th className="px-4 py-2.5"><ColHeader label="7d" tooltip={TOOLTIPS.change7d} /></th>
              <th className="px-4 py-2.5"><ColHeader label="30d" tooltip={TOOLTIPS.change30d} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Pool (TAO)" tooltip={TOOLTIPS.pool} /></th>
              <th className="px-4 py-2.5"><ColHeader label="APY" tooltip={TOOLTIPS.apy} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Smart Money" tooltip={TOOLTIPS.consensus} /></th>
              <th className="px-4 py-2.5"><ColHeader label="Rotation" tooltip="Top-30 validators entering (▲) or exiting (▼) this subnet in the last 3 epochs." /></th>
            </tr>
          </thead>
          <tbody>
            {/* ── Setup A rows (quality, green) ── */}
            {setupA.length > 0 && (
              <tr className="bg-emerald-950/30">
                <td colSpan={13} className="px-4 py-1 text-[10px] font-bold text-emerald-500 uppercase tracking-wider">
                  Setup A — Quality (1.0 TAO/trade · Sharpe 2.67 · 56.8% win rate)
                </td>
              </tr>
            )}
            {setupA.map((s, i) => (
              <tr
                key={s.netuid}
                onClick={() => navigate(`/subnets/${s.netuid}`)}
                className="border-b border-emerald-800/30 bg-emerald-950/15 hover:bg-emerald-900/20 cursor-pointer transition-colors"
              >
                <td className="px-4 py-3 text-emerald-600 font-semibold text-xs">{i + 1}</td>
                <td className="px-4 py-3">
                  <span className="font-medium text-white">{s.name ?? `subnet-${s.netuid}`}</span>
                  <span className="ml-2 text-gray-500 text-xs">#{s.netuid}</span>
                  <EntryAgeBadge days={s.entry_signal_days} />
                </td>
                <td className="px-4 py-3"><ScoreBadge score={s.parabolic_score} /></td>
                <td className="px-4 py-3 text-blue-300 font-medium">{s.flow_score.toFixed(1)}<EmaSlopeArrow slope={s.flow_ema_slope} /></td>
                <td className="px-4 py-3 text-gray-300">{s.liquidity_score.toFixed(1)}</td>
                <td className="px-4 py-3 text-gray-300">{s.quality_score.toFixed(1)}<VtrustDot vtrust={s.vtrust_avg} /></td>
                <td className="px-4 py-3 text-gray-200 font-mono text-xs">{s.alpha_price_tao != null ? s.alpha_price_tao.toFixed(6) : "—"}</td>
                <td className="px-4 py-3"><PctChange value={s.price_change_7d} /></td>
                <td className="px-4 py-3"><PctChange value={s.price_change_30d} /></td>
                <td className="px-4 py-3 text-gray-400 font-mono text-xs">{s.tao_reserve != null ? s.tao_reserve.toLocaleString(undefined, { maximumFractionDigits: 0 }) : "—"}</td>
                <td className="px-4 py-3"><ApyCell apy={s.emission_yield_30d} /></td>
                <td className="px-4 py-3"><ConsensusBadge consensus={s.consensus} /></td>
                <td className="px-4 py-3">
                  <div className="flex items-center gap-2 text-xs font-mono">
                    {s.sm_entering > 0 && <span className="text-emerald-400 font-semibold" title={`${s.sm_entering} top-30 validators entering`}>▲{s.sm_entering}</span>}
                    {s.sm_exiting > 0 && <span className={`font-semibold ${s.sm_exiting >= 2 ? "text-red-400" : "text-orange-400"}`} title={`${s.sm_exiting} top-30 validators exiting${s.sm_exiting >= 2 ? " — EXIT SIGNAL" : ""}`}>▼{s.sm_exiting}{s.sm_exiting >= 2 ? " ⚠" : ""}</span>}
                    {s.sm_entering === 0 && s.sm_exiting === 0 && <span className="text-gray-700">—</span>}
                  </div>
                </td>
              </tr>
            ))}

            {/* ── Setup B rows (momentum, blue) ── */}
            {setupB.length > 0 && (
              <tr className="bg-blue-950/30">
                <td colSpan={13} className="px-4 py-1 text-[10px] font-bold text-blue-400 uppercase tracking-wider">
                  Setup B — Momentum (0.5 TAO/trade · Sharpe 1.40 · 43% win rate · price may be moving)
                </td>
              </tr>
            )}
            {setupB.map((s, i) => (
              <tr
                key={s.netuid}
                onClick={() => navigate(`/subnets/${s.netuid}`)}
                className="border-b border-blue-800/20 bg-blue-950/10 hover:bg-blue-900/15 cursor-pointer transition-colors"
              >
                <td className="px-4 py-2.5 text-blue-600 font-semibold text-xs">{setupA.length + i + 1}</td>
                <td className="px-4 py-2.5">
                  <span className="font-medium text-white">{s.name ?? `subnet-${s.netuid}`}</span>
                  <span className="ml-2 text-gray-500 text-xs">#{s.netuid}</span>
                  <EntryAgeBadge days={s.entry_signal_days_b} />
                </td>
                <td className="px-4 py-2.5"><ScoreBadge score={s.parabolic_score} /></td>
                <td className="px-4 py-2.5 text-blue-300 font-medium">{s.flow_score.toFixed(1)}<EmaSlopeArrow slope={s.flow_ema_slope} /></td>
                <td className="px-4 py-2.5 text-gray-300">{s.liquidity_score.toFixed(1)}</td>
                <td className="px-4 py-2.5 text-gray-300">{s.quality_score.toFixed(1)}<VtrustDot vtrust={s.vtrust_avg} /></td>
                <td className="px-4 py-2.5 text-gray-200 font-mono text-xs">{s.alpha_price_tao != null ? s.alpha_price_tao.toFixed(6) : "—"}</td>
                <td className="px-4 py-2.5"><PctChange value={s.price_change_7d} /></td>
                <td className="px-4 py-2.5"><PctChange value={s.price_change_30d} /></td>
                <td className="px-4 py-2.5 text-gray-400 font-mono text-xs">{s.tao_reserve != null ? s.tao_reserve.toLocaleString(undefined, { maximumFractionDigits: 0 }) : "—"}</td>
                <td className="px-4 py-2.5"><ApyCell apy={s.emission_yield_30d} /></td>
                <td className="px-4 py-2.5"><ConsensusBadge consensus={s.consensus} /></td>
                <td className="px-4 py-2.5">
                  <div className="flex items-center gap-2 text-xs font-mono">
                    {s.sm_entering > 0 && <span className="text-emerald-400 font-semibold" title={`${s.sm_entering} top-30 validators entering`}>▲{s.sm_entering}</span>}
                    {s.sm_exiting > 0 && <span className={`font-semibold ${s.sm_exiting >= 2 ? "text-red-400" : "text-orange-400"}`} title={`${s.sm_exiting} top-30 validators exiting${s.sm_exiting >= 2 ? " — EXIT SIGNAL" : ""}`}>▼{s.sm_exiting}{s.sm_exiting >= 2 ? " ⚠" : ""}</span>}
                    {s.sm_entering === 0 && s.sm_exiting === 0 && <span className="text-gray-700">—</span>}
                  </div>
                </td>
              </tr>
            ))}

            {/* Divider before remaining */}
            {(setupA.length > 0 || setupB.length > 0) && (
              <tr className="border-b border-gray-700 bg-gray-900">
                <td colSpan={13} className="px-4 py-1 text-[10px] text-gray-600 font-medium uppercase tracking-wider">
                  — remaining subnets (no active signal) —
                </td>
              </tr>
            )}

            {/* Rest */}
            {rest.map((s, i) => (
              <tr
                key={s.netuid}
                onClick={() => navigate(`/subnets/${s.netuid}`)}
                className="border-b border-gray-800/50 hover:bg-gray-800/40 cursor-pointer transition-colors"
              >
                <td className="px-4 py-2.5 text-gray-500">{setupA.length + setupB.length + i + 1}</td>
                <td className="px-4 py-2.5">
                  <span className="font-medium text-white">{s.name ?? `subnet-${s.netuid}`}</span>
                  <span className="ml-2 text-gray-500 text-xs">#{s.netuid}</span>
                </td>
                <td className="px-4 py-2.5"><ScoreBadge score={s.parabolic_score} /></td>
                <td className="px-4 py-2.5 text-gray-300">
                  {s.flow_score.toFixed(1)}<EmaSlopeArrow slope={s.flow_ema_slope} />
                </td>
                <td className="px-4 py-2.5 text-gray-300">{s.liquidity_score.toFixed(1)}</td>
                <td className="px-4 py-2.5 text-gray-300">{s.quality_score.toFixed(1)}<VtrustDot vtrust={s.vtrust_avg} /></td>
                <td className="px-4 py-2.5 text-gray-200 font-mono text-xs">
                  {s.alpha_price_tao != null ? s.alpha_price_tao.toFixed(6) : "—"}
                </td>
                <td className="px-4 py-2.5"><PctChange value={s.price_change_7d} /></td>
                <td className="px-4 py-2.5"><PctChange value={s.price_change_30d} /></td>
                <td className="px-4 py-2.5 text-gray-400 font-mono text-xs">
                  {s.tao_reserve != null ? s.tao_reserve.toLocaleString(undefined, { maximumFractionDigits: 0 }) : "—"}
                </td>
                <td className="px-4 py-2.5">
                  <ApyCell apy={s.emission_yield_30d} />
                </td>
                <td className="px-4 py-2.5">
                  <ConsensusBadge consensus={s.consensus} />
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex items-center gap-2 text-xs font-mono">
                    {s.sm_entering > 0 && (
                      <span className="text-emerald-400 font-semibold" title={`${s.sm_entering} top-30 validators entering`}>
                        ▲{s.sm_entering}
                      </span>
                    )}
                    {s.sm_exiting > 0 && (
                      <span className={`font-semibold ${s.sm_exiting >= 2 ? "text-red-400" : "text-orange-400"}`} title={`${s.sm_exiting} top-30 validators exiting${s.sm_exiting >= 2 ? " — EXIT SIGNAL" : ""}`}>
                        ▼{s.sm_exiting}{s.sm_exiting >= 2 ? " ⚠" : ""}
                      </span>
                    )}
                    {s.sm_entering === 0 && s.sm_exiting === 0 && (
                      <span className="text-gray-700">—</span>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
