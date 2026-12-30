# Design notes

Why TwinTrace is built the way it is, and what was considered instead.

## 1. Observed and inferred data never mix

`Event` is a frozen model holding what the source said, including the verbatim timestamp and the
entire raw record. `AlignedEvent` adds derived fields beside it. If matching gives a record an
entity, it goes in `inferred_entity_id`; `entity_id` stays empty.

`record_id` (source plus row) exists because `event_id` cannot be trusted to be unique: duplicates
and ID reuse are among the faults being detected.

## 2. The domain is data

The engine receives an `AlignmentSpec`: the reference source, which event types may describe one
another, and how to recognize an anchor. The acoustic scenario uses different sources, event types
and time scales with no engine changes.

## 3. Clock model

`delta(t) = offset + drift × (t − origin)`, where `t` is the *source's* time and `delta` is source
minus reference. Fitting against source time means correction is `t − delta(t)`, with no inversion.
The origin is the median anchor time, which keeps offset and drift estimates nearly independent.

- **Median and Theil–Sen, not least squares.** One marker logged a minute late would drag a
  least-squares fit. A median tolerates close to half the anchors being bad, and Theil–Sen about
  29%.
- **Drift must earn its place.** For evenly spaced anchors, slope × span has a standard error of
  about σ√(12/n). Drift is used only above four of those, and with at least six anchors.
- **A bug worth remembering.** The first version estimated σ with the median absolute deviation.
  With four to eight anchors, the MAD is often near zero by chance, so noise looked significant: in
  simulation, false drift was reported in up to 22% of drift-free runs. Now the MAD is only used to
  reject outliers, with a wider limit for small samples, and σ is the residual standard deviation
  corrected for degrees of freedom. False reports fell to about 1% or less.
  `test_jitter_is_rarely_mistaken_for_drift` guards this.
- **Knowing when to decline.** If the standard error exceeds half the matching tolerance, the
  estimate is less precise than the window it serves. The clock is left uncorrected and flagged.

## 4. Matching

**Candidates.** Two `searchsorted` calls give each event's window in the sorted reference, and the
pairs are expanded with array operations. The cost is O(n log m + E) for E candidate pairs. At a
fixed tolerance and event rate, E grows linearly with n.

**Assignment.** Each round accepts pairs that are cheapest for both sides and clear the ambiguity
margin, removes them, and repeats.

- With zero margin this equals greedy matching by ascending cost. A test checks that against a plain
  implementation.
- The Hungarian algorithm minimizes total cost, but costs O(n³) in the dense case and always returns
  an answer. Minimizing the *sum* also lets it accept a poor pair to improve another, which is hard
  to justify to someone asking why two records were linked.
- Ambiguity is checked from both sides. Two observations competing for one reference event are as
  ambiguous as one observation between two.

**Order.** ID-confirmed pairs go first. They are the strongest evidence, and each one removes a
reference event from consideration for records without an ID.

**Determinism.** Ties break on source row, so shuffling the input cannot change the result. A test
found that an earlier version did not guarantee this for exact duplicates.

## 5. Evaluation

- **Same conditions.** All strategies share deduplication and the same pool of matchable events.
  Differences come from the matching rule alone. The nearest-neighbor baseline is one-to-one, which
  is stronger than a typical nearest join.
- **Paired randomness.** Each fault has its own random stream and consumes a fixed number of draws.
  Raising the missing rate removes more events and changes nothing else, so differences along a
  sweep are not caused by reshuffled noise.
- **Undefined is not zero.** Precision is `null` when nothing was predicted.
- **Fair sweeps.** At a 7 s offset the baselines score zero whatever else changes, so jitter,
  missing-data and ID sweeps run with synchronized clocks, the baselines' best case.
- **Timing is isolated.** Accuracy runs use several processes; timing runs alone afterwards. A test
  checks that parallel and serial accuracy are identical.

## 6. Replay

State is recomputed by folding the event log up to the chosen time, not stored and undone. Stepping
backward therefore cannot disagree with stepping forward. Each field remembers the record that set
it, and whether that record's link to the entity was observed or inferred. The cost is linear per
query, fine at this scale; periodic snapshots would be the next step.

## 7. Questions a reviewer may ask

**Is the demo rigged?** The default 7 s offset was chosen because it is close to the time between
components, where a wrong match looks plausible. That is why the benchmark also reports 0 s and
2 s, and sweeps from 0 to 40 s. At 0 s, nearest-neighbor reaches an F1 of about 0.8.

**Why does constraint-only beat the full strategy at high jitter?** That sweep has synchronized
clocks, so there is nothing to correct. Anchors are jittered too, and correction adds their error.

**Why keep strategy 3 if clock-only wins on the acoustic data?** The gap is small and comes from
refusing to match misread IDs. Whether a false link or a missed link costs more depends on the use;
TwinTrace assumes a false link does, because it is harder to notice.

**What would break first in production?** Clock resets, then uneven reference coverage. Neither is
handled well by one linear clock model and a single reference.
