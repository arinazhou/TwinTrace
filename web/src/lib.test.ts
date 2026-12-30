import { describe, expect, it } from "vitest";
import type { TwinEvent } from "./api";
import { applyFilters, countUpTo, elapsed, groupOf, replayOrder, toCsv } from "./lib";

const ev = (id: string, t: number | null, extra: Partial<TwinEvent> = {}) =>
  ({
    record_id: id, corrected_time: t, status: "matched", source_id: "s", event_type: "k",
    entity_id: null, inferred_entity_id: null, matched_record_id: null, ...extra,
  }) as TwinEvent;

describe("replay", () => {
  it("orders by corrected time then record id, dropping duplicates and invalid records", () => {
    const events = [ev("b", 2), ev("a", 2), ev("c", 1), ev("d", 0, { status: "duplicate" }), ev("e", null)];
    expect(replayOrder(events).map((e) => e.record_id)).toEqual(["c", "a", "b"]);
  });
  it("counts applied events inclusively", () => {
    const events = [ev("a", 1), ev("b", 2), ev("c", 2), ev("d", 3)];
    expect([0, 1, 2, 9].map((t) => countUpTo(events, t))).toEqual([0, 1, 3, 4]);
  });
  it("filters on the inferred entity when none was observed", () => {
    const events = [ev("a", 1, { inferred_entity_id: "X" }), ev("b", 2, { entity_id: "Y" })];
    const f = { sources: [], entity: "X", eventType: "" };
    expect(applyFilters(events, f).map((e) => e.record_id)).toEqual(["a"]);
  });
  it("groups every record matched to the same reference", () => {
    const events = [ev("r", 1), ev("a", 1, { matched_record_id: "r" }), ev("b", 1, { matched_record_id: "r" }), ev("z", 1)];
    expect(groupOf(events[1], events).map((e) => e.record_id)).toEqual(["r", "a", "b"]);
  });
});

it("formats elapsed time without 60-second artifacts", () => {
  expect([59.7, 3600, -5].map(elapsed)).toEqual(["01:00", "1:00:00", "-00:05"]);
});
it("escapes CSV cells", () => {
  expect(toCsv([{ a: 'x,"y"', b: null }])).toBe('a,b\n"x,""y""",');
});
