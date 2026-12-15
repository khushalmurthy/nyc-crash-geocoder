# Phase 3 decision rule: is a DeBERTa reranker worth building?

Written and committed BEFORE any corrupted geocoding run. Nothing in this file may be changed after the
first `stress --stage run` output exists; if a mistake is found, add a dated amendment at the bottom and
say so in `reports/stress_test.md`.

Scope: `dev` and `era_dev` only. `test` and `era_test` are never loaded (the `stress` command calls
`evaluate.check_tuning_splits` first and raises for them).

## Question

Held-out rows are much cleaner than the real invalid rows we want to recover. If we make held-out
strings as messy as the real invalid strings, does the rule-based baseline lose enough accuracy, in a
way a candidate reranker could win back, to justify building one?

## What is measured (step 2a)

Per street field (on-street, cross-street), on dev / era_dev strings and on real invalid on+cross rows:
- Invalid rows of 2025 (602 rows) are compared with `dev` (2025, 50,274 rows). Invalid rows of 2012-2016
  (98,314 rows) are compared with `era_dev` (13,124 rows). A slice under 300 rows would be pooled over all
  years; neither slice is that thin, so none was pooled. The 2025 slice is small (rates carry wide error
  bars, see n below).
- Placeholder strings (blank or the text `null`, `none`, `unknown` ...) are excluded from every
  denominator and are NOT injected. They are shown as a share. No model can recover them.
- Match classes, one per string, computed with the baseline's own vocabulary (CSCL + LION names):
  `exact` (cleaned string is an official name); `nickname` (needs a curated alias, or is a LION
  alternate-only name); `missing_suffix` (not exact, but adding a short suffix such as ST or AVE gives an
  official name); `typo` (not exact, not missing-suffix, accepted by the fuzzy step; the edit operations
  insert / delete / substitute / transpose against the accepted name are counted); `unmatched` (none of
  the above).
- Binary features: lowercase (any a-z), extra whitespace (leading, trailing or doubled), punctuation (any
  character other than letters, digits, space).
- Categorical feature: suffix style. Among strings with a recognized suffix, the share that is long
  (AVENUE) rather than short (AVE).

Measured rates (share of non-placeholder strings; `n` is the denominator; the long-suffix row uses strings
with a recognized suffix):

| Split | Feature | Dev strings: on | Invalid: on | Dev strings: cross | Invalid: cross |
|---|---|---|---|---|---|
| dev | lowercase (any a-z) | 0.04% (n=50,274) | 32.06% (n=602) | 0.04% (n=50,274) | 34.13% (n=545) |
| dev | extra whitespace | 0.00% (n=50,274) | 0.00% (n=602) | 0.00% (n=50,274) | 0.00% (n=545) |
| dev | punctuation | 0.06% (n=50,274) | 2.33% (n=602) | 0.05% (n=50,274) | 2.39% (n=545) |
| dev | long suffix, share of strings with a recognized suffix | 3.07% (n=47,171) | 37.33% (n=450) | 2.71% (n=46,987) | 41.20% (n=432) |
| dev | nickname (alias or LION alternate) | 0.01% (n=50,274) | 3.16% (n=602) | 0.37% (n=50,274) | 2.75% (n=545) |
| dev | missing suffix | 0.00% (n=50,274) | 1.66% (n=602) | 0.00% (n=50,274) | 2.94% (n=545) |
| dev | typo (fuzzy-only match) | 0.11% (n=50,274) | 7.48% (n=602) | 0.13% (n=50,274) | 10.46% (n=545) |
| dev | exact official name (not injected) | 99.83% (n=50,274) | 78.57% (n=602) | 99.42% (n=50,274) | 74.31% (n=545) |
| dev | unmatched (not injected) | 0.05% (n=50,274) | 9.14% (n=602) | 0.08% (n=50,274) | 9.54% (n=545) |
| dev | placeholder text such as null (not injected) | 0.00% (n=50,274) | 0.00% (n=602) | 0.00% (n=50,274) | 9.47% (n=602) |
| era_dev | lowercase (any a-z) | 0.02% (n=13,124) | 0.93% (n=98,312) | 0.02% (n=13,124) | 0.91% (n=98,308) |
| era_dev | extra whitespace | 0.00% (n=13,124) | 0.01% (n=98,312) | 0.00% (n=13,124) | 0.01% (n=98,308) |
| era_dev | punctuation | 0.00% (n=13,124) | 0.09% (n=98,312) | 0.00% (n=13,124) | 0.07% (n=98,308) |
| era_dev | long suffix, share of strings with a recognized suffix | 99.99% (n=12,399) | 99.15% (n=89,287) | 99.99% (n=12,343) | 99.39% (n=90,056) |
| era_dev | nickname (alias or LION alternate) | 1.43% (n=13,124) | 3.32% (n=98,312) | 1.43% (n=13,124) | 4.01% (n=98,308) |
| era_dev | missing suffix | 0.00% (n=13,124) | 0.04% (n=98,312) | 0.01% (n=13,124) | 0.10% (n=98,308) |
| era_dev | typo (fuzzy-only match) | 0.00% (n=13,124) | 0.21% (n=98,312) | 0.00% (n=13,124) | 0.25% (n=98,308) |
| era_dev | exact official name (not injected) | 98.54% (n=13,124) | 96.00% (n=98,312) | 98.48% (n=13,124) | 95.22% (n=98,308) |
| era_dev | unmatched (not injected) | 0.02% (n=13,124) | 0.44% (n=98,312) | 0.08% (n=13,124) | 0.42% (n=98,308) |


