import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  fetchValidators,
  fetchValidatorPositions,
  type ValidatorSummary,
  type ValidatorPosition,
} from "../api";

// ── Tier definitions ───────────────────────────────────────────────────────────

const TIER_META = {
  1: {
    icon: "◈",
    label: "Smart Money",
    scoreRange: "≥ 70",
    color: "text-purple-300",
    borderColor: "border-purple-700/50",
    bgColor: "bg-purple-900/40",
    activeBg: "bg-purple-900/60 text-purple-200 border-purple-700",
    desc: "Network's most dominant validators. Their positioning is market-moving — when they enter a subnet, price follows. High alpha rank, highest dominance, widest subnet coverage.",
  },
  2: {
    icon: "◇",
    label: "Signal",
    scoreRange: "55 – 70",
    color: "text-yellow-400",
    borderColor: "border-yellow-700/40",
    bgColor: "bg-yellow-900/30",
    activeBg: "bg-yellow-900/50 text-yellow-200 border-yellow-700",
    desc: "Established validators with strong network position. Their moves are directional — not market-moving alone, but when 2–3 Signal validators stack with a Smart Money entry, that's a consensus signal.",
  },
  3: {
    icon: "○",
    label: "Average",
    scoreRange: "40 – 55",
    color: "text-blue-400",
    borderColor: "border-blue-800/40",
    bgColor: "bg-blue-900/30",
    activeBg: "bg-blue-900/40 text-blue-200 border-blue-800",
    desc: "Mid-tier validators. Reasonable network presence but not individually significant. Useful as supporting data when looking at subnet-level consensus, not a standalone signal.",
  },
  4: {
    icon: "·",
    label: "Laggards",
    scoreRange: "< 40",
    color: "text-gray-500",
    borderColor: "border-gray-700/40",
    bgColor: "bg-gray-800/50",
    activeBg: "bg-gray-800/80 text-gray-400 border-gray-700",
    desc: "Low network influence. Small stake, narrow coverage, low alpha rank. Often follow rather than lead. Tracked for completeness but not individually actionable.",
  },
} as const;

const TIER_IDS = [1, 2, 3, 4] as const;
type TierId = typeof TIER_IDS[number];

// ── Tier badge ─────────────────────────────────────────────────────────────────

