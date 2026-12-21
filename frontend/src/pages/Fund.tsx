import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  createManualTrade,
  fetchCurrentPositions,
  fetchFundCockpit,
  fetchRiskSummary,
  fetchSignalQueue,
  fetchStakingCarry,
  fetchStrategyLab,
  fetchTaoOverlay,
  updateManualStaking,
  updateManualTrade,
} from "../api";
import type {
  FundCockpitResponse,
  FundPosition,
  FundSignal,
  FundSignalQueue,
  PositionsCurrentResponse,
  RiskSummary,
  StakingCarryResponse,
  StrategyLabResponse,
  TaoOverlayResponse,
} from "../api";

function tao(value: number | null | undefined, digits = 2) {
  if (value == null) return "-";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)} TAO`;
}

function plainTao(value: number | null | undefined, digits = 2) {
  if (value == null) return "-";
  return `${value.toFixed(digits)} TAO`;
}

function pct(value: number | null | undefined, digits = 1) {
  if (value == null) return "-";
  return `${value >= 0 ? "+" : ""}${value.toFixed(digits)}%`;
}

function price(value: number | null | undefined) {
  if (value == null) return "-";
  return value < 0.001 ? value.toExponential(2) : value.toPrecision(5);
}

function pnlClass(value: number | null | undefined) {
  if (value == null) return "text-gray-500";
  return value >= 0 ? "text-emerald-300" : "text-red-300";
}

function today() {
  return new Date().toISOString().slice(0, 10);
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="grid gap-1 text-xs text-gray-500">
      <span>{label}</span>
      {children}
    </label>
  );
}

const inputClass = "rounded border border-gray-800 bg-gray-900 px-3 py-2 text-sm text-gray-100 outline-none focus:border-emerald-700";

function Pill({ children, tone = "gray" }: { children: React.ReactNode; tone?: "gray" | "green" | "amber" | "red" | "blue" }) {
  const cls = {
    gray: "bg-gray-900 text-gray-300 ring-gray-800",
    green: "bg-emerald-950 text-emerald-300 ring-emerald-800",
    amber: "bg-amber-950 text-amber-300 ring-amber-800",
    red: "bg-red-950 text-red-300 ring-red-800",
    blue: "bg-blue-950 text-blue-300 ring-blue-800",
  }[tone];
  return <span className={`inline-flex rounded px-2 py-1 text-xs ring-1 ${cls}`}>{children}</span>;
}

function StrategyName({ signal }: { signal: { display_name: string; code: string } }) {
  return (
    <div>
      <div className="font-medium text-gray-100">{signal.display_name}</div>
      <div className="text-[11px] uppercase tracking-wide text-gray-600">internal {signal.code}</div>
    </div>
  );
}

function Metric({ label, value, tone }: { label: string; value: React.ReactNode; tone?: string }) {
  return (
    <div className="border border-gray-800 bg-gray-950 px-4 py-3">
      <div className="text-xs text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-xl ${tone ?? "text-gray-100"}`}>{value}</div>
    </div>
  );
}

