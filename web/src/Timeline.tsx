import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api, type EntityState, type RunRequest, type RunResult, type TwinEvent } from "./api";
import { applyFilters, clockTime, countUpTo, elapsed, entityOf, groupOf, replayOrder, signed, words } from "./lib";

type Mode = "both" | "raw" | "corrected";
const LABEL_W = 108;
const LANE_H = 64;
const AXIS_H = 22;

const COLORS: Record<string, string> = {
  reference: "var(--ink-2)", matched: "var(--s1)", ambiguous: "var(--warn)", unmatched: "var(--bad)",
  anchor: "var(--anchor)", context: "var(--ink-3)", duplicate: "var(--ink-3)", invalid: "var(--ink-3)",
};

function Mark({ x, y, status, hollow }: { x: number; y: number; status: string; hollow?: boolean }) {
  const c = COLORS[status];
  const style = hollow ? { fill: "var(--surface)", stroke: c, strokeWidth: 1.5 } : { fill: c, stroke: "var(--surface)", strokeWidth: 1.5 };
  // Shape repeats what color says, so status never depends on color alone.
  if (status === "context") return <line x1={x} x2={x} y1={y - 4} y2={y + 4} stroke={c} strokeOpacity={0.55} />;
  if (status === "anchor") return <path d={`M${x} ${y - 6}l5.5 10h-11z`} {...style} />;
  if (status === "ambiguous") return <path d={`M${x} ${y - 6}l6 6l-6 6l-6-6z`} {...style} />;
  if (status === "unmatched")
    return <path d={`M${x - 4} ${y - 4}l8 8m0-8l-8 8`} stroke={c} strokeWidth={2} strokeOpacity={hollow ? 0.45 : 1} fill="none" />;
  return <circle cx={x} cy={y} r={4.5} {...style} />;
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function tickStep(span: number): number {
  return [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200, 14400].find((s) => span / s <= 10) ?? 28800;
}

export default function Timeline(p: {
  data: RunResult; request: RunRequest; selected: string | null; onSelect: (id: string | null) => void;
}) {
  const { data, selected, onSelect } = p;
  const [mode, setMode] = useState<Mode>("both");
  const [sources, setSources] = useState<string[]>([]);
  const [chosenEntity, setEntity] = useState("");
  const [eventType, setEventType] = useState("");
  const [showContext, setShowContext] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [holder, width] = useWidth();

  const ordered = useMemo(() => replayOrder(data.events), [data]);
  const byId = useMemo(() => new Map(data.events.map((e) => [e.record_id, e])), [data]);
  const start = ordered[0]?.corrected_time ?? 0;
  const end = ordered.at(-1)?.corrected_time ?? 1;
  const entities = useMemo(() => [...new Set(ordered.map(entityOf).filter((e): e is string => !!e))].sort(), [ordered]);
  // A smaller dataset may no longer contain the chosen entity.
  const entity = entities.includes(chosenEntity) ? chosenEntity : "";
  const visible = useMemo(
    () => applyFilters(ordered, { sources, entity, eventType }).filter((e) => showContext || e.status !== "context"),
    [ordered, sources, entity, eventType, showContext],
  );
  const event = selected ? byId.get(selected) : undefined;

  const [cursor, setCursor] = useState(event?.corrected_time ?? start);
  const defaultSpan = p.request.scenario === "manufacturing" ? 90 : 600;
  const [view, setView] = useState(() => {
    const center = event?.corrected_time ?? start + defaultSpan / 2;
    return { from: center - defaultSpan * 0.6, span: defaultSpan };
  });
  const move = (from: number, span = view.span) => {
    const s = Math.min(Math.max(span, 5), Math.max(end - start + 10, 5));
    setView({ span: s, from: Math.min(Math.max(from, start - 5), Math.max(end + 5 - s, start - 5)) });
  };
  const reveal = (t: number) => {
    if (t < view.from + view.span * 0.05 || t > view.from + view.span * 0.95) move(t - view.span / 2);
  };

  // Follow selections made here or elsewhere, and re-aligned times after a strategy change.
  useEffect(() => {
    const t = event?.corrected_time ?? null;
    if (t !== null) {
      setCursor(t);
      reveal(t);
    }
  }, [event]);

  const position = countUpTo(visible, cursor);
  const atSelection = visible.findIndex((e) => e.record_id === selected);
  const step = (direction: 1 | -1) => {
    const from = atSelection >= 0 ? atSelection : direction === 1 ? position - 1 : position;
    const next = visible[from + direction];
    if (next) onSelect(next.record_id);
    return Boolean(next);
  };
  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => step(1) || setPlaying(false), 450);
    return () => clearTimeout(timer);
  });

  const lanes = [data.reference_source, ...data.quality.sources.map((s) => s.source_id).filter((s) => s !== data.reference_source)]
    .filter((s) => !sources.length || sources.includes(s));
  const plotW = Math.max(width - LABEL_W - 12, 100);
  const x = (t: number) => LABEL_W + ((t - view.from) / view.span) * plotW;
  const laneTop = (source: string) => AXIS_H + lanes.indexOf(source) * LANE_H;
  const yRaw = (s: string) => laneTop(s) + (mode === "both" && s !== data.reference_source ? 18 : LANE_H / 2);
  const yCorrected = (s: string) => laneTop(s) + (mode === "both" && s !== data.reference_source ? 46 : LANE_H / 2);
  const shownTime = (e: TwinEvent) => (mode === "raw" ? e.event_time! : e.corrected_time!);
  const yOf = (e: TwinEvent) => (mode === "raw" ? yRaw(e.source_id) : yCorrected(e.source_id));
  // Replay runs on corrected time; in raw view the line follows the selected event's raw mark.
  const cursorAt = event && event.corrected_time === cursor ? shownTime(event) : cursor;
  const inView = (t: number) => t >= view.from && t <= view.from + view.span;
  const height = AXIS_H + lanes.length * LANE_H;
  const tick = tickStep(view.span);
  const ticks = Array.from({ length: Math.ceil(view.span / tick) + 1 }, (_, n) => start + (Math.ceil((view.from - start) / tick) + n) * tick).filter(inView);
  const drawn = visible.filter((e) => inView(e.corrected_time!) || inView(e.event_time!));
  const visibleIds = new Set(visible.map((e) => e.record_id));
  const group = new Set(event ? groupOf(event, data.events).map((e) => e.record_id) : []);
  const types = useMemo(() => [...new Set(ordered.map((e) => e.event_type))].sort(), [ordered]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="border-line flex overflow-hidden rounded border" role="group" aria-label="Timestamps shown">
          {(["both", "raw", "corrected"] as Mode[]).map((m) => (
            <button key={m} aria-pressed={mode === m} onClick={() => setMode(m)}
              className={`px-2 py-1 text-xs ${mode === m ? "bg-ink text-surface" : "bg-surface hover:bg-sunken"}`}>
              {{ both: "Raw and corrected", raw: "Raw", corrected: "Corrected" }[m]}
            </button>
          ))}
        </div>
        <select aria-label="Entity" className="control" value={entity} onChange={(e) => setEntity(e.target.value)}>
          <option value="">All entities</option>{entities.map((e) => <option key={e}>{e}</option>)}
        </select>
        <select aria-label="Event type" className="control" value={eventType} onChange={(e) => setEventType(e.target.value)}>
          <option value="">All event types</option>{types.map((t) => <option key={t} value={t}>{words(t)}</option>)}
        </select>
        {data.quality.sources.map(({ source_id: s }) => (
          <label key={s} className="flex items-center gap-1 text-xs">
            <input type="checkbox" className="accent-accent" checked={!sources.length || sources.includes(s)}
              onChange={() => {
                const all = data.quality.sources.map((q) => q.source_id);
                const current = sources.length ? sources : all;
                const next = current.includes(s) ? current.filter((v) => v !== s) : [...current, s];
                setSources(next.length === all.length ? [] : next);
              }} />
            {s}
          </label>
        ))}
        <label className="flex items-center gap-1 text-xs">
          <input type="checkbox" className="accent-accent" checked={showContext} onChange={(e) => setShowContext(e.target.checked)} />
          Show events that are never matched, such as telemetry
        </label>
      </div>

      <section className="panel">
        <div className="panel-title font-normal">
          <button className="control" onClick={() => step(-1)} aria-label="Previous event">◀ Back</button>
          <button className="control w-16" onClick={() => setPlaying(!playing)}>{playing ? "Pause" : "Play"}</button>
          <button className="control" onClick={() => step(1)} aria-label="Next event">Next ▶</button>
          <span className="text-ink-2 font-mono text-xs">{elapsed(cursor - start)} · event {position} of {visible.length}</span>
          <span className="ml-auto flex gap-1">
            <button className="control" onClick={() => move(view.from - view.span / 2)} aria-label="Pan left">←</button>
            <button className="control" onClick={() => move(view.from + view.span / 2)} aria-label="Pan right">→</button>
            <button className="control" onClick={() => move(view.from + view.span / 4, view.span / 2)} aria-label="Zoom in">+</button>
            <button className="control" onClick={() => move(view.from - view.span / 2, view.span * 2)} aria-label="Zoom out">−</button>
          </span>
        </div>
        <div ref={holder}>
          <svg width={width} height={height} className="block" role="group" aria-label="Event timeline by source">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={x(t)} x2={x(t)} y1={AXIS_H} y2={height} stroke="var(--line)" />
                <text x={x(t)} y={14} textAnchor="middle" fontSize={11} fill="var(--ink-3)">{elapsed(t - start)}</text>
              </g>
            ))}
            {lanes.map((s) => (
              <g key={s}>
                <line x1={0} x2={width} y1={laneTop(s)} y2={laneTop(s)} stroke="var(--line)" />
                <text x={12} y={laneTop(s) + LANE_H / 2 + 4} fontSize={12} fill="var(--ink)">{s}</text>
                {mode === "both" && s !== data.reference_source && (
                  <>
                    <text x={LABEL_W - 6} y={yRaw(s) + 3} fontSize={10} textAnchor="end" fill="var(--ink-3)">raw</text>
                    <text x={LABEL_W - 6} y={yCorrected(s) + 3} fontSize={10} textAnchor="end" fill="var(--ink-3)">corr.</text>
                  </>
                )}
              </g>
            ))}
            <svg x={LABEL_W} width={plotW + 12} height={height} viewBox={`${LABEL_W} 0 ${plotW + 12} ${height}`}>
              <line x1={x(cursorAt)} x2={x(cursorAt)} y1={AXIS_H} y2={height} stroke="var(--ink)" strokeWidth={1.5} />
              {data.associations.map((a) => {
                const e = byId.get(a.record_id)!;
                const r = byId.get(a.reference_record_id)!;
                if (!visibleIds.has(e.record_id) || !lanes.includes(r.source_id)) return null;
                if (!inView(shownTime(e)) && !inView(shownTime(r))) return null;
                const wrong = !data.evaluation.association_correct[a.record_id];
                const active = group.has(a.record_id);
                return <line key={a.record_id} x1={x(shownTime(e))} y1={yOf(e)} x2={x(shownTime(r))} y2={yOf(r)}
                  stroke={wrong ? "var(--bad)" : "var(--s1)"} strokeDasharray={wrong ? "4 3" : undefined}
                  strokeWidth={active ? 2 : 1} strokeOpacity={active ? 1 : 0.28} />;
              })}
              {drawn.map((e) => {
                const both = mode === "both" && e.source_id !== data.reference_source;
                const active = e.record_id === selected;
                return (
                  <g key={e.record_id} className="cursor-pointer" role="button" tabIndex={0}
                    aria-label={`${e.source_id} ${words(e.event_type)} ${entityOf(e) ?? ""} ${e.status}`}
                    onClick={() => onSelect(e.record_id)} onKeyDown={(k) => k.key === "Enter" && onSelect(e.record_id)}>
                    <title>{`${words(e.event_type)} · ${entityOf(e) ?? "no entity"}${!e.entity_id && e.inferred_entity_id ? " (inferred)" : ""}\n${e.status}\nraw ${clockTime(e.event_time)} · corrected ${clockTime(e.corrected_time)}`}</title>
                    {both && (
                      <>
                        <line x1={x(e.event_time!)} y1={yRaw(e.source_id)} x2={x(e.corrected_time!)} y2={yCorrected(e.source_id)} stroke="var(--ink-3)" strokeOpacity={active ? 1 : 0.3} />
                        <Mark x={x(e.event_time!)} y={yRaw(e.source_id)} status={e.status} hollow />
                      </>
                    )}
                    <circle cx={x(shownTime(e))} cy={yOf(e)} r={11} fill="transparent" stroke={active ? "var(--ink)" : "none"} strokeWidth={1.5} />
                    <Mark x={x(shownTime(e))} y={yOf(e)} status={e.status} hollow={mode === "raw" && e.source_id !== data.reference_source} />
                  </g>
                );
              })}
            </svg>
          </svg>
        </div>
        <input type="range" aria-label="Replay position" className="accent-accent block w-full" min={start} max={end} step={0.1} value={cursor}
          onChange={(e) => {
            const t = Number(e.target.value);
            setPlaying(false);
            setCursor(t);
            reveal(t);
            const last = visible[countUpTo(visible, t) - 1];
            if (!last) onSelect(null);
          }} />
        <Legend />
      </section>

      <div className="grid gap-4 xl:grid-cols-2">
        <Details event={event} data={data} byId={byId} onSelect={onSelect} />
        <StatePanel request={p.request} entity={entity || (event && entityOf(event)) || ""} time={cursor} start={start} onSelect={onSelect} />
      </div>
    </div>
  );
}