function TierBadge({ tier }: { tier: number | null }) {
  const m = TIER_META[(tier as TierId) ?? 4] ?? TIER_META[4];
  return (
    <span
      className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-xs font-mono
        ${m.bgColor} border ${m.borderColor} ${m.color}`}
    >
      {m.icon} T{tier ?? "?"}
    </span>
  );
}

// ── Pct change ─────────────────────────────────────────────────────────────────

function Pct({ v }: { v: number | null }) {
  if (v == null) return <span className="text-gray-700">—</span>;
  const color = v > 5 ? "text-emerald-400" : v < -5 ? "text-red-400" : "text-gray-400";
  return (
    <span className={`font-mono ${color}`}>
      {v > 0 ? "+" : ""}
      {v.toFixed(1)}%
    </span>
  );
}

// ── Positions panel ────────────────────────────────────────────────────────────

function PositionsPanel({ hotkey, activeSubnets }: { hotkey: string; activeSubnets: number | null }) {
  const [positions, setPositions] = useState<ValidatorPosition[] | null>(null);

  useEffect(() => {
    fetchValidatorPositions(hotkey).then(setPositions);
  }, [hotkey]);

  if (!positions) {
    return <div className="px-4 py-3 text-xs text-gray-600 animate-pulse">Loading positions…</div>;
  }

  if (positions.length === 0) {
    return (
      <div className="px-4 py-4 bg-gray-900/50 border-t border-gray-800">
        <p className="text-xs text-gray-500">
          Position data not yet indexed for this validator.
        </p>
        {activeSubnets != null && activeSubnets > 0 && (
          <p className="text-xs text-gray-600 mt-1">
            TaoStats reports {activeSubnets} active subnets. This validator has too many delegators
            (40k+) for our free-tier API cap to capture their subnet breakdown.
            Positions will appear as more epochs run.
          </p>
        )}
      </div>
    );
  }

  const newToday = positions.filter((p) => p.is_new_24h);
  const newWeek = positions.filter((p) => p.is_new_7d && !p.is_new_24h);

  return (
    <div className="bg-gray-900/60 border-t border-gray-800">
      <div className="flex items-center gap-4 px-4 py-2 text-xs text-gray-500 border-b border-gray-800/60">
        <span>{positions.length} indexed positions</span>
        {activeSubnets != null && activeSubnets > positions.length && (
          <span className="text-gray-600">of ~{activeSubnets} active</span>
        )}
        {newToday.length > 0 && (
          <span className="text-emerald-400 font-medium">+{newToday.length} new today</span>
        )}
        {newWeek.length > 0 && (
          <span className="text-yellow-400">+{newWeek.length} new this week</span>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="text-gray-600 border-b border-gray-800/60">
              <th className="px-4 py-1.5 text-left">Subnet</th>
              <th className="px-3 py-1.5 text-right">Stake (TAO)</th>
              <th className="px-3 py-1.5 text-right">Para Score</th>
              <th className="px-3 py-1.5 text-right">7d</th>
              <th className="px-3 py-1.5 text-right">30d</th>
              <th className="px-3 py-1.5 pl-4 text-left">First seen</th>
            </tr>
          </thead>
          <tbody>
            {positions.map((p) => (
              <tr
                key={p.netuid}
                className={`border-b border-gray-800/30 hover:bg-gray-800/30 ${
                  p.is_new_24h ? "bg-emerald-950/20" : p.is_new_7d ? "bg-yellow-950/10" : ""
                }`}
              >
                <td className="px-4 py-1.5">
                  <div className="flex items-center gap-2">
                    {p.is_new_24h && (
                      <span className="px-1 py-0.5 rounded text-[10px] font-bold bg-emerald-900/50 text-emerald-400 border border-emerald-700/40">
                        NEW
                      </span>
                    )}
                    {p.is_new_7d && !p.is_new_24h && (
                      <span className="px-1 py-0.5 rounded text-[10px] font-bold bg-yellow-900/40 text-yellow-500 border border-yellow-700/40">
                        WK
                      </span>
                    )}
                    <Link
                      to={`/subnets/${p.netuid}`}
                      className="text-gray-200 hover:text-white"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {p.name ?? `sn${p.netuid}`}
                    </Link>
                    <span className="text-gray-600">#{p.netuid}</span>
                  </div>
                </td>
                <td className="px-3 py-1.5 text-right font-mono text-gray-300">
                  {p.stake_tao != null
                    ? p.stake_tao.toLocaleString(undefined, { maximumFractionDigits: 1 })
                    : "—"}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {p.parabolic_score != null ? (
                    <span
                      className={`font-mono font-bold ${
                        p.parabolic_score >= 55
                          ? "text-emerald-400"
                          : p.parabolic_score >= 42
                          ? "text-yellow-500"
                          : "text-gray-500"
                      }`}
                    >
                      {p.parabolic_score.toFixed(1)}
                    </span>
                  ) : (
                    <span className="text-gray-700">—</span>
                  )}
                </td>
                <td className="px-3 py-1.5 text-right">
                  <Pct v={p.price_change_7d} />
                </td>
                <td className="px-3 py-1.5 text-right">
                  <Pct v={p.price_change_30d} />
                </td>
                <td className="px-3 py-1.5 pl-4 text-gray-600">
                  {p.first_seen
                    ? new Date(p.first_seen).toLocaleDateString(undefined, {
                        month: "short",
                        day: "numeric",
                      })
                    : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ── Validator row ──────────────────────────────────────────────────────────────

function ValidatorRow({ v }: { v: ValidatorSummary }) {
  const [expanded, setExpanded] = useState(false);
  const displayName = v.name ?? `${v.hotkey.slice(0, 8)}…${v.hotkey.slice(-4)}`;

  // Active subnets = TaoStats ground truth; position_count = what we've indexed
  const activeSubnets = v.active_subnets ?? v.position_count;
  const tracked = v.position_count;
  const notFullyIndexed = tracked < activeSubnets;

  return (
    <>
      <tr
        className="border-b border-gray-800/50 hover:bg-gray-800/30 cursor-pointer"
        onClick={() => setExpanded((x) => !x)}
      >
        {/* Tier */}
        <td className="px-4 py-2.5">
          <TierBadge tier={v.tier} />
        </td>

        {/* Name + activity badges */}
        <td className="px-3 py-2.5">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-gray-100 font-medium text-sm">{displayName}</span>
            {v.new_positions_24h > 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-900/50 text-emerald-400 border border-emerald-700/40">
                +{v.new_positions_24h} today
              </span>
            )}
            {v.new_positions_7d > 0 && v.new_positions_24h === 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-yellow-900/40 text-yellow-500 border border-yellow-700/40">
                +{v.new_positions_7d} this wk
              </span>
            )}
          </div>
          <div className="text-gray-600 text-[10px] font-mono mt-0.5">
            {v.hotkey.slice(0, 12)}…
          </div>
        </td>

        {/* Smart score */}
        <td className="px-3 py-2.5 text-right">
          <span
            className={`font-mono font-bold text-sm ${
              (v.composite_score ?? 0) >= 70
                ? "text-purple-300"
                : (v.composite_score ?? 0) >= 55
                ? "text-yellow-400"
                : (v.composite_score ?? 0) >= 40
                ? "text-blue-400"
                : "text-gray-500"
            }`}
          >
            {v.composite_score?.toFixed(1) ?? "—"}
          </span>
        </td>

        {/* Alpha rank */}
        <td className="px-3 py-2.5 text-right font-mono text-gray-400 text-sm">
          {v.alpha_rank != null ? `#${v.alpha_rank}` : "—"}
        </td>

        {/* Active subnets / tracked */}
        <td className="px-3 py-2.5 text-right">
          <span className="text-gray-300 text-sm">{activeSubnets}</span>
          {notFullyIndexed && (
            <div className="text-gray-600 text-[10px]">{tracked} indexed</div>
          )}
        </td>

        {/* Portfolio 7d return */}
        <td className="px-3 py-2.5 text-right">
          {tracked > 0 ? (
            <Pct v={v.weighted_7d_return} />
          ) : (
            <span
              className="text-gray-700 text-xs"
              title="No indexed positions — can't compute portfolio return"
            >
              —
            </span>
          )}
        </td>

        {/* Dominance */}
        <td className="px-3 py-2.5 text-right font-mono text-gray-500 text-xs">
          {v.dominance != null ? `${(v.dominance * 100).toFixed(2)}%` : "—"}
        </td>

        {/* Expand */}
        <td className="px-3 py-2.5 text-right text-gray-600 text-xs">
          {expanded ? "▲" : "▼"}
        </td>
      </tr>

      {expanded && (
        <tr>
          <td colSpan={8} className="p-0">
            <PositionsPanel hotkey={v.hotkey} activeSubnets={v.active_subnets} />
          </td>
        </tr>
      )}
    </>
  );
}

