import { useEffect, useMemo, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import {
  ComposedChart,
  LineChart,
  Bar,
  Cell,
  Line,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  ReferenceArea,
  ReferenceLine,
  CartesianGrid,
} from "recharts";
import type { ConsensusInfo, SubnetDetail as ISubnetDetail, ScorePoint, PricePoint, SubnetMeta, DeregistrationInfo, FlowPoint, RotationSummary, SubnetNote } from "../api";
import { fetchConsensus, fetchSubnet, fetchScoreHistory, fetchPoolHistory, fetchSubnetYield, fetchFlowHistory, fetchRotations, fetchNotes, createNote, updateNote, deleteNote } from "../api";
import type { SubnetYield } from "../api";
import { ScoreBadge } from "../components/ScoreBadge";

// ── Constants ──────────────────────────────────────────────────────────────────
const ENTRY_SCORE    = 55;
const EXIT_SCORE     = 42;
const ENTRY_FLOW     = 60;
const ENTRY_POOL_MAX = 50_000;

// ── Helpers ────────────────────────────────────────────────────────────────────
function addDays(dateStr: string, days: number): string {
  const d = new Date(dateStr + "T00:00:00");
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function formatDate(d: string) {
  const dt = new Date(d + "T00:00:00");
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function formatPrice(v: number): string {
  if (!v) return "0";
  if (v < 0.0001) return v.toExponential(2);
  if (v < 0.01)   return v.toFixed(6);
  if (v < 1)      return v.toFixed(4);
  return v.toFixed(2);
}

/** Join weekly score checkpoints with the nearest daily price. */
function buildIndicatorData(scores: ScorePoint[], prices: PricePoint[]) {
  const priceByDate = new Map<string, number | null>();
  for (const p of prices) priceByDate.set(p.date, p.alpha_price_tao);

  return scores.map(s => {
    let price: number | null = priceByDate.get(s.date) ?? null;
    if (price === null) {
      for (let offset = 1; offset <= 4 && price === null; offset++) {
        price = priceByDate.get(addDays(s.date, -offset))
             ?? priceByDate.get(addDays(s.date,  offset))
             ?? null;
      }
    }
    return {
      date:            s.date,
      label:           formatDate(s.date),
      parabolic_score: s.parabolic_score,
      flow_score:      s.flow_score,
      liquidity_score: s.liquidity_score,
      quality_score:   s.quality_score,
      price,
    };
  });
}

// ── Tooltip: main indicator ────────────────────────────────────────────────────
function IndicatorTooltip({ active, payload, label }: {
  active?: boolean;
  payload?: Array<{ name: string; value: number }>;
  label?: string;
}) {
  if (!active || !payload?.length) return null;
  const map = Object.fromEntries(payload.map(p => [p.name, p.value]));
  return (
    <div className="bg-gray-900 border border-gray-700 rounded-xl p-3 text-xs shadow-xl min-w-[160px]">
      <div className="text-gray-400 mb-2 font-medium">{label}</div>
      {map["Parabolic"] != null && <TRow color="#10b981" label="Parabolic" val={map["Parabolic"].toFixed(1)} />}
      {map["Price"]     != null && <TRow color="#a78bfa" label="Price (TAO)" val={formatPrice(map["Price"])} />}
    </div>
  );
}

// Tooltip: components chart
function ComponentTooltip({ active, payload, label }: {
  active?: boolean;
  payload?: Array<{ name: string; value: number; color: string }>;
  label?: string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="bg-gray-900 border border-gray-700 rounded-xl p-3 text-xs shadow-xl min-w-[150px]">
      <div className="text-gray-400 mb-2 font-medium">{label}</div>
      {payload.map(p => <TRow key={p.name} color={p.color} label={p.name} val={p.value.toFixed(1)} />)}
    </div>
  );
}

function TRow({ color, label, val }: { color: string; label: string; val: string }) {
  return (
    <div className="flex justify-between gap-4 mb-0.5">
      <span style={{ color }} className="font-medium">{label}</span>
      <span className="text-white font-mono">{val}</span>
    </div>
  );
}

// ── Visual cue card ────────────────────────────────────────────────────────────
function StatCard({
  label, value, display, pass, passLabel,
}: {
  label: string;
  value: number;
  display: string;
  pass: boolean;
  passLabel: string;
}) {
  return (
    <div className={`relative bg-gray-900 rounded-xl p-4 border transition-colors ${
      pass ? "border-emerald-500/60 shadow-[0_0_12px_rgba(16,185,129,0.1)]" : "border-gray-800"
    }`}>
      {pass && (
        <span className="absolute top-2 right-2 flex items-center gap-1 text-emerald-400 text-xs font-semibold">
          <svg className="w-3.5 h-3.5" viewBox="0 0 20 20" fill="currentColor">
            <path fillRule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clipRule="evenodd" />
          </svg>
          {passLabel}
        </span>
      )}
      <div className="text-gray-400 text-xs mb-1">{label}</div>
      <div className="text-2xl font-bold text-white">{display}</div>
      <div className="mt-1.5 h-1 rounded-full bg-gray-800 overflow-hidden">
        <div
          className="h-full rounded-full transition-all duration-500"
          style={{
            width: `${Math.min(value, 100)}%`,
            background: pass ? "#10b981" : "#4b5563",
            opacity: 0.85,
          }}
        />
      </div>
    </div>
  );
}

// ── Setup hero ─────────────────────────────────────────────────────────────────
function SetupHero({ score, flowScore, taoReserve, priceChange30d }: {
  score: number;
  flowScore: number;
  taoReserve: number | null;
  priceChange30d?: number | null;
}) {
  const scoreOk  = score      >= ENTRY_SCORE;
  const flowOk   = flowScore  >= ENTRY_FLOW;
  const poolOk   = taoReserve != null && taoReserve < ENTRY_POOL_MAX;
  const priceOk  = priceChange30d == null || priceChange30d <= 5;
  const allPass  = scoreOk && flowOk && poolOk && priceOk;
  const anyPass  = scoreOk || flowOk || poolOk;

  return (
    <div className={`rounded-xl border p-4 mb-6 ${
      allPass
        ? "bg-emerald-950/30 border-emerald-700/50"
        : anyPass
          ? "bg-gray-900 border-gray-700/60"
          : "bg-gray-900/60 border-gray-800"
    }`}>
      <div className="flex items-start gap-4">
        {/* Status */}
        <div className="flex-shrink-0 mt-0.5">
          {allPass ? (
            <div className="w-8 h-8 rounded-full bg-emerald-500/20 border border-emerald-500/40 flex items-center justify-center">
              <svg className="w-4 h-4 text-emerald-400" viewBox="0 0 20 20" fill="currentColor">
                <path fillRule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clipRule="evenodd" />
              </svg>
            </div>
          ) : (
            <div className="w-8 h-8 rounded-full bg-gray-800 border border-gray-700 flex items-center justify-center">
              <svg className="w-4 h-4 text-gray-500" viewBox="0 0 20 20" fill="currentColor">
                <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm1-12a1 1 0 10-2 0v4a1 1 0 00.293.707l2.828 2.829a1 1 0 101.415-1.415L11 9.586V6z" clipRule="evenodd" />
              </svg>
            </div>
          )}
        </div>

        <div className="flex-1 min-w-0">
          {/* Headline */}
          <div className={`text-sm font-semibold mb-1 ${allPass ? "text-emerald-300" : "text-gray-300"}`}>
            {allPass
              ? "Setup active — all entry conditions met"
              : anyPass
                ? "Partial setup — waiting on remaining conditions"
                : "No setup — conditions not met"}
          </div>

          {/* What to look for */}
          <p className="text-xs text-gray-400 leading-relaxed mb-3">
            The trade is the <span className="text-white font-medium">gap between score and price</span>.
            When the Parabolic Score enters the green zone (≥{ENTRY_SCORE}) while the price line is still flat —
            capital is arriving but the price hasn't reacted yet.{" "}
            <span className="text-gray-300">That window is the entry.</span>{" "}
            Exit when the score falls below {EXIT_SCORE} — that's when capital stops flowing,
            regardless of how much price has already moved.
          </p>

          {/* Gate checklist */}
          <div className="flex flex-wrap gap-2">
            <Gate ok={scoreOk}  label={`Score ≥ ${ENTRY_SCORE}`}   />
            <Gate ok={flowOk}   label={`Flow ≥ ${ENTRY_FLOW}`}     />
            <Gate ok={poolOk}   label="Pool < 50k TAO"             />
            <Gate ok={priceOk}  label="Price flat / not chasing"   />
          </div>
        </div>
      </div>
    </div>
  );
}

function Gate({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span className={`inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full border ${
      ok
        ? "bg-emerald-900/40 border-emerald-700/50 text-emerald-300"
        : "bg-gray-800/60 border-gray-700/40 text-gray-500"
    }`}>
      {ok
        ? <svg className="w-3 h-3 flex-shrink-0" viewBox="0 0 20 20" fill="currentColor"><path fillRule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clipRule="evenodd" /></svg>
        : <svg className="w-3 h-3 flex-shrink-0" viewBox="0 0 20 20" fill="currentColor"><path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z" clipRule="evenodd" /></svg>
      }
      {label}
    </span>
  );
}

// ── Notes tab ─────────────────────────────────────────────────────────────────
function NotesTab({ netuid, notes, onNotesChange }: {
  netuid: number;
  notes: SubnetNote[];
  onNotesChange: (notes: SubnetNote[]) => void;
}) {
  const [draft, setDraft] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleCreate() {
    if (!draft.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const note = await createNote(netuid, draft.trim());
      onNotesChange([note, ...notes]);
      setDraft("");
    } catch {
      setError("Failed to save note. Check that the API is running.");
    } finally {
      setSaving(false);
    }
  }

  async function handleUpdate(id: number) {
    if (!editDraft.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const updated = await updateNote(netuid, id, editDraft.trim());
      onNotesChange(notes.map(n => n.id === id ? updated : n));
      setEditingId(null);
    } catch {
      setError("Failed to update note.");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(id: number) {
    setError(null);
    try {
      await deleteNote(netuid, id);
      onNotesChange(notes.filter(n => n.id !== id));
    } catch {
      setError("Failed to delete note.");
    }
  }

  function startEdit(note: SubnetNote) {
    setEditingId(note.id);
    setEditDraft(note.content);
  }

  function formatNoteDate(iso: string) {
    return new Date(iso).toLocaleString("en-US", {
      month: "short", day: "numeric", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  }

  return (
    <div className="space-y-4">
      {error && (
        <div className="rounded-lg border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm text-red-300 flex items-center justify-between">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="ml-4 text-red-500 hover:text-red-300 text-xs">✕</button>
        </div>
      )}
      {/* New note input */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-4">
        <div className="text-gray-400 text-xs font-semibold mb-2">New note</div>
        <textarea
          value={draft}
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) handleCreate(); }}
          placeholder="Write a note about this subnet… (Cmd+Enter to save)"
          className="w-full bg-gray-800/60 border border-gray-700/50 rounded-lg p-3 text-sm text-gray-200 placeholder-gray-600 resize-none focus:outline-none focus:border-emerald-700/60 focus:ring-1 focus:ring-emerald-700/40"
          rows={3}
        />
        <div className="flex justify-end mt-2">
          <button
            onClick={handleCreate}
            disabled={!draft.trim() || saving}
            className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-emerald-700/40 border border-emerald-700/50 text-emerald-300 hover:bg-emerald-700/60 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          >
            {saving ? "Saving…" : "Save note"}
          </button>
        </div>
      </div>

      {/* Notes list */}
      {notes.length === 0 ? (
        <div className="text-gray-600 text-sm text-center py-8">
          No notes yet. Add your first note above.
        </div>
      ) : (
        <div className="space-y-3">
          {notes.map(note => (
            <div key={note.id} className="rounded-xl border border-gray-800 bg-gray-900/40 p-4">
              {editingId === note.id ? (
                <>
                  <textarea
                    value={editDraft}
                    onChange={e => setEditDraft(e.target.value)}
                    onKeyDown={e => {
                      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) handleUpdate(note.id);
                      if (e.key === "Escape") setEditingId(null);
                    }}
                    className="w-full bg-gray-800/60 border border-gray-700/50 rounded-lg p-3 text-sm text-gray-200 resize-none focus:outline-none focus:border-emerald-700/60 focus:ring-1 focus:ring-emerald-700/40"
                    rows={Math.max(3, editDraft.split("\n").length)}
                    autoFocus
                  />
                  <div className="flex gap-2 justify-end mt-2">
                    <button
                      onClick={() => setEditingId(null)}
                      className="px-3 py-1 text-xs text-gray-500 hover:text-gray-300 transition-colors"
                    >
                      Cancel
                    </button>
                    <button
                      onClick={() => handleUpdate(note.id)}
                      disabled={!editDraft.trim() || saving}
                      className="px-3 py-1 text-xs font-semibold rounded-lg bg-emerald-700/40 border border-emerald-700/50 text-emerald-300 hover:bg-emerald-700/60 disabled:opacity-40 transition-colors"
                    >
                      {saving ? "Saving…" : "Update"}
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <p className="text-gray-200 text-sm whitespace-pre-wrap leading-relaxed">{note.content}</p>
                  <div className="flex items-center justify-between mt-3 pt-2 border-t border-gray-800">
                    <div className="text-gray-600 text-xs">
                      {formatNoteDate(note.created_at)}
                      {note.updated_at !== note.created_at && (
                        <span className="ml-2 text-gray-700">(edited)</span>
                      )}
                    </div>
                    <div className="flex gap-2">
                      <button
                        onClick={() => startEdit(note)}
                        className="text-xs text-gray-500 hover:text-gray-300 transition-colors px-2 py-0.5 rounded hover:bg-gray-800"
                      >
                        Edit
                      </button>
                      <button
                        onClick={() => handleDelete(note.id)}
                        className="text-xs text-red-600 hover:text-red-400 transition-colors px-2 py-0.5 rounded hover:bg-red-950/30"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                </>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ── About tab components ───────────────────────────────────────────────────────
function DeregRisk({ d }: { d: DeregistrationInfo }) {
  const pct = d.safety_pct ?? 0;
  const color = pct >= 80 ? "text-emerald-400" : pct >= 50 ? "text-yellow-400" : pct >= 20 ? "text-orange-400" : "text-red-400";
  const label = pct >= 80 ? "Safe" : pct >= 50 ? "Moderate risk" : pct >= 20 ? "High risk" : "Critical risk";
  const barColor = pct >= 80 ? "#10b981" : pct >= 50 ? "#f59e0b" : pct >= 20 ? "#f97316" : "#ef4444";
  return (
    <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
      <div className="text-gray-400 text-xs mb-1">Deregistration Safety</div>
      <div className={`text-lg font-bold ${color}`}>{label}</div>
      <div className="mt-1.5 h-1 rounded-full bg-gray-800 overflow-hidden">
        <div className="h-full rounded-full" style={{ width: `${pct}%`, background: barColor }} />
      </div>
      <div className="mt-1 text-gray-600 text-xs">
        Rank {d.rank} of {d.total_subnets} — {pct}% safety (100% = safest)
      </div>
    </div>
  );
}

function MetaCard({ label, value }: { label: string; value: string | number | null | undefined }) {
  if (value == null) return null;
  return (
    <div className="bg-gray-800/50 rounded-lg p-3">
      <div className="text-gray-500 text-xs mb-0.5">{label}</div>
      <div className="text-gray-200 text-sm font-medium">{value}</div>
    </div>
  );
}

function AboutTab({ meta, deregistration, ownerHotkey, netuid }: {
  meta: SubnetMeta | null;
  deregistration: DeregistrationInfo | null;
  ownerHotkey: string | null;
  netuid: number;
}) {
  const taostatsUrl = `https://taostats.io/subnets/${netuid}`;

  return (
    <div className="space-y-5">
      {/* Description */}
      <div className="rounded-xl border border-gray-800 bg-gray-900/60 p-5">
        {meta?.category && (
          <span className="inline-block mb-2 text-xs font-semibold uppercase tracking-wider px-2 py-0.5 rounded bg-gray-700/60 text-gray-300">
            {meta.category}
          </span>
        )}
        {meta?.description ? (
          <p className="text-gray-300 text-sm leading-relaxed">{meta.description}</p>
        ) : (
          <p className="text-gray-600 text-sm italic">
            No description available yet. Visit TaoStats for more information about this subnet.
          </p>
        )}

        {/* Links */}
        <div className="flex flex-wrap gap-2 mt-4">
          <a
            href={taostatsUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-blue-900/30 border border-blue-800/50 text-blue-300 hover:bg-blue-900/50 transition-colors"
          >
            <svg className="w-3 h-3" viewBox="0 0 20 20" fill="currentColor"><path d="M11 3a1 1 0 100 2h2.586l-6.293 6.293a1 1 0 101.414 1.414L15 6.414V9a1 1 0 102 0V4a1 1 0 00-1-1h-5z"/><path d="M5 5a2 2 0 00-2 2v8a2 2 0 002 2h8a2 2 0 002-2v-3a1 1 0 10-2 0v3H5V7h3a1 1 0 000-2H5z"/></svg>
            TaoStats
          </a>
          {meta?.github_url && (
            <a
              href={meta.github_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-gray-800 border border-gray-700 text-gray-300 hover:bg-gray-700 transition-colors"
            >
              <svg className="w-3 h-3" fill="currentColor" viewBox="0 0 24 24"><path d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z"/></svg>
              GitHub
            </a>
          )}
          {meta?.website_url && (
            <a
              href={meta.website_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-gray-800 border border-gray-700 text-gray-300 hover:bg-gray-700 transition-colors"
            >
              <svg className="w-3 h-3" viewBox="0 0 20 20" fill="currentColor"><path fillRule="evenodd" d="M4.083 9h1.946c.089-1.546.383-2.97.837-4.118A6.004 6.004 0 004.083 9zM10 2a8 8 0 100 16A8 8 0 0010 2zm0 2c-.076 0-.232.032-.465.262-.238.234-.497.623-.737 1.182-.389.907-.673 2.142-.766 3.556h3.936c-.093-1.414-.377-2.649-.766-3.556-.24-.56-.5-.948-.737-1.182C10.232 4.032 10.076 4 10 4zm3.971 5c-.089-1.546-.383-2.97-.837-4.118A6.004 6.004 0 0115.917 9h-1.946zm-2.003 2H8.032c.093 1.414.377 2.649.766 3.556.24.56.5.948.737 1.182.233.23.389.262.465.262.076 0 .232-.032.465-.262.238-.234.498-.623.737-1.182.389-.907.673-2.142.766-3.556zm1.166 4.118c.454-1.147.748-2.572.837-4.118h1.946a6.004 6.004 0 01-2.783 4.118zm-6.268 0C6.412 13.97 6.118 12.546 6.03 11H4.083a6.004 6.004 0 002.783 4.118z" clipRule="evenodd"/></svg>
              Website
            </a>
          )}
          {meta?.discord_url && (
            <a
              href={meta.discord_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-indigo-900/30 border border-indigo-800/50 text-indigo-300 hover:bg-indigo-900/50 transition-colors"
            >
              <svg className="w-3 h-3" fill="currentColor" viewBox="0 0 24 24"><path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057c.002.022.013.043.031.057a19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994a.076.076 0 0 0-.041-.106 13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.03zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"/></svg>
              Discord
            </a>
          )}
          {meta?.twitter_url && (
            <a
              href={meta.twitter_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-gray-800 border border-gray-700 text-gray-300 hover:bg-gray-700 transition-colors"
            >
              <svg className="w-3 h-3" fill="currentColor" viewBox="0 0 24 24"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>
              X / Twitter
            </a>
          )}
        </div>
      </div>

      {/* On-chain stats */}
      <div>
        <h3 className="text-gray-400 text-xs font-semibold uppercase tracking-wider mb-2">On-Chain Stats</h3>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
          <MetaCard label="Active Validators" value={meta?.active_validators} />
          <MetaCard label="Active Miners" value={meta?.active_miners} />
          <MetaCard label="Total Keys" value={meta?.active_keys} />
          <MetaCard label="Epoch Tempo (blocks)" value={meta?.tempo} />
          <MetaCard label="Immunity Period (blocks)" value={meta?.immunity_period != null ? meta.immunity_period.toLocaleString() : null} />
          <MetaCard
            label="Registration Cost"
            value={meta?.registration_cost_tao != null
              ? `${meta.registration_cost_tao.toFixed(4)} TAO`
              : null}
          />
          <MetaCard
            label="Registered"
            value={meta?.registration_timestamp
              ? new Date(meta.registration_timestamp).toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" })
              : null}
          />
          {meta?.registration_timestamp && (
            <MetaCard
              label="Subnet Age"
              value={`${Math.floor((Date.now() - new Date(meta.registration_timestamp).getTime()) / 86400_000)} days`}
            />
          )}
          {ownerHotkey && (
            <MetaCard label="Owner Hotkey" value={`${ownerHotkey.slice(0, 12)}…`} />
          )}
        </div>
      </div>

      {/* Deregistration risk */}
      {deregistration && (
        <div>
          <h3 className="text-gray-400 text-xs font-semibold uppercase tracking-wider mb-2">Deregistration Risk</h3>
          <DeregRisk d={deregistration} />
          <p className="text-gray-600 text-xs mt-1.5 leading-relaxed">
            Source: TaoStats pruning endpoint. Pruning rank 1 = first in line to be replaced when a new subnet registers.
            Safety % = rank ÷ total × 100 (100% = furthest from deregistration).
            TaoStats may display this differently — compare the raw rank if the labels look reversed.
          </p>
        </div>
      )}

      {/* Data notice */}
      <div className="text-gray-600 text-xs border-t border-gray-800 pt-3">
        Descriptions are curated manually. On-chain stats update every pipeline epoch (~72 min).
        For real-time metagraph data visit TaoStats.
      </div>
    </div>
  );
}

// ── Main page ──────────────────────────────────────────────────────────────────
export function SubnetDetail() {
  const { netuid } = useParams<{ netuid: string }>();
  const navigate   = useNavigate();
  const id         = Number(netuid);

  const [detail,    setDetail]    = useState<ISubnetDetail | null>(null);
  const [scores,    setScores]    = useState<ScorePoint[]>([]);
  const [prices,    setPrices]    = useState<PricePoint[]>([]);
  const [consensus, setConsensus] = useState<ConsensusInfo | null>(null);
  const [yieldData, setYieldData] = useState<SubnetYield | null>(null);
  const [flowData,    setFlowData]    = useState<FlowPoint[]>([]);
  const [flowDays,    setFlowDays]    = useState<30 | 90 | 415>(90);
  const [priceDays,   setPriceDays]   = useState<30 | 90 | 415>(90);
  const [rotations,   setRotations]   = useState<RotationSummary | null>(null);
  const [loading,     setLoading]     = useState(true);
  const [activeTab,   setActiveTab]   = useState<"analytics" | "about" | "notes">("analytics");
  const [notes,       setNotes]       = useState<SubnetNote[]>([]);

  useEffect(() => {
    Promise.all([
      fetchSubnet(id),
      fetchScoreHistory(id, 415),
      fetchPoolHistory(id, 415),
      fetchConsensus(id),
      fetchSubnetYield(id),
      fetchFlowHistory(id, 90),
      fetchRotations(id),
      fetchNotes(id),
    ])
      .then(([d, s, p, c, y, f, r, n]) => {
        setDetail(d);
        setScores(s);
        setPrices(p);
        setConsensus(c);
        setYieldData(y);
        setFlowData(f);
        setRotations(r);
        setNotes(n as SubnetNote[]);
      })
      .finally(() => setLoading(false));
  }, [id]);

  // Reload flow data when window changes
  useEffect(() => {
    fetchFlowHistory(id, flowDays).then(setFlowData);
  }, [id, flowDays]);

  const indicatorData = useMemo(() => buildIndicatorData(scores, prices), [scores, prices]);

  const priceDomain = useMemo<[number, number] | ["auto", "auto"]>(() => {
    const vals = indicatorData.map(d => d.price).filter((v): v is number => v !== null && v > 0);
    if (!vals.length) return ["auto", "auto"];
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = (hi - lo) * 0.12 || hi * 0.12;
    return [Math.max(0, lo - pad), hi + pad];
  }, [indicatorData]);

  if (loading) return <div className="p-8 text-gray-400">Loading…</div>;
  if (!detail) return <div className="p-8 text-red-400">Subnet not found.</div>;

  const s = detail.latest_score;
  const p = detail.latest_pool;

  const scoreVal = s?.parabolic_score ?? 0;
  const flowVal  = s?.flow_score      ?? 0;
  const liqVal   = s?.liquidity_score ?? 0;
  const qualVal  = s?.quality_score   ?? 0;

  // For price change we derive from prices array (last vs 30d ago)
  const priceChange30d = (() => {
    if (prices.length < 2) return null;
    const latest = prices[prices.length - 1]?.alpha_price_tao;
    const ago = prices.find(p => {
      const d1 = new Date(prices[prices.length - 1].date + "T00:00:00");
      const d2 = new Date(p.date + "T00:00:00");
      return (d1.getTime() - d2.getTime()) >= 29 * 86400_000;
    })?.alpha_price_tao;
    if (!latest || !ago || ago <= 0) return null;
    return (latest - ago) / ago * 100;
  })();

  const axisStyle = { fontSize: 10, fill: "#6b7280" };

  return (
    <div className="p-6 max-w-[1920px] mx-auto">
      <button onClick={() => navigate("/")} className="text-gray-400 hover:text-white text-sm mb-4">
        ← Leaderboard
      </button>

      {/* ── Header ──────────────────────────────────────────────────── */}
      <div className="flex items-center gap-3 mb-4">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-2xl font-bold text-white">
              {detail.name ?? `subnet-${detail.netuid}`}
              <span className="ml-2 text-gray-500 text-lg font-normal">#{detail.netuid}</span>
            </h1>
            {detail.meta?.category && (
              <span className="text-xs font-semibold px-2 py-0.5 rounded bg-gray-700/60 text-gray-300 uppercase tracking-wider">
                {detail.meta.category}
              </span>
            )}
            {detail.deregistration && (() => {
              const pct = detail.deregistration.safety_pct ?? 0;
              if (pct < 20) return <span className="text-xs px-2 py-0.5 rounded bg-red-900/40 border border-red-700/50 text-red-300 font-semibold">⚠ High dereg risk</span>;
              if (pct < 50) return <span className="text-xs px-2 py-0.5 rounded bg-orange-900/40 border border-orange-700/50 text-orange-300">⚠ Moderate risk</span>;
              return null;
            })()}
          </div>
          {detail.owner_hotkey && (
            <p className="text-gray-500 text-xs mt-0.5 font-mono">{detail.owner_hotkey}</p>
          )}
        </div>
        {s && <ScoreBadge score={scoreVal} />}
      </div>

      {/* ── Tab navigation ─────────────────────────────────────────── */}
      <div className="flex gap-1 mb-5 border-b border-gray-800">
        {(["analytics", "about", "notes"] as const).map(tab => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            className={`px-4 py-2 text-sm font-medium transition-colors border-b-2 -mb-px ${
              activeTab === tab
                ? "text-white border-emerald-500"
                : "text-gray-500 border-transparent hover:text-gray-300"
            }`}
          >
            {tab === "analytics" ? "Analytics" : tab === "about" ? "About" : (
              <span className="flex items-center gap-1.5">
                Notes
                {notes.length > 0 && (
                  <span className="text-[10px] bg-gray-700 text-gray-300 px-1.5 py-0.5 rounded-full font-mono">
                    {notes.length}
                  </span>
                )}
              </span>
            )}
          </button>
        ))}
      </div>

      {activeTab === "about" && (
        <AboutTab
          meta={detail.meta}
          deregistration={detail.deregistration}
          ownerHotkey={detail.owner_hotkey}
          netuid={detail.netuid}
        />
      )}

      {activeTab === "notes" && (
        <NotesTab
          netuid={detail.netuid}
          notes={notes}
          onNotesChange={setNotes}
        />
      )}

      {activeTab === "analytics" && (<>

      {/* ── Setup hero ──────────────────────────────────────────────── */}
      {s && (
        <SetupHero
          score={scoreVal}
          flowScore={flowVal}
          taoReserve={p?.tao_reserve ?? null}
          priceChange30d={priceChange30d}
        />
      )}

      {/* ── Score + pool cards ───────────────────────────────────────── */}
      {s && (
        <div className="grid grid-cols-4 gap-3 mb-4">
          <StatCard
            label="Parabolic Score"
            value={scoreVal}
            display={scoreVal.toFixed(1)}
            pass={scoreVal >= ENTRY_SCORE}
            passLabel="Entry zone"
          />
          <StatCard
            label="Flow Score"
            value={flowVal}
            display={flowVal.toFixed(1)}
            pass={flowVal >= ENTRY_FLOW}
            passLabel="Active"
          />
          <StatCard
            label="Liquidity Score"
            value={liqVal}
            display={liqVal.toFixed(1)}
            pass={liqVal >= 65}
            passLabel="Strong"
          />
          <StatCard
            label="Quality Score"
            value={qualVal}
            display={qualVal.toFixed(1)}
            pass={qualVal >= 55}
            passLabel="Good"
          />
        </div>
      )}

      {p && (
        <div className="grid grid-cols-3 gap-3 mb-6">
          {/* Pool size card — green if < 50k */}
          <div className={`relative bg-gray-900 rounded-xl p-4 border transition-colors ${
            p.tao_reserve != null && p.tao_reserve < ENTRY_POOL_MAX
              ? "border-emerald-500/60 shadow-[0_0_12px_rgba(16,185,129,0.1)]"
              : "border-gray-800"
          }`}>
            {p.tao_reserve != null && p.tao_reserve < ENTRY_POOL_MAX && (
              <span className="absolute top-2 right-2 flex items-center gap-1 text-emerald-400 text-xs font-semibold">
                <svg className="w-3.5 h-3.5" viewBox="0 0 20 20" fill="currentColor">
                  <path fillRule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clipRule="evenodd" />
                </svg>
                Small pool
              </span>
            )}
            <div className="text-gray-400 text-xs mb-1">TAO Reserve</div>
            <div className="text-lg font-mono text-white">
              {p.tao_reserve != null
                ? p.tao_reserve.toLocaleString(undefined, { maximumFractionDigits: 0 })
                : "—"}
            </div>
          </div>

          <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
            <div className="text-gray-400 text-xs mb-1">Price (TAO)</div>
            <div className="text-lg font-mono text-white">
              {p.alpha_price_tao != null ? formatPrice(p.alpha_price_tao) : "—"}
            </div>
          </div>

          <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
            <div className="text-gray-400 text-xs mb-1">Slippage 1k TAO</div>
            <div className="text-lg font-mono text-white">
              {p.slippage_1k_tao != null ? `${(p.slippage_1k_tao * 100).toFixed(2)}%` : "—"}
            </div>
          </div>
        </div>
      )}

      {/* ── Smart Money / Consensus panel ───────────────────────── */}
      {consensus && consensus.validator_count >= 2 && (
        <div className={`rounded-xl border p-4 mb-6 ${
          consensus.validator_count >= 3
            ? "bg-purple-950/30 border-purple-700/50"
            : "bg-yellow-950/20 border-yellow-800/40"
        }`}>
          <div className="flex items-start gap-3">
            <div className={`flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold ${
              consensus.validator_count >= 3
                ? "bg-purple-500/20 border border-purple-500/40 text-purple-300"
                : "bg-yellow-500/10 border border-yellow-600/30 text-yellow-400"
            }`}>
              ◈
            </div>
            <div className="flex-1">
              <div className={`text-sm font-semibold mb-1 ${
                consensus.validator_count >= 3 ? "text-purple-300" : "text-yellow-300"
              }`}>
                {consensus.validator_count >= 3
                  ? `Smart money consensus — ${consensus.validator_count} top validators positioned`
                  : `${consensus.validator_count} top validators staked here`}
              </div>
              <p className="text-xs text-gray-400 leading-relaxed mb-3">
                Top-ranked validators (by global alpha rank) are currently staked in this subnet.
                When multiple informed participants are positioned here alongside a high parabolic score,
                it suggests insider conviction — not just algorithmic signal.
                Signal strength: <span className="text-white font-medium">{consensus.signal_strength.toFixed(0)}/100</span>.
              </p>
              {consensus.validators.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {consensus.validators.map(v => (
                    <span key={v.hotkey} className="inline-flex items-center gap-1.5 bg-gray-800/60 rounded-lg px-2.5 py-1 text-xs">
                      <span className="text-purple-400 font-mono text-[10px]">#{v.alpha_rank ?? "?"}</span>
                      <span className="text-gray-200">{v.name ?? v.hotkey}</span>
                      {v.dominance != null && (
                        <span className="text-gray-500">{v.dominance.toFixed(1)}%</span>
                      )}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── Yield + Validator Selector panel ────────────────────────── */}
      {yieldData && (yieldData.subnet_apy_30d != null || yieldData.validators.length > 0) && (
        <div className="rounded-xl border border-emerald-900/40 bg-emerald-950/15 p-4 mb-6">
          {/* Header */}
          <div className="flex items-center justify-between mb-3">
            <div>
              <div className="text-emerald-400 text-sm font-semibold">
                Staking Yield — Which validator to stake with
              </div>
              <div className="text-gray-500 text-xs mt-0.5">
                Adj. APY = Subnet APY × (1 − take) × vtrust · sorted by risk-adjusted yield
              </div>
            </div>
            <div className="text-right">
              {yieldData.subnet_apy_30d != null && (
                <div className={`text-2xl font-bold font-mono ${yieldData.subnet_apy_30d >= 1000 ? "text-amber-400" : "text-emerald-300"}`}>
                  {yieldData.subnet_apy_30d >= 10_000
                    ? `${(yieldData.subnet_apy_30d / 1000).toFixed(0)}k%`
                    : yieldData.subnet_apy_30d >= 1_000
                    ? `${(yieldData.subnet_apy_30d / 1000).toFixed(1)}k%`
                    : `${yieldData.subnet_apy_30d.toFixed(0)}%`}
                </div>
              )}
              <div className="text-gray-500 text-xs">subnet APY (30d)</div>
            </div>
          </div>

          {/* 7d vs 30d comparison */}
          {yieldData.subnet_apy_7d != null && yieldData.subnet_apy_30d != null && (
            <div className="flex gap-4 mb-4 text-xs flex-wrap">
              <span className="text-gray-500">7d APY: <span className="text-gray-300 font-mono">{yieldData.subnet_apy_7d >= 1000 ? `${(yieldData.subnet_apy_7d/1000).toFixed(1)}k%` : `${yieldData.subnet_apy_7d.toFixed(0)}%`}</span></span>
              <span className="text-gray-500">30d APY: <span className={`font-mono ${yieldData.subnet_apy_30d >= 1000 ? "text-amber-400" : "text-emerald-300"}`}>{yieldData.subnet_apy_30d >= 1000 ? `${(yieldData.subnet_apy_30d/1000).toFixed(1)}k%` : `${yieldData.subnet_apy_30d.toFixed(0)}%`}</span></span>
              {yieldData.yield_adjusted_score != null && (
                <span className="text-gray-500 ml-auto">Yield-adj score: <span className="text-white font-mono font-bold">{yieldData.yield_adjusted_score.toFixed(1)}</span></span>
              )}
            </div>
          )}

          {/* Position sizing + EMA context */}
          {(detail.latest_pool?.tao_reserve != null || detail.latest_score?.flow_ema_slope != null) && (
            <div className="flex flex-wrap gap-3 mb-4 text-xs">
              {detail.latest_pool?.tao_reserve != null && (() => {
                const reserve = detail.latest_pool!.tao_reserve!;
                const normal   = reserve * 0.05;
                const stressed = reserve * 0.02;
                return (
                  <div className="bg-gray-800/40 rounded-lg px-3 py-2 border border-gray-700/30">
                    <div className="text-gray-500 mb-0.5">Position sizing (pool depth rule)</div>
                    <div className="text-gray-200 font-mono">
                      Normal: <span className="text-white font-bold">{normal.toLocaleString(undefined, { maximumFractionDigits: 0 })} TAO</span>
                      <span className="text-gray-600 mx-1.5">·</span>
                      Stressed: <span className="text-yellow-400 font-bold">{stressed.toLocaleString(undefined, { maximumFractionDigits: 0 })} TAO</span>
                    </div>
                    <div className="text-gray-600 mt-0.5">5% / 2% of {reserve.toLocaleString(undefined, { maximumFractionDigits: 0 })} TAO pool</div>
                  </div>
                );
              })()}
              {detail.latest_score?.flow_ema_slope != null && (() => {
                const slope = detail.latest_score!.flow_ema_slope!;
                const ema   = detail.latest_score!.flow_ema_30d;
                const accel = slope > 50;
                const decel = slope < -50;
                return (
                  <div className={`rounded-lg px-3 py-2 border ${accel ? "bg-emerald-950/30 border-emerald-800/40" : decel ? "bg-red-950/30 border-red-800/40" : "bg-gray-800/40 border-gray-700/30"}`}>
                    <div className="text-gray-500 mb-0.5">Taoflow EMA (30-day half-life)</div>
                    <div className="font-mono">
                      <span className={accel ? "text-emerald-300" : decel ? "text-red-400" : "text-gray-400"}>
                        {accel ? "↑ Accelerating" : decel ? "↓ Decelerating" : "→ Flat"}
                      </span>
                      <span className="text-gray-600 mx-1.5">·</span>
                      <span className="text-gray-400">
                        slope {slope >= 0 ? "+" : ""}{slope.toFixed(0)} TAO/day
                      </span>
                    </div>
                    {ema != null && (
                      <div className="text-gray-600 mt-0.5">EMA: {ema >= 0 ? "+" : ""}{ema.toLocaleString(undefined, { maximumFractionDigits: 0 })} TAO/day net inflow</div>
                    )}
                  </div>
                );
              })()}
              {detail.latest_score?.vtrust_avg != null && (() => {
                const vt = detail.latest_score!.vtrust_avg!;
                const vtLow = vt < 0.3;
                const vtMid = vt >= 0.3 && vt < 0.7;
                return (
                  <div className={`rounded-lg px-3 py-2 border ${vtLow ? "bg-red-950/30 border-red-800/40" : vtMid ? "bg-yellow-950/30 border-yellow-800/40" : "bg-emerald-950/20 border-emerald-800/30"}`}>
                    <div className="text-gray-500 mb-0.5">Subnet vtrust (consensus alignment)</div>
                    <div className="font-mono">
                      <span className={vtLow ? "text-red-400 font-bold" : vtMid ? "text-yellow-400" : "text-emerald-400"}>
                        {vt.toFixed(3)}
                      </span>
                      <span className="text-gray-600 mx-1.5">·</span>
                      <span className={vtLow ? "text-red-400" : vtMid ? "text-yellow-500" : "text-emerald-500"}>
                        {vtLow ? "⚠ Low — weight copying risk" : vtMid ? "Moderate" : "High — strong consensus"}
                      </span>
                    </div>
                    {detail.latest_score?.metagraph_validators != null && (
                      <div className="text-gray-600 mt-0.5">
                        {detail.latest_score.metagraph_validators} validators · {detail.latest_score.metagraph_miners ?? "?"} miners
                      </div>
                    )}
                  </div>
                );
              })()}
            </div>
          )}

          {/* Validator table */}
          {yieldData.validators.length > 0 ? (
            <div className="rounded-lg border border-gray-700/40 overflow-hidden">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-gray-800/60 text-gray-500 border-b border-gray-700/40">
                    <th className="px-3 py-2 text-left">Validator</th>
                    <th className="px-3 py-2 text-right">Tier</th>
                    <th className="px-3 py-2 text-right">Take</th>
                    <th className="px-3 py-2 text-right">Stake (TAO)</th>
                    <th className="px-3 py-2 text-right">vtrust</th>
                    <th className="px-3 py-2 text-right font-semibold text-emerald-500">Adj. APY</th>
                  </tr>
                </thead>
                <tbody>
                  {yieldData.validators.map((v, i) => {
                    const hasVtrust = v.vtrust != null;
                    const vtLow = hasVtrust && v.vtrust! < 0.3;
                    const vtMid = hasVtrust && v.vtrust! >= 0.3 && v.vtrust! < 0.7;
                    const displayApy = v.vtrust_corrected_apy ?? v.delegator_apy;
                    return (
                      <tr key={v.hotkey} className={`border-b border-gray-700/30 ${i === 0 ? "bg-emerald-950/20" : "hover:bg-gray-800/30"}`}>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-1.5">
                            {i === 0 && <span className="text-emerald-500 font-bold text-[10px]">BEST</span>}
                            <span className="text-gray-200">{v.name ?? `${v.hotkey.slice(0, 10)}…`}</span>
                            {v.alpha_rank != null && <span className="text-gray-600">#{v.alpha_rank}</span>}
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right">
                          {v.tier === 1 ? <span className="text-purple-400 font-mono">◈ T1</span>
                           : v.tier === 2 ? <span className="text-yellow-500 font-mono">◇ T2</span>
                           : v.tier === 3 ? <span className="text-blue-400 font-mono">○ T3</span>
                           : <span className="text-gray-600 font-mono">· T4</span>}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-gray-400">
                          {v.take != null ? `${(v.take * 100).toFixed(0)}%` : "—"}
                        </td>
                        <td className="px-3 py-2 text-right font-mono text-gray-400">
                          {v.stake_tao != null ? v.stake_tao.toLocaleString(undefined, { maximumFractionDigits: 0 }) : "—"}
                        </td>
                        <td className="px-3 py-2 text-right font-mono">
                          {hasVtrust ? (
                            <span
                              className={vtLow ? "text-red-400 font-semibold" : vtMid ? "text-yellow-400" : "text-emerald-400"}
                              title={vtLow ? "Low vtrust — possible weight copying. Emissions may be penalised." : undefined}
                            >
                              {v.vtrust!.toFixed(2)}
                              {vtLow && " ⚠"}
                            </span>
                          ) : (
                            <span className="text-gray-700">—</span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right font-mono font-bold">
                          <span className={
                            i === 0 ? "text-emerald-300" :
                            (displayApy ?? 0) > 20 ? "text-emerald-500" : "text-gray-400"
                          }>
                            {displayApy != null ? `${displayApy.toFixed(0)}%` : "—"}
                          </span>
                          {v.vtrust_corrected_apy != null && v.delegator_apy != null && (
                            <span className="text-gray-700 ml-1 text-[10px]" title={`Raw delegator APY: ${v.delegator_apy.toFixed(0)}%`}>
                              ×vt
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-gray-600">No validator positions indexed for this subnet yet.</p>
          )}

          <p className="text-[10px] text-gray-600 mt-2">
            Adj. APY = subnet APY × (1 − take) × vtrust when vtrust data is available; raw delegator APY otherwise.
            Validators with vtrust &lt; 0.3 may be copying weights and earning reduced emissions.
          </p>
        </div>
      )}

      {/* ── Smart Money Rotation Panel ───────────────────────────── */}
      {rotations && (rotations.entering.length > 0 || rotations.exiting.length > 0) && (
        <div className={`bg-gray-900 rounded-xl p-4 border mb-3 ${rotations.exit_signal ? "border-red-700/60" : "border-gray-800"}`}>
          <div className="flex items-center justify-between mb-3">
            <div>
              <h2 className="text-sm font-semibold text-gray-300 flex items-center gap-2">
                Smart Money Flow
                {rotations.exit_signal && (
                  <span className="bg-red-900/60 text-red-400 text-[10px] font-bold px-2 py-0.5 rounded border border-red-700/50">
                    ⚠ EXIT SIGNAL — {rotations.smart_money_exiting} top validators reducing
                  </span>
                )}
              </h2>
              <div className="text-gray-600 text-xs mt-0.5">
                Validator stake movements ≥ 20% in last 5 epochs (~6h). Top-30 by alpha rank.
              </div>
            </div>
            <div className="text-xs text-gray-600">
              <span className="text-emerald-500 font-semibold">{rotations.entering.length}</span> entering ·{" "}
              <span className="text-red-400 font-semibold">{rotations.exiting.length}</span> exiting
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            {/* Entering */}
            <div>
              <div className="text-[11px] text-emerald-500 font-semibold mb-2 flex items-center gap-1">
                ▲ Entering
              </div>
              <div className="space-y-1">
                {rotations.entering.slice(0, 8).map(e => (
                  <div key={`${e.validator_hotkey}-${e.epoch_block}`} className="flex items-center justify-between text-xs bg-emerald-950/20 rounded px-2 py-1">
                    <div className="flex items-center gap-1.5 min-w-0">
                      {e.alpha_rank != null && e.alpha_rank <= 10 && (
                        <span className="text-purple-400 text-[10px] font-bold shrink-0">T1</span>
                      )}
                      <span className="text-gray-300 truncate">{e.name ?? e.validator_hotkey.slice(0, 10) + "…"}</span>
                      {e.alpha_rank != null && <span className="text-gray-600 shrink-0">#{e.alpha_rank}</span>}
                    </div>
                    <div className="text-emerald-400 font-mono shrink-0 ml-2">
                      +{e.delta_pct != null ? e.delta_pct.toFixed(0) : "?"}%
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Exiting */}
            <div>
              <div className="text-[11px] text-red-400 font-semibold mb-2 flex items-center gap-1">
                ▼ Exiting
              </div>
              <div className="space-y-1">
                {rotations.exiting.slice(0, 8).map(e => (
                  <div key={`${e.validator_hotkey}-${e.epoch_block}`} className="flex items-center justify-between text-xs bg-red-950/20 rounded px-2 py-1">
                    <div className="flex items-center gap-1.5 min-w-0">
                      {e.alpha_rank != null && e.alpha_rank <= 10 && (
                        <span className="text-purple-400 text-[10px] font-bold shrink-0">T1</span>
                      )}
                      <span className="text-gray-300 truncate">{e.name ?? e.validator_hotkey.slice(0, 10) + "…"}</span>
                      {e.alpha_rank != null && <span className="text-gray-600 shrink-0">#{e.alpha_rank}</span>}
                    </div>
                    <div className="text-red-400 font-mono shrink-0 ml-2">
                      {e.delta_pct != null ? e.delta_pct.toFixed(0) : "?"}%
                    </div>
                  </div>
                ))}
                {rotations.exiting.length === 0 && (
                  <div className="text-gray-700 text-xs italic">No significant exits</div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {indicatorData.length > 0 && (<>

        {/* ── Chart 1: Parabolic + Price ───────────────────────────── */}
        <div className="bg-gray-900 rounded-xl p-4 border border-gray-800 mb-3">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-gray-300">Parabolic Score vs Price</h2>
            <div className="flex items-center gap-4 text-xs text-gray-500">
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-3 h-0.5 bg-emerald-500 rounded" />
                Score (left)
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-3 h-0.5 bg-violet-400 rounded" />
                Price (right)
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-2.5 rounded-sm bg-emerald-900/80 border border-emerald-700/40" />
                Entry ≥{ENTRY_SCORE}
              </span>
            </div>
          </div>

          <ResponsiveContainer width="100%" height={260}>
            <ComposedChart data={indicatorData} margin={{ top: 4, right: 64, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" vertical={false} />
              <XAxis dataKey="label" tick={axisStyle} tickLine={false} axisLine={{ stroke: "#374151" }} interval="preserveStartEnd" />
              <YAxis yAxisId="score" domain={[0, 100]} tick={axisStyle} tickLine={false} axisLine={false} width={28} />
              <YAxis yAxisId="price" orientation="right" domain={priceDomain} tickFormatter={formatPrice} tick={{ ...axisStyle, fill: "#7c3aed" }} tickLine={false} axisLine={false} width={64} />
              <Tooltip content={<IndicatorTooltip />} />

              {/* Zones */}
              <ReferenceArea yAxisId="score" y1={ENTRY_SCORE} y2={100} fill="#10b981" fillOpacity={0.07} />
              <ReferenceArea yAxisId="score" y1={0} y2={EXIT_SCORE} fill="#ef4444" fillOpacity={0.04} />

              {/* Thresholds */}
              <ReferenceLine yAxisId="score" y={ENTRY_SCORE} stroke="#10b981" strokeDasharray="4 3" strokeWidth={1} strokeOpacity={0.6}
                label={{ value: `Entry ${ENTRY_SCORE}`, position: "insideTopLeft", fontSize: 9, fill: "#10b981", dy: 2 }} />
              <ReferenceLine yAxisId="score" y={EXIT_SCORE} stroke="#ef4444" strokeDasharray="4 3" strokeWidth={1} strokeOpacity={0.5}
                label={{ value: `Exit ${EXIT_SCORE}`, position: "insideBottomLeft", fontSize: 9, fill: "#ef4444", dy: -2 }} />

              {/* Price background area */}
              <Area yAxisId="price" type="monotone" dataKey="price" stroke="#7c3aed" strokeWidth={1.5} fill="#7c3aed" fillOpacity={0.07} dot={false} name="Price" connectNulls />

              {/* Parabolic score */}
              <Line yAxisId="score" type="monotone" dataKey="parabolic_score" stroke="#10b981" strokeWidth={2.5}
                dot={{ r: 3, fill: "#10b981", strokeWidth: 0 }} activeDot={{ r: 5 }} name="Parabolic" />
            </ComposedChart>
          </ResponsiveContainer>
          <p className="text-gray-600 text-xs mt-1.5">
            Look for: score crossing into green zone while price line is still flat → that gap is the entry window.
            Exit when score falls below {EXIT_SCORE}.
          </p>
        </div>

        {/* ── Chart 2: Component breakdown ────────────────────────── */}
        <div className="bg-gray-900 rounded-xl p-4 border border-gray-800 mb-3">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-gray-300">Component Breakdown</h2>
            <div className="flex items-center gap-4 text-xs text-gray-500">
              <span className="flex items-center gap-1.5"><span className="inline-block w-3 h-0.5 bg-amber-400 rounded" />Liquidity (65%)</span>
              <span className="flex items-center gap-1.5"><span className="inline-block w-3 h-0.5 bg-blue-400 rounded" />Flow (15%)</span>
              <span className="flex items-center gap-1.5"><span className="inline-block w-3 h-0.5 bg-violet-400 rounded" />Quality (20%)</span>
            </div>
          </div>
          <ResponsiveContainer width="100%" height={160}>
            <LineChart data={indicatorData} margin={{ top: 4, right: 12, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" vertical={false} />
              <XAxis dataKey="label" tick={axisStyle} tickLine={false} axisLine={{ stroke: "#374151" }} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tick={axisStyle} tickLine={false} axisLine={false} width={28} />
              <Tooltip content={<ComponentTooltip />} />
              <ReferenceLine y={65} stroke="#f59e0b" strokeDasharray="3 3" strokeWidth={1} strokeOpacity={0.3} />
              <Line type="monotone" dataKey="liquidity_score" stroke="#f59e0b" strokeWidth={2} dot={false} name="Liquidity" />
              <Line type="monotone" dataKey="flow_score"      stroke="#3b82f6" strokeWidth={1.5} dot={false} name="Flow" />
              <Line type="monotone" dataKey="quality_score"   stroke="#a78bfa" strokeWidth={1.5} dot={false} strokeDasharray="4 2" name="Quality" />
            </LineChart>
          </ResponsiveContainer>
          <p className="text-gray-600 text-xs mt-1.5">
            Liquidity drives 65% of the score. A parabolic score spike driven by Flow alone is weaker than one driven by Liquidity.
          </p>
        </div>

      </>)}

      {/* ── Chart 3: Taoflow EMA ─────────────────────────────────────── */}
      {flowData.length > 1 && (() => {
        const fmt = (v: number) => {
          const abs = Math.abs(v);
          if (abs >= 10_000) return `${(v / 1000).toFixed(0)}k`;
          if (abs >= 1_000)  return `${(v / 1000).toFixed(1)}k`;
          return v.toFixed(0);
        };

        const flowChartData = flowData
          .filter(p => p.daily_flow != null)
          .map(p => ({
            label: formatDate(p.date),
            daily_flow: p.daily_flow,
            flow_ema:   p.flow_ema,
          }));

        const allEma = flowChartData.map(d => d.flow_ema).filter((v): v is number => v != null);
        const allFlow = flowChartData.map(d => d.daily_flow).filter((v): v is number => v != null);
        const allVals = [...allEma, ...allFlow];
        const yMin = Math.min(...allVals);
        const yMax = Math.max(...allVals);
        const pad  = (yMax - yMin) * 0.15 || 1;
        const yDomain: [number, number] = [yMin - pad, yMax + pad];

        return (
          <div className="bg-gray-900 rounded-xl p-4 border border-gray-800 mb-3">
            <div className="flex items-center justify-between mb-3">
              <div>
                <h2 className="text-sm font-semibold text-gray-300">Taoflow EMA — Net TAO Inflow</h2>
                <p className="text-gray-600 text-xs mt-0.5">
                  Daily reserve change (bars) + 30-day half-life EMA (line). Positive = capital flowing in.
                </p>
              </div>
              <div className="flex items-center gap-1">
                {([30, 90, 415] as const).map(d => (
                  <button
                    key={d}
                    onClick={() => setFlowDays(d)}
                    className={`px-2 py-1 text-xs rounded transition-colors ${
                      flowDays === d
                        ? "bg-cyan-900/60 text-cyan-300 ring-1 ring-cyan-700/50"
                        : "text-gray-500 hover:text-gray-300"
                    }`}
                  >
                    {d === 415 ? "All" : `${d}d`}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-5 mb-2 text-xs text-gray-500">
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-2.5 rounded-sm bg-teal-600/70" />
                Daily inflow
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-2.5 h-2.5 rounded-sm bg-red-700/60" />
                Daily outflow
              </span>
              <span className="flex items-center gap-1.5">
                <span className="inline-block w-3 h-0.5 bg-cyan-400 rounded" />
                30d EMA
              </span>
            </div>

            <ResponsiveContainer width="100%" height={220}>
              <ComposedChart data={flowChartData} margin={{ top: 4, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" vertical={false} />
                <XAxis dataKey="label" tick={axisStyle} tickLine={false} axisLine={{ stroke: "#374151" }} interval="preserveStartEnd" />
                <YAxis tickFormatter={fmt} tick={axisStyle} tickLine={false} axisLine={false} width={44} domain={yDomain} />
                <Tooltip
                  contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8, fontSize: 11 }}
                  labelStyle={{ color: "#9ca3af", marginBottom: 4 }}
                  formatter={(val, name) => {
                    const v = Number(val);
                    return [
                      `${v >= 0 ? "+" : ""}${v.toLocaleString(undefined, { maximumFractionDigits: 1 })} TAO`,
                      name === "daily_flow" ? "Daily flow" : "30d EMA",
                    ];
                  }}
                />
                <ReferenceLine y={0} stroke="#374151" strokeWidth={1} />
                <Bar dataKey="daily_flow" name="daily_flow" maxBarSize={8} radius={[2, 2, 0, 0]}>
                  {flowChartData.map((entry, index) => (
                    <Cell
                      key={index}
                      fill={(entry.daily_flow ?? 0) >= 0 ? "#0d9488" : "#991b1b"}
                      fillOpacity={0.7}
                    />
                  ))}
                </Bar>
                <Line
                  type="monotone"
                  dataKey="flow_ema"
                  stroke="#22d3ee"
                  strokeWidth={2}
                  dot={false}
                  name="flow_ema"
                  connectNulls
                />
              </ComposedChart>
            </ResponsiveContainer>

            <p className="text-gray-600 text-xs mt-1.5">
              EMA uses 30-day half-life (α ≈ 0.023/day) — same model as Taoflow.
              When EMA turns positive and accelerates, emissions follow ~30 days later.
              {flowChartData.length < 30 && (
                <span className="text-yellow-700 ml-1">
                  Reliable pool data starts from when the live pipeline began — more history accumulates each epoch.
                </span>
              )}
            </p>
          </div>
        );
      })()}

      {/* ── Daily price detail ───────────────────────────────────────── */}
      {prices.length > 0 && (() => {
        const priceChartData = (priceDays === 415 ? prices : prices.slice(-priceDays))
          .map(p => ({ ...p, label: formatDate(p.date) }));
        const priceVals = priceChartData.map(p => p.alpha_price_tao).filter((v): v is number => v != null && v > 0);
        const priceLo = priceVals.length ? Math.min(...priceVals) : 0;
        const priceHi = priceVals.length ? Math.max(...priceVals) : 1;
        const pricePad = (priceHi - priceLo) * 0.1 || priceHi * 0.1;
        const priceDomain: [number, number] = [Math.max(0, priceLo - pricePad), priceHi + pricePad];

        return (
          <div className="bg-gray-900 rounded-xl p-4 border border-gray-800">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-semibold text-gray-300">Price History — Daily</h2>
              <div className="flex items-center gap-1">
                {([30, 90, 415] as const).map(d => (
                  <button
                    key={d}
                    onClick={() => setPriceDays(d)}
                    className={`px-2 py-1 text-xs rounded transition-colors ${
                      priceDays === d
                        ? "bg-violet-900/60 text-violet-300 ring-1 ring-violet-700/50"
                        : "text-gray-500 hover:text-gray-300"
                    }`}
                  >
                    {d === 415 ? "All" : `${d}d`}
                  </button>
                ))}
              </div>
            </div>
            <ResponsiveContainer width="100%" height={180}>
              <LineChart data={priceChartData} margin={{ top: 4, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" vertical={false} />
                <XAxis dataKey="label" tick={axisStyle} tickLine={false} axisLine={{ stroke: "#374151" }} interval="preserveStartEnd" />
                <YAxis tickFormatter={formatPrice} tick={axisStyle} tickLine={false} axisLine={false} width={56} domain={priceDomain} />
                <Tooltip
                  contentStyle={{ background: "#111827", border: "1px solid #374151", borderRadius: 8 }}
                  labelStyle={{ color: "#d1d5db", fontSize: 11 }}
                  formatter={(v) => [formatPrice(Number(v)), "Price (TAO)"]}
                />
                <Line type="monotone" dataKey="alpha_price_tao" stroke="#8b5cf6" dot={false} strokeWidth={1.5} name="Price" connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>
        );
      })()}

      </>)}
    </div>
  );
}