function Legend() {
  const items = ["reference", "matched", "ambiguous", "unmatched", "anchor"];
  return (
    <div className="border-line text-ink-2 flex flex-wrap gap-x-4 gap-y-1 border-t px-3 py-2 text-xs">
      {items.map((s) => (
        <span key={s} className="flex items-center gap-1"><svg width={14} height={14}><Mark x={7} y={7} status={s} /></svg>{s === "anchor" ? "sync anchor" : s}</span>
      ))}
      <span className="flex items-center gap-1"><svg width={22} height={14}><line x1={0} x2={22} y1={7} y2={7} stroke="var(--s1)" strokeWidth={1.5} /></svg>inferred association</span>
      <span className="flex items-center gap-1"><svg width={22} height={14}><line x1={0} x2={22} y1={7} y2={7} stroke="var(--bad)" strokeWidth={1.5} strokeDasharray="4 3" /></svg>wrong, per ground truth</span>
      <span className="text-ink-3 ml-auto">Order in time is not evidence of causation.</span>
    </div>
  );
}

function Row({ k, children }: { k: string; children: React.ReactNode }) {
  return <div className="flex gap-3 py-0.5"><dt className="text-ink-2 w-32 shrink-0">{k}</dt><dd className="min-w-0 break-words">{children}</dd></div>;
}
const Tag = ({ inferred }: { inferred: boolean }) => (
  <span className={`rounded border px-1 text-[11px] ${inferred ? "text-warn border-dashed" : "text-ink-2 border-line"}`}>{inferred ? "inferred" : "observed"}</span>
);