function ManualTradeForm({ onSaved }: { onSaved: () => void }) {
  const [form, setForm] = useState({
    netuid: "",
    strategy: "manual",
    source: "manual",
    entry_date: today(),
    entry_price: "",
    size_tao: "",
    alpha_qty: "",
    notes: "",
  });
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      const response = await createManualTrade({
        netuid: Number(form.netuid),
        strategy: form.strategy,
        source: form.source,
        entry_date: form.entry_date,
        entry_price: Number(form.entry_price),
        size_tao: Number(form.size_tao),
        alpha_qty: Number(form.alpha_qty),
        notes: form.notes || undefined,
      });
      setMessage(response.message);
      setForm({ ...form, netuid: "", entry_price: "", size_tao: "", alpha_qty: "", notes: "" });
      onSaved();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not add trade.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mb-5 border border-gray-800 bg-gray-950 p-4">
      <div className="mb-3">
        <h2 className="text-sm font-semibold text-gray-100">Add Tracked Trade</h2>
        <p className="mt-1 text-xs text-gray-500">
          Use this for trades you actually bought or paper trades you want Cockpit to track. Generated backtest positions are excluded from Cockpit.
        </p>
      </div>
      <form onSubmit={submit} className="grid grid-cols-1 gap-3 lg:grid-cols-8">
        <Field label="Subnet">
          <input required value={form.netuid} onChange={e => setForm({ ...form, netuid: e.target.value })} className={inputClass} placeholder="57" />
        </Field>
        <Field label="Strategy / source">
          <input value={form.strategy} onChange={e => setForm({ ...form, strategy: e.target.value })} className={inputClass} placeholder="manual" />
        </Field>
        <Field label="Trade type">
          <input value={form.source} onChange={e => setForm({ ...form, source: e.target.value })} className={inputClass} placeholder="actual or paper" />
        </Field>
        <Field label="Entry date">
          <input required type="date" value={form.entry_date} onChange={e => setForm({ ...form, entry_date: e.target.value })} className={inputClass} />
        </Field>
        <Field label="Entry price">
          <input required value={form.entry_price} onChange={e => setForm({ ...form, entry_price: e.target.value })} className={inputClass} placeholder="0.0123" />
        </Field>
        <Field label="Size TAO">
          <input required value={form.size_tao} onChange={e => setForm({ ...form, size_tao: e.target.value })} className={inputClass} placeholder="1.0" />
        </Field>
        <Field label="Alpha qty">
          <input required value={form.alpha_qty} onChange={e => setForm({ ...form, alpha_qty: e.target.value })} className={inputClass} placeholder="123.4" />
        </Field>
        <div className="flex items-end">
          <button disabled={busy} className="w-full rounded border border-emerald-800 bg-emerald-950 px-3 py-2 text-sm font-semibold text-emerald-300 disabled:opacity-50">
            {busy ? "Adding..." : "Add trade"}
          </button>
        </div>
        <div className="lg:col-span-8">
          <input value={form.notes} onChange={e => setForm({ ...form, notes: e.target.value })} className={`${inputClass} w-full`} placeholder="Notes, thesis, exchange, wallet, or execution detail" />
          {message && <div className="mt-2 text-xs text-gray-400">{message}</div>}
        </div>
      </form>
    </section>
  );
}

function Row({ label, value, tone }: { label: string; value: React.ReactNode; tone?: string }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <span className="text-gray-500">{label}</span>
      <span className={`font-mono text-xs ${tone ?? "text-gray-200"}`}>{value}</span>
    </div>
  );
}

