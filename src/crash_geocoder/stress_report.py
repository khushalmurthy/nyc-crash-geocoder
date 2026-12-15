"""Render reports/stress_test.md from the stress tables (no recomputation, no geocoding)."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from pathlib import Path

import pandas as pd

from crash_geocoder import audit, config
from crash_geocoder import evaluate as ev
from crash_geocoder import stress

# final_run.json as recorded before step 2 began (mtime 1797295138, 665 bytes). The stress code
# never writes it; the report re-hashes it so a change would show.
FINAL_RUN_SHA_BEFORE = "a2dfc32314459ccea6cce4caff7e97c9af7c97e1"
FEATURE_LABEL = {
    "lowercase": "lowercase", "whitespace": "extra whitespace", "punct": "punctuation",
    "long": "long suffix (share of suffixed strings)", "nickname": "nickname / alternate name",
    "missing_suffix": "missing suffix", "typo": "typo",
}
LEVEL_LABEL = {"clean": "clean", "measured": "measured", "2x": "2x"}


def _pct(x, nd=2) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}%"


def _rate(x, nd=2) -> str:
    return _pct(100.0 * x, nd)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - w) / d, (c + w) / d


def _git(*args) -> str:
    try:
        return subprocess.check_output(["git", *args], cwd=config.REPO_ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def rule_commit() -> str:
    """Hashes of the commits that touched the decision-rule file, oldest first."""
    out = _git("log", "--reverse", "--format=%h %ad %s", "--date=short", "--",
               "docs/phase3_decision_rule.md")
    return out


def write_report(d: Path = stress.STRESS_DIR, out: Path = stress.REPORT_PATH) -> Path:
    d = Path(d)
    rates = pd.read_csv(d / "rates.csv")
    edit = pd.read_csv(d / "edit_model.csv")
    chk = pd.read_csv(d / "match_check.csv")
    pooled = pd.read_csv(d / "pooled.csv")
    plc = pd.read_csv(d / "placement.csv")
    cats = pd.read_csv(d / "categories.csv")
    dec = pd.read_csv(d / "decision.csv").iloc[0]
    ex = pd.read_csv(d / "examples.csv")
    abl = pd.read_csv(d / "ablation.csv")
    abl_s = pd.read_csv(d / "ablation_by_split.csv")
    causes = pd.read_csv(d / "fail_causes.csv")
    cf = pd.read_csv(d / "counterfactual_suffix.csv")
    changed = pd.read_csv(d / "strings_changed.csv")
    meta = json.loads((d / "meta.json").read_text())
    hl = pd.read_csv(d / "handlabel.csv")
    v1 = d.parent / "stress_v1_borough_alts"
    rep = d.parent / "stress_repeat"
    p = pooled.set_index("level")
    ab = abl.set_index("level")
    clean_pl = float(p.loc["clean", "pct_placed"])
    L: list[str] = []
    add = L.append

    commits = rule_commit().splitlines()
    first = commits[0].split()[0] if commits else "unknown"
    amend = commits[1:] if len(commits) > 1 else []

    add("# Stress test: does messy street text justify a DeBERTa reranker?\n")
    add(f"- Splits used: dev and era_dev only. test and era_test were never loaded.")
    add(f"- Decision rule registered in commit `{first}` (`docs/phase3_decision_rule.md`), before any "
        "corrupted geocoding run." + (f" Later commits to that file (amendments): "
                                      f"{'; '.join('`' + a.split()[0] + '`' for a in amend)}."
                                      if amend else ""))
    add(f"- Seed {config.STRESS_SEED}. Git commit of the code: `{audit.git_commit()}`.")
    add("- Baseline = name cleanup + rapidfuzz + CSCL and LION names + intersection, borough hidden "
        "for every row.\n")

    # ---- decision
    add("## Decision (applied mechanically)\n")
    add(f"**{dec['decision']}**\n")
    add("The registered rule says: build DeBERTa only if, at the `measured` level and with dev and "
        "era_dev pooled, placement falls by MORE than "
        f"{config.STRESS_DROP_POINTS:.1f} points AND oracle headroom is at least "
        f"{config.STRESS_HEADROOM_POINTS:.1f} point. A failed match check blocks the decision.\n")
    add(audit.md_table(pd.DataFrame({
        "test": ["match check (all features)", "placement drop, clean to measured",
                 "oracle headroom (registered, literal)",
                 "oracle headroom, name-choice only (reported, not decisive)"],
        "threshold": ["every feature passes", f"> {config.STRESS_DROP_POINTS:.1f} points",
                      f">= {config.STRESS_HEADROOM_POINTS:.1f} point",
                      f">= {config.STRESS_HEADROOM_POINTS:.1f} point"],
        "measured": ["passed" if dec["match_check_passed"] else "FAILED",
                     f"{dec['drop_points']:.2f} points",
                     f"{dec['headroom_points']:.2f} points", f"{dec['headroom_name_points']:.2f} points"],
        "met": [str(bool(dec["match_check_passed"])), str(bool(dec["drop_met"])),
                str(bool(dec["headroom_met"])),
                str(bool(dec["headroom_name_points"] >= config.STRESS_HEADROOM_POINTS))]})) + "\n")
    add(f"With the name-choice-only headroom the decision would be: {dec['decision_if_name_headroom']}.\n")

    # ---- plain-language reading
    pl_ab = abl.set_index("level")
    drop_total = clean_pl - float(p.loc["measured", "pct_placed"])

    def drop_of(level):
        return clean_pl - float(pl_ab.loc[level, "pct_placed"]) if level in pl_ab.index else float("nan")

    ms = drop_of("only:missing_suffix")
    tp = drop_of("only:typo")
    nk = drop_of("only:nickname")
    surface = max(abs(drop_of(f"only:{f}")) for f in ("lowercase", "whitespace", "punct", "long"))
    sp = abl_s.set_index(["split", "level"])
    dev_drop = float(sp.loc[("dev", "clean"), "pct_placed"] - sp.loc[("dev", "only:missing_suffix"), "pct_placed"])
    era_drop = float(sp.loc[("era_dev", "clean"), "pct_placed"] - sp.loc[("era_dev", "only:missing_suffix"), "pct_placed"])
    cfm = cf.set_index("level")
    cf_gain = float(cfm.loc["measured+suffix_completion", "pct_placed"] - cfm.loc["measured", "pct_placed"])
    add("## What the numbers say, in plain language\n")
    add(f"- Making dev and era_dev strings as messy as the real invalid rows lowers the share of rows "
        f"placed within 200 m from {clean_pl:.2f}% to {float(p.loc['measured','pct_placed']):.2f}% "
        f"(a drop of {drop_total:.2f} points), and to {float(p.loc['2x','pct_placed']):.2f}% at 2x.")
    nk = 0.0 if abs(nk) < 0.005 else nk
    add(f"- One feature explains almost all of that drop. Applied alone, missing suffix "
        f"(a string such as `W 46` or `FLUSHING` for an official `W 46 ST` / `FLUSHING AVE`) costs "
        f"{ms:.2f} points. Typos alone cost {tp:.2f} points, nicknames {nk:.2f}, and lowercase, "
        f"extra spaces, punctuation and long suffixes cost {surface:.2f} (cleanup already removes "
        "them).")
    add(f"- The missing-suffix cost comes almost entirely from the 2025 slice: {dev_drop:.2f} points on "
        f"dev against {era_drop:.2f} on era_dev. Missing suffix is rare in 2012-2016 invalid rows "
        "(0.04-0.10% of strings) and common in 2025 invalid rows (1.7% and 2.9%), but the 2025 "
        "figure rests on 10 and 16 strings (602 rows). See the sensitivity table: the drop is "
        "close to the 2.0-point line if the true 2025 rate is at the low end of its error bar.")
    add(f"- The registered headroom counts any failing row whose true name is among the top-5 "
        "candidates. Here that is nearly all missing-suffix rows: the right official name is on "
        "the candidate list but scores below the acceptance cutoff (e.g. `W 46` vs `W 46 ST` "
        "scores 72.7 against a cutoff of 85). Typos, the case a name reranker is built for, add only "
        f"{float(ab.loc['only:typo','pct_headroom_name']):.2f} points of name-choice headroom.")
    add(f"- A reranker that sees only the raw string and one candidate cannot choose between "
        "`SMITH ST` and `SMITH AVE` when both exist; only the geometry (which one meets the "
        f"cross street) can. As a quick check, adding a suffix only when exactly one fits "
        f"(a counterfactual run only inside this test, not a pipeline change) recovers "
        f"{cf_gain:.2f} of the {ms:.2f} points; the rest need a geometry-aware rule or a model "
        "that also sees the cross street.")
    add("- This is the mechanical result of the registered rule. The reading above is the "
        "evaluator's: the rule's headroom is an upper bound, and its two numbers are driven by one "
        "kind of string error that the table shows a rule can partly fix.\n")

    # ---- measured rates
    add("## 2a. How messy are the real invalid rows?\n")
    sl = meta["slices"]
    add(f"Invalid on+cross rows are compared with the matching held-out split: `dev` (2025, "
        f"{audit.n(sl['dev']['dev_rows'])} rows) against invalid rows of {sl['dev']['invalid_years']} "
        f"({audit.n(sl['dev']['invalid_rows'])} rows); `era_dev` (2012-2016, "
        f"{audit.n(sl['era_dev']['dev_rows'])} rows) against invalid rows of "
        f"{sl['era_dev']['invalid_years']} ({audit.n(sl['era_dev']['invalid_rows'])} rows). "
        "Neither slice was thin, so nothing was pooled. The 2025 slice is small, so its rates are "
        "noisy. Shares are of non-placeholder strings (a placeholder is blank or text such as "
        "`null`).\n")
    lab = {**FEATURE_LABEL, "exact": "exact official name (not injected)",
           "unmatched": "unmatched (not injected)", "placeholder": "placeholder text (not injected)"}
    for sp_ in ("dev", "era_dev"):
        rows = []
        for f in lab:
            row = {"feature": lab[f]}
            for fld in ("on", "cross"):
                for g, nm in (("dev", "held-out"), ("invalid", "invalid")):
                    x = rates[(rates["split"] == sp_) & (rates["field"] == fld)
                              & (rates["feature"] == f) & (rates["group"] == g)].iloc[0]
                    row[f"{fld} {nm}"] = f"{_rate(x['rate'])} ({audit.n(int(x['k']))}/{audit.n(int(x['n']))})"
            rows.append(row)
        add(f"**{sp_}** (held-out strings vs. invalid strings; count / denominator)\n")
        add(audit.md_table(pd.DataFrame(rows)) + "\n")
    add("Typo edit operations in the invalid rows (strings the fuzzy step accepted; official name to "
        "raw string, so `insert` means an extra letter):\n")
    e = edit.copy()
    t = pd.DataFrame({
        "split": e["split"].unique(),
        **{k: [_rate(float(e[(e.split == s) & (e.key == k)]["value"].iloc[0]), 1)
               for s in e["split"].unique()] for k in ("1", "2", "3+", *stress.OPS)},
        "typo strings": [audit.n(int(e[e.split == s]["n_typos"].iloc[0])) for s in e["split"].unique()]})
    t = t.rename(columns={"1": "1 edit", "2": "2 edits", "3+": "3+ edits"})
    add(audit.md_table(t) + "\n")
    yes = int((hl["typo"] == "yes").sum())
    add(f"**Bias note.** The typo rate counts only strings the fuzzy step accepted, so it undercounts. "
        f"A second estimate: {len(hl)} seeded `no_candidate` invalid strings (of "
        f"{audit.n(int(hl['n_unmatched_population'].iloc[0]))} such strings, all years) were labeled by "
        f"hand. {yes} of {len(hl)} are misspellings or spacing slips of a real street name "
        "(for example `aveune`, `sttreet`, `avunue`, `67avenue`, `express way`, `reverand`, "
        "`degan`, `est 42 street`). The other "
        f"{len(hl) - yes} are ramps and exits, highway and route names missing from the street file, "
        "house-number addresses, place names and text such as `dead end`. Adding that share of the "
        "unmatched strings to the measured typo rate raises it by about 1.3 points for 2025 and about "
        "0.06 points for 2012-2016. The stress test uses the measured, lower rate; the `2x` level "
        "covers the gap for 2025.\n")

    prof = pd.read_csv(d / "missing_suffix_profile.csv").set_index("split")
    add("What the real missing-suffix strings look like (invalid rows, both streets):\n")
    add(audit.md_table(pd.DataFrame({
        "split (invalid slice)": prof.index,
        "missing-suffix strings": [audit.n(int(v)) for v in prof["n_missing_suffix"]],
        "bare numbers (`13`)": [audit.n(int(v)) for v in prof["n_bare_number"]],
        "exactly one suffix fits": [audit.n(int(v)) for v in prof["n_unique_completion"]],
        "several suffixes fit (`SMITH` = ST or AVE)": [audit.n(int(v)) for v in
                                                     prof["n_several_completions"]]})) + "\n")

    # ---- match check
    add("## 2c. Did the corruption reproduce the invalid rows?\n")
    add("Each feature of the corrupted dev / era_dev strings is compared with the invalid-row rate "
        "above, using the same measurement code. Pass = within the larger of 0.5 points and 2 "
        "standard errors. `exempt` = the invalid rate is not above the held-out rate, so the rule "
        "applies nothing.\n")
    m = chk[chk["level"] == "measured"]
    bad = m[~m["pass"]]
    ex_far = m[m["exempt"] & ((m["corrupted_rate"] - m["invalid_rate"]).abs() * 100 > m["tol_points"])]
    add(f"Result at `measured`: {int(m['pass'].sum())} of {len(m)} feature checks passed "
        f"({int(m['exempt'].sum())} of them exempt)"
        + ("; **FAILED: " + ", ".join(f"{r.split}/{r.field}/{r.feature}" for r in bad.itertuples())
           + "**" if len(bad) else "; none failed")
        + (". Exempt features more than the tolerance away from the invalid rate: "
           + ", ".join(f"{r.split}/{r.field}/{r.feature}" for r in ex_far.itertuples())
           if len(ex_far) else ". No exempt feature is more than the tolerance away from the invalid rate.")
        + "\n")
    t2 = pd.DataFrame({
        "split": m["split"], "street": m["field"], "feature": m["feature"].map(FEATURE_LABEL),
        "held-out": m["dev_rate"].map(_rate), "invalid": m["invalid_rate"].map(_rate),
        "corrupted": m["corrupted_rate"].map(_rate),
        "gap (points)": m["diff_points"].map(lambda v: f"{v:+.2f}"),
        "tolerance (points)": m["tol_points"].map(lambda v: f"{v:.2f}"),
        "result": ["exempt" if x else "pass" if y else "FAIL"
                   for x, y in zip(m["exempt"], m["pass"], strict=True)]})
    add(audit.md_table(t2) + "\n")
    m2 = chk[chk["level"] == "2x"]
    add(f"At `2x` (target = held-out rate + twice the gap), {int(m2['pass'].sum())} of {len(m2)} checks "
        "match their target (reported only).\n")
    cs = changed.pivot_table(index="level", columns="field", values="n_strings_changed")
    add("Strings changed (of 63,398 rows per field): "
        + "; ".join(f"{lv}: on {audit.n(int(cs.loc[lv, 'on']))}, cross {audit.n(int(cs.loc[lv, 'cross']))}"
                    for lv in ("measured", "2x")) + ". Most are case and suffix-style changes, which "
        "name cleanup removes.\n")

    # ---- results
    add("## Results: placement under corruption (borough hidden)\n")
    add("Placed = resolved AND within 200 m of the official point, as a share of all rows. Oracle "
        "headroom = rows not placed whose true official name is in the top-5 candidates of both "
        "streets (registered definition); the name-choice column also requires the baseline's "
        "chosen name to be wrong for at least one street.\n")
    rows = []
    for lv in stress.LEVELS:
        r = p.loc[lv]
        rows.append({"level": LEVEL_LABEL[lv], "rows": audit.n(int(r["n"])),
                     "placed (200 m)": _pct(r["pct_placed"]),
                     "drop vs clean (points)": f"{clean_pl - r['pct_placed']:.2f}",
                     "oracle headroom": _pct(r["pct_headroom_literal"]),
                     "headroom, name choice": _pct(r["pct_headroom_name"])})
    add("Dev and era_dev pooled:\n")
    add(audit.md_table(pd.DataFrame(rows)) + "\n")
    a = plc[plc["truth_borough"] == "ALL"]
    rows = []
    for sp_ in ("dev", "era_dev"):
        for lv in stress.LEVELS:
            r = a[(a.split == sp_) & (a.level == lv)].iloc[0]
            c0 = a[(a.split == sp_) & (a.level == "clean")].iloc[0]
            rows.append({"split": sp_, "level": lv, "rows": audit.n(int(r["n"])),
                         "resolved": _pct(r["pct_resolved"]),
                         "ambiguous": _pct(100 * r["n_ambiguous"] / r["n"]),
                         "within 50 m": _pct(r["pct_within_50m_of_all"]),
                         "within 200 m (placed)": _pct(r["pct_placed"]),
                         "drop (points)": f"{c0['pct_placed'] - r['pct_placed']:.2f}",
                         "median error (m)": f"{r['median_err_m']:.1f}",
                         "oracle headroom": _pct(r["pct_headroom_literal"]),
                         "headroom, name choice": _pct(r["pct_headroom_name"])})
    add("Per split (rates of all rows):\n")
    add(audit.md_table(pd.DataFrame(rows)) + "\n")
    add("Per true borough (the borough of the street nearest the official point), placed within "
        "200 m and 50 m, median error among resolved rows, and oracle headroom:\n")
    rows = []
    for sp_ in ("dev", "era_dev"):
        for b in (*ev.BOROUGH_NAMES, ev.OTHER_BOROUGH):
            sub = plc[(plc.split == sp_) & (plc.truth_borough == b)]
            if sub.empty:
                continue
            g = sub.set_index("level")
            rows.append({
                "split": sp_, "borough": b, "rows": audit.n(int(g.loc["clean", "n"])),
                "200 m clean / measured / 2x": " / ".join(
                    _pct(g.loc[lv, "pct_placed"], 1) for lv in stress.LEVELS),
                "50 m clean / measured / 2x": " / ".join(
                    _pct(g.loc[lv, "pct_within_50m_of_all"], 1) for lv in stress.LEVELS),
                "median error m (clean / measured)": f"{g.loc['clean','median_err_m']:.1f} / "
                                                     f"{g.loc['measured','median_err_m']:.1f}",
                "headroom measured / 2x": f"{_pct(g.loc['measured','pct_headroom_literal'],1)} / "
                                          f"{_pct(g.loc['2x','pct_headroom_literal'],1)}"})
    add(audit.md_table(pd.DataFrame(rows)) + "\n")

    add("## Failure categories (counts, all boroughs)\n")
    add("Categories come from `evaluate.categorize` (one per failing row; `ambiguous_intersection` "
        "is an abstention, not a wrong point).\n")
    c = cats[cats["truth_borough"] == "ALL"]
    piv = c.pivot_table(index="category", columns=["split", "level"], values="n", aggfunc="sum")
    piv = piv.reindex(["ok", *ev.CATEGORIES, "not_attempted"]).fillna(0).astype(int)
    piv = piv[[(s_, lv) for s_ in ("dev", "era_dev") for lv in stress.LEVELS]]
    piv.columns = [f"{s_} {lv}" for s_, lv in piv.columns]
    add(audit.md_table(piv.map(audit.n).reset_index()) + "\n")
    add("Five examples per category at `measured` (seed "
        f"{config.STRESS_SEED}), borough hidden:\n")
    for (s_, cat), g in ex.groupby(["split", "category"], sort=True):
        add(f"**{s_} / {cat}**\n")
        e2 = g.drop(columns=["split", "category"]).copy()
        e2["err_m"] = e2["err_m"].map(lambda v: "n/a" if pd.isna(v) else f"{v:.0f}")
        add(audit.md_table(ev._esc(e2)) + "\n")

    # ---- attribution
    add("## What drives the drop (ablation, level measured)\n")
    add("Added after the decision rule was registered; it explains the result and does not enter "
        "the rule. Each row corrupts ONE feature toward its invalid-row rate and leaves the rest "
        "clean.\n")
    rows = []
    for lv in abl["level"]:
        r = ab.loc[lv]
        rows.append({"corrupted": lv.replace("only:", "only ") if lv != "clean" else "nothing (clean)",
                     "placed (200 m)": _pct(r["pct_placed"]),
                     "drop (points)": f"{clean_pl - r['pct_placed']:.2f}",
                     "oracle headroom": _pct(r["pct_headroom_literal"]),
                     "headroom, name choice": _pct(r["pct_headroom_name"])})
    add(audit.md_table(pd.DataFrame(rows)) + "\n")
    add("Why rows that are not placed fail, at `measured` and `2x` (cause = what is wrong with the "
        "row's two strings; `clean strings` means both are official names, so the failure is "
        "ambiguity or geometry):\n")
    cz = causes[causes["level"].isin(["clean", "measured", "2x"])]
    pv = cz.pivot_table(index="cause", columns=["level"], values=["n_not_placed", "n_headroom_literal"],
                        aggfunc="sum").fillna(0).astype(int)
    out_rows = []
    for cause in pv.index:
        row = {"cause": cause}
        for lv in stress.LEVELS:
            row[f"{lv}: not placed (of which headroom)"] = (
                f"{audit.n(int(pv.loc[cause, ('n_not_placed', lv)]))} "
                f"({audit.n(int(pv.loc[cause, ('n_headroom_literal', lv)]))})")
        out_rows.append(row)
    add(audit.md_table(pd.DataFrame(out_rows)) + "\n")
    c3 = cf.set_index("level")
    add("Counterfactual (evaluation only, not a pipeline change): at `measured`, append a short "
        "suffix to a missing-suffix string when exactly one suffix gives an official name.\n")
    add(audit.md_table(pd.DataFrame({
        "run": ["clean", "measured", "measured + unique suffix completion"],
        "placed (200 m)": [_pct(c3.loc[k, "pct_placed"]) for k in
                           ("clean", "measured", "measured+suffix_completion")],
        "oracle headroom": [_pct(c3.loc[k, "pct_headroom_literal"]) for k in
                            ("clean", "measured", "measured+suffix_completion")]})) + "\n")

    # ---- sensitivity
    add("## How sure is the 2025 missing-suffix rate?\n")
    dv = rates[(rates["split"] == "dev") & (rates["group"] == "invalid")
               & (rates["feature"] == "missing_suffix")].set_index("field")
    ks = {f: (int(dv.loc[f, "k"]), int(dv.loc[f, "n"])) for f in ("on", "cross")}
    lo = sum(wilson(*ks[f])[0] * ks[f][1] for f in ks)
    hi = sum(wilson(*ks[f])[1] * ks[f][1] for f in ks)
    pt = sum(ks[f][0] for f in ks)
    scale_lo, scale_hi = lo / pt, hi / pt
    rows = [{"field": f, "strings": f"{ks[f][0]} of {audit.n(ks[f][1])}",
             "rate": _rate(ks[f][0] / ks[f][1]),
             "95% interval (Wilson)": f"{_rate(wilson(*ks[f])[0])} to {_rate(wilson(*ks[f])[1])}"}
            for f in ks]
    add(audit.md_table(pd.DataFrame(rows)) + "\n")
    base_other = drop_total - ms
    add(f"The missing-suffix part of the drop ({ms:.2f} points) scales about linearly with the rate. "
        f"At the ends of the intervals the total drop would be roughly "
        f"{base_other + ms * scale_lo:.1f} to {base_other + ms * scale_hi:.1f} points, against the "
        f"{config.STRESS_DROP_POINTS:.1f}-point line. The mechanical decision uses the point estimate "
        "and is reported as such; the interval says the 2025 evidence is thin, not that the rule "
        "was misapplied.\n")

    # ---- reproducibility
    add("## Reproducibility and safety checks\n")
    tabs = sorted(p_.name for p_ in rep.glob("*.csv")) if rep.exists() else []
    same = bool(tabs) and all((d / n).exists() and (d / n).read_bytes() == (rep / n).read_bytes()
                              for n in tabs)
    add(f"- Two runs with the same seed (`{d.name}/` and `{rep.name}/`): "
        + (f"all {len(tabs)} run tables are byte-identical." if same else
           "NOT IDENTICAL or second run missing.") if rep.exists() else
        "- Second run missing.")
    fr = config.INTERIM_DIR / "eval" / "final_run.json"
    sha = hashlib.sha1(fr.read_bytes()).hexdigest() if fr.exists() else "missing"
    add(f"- `data/interim/eval/final_run.json` sha1 {sha}; recorded before step 2: "
        f"{FINAL_RUN_SHA_BEFORE}: {'unchanged' if sha == FINAL_RUN_SHA_BEFORE else 'CHANGED'}.")
    add("- `stress` (every stage) calls `evaluate.check_tuning_splits` first and raises for `test` "
        "and `era_test`; `tests/test_stress.py` checks this.")
    if v1.exists() and (v1 / "pooled.csv").exists():
        pv1 = pd.read_csv(v1 / "pooled.csv").set_index("level")
        dv1 = pd.read_csv(v1 / "decision.csv").iloc[0]
        add("\n## Amendment: first corrupter run and what changed\n")
        add("The first run used the corrupter as registered: a nickname was any LION alternate-only "
            "name of the true street in the true borough. That is wrong where the alternate covers "
            "only part of a street: the crash is on a stretch that does not carry the alternate, "
            "and the baseline then finds no intersection. 3 to 4 points of the first run's drop "
            "were this artifact. The corrupter now takes alternates only from segments within "
            f"{config.ALIAS_SNAP_M:.0f} m of the true point (valid where the crash happened). The "
            "change was made after seeing results, so both are shown. The decision did not change.\n")
        add(audit.md_table(pd.DataFrame({
            "run": ["first (registered corrupter)", "current"],
            "placed, measured": [_pct(pv1.loc["measured", "pct_placed"]), _pct(p.loc["measured", "pct_placed"])],
            "drop (points)": [f"{dv1['drop_points']:.2f}", f"{dec['drop_points']:.2f}"],
            "oracle headroom": [_pct(pv1.loc["measured", "pct_headroom_literal"]),
                                _pct(p.loc["measured", "pct_headroom_literal"])],
            "decision": [dv1["decision"], dec["decision"]]})) + "\n")
        add("First-run tables: `data/interim/phase3/stress_v1_borough_alts/`.\n")

    add("## Limitations\n")
    for s_ in (
        ev.GROUND_TRUTH_CAVEAT,
        "Only corruptions the baseline can in principle fix are injected. Unmatched strings (ramps, "
        "route names missing from the street file, addresses), placeholders such as `null` "
        "(9.5% of 2025 invalid cross-streets) and wrong cross streets are not injected, so the "
        "drop understates what real invalid rows cost, while the headroom applies only to the part "
        "tested.",
        "Features are drawn independently, so combinations (a lowercase typo with a missing suffix) "
        "occur at the product of their rates, not at their real joint rate.",
        "The 0.5-point match tolerance is looser than the rate itself for features under 1% (all of "
        "era_dev): for example punctuation in era_dev is 0.21% corrupted against 0.09% invalid "
        "and still passes. The nickname names come from LION spellings, which sometimes carry "
        "periods and apostrophes, so that feature also moves the punctuation rate slightly.",
        "The 2025 invalid slice has 602 rows; its rates, and so the dev-split corruption, are noisy. "
        "The era_dev slice is large but its messiness is low.",
        "Oracle headroom is an upper bound for a reranker: it counts rows whose top-5 list holds the "
        "true name even when only geometry can pick it. Candidate names that are LION alternates are "
        "compared with CSCL names, so nickname rows can be undercounted.",
        "Corruptions are applied to rows the baseline already resolves in the clean run, so the "
        "clean rows that fail anyway (about 1.3%) stay in every level.",
        "A typo is kept only if the baseline's own fuzzy step accepts it, matching how the typo rate "
        "was measured; misspellings the fuzzy step rejects are covered by the hand-label estimate "
        "and the 2x level, not injected.",
    ):
        add(f"- {s_}")
    add("")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n")
    return out
