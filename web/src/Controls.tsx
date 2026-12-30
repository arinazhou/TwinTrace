import type { Noise, RunRequest, Strategy } from "./api";
import { DEFAULT_REQUEST } from "./App";
import { STRATEGIES } from "./lib";

function Slider(p: {
  label: string; value: number; min: number; max: number; step: number;
  format: (v: number) => string; onChange: (v: number) => void;
}) {
  return (
    <label className="block">
      <span className="flex justify-between">
        <span className="text-ink-2">{p.label}</span>
        <span className="font-mono text-xs">{p.format(p.value)}</span>
      </span>
      <input type="range" className="accent-accent w-full" min={p.min} max={p.max} step={p.step}
        value={p.value} onChange={(e) => p.onChange(Number(e.target.value))} />
    </label>
  );
}

const seconds = (v: number) => `${v} s`;
const percent = (v: number) => `${Math.round(v * 100)}%`;

export default function Controls({ value, onChange }: { value: RunRequest; onChange: (r: RunRequest) => void }) {
  const noise = (key: keyof Noise) => (v: number) =>
    onChange({ ...value, noise: { ...value.noise, [key]: v } });
  const environmental = value.scenario === "environmental";
  const setScenario = (scenario: RunRequest["scenario"]) =>
    onChange(
      scenario === "manufacturing"
        ? { ...DEFAULT_REQUEST, strategy: value.strategy }
        : {
            ...value, scenario, size: 12,
            noise: { ...value.noise, clock_offset_s: 20, drift_ppm: 40, jitter_s: 0.3, anchor_count: 12 },
          },
    );

  return (
    <aside aria-label="Scenario controls"
      className="border-line bg-surface w-full shrink-0 space-y-3 border-b p-4 lg:w-60 lg:border-r lg:border-b-0">
      <label className="block">
        <span className="text-ink-2">Scenario</span>
        <select className="control mt-1 w-full" value={value.scenario}
          onChange={(e) => setScenario(e.target.value as RunRequest["scenario"])}>
          <option value="manufacturing">Production line</option>
          <option value="environmental">Acoustic monitoring</option>
        </select>
      </label>
      <label className="block">
        <span className="text-ink-2">Alignment strategy</span>
        <select className="control mt-1 w-full" value={value.strategy.name}
          onChange={(e) => onChange({ ...value, strategy: { ...value.strategy, name: e.target.value as Strategy } })}>
          {STRATEGIES.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
      </label>
      <Slider label="Match tolerance" value={value.strategy.tolerance_s} min={0.5} max={12} step={0.5} format={seconds}
        onChange={(v) => onChange({ ...value, strategy: { ...value.strategy, tolerance_s: v } })} />
      <hr className="border-line" />
      <Slider label="Clock offset" value={value.noise.clock_offset_s} min={0} max={40} step={0.5} format={seconds} onChange={noise("clock_offset_s")} />
      <Slider label="Clock drift" value={value.noise.drift_ppm} min={0} max={200} step={10} format={(v) => `${v} ppm`} onChange={noise("drift_ppm")} />
      <Slider label="Timestamp jitter (σ)" value={value.noise.jitter_s} min={0} max={3} step={0.05} format={seconds} onChange={noise("jitter_s")} />
      <Slider label="Missing data" value={value.noise.missing_rate} min={0} max={0.5} step={0.01} format={percent} onChange={noise("missing_rate")} />
      <Slider label="Duplicate events" value={value.noise.duplicate_rate} min={0} max={0.5} step={0.01} format={percent} onChange={noise("duplicate_rate")} />
      <Slider label="Sync anchors" value={value.noise.anchor_count} min={0} max={30} step={1} format={String} onChange={noise("anchor_count")} />
      <hr className="border-line" />
      <Slider label={environmental ? "Recording length" : "Components"} value={value.size}
        min={environmental ? 6 : 10} max={environmental ? 48 : 300} step={environmental ? 6 : 10}
        format={(v) => (environmental ? `${v} h` : String(v))} onChange={(size) => onChange({ ...value, size })} />
      <label className="flex items-center justify-between">
        <span className="text-ink-2">Random seed</span>
        <input type="number" min={0} max={99999} className="control w-20 text-right font-mono" value={value.seed}
          onChange={(e) => onChange({ ...value, seed: Math.min(99999, Math.max(0, Math.trunc(Number(e.target.value) || 0))) })} />
      </label>
      <button className="control w-full" onClick={() => onChange(DEFAULT_REQUEST)}>Reset to example</button>
      <p className="text-ink-3 text-xs">
        All data is synthetic. Offset is scaled per source: camera ×−0.6, inspection ×1, operator ×1.5
        {environmental && " (recorder ×1, maintenance ×−1.5 in this scenario)"}.
      </p>
    </aside>
  );
}
