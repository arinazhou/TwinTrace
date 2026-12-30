import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type BenchmarkResults, type SweepRow } from "./api";
import { download, ratio, STRATEGIES, strategyLabel, toCsv } from "./lib";

const PARAMETERS: Record<string, { label: string; axis: string; format?: (v: number) => string }> = {
  clock_offset_s: { label: "Clock offset", axis: "Clock offset (s)" },
  jitter_s: { label: "Timestamp jitter", axis: "Jitter σ (s), clocks synchronized" },
  missing_rate: { label: "Missing data", axis: "Missing events, clocks synchronized", format: (v) => `${Math.round(v * 100)}%` },
  id_read_rate: { label: "ID read rate", axis: "Records carrying an entity ID, clocks synchronized", format: (v) => `${Math.round(v * 100)}%` },
  anchor_count: { label: "Sync anchors", axis: "Sync anchors, 7 s offset" },
  tolerance_s: { label: "Match tolerance", axis: "Match tolerance (s), 2 s offset" },
};
const METRICS = {
  f1: "F1", precision: "Precision", recall: "Recall", timestamp_mae_s: "Timestamp MAE (s)",
  unmatched_rate: "Unmatched rate", incorrect_association_rate: "Incorrect association rate",
} as const;
type Metric = keyof typeof METRICS;

const tooltipStyle = { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 4, fontSize: 12, color: "var(--ink)" };
const axisProps = { stroke: "var(--line)", tick: { fill: "var(--ink-3)", fontSize: 11 }, tickLine: false };