function Details({ event: e, data, byId, onSelect }: { event?: TwinEvent; data: RunResult; byId: Map<string, TwinEvent>; onSelect: (id: string) => void }) {
  if (!e) return <section className="panel text-ink-3 p-3">Select an event to see where it came from.</section>;
  const a = data.associations.find((v) => v.record_id === e.record_id);
  const group = groupOf(e, data.events).filter((v) => v.record_id !== e.record_id);
  const truth = data.evaluation.true_entity[e.record_id];
  return (
    <section className="panel">
      <h2 className="panel-title">{words(e.event_type)} <span className="text-ink-3 font-mono text-xs font-normal">{e.record_id}</span></h2>
      <dl className="p-3">
        <Row k="Entity">
          {entityOf(e) ?? "not recorded"} {entityOf(e) && <Tag inferred={!e.entity_id} />}
          {truth && truth !== entityOf(e) && <span className="text-bad"> ground truth: {truth}</span>}
        </Row>
        <Row k="Location">{e.location ?? "not recorded"}</Row>
        <Row k="Original timestamp"><code>{String(e.original_timestamp)}</code></Row>
        <Row k="Parsed (UTC)"><code>{clockTime(e.event_time)}</code></Row>
        <Row k="Corrected">
          <code>{clockTime(e.corrected_time)}</code>
          {e.corrected_time !== null && e.event_time !== null && e.corrected_time !== e.event_time && ` (${signed(e.corrected_time - e.event_time)} s)`}
          {e.time_uncertainty_s !== null && ` ± ${e.time_uncertainty_s.toFixed(2)} s`}
        </Row>
        <Row k="Status">{e.status}{e.reason && `: ${words(e.reason)}`}{e.duplicate_of && ` of ${e.duplicate_of}`}</Row>
        {a && (
          <Row k="Matched on">
            {a.basis.map(words).join(", ")}; {signed(a.delta_s)} s from {a.reference_record_id}; confidence {a.confidence.toFixed(2)} (heuristic)
          </Row>
        )}
        <Row k="Payload"><code className="text-xs">{JSON.stringify(e.payload)}</code></Row>
        {group.length > 0 && (
          <Row k="Same occurrence">
            <span className="flex flex-wrap gap-1">
              {group.map((g) => <button key={g.record_id} className="control" onClick={() => onSelect(g.record_id)}>{byId.get(g.record_id)!.source_id}: {words(g.event_type)}</button>)}
            </span>
          </Row>
        )}
        <details className="mt-2">
          <summary className="text-ink-2 cursor-pointer">Source record ({e.provenance.adapter}, row {e.provenance.row})</summary>
          <pre className="bg-sunken mt-1 overflow-x-auto rounded p-2 text-xs">{JSON.stringify(e.provenance.raw, null, 2)}</pre>
        </details>
      </dl>
    </section>
  );
}

