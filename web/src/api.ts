export type Strategy = "raw" | "nearest" | "constrained" | "clock_only" | "constraints_only";
export type Status =
  | "reference" | "matched" | "ambiguous" | "unmatched"
  | "anchor" | "context" | "duplicate" | "invalid";

export interface Noise {
  clock_offset_s: number;
  drift_ppm: number;
  jitter_s: number;
  missing_rate: number;
  duplicate_rate: number;
  out_of_order_rate: number;
  id_error_rate: number;
  invalid_timestamp_rate: number;
  anchor_count: number;
}

export interface RunRequest {
  scenario: "manufacturing" | "environmental";
  size: number;
  seed: number;
  noise: Noise;
  strategy: { name: Strategy; tolerance_s: number; ambiguity_margin_s: number };
}

export interface TwinEvent {
  record_id: string;
  event_id: string;
  source_id: string;
  source_type: string;
  original_timestamp: string | number | null;
  event_time: number | null;
  corrected_time: number | null;
  time_uncertainty_s: number | null;
  entity_id: string | null;
  inferred_entity_id: string | null;
  location: string | null;
  event_type: string;
  payload: Record<string, unknown>;
  provenance: { adapter: string; origin: string; row: number; raw: unknown; notes: string[] };
  status: Status;
  reason: string | null;
  confidence: number | null;
  matched_record_id: string | null;
  duplicate_of: string | null;
}

export interface Association {
  record_id: string;
  reference_record_id: string;
  source_id: string;
  delta_s: number;
  confidence: number;
  basis: string[];
}

export interface Clock {
  source_id: string;
  status: string;
  model: string;
  offset_s: number;
  drift_ppm: number;
  anchors_used: number;
  anchors_rejected: number;
  standard_error_s: number | null;
}

export interface Issue {
  code: string;
  severity: "error" | "warning" | "info";
  source_id: string;
  message: string;
  suggestion: string;
  record_ids: string[];
}

export interface SourceSummary {
  source_id: string;
  source_type: string;
  events: number;
  matchable: number;
  matched: number;
  ambiguous: number;
  unmatched: number;
  duplicates: number;
  invalid_timestamps: number;
  out_of_order: number;
  missing_observations: number;
}

export interface MetricRow {
  strategy: Strategy;
  precision: number | null;
  recall: number;
  f1: number;
  timestamp_mae_s: number;
  unmatched_rate: number;
  incorrect_association_rate: number;
  execution_ms?: number;
  throughput_eps?: number;
}

export interface RunResult {
  events: TwinEvent[];
  associations: Association[];
  clocks: Clock[];
  quality: { issues: Issue[]; counts: Record<string, number>; sources: SourceSummary[] };
  reference_source: string;
  comparison: MetricRow[];
  evaluation: {
    association_correct: Record<string, boolean>;
    true_entity: Record<string, string | null>;
    injected_offsets_s: Record<string, number>;
  };
}

export interface StateField {
  value: unknown;
  record_id: string;
  source_id: string;
  time: number;
  inferred: boolean;
  confidence: number | null;
}
export interface EntityState {
  entity_id: string;
  fields: Record<string, StateField>;
  contributing_records: string[];
}

export type SweepRow = MetricRow & { parameter: string; value: number };
export interface BenchmarkResults {
  meta: { seeds: number[]; components: number; python: string; machine: string };
  headline: (MetricRow & { clock_offset_s: number })[];
  sweeps: Record<string, SweepRow[]>;
  scaling: { strategy: Strategy; events: number; execution_ms: number; throughput_eps: number }[];
}

async function request(path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw new Error(`${path} returned ${response.status}`);
  return response;
}

export const api = {
  run: async (r: RunRequest, signal?: AbortSignal): Promise<RunResult> =>
    (await request("/api/run", r, signal)).json(),
  state: async (run: RunRequest, entity_id: string, time: number, signal?: AbortSignal): Promise<EntityState> =>
    (await request("/api/state", { run, entity_id, time }, signal)).json(),
  results: async (): Promise<BenchmarkResults> => (await request("/api/benchmark/results")).json(),
  sweep: async (parameter: string, components: number, seeds: number): Promise<SweepRow[]> =>
    (await request("/api/benchmark/sweep", { parameter, components, seeds })).json(),
  export: async (r: RunRequest, format: "json" | "jsonl"): Promise<string> =>
    (await request(`/api/export?format=${format}`, r)).text(),
};