// ── Explanation hero ───────────────────────────────────────────────────────────

function HeroExplainer() {
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-xl border border-gray-800 overflow-hidden">
      {/* Always-visible summary row */}
      <button
        className="w-full flex items-center justify-between px-4 py-3 bg-gray-900/60 hover:bg-gray-900 text-left"
        onClick={() => setOpen((x) => !x)}
      >
        <div className="flex items-center gap-3">
          <span className="text-white text-sm font-semibold">How validators are ranked</span>
          <span className="text-gray-500 text-xs hidden sm:inline">
            Smart Money · Signal · Average · Laggards · Alpha rank explained
          </span>
        </div>
        <span className="text-gray-600 text-xs">{open ? "▲ collapse" : "▼ expand"}</span>
      </button>

      {open && (
        <div className="px-5 pb-6 pt-4 bg-gray-900/30 border-t border-gray-800 space-y-6">

          {/* Tier list */}
          <div>
            <p className="text-xs text-gray-500 mb-4">
              Each validator is scored across four components and assigned a tier. The composite
              score (0–100) is a percentile rank — it reflects how a validator compares to
              all others tracked, not an absolute measure.
            </p>
            <div className="flex flex-col sm:flex-row gap-5">
              {TIER_IDS.map((tid) => {
                const m = TIER_META[tid];
                return (
                  <div key={tid} className={`flex-1 border-l-2 ${m.borderColor} pl-3`}>
                    <div className={`flex items-center gap-1.5 font-semibold text-sm mb-0.5 ${m.color}`}>
                      <span className="font-mono">{m.icon}</span>
                      <span>{m.label}</span>
                    </div>
                    <div className={`text-[10px] font-mono mb-1.5 ${m.color} opacity-60`}>
                      Score {m.scoreRange}
                    </div>
                    <p className="text-xs text-gray-400 leading-relaxed">{m.desc}</p>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Score components */}
          <div>
            <h3 className="text-xs font-semibold text-gray-300 mb-3">
              Composite Score — 4 components
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-4 text-xs">
              {[
                {
                  weight: "40%",
                  label: "Alpha Rank Percentile",
                  desc: "TaoStats alpha rank converted to 0–100. Rank 1 (most influential) → score near 100. Rank 200 → near 0. This is the single strongest signal — alpha rank reflects who controls the most network-weighted stake.",
                  color: "text-purple-400",
                },
                {
                  weight: "30%",
                  label: "Network Dominance",
                  desc: "What share of total network alpha stake this validator controls (%). Percentile-ranked. High dominance = this validator's positioning materially affects market dynamics.",
                  color: "text-yellow-400",
                },
                {
                  weight: "20%",
                  label: "Subnet Breadth",
                  desc: "How many subnets they're active in. Wider coverage means more information exposure and more opportunities to move capital cross-subnet. Also correlates with institutional size.",
                  color: "text-blue-400",
                },
                {
                  weight: "10%",
                  label: "Alpha Stake Activity",
                  desc: "Total global alpha stake in TAO. Raw size proxy — how much capital they're actually deploying across the network.",
                  color: "text-emerald-400",
                },
              ].map(({ weight, label, desc, color }) => (
                <div key={label} className="flex gap-3">
                  <span className={`font-mono font-bold text-sm flex-shrink-0 w-7 ${color}`}>
                    {weight}
                  </span>
                  <div>
                    <div className="text-gray-200 font-medium mb-0.5">{label}</div>
                    <div className="text-gray-500 leading-relaxed">{desc}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Alpha rank definition */}
          <div className="rounded-lg bg-gray-800/30 border border-gray-700/30 px-4 py-3 text-xs text-gray-400 leading-relaxed">
            <span className="text-white font-medium">What is alpha rank?</span>{" "}
            Alpha rank is TaoStats' global ranking of validators by their alpha-weighted network
            influence. It combines the size and distribution of their stake across all subnets.
            Rank 1 = most influential validator on the network. It's updated each epoch and is
            the best single proxy for "who matters most" in Bittensor's staking economy.
            Unlike root rank (which measures TAO root-network weight), alpha rank specifically
            measures influence in the dTAO subnet economy.
          </div>

          {/* Position tracking note */}
          <div className="rounded-lg bg-amber-950/20 border border-amber-800/30 px-4 py-3 text-xs text-amber-200/70 leading-relaxed">
            <span className="text-amber-300 font-medium">Note on position tracking:</span>{" "}
            The top 4–5 validators (tao.bot, Taostats, etc.) show 0 indexed positions despite being
            active in 120+ subnets. This is a data collection limit: their delegator lists are
            40,000+ rows and our free-tier API cap fetches only 800 rows per validator per epoch.
            The "Active subnets" number (from TaoStats) is always accurate;{" "}
            "indexed" shows how many specific subnet positions we've verified in our DB.
            Mid-ranked validators (rank 50–200) have smaller delegator lists and are fully indexed.
          </div>

        </div>
      )}
    </div>
  );
}

// ── Main page ──────────────────────────────────────────────────────────────────

export function Validators() {
  const [validators, setValidators] = useState<ValidatorSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeTier, setActiveTier] = useState<number>(0);

  useEffect(() => {
    setLoading(true);
    fetchValidators(activeTier === 0 ? undefined : activeTier)
      .then(setValidators)
      .finally(() => setLoading(false));
  }, [activeTier]);

  const tierCounts = {
    1: validators.filter((v) => v.tier === 1).length,
    2: validators.filter((v) => v.tier === 2).length,
    3: validators.filter((v) => v.tier === 3).length,
    4: validators.filter((v) => v.tier === 4).length,
  };

  const buyingToday = validators.filter((v) => v.new_positions_24h > 0);
  const buyingWeek = validators.filter((v) => v.new_positions_7d > 0);

  // Filter tabs — All + each tier
  const tabs = [
    { id: 0, label: "All", icon: null, activeBg: "bg-gray-800 text-white border-gray-700" },
    ...TIER_IDS.map((tid) => ({
      id: tid,
      label: TIER_META[tid].label,
      icon: TIER_META[tid].icon,
      activeBg: TIER_META[tid].activeBg,
    })),
  ];

  return (
    <div className="p-6 max-w-[1920px] mx-auto space-y-5">

      {/* ── Header ──────────────────────────────────────────────────────── */}
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-xl font-bold text-white tracking-tight">
            Smart Money — Validator Intelligence
          </h1>
          <p className="text-gray-500 text-xs mt-0.5">
            Top 30 validators by alpha rank · scored every ~72 min · click any row to see positions
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {buyingToday.length > 0 && (
            <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-950/40 border border-emerald-800/40">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
              <span className="text-xs text-emerald-300 font-medium">
                {buyingToday.length} validator{buyingToday.length !== 1 ? "s" : ""} buying today
              </span>
            </div>
          )}
          {buyingWeek.length > 0 && (
            <div className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-yellow-950/30 border border-yellow-800/40">
              <span className="text-xs text-yellow-400">
                {buyingWeek.length} active this week
              </span>
            </div>
          )}
        </div>
      </div>

      {/* ── Explainer ────────────────────────────────────────────────────── */}
      <HeroExplainer />

      {/* ── Tier filter tabs ─────────────────────────────────────────────── */}
      <div className="flex items-center gap-2 flex-wrap">
        {tabs.map((t) => {
          const count =
            t.id === 0
              ? validators.length
              : tierCounts[t.id as TierId];
          const isActive = activeTier === t.id;
          return (
            <button
              key={t.id}
              onClick={() => setActiveTier(t.id)}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                isActive
                  ? t.activeBg
                  : "bg-gray-900 border-gray-800 text-gray-500 hover:text-gray-300 hover:border-gray-700"
              }`}
            >
              {t.icon && <span className="font-mono">{t.icon}</span>}
              {t.label}
              <span
                className={`ml-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold ${
                  isActive ? "bg-white/10" : "bg-gray-800 text-gray-600"
                }`}
              >
                {count}
              </span>
            </button>
          );
        })}
      </div>

      {/* ── Table ────────────────────────────────────────────────────────── */}
      <div className="rounded-xl border border-gray-800 overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="bg-gray-900/80 text-gray-500 text-xs border-b border-gray-800">
              <th className="px-4 py-2.5 text-left">Tier</th>
              <th className="px-3 py-2.5 text-left">Validator</th>
              <th className="px-3 py-2.5 text-right">
                <span title="Composite smart-money score (0–100). Alpha rank 40% + dominance 30% + breadth 20% + activity 10%">
                  Smart Score ⓘ
                </span>
              </th>
              <th className="px-3 py-2.5 text-right">
                <span title="TaoStats global alpha-weighted influence rank. #1 = most influential validator on the network.">
                  Alpha Rank ⓘ
                </span>
              </th>
              <th className="px-3 py-2.5 text-right">
                <span title="Active subnets from TaoStats (ground truth). Sub-text shows how many we have indexed position data for.">
                  Subnets ⓘ
                </span>
              </th>
              <th className="px-3 py-2.5 text-right">
                <span title="Weighted-average 7d price change of indexed subnet positions. Blank when no positions are indexed.">
                  Portfolio 7d ⓘ
                </span>
              </th>
              <th className="px-3 py-2.5 text-right">
                <span title="Share of total network alpha stake. Higher = more market-moving power.">
                  Dominance ⓘ
                </span>
              </th>
              <th className="px-3 py-2.5 text-right w-8" />
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800/50">
            {loading ? (
              Array.from({ length: 10 }).map((_, i) => (
                <tr key={i} className="border-b border-gray-800/50">
                  {Array.from({ length: 8 }).map((_, j) => (
                    <td key={j} className="px-3 py-2.5">
                      <div className="h-4 bg-gray-800/60 rounded animate-pulse" />
                    </td>
                  ))}
                </tr>
              ))
            ) : validators.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-8 text-center text-gray-600 text-sm">
                  No validators found.
                </td>
              </tr>
            ) : (
              validators.map((v) => <ValidatorRow key={v.hotkey} v={v} />)
            )}
          </tbody>
        </table>
      </div>

      {/* ── Recent activity feed ─────────────────────────────────────────── */}
      {!loading && buyingWeek.length > 0 && (
        <div>
          <h2 className="text-sm font-semibold text-white mb-2">
            Recent Activity — New Positions This Week
          </h2>
          <div className="space-y-2">
            {buyingWeek.slice(0, 10).map((v) => (
              <div
                key={v.hotkey}
                className="flex items-center gap-3 bg-gray-900/60 rounded-lg border border-gray-800/60 px-4 py-2.5 text-xs"
              >
                <TierBadge tier={v.tier} />
                <span className="text-gray-200 font-medium">
                  {v.name ?? `${v.hotkey.slice(0, 8)}…`}
                </span>
                <span className="text-gray-600">opened</span>
                {v.new_positions_24h > 0 ? (
                  <span className="text-emerald-400 font-medium">
                    {v.new_positions_24h} position{v.new_positions_24h !== 1 ? "s" : ""} today
                  </span>
                ) : (
                  <span className="text-yellow-500">
                    {v.new_positions_7d} position{v.new_positions_7d !== 1 ? "s" : ""} this week
                  </span>
                )}
                <span className="ml-auto text-gray-600">
                  #{v.alpha_rank} alpha rank · {v.active_subnets ?? v.position_count} subnets
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