function PositionUpdateForm({ positions, onSaved }: { positions: FundPosition[]; onSaved: () => void }) {
  const [form, setForm] = useState({
    id: "",
    action: "partial_sell" as "partial_sell" | "exit",
    event_date: today(),
    price: "",
    alpha_qty: "",
    tao_amount: "",
    fees_tao: "0",
    reason: "",
  });
  const [message, setMessage] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setMessage(null);
    try {
      const response = await updateManualTrade(Number(form.id), {
        action: form.action,
        event_date: form.event_date,
        price: form.price ? Number(form.price) : undefined,
        alpha_qty: form.alpha_qty ? Number(form.alpha_qty) : undefined,
        tao_amount: form.tao_amount ? Number(form.tao_amount) : undefined,
        fees_tao: Number(form.fees_tao || 0),
        reason: form.reason || undefined,
      });
      setMessage(response.message);
      onSaved();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not update position.");
    }
  }

  return (
    <section className="mb-5 border border-gray-800 bg-gray-950 p-4">
      <h2 className="text-sm font-semibold text-gray-100">Update Tracked Position</h2>
      <p className="mt-1 text-xs text-gray-500">Record a partial sell or final exit. This updates realized proceeds, fees, remaining alpha, and position status.</p>
      <form onSubmit={submit} className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-8">
        <Field label="Position">
          <select required value={form.id} onChange={e => setForm({ ...form, id: e.target.value })} className={inputClass}>
            <option value="">Select</option>
            {positions.map(p => <option key={p.id} value={p.id}>#{p.netuid} {p.name ?? "Unnamed"} · {p.strategy.display_name}</option>)}
          </select>
        </Field>
        <Field label="Action">
          <select value={form.action} onChange={e => setForm({ ...form, action: e.target.value as "partial_sell" | "exit" })} className={inputClass}>
            <option value="partial_sell">Partial sell</option>
            <option value="exit">Exit position</option>
          </select>
        </Field>
        <Field label="Date"><input type="date" value={form.event_date} onChange={e => setForm({ ...form, event_date: e.target.value })} className={inputClass} /></Field>
        <Field label="Sell price"><input value={form.price} onChange={e => setForm({ ...form, price: e.target.value })} className={inputClass} /></Field>
        <Field label="Alpha sold"><input value={form.alpha_qty} onChange={e => setForm({ ...form, alpha_qty: e.target.value })} className={inputClass} /></Field>
        <Field label="Proceeds TAO"><input value={form.tao_amount} onChange={e => setForm({ ...form, tao_amount: e.target.value })} className={inputClass} /></Field>
        <Field label="Fees TAO"><input value={form.fees_tao} onChange={e => setForm({ ...form, fees_tao: e.target.value })} className={inputClass} /></Field>
        <div className="flex items-end"><button className="w-full rounded border border-amber-800 bg-amber-950 px-3 py-2 text-sm font-semibold text-amber-300">Save update</button></div>
        <div className="lg:col-span-8">
          <input value={form.reason} onChange={e => setForm({ ...form, reason: e.target.value })} className={`${inputClass} w-full`} placeholder="Reason: target hit, stop, thesis changed, manual decision" />
          {message && <div className="mt-2 text-xs text-gray-400">{message}</div>}
        </div>
      </form>
    </section>
  );
}

function StakingUpdateForm({ positions, onSaved }: { positions: FundPosition[]; onSaved: () => void }) {
  const [form, setForm] = useState({
    id: "",
    is_staked: "true",
    validator_hotkey: "",
    stake_date: today(),
    unstake_date: "",
    rewards_tao: "0",
    notes: "",
  });
  const [message, setMessage] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setMessage(null);
    try {
      const response = await updateManualStaking(Number(form.id), {
        is_staked: form.is_staked === "true",
        validator_hotkey: form.validator_hotkey || undefined,
        stake_date: form.stake_date || undefined,
        unstake_date: form.unstake_date || undefined,
        rewards_tao: Number(form.rewards_tao || 0),
        notes: form.notes || undefined,
      });
      setMessage(response.message);
      onSaved();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not update staking.");
    }
  }

  return (
    <section className="mb-5 border border-gray-800 bg-gray-950 p-4">
      <h2 className="text-sm font-semibold text-gray-100">Update Staking Record</h2>
      <p className="mt-1 text-xs text-gray-500">Record whether this position is staked, where it is staked, and actual rewards earned. Recommendations remain decision support only.</p>
      <form onSubmit={submit} className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-7">
        <Field label="Position">
          <select required value={form.id} onChange={e => setForm({ ...form, id: e.target.value })} className={inputClass}>
            <option value="">Select</option>
            {positions.map(p => <option key={p.id} value={p.id}>#{p.netuid} {p.name ?? "Unnamed"} · {p.strategy.display_name}</option>)}
          </select>
        </Field>
        <Field label="Staked?">
          <select value={form.is_staked} onChange={e => setForm({ ...form, is_staked: e.target.value })} className={inputClass}>
            <option value="true">Staked</option>
            <option value="false">Not staked</option>
          </select>
        </Field>
        <Field label="Validator"><input value={form.validator_hotkey} onChange={e => setForm({ ...form, validator_hotkey: e.target.value })} className={inputClass} /></Field>
        <Field label="Stake date"><input type="date" value={form.stake_date} onChange={e => setForm({ ...form, stake_date: e.target.value })} className={inputClass} /></Field>
        <Field label="Unstake date"><input type="date" value={form.unstake_date} onChange={e => setForm({ ...form, unstake_date: e.target.value })} className={inputClass} /></Field>
        <Field label="Rewards TAO"><input value={form.rewards_tao} onChange={e => setForm({ ...form, rewards_tao: e.target.value })} className={inputClass} /></Field>
        <div className="flex items-end"><button className="w-full rounded border border-blue-800 bg-blue-950 px-3 py-2 text-sm font-semibold text-blue-300">Save staking</button></div>
        <div className="lg:col-span-7">
          <input value={form.notes} onChange={e => setForm({ ...form, notes: e.target.value })} className={`${inputClass} w-full`} placeholder="Notes about validator choice, reward claim, or unstake reason" />
          {message && <div className="mt-2 text-xs text-gray-400">{message}</div>}
        </div>
      </form>
    </section>
  );
}

function PageShell({ title, eyebrow, subtitle, children }: { title: string; eyebrow: string; subtitle?: string; children: React.ReactNode }) {
  return (
    <main className="mx-auto max-w-[1920px] px-4 py-7 text-white sm:px-6">
      <div className="mb-5">
        <p className="text-xs uppercase tracking-[0.22em] text-emerald-500/80">{eyebrow}</p>
        <h1 className="mt-2 font-serif text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <h3 className="mt-2 max-w-4xl text-sm font-normal leading-relaxed text-gray-500">{subtitle}</h3>}
      </div>
      {children}
    </main>
  );
}

function PositionTable({ positions, compact = false }: { positions: FundPosition[]; compact?: boolean }) {
  return (
    <div className="overflow-x-auto border border-gray-800 bg-gray-950">
      <table className="w-full min-w-[1180px] text-left text-sm">
        <thead>
          <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
            <th className="px-4 py-3">Position</th>
            <th className="px-3 py-3">Strategy</th>
            <th className="px-3 py-3 text-right">Size</th>
            <th className="px-3 py-3 text-right">Value</th>
            <th className="px-3 py-3 text-right">Price P&L</th>
            <th className="px-3 py-3 text-right">Carry</th>
            <th className="px-3 py-3 text-right">Total</th>
            <th className="px-3 py-3 text-right">Yield</th>
            <th className="px-4 py-3">Next</th>
          </tr>
        </thead>
        <tbody>
          {positions.length === 0 ? (
            <tr>
              <td colSpan={9} className="px-4 py-10 text-center text-gray-600">No open positions.</td>
            </tr>
          ) : positions.map(position => (
            <tr key={position.id} className="border-b border-gray-800/70 hover:bg-gray-900">
              <td className="px-4 py-3">
                <Link to={`/subnets/${position.netuid}`} className="font-medium text-gray-100 hover:text-emerald-300">
                  #{position.netuid} {position.name ?? "Unnamed subnet"}
                </Link>
                <div className="mt-1 text-xs text-gray-600">
                  entry {position.entry_date} · {position.held_days}d · {price(position.entry_price)} to {price(position.current_price)}
                </div>
              </td>
              <td className="px-3 py-3"><StrategyName signal={position.strategy} /></td>
              <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{plainTao(position.size_tao)}</td>
              <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{plainTao(position.current_value_tao)}</td>
              <td className={`px-3 py-3 text-right font-mono text-xs ${pnlClass(position.price_pnl_tao)}`}>{tao(position.price_pnl_tao)}</td>
              <td className="px-3 py-3 text-right font-mono text-xs text-blue-300">{tao(position.staking_carry_tao)}</td>
              <td className={`px-3 py-3 text-right font-mono text-xs ${pnlClass(position.total_pnl_tao)}`}>{tao(position.total_pnl_tao)}</td>
              <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{pct(position.staking_apy_30d_pct)}</td>
              <td className="px-4 py-3">
                <div className="flex flex-col gap-1">
                  <Pill tone={position.next_action === "Exit Watch" ? "red" : "green"}>{position.next_action}</Pill>
                  {!compact && <span className="text-xs text-gray-500">{position.staking_recommendation}</span>}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SignalList({ title, rows }: { title: string; rows: FundSignal[] }) {
  const tone = title === "Blocked by Risk" ? "red" : title === "Needs Review" ? "amber" : title === "Already Owned" ? "blue" : "green";
  return (
    <section className="border border-gray-800 bg-gray-950">
      <div className="flex items-center justify-between border-b border-gray-800 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-100">{title}</h2>
        <Pill tone={tone as "green" | "amber" | "red" | "blue"}>{rows.length}</Pill>
      </div>
      <div className="divide-y divide-gray-800/70">
        {rows.length === 0 ? (
          <div className="px-4 py-8 text-sm text-gray-600">Nothing here right now.</div>
        ) : rows.slice(0, 8).map(row => (
          <Link key={`${title}-${row.strategy.code}-${row.netuid}`} to={`/subnets/${row.netuid}`} className="block px-4 py-3 hover:bg-gray-900">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="font-medium text-gray-100">#{row.netuid} {row.name ?? "Unnamed subnet"}</div>
                <div className="mt-1 text-xs text-gray-500">{row.strategy.display_name} · size {plainTao(row.position_size_tao, 1)} · risk {plainTao(row.expected_risk_tao, 2)}</div>
              </div>
              <Pill tone={row.risk_status === "blocked" ? "red" : row.approval_required ? "amber" : "green"}>
                {row.risk_status === "blocked" ? "blocked" : row.approval_required ? "review" : "clear"}
              </Pill>
            </div>
            <div className="mt-2 grid grid-cols-1 gap-2 text-xs text-gray-500 md:grid-cols-3">
              <div><span className="text-gray-300">Thesis:</span> {row.thesis}</div>
              <div><span className="text-gray-300">Trigger:</span> {row.trigger}</div>
              <div><span className="text-gray-300">Invalidation:</span> {row.invalidation}</div>
            </div>
          </Link>
        ))}
      </div>
    </section>
  );
}

export function Cockpit() {
  const [data, setData] = useState<FundCockpitResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    const response = await fetchFundCockpit();
    if (!response) setError("Fund cockpit unavailable.");
    else {
      setData(response);
      setError(null);
    }
  }

  useEffect(() => {
    let active = true;
    fetchFundCockpit()
      .then(response => {
        if (!active) return;
        if (!response) setError("Fund cockpit unavailable.");
        else setData(response);
      })
      .catch(() => active && setError("Fund cockpit unavailable."));
    return () => { active = false; };
  }, []);

  if (error) return <PageShell title="Cockpit" eyebrow="Fund operating system"><div className="border border-red-900 bg-red-950/30 p-5 text-red-300">{error}</div></PageShell>;
  if (!data) return <PageShell title="Cockpit" eyebrow="Fund operating system"><div className="py-16 text-center text-gray-600">Loading cockpit...</div></PageShell>;

  const queue = data.action_queue.buckets;
  return (
    <PageShell title="Cockpit" eyebrow="Fund operating system" subtitle="Your tracked portfolio starts empty. Add an actual or paper trade below; Cockpit then tracks P&L, staking, risk, and sell/exit warnings from your own entries.">
      <ManualTradeForm onSaved={load} />
      <div className="grid grid-cols-1 gap-px bg-gray-800 md:grid-cols-4 xl:grid-cols-8">
        <Metric label="Capital deployed" value={plainTao(data.summary.capital_deployed_tao)} />
        <Metric label="Open P&L" value={tao(data.summary.open_pnl_tao)} tone={pnlClass(data.summary.open_pnl_tao)} />
        <Metric label="Realized P&L" value={tao(data.summary.realized_pnl_tao)} tone={pnlClass(data.summary.realized_pnl_tao)} />
        <Metric label="Carry earned" value={tao(data.summary.staking_carry_tao)} tone="text-blue-300" />
        <Metric label="Open positions" value={data.summary.open_positions} />
        <Metric label="New buy signals" value={data.summary.new_buy_signals} tone="text-emerald-300" />
        <Metric label="Needs review" value={data.summary.signals_needing_review} tone="text-amber-300" />
        <Metric label="Risk blocked" value={data.summary.risk_blocked_signals} tone="text-red-300" />
      </div>

      <div className="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-[1fr_360px]">
        <div className="grid grid-cols-1 gap-4">
          <SignalList title="New Buy" rows={queue["New Buy"]} />
          <SignalList title="Already Owned" rows={queue["Already Owned"]} />
          <SignalList title="Blocked by Risk" rows={queue["Blocked by Risk"]} />
        </div>
        <aside className="space-y-4">
          <section className="border border-gray-800 bg-gray-950 p-4">
            <h2 className="text-sm font-semibold text-gray-100">Risk Tape</h2>
            <div className="mt-4 space-y-3 text-sm">
              <Row label="Gross exposure" value={plainTao(data.risk.gross_exposure_tao)} />
              <Row label="Available open cap" value={plainTao(data.risk.available_total_open_tao)} />
              <Row label="Concentration" value={pct(data.risk.concentration_pct)} />
              <Row label="Top trade dependence" value={pct(data.risk.largest_winner_dependence_pct)} />
              <Row label="Ex-top-trade P&L" value={tao(data.risk.pnl_ex_top_trade_tao)} tone={pnlClass(data.risk.pnl_ex_top_trade_tao)} />
            </div>
            {data.risk.would_lose_without_top_trade && (
              <div className="mt-4 border border-amber-900 bg-amber-950/20 p-3 text-xs text-amber-300">
                Robustness warning: portfolio loses money without the largest winner.
              </div>
            )}
          </section>
          <section className="border border-gray-800 bg-gray-950 p-4">
            <h2 className="text-sm font-semibold text-gray-100">Top Attribution</h2>
            <div className="mt-3 space-y-2">
              {data.top_attribution.winners.slice(0, 3).map(position => (
                <Row key={`w-${position.id}`} label={`#${position.netuid}`} value={tao(position.total_pnl_tao)} tone={pnlClass(position.total_pnl_tao)} />
              ))}
            </div>
          </section>
        </aside>
      </div>
    </PageShell>
  );
}

export function Portfolio() {
  const [data, setData] = useState<PositionsCurrentResponse | null>(null);
  async function load() {
    setData(await fetchCurrentPositions());
  }
  useEffect(() => { load(); }, []);
  return (
    <PageShell title="Portfolio" eyebrow="Position and risk book" subtitle="Only trades you add or approve appear here. Use this page to record partial sells, exits, fees, and the reason for each update.">
      {data ? (
        <>
          <PositionUpdateForm positions={data.positions} onSaved={load} />
          <PositionTable positions={data.positions} />
        </>
      ) : <div className="py-16 text-center text-gray-600">Loading positions...</div>}
    </PageShell>
  );
}

export function Signals() {
  const [data, setData] = useState<FundSignalQueue | null>(null);
  useEffect(() => { fetchSignalQueue().then(setData); }, []);
  const buckets = data?.buckets;
  return (
    <PageShell title="Signals" eyebrow="Normalized action queue" subtitle="New Buy means a scanner setup fired and you do not track it yet. Already Owned means the setup still supports a tracked position. Blocked by Risk means the system would not add it under current limits.">
      {!buckets ? <div className="py-16 text-center text-gray-600">Loading signals...</div> : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <SignalList title="New Buy" rows={buckets["New Buy"]} />
          <SignalList title="Already Owned" rows={buckets["Already Owned"]} />
          <SignalList title="Needs Review" rows={buckets["Needs Review"]} />
          <SignalList title="Blocked by Risk" rows={buckets["Blocked by Risk"]} />
        </div>
      )}
    </PageShell>
  );
}

export function Risk() {
  const [data, setData] = useState<RiskSummary | null>(null);
  useEffect(() => { fetchRiskSummary().then(setData); }, []);
  return (
    <PageShell title="Risk" eyebrow="Capital protection" subtitle="Risk is calculated from tracked positions only: exposure, concentration, drawdown, blocked new buys, and liquidity warnings for subnets you own.">
      {!data ? <div className="py-16 text-center text-gray-600">Loading risk...</div> : (
        <>
          <div className="grid grid-cols-1 gap-px bg-gray-800 md:grid-cols-4">
            <Metric label="Gross exposure" value={plainTao(data.gross_exposure_tao)} />
            <Metric label="Available total cap" value={plainTao(data.available_total_open_tao)} />
            <Metric label="Concentration" value={pct(data.concentration_pct)} tone={data.concentration_pct > 40 ? "text-red-300" : "text-gray-100"} />
            <Metric label="Ex-top-trade P&L" value={tao(data.pnl_ex_top_trade_tao)} tone={pnlClass(data.pnl_ex_top_trade_tao)} />
          </div>
          <div className="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-2">
            <section className="border border-gray-800 bg-gray-950">
              <div className="border-b border-gray-800 px-4 py-3 text-sm font-semibold text-gray-100">Blocked Signals</div>
              <div className="divide-y divide-gray-800/70">
                {data.blocked_signals.length === 0 ? <div className="px-4 py-8 text-gray-600">No blocked signals.</div> : data.blocked_signals.map(row => (
                  <div key={`${row.strategy.code}-${row.netuid}`} className="px-4 py-3">
                    <div className="font-medium text-gray-100">#{row.netuid} {row.name ?? "Unnamed subnet"}</div>
                    <div className="mt-1 text-xs text-red-300">{row.strategy.display_name}: {row.risk_reason}</div>
                  </div>
                ))}
              </div>
            </section>
            <section className="border border-gray-800 bg-gray-950">
              <div className="border-b border-gray-800 px-4 py-3 text-sm font-semibold text-gray-100">Liquidity Warnings</div>
              <div className="divide-y divide-gray-800/70">
                {data.liquidity_warnings.length === 0 ? <div className="px-4 py-8 text-gray-600">No current liquidity warnings.</div> : data.liquidity_warnings.map(row => (
                  <div key={row.netuid} className="px-4 py-3">
                    <div className="font-medium text-gray-100">#{row.netuid} {row.name ?? "Unnamed subnet"}</div>
                    <div className="mt-1 text-xs text-amber-300">{row.message}</div>
                  </div>
                ))}
              </div>
            </section>
          </div>
        </>
      )}
    </PageShell>
  );
}

export function Staking() {
  const [data, setData] = useState<StakingCarryResponse | null>(null);
  async function load() {
    setData(await fetchStakingCarry());
  }
  useEffect(() => { load(); }, []);
  return (
    <PageShell title="Staking" eyebrow="Carry engine" subtitle="Record whether each tracked position is actually staked, the validator used, and actual rewards. The recommendation is advice only; nothing is staked automatically.">
      {!data ? <div className="py-16 text-center text-gray-600">Loading staking...</div> : (
        <>
          <StakingUpdateForm positions={data.positions} onSaved={load} />
          <div className="grid grid-cols-1 gap-px bg-gray-800 md:grid-cols-4">
            <Metric label="Estimated carry" value={tao(data.summary.estimated_carry_tao)} tone="text-blue-300" />
            <Metric label="Realized carry" value={tao(data.summary.realized_carry_tao)} />
            <Metric label="Open positions" value={data.summary.open_positions} />
            <Metric label="Mode" value={data.summary.tracking_mode.replace("_", " ")} />
          </div>
          <div className="mt-5">
            <PositionTable positions={data.positions} compact />
          </div>
        </>
      )}
    </PageShell>
  );
}

export function Research() {
  const [lab, setLab] = useState<StrategyLabResponse | null>(null);
  const [overlay, setOverlay] = useState<TaoOverlayResponse | null>(null);
  useEffect(() => {
    fetchStrategyLab().then(setLab);
    fetchTaoOverlay().then(setOverlay);
  }, []);
  const scorecards = useMemo(() => lab?.scorecards ?? [], [lab]);
  return (
    <PageShell title="Research" eyebrow="Strategy lab" subtitle="Promotion quality, robustness, top-winner dependence, and TAO overlay research. Futures and leverage remain paper-only.">
      {!lab ? <div className="py-16 text-center text-gray-600">Loading research...</div> : (
        <div className="overflow-x-auto border border-gray-800 bg-gray-950">
          <table className="w-full min-w-[1100px] text-left text-sm">
            <thead>
              <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                <th className="px-4 py-3">Strategy</th>
                <th className="px-3 py-3 text-right">Trades</th>
                <th className="px-3 py-3 text-right">Win</th>
                <th className="px-3 py-3 text-right">Median</th>
                <th className="px-3 py-3 text-right">Avg loss</th>
                <th className="px-3 py-3 text-right">P&L</th>
                <th className="px-3 py-3 text-right">Top winner</th>
                <th className="px-4 py-3">Gate</th>
              </tr>
            </thead>
            <tbody>
              {scorecards.map(row => (
                <tr key={row.strategy.code} className="border-b border-gray-800/70 hover:bg-gray-900">
                  <td className="px-4 py-3"><StrategyName signal={row.strategy} /></td>
                  <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{row.trades}</td>
                  <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{pct(row.win_rate_pct)}</td>
                  <td className={`px-3 py-3 text-right font-mono text-xs ${pnlClass(row.median_return_pct)}`}>{pct(row.median_return_pct)}</td>
                  <td className="px-3 py-3 text-right font-mono text-xs text-red-300">{tao(row.average_loss_tao)}</td>
                  <td className={`px-3 py-3 text-right font-mono text-xs ${pnlClass(row.total_pnl_tao)}`}>{tao(row.total_pnl_tao)}</td>
                  <td className="px-3 py-3 text-right font-mono text-xs text-gray-300">{pct(row.top_winner_dependence_pct)}</td>
                  <td className="px-4 py-3">{row.approved_core ? <Pill tone="green">core</Pill> : <span className="text-xs text-amber-300">{row.gate_failures.join(", ")}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {overlay && (
        <section className="mt-5 border border-gray-800 bg-gray-950 p-4">
          <h2 className="text-sm font-semibold text-gray-100">TAO Overlay</h2>
          <div className="mt-3 flex flex-wrap gap-2">
            <Pill tone="blue">{overlay.mode.replaceAll("_", " ")}</Pill>
            <Pill tone={overlay.live_futures_execution ? "red" : "green"}>live futures {overlay.live_futures_execution ? "enabled" : "disabled"}</Pill>
            <Pill tone={overlay.wallet_execution_enabled ? "red" : "green"}>wallet {overlay.wallet_execution_enabled ? "enabled" : "disabled"}</Pill>
          </div>
          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
            <div>
              <div className="text-xs uppercase tracking-wide text-gray-500">Research tracks</div>
              <ul className="mt-2 space-y-1 text-sm text-gray-300">{overlay.research_tracks.map(item => <li key={item}>{item}</li>)}</ul>
            </div>
            <div>
              <div className="text-xs uppercase tracking-wide text-gray-500">Required controls</div>
              <ul className="mt-2 space-y-1 text-sm text-gray-300">{overlay.risk_controls_required.map(item => <li key={item}>{item}</li>)}</ul>
            </div>
          </div>
        </section>
      )}
    </PageShell>
  );
}