Edit model of the typos in the invalid rows (strings that the fuzzy step accepted). Operations are
counted from the official name to the raw string, so `insert` means the raw string has an extra letter.

| Split | 1 edit | 2 edits | 3+ edits | insert | delete | substitute | transpose | typo strings |
|---|---|---|---|---|---|---|---|---|
| dev (invalid 2025) | 46.1% | 20.6% | 33.3% | 68.8% | 22.5% | 6.3% | 2.5% | 102 |
| era_dev (invalid 2012-2016) | 51.4% | 10.3% | 38.2% | 38.9% | 37.7% | 19.7% | 3.7% | 455 |

Bias note (typo rate). The typo rate above counts only strings the baseline matched through the fuzzy
step, so it undercounts typos: a misspelling the fuzzy step cannot accept lands in `unmatched`. Second
estimate: a seeded sample of 100 `unmatched` invalid strings (from all years; there are 3,096 such
strings) was labeled by hand for "is this a misspelling or spacing slip of a real street name". Result:
14 of 100 are typos (aveune, sttreet, avunue, 67avenue, express way, reverand, degan, SREET, ET for E,
est for east, robison, park way, east 17street). The other 86 are ramps and exits, route and highway
names missing from CSCL, house-number addresses, place names, text such as `dead end`, and two streets
joined in one field. Adding 14% of the unmatched share to the typo rate gives about 8.8% (on) and 11.8%
(cross) for 2025 and 0.27% (on) and 0.31% (cross) for 2012-2016, against the 7.5%, 10.5%, 0.21%, 0.25%
measured. The corrupter uses the measured (fuzzy-only) rate, which is the conservative reading; the
`2x` level covers the gap for 2025. The hand labels are in
`data/interim/phase3/stress/handlabel.csv` (not in git).

## How strings are corrupted (step 2c)

Toward the invalid-row distribution, not on top of it. For each feature, per split and field, with dev
rate `p_d` and invalid rate `p_i`:
- Binary feature: if `p_i > p_d`, each string that lacks the feature gets it with probability
  `(p_i - p_d) / (1 - p_d)`. If `p_i <= p_d`, nothing is applied.
- Classes `nickname`, `missing_suffix`, `typo`: applied to disjoint exact-match strings, with probability
  `(p_i - p_d) * N / (eligible strings)`, so the expected extra count is the gap. A string is eligible only
  if the edit is possible (a nickname needs a real alternate of its true street; a missing suffix needs
  a removable suffix; a typo is drawn until the baseline classifies it as a typo). Same rule: nothing if
  `p_i <= p_d`.
- Suffix style: categorical, so strings move in either direction (short to long, or long to short) with a
  probability that brings the long share to the invalid share.
- `measured` level: the target is the invalid rate. `2x` level: `p_d + 2 (p_i - p_d)`, capped at 1.
- Each feature draws from its own seeded stream (seed `config.STRESS_SEED`), so features are independent
  and `measured` is nested inside `2x`. Typos use the edit model above. Nicknames are real LION
  alternate-only names on the same segments as the true street (or curated aliases of it), in the true
  borough.
- Punctuation is inserted at the end of a word, drawn from the punctuation characters seen in invalid
  strings except `&`, which the baseline would read as the word AND. Lowercase uses the measured mix of
  all-lower, title case and other mixed case.
- Not injected: `unmatched` strings, ramps, placeholders, wrong names. The stress test therefore
  understates real messiness; it tests the part of the mess that a name reranker could plausibly fix.

Match check (blocks the decision). For every feature, field and split, the corrupted dev rate must be
within the larger of 0.5 points and 2 standard errors of the invalid rate (`measured` level). The
standard error is that of a difference of two proportions. A feature whose invalid rate is not above its
dev rate is shown as `exempt` (the rule applies nothing, so the corrupted rate equals the dev rate); it
is never counted as a pass or a fail, and any exempt feature that sits more than the tolerance away from
the invalid rate is named in the report. Any failure blocks the decision until the corrupter is fixed.

## The metric

Placed = the baseline resolved the row AND the point is within 200 m of the truth, as a share of all
rows, with the borough hidden (`evaluate.run_cell`, condition `borough_hidden`, baseline method). Rows
are `dev` plus `era_dev`, pooled.

Levels: `clean` (unchanged strings), `measured`, `2x`.