export default function Benchmark() {
  const [saved, setSaved] = useState<BenchmarkResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [parameter, setParameter] = useState("clock_offset_s");
  const [metric, setMetric] = useState<Metric>("f1");
  const [ablations, setAblations] = useState(false);
  const [live, setLive] = useState<{ parameter: string; rows: SweepRow[] } | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => { api.results().then(setSaved).catch((e: Error) => setError(e.message)); }, []);

  const isLive = live?.parameter === parameter;
  const rows = isLive ? live.rows : saved?.sweeps[parameter];
  const shown = STRATEGIES.filter((s) => ablations || !s.ablation);
  const format = PARAMETERS[parameter].format ?? String;
  const points = [...new Set(rows?.map((r) => r.value))].map((value) => ({
    value: format(value),
    ...Object.fromEntries(rows!.filter((r) => r.value === value).map((r) => [r.strategy, r[metric]])),
  })) as Record<string, string | number | null>[];

  const runLive = async () => {
    setRunning(true);
    try {
      setLive({ parameter, rows: await api.sweep(parameter, 60, 3) });
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
    setRunning(false);
  };

  const sizes = [...new Set(saved?.scaling.map((r) => r.events))];
  const scaling = sizes.map((events) => ({
    events, ...Object.fromEntries(saved!.scaling.filter((r) => r.events === events).map((r) => [r.strategy, r.execution_ms])),
  })) as Record<string, number>[];

  return (
    <div className="space-y-4">
      {error && <p role="alert" className="text-bad">{error}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <label>Vary <select className="control" value={parameter} onChange={(e) => setParameter(e.target.value)}>
          {Object.entries(PARAMETERS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
        </select></label>
        <label>Measure <select className="control" value={metric} onChange={(e) => setMetric(e.target.value as Metric)}>
          {Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></label>
        <label className="flex items-center gap-1"><input type="checkbox" className="accent-accent" checked={ablations} onChange={(e) => setAblations(e.target.checked)} /> Show ablations</label>
        <span className="ml-auto flex gap-2">
          <button className="control" disabled={running} onClick={runLive}>{running ? "Running…" : "Rerun this sweep now"}</button>
          {isLive && <button className="control" onClick={() => setLive(null)}>Back to saved results</button>}
          <button className="control" disabled={!rows} onClick={() => download(`sweep-${parameter}.csv`, toCsv(rows!), "text/csv")}>Export CSV</button>
          <button className="control" disabled={!saved} onClick={() => download("benchmark-results.json", JSON.stringify(saved, null, 1))}>Export all (JSON)</button>
        </span>
      </div>

      <section className="panel">
        <h2 className="panel-title">{METRICS[metric]} by {PARAMETERS[parameter].label.toLowerCase()}
          <span className="text-ink-3 text-xs font-normal">
            {isLive ? "live run: mean of 3 seeds, 60 components" : saved && `saved run: mean of ${saved.meta.seeds.length} seeds, ${saved.meta.components} components`}
          </span>
        </h2>
        <div className="h-80 p-3">
          <ResponsiveContainer>
            <LineChart data={points} margin={{ top: 8, right: 16, bottom: 20, left: 0 }}>
              <CartesianGrid stroke="var(--line)" vertical={false} />
              <XAxis dataKey="value" {...axisProps} label={{ value: PARAMETERS[parameter].axis, position: "insideBottom", offset: -12, fill: "var(--ink-2)", fontSize: 12 }} />
              <YAxis {...axisProps} width={44} domain={metric === "timestamp_mae_s" ? [0, "auto"] : [0, 1]} />
              <Tooltip contentStyle={tooltipStyle} formatter={(v) => (typeof v === "number" ? v.toFixed(3) : "n/a")} />
              <Legend verticalAlign="top" align="left" height={28} itemSorter={null} formatter={(v) => <span style={{ color: "var(--ink-2)", fontSize: 12 }}>{v}</span>} />
              {shown.map((s) => (
                <Line key={s.id} dataKey={s.id} name={s.label} stroke={s.color} strokeWidth={2} strokeDasharray={s.ablation ? "5 4" : undefined}
                  dot={{ r: 4, fill: s.color, stroke: "var(--surface)", strokeWidth: 2, strokeDasharray: "0" }} isAnimationActive={false} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
        <details className="border-line border-t px-3 py-2">
          <summary className="text-ink-2 cursor-pointer">Show as table</summary>
          <div className="overflow-x-auto"><table className="w-full">
            <thead><tr><th>Strategy</th>{points.map((v) => <th key={v.value} className="num">{v.value}</th>)}</tr></thead>
            <tbody>{shown.map((s) => <tr key={s.id}><td className="whitespace-nowrap">{s.label}</td>{points.map((v) => <td key={v.value} className="num">{ratio(v[s.id] as number | null)}</td>)}</tr>)}</tbody>
          </table></div>
        </details>
      </section>

      {saved && (
        <div className="grid gap-4 2xl:grid-cols-2">
          <section className="panel overflow-x-auto">
            <h2 className="panel-title">Accuracy at three clock offsets</h2>
            <table className="w-full">
              <thead><tr><th className="num">Offset</th><th>Strategy</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">F1</th><th className="num">MAE (s)</th><th className="num">Incorrect</th></tr></thead>
              <tbody>
                {saved.headline.filter((r) => shown.some((s) => s.id === r.strategy)).map((r) => (
                  <tr key={`${r.clock_offset_s}${r.strategy}`}>
                    <td className="num">{r.clock_offset_s} s</td><td className="whitespace-nowrap">{strategyLabel(r.strategy)}</td>
                    <td className="num">{ratio(r.precision)}</td><td className="num">{ratio(r.recall)}</td><td className="num">{ratio(r.f1)}</td>
                    <td className="num">{r.timestamp_mae_s.toFixed(3)}</td><td className="num">{(r.incorrect_association_rate * 100).toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section className="panel">
            <h2 className="panel-title">Execution time by dataset size
              <span className="text-ink-3 text-xs font-normal">log scales; {saved.meta.machine}, Python {saved.meta.python}</span>
            </h2>
            <div className="h-72 p-3">
              <ResponsiveContainer>
                <LineChart data={scaling} margin={{ top: 8, right: 24, bottom: 20, left: 0 }}>
                  <CartesianGrid stroke="var(--line)" vertical={false} />
                  <XAxis dataKey="events" type="number" scale="log" domain={["dataMin", "dataMax"]} ticks={sizes} {...axisProps} tickFormatter={(v: number) => v.toLocaleString()}
                    label={{ value: "Events", position: "insideBottom", offset: -12, fill: "var(--ink-2)", fontSize: 12 }} />
                  <YAxis scale="log" domain={[1, 1000]} ticks={[1, 10, 100, 1000]} {...axisProps} width={56} tickFormatter={(v: number) => `${v} ms`} />
                  <Tooltip contentStyle={tooltipStyle} labelFormatter={(v) => `${Number(v).toLocaleString()} events`} formatter={(v) => `${Number(v).toFixed(1)} ms`} />
                  <Legend verticalAlign="top" align="left" height={28} itemSorter={null} formatter={(v) => <span style={{ color: "var(--ink-2)", fontSize: 12 }}>{v}</span>} />
                  {STRATEGIES.filter((s) => !s.ablation).map((s) => (
                    <Line key={s.id} dataKey={s.id} name={s.label} stroke={s.color} strokeWidth={2} dot={{ r: 4, fill: s.color, stroke: "var(--surface)", strokeWidth: 2 }} isAnimationActive={false} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
