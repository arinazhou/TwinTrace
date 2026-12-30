import type { Strategy, TwinEvent } from "./api";

export const STRATEGIES: { id: Strategy; label: string; color: string; ablation?: boolean }[] = [
  { id: "constrained", label: "Clock + constraints", color: "var(--s1)" },
  { id: "nearest", label: "Nearest neighbor", color: "var(--s2)" },
  { id: "raw", label: "Raw timestamp", color: "var(--s3)" },
  { id: "clock_only", label: "Clock only (ablation)", color: "var(--s4)", ablation: true },
  { id: "constraints_only", label: "Constraints only (ablation)", color: "var(--s5)", ablation: true },
];
export const strategyLabel = (id: Strategy) => STRATEGIES.find((s) => s.id === id)!.label;

export const entityOf = (e: TwinEvent) => e.entity_id ?? e.inferred_entity_id;

/** Events that can be placed on the timeline, in replay order (same tie-break as the API). */
export function replayOrder(events: TwinEvent[]): TwinEvent[] {
  return events
    .filter((e) => e.corrected_time !== null && e.status !== "duplicate" && e.status !== "invalid")
    .sort(
      (a, b) =>
        a.corrected_time! - b.corrected_time! ||
        (a.record_id < b.record_id ? -1 : a.record_id > b.record_id ? 1 : 0),
    );
}

export interface Filters {
  sources: string[]; // empty means all
  entity: string;
  eventType: string;
}
export function applyFilters(events: TwinEvent[], f: Filters): TwinEvent[] {
  return events.filter(
    (e) =>
      (!f.sources.length || f.sources.includes(e.source_id)) &&
      (!f.entity || entityOf(e) === f.entity) &&
      (!f.eventType || e.event_type === f.eventType),
  );
}

/** Number of leading events at or before `time`; `events` must be in replay order. */
export function countUpTo(events: TwinEvent[], time: number): number {
  let lo = 0;
  let hi = events.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (events[mid].corrected_time! <= time) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** A record and everything matched to the same reference record. */
export function groupOf(event: TwinEvent, events: TwinEvent[]): TwinEvent[] {
  const root = event.matched_record_id ?? event.record_id;
  return events.filter((e) => e.record_id === root || e.matched_record_id === root);
}

export const clockTime = (t: number | null) =>
  t === null ? "none" : new Date(Math.round(t * 1000)).toISOString().slice(11, 23);

export function elapsed(seconds: number): string {
  const sign = seconds < 0 ? "-" : "";
  const s = Math.round(Math.abs(seconds));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${sign}${h}:${mm}:${ss}` : `${sign}${mm}:${ss}`;
}
export const signed = (v: number, digits = 2) => `${v >= 0 ? "+" : ""}${v.toFixed(digits)}`;
export const ratio = (v: number | null | undefined) => (v == null ? "n/a" : v.toFixed(3));
export const words = (s: string) => s.replaceAll("_", " ");

export function toCsv(rows: object[]): string {
  const columns = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const cell = (v: unknown) => {
    const s = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
    return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  return [columns, ...rows.map((r) => columns.map((c) => (r as Record<string, unknown>)[c]))]
    .map((r) => r.map(cell).join(","))
    .join("\n");
}

export function download(name: string, text: string, type = "application/json") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}