Oracle headroom = share of all rows where the baseline is NOT placed, but a true street name
(`evaluate.true_names`: official segment names within 40 m of the truth point, cleaned with the
baseline's `normalize`) is among the top-k (k = 5) candidates for BOTH streets. This is the registered,
decisive definition (`headroom_literal`). A reranker could recover at most these rows. It is an upper
bound: it also counts rows whose baseline failure is geometric even though the baseline already chose the
right names. A stricter figure (`headroom_name`: additionally the baseline's chosen name is wrong for at
least one street) is reported next to it. It does not decide. If the two lead to different decisions the
report says so.

## The rule

Build DeBERTa only if BOTH hold at the `measured` level, dev + era_dev pooled:
1. placement drops from `clean` to `measured` by MORE than 2.0 points; and
2. oracle headroom (`headroom_literal`) is AT LEAST 1.0 point of rows.

Otherwise do not build it; report which rule-based fixes (case folding, typo-tolerant exact lookup,
suffix completion, alternate names) close the gap instead.

The `2x` level is reported only and does not change the decision. A failed match check turns the decision
into "blocked", not "build" or "do not build".

The thresholds live in `config.py` (`STRESS_DROP_POINTS`, `STRESS_HEADROOM_POINTS`).

## Limitations registered in advance

- Ground truth is the official geocoder's point, not the true crash location.
- The corruptions are drawn from real strings, but they are applied to clean rows. Real invalid rows also
  carry errors the stress test does not inject (unmatched ramps, wrong cross streets).
- The 2025 invalid slice has 602 rows, so its rates (and the `dev` corruption targets) are noisy.
- The hand-labeled sample is 100 strings from all years.

## Amendment 1 (2026-12-15), after the first corrupted run

The rule, the metric, the thresholds (2.0 points, 1.0 point) and the match check are unchanged. Two
changes to how the strings are produced, and three additions that explain the result:

1. Nickname source. The first run took a nickname from any LION alternate-only name of the true
   street in the true borough. Alternates often cover only part of a street, so a crash on another
   stretch got a name that does not exist there, and the baseline found no intersection (3 to 4
   points of that run's drop). Nicknames now come only from alternates on CSCL segments within 40 m
   of the true point that also carry the street's name. This was changed after seeing the first
   run's numbers. First run: placement drop 7.09 points, headroom 3.67 points, decision BUILD
   DeBERTa. Current run: drop 3.65, headroom 3.66, decision BUILD DeBERTa. Both are in
   `reports/stress_test.md`.
2. Punctuation characters inserted are limited to printable ASCII (no control or accented
   characters) and never `&`.
3. Added, report-only, not part of the rule: a one-feature-at-a-time ablation, a table of why
   rows fail, a counterfactual in which a suffix is added when exactly one short suffix gives an
   official name, and a Wilson interval for the 2025 missing-suffix rate.

## Deviation (2026-12-15): BUILD outcome overridden

The registered rule, applied mechanically, says **BUILD DeBERTa**. At the `measured` level, with dev and era_dev pooled, placement drops 3.65 points (threshold: more than 2.0) and oracle headroom is 3.66 points (threshold: at least 1.0). The match check passed.

**We are not building DeBERTa now.** This is a deliberate, owner-approved deviation from the registered rule, for two reasons:

a. **The drop is a geometry problem, not a text problem.** 3.55 of the 3.65 points come from missing street suffixes (`W 46` for `W 46 ST`). In these rows the true name is often in the top 5 candidates but scores below the acceptance cutoff. When several suffixes are possible (`SMITH ST` or `SMITH AVE`), a text-only cross-encoder has nothing in the string to choose by; only the street geometry can decide. In an evaluation-only counterfactual, adding a suffix when exactly one fits recovered 1.25 of the 3.55 points without any model.

b. **The pooled figure overweights the 2025 slice.** Pooling weights each split by its number of held-out rows: dev (2025) has 50,274 and era_dev (2012-2016) has 13,124. Real invalid rows are the reverse: 602 from 2025 and 98,314 from 2012-2016.
   - Per split at `measured`, the drop is 4.58 points on dev and 0.08 on era_dev. Oracle headroom is 4.47 and 0.57 points.
   - Weighted by invalid-row counts instead, the drop is about 0.11 points and the headroom about 0.59 points. Both are below the thresholds.
   - This weighting was not registered in advance. It is recorded here as the reason for the deviation, not as a re-scoring of the rule.

**Corrupter change.** The corrupter was changed once, after the first corrupted run (Amendment 1). Nicknames had been drawn from LION alternate names that do not exist at the crash location; they now come only from alternates within 40 m of the true point. The first run gave a drop of 7.09 points and headroom of 3.67; the corrected run gave 3.65 and 3.66. Both runs said BUILD, so the change did not affect the outcome. The deviation above does not rely on it.

**What happens next.** The next phase builds a geometry-aware suffix fallback. Before any rerun, it will commit a new decision rule that weights results by where invalid rows are. It will also add a 2017-2024 tuning slice, carved from `train_pool` and permanently excluded from any future training. DeBERTa is reconsidered only if that rule is met after the fallback is in place.
