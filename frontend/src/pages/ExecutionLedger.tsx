import { useEffect, useState } from "react";
import {
  approveExecutionProposal,
  fetchExecutionLedger,
  fetchParityStatus,
  rejectExecutionProposal,
  seedExecutionProposals,
} from "../api";
import type { ExecutionLedgerResponse, ParityStatusResponse } from "../api";

function fmtTao(value: number | null | undefined) {
  if (value == null) return "—";
  return `${value.toFixed(3)} TAO`;
}

function fmtPrice(value: number | null | undefined) {
  if (value == null) return "—";
  return value < 0.001 ? value.toExponential(2) : value.toPrecision(5);
}

function fmtDate(value: string) {
  return new Date(value).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ExecutionLedger() {
  const [data, setData] = useState<ExecutionLedgerResponse | null>(null);
  const [parity, setParity] = useState<ParityStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [operator, setOperator] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  async function load() {
    const [ledgerResponse, parityResponse] = await Promise.all([
      fetchExecutionLedger(),
      fetchParityStatus(10),
    ]);
    if (!ledgerResponse) {
      setError("Execution ledger unavailable.");
      return;
    }
    setData(ledgerResponse);
    setParity(parityResponse);
    setError(null);
  }

  useEffect(() => {
    let active = true;
    fetchExecutionLedger()
      .then(response => {
        if (!active) return;
        if (!response) {
          setError("Execution ledger unavailable.");
          return;
        }
        setData(response);
      })
      .catch(() => {
        if (active) setError("Execution ledger unavailable.");
      });
    fetchParityStatus(10).then(response => {
      if (active) setParity(response);
    });
    return () => {
      active = false;
    };
  }, []);

  async function runAction(action: () => Promise<{ message: string }>, busyKey: string) {
    if (!operator.trim()) {
      setMessage("Operator name is required.");
      return;
    }
    setBusy(busyKey);
    setMessage(null);
    try {
      const response = await action();
      setMessage(response.message);
      await load();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Action failed.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mx-auto max-w-[1600px] px-4 py-8 text-white">
      <div className="mb-5 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Execution Ledger</h1>
          <p className="mt-1 text-xs text-gray-500">
            Read-only audit trail for approved tracked inserts and future fill reconciliation. Wallet trading is not enabled here.
          </p>
        </div>
        {data && (
          <span className={`rounded-full px-3 py-1 text-xs ring-1 ${
            data.summary.wallet_execution_enabled
              ? "bg-red-950 text-red-300 ring-red-800"
              : "bg-emerald-950 text-emerald-300 ring-emerald-800"
          }`}>
            wallet execution {data.summary.wallet_execution_enabled ? "enabled" : "disabled"}
          </span>
        )}
      </div>

      {error && <div className="rounded-lg border border-red-900 bg-red-950/30 p-4 text-sm text-red-300">{error}</div>}
      {!error && !data && <div className="py-12 text-center text-sm text-gray-500">Loading ledger…</div>}

      {data && (
        <>
          <section className="mb-5 rounded-xl border border-gray-800 bg-gray-950 p-5">
            <div className="mb-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div>
                <h2 className="text-sm font-semibold text-gray-100">Paper approval controls</h2>
                <p className="mt-1 text-xs text-gray-500">
                  Seeds proposals from scanner dry-run, then approves/rejects paper tracked inserts only. No wallet transaction is sent.
                </p>
              </div>
              {parity && (
                <span className={`rounded-full px-3 py-1 text-xs ring-1 ${
                  parity.passed
                    ? "bg-emerald-950 text-emerald-300 ring-emerald-800"
                    : "bg-red-950 text-red-300 ring-red-800"
                }`}>
                  parity {parity.matched_signals}/{parity.expected_signals} · {parity.failed_days} failed days
                </span>
              )}
            </div>
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-[220px_1fr_auto]">
              <input
                value={operator}
                onChange={event => setOperator(event.target.value)}
                placeholder="Operator name"
                className="rounded-lg border border-gray-800 bg-gray-900 px-3 py-2 text-sm text-gray-100 outline-none focus:border-emerald-700"
              />
              <input
                value={note}
                onChange={event => setNote(event.target.value)}
                placeholder="Optional approval note"
                className="rounded-lg border border-gray-800 bg-gray-900 px-3 py-2 text-sm text-gray-100 outline-none focus:border-emerald-700"
              />
              <button
                onClick={() => runAction(() => seedExecutionProposals(operator.trim(), note.trim() || undefined), "seed")}
                disabled={busy != null}
                className="rounded-lg border border-emerald-800 bg-emerald-950 px-4 py-2 text-sm font-semibold text-emerald-300 hover:bg-emerald-900 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy === "seed" ? "Seeding…" : "Seed proposals"}
              </button>
            </div>
            {message && (
              <div className="mt-3 rounded-lg border border-gray-800 bg-gray-900 px-3 py-2 text-xs text-gray-300">
                {message}
              </div>
            )}
          </section>

          <section className="mb-5 grid grid-cols-1 gap-px overflow-hidden rounded-xl border border-gray-800 bg-gray-800 md:grid-cols-4">
            <div className="bg-gray-950 p-5">
              <div className="text-xs text-gray-500">Events</div>
              <div className="mt-1 font-mono text-2xl text-gray-100">{data.summary.total_events}</div>
            </div>
            <div className="bg-gray-950 p-5">
              <div className="text-xs text-gray-500">Pending reconciliation</div>
              <div className="mt-1 font-mono text-2xl text-amber-300">{data.summary.pending_reconciliation}</div>
            </div>
            <div className="bg-gray-950 p-5">
              <div className="text-xs text-gray-500">Orphaned trade refs</div>
              <div className="mt-1 font-mono text-2xl text-gray-100">{data.summary.orphaned_trade_refs}</div>
            </div>
            <div className="bg-gray-950 p-5">
              <div className="text-xs text-gray-500">Real fill events</div>
              <div className="mt-1 font-mono text-2xl text-gray-100">{data.summary.real_fill_events}</div>
            </div>
          </section>

          {data.summary.warnings.length > 0 && (
            <div className="mb-5 rounded-xl border border-amber-900/70 bg-amber-950/20 p-4 text-sm text-amber-300">
              {data.summary.warnings.join(" · ")}
            </div>
          )}

          <div className="overflow-x-auto rounded-xl border border-gray-800 bg-gray-950">
            <table className="w-full min-w-[1100px] text-left text-sm">
              <thead>
                <tr className="border-b border-gray-800 text-xs uppercase tracking-wide text-gray-500">
                  <th className="px-4 py-3">Time</th>
                  <th className="px-3 py-3">Action</th>
                  <th className="px-3 py-3">Status</th>
                  <th className="px-3 py-3">Strategy</th>
                  <th className="px-3 py-3 text-right">Netuid</th>
                  <th className="px-3 py-3 text-right">Requested</th>
                  <th className="px-3 py-3 text-right">Price</th>
                  <th className="px-3 py-3">Operator</th>
                  <th className="px-4 py-3">Note / Error</th>
                  <th className="px-4 py-3">Paper action</th>
                </tr>
              </thead>
              <tbody>
                {data.entries.length === 0 ? (
                  <tr>
                    <td colSpan={10} className="px-4 py-10 text-center text-gray-600">
                      No ledger events yet. Approved tracked inserts will appear here.
                    </td>
                  </tr>
                ) : data.entries.map(entry => (
                  <tr key={entry.id} className="border-b border-gray-800/70 hover:bg-gray-900/60">
                    <td className="px-4 py-3 font-mono text-xs text-gray-400">{fmtDate(entry.created_at)}</td>
                    <td className="px-3 py-3 text-gray-300">{entry.action}</td>
                    <td className="px-3 py-3">
                      <span className="rounded bg-gray-900 px-2 py-1 text-xs text-gray-300 ring-1 ring-gray-800">
                        {entry.status}
                      </span>
                    </td>
                    <td className="px-3 py-3 font-semibold text-gray-100">{entry.strategy}</td>
                    <td className="px-3 py-3 text-right font-mono text-gray-300">{entry.netuid}</td>
                    <td className="px-3 py-3 text-right font-mono text-gray-300">{fmtTao(entry.requested_size_tao)}</td>
                    <td className="px-3 py-3 text-right font-mono text-gray-300">{fmtPrice(entry.requested_price)}</td>
                    <td className="px-3 py-3 text-gray-400">{entry.operator ?? "—"}</td>
                    <td className="max-w-[300px] px-4 py-3 text-xs text-gray-500">
                      {entry.error_message ?? entry.approval_note ?? "—"}
                    </td>
                    <td className="px-4 py-3">
                      {entry.status === "proposed" && entry.action === "tracked_insert" ? (
                        <div className="flex gap-2">
                          <button
                            onClick={() => runAction(() => approveExecutionProposal(entry.id, operator.trim(), note.trim() || undefined), `approve-${entry.id}`)}
                            disabled={busy != null}
                            className="rounded bg-emerald-950 px-2 py-1 text-xs font-semibold text-emerald-300 ring-1 ring-emerald-800 hover:bg-emerald-900 disabled:opacity-50"
                          >
                            {busy === `approve-${entry.id}` ? "…" : "Approve"}
                          </button>
                          <button
                            onClick={() => runAction(() => rejectExecutionProposal(entry.id, operator.trim(), note.trim() || undefined), `reject-${entry.id}`)}
                            disabled={busy != null}
                            className="rounded bg-red-950 px-2 py-1 text-xs font-semibold text-red-300 ring-1 ring-red-800 hover:bg-red-900 disabled:opacity-50"
                          >
                            {busy === `reject-${entry.id}` ? "…" : "Reject"}
                          </button>
                        </div>
                      ) : (
                        <span className="text-xs text-gray-700">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
