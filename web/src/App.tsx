import { useEffect, useState } from "react";
import { api, type RunRequest, type RunResult } from "./api";
import Benchmark from "./Benchmark";
import Controls from "./Controls";
import { download } from "./lib";
import Overview from "./Overview";
import Timeline from "./Timeline";

const VIEWS = { overview: "Overview", timeline: "Timeline", benchmark: "Benchmark Lab" };
type View = keyof typeof VIEWS;

export const DEFAULT_REQUEST: RunRequest = {
  scenario: "manufacturing",
  size: 40,
  seed: 7,
  noise: {
    clock_offset_s: 7, drift_ppm: 0, jitter_s: 0.25, missing_rate: 0.05, duplicate_rate: 0.03,
    out_of_order_rate: 0.03, id_error_rate: 0.01, invalid_timestamp_rate: 0.005, anchor_count: 6,
  },
  strategy: { name: "constrained", tolerance_s: 3, ambiguity_margin_s: 0.5 },
};

function viewFromHash(): View {
  const v = location.hash.slice(1);
  return v in VIEWS ? (v as View) : "overview";
}

/** The failed inspection without a component ID, if there is one: the demo's key question. */
export const keyRecord = (data: RunResult) =>
  data.events.find((e) => e.payload.result === "FAIL" && !e.entity_id && e.status !== "duplicate");

export default function App() {
  const [view, setView] = useState<View>(viewFromHash);
  const [draft, setDraft] = useState(DEFAULT_REQUEST);
  // The request that produced `data`; state lookups and exports must match what is on screen.
  const [shown, setShown] = useState<{ request: RunRequest; data: RunResult } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    const abort = new AbortController();
    setBusy(true);
    const timer = setTimeout(async () => {
      try {
        const data = await api.run(draft, abort.signal);
        setShown({ request: draft, data });
        setSelected((s) =>
          s && data.events.some((e) => e.record_id === s) ? s : (keyRecord(data)?.record_id ?? null),
        );
        setError(null);
        setBusy(false);
      } catch (e) {
        if (abort.signal.aborted) return;
        setError(`${(e as Error).message}. Is the API running on port 8000?`);
        setBusy(false);
      }
    }, 200);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [draft]);

  const inspect = (recordId: string) => {
    setSelected(recordId);
    location.hash = "timeline";
  };
  const exportRun = async (format: "json" | "jsonl") => {
    if (!shown) return;
    try {
      download(`twintrace-${shown.request.scenario}.${format}`, await api.export(shown.request, format));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="flex min-h-screen flex-col">
      <header className="border-line bg-surface sticky top-0 z-20 flex h-11 items-center gap-6 border-b px-4">
        <span className="font-semibold tracking-tight">TwinTrace</span>
        <nav className="flex h-full gap-1">
          {(Object.keys(VIEWS) as View[]).map((v) => (
            <a key={v} href={`#${v}`} aria-current={view === v ? "page" : undefined}
              className={`flex items-center border-b-2 px-2 ${view === v ? "border-accent" : "text-ink-2 hover:text-ink border-transparent"}`}>
              {VIEWS[v]}
            </a>
          ))}
        </nav>
        <div className={`ml-auto flex items-center gap-2 ${view === "benchmark" ? "hidden" : ""}`}>
          <span className="text-ink-3 text-xs" role="status">{busy ? "Aligning…" : ""}</span>
          <button className="control" disabled={!shown} onClick={() => exportRun("json")}>Export JSON</button>
          <button className="control" disabled={!shown} onClick={() => exportRun("jsonl")}>Export JSONL</button>
        </div>
      </header>
      {error && <div role="alert" className="border-line text-bad bg-surface border-b px-4 py-2">{error}</div>}
      <div className="flex flex-1 flex-col lg:flex-row">
        {view !== "benchmark" && <Controls value={draft} onChange={setDraft} />}
        <main className={`min-w-0 flex-1 p-4 transition-opacity ${busy && shown ? "opacity-70" : ""}`}>
          {view === "benchmark" ? (
            <Benchmark />
          ) : !shown ? (
            <p className="text-ink-3">{busy ? "Loading the example scenario…" : "No data."}</p>
          ) : view === "overview" ? (
            <Overview {...shown} onInspect={inspect} />
          ) : (
            <Timeline key={shown.request.scenario} {...shown} selected={selected} onSelect={setSelected} />
          )}
        </main>
      </div>
    </div>
  );
}
