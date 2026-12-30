import { useState } from "react";
import type { RunRequest, RunResult } from "./api";
import { keyRecord } from "./App";
import { ratio, signed, strategyLabel, words } from "./lib";

function Stat({ label, value, note }: { label: string; value: string | number; note?: string }) {
  return (
    <div className="border-line px-4 py-3 not-last:border-r">
      <div className="text-ink-2 text-xs">{label}</div>
      <div className="text-xl font-semibold tabular-nums">{value}</div>
      <div className="text-ink-3 text-xs">{note}</div>
    </div>
  );
}

const SEVERITY = { error: ["●", "text-bad"], warning: ["▲", "text-warn"], info: ["○", "text-ink-3"] } as const;

export default function Overview(p: { data: RunResult; request: RunRequest; onInspect: (id: string) => void }) {
  const { data } = p;
  const [code, setCode] = useState("");
  const q = data.quality;
  const total = (k: "matchable" | "matched" | "ambiguous" | "unmatched") =>
    q.sources.reduce((n, s) => n + s[k], 0);
  const warnings = q.issues.filter((i) => i.severity !== "info").length;
  const issues = code && q.counts[code] ? q.issues.filter((i) => i.code === code) : q.issues;

  return (
    <div className="space-y-4">
      <Incident {...p} />
      <section className="panel grid grid-cols-2 md:grid-cols-5" aria-label="Summary">
        <Stat label="Sources" value={q.sources.length} note={`reference: ${data.reference_source}`} />
        <Stat label="Events" value={data.events.length.toLocaleString()} note={`${total("matchable")} need a match`} />
        <Stat label="Matched" value={total("matched")} note={strategyLabel(p.request.strategy.name)} />
        <Stat label="Not matched" value={total("unmatched") + total("ambiguous")} note={`${total("ambiguous")} ambiguous`} />
        <Stat label="Errors and warnings" value={warnings} note={`${q.issues.length - warnings} informational`} />
      </section>

      <div className="grid gap-4 2xl:grid-cols-2">
        <section className="panel overflow-x-auto">
          <h2 className="panel-title">Clock estimates</h2>
          <table className="w-full">
            <thead><tr><th>Source</th><th>Status</th><th className="num">Offset (s)</th><th className="num">Injected (s)</th><th className="num">Drift (ppm)</th><th className="num">Std. error (s)</th><th className="num">Anchors</th></tr></thead>
            <tbody>
              {data.clocks.map((c) => {
                const ok = c.status === "ok";
                return (
                  <tr key={c.source_id}>
                    <td>{c.source_id}</td>
                    <td className={ok || c.status === "reference" ? "" : c.status === "disabled" ? "text-ink-3" : "text-bad"}>
                      {ok ? "corrected" : c.status === "disabled" ? "not corrected" : words(c.status)}
                    </td>
                    <td className="num">{ok ? signed(c.offset_s) : "–"}</td>
                    <td className="num text-ink-3">{signed(data.evaluation.injected_offsets_s[c.source_id])}</td>
                    <td className="num">{ok && c.model === "linear" ? signed(c.drift_ppm, 1) : "–"}</td>
                    <td className="num">{c.standard_error_s === null ? "–" : `±${c.standard_error_s.toFixed(2)}`}</td>
                    <td className="num">{c.status === "disabled" || c.status === "reference" ? "–" : c.anchors_used}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>

        <section className="panel overflow-x-auto">
          <h2 className="panel-title">Strategies on this dataset</h2>
          <table className="w-full">
            <thead><tr><th>Strategy</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">F1</th><th className="num">Time MAE (s)</th><th className="num">Incorrect</th><th className="num">Time (ms)</th></tr></thead>
            <tbody>
              {data.comparison.map((m) => (
                <tr key={m.strategy} className={m.strategy === p.request.strategy.name ? "bg-sunken font-medium" : ""}>
                  <td className="whitespace-nowrap">{strategyLabel(m.strategy)}</td>
                  <td className="num">{ratio(m.precision)}</td><td className="num">{ratio(m.recall)}</td>
                  <td className="num">{ratio(m.f1)}</td><td className="num">{m.timestamp_mae_s.toFixed(3)}</td>
                  <td className="num">{(m.incorrect_association_rate * 100).toFixed(1)}%</td>
                  <td className="num">{m.execution_ms?.toFixed(1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>

      <section className="panel overflow-x-auto">
        <h2 className="panel-title">Source quality</h2>
        <table className="w-full">
          <thead><tr><th>Source</th><th className="num">Events</th><th className="num">Matched</th><th className="num">Unmatched</th><th className="num">Ambiguous</th><th className="num">Missing</th><th className="num">Duplicates</th><th className="num">Invalid time</th><th className="num">Out of order</th></tr></thead>
          <tbody>
            {q.sources.map((s) => (
              <tr key={s.source_id}>
                <td>{s.source_id}</td><td className="num">{s.events}</td>
                <td className="num">{s.source_id === data.reference_source ? "–" : `${s.matched}/${s.matchable}`}</td>
                <td className="num">{s.unmatched}</td><td className="num">{s.ambiguous}</td>
                <td className="num">{s.missing_observations}</td><td className="num">{s.duplicates}</td>
                <td className="num">{s.invalid_timestamps}</td><td className="num">{s.out_of_order}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2 className="panel-title">
          Diagnostics
          <select aria-label="Filter by issue type" className="control ml-auto font-normal" value={q.counts[code] ? code : ""} onChange={(e) => setCode(e.target.value)}>
            <option value="">All types ({q.issues.length})</option>
            {Object.entries(q.counts).map(([c, n]) => <option key={c} value={c}>{words(c)} ({n})</option>)}
          </select>
        </h2>
        <ul className="divide-line max-h-96 divide-y overflow-y-auto">
          {issues.slice(0, 200).map((i, n) => (
            <li key={n} className="flex gap-3 px-3 py-2">
              <span className={SEVERITY[i.severity][1]} title={i.severity} aria-label={i.severity}>{SEVERITY[i.severity][0]}</span>
              <span className="text-ink-2 w-20 shrink-0">{i.source_id}</span>
              <span className="min-w-0 flex-1">{i.message} <span className="text-ink-3">{i.suggestion}</span></span>
              {i.record_ids.length > 0 && (
                <button className="control self-start" onClick={() => p.onInspect(i.record_ids[0])}>Inspect</button>
              )}
            </li>
          ))}
          {issues.length > 200 && <li className="text-ink-3 px-3 py-2">First 200 of {issues.length} shown. Export for all.</li>}
        </ul>
      </section>
    </div>
  );
}

/** The question the demo asks: which component does the unlabeled failed inspection belong to? */
function Incident({ data, request, onInspect }: { data: RunResult; request: RunRequest; onInspect: (id: string) => void }) {
  const failure = keyRecord(data);
  if (!failure) return null;
  const match = data.events.find((e) => e.record_id === failure.matched_record_id);
  const truth = data.evaluation.true_entity[failure.record_id];
  const right = data.evaluation.association_correct[failure.record_id];
  return (
    <section className="panel flex flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3">
      <div className="min-w-64 flex-1">
        <h2 className="font-medium">Which component failed inspection?</h2>
        <p className="text-ink-2">
          Record {failure.event_id} reports a failure but carries no component ID, so the answer depends on alignment.
        </p>
      </div>
      <div>
        <div className="text-ink-2 text-xs">{strategyLabel(request.strategy.name)}</div>
        <div className={`font-semibold ${!match ? "text-warn" : right ? "text-good" : "text-bad"}`}>
          {!match ? `– ${failure.status}` : `${right ? "✓" : "✕"} ${match.entity_id}`}
          {match && !right && <span className="font-normal"> via {words(match.event_type)}</span>}
        </div>
      </div>
      <div>
        <div className="text-ink-2 text-xs">Ground truth</div>
        <div className="font-semibold">{truth}</div>
      </div>
      <button className="control" onClick={() => onInspect(failure.record_id)}>Open in timeline</button>
    </section>
  );
}