function StatePanel(p: { request: RunRequest; entity: string; time: number; start: number; onSelect: (id: string) => void }) {
  const [state, setState] = useState<EntityState | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!p.entity) return setState(null);
    const abort = new AbortController();
    const timer = setTimeout(() => {
      api.state(p.request, p.entity, p.time, abort.signal)
        .then((s) => { setState(s); setFailed(false); })
        .catch(() => abort.signal.aborted || setFailed(true));
    }, 60);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [p.request, p.entity, p.time]);
  if (!p.entity) return <section className="panel text-ink-3 p-3">Pick an entity, or an event linked to one, to see its state.</section>;
  return (
    <section className="panel overflow-x-auto">
      <h2 className="panel-title">State of {p.entity} at {elapsed(p.time - p.start)}
        {state && <span className="text-ink-3 text-xs font-normal">built from {state.contributing_records.length} records</span>}
      </h2>
      {failed && <p className="text-bad p-3">Could not load state.</p>}
      {state && (
        <table className="w-full">
          <thead><tr><th>Field</th><th>Value</th><th>Basis</th><th>Set by</th></tr></thead>
          <tbody>
            {Object.entries(state.fields).map(([k, f]) => (
              <tr key={k}>
                <td className="text-ink-2">{words(k)}</td>
                <td className="font-mono text-xs">{String(f.value)}</td>
                <td><Tag inferred={f.inferred} />{f.confidence !== null && <span className="text-ink-3 text-xs"> {f.confidence.toFixed(2)}</span>}</td>
                <td><button className="text-accent text-xs hover:underline" onClick={() => p.onSelect(f.record_id)}>{f.record_id}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
