import {
  ComposedChart, Area, Line, XAxis, YAxis, Tooltip,
  ResponsiveContainer, ReferenceLine, CartesianGrid,
} from "recharts";

export function Documentation() {
  return (
    <div className="p-6 max-w-[1920px] mx-auto space-y-8 text-[13px] text-gray-300 leading-[1.65]">

      {/* ── Title ─────────────────────────────────────────────────────── */}
      <div>
        <h1 className="font-serif text-[22px] font-semibold text-white mb-1 tracking-tight">How TAO Fund Works</h1>
        <p className="text-gray-500 text-[11px] tracking-wide uppercase font-medium mt-1">
          Architecture · Scoring model · Staking framework · Signal reference — Phase 7
        </p>
      </div>

      {/* ── Overview ──────────────────────────────────────────────────── */}
      <Section title="Overview — Two Strategies, One System">
        <p>
          TAO Fund is an institutional-grade intelligence platform for Bittensor subnet investing. It
          combines two strategies that reinforce each other:
        </p>
        <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div className="bg-gray-800/60 rounded-xl p-4 border border-gray-700/40">
            <div className="text-amber-400 font-semibold mb-1">Parabolic Prediction</div>
            <p className="text-xs text-gray-400">
              Score every subnet quantitatively to find which alpha tokens will go parabolic before the
              price moves. Based on TAO flow momentum, pool liquidity structure, and subnet quality.
            </p>
          </div>
          <div className="bg-gray-800/60 rounded-xl p-4 border border-gray-700/40">
            <div className="text-emerald-400 font-semibold mb-1">Staking Yield Optimization</div>
            <p className="text-xs text-gray-400">
              Once inside a subnet, maximize yield via validator selection and exit before the peak using
              flow-based leading indicators — not price-based lagging ones.
            </p>
          </div>
        </div>
        <p className="mt-4 text-gray-400 text-xs">
          The scoring system tells you <strong className="text-white">WHERE</strong> to stake. The staking
          framework tells you <strong className="text-white">HOW</strong> to stake and{" "}
          <strong className="text-white">WHEN</strong> to exit. Both are live and updating every ~72 minutes.
        </p>
      </Section>

      {/* ── 1. The core idea ──────────────────────────────────────────── */}
      <Section title="1 — The Core Idea: Flow Precedes Price">
        <p>
          Every Bittensor subnet has a dTAO AMM pool. When TAO flows into a small pool, the alpha token
          price moves sharply — the smaller the pool, the bigger the price impact of each new TAO.
        </p>
        <p className="mt-2">
          The exploitable edge:{" "}
          <strong className="text-white">net TAO inflow is a leading indicator of price</strong>. Price doesn't
          move until capital arrives. Capital accumulates over days or weeks before price reacts.
        </p>
        <p className="mt-2">
          The Taoflow model (live since Nov 2025) formalised this: emissions are a function of net TAO
          inflows with a 30-day half-life EMA. This means:
        </p>
        <div className="mt-3 space-y-2">
          {[
            { icon: "→", text: "Flow increases → emissions increase (empirically: 1–4 days, strong correlation)" },
            { icon: "→", text: "Emissions increase → staking yield rises → subnet becomes more attractive" },
            { icon: "→", text: "Market notices the yield → capital bids up alpha price (variable lag, median ~5 days)" },
          ].map(({ icon, text }) => (
            <div key={text} className="flex gap-3 items-center text-xs">
              <span className="text-amber-400 font-bold">{icon}</span>
              <span className="text-gray-300">{text}</span>
            </div>
          ))}
        </div>
        <FlowLagDiagram />
        <Callout color="emerald" className="mt-4">
          <strong className="text-emerald-300">The structural edge:</strong> Flow enters a subnet before the
          broader market bids up the price. The window between "capital is arriving" and "price has reacted"
          is the entry opportunity. The lag is variable (0–34 days across subnets) — which is why{" "}
          <strong className="text-white">Trail-25 handles the exit</strong> mechanically rather than relying
          on predicting exactly when the peak will occur.
        </Callout>
      </Section>

      {/* ── 2. Scoring model ──────────────────────────────────────────── */}
      <Section title="2 — The Scoring Model">
        <p className="mb-3">
          The Parabolic Score is a weighted average of three tier scores, each percentile-ranked
          0–100 across all active subnets. Percentile ranking means the scores are always relative:
          the best subnet scores highest (typically 55–65, not 100), and scores shift as the ecosystem
          changes.
        </p>

        <ScoreWeightBar />
        <div className="space-y-4">
          <TierCard
            color="blue"
            icon="↑"
            title="Flow Score — 15%"
            items={[
              { label: "Momentum (40%)", desc: "Net TAO in/out over 30 days. Positive = capital accumulating." },
              { label: "Acceleration (35%)", desc: "Is the weekly flow rate speeding up vs the monthly rate? Acceleration predicts a near-term price move." },
              { label: "Sustainability (25%)", desc: "Do all three windows (24h, 7d, 30d) agree on direction? Coherent inflows are stickier than spikes." },
            ]}
            note="Flow was the dominant signal in early dTAO (spring 2025) when the ecosystem was chaotic and momentum-driven. As dTAO matured, pool structure became more predictive. The optimizer reduced Flow from 40% → 15%."
          />

          <TierCard
            color="amber"
            icon="⬡"
            title="Liquidity Score — 65%"
            items={[
              { label: "Size Premium (50%)", desc: "Smaller pools score higher. A 10k TAO pool moves 5× more per new TAO than a 50k pool. This is the primary edge." },
              { label: "Trend (30%)", desc: "Is the pool growing vs its 30-day average? Expanding pools signal sustained inflow, not a one-day spike." },
              { label: "Slippage (20%)", desc: "How much does a 1k TAO swap move the price? High slippage = thin liquidity = bigger price impact potential." },
            ]}
            note="The dominant signal after calibration. Validated Sharpe 7.27 vs 5.19 for the old 40/35/25 weights. Pool structure determines how much the next dollar of inflow matters."
          />

          <TierCard
            color="emerald"
            icon="✦"
            title="Quality Score — 20%"
            items={[
              { label: "vtrust (40%)", desc: "Average consensus trust score across validators. Low vtrust means validators disagree on weights — a sign of instability or manipulation. Applied ×0.5 penalty if vtrust < 0.3." },
              { label: "Alpha Participation (35%)", desc: "High alpha reserve = more stakers have bought alpha tokens and are earning yield inside the subnet. Proxy for community engagement." },
              { label: "Deregistration Safety (25%)", desc: "Distance from the deregistration queue. Subnets near the bottom are at risk of being shut down — avoid." },
            ]}
            note="A filter, not a driver. High quality subnets that also have good liquidity conditions are preferred. Low quality alone won't trigger a setup. vtrust replaced the root_prop proxy in Phase 5 for a more direct measure of validator consensus health."
          />
        </div>
      </Section>

      {/* ── 3. Flow EMA ───────────────────────────────────────────────── */}
      <Section title="3 — Flow EMA: The Leading Indicator Explained">
        <p className="mb-3">
          Each subnet's TAO reserve changes every epoch. The Flow EMA is a 30-day half-life exponential
          moving average applied to these daily deltas — giving recent inflows ~4× more weight than
          inflows from a month ago.
        </p>
        <div className="rounded-xl border border-blue-900/40 bg-blue-950/15 p-4 mb-4">
          <div className="font-semibold text-blue-300 mb-2">How it works</div>
          <ul className="space-y-1.5 text-xs">
            <li className="flex gap-2">
              <span className="text-blue-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">flow_ema_30d:</strong> Current EMA value. Positive = net inflows dominant. Negative = outflows dominant.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-blue-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">flow_ema_slope:</strong> The rate of change of the EMA itself. Positive slope = inflows accelerating. Negative slope = flow has peaked, deceleration underway.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-blue-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Slope arrow in leaderboard:</strong> ↑ = accelerating inflows, → = flat/stable, ↓ = decelerating / outflows beginning.</span>
            </li>
          </ul>
        </div>
        <Callout color="amber" className="mt-2">
          <strong className="text-amber-300">How this is used:</strong> The Flow EMA and its slope are{" "}
          <strong className="text-white">monitoring indicators</strong>, not entry filters.
          Empirical testing (415-day backtest) showed that adding a slope &gt; 0 gate{" "}
          <em>reduces</em> Sharpe from 2.88 → 2.26 — the slope turns positive too late and the early move
          is already priced in. The EMA slope is shown for situational awareness: a ↓ arrow means
          inflows are decelerating and is a soft Layer 3 exit signal, but the primary exit is Trail-25.
        </Callout>
      </Section>

      {/* ── 4. Calibration ────────────────────────────────────────────── */}
      <Section title="4 — How the Weights Were Calibrated">
        <p>
          The weights (15 / 65 / 20) were not hand-picked. They were produced by a grid search
          across all possible weight combinations (5% step, ~120 combinations) run against the
          full dTAO price history from February 2025 to April 2026.
        </p>
        <div className="mt-4 rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">Weights (Flow / Liq / Quality)</th>
                <th className="px-4 py-2 text-right">Sharpe 30d</th>
                <th className="px-4 py-2 text-right">Mean 30d return</th>
                <th className="px-4 py-2 text-right">Hit rate</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-gray-700 bg-emerald-950/20">
                <td className="px-4 py-2 text-white font-medium">15 / 65 / 20 <span className="text-emerald-400 text-xs ml-1">← current</span></td>
                <td className="px-4 py-2 text-right text-emerald-400 font-mono">7.27</td>
                <td className="px-4 py-2 text-right text-emerald-400 font-mono">+57.5%</td>
                <td className="px-4 py-2 text-right text-gray-300 font-mono">21.4%</td>
              </tr>
              <tr className="border-t border-gray-700">
                <td className="px-4 py-2 text-gray-400">40 / 35 / 25 <span className="text-gray-600 text-xs ml-1">← previous</span></td>
                <td className="px-4 py-2 text-right text-gray-400 font-mono">5.19</td>
                <td className="px-4 py-2 text-right text-gray-400 font-mono">+35.3%</td>
                <td className="px-4 py-2 text-right text-gray-400 font-mono">12.6%</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-gray-500 text-xs">
          Validation set: Oct 2025 → Jan 2026 (14 weekly checkpoints, held out during optimization).
          Top-10 subnets by score, weekly rebalancing, 30-day forward returns.
        </p>
      </Section>

      {/* ── 5. Sharpe ─────────────────────────────────────────────────── */}
      <Section title="5 — What Does Sharpe 7.27 Mean?">
        <p>
          The Sharpe ratio answers:{" "}
          <strong className="text-white">"How much return am I getting per unit of risk I'm taking?"</strong>
        </p>
        <p className="mt-2">
          Specifically: take the average weekly return of the top-10 strategy, divide by the
          standard deviation of those weekly returns (the volatility), then multiply by √52 to
          annualise it.
        </p>

        <div className="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-3">
          {[
            { range: "≥ 1.0", label: "Good", desc: "Most professional funds target this. Beating it consistently is hard.", color: "text-gray-300" },
            { range: "≥ 2.0", label: "Very good", desc: "Top-tier quant funds. Rare in traditional markets.", color: "text-yellow-400" },
            { range: "7.27", label: "Exceptional", desc: "Our strategy on the validation set. Returns were large AND consistent relative to swings.", color: "text-emerald-400" },
          ].map(({ range, label, desc, color }) => (
            <div key={label} className="bg-gray-800/60 rounded-xl p-3 border border-gray-700/40">
              <div className={`text-xl font-bold font-mono ${color}`}>{range}</div>
              <div className={`text-xs font-semibold ${color} mb-1`}>{label}</div>
              <div className="text-gray-500 text-xs">{desc}</div>
            </div>
          ))}
        </div>

        <Callout color="amber" className="mt-4">
          <strong className="text-amber-300">Important caveat:</strong> The validation period (Oct 2025 – Jan 2026)
          was a crypto bull market. Absolute Sharpe values will be lower in bear or sideways markets.
          What holds across regimes is the <em>relative</em> outperformance — the model's top picks
          consistently outperform the rest of the subnet universe. The 7.27 vs 5.19 comparison
          is valid because both were measured on the same period.
        </Callout>
      </Section>

      {/* ── 6. Yield Intelligence ─────────────────────────────────────── */}
      <Section title="6 — Yield Intelligence: APY & Position Sizing">
        <p className="mb-3">
          Scoring tells you which subnet to enter. Yield intelligence tells you which validator to
          stake with and how much TAO to put in — before you commit any capital.
        </p>

        <div className="rounded-xl border border-emerald-900/40 bg-emerald-950/15 p-4 mb-4">
          <div className="font-semibold text-emerald-300 mb-2">APY Calculations</div>
          <ul className="space-y-1.5 text-xs">
            <li className="flex gap-2">
              <span className="text-emerald-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Subnet APY:</strong> <code className="text-emerald-300">(avg_emission_tao_per_day × 365 / tao_reserve) × 100</code>. The raw yield of the subnet before validator take rates.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-emerald-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Delegator APY:</strong> <code className="text-emerald-300">subnet_apy × (1 − take_rate)</code>. What you actually earn after the validator's commission.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-emerald-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">vtrust-corrected APY:</strong> Delegator APY adjusted for vtrust. Low vtrust validators receive a penalty — the yield is less reliable.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-emerald-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">7d vs 30d:</strong> Both windows shown. Short-term spikes that don't hold in the 30d average are a warning sign.</span>
            </li>
          </ul>
        </div>

        <div className="rounded-xl border border-gray-700/40 bg-gray-800/30 p-4 mb-4">
          <div className="font-semibold text-gray-200 mb-2">Position Sizing Model</div>
          <p className="text-xs text-gray-400 mb-3">
            Position size is capped by the pool's TAO reserve. Your entry must not move the price so much
            that the edge disappears.
          </p>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="bg-gray-800/60 rounded-lg p-3 border border-gray-700/30">
              <div className="text-white font-semibold mb-1">Normal Market</div>
              <div className="text-emerald-400 font-mono text-lg">pool × 5%</div>
              <div className="text-gray-500 mt-1">Use when conditions are stable, no exit signals active.</div>
            </div>
            <div className="bg-gray-800/60 rounded-lg p-3 border border-gray-700/30">
              <div className="text-white font-semibold mb-1">Stressed / Uncertain</div>
              <div className="text-amber-400 font-mono text-lg">pool × 2%</div>
              <div className="text-gray-500 mt-1">Use when exit signals are mixed or vtrust is below 0.5.</div>
            </div>
          </div>
          <p className="text-xs text-gray-500 mt-3">
            Never exit more than 20% of your position in a single 360-block window — slippage control.
            Stagger exits across multiple tempos to keep earning emissions while exiting.
          </p>
        </div>
      </Section>

      {/* ── 7. vtrust ─────────────────────────────────────────────────── */}
      <Section title="7 — vtrust: Validator Consensus Health">
        <p className="mb-3">
          vtrust (validator trust) is an on-chain metric that measures how aligned a validator's weight
          assignments are with the subnet's consensus. It is sourced directly from the metagraph — not
          derived from price or flow.
        </p>

        <div className="mt-2 rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">vtrust range</th>
                <th className="px-4 py-2 text-left">Meaning</th>
                <th className="px-4 py-2 text-left">Action</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-gray-700 bg-emerald-950/10">
                <td className="px-4 py-2 text-emerald-400 font-mono">≥ 0.7</td>
                <td className="px-4 py-2 text-gray-300">High consensus — validator is well-aligned</td>
                <td className="px-4 py-2 text-gray-400">Preferred. Full APY is reliable.</td>
              </tr>
              <tr className="border-t border-gray-700">
                <td className="px-4 py-2 text-yellow-400 font-mono">0.3 – 0.7</td>
                <td className="px-4 py-2 text-gray-300">Moderate — some divergence from consensus</td>
                <td className="px-4 py-2 text-gray-400">Monitor. Discounted APY estimate.</td>
              </tr>
              <tr className="border-t border-gray-700 bg-red-950/10">
                <td className="px-4 py-2 text-red-400 font-mono">{"< 0.3"} ⚠</td>
                <td className="px-4 py-2 text-gray-300">Low consensus — validator severely misaligned</td>
                <td className="px-4 py-2 text-gray-400">Avoid or exit. 50% APY penalty applied. Override to immediate exit.</td>
              </tr>
            </tbody>
          </table>
        </div>

        <Callout color="blue" className="mt-4">
          <strong className="text-blue-300">Quality score impact:</strong> The subnet-level vtrust average feeds
          directly into the Quality component (40% weight). A subnet where validators are consistently
          misaligned gets a ×0.5 penalty on the entire Quality score — suppressing its Parabolic Score
          even if flow and liquidity look attractive.
        </Callout>
      </Section>

      {/* ── 8. Entry ──────────────────────────────────────────────────── */}
      <Section title="8 — Entry Conditions">
        <p className="mb-3">
          An entry setup requires all three gates to align simultaneously. A subnet has to pass all three.
        </p>

        <div className="space-y-3">
          <Gate
            number="1"
            color="amber"
            title="Liquidity Gate — Pool < 50k TAO AND Liquidity Score ≥ 65"
            desc="The primary edge. You need a small pool (less capital required to move price) that is actively growing relative to its 30-day average. A big pool with great flow is not a setup — the capital inflow is diluted."
          />
          <Gate
            number="2"
            color="blue"
            title="Flow Gate — Flow Score ≥ 60"
            desc="Capital needs to be actively arriving. Flow score above 60 means the subnet is in the top 40% for net inflows across all three windows. This is the trigger — without flow, the pool never grows."
          />
          <Gate
            number="3"
            color="purple"
            title="Price Gate — 30d change flat or negative (≤ +5%)"
            desc="The move hasn't happened yet. If the 30d price is already +40%, you are chasing. You want the flow to be there but the price to not have reacted yet. That gap between capital arrival and price response is the trade."
          />
        </div>

        <Callout color="emerald" className="mt-4">
          <strong className="text-emerald-300">Composite signal:</strong> A subnet with Parabolic Score ≥ 55
          that passes all three gates AND has strong consensus (◈ purple badge) is the highest-conviction
          setup the system can produce. Two independent signal sources — quantitative pool mechanics and
          smart-money positioning — catching the same subnet simultaneously.
        </Callout>
      </Section>

      {/* ── 9. 3-Layer Staking Framework ──────────────────────────────── */}
      <Section title="9 — The 3-Layer Staking Framework">
        <p className="mb-4">
          Entry is only the beginning. The 3-layer framework governs how you operate once you are
          staked — from weekly rebalancing decisions down to per-epoch validator switches and
          leading-indicator exits.
        </p>

        <ThreeLayerDiagram />

        <div className="space-y-4">
          {/* Layer 1 */}
          <div className="rounded-xl border border-amber-900/40 bg-amber-950/15 p-4">
            <div className="font-semibold text-amber-400 mb-2">Layer 1 — Subnet Selection (weekly)</div>
            <p className="text-xs text-gray-400 mb-3">
              Pre-filter: Parabolic Score ≥ 55 + Flow component ≥ 60. Then rank remaining subnets by composite:
            </p>
            <div className="rounded-lg border border-gray-700 overflow-hidden">
              <table className="w-full text-xs">
                <thead><tr className="bg-gray-800 text-gray-400">
                  <th className="px-3 py-1.5 text-left">Metric</th>
                  <th className="px-3 py-1.5 text-right">Weight</th>
                </tr></thead>
                <tbody>
                  {[
                    ["Net TAO inflow trend (7d + 30d)", "30%"],
                    ["Flow EMA slope", "0% (tested — lags the move, hurts Sharpe)"],
                    ["Alpha price vs flow-implied value", "15%"],
                    ["AMM pool depth (TAO side)", "15%"],
                    ["Validator count + Nakamoto coefficient", "10%"],
                    ["Subnet age + emission consistency", "10%"],
                  ].map(([m, w]) => (
                    <tr key={m} className="border-t border-gray-700">
                      <td className="px-3 py-1.5 text-gray-300">{m}</td>
                      <td className="px-3 py-1.5 text-right text-amber-400 font-mono">{w}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-gray-500 mt-2">
              Hard disqualifiers: net outflows 2+ consecutive weeks / alpha {">"}3× 90d MA / pool depth {"<"}10× position size / emissions declining YoY.
            </p>
          </div>

          {/* Layer 2 */}
          <div className="rounded-xl border border-blue-900/40 bg-blue-950/15 p-4">
            <div className="font-semibold text-blue-400 mb-2">Layer 2 — Validator Optimization (~72 min cadence)</div>
            <p className="text-xs text-gray-400 mb-3">
              Run every epoch. Switch validators when any of these are true:
            </p>
            <ul className="space-y-1.5 text-xs mb-3">
              {[
                "Dividends below subnet median for 2+ tempos",
                "vtrust declining for 3+ consecutive tempos",
                "Validator rank hits 0",
                "Stake growing faster than emissions can sustain",
              ].map(t => (
                <li key={t} className="flex gap-2">
                  <span className="text-red-400 mt-0.5 flex-shrink-0">✕</span>
                  <span className="text-gray-300">{t}</span>
                </li>
              ))}
            </ul>
            <p className="text-xs text-gray-500">
              Do NOT switch to: validator with {">"}35% of subnet stake / {"<"}14 tempos old / rank=0 in last 30 tempos / validator you just left (5-tempo cooldown).
            </p>
          </div>

          {/* Layer 3 */}
          <div className="rounded-xl border border-red-900/40 bg-red-950/15 p-4">
            <div className="font-semibold text-red-400 mb-2">Layer 3 — Exit Management (leading indicators only)</div>
            <p className="text-xs text-gray-400 mb-3">
              Exit is staged, not binary. Tier 1 signals fire the initial exit. Tier 2 signals accelerate it.
            </p>
            <div className="mb-3">
              <div className="text-xs text-red-300 font-semibold mb-1.5">Tier 1 — Start exit immediately when 2+ are active:</div>
              <ul className="space-y-1 text-xs">
                {[
                  "Net weekly inflows decelerating 2+ consecutive weeks",
                  "Flow EMA slope turning negative",
                  "Alpha price >2× flow-implied value",
                  "T1 validators reducing own stake (tracked by rotation detector)",
                ].map(t => (
                  <li key={t} className="flex gap-2">
                    <span className="text-red-400 mt-0.5 flex-shrink-0">•</span>
                    <span className="text-gray-300">{t}</span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="mb-3">
              <div className="text-xs text-amber-300 font-semibold mb-1.5">Tier 2 — Accelerate if already exiting:</div>
              <ul className="space-y-1 text-xs">
                {[
                  "Root weight declining",
                  "Emissions per tempo dropping",
                  "AMM pool depth (TAO side) declining",
                ].map(t => (
                  <li key={t} className="flex gap-2">
                    <span className="text-amber-400 mt-0.5 flex-shrink-0">•</span>
                    <span className="text-gray-300">{t}</span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-gray-700 overflow-hidden">
              <table className="w-full text-xs">
                <thead><tr className="bg-gray-800 text-gray-400">
                  <th className="px-3 py-1.5 text-left">Signal combination</th>
                  <th className="px-3 py-1.5 text-right">Exit size</th>
                </tr></thead>
                <tbody>
                  {[
                    ["2× Tier 1", "25%"],
                    ["3× Tier 1", "50% total"],
                    ["3× Tier 1 + 1 Tier 2", "75% total"],
                    ["3× Tier 1 + 2 Tier 2", "Full exit"],
                  ].map(([s, e]) => (
                    <tr key={s} className="border-t border-gray-700">
                      <td className="px-3 py-1.5 text-gray-300">{s}</td>
                      <td className="px-3 py-1.5 text-right text-red-400 font-mono">{e}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </Section>

      {/* ── 10. Exit (Trail-25) ───────────────────────────────────────── */}
      <Section title="10 — Price-Side Exit: Trail-25 Strategy">
        <p className="mb-3">
          In parallel with the 3-layer framework, a price-based trailing stop runs independently.
          Whichever fires first — flow-based or price-based — triggers the exit. The flow-based
          signals (EMA slope turning negative, smart money exiting) are monitored continuously and
          may fire before the trailing stop hits.
        </p>

        <div className="mt-2 mb-4 rounded-xl border border-gray-700 overflow-hidden text-xs">
          <table className="w-full">
            <thead><tr className="bg-gray-800 text-gray-400">
              <th className="px-3 py-2 text-left">Strategy</th>
              <th className="px-3 py-2 text-right">Net P&L</th>
              <th className="px-3 py-2 text-right">Win%</th>
              <th className="px-3 py-2 text-right">Avg Winner</th>
            </tr></thead>
            <tbody>
              {([
                ["Trail-25 ← selected", "+42.8%", "62%", "+0.78 TAO", true],
                ["No-TP1 (ride to 4×)", "+45.7%", "54%", "+0.97 TAO", false],
                ["Fixed TP1@2× TP2@4×", "+40.9%", "59%", "+0.80 TAO", false],
                ["Trail-20 (too tight)", "+35.1%", "59%", "+0.68 TAO", false],
                ["Pure signal only",    "+29.3%", "53%", "+0.70 TAO", false],
              ] as [string,string,string,string,boolean][]).map(([name, pnl, win, avg, active]) => (
                <tr key={name} className={`border-t border-gray-700 ${active ? "bg-emerald-950/20" : ""}`}>
                  <td className={`px-3 py-1.5 ${active ? "text-emerald-300 font-medium" : "text-gray-400"}`}>{name}</td>
                  <td className="px-3 py-1.5 text-right font-mono text-gray-200">{pnl}</td>
                  <td className="px-3 py-1.5 text-right font-mono text-gray-400">{win}</td>
                  <td className="px-3 py-1.5 text-right font-mono text-gray-400">{avg}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <TrailStopChart />

        <div className="space-y-3">
          <Gate
            number="1"
            color="red"
            title="Initial stop loss — price drops 15% from entry"
            desc="Hard floor at entry × 0.85. Triggers before any gains are made. Caps maximum loss per trade at -15%. Non-negotiable — this is the risk control floor."
          />
          <Gate
            number="2"
            color="amber"
            title="Trailing stop — 25% below the highest price seen"
            desc="Once price rises, the stop follows it upward and never comes back down. Peak at 3×? Stop is at 2.25×. Peak at 10×? Stop is at 7.5×. You exit only when the move is actually over."
          />
          <Gate
            number="3"
            color="red"
            title="Pool exit — TAO reserve exceeds 150k"
            desc="The amplification edge is gone. Exit remaining position at market regardless of trailing stop level."
          />
        </div>

        <Callout color="blue" className="mt-4">
          <strong className="text-blue-300">Target state (contextual trail):</strong> The next evolution
          widens the stop when daily yield {">"}0.1% (carry paying, let it run), tightens when smart money
          is exiting or vtrust is decaying, and overrides to immediate exit when vtrust {"<"}0.3. Trail range
          becomes 10–35% dynamic vs fixed 25% today.
        </Callout>
      </Section>

      {/* ── 11. Smart Money Consensus ─────────────────────────────────── */}
      <Section title="11 — Smart Money: Validator Consensus">
        <p className="mb-3">
          The Parabolic Score tells you <em>what</em> the pool conditions look like. Smart Money tells you
          <em> who</em> is already positioned there. When top-ranked validators are staked in the same
          subnet your model is flagging, the two signals confirm each other from independent sources.
        </p>

        <div className="rounded-xl border border-purple-900/40 bg-purple-950/15 p-4 mb-4">
          <div className="font-semibold text-purple-300 mb-2">◈ How consensus signals work</div>
          <ul className="space-y-1.5 text-xs">
            <li className="flex gap-2">
              <span className="text-purple-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Data source:</strong> Each epoch, the top 30 validators (by alpha_rank) are queried for their per-subnet stake positions.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-purple-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Signal threshold:</strong> Parabolic Score ≥ 45 AND at least 2 top validators staked (minimum 10 TAO each).</span>
            </li>
            <li className="flex gap-2">
              <span className="text-purple-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Signal strength:</strong> Scales with validator count and parabolic score. 5+ validators + score 65 = maximum strength (100/100).</span>
            </li>
            <li className="flex gap-2">
              <span className="text-purple-400 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-gray-200">Validator scoring:</strong> alpha_rank 40% / network dominance 30% / subnet coverage breadth 20% / total alpha stake activity 10%. Tier 1 = composite ≥ 70.</span>
            </li>
          </ul>
        </div>

        <div className="mt-4 rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">Badge</th>
                <th className="px-4 py-2 text-left">Meaning</th>
                <th className="px-4 py-2 text-left">Action</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-gray-700 bg-purple-950/10">
                <td className="px-4 py-2">
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-purple-900/50 text-purple-300 font-mono text-xs">◈ 3v</span>
                </td>
                <td className="px-4 py-2 text-gray-300">Strong — ≥ 3 top validators staked</td>
                <td className="px-4 py-2 text-gray-400">High-conviction setup. Check entry gates.</td>
              </tr>
              <tr className="border-t border-gray-700">
                <td className="px-4 py-2">
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-yellow-900/40 text-yellow-400 font-mono text-xs">◇ 2v</span>
                </td>
                <td className="px-4 py-2 text-gray-300">Partial — 2 top validators staked</td>
                <td className="px-4 py-2 text-gray-400">Watch. Not strong enough to act alone.</td>
              </tr>
              <tr className="border-t border-gray-700">
                <td className="px-4 py-2">
                  <span className="text-gray-600 font-mono">—</span>
                </td>
                <td className="px-4 py-2 text-gray-300">No consensus signal</td>
                <td className="px-4 py-2 text-gray-400">Score alone drives conviction.</td>
              </tr>
            </tbody>
          </table>
        </div>
      </Section>

      {/* ── 12. Rotation ──────────────────────────────────────────────── */}
      <Section title="12 — Smart Money Rotation: Enter / Exit Signals">
        <p className="mb-3">
          Consensus tells you validators are staked. Rotation tells you whether they are{" "}
          <em>adding or reducing</em> their positions — a directional signal derived from epoch-over-epoch
          stake deltas.
        </p>

        <div className="rounded-xl border border-gray-700/40 bg-gray-800/30 p-4 mb-4">
          <div className="font-semibold text-gray-200 mb-2">How rotation is computed</div>
          <ul className="space-y-1.5 text-xs text-gray-400">
            <li className="flex gap-2">
              <span className="text-gray-500 mt-0.5 flex-shrink-0">•</span>
              <span>Each epoch, validator stake deltas are bucketed per (validator, subnet) pair.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-gray-500 mt-0.5 flex-shrink-0">•</span>
              <span>Events classified as <strong className="text-emerald-400">entering</strong> (new position or {">"}20% increase) or <strong className="text-red-400">exiting</strong> ({">"} 20% reduction over 3 epochs).</span>
            </li>
            <li className="flex gap-2">
              <span className="text-gray-500 mt-0.5 flex-shrink-0">•</span>
              <span><code className="text-gray-300">smart_money_exiting</code> on each subnet: count of alpha_rank ≤ 30 validators reducing {">"}20% in last 3 epochs.</span>
            </li>
            <li className="flex gap-2">
              <span className="text-gray-500 mt-0.5 flex-shrink-0">•</span>
              <span><strong className="text-red-400">Exit signal</strong> fires when 2+ top validators are exiting simultaneously.</span>
            </li>
          </ul>
        </div>

        <div className="mt-4 rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">Leaderboard indicator</th>
                <th className="px-4 py-2 text-left">Meaning</th>
              </tr>
            </thead>
            <tbody>
              <tr className="border-t border-gray-700 bg-emerald-950/10">
                <td className="px-4 py-2 text-emerald-400 font-mono">▲N entering</td>
                <td className="px-4 py-2 text-gray-300">N top validators increasing stake this epoch — confirming entry thesis</td>
              </tr>
              <tr className="border-t border-gray-700 bg-red-950/10">
                <td className="px-4 py-2 text-red-400 font-mono">▼N ⚠ exiting</td>
                <td className="px-4 py-2 text-gray-300">N top validators reducing stake — Tier 1 exit trigger, start exiting</td>
              </tr>
            </tbody>
          </table>
        </div>

        <Callout color="red" className="mt-4">
          <strong className="text-red-300">⚠ Exit Signal:</strong> When the SubnetDetail panel shows the red
          EXIT SIGNAL banner, 2+ Tier 1 validators are reducing their stake. This is a Tier 1 exit trigger
          in the 3-layer framework. Begin staged exit immediately, do not wait for price confirmation.
        </Callout>
      </Section>

      {/* ── 13. Signal crossbreed map ─────────────────────────────────── */}
      <Section title="13 — How All Signals Connect">
        <p className="mb-3">
          Every signal in this system feeds into a specific decision in the staking framework.
          Nothing is decorative.
        </p>
        <div className="rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">Signal</th>
                <th className="px-4 py-2 text-left">Role in framework</th>
              </tr>
            </thead>
            <tbody>
              {[
                ["Parabolic Score ≥ 55", "Layer 1 pre-filter for subnet entry"],
                ["Flow component ≥ 60", "Confirms flow EMA is positive at entry"],
                ["Flow EMA slope ↑", "Monitoring only — NOT an entry filter (tested: hurts Sharpe)"],
                ["Flow EMA slope → negative", "Soft Tier 1 exit signal — watch for deceleration"],
                ["Consensus signal ◈ (T1 validators staked)", "Confirms entry, size up"],
                ["vtrust < 0.3", "Quality penalty + immediate exit override"],
                ["Rotation ▲N entering", "Confirms active accumulation — hold position"],
                ["Rotation ▼N ⚠ exiting", "Tier 1 exit trigger — begin staged exit"],
                ["Trail-25 stop hit", "Price-side exit — whichever fires first wins"],
                ["Pool > 150k TAO", "Edge is gone — exit regardless of other signals"],
              ].map(([s, r]) => (
                <tr key={s} className="border-t border-gray-700">
                  <td className="px-4 py-2 text-gray-200 font-mono">{s}</td>
                  <td className="px-4 py-2 text-gray-400">{r}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      {/* ── 14. Chart Indicators ──────────────────────────────────────── */}
      <Section title="14 — Reading the Charts">
        <p className="mb-3">
          Every subnet detail page shows stacked charts designed to make the leading/lagging relationship
          visible at a glance.
        </p>
        <ul className="mt-2 ml-4 space-y-1.5 list-disc text-gray-400 mb-3">
          <li><span className="text-white">Parabolic Score vs Price</span> — score line (left axis, 0–100) overlaid with alpha token price (right axis). Entry zone shaded green above 55, exit zone shaded red below 42. The setup is visible when the score enters the green zone while price is still flat.</li>
          <li><span className="text-white">Component Breakdown</span> — Flow, Liquidity, and Quality as separate lines. Tells you which signal is driving the score up or down.</li>
          <li><span className="text-white">Flow EMA</span> — The 30-day half-life EMA value and slope. Watch for the slope arrow to flip from ↑ to ↓.</li>
          <li><span className="text-white">Daily Price</span> — full-resolution daily price history for tactical timing.</li>
        </ul>
        <Callout color="blue" className="mt-3">
          <strong className="text-blue-300">Why this is structurally different from technical analysis:</strong>{" "}
          Traditional indicators (RSI, MACD, Bollinger Bands) are computed from price — inherently
          lagging. This indicator is computed from capital flows, pool structure, and validator behavior —
          inputs that move <em>before</em> price. It is, by design, a leading indicator.
        </Callout>
      </Section>

      {/* ── 15. How to use it ─────────────────────────────────────────── */}
      <Section title="15 — How to Use This System">
        <p className="mb-4">
          A practical decision workflow from top-level screen to execution.
        </p>

        <div className="space-y-3">
          <Gate
            number="1"
            color="amber"
            title="Leaderboard — weekly scan"
            desc="Sort by Parabolic Score descending. Look for subnets ≥ 55 with green flow EMA arrow (↑) AND a consensus badge (◈ or ◇). These are the candidates. Ignore everything below 45 unless it has very strong consensus."
          />
          <Gate
            number="2"
            color="blue"
            title="Rotation column — confirm direction"
            desc="For any candidate, check the Rotation column. ▲N entering = smart money is accumulating alongside the score signal. ▼N exiting = avoid regardless of score — the smart money is leaving."
          />
          <Gate
            number="3"
            color="emerald"
            title="SubnetDetail — validate entry gates"
            desc="Open the subnet. Check all three entry gates: pool < 50k, flow ≥ 60, 30d price flat/negative. Check the yield panel for APY and vtrust. Check the flow EMA panel — slope should be positive."
          />
          <Gate
            number="4"
            color="purple"
            title="Validator selection"
            desc="In the yield panel, sort by vtrust-corrected APY. Pick a validator with vtrust ≥ 0.7 and no declining vtrust trend. Start with the Normal sizing (pool × 5%)."
          />
          <Gate
            number="5"
            color="orange"
            title="Monitor for exit"
            desc="Watch the rotation panel weekly. Any ▼ exiting signal = start Layer 3 staged exit. If flow EMA slope flips to ↓ = Tier 1 trigger. Trail-25 stop runs in parallel — whichever fires first wins."
          />
        </div>
      </Section>

      {/* ── 16. Data architecture ─────────────────────────────────────── */}
      <Section title="16 — Data Architecture">
        <p className="mb-3 text-gray-400">
          All data updates every ~72 minutes (one Bittensor epoch). The pipeline runs in Docker alongside
          the API and database.
        </p>
        <div className="rounded-xl border border-gray-700 overflow-hidden">
          <table className="w-full text-xs">
            <thead>
              <tr className="bg-gray-800 text-gray-400">
                <th className="px-4 py-2 text-left">Layer</th>
                <th className="px-4 py-2 text-left">Technology</th>
                <th className="px-4 py-2 text-left">Role</th>
              </tr>
            </thead>
            <tbody>
              {[
                ["Database", "PostgreSQL 16", "Stores all snapshots, scores, signals"],
                ["Pipeline", "Python 3.11 + APScheduler", "Polls TaoStats API every epoch"],
                ["API", "FastAPI", "Serves all frontend data"],
                ["Frontend", "React + Vite + Tailwind", "This interface"],
                ["Data source", "TaoStats REST API", "Pool snapshots, validator data, metagraph"],
              ].map(([l, t, r]) => (
                <tr key={l} className="border-t border-gray-700">
                  <td className="px-4 py-2 text-gray-200 font-semibold">{l}</td>
                  <td className="px-4 py-2 text-gray-400 font-mono">{t}</td>
                  <td className="px-4 py-2 text-gray-500">{r}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="mt-4 grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          {[
            { label: "Subnets tracked", value: "129" },
            { label: "Backfill depth", value: "415 days" },
            { label: "Scoring Sharpe", value: "7.27" },
            { label: "Backtest trades", value: "105" },
          ].map(({ label, value }) => (
            <div key={label} className="bg-gray-800/60 rounded-xl p-3 border border-gray-700/40 text-center">
              <div className="text-xl font-bold font-mono text-white">{value}</div>
              <div className="text-gray-500 mt-0.5">{label}</div>
            </div>
          ))}
        </div>
      </Section>

      {/* ── 17. Limitations ───────────────────────────────────────────── */}
      <Section title="17 — Limitations & Honest Caveats">
        <ul className="space-y-2 list-disc ml-4 text-gray-400">
          <li><span className="text-white">56 weekly checkpoints total.</span> ~14 months of history. For a quant model this is thin. Calibration will improve as more history accumulates.</li>
          <li><span className="text-white">Bull market validation period.</span> The validation set (Oct 2025 – Jan 2026) coincides with a crypto bull run. Absolute returns and Sharpe will be lower in bear markets.</li>
          <li><span className="text-white">No slippage or execution costs.</span> The backtest assumes entry and exit at pool spot price. Your own transaction moves the price — especially in small pools, which is exactly where this model looks.</li>
          <li><span className="text-white">No position sizing in backtest.</span> The model identifies direction, not how much to allocate. Equal-weight top-10 is the backtest assumption. Concentration and sizing remain your decision.</li>
          <li><span className="text-white">vtrust data is recent.</span> Metagraph data (Phase 5) is only available from the pipeline's live history forward. Vtrust corrections to historical scores are not retroactive.</li>
          <li><span className="text-white">Unstaking rate limit.</span> Bittensor allows 1 unstake per 360 blocks (~72 min). The real exit constraint is AMM slippage on large positions — not time. Start with 1 TAO test positions to calibrate thresholds before scaling.</li>
          <li><span className="text-white">Regime dependency.</span> The model was trained and validated entirely in dTAO's first 14 months. Structural changes to Bittensor's emission mechanics could shift which signals matter.</li>
        </ul>
      </Section>

    </div>
  );
}

// ── Visualizations ─────────────────────────────────────────────────────────────

function FlowLagDiagram() {
  // Gaussian bell-curve points helper
  const bellPoints = (cx: number, peakY: number, baseY: number, spread: number) => {
    const pts: string[] = [];
    for (let dx = -spread; dx <= spread; dx += 3) {
      const x = cx + dx;
      const t = dx / (spread / 2.8);
      const y = baseY - (baseY - peakY) * Math.exp(-(t * t));
      pts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
    }
    return pts.join(" ");
  };

  return (
    <div className="mt-4 mb-2 rounded-xl border border-gray-700/50 bg-gray-900/60 p-4">
      <div className="text-xs text-gray-500 mb-2 font-semibold uppercase tracking-wider">Flow → emissions → price (empirical lags, 10-subnet study)</div>
      <svg viewBox="0 0 580 140" className="w-full" style={{ maxHeight: 140 }}>
        {/* Fill areas under each curve */}
        <polygon
          points={`30,100 ${bellPoints(110, 32, 100, 80)} 190,100`}
          fill="#60a5fa18"
        />
        <polygon
          points={`210,100 ${bellPoints(290, 32, 100, 80)} 370,100`}
          fill="#fbbf2418"
        />
        <polygon
          points={`390,100 ${bellPoints(470, 32, 100, 80)} 550,100`}
          fill="#34d39918"
        />

        {/* Bell curves */}
        <polyline points={bellPoints(110, 32, 100, 80)} fill="none" stroke="#60a5fa" strokeWidth="2.5" strokeLinejoin="round" />
        <polyline points={bellPoints(290, 32, 100, 80)} fill="none" stroke="#fbbf24" strokeWidth="2.5" strokeLinejoin="round" />
        <polyline points={bellPoints(470, 32, 100, 80)} fill="none" stroke="#34d399" strokeWidth="2.5" strokeLinejoin="round" />

        {/* Baseline */}
        <line x1="20" y1="100" x2="560" y2="100" stroke="#374151" strokeWidth="1" />

        {/* Peak dots */}
        <circle cx="110" cy="32" r="3.5" fill="#60a5fa" />
        <circle cx="290" cy="32" r="3.5" fill="#fbbf24" />
        <circle cx="470" cy="32" r="3.5" fill="#34d399" />

        {/* Dashed lag arrows */}
        <defs>
          <marker id="arr" markerWidth="7" markerHeight="7" refX="5" refY="3.5" orient="auto">
            <polygon points="0 0, 7 3.5, 0 7" fill="#6b7280" />
          </marker>
        </defs>
        <line x1="125" y1="30" x2="272" y2="30" stroke="#4b5563" strokeWidth="1.5" strokeDasharray="5,3" markerEnd="url(#arr)" />
        <line x1="305" y1="30" x2="452" y2="30" stroke="#4b5563" strokeWidth="1.5" strokeDasharray="5,3" markerEnd="url(#arr)" />

        {/* Lag labels */}
        <text x="198" y="23" fill="#9ca3af" fontSize="10" textAnchor="middle">1–4 days</text>
        <text x="378" y="23" fill="#9ca3af" fontSize="10" textAnchor="middle">0–34 days (median ~5)</text>

        {/* Curve labels */}
        <text x="110" y="116" fill="#60a5fa" fontSize="10.5" textAnchor="middle" fontWeight="600">Flow Peak</text>
        <text x="290" y="116" fill="#fbbf24" fontSize="10.5" textAnchor="middle" fontWeight="600">Emission Peak</text>
        <text x="470" y="116" fill="#34d399" fontSize="10.5" textAnchor="middle" fontWeight="600">Price Peak</text>

        {/* Exploitable window bracket */}
        <line x1="110" y1="127" x2="470" y2="127" stroke="#4b5563" strokeWidth="1" />
        <line x1="110" y1="123" x2="110" y2="131" stroke="#4b5563" strokeWidth="1" />
        <line x1="470" y1="123" x2="470" y2="131" stroke="#4b5563" strokeWidth="1" />
        <text x="290" y="139" fill="#6b7280" fontSize="9" textAnchor="middle">variable window — Trail-25 captures the peak without needing to predict it</text>
      </svg>
    </div>
  );
}

function ScoreWeightBar() {
  const segments = [
    { label: "Flow", pct: 15, color: "#60a5fa", bg: "#1e3a5f40" },
    { label: "Liquidity", pct: 65, color: "#fbbf24", bg: "#78350f40" },
    { label: "Quality", pct: 20, color: "#34d399", bg: "#064e3b40" },
  ];

  return (
    <div className="mb-4 rounded-xl border border-gray-700/50 bg-gray-900/60 p-4">
      <div className="text-xs text-gray-500 mb-2 font-semibold uppercase tracking-wider">Parabolic Score component weights</div>
      <div className="flex rounded-lg overflow-hidden h-9 border border-gray-700/40">
        {segments.map(({ label, pct, color, bg }, i) => (
          <div
            key={label}
            style={{
              width: `${pct}%`,
              backgroundColor: bg,
              borderRight: i < segments.length - 1 ? "1px solid #374151" : "none",
            }}
            className="flex items-center justify-center"
          >
            <span style={{ color }} className="text-xs font-bold">{pct}%</span>
          </div>
        ))}
      </div>
      <div className="flex mt-2.5 gap-5 text-xs">
        {segments.map(({ label, pct, color }) => (
          <div key={label} className="flex items-center gap-1.5">
            <div className="w-2 h-2 rounded-full flex-shrink-0" style={{ backgroundColor: color }} />
            <span className="text-gray-400">{label}</span>
            <span className="font-mono" style={{ color }}>{pct}%</span>
          </div>
        ))}
      </div>
      <p className="text-xs text-gray-600 mt-2">
        Weights produced by grid search over ~120 combinations against full dTAO history (Feb 2025 → Apr 2026). Liquidity dominates because pool structure determines price impact per incoming TAO.
      </p>
    </div>
  );
}

function ThreeLayerDiagram() {
  return (
    <div className="mb-4 rounded-xl border border-gray-700/50 bg-gray-900/60 p-4">
      <div className="text-xs text-gray-500 mb-3 font-semibold uppercase tracking-wider">Framework overview</div>
      <svg viewBox="0 0 560 168" className="w-full" style={{ maxHeight: 168 }}>
        {/* Layer 1 — widest — amber */}
        <polygon points="40,8 520,8 492,54 68,54" fill="#78350f1a" stroke="#d97706" strokeWidth="1.5" />
        <text x="280" y="30" fill="#fbbf24" fontSize="12.5" textAnchor="middle" fontWeight="700">Layer 1 — Subnet Selection</text>
        <text x="280" y="46" fill="#92400e" fontSize="9.5" textAnchor="middle">Weekly rebalance · Parabolic Score ≥ 55 · Flow ≥ 60 · Hard disqualifiers</text>

        {/* Layer 2 — medium — blue */}
        <polygon points="68,60 492,60 462,106 98,106" fill="#1e3a5f1a" stroke="#3b82f6" strokeWidth="1.5" />
        <text x="280" y="82" fill="#60a5fa" fontSize="12.5" textAnchor="middle" fontWeight="700">Layer 2 — Validator Optimization</text>
        <text x="280" y="98" fill="#1e40af" fontSize="9.5" textAnchor="middle">Every ~72 min · Switch on low dividends · vtrust declining · rank = 0</text>

        {/* Layer 3 — narrowest — red */}
        <polygon points="98,112 462,112 430,158 130,158" fill="#3f0a0a1a" stroke="#ef4444" strokeWidth="1.5" />
        <text x="280" y="134" fill="#f87171" fontSize="12.5" textAnchor="middle" fontWeight="700">Layer 3 — Exit Management</text>
        <text x="280" y="150" fill="#7f1d1d" fontSize="9.5" textAnchor="middle">Leading indicators only · Staged exit · Tier 1 fires, Tier 2 accelerates</text>
      </svg>
    </div>
  );
}

function TrailStopChart() {
  // Illustrative price path: rises to ~3×, peaks, then falls
  const prices = [
    1.00, 1.05, 1.12, 1.22, 1.35, 1.50, 1.70, 1.95, 2.20, 2.50,
    2.75, 2.95, 3.00, 2.88, 2.72, 2.50, 2.28, 2.05, 1.85,
  ];

  let runningMax = prices[0];
  const data = prices.map((price, i) => {
    runningMax = Math.max(runningMax, price);
    const trail = parseFloat((runningMax * 0.75).toFixed(3));
    return { day: i + 1, price, trail };
  });

  const exitIdx = data.findIndex((d, i) => i > 0 && d.price <= d.trail);

  return (
    <div className="mb-4 rounded-xl border border-gray-700/50 bg-gray-900/60 p-4">
      <div className="text-xs text-gray-500 mb-1 font-semibold uppercase tracking-wider">Trail-25 — how the stop follows the price up</div>
      <p className="text-xs text-gray-600 mb-3">Illustrative trade: price rises to 3×, stop trails 25% below the running peak, exit fires on the drawdown.</p>
      <ResponsiveContainer width="100%" height={160}>
        <ComposedChart data={data} margin={{ top: 8, right: 20, left: -10, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
          <XAxis
            dataKey="day"
            tick={{ fill: "#6b7280", fontSize: 10 }}
            label={{ value: "days →", position: "insideBottomRight", fill: "#4b5563", fontSize: 9, offset: 0 }}
          />
          <YAxis
            tick={{ fill: "#6b7280", fontSize: 10 }}
            tickFormatter={(v: number) => `${v.toFixed(1)}×`}
            domain={[0.5, 3.5]}
          />
          <Tooltip
            contentStyle={{ backgroundColor: "#111827", border: "1px solid #374151", borderRadius: 8, fontSize: 11 }}
            labelStyle={{ color: "#9ca3af" }}
            formatter={(v, name) => [
              typeof v === "number" ? `${v.toFixed(2)}×` : String(v),
              name === "price" ? "Price" : "Trail Stop",
            ]}
          />
          {/* Shaded area under price */}
          <Area type="monotone" dataKey="price" stroke="#34d399" strokeWidth={2} fill="#34d39912" dot={false} name="price" />
          {/* Trail stop line */}
          <Line type="monotone" dataKey="trail" stroke="#ef4444" strokeWidth={1.5} strokeDasharray="5 3" dot={false} name="trail" />
          {/* Entry marker */}
          <ReferenceLine
            x={1}
            stroke="#60a5fa"
            strokeWidth={1.5}
            label={{ value: "ENTRY", position: "insideTopRight", fill: "#60a5fa", fontSize: 9 }}
          />
          {/* Exit marker */}
          {exitIdx > 0 && (
            <ReferenceLine
              x={data[exitIdx].day}
              stroke="#ef4444"
              strokeWidth={1.5}
              label={{ value: "EXIT", position: "insideTopRight", fill: "#ef4444", fontSize: 9 }}
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
      <div className="flex gap-5 mt-2 text-xs">
        <div className="flex items-center gap-1.5">
          <div className="w-3 h-0.5 bg-emerald-400 rounded" />
          <span className="text-gray-400">Alpha price</span>
        </div>
        <div className="flex items-center gap-1.5">
          <div className="w-4 border-t-2 border-dashed border-red-400" />
          <span className="text-gray-400">Trailing stop (25% below peak)</span>
        </div>
      </div>
    </div>
  );
}

// ── Sub-components ─────────────────────────────────────────────────────────────

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  const match = title.match(/^(\d+)\s*—\s*(.+)$/);
  return (
    <section>
      <h2 className="flex items-baseline gap-3 mb-3 pb-2 border-b border-gray-800/80">
        {match ? (
          <>
            <span className="font-mono text-[10px] text-gray-600 font-medium tracking-widest flex-shrink-0 w-5 text-right">
              {match[1].padStart(2, "0")}
            </span>
            <span className="font-serif text-[15px] font-semibold text-white leading-snug">{match[2]}</span>
          </>
        ) : (
          <span className="font-serif text-[15px] font-semibold text-white leading-snug">{title}</span>
        )}
      </h2>
      {children}
    </section>
  );
}

function TierCard({
  color, icon, title, items, note
}: {
  color: "blue" | "amber" | "emerald";
  icon: string;
  title: string;
  items: { label: string; desc: string }[];
  note: string;
}) {
  const colors = {
    blue:    { border: "border-blue-900/40",    bg: "bg-blue-950/20",    text: "text-blue-400",    dot: "text-blue-400" },
    amber:   { border: "border-amber-900/40",   bg: "bg-amber-950/20",   text: "text-amber-400",   dot: "text-amber-400" },
    emerald: { border: "border-emerald-900/40", bg: "bg-emerald-950/20", text: "text-emerald-400", dot: "text-emerald-400" },
  }[color];

  return (
    <div className={`rounded-xl border ${colors.border} ${colors.bg} p-4`}>
      <div className={`font-serif font-semibold text-[13px] ${colors.text} mb-2`}>{icon} {title}</div>
      <ul className="space-y-1.5 mb-3">
        {items.map(({ label, desc }) => (
          <li key={label} className="flex gap-2 text-xs">
            <span className={`${colors.dot} mt-0.5 flex-shrink-0`}>•</span>
            <span><strong className="text-gray-200">{label}:</strong> {desc}</span>
          </li>
        ))}
      </ul>
      <p className="text-xs text-gray-500 border-t border-gray-700/50 pt-2">{note}</p>
    </div>
  );
}

function Gate({
  number, color, title, desc
}: {
  number: string;
  color: "blue" | "amber" | "emerald" | "purple" | "red" | "orange";
  title: string;
  desc: string;
}) {
  const textColor = {
    blue: "text-blue-400", amber: "text-amber-400", emerald: "text-emerald-400",
    purple: "text-purple-400", red: "text-red-400", orange: "text-orange-400",
  }[color];

  return (
    <div className="flex gap-3 bg-gray-800/40 rounded-xl p-3 border border-gray-700/30">
      <div className={`font-bold text-lg ${textColor} flex-shrink-0 w-5`}>{number}</div>
      <div>
        <div className={`font-serif text-[12.5px] font-semibold ${textColor} mb-0.5`}>{title}</div>
        <div className="text-[12px] text-gray-400 leading-relaxed">{desc}</div>
      </div>
    </div>
  );
}

function Callout({
  color, children, className = ""
}: {
  color: "blue" | "amber" | "emerald" | "red";
  children: React.ReactNode;
  className?: string;
}) {
  const styles = {
    blue:    "bg-blue-950/30 border-blue-800/40 text-blue-200",
    amber:   "bg-amber-950/30 border-amber-800/40 text-amber-200",
    emerald: "bg-emerald-950/30 border-emerald-800/40 text-emerald-200",
    red:     "bg-red-950/30 border-red-800/40 text-red-200",
  }[color];

  return (
    <div className={`rounded-xl border px-4 py-3 text-xs leading-relaxed ${styles} ${className}`}>
      {children}
    </div>
  );
}
