"""Phase 3 stress test: how much does a messier street string cost the rule-based baseline?

Stages (all on dev and era_dev only; `evaluate.check_tuning_splits` refuses test splits):
  measure  2a: measure how messy real invalid on+cross strings are, per street field, next to the
           dev / era_dev strings. No geocoding. Writes rates.csv and friends.
  run      2c: corrupt dev strings TOWARD the measured invalid-row rates (never on top of them),
           check the corrupted rates match, geocode clean / measured / 2x, report placement and
           oracle headroom. Reads rates.csv, so the numbers match what the decision rule
           (docs/phase3_decision_rule.md) registered.
  report   render reports/stress_test.md from the tables (no recomputation).

Match classes of one raw street string (a partition, computed with the same vocabulary the
baseline uses): exact (cleaned string is an official name), nickname (cleaned string needs a
curated alias or is a LION alternate-only name), missing_suffix (not exact, but adding a short
suffix gives an official name), typo (not exact, fuzzy-accepted), unmatched (none of these).
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from crash_geocoder import audit, config, resolve
from crash_geocoder import candidates as cand
from crash_geocoder import evaluate as ev
from crash_geocoder.normalize import load_aliases, normalize

log = logging.getLogger(__name__)

STRESS_DIR = config.INTERIM_DIR / "phase3" / "stress"
REPORT_PATH = config.REPORTS_DIR / "stress_test.md"
DECISION_RULE_PATH = config.REPO_ROOT / "docs" / "phase3_decision_rule.md"

LEVELS = ("clean", "measured", "2x")
LEVEL_MULT = {"clean": 0.0, "measured": 1.0, "2x": 2.0}
FIELDS = ev.FIELDS  # (("on", "on_street_name"), ("cross", "cross_street_name"))
# Binary or share features that get corrupted. `long` is the long-suffix share among strings with
# a recognized suffix (categorical: moved in either direction). The three classes are disjoint.
FEATURES = ("lowercase", "whitespace", "punct", "long", "nickname", "missing_suffix", "typo")
BINARY = ("lowercase", "whitespace", "punct")
CLASS_FEATURES = ("nickname", "missing_suffix", "typo")  # applied in this order, on disjoint rows
INFO_FEATURES = ("exact", "unmatched", "placeholder")  # measured, never injected
INVALID_YEARS = {"dev": (config.DEV_YEAR, config.DEV_YEAR), "era_dev": tuple(config.ERA_YEARS)}
OPS = ("insert", "delete", "substitute", "transpose")
CHECK_TOL_POINTS = 0.5
CHECK_TOL_SE = 2.0
HANDLABEL_N = 100
TYPO_MAX_ROUNDS = 8
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---------------------------------------------------------------- edit operations
def osa_ops(official: str, raw: str) -> dict[str, int]:
    """Counts of insert / delete / substitute / transpose that turn `official` into `raw`.

    Optimal string alignment (Levenshtein plus adjacent transposition). `insert` means the raw
    string has an extra character, `delete` that it lacks one. Deterministic back-trace.
    """
    a, b = official, raw
    n, m = len(a), len(b)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    ops = dict.fromkeys(OPS, 0)
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and a[i - 1] == b[j - 1] and d[i][j] == d[i - 1][j - 1]:
            i, j = i - 1, j - 1
        elif (i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]
              and d[i][j] == d[i - 2][j - 2] + 1):
            ops["transpose"] += 1
            i, j = i - 2, j - 2
        elif i > 0 and j > 0 and d[i][j] == d[i - 1][j - 1] + 1:
            ops["substitute"] += 1
            i, j = i - 1, j - 1
        elif i > 0 and d[i][j] == d[i - 1][j] + 1:
            ops["delete"] += 1
            i -= 1
        else:
            ops["insert"] += 1
            j -= 1
    return ops


# ---------------------------------------------------------------- classification
def _vocab_maps(vocab: pd.DataFrame) -> tuple[set[str], dict[str, str]]:
    return set(vocab["name"]), dict(zip(vocab["name"], vocab["name_source"], strict=True))


def classify(strings, vocab: pd.DataFrame) -> pd.DataFrame:
    """One row per input string: cls, best (official canonical name it resolves to) and ops.

    cls is one of exact, nickname, missing_suffix, typo, unmatched, placeholder. For typos the
    four edit-op counts and n_edits (their sum) are filled, official -> raw.
    """
    strings = pd.Series(list(strings), dtype=object)
    ph = strings.map(ev.is_placeholder)
    real = [s for s in dict.fromkeys(strings[~ph]) if isinstance(s, str)]
    names, src = _vocab_maps(vocab)
    matches = cand.match_strings(real, vocab, fuzzy=True) if real else {}
    info: dict[str, tuple] = {}
    for u in real:
        m = matches[u]
        canon = m.canonical
        plain = normalize(u)
        if m.exact:
            nick = canon != plain or src.get(canon) == "lion_alt"
            info[u] = ("nickname" if nick else "exact", canon, None)
        elif canon and any(f"{canon} {suf}" in names for suf in ev.SHORT_SUFFIXES):
            info[u] = ("missing_suffix", canon, None)
        else:
            acc = cand.accept(m, cand.CITY)
            if acc:
                info[u] = ("typo", acc[0].name, osa_ops(acc[0].name, canon))
            else:
                info[u] = ("unmatched", "", None)
    cls, best = [], []
    rows = {o: [] for o in OPS}
    for s, p in zip(strings, ph, strict=True):
        if p or s not in info:
            cls.append("placeholder")
            best.append("")
            for o in OPS:
                rows[o].append(0)
            continue
        c, b, ops = info[s]
        cls.append(c)
        best.append(b)
        for o in OPS:
            rows[o].append(ops[o] if ops else 0)
    out = pd.DataFrame({"cls": cls, "best": best, **rows})
    out["n_edits"] = out[list(OPS)].sum(axis=1)
    return out


# ---------------------------------------------------------------- measurement (2a)
def check_splits(split_names) -> list[str]:
    """Same guard as evaluate: dev and era_dev only; test and era_test raise ValueError."""
    return ev.check_tuning_splits(split_names)


def load_invalid(con) -> pd.DataFrame:
    """Real invalid on+cross rows with their crash year. Strings only; no truth exists."""
    return con.execute(f"""
        SELECT collision_id, year(crash_date) AS yr, COALESCE(TRIM(borough), '') AS borough,
               on_street_name, cross_street_name
        FROM crashes
        WHERE {audit.status_sql()} <> 'valid' AND {audit.presence_sql()} = 'on+cross'
        ORDER BY collision_id""").df()


def invalid_slice(inv: pd.DataFrame, split: str, thin_min: int = 300) -> tuple[pd.DataFrame, str]:
    """Invalid rows of the split's year range; pooled over all years if thinner than thin_min."""
    lo, hi = INVALID_YEARS[split]
    sl = inv[inv["yr"].between(lo, hi)]
    if len(sl) >= thin_min:
        return sl, f"{lo}-{hi}" if lo != hi else str(lo)
    return inv, "all years (slice too thin)"


def with_classes(df: pd.DataFrame, vocab: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Add on_class / cross_class to a frame of strings; return it with the typo edit records."""
    df = df.copy()
    typo_ops: list[pd.DataFrame] = []
    for f, col in FIELDS:
        c = classify(df[col].fillna("").astype(str), vocab)
        df[f"{f}_class"] = c["cls"].to_numpy()
        typo_ops.append(c[c["cls"] == "typo"][[*OPS, "n_edits"]])
    return df, {"typo_ops": pd.concat(typo_ops, ignore_index=True)}


def feature_rows(split: str, group: str, feats: dict) -> list[dict]:
    """Long-form rows (split, group, field, feature, n, k, rate) from string_features output."""
    rows = []
    for f, _ in FIELDS:
        n, rec = feats[f"{f}_n"], feats[f"{f}_n_recognized"]
        spec = [("lowercase", "pct_lowercase", n), ("whitespace", "pct_whitespace", n),
                ("punct", "pct_punct", n), ("long", "pct_long", rec),
                *[(c, f"pct_{c}", n) for c in (*CLASS_FEATURES, "exact", "unmatched")]]
        for name, key, den in spec:
            rate = feats[f"{f}_{key}"] / 100.0
            rows.append({"split": split, "group": group, "field": f, "feature": name,
                         "n": int(den), "k": int(round(rate * den)) if den else 0, "rate": rate})
        rows.append({"split": split, "group": group, "field": f, "feature": "placeholder",
                     "n": int(feats["n"]), "k": int(round(feats[f"{f}_pct_placeholder"]
                                                         * feats["n"] / 100)),
                     "rate": feats[f"{f}_pct_placeholder"] / 100.0})
    return rows


def edit_model_rows(split: str, ops: pd.DataFrame, pooled_ops: pd.DataFrame, thin_min: int = 30
                    ) -> list[dict]:
    """Edit-op distribution (long form). Pools both invalid slices if this slice is thin."""
    pooled = len(ops) < thin_min
    use = pooled_ops if pooled else ops
    n = len(use)
    rows = []
    for k, lab in ((1, "1"), (2, "2"), (3, "3+")):
        c = (use["n_edits"] == k) if k < 3 else (use["n_edits"] >= 3)
        rows.append({"split": split, "kind": "n_edits", "key": lab, "value": float(c.mean())
                     if n else float("nan"), "n_typos": n, "pooled": pooled})
    tot = float(use[list(OPS)].to_numpy().sum())
    for o in OPS:
        rows.append({"split": split, "kind": "op", "key": o,
                     "value": float(use[o].sum()) / tot if tot else float("nan"),
                     "n_typos": n, "pooled": pooled})
    return rows


def punct_rows(inv: pd.DataFrame) -> pd.DataFrame:
    """Punctuation characters in invalid strings (share of punctuation characters)."""
    cnt: dict[str, int] = {}
    for col in ("on_street_name", "cross_street_name"):
        for s in inv[col].dropna().astype(str):
            if ev.is_placeholder(s):
                continue
            for ch in ev.punct_chars(s):
                cnt[ch] = cnt.get(ch, 0) + 1
    tot = sum(cnt.values())
    return pd.DataFrame(sorted(((c, k, k / tot) for c, k in cnt.items()),
                               key=lambda r: (-r[1], r[0])), columns=["char", "n", "share"])


def case_rows(split: str, group: str, feats: dict) -> list[dict]:
    rows = []
    for f, _ in FIELDS:
        for c in ("lower", "title", "other"):
            rows.append({"split": split, "group": group, "field": f, "style": c,
                         "share_of_lowercase_strings": feats[f"{f}_case_{c}"] / 100.0})
    return rows


def handlabel_sample(inv: pd.DataFrame, vocab: pd.DataFrame, n: int = HANDLABEL_N,
                     seed: int = config.STRESS_SEED) -> pd.DataFrame:
    """Seeded sample of invalid strings the baseline cannot match (no_candidate), borough hidden."""
    parts = []
    for f, col in FIELDS:
        c = classify(inv[col].fillna("").astype(str), vocab)
        parts.append(pd.DataFrame({"collision_id": inv["collision_id"].to_numpy(), "field": f,
                                   "raw": inv[col].to_numpy(), "cls": c["cls"].to_numpy()}))
    allf = pd.concat(parts, ignore_index=True)
    un = allf[allf["cls"] == "unmatched"].sort_values(["collision_id", "field"])
    samp = un.sample(n=min(n, len(un)), random_state=seed).sort_values(["collision_id", "field"])
    return samp.reset_index(drop=True).assign(n_unmatched_population=len(un))


def missing_suffix_profile(slices: dict[str, pd.DataFrame], vocab: pd.DataFrame) -> pd.DataFrame:
    """What the invalid-row missing-suffix strings look like: bare numbers (`13`), strings with
    exactly one fitting short suffix, and strings with several (`SMITH` fits ST and AVE)."""
    names, _ = _vocab_maps(vocab)
    rows = []
    for split, inv in slices.items():
        n = bare = uniq = several = 0
        for _, col in FIELDS:
            c = classify(inv[col].fillna("").astype(str), vocab)
            for raw, k in zip(inv[col].fillna("").astype(str), c["cls"], strict=True):
                if k != "missing_suffix":
                    continue
                base = normalize(raw)
                fits = [x for x in ev.SHORT_SUFFIXES if f"{base} {x}" in names]
                n += 1
                bare += bool(re.fullmatch(r"([NSEW] )?\d+", base))
                uniq += len(fits) == 1
                several += len(fits) > 1
        rows.append({"split": split, "n_missing_suffix": n, "n_bare_number": bare,
                     "n_unique_completion": uniq, "n_several_completions": several})
    return pd.DataFrame(rows)


def measure(split_names=config.TUNING_SPLITS, out: Path = STRESS_DIR) -> Path:
    """Stage 2a. Writes rates.csv, edit_model.csv, punct_chars.csv, case_style.csv, meta.json."""
    names = check_splits(split_names)
    con, _cl, pop, _truth = ev._setup(names)
    vocab = cand.load_name_index()[0]
    inv = load_invalid(con)
    rate_rows, edit_rows, case_out, meta = [], [], [], {"slices": {}}
    inv_cls, inv_ops = {}, {}
    for split in names:
        sl, label = invalid_slice(inv, split)
        inv_cls[split], inv_ops[split] = with_classes(sl, vocab)
        meta["slices"][split] = {"invalid_years": label, "invalid_rows": len(sl)}
    pooled = pd.concat([inv_ops[s]["typo_ops"] for s in names], ignore_index=True)
    for split in names:
        dv = pop[pop["split"] == split]
        dv_c, _ = with_classes(dv, vocab)
        f_dev = ev.string_features(dv_c, f"{split} (dev strings)")
        f_inv = ev.string_features(inv_cls[split], f"invalid {meta['slices'][split]['invalid_years']}")
        rate_rows += feature_rows(split, "dev", f_dev) + feature_rows(split, "invalid", f_inv)
        case_out += case_rows(split, "dev", f_dev) + case_rows(split, "invalid", f_inv)
        edit_rows += edit_model_rows(split, inv_ops[split]["typo_ops"], pooled)
        meta["slices"][split]["dev_rows"] = len(dv)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rate_rows).to_csv(out / "rates.csv", index=False, float_format="%.6f")
    pd.DataFrame(edit_rows).to_csv(out / "edit_model.csv", index=False, float_format="%.6f")
    pd.DataFrame(case_out).to_csv(out / "case_style.csv", index=False, float_format="%.6f")
    punct_rows(inv).to_csv(out / "punct_chars.csv", index=False, float_format="%.6f")
    missing_suffix_profile({k: invalid_slice(inv, k)[0] for k in names}, vocab).to_csv(
        out / "missing_suffix_profile.csv", index=False)
    hl = handlabel_sample(inv, vocab)
    hl.to_csv(out / "handlabel_sample.csv", index=False)
    meta["seed"] = config.STRESS_SEED
    (out / "meta.json").write_text(json.dumps(meta, indent=2, sort_keys=True))
    log.info("stress measure done: %s", out)
    return out / "rates.csv"


# ---------------------------------------------------------------- the corrupter (2c)
def gap_rate(p_d: float, p_i: float, mult: float) -> float:
    """Extra rate to add: nothing when p_i <= p_d, else mult*(p_i - p_d) capped at 1 - p_d."""
    if not p_i > p_d or mult <= 0:
        return 0.0
    return float(min(1.0 - p_d, mult * (p_i - p_d)))


def _u(seed: int, *key: int, n: int) -> np.ndarray:
    """Uniform draws for one (seed, key) stream. Same key, same numbers, whatever else runs."""
    return np.random.default_rng(np.random.SeedSequence([seed, *key])).random(n)


FEATURE_ID = {f: i for i, f in enumerate((*FEATURES, "pick", "typo_pool", "typo_pick", "style"))}


@dataclass(frozen=True)
class FieldRates:
    """dev rate and invalid rate for each corruptible feature of one street field."""

    dev: dict
    inv: dict
    n_edits: tuple[float, float, float]            # P(1), P(2), P(3+ edits) in a typo
    ops: dict                                       # P(op) for insert / delete / substitute / transpose
    punct: tuple[tuple[str, float], ...]            # punctuation chars (without '&') and weights
    case: dict                                      # style -> share among lowercase strings


def _sel(u: np.ndarray, elig: np.ndarray, count: float) -> np.ndarray:
    """Rows chosen with probability count/|elig| (capped at 1) among eligible rows."""
    k = int(elig.sum())
    if k == 0 or count <= 0:
        return np.zeros(len(u), bool)
    return elig & (u < min(1.0, count / k))


def make_typo(raw: str, rng: np.random.Generator, n_edits: tuple, ops_p: dict) -> str | None:
    """One random misspelling of `raw` from the measured edit distribution. None if impossible.

    Edits touch letters of purely alphabetic words of 3+ letters (numbers and one-letter
    directions are never edited: the baseline keeps them exact by design).
    """
    chars = list(raw)
    ne = 1 + int(np.searchsorted(np.cumsum(n_edits), rng.random(), side="right"))
    ne = min(ne, 3)
    op_names = list(OPS)
    pr = np.array([ops_p[o] for o in op_names], float)
    pr = pr / pr.sum()
    for _ in range(ne):
        s = "".join(chars)
        pos = [m.start() + i for m in re.finditer(r"[A-Za-z]{3,}", s) for i in range(len(m.group()))]
        if not pos:
            return None
        op = op_names[min(int(np.searchsorted(np.cumsum(pr), rng.random(), side="right")),
                          len(op_names) - 1)]
        p = pos[int(rng.integers(len(pos)))]
        letter = LETTERS[int(rng.integers(26))]
        if op == "delete":
            del chars[p]
        elif op == "insert":
            chars.insert(p, letter if chars[p].isupper() else letter.lower())
        elif op == "substitute":
            new = letter if chars[p].isupper() else letter.lower()
            if new == chars[p]:
                new = LETTERS[(LETTERS.index(letter) + 1) % 26]
                new = new if chars[p].isupper() else new.lower()
            chars[p] = new
        else:  # transpose with the next letter, if it differs
            q = p if p + 1 < len(chars) and chars[p + 1].isalpha() and chars[p] != chars[p + 1] \
                else None
            if q is None:
                continue
            chars[q], chars[q + 1] = chars[q + 1], chars[q]
    out = "".join(chars)
    return out if out != raw else None


def typo_pool(raw: list[str], idx: np.ndarray, rates: FieldRates, vocab: pd.DataFrame,
              seed: int, key: tuple[int, ...], max_rounds: int = TYPO_MAX_ROUNDS) -> dict[int, str]:
    """For each row in `idx` a misspelling that the baseline classifies as a typo (retry until
    it does; rows with no valid draw after max_rounds are dropped). Independent of level."""
    todo = list(map(int, idx))
    done: dict[int, str] = {}
    for rnd in range(max_rounds):
        if not todo:
            break
        rng = np.random.default_rng(np.random.SeedSequence([seed, *key, FEATURE_ID["typo_pool"],
                                                            rnd]))
        trial = {i: make_typo(raw[i], rng, rates.n_edits, rates.ops) for i in todo}
        ok = {i: t for i, t in trial.items() if t is not None}
        if ok:
            cl = classify(list(ok.values()), vocab)["cls"].to_numpy()
            done.update({i: t for (i, t), c in zip(ok.items(), cl, strict=True) if c == "typo"})
        todo = [i for i in todo if i not in done]
    return done


def _swap_suffix(s: str, to: str) -> str:
    """Replace the last word by its long ('long') or short ('short') form (case preserved)."""
    toks = s.split()
    if len(toks) < 2:
        return s
    t = re.sub(r"[^A-Za-z0-9]", "", toks[-1])
    up = t.upper()
    src, dst = (ev._SHORT_OF_LONG, "short") if to == "short" else (ev._LONG_OF_SHORT, "long")
    if up not in src:
        return s
    new = src[up]
    if t.islower():
        new = new.lower()
    elif t.istitle():
        new = new.title()
    toks[-1] = toks[-1].replace(t, new, 1)
    return " ".join(toks)


def _apply_case(s: str, style: str) -> str:
    if style == "lower":
        return s.lower()
    if style == "title":
        return s.title()
    toks = s.split()
    return " ".join(t.title() if i == 0 else t.lower() for i, t in enumerate(toks)) or s


def corrupt_field(raw: pd.Series, cls: pd.DataFrame, alts: list[list[str]], rates: FieldRates,
                  vocab: pd.DataFrame, mult: float, seed: int, key: tuple[int, ...]
                  ) -> tuple[pd.Series, pd.DataFrame]:
    """Corrupt one street field toward the invalid-row rates. Returns (strings, flags).

    For each feature, only the gap between the dev rate and the invalid rate is applied
    (mult=2: twice the gap, capped at 1). If the invalid rate is not above the dev rate, the
    feature is left alone. Every feature draws from its own seeded stream, so features are
    independent and level `measured` is nested in level `2x`.
    """
    s = raw.fillna("").astype(str).tolist()
    n = len(s)
    nonph = np.array([not ev.is_placeholder(x) for x in s])
    N = int(nonph.sum())
    exact = (cls["cls"].to_numpy() == "exact") & nonph
    flags = pd.DataFrame(False, index=raw.index, columns=list(FEATURES))
    if mult <= 0 or N == 0:
        return pd.Series(s, index=raw.index), flags
    names, _ = _vocab_maps(vocab)
    taken = np.zeros(n, bool)
    fid = FEATURE_ID

    def gap(f):
        return gap_rate(rates.dev[f], rates.inv[f], mult)

    # --- classes: disjoint rows, each tried on rows not yet taken
    has_alt = np.array([bool(a) for a in alts])
    g = gap("nickname")
    sel = _sel(_u(seed, *key, fid["nickname"], n=n), exact & has_alt, g * N)
    pick = _u(seed, *key, fid["pick"], n=n)
    for i in np.flatnonzero(sel):
        s[i] = alts[i][min(int(pick[i] * len(alts[i])), len(alts[i]) - 1)]
    flags.loc[sel, "nickname"] = True
    taken |= sel

    g = gap("missing_suffix")
    stripped = [" ".join(x.split()[:-1]) if len(x.split()) >= 2 and ev.suffix_style(x) != "none"
                else "" for x in s]
    can = np.array([bool(t) and normalize(t) not in names and any(
        f"{normalize(t)} {suf}" in names for suf in ev.SHORT_SUFFIXES) for t in stripped])
    sel = _sel(_u(seed, *key, fid["missing_suffix"], n=n), exact & ~taken & can, g * N)
    for i in np.flatnonzero(sel):
        s[i] = stripped[i]
    flags.loc[sel, "missing_suffix"] = True
    taken |= sel

    g_max = max(gap_rate(rates.dev["typo"], rates.inv["typo"], 2.0), gap("typo"))
    if g_max > 0:
        elig_all = exact  # the pool ignores level; the selection below applies ~taken
        pool_p = min(1.0, 3.0 * g_max * N / max(1, int(elig_all.sum())))
        in_pool = elig_all & (_u(seed, *key, fid["typo_pool"], n=n) < pool_p)
        valid = typo_pool(raw.fillna("").astype(str).tolist(), np.flatnonzero(in_pool), rates,
                          vocab, seed, key)
        ok = np.zeros(n, bool)
        ok[list(valid)] = True
        sel = _sel(_u(seed, *key, fid["typo_pick"], n=n), ok & ~taken, gap("typo") * N)
        for i in np.flatnonzero(sel):
            s[i] = valid[int(i)]
        flags.loc[sel, "typo"] = True
        taken |= sel

    # --- suffix style: categorical long/short among recognized suffixes, either direction
    q_d, q_i = rates.dev["long"], rates.inv["long"]
    style = [ev.suffix_style(x) for x in s]
    is_l = np.array([t == "long" for t in style])
    is_s = np.array([t == "short" for t in style])
    rec = int((is_l | is_s).sum())
    if rec and q_i != q_d:
        q_c = float(is_l.sum()) / rec
        q_t = float(np.clip(q_d + mult * (q_i - q_d), 0.0, 1.0))
        u = _u(seed, *key, fid["long"], n=n)
        if q_t > q_c and (~is_l & is_s).any():
            sel = is_s & (u < (q_t - q_c) / (1.0 - q_c))
            for i in np.flatnonzero(sel):
                s[i] = _swap_suffix(s[i], "long")
            flags.loc[sel, "long"] = True
        elif q_t < q_c and is_l.any():
            sel = is_l & (u < (q_c - q_t) / q_c)
            for i in np.flatnonzero(sel):
                s[i] = _swap_suffix(s[i], "short")
            flags.loc[sel, "long"] = True

    # --- surface features, binary, probability gap/(1 - p_d) on strings lacking the feature
    def lacks_ws(x):
        return x == " ".join(x.split())

    g = gap("whitespace")
    lack = nonph & np.array([lacks_ws(x) for x in s])
    sel = lack & (_u(seed, *key, fid["whitespace"], n=n) < (g / (1 - rates.dev["whitespace"])
                                                            if g else 0.0))
    pos = _u(seed, *key, fid["whitespace"] + 100, n=n)
    for i in np.flatnonzero(sel):
        toks = s[i].split()
        v = pos[i]
        if len(toks) < 2 or v < 1 / 3:
            s[i] = " " + s[i]
        elif v < 2 / 3:
            s[i] = s[i] + " "
        else:
            k = min(int((v - 2 / 3) * 3 * (len(toks) - 1)), len(toks) - 2)
            s[i] = " ".join(toks[:k + 1]) + "  " + " ".join(toks[k + 1:])
    flags.loc[sel, "whitespace"] = True

    g = gap("punct")
    lack = nonph & np.array([not ev.punct_chars(x) for x in s])
    sel = lack & (_u(seed, *key, fid["punct"], n=n) < (g / (1 - rates.dev["punct"]) if g else 0.0))
    pu = _u(seed, *key, fid["punct"] + 100, n=n)
    pc = _u(seed, *key, fid["punct"] + 200, n=n)
    chars = [c for c, _ in rates.punct]
    w = np.cumsum([x for _, x in rates.punct]) if rates.punct else np.array([])
    for i in np.flatnonzero(sel):
        if not chars:
            break
        ch = chars[min(int(np.searchsorted(w, pu[i] * w[-1], side="right")), len(chars) - 1)]
        toks = s[i].split()
        k = min(int(pc[i] * len(toks)), len(toks) - 1) if toks else 0
        if toks:
            toks[k] += ch
            s[i] = " ".join(toks)
    flags.loc[sel, "punct"] = True

    g = gap("lowercase")
    lack = nonph & np.array([not re.search("[a-z]", x) for x in s])
    sel = lack & (_u(seed, *key, fid["lowercase"], n=n) < (g / (1 - rates.dev["lowercase"])
                                                           if g else 0.0))
    cu = _u(seed, *key, fid["lowercase"] + 100, n=n)
    cs = [(c, rates.case.get(c, 0.0)) for c in ("lower", "title", "other")]
    cw = np.cumsum([x for _, x in cs])
    for i in np.flatnonzero(sel):
        style_ = cs[min(int(np.searchsorted(cw, cu[i] * cw[-1], side="right")), 2)][0] \
            if cw[-1] > 0 else "lower"
        s[i] = _apply_case(s[i], style_)
    flags.loc[sel, "lowercase"] = True
    return pd.Series(s, index=raw.index), flags


# ---------------------------------------------------------------- rates plumbing
def load_rates(out: Path = STRESS_DIR) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    return (pd.read_csv(out / "rates.csv"), pd.read_csv(out / "edit_model.csv"),
            pd.read_csv(out / "punct_chars.csv"), pd.read_csv(out / "case_style.csv"))


def field_rates(rates: pd.DataFrame, edit: pd.DataFrame, punct: pd.DataFrame,
                case: pd.DataFrame, split: str, field: str) -> FieldRates:
    r = rates[(rates["split"] == split) & (rates["field"] == field)]

    def get(group):
        sub = r[r["group"] == group].set_index("feature")["rate"]
        return {f: float(sub[f]) for f in FEATURES}

    e = edit[edit["split"] == split]
    ne = e[e["kind"] == "n_edits"].set_index("key")["value"]
    op = e[e["kind"] == "op"].set_index("key")["value"]
    pu = punct[punct["char"].map(lambda c: len(str(c)) == 1 and str(c).isascii()
                                 and str(c).isprintable() and str(c) not in "& ")]
    c = case[(case["split"] == split) & (case["group"] == "invalid") & (case["field"] == field)]
    return FieldRates(
        dev=get("dev"), inv=get("invalid"),
        n_edits=(float(ne["1"]), float(ne["2"]), float(ne["3+"])),
        ops={o: float(op[o]) for o in OPS},
        punct=tuple(zip(pu["char"], pu["share"], strict=True)),
        case=dict(zip(c["style"], c["share_of_lowercase_strings"], strict=True)))


def target_rate(p_d: float, p_i: float, mult: float) -> float:
    """Rate the corrupted dev strings should have: p_d + gap (cap 1)."""
    return p_d + gap_rate(p_d, p_i, mult)


def near_segments(truth: pd.DataFrame, cl, ids=None) -> pd.DataFrame:
    """(collision_id, seg): CSCL segments within ALIAS_SNAP_M of each truth point.

    `seg` is the positional row of the centerline, the same index the name table uses.
    """
    import geopandas as gpd

    sub = truth if ids is None else truth[truth["collision_id"].isin(ids)]
    pts = gpd.GeoDataFrame({"collision_id": sub["collision_id"].to_numpy()},
                           geometry=gpd.points_from_xy(sub["truth_x"], sub["truth_y"]), crs=2263)
    pts["geometry"] = pts.buffer(config.ALIAS_SNAP_M / ev.FT_TO_M)
    j = gpd.sjoin(pts, cl[["geometry"]], how="inner", predicate="intersects")
    seg = cl.index.get_indexer(j["index_right"])
    return (pd.DataFrame({"collision_id": j["collision_id"].to_numpy(), "seg": seg.astype(np.int64)})
            .drop_duplicates().sort_values(["collision_id", "seg"]).reset_index(drop=True))


def alt_lookup(table: pd.DataFrame, vocab: pd.DataFrame, best: pd.DataFrame, near: pd.DataFrame
               ) -> dict[tuple[str, str], list[str]]:
    """(collision_id, canonical official name) -> real alternate spellings of that street HERE.

    `best` has columns collision_id and name (the street's official canonical name). An alternate
    is a LION alternate-only name that sits on a CSCL segment that (a) carries the street's name
    and (b) lies within ALIAS_SNAP_M of the true point, so the nickname is valid where the crash
    happened. Curated aliases whose target is the name are added (they apply citywide). Lists are
    sorted, so picking with a seeded uniform is deterministic.
    """
    alt_only = set(vocab.loc[vocab["name_source"] == "lion_alt", "name"])
    segs = near["seg"].unique()
    t = table[table["seg"].isin(segs)]
    own = best.merge(near, on="collision_id").merge(
        t[["name", "seg"]], on=["name", "seg"]).drop_duplicates()
    alts = t[(t["src"] == 2) & t["name"].isin(alt_only)][["seg", "name", "official"]].rename(
        columns={"name": "alt"})
    j = own.merge(alts, on="seg")
    j = j[j["name"] != j["alt"]]
    out: dict[tuple[str, str], set[str]] = {}
    for c, n, o in zip(j["collision_id"], j["name"], j["official"], strict=True):
        out.setdefault((c, n), set()).add(str(o))
    cur: dict[str, list[str]] = {}
    for a, tgt in load_aliases().items():
        cur.setdefault(tgt, []).append(a)
    for c, n in zip(best["collision_id"], best["name"], strict=True):
        if n in cur:
            out.setdefault((c, n), set()).update(cur[n])
    return {k: sorted(v) for k, v in out.items()}


# ---------------------------------------------------------------- the run (2c)
def corrupt_population(pop: pd.DataFrame, near: pd.DataFrame, table: pd.DataFrame,
                       vocab: pd.DataFrame, rates, split_idx: dict, mult: float,
                       seed: int = config.STRESS_SEED) -> pd.DataFrame:
    """Copy of `pop` with both street fields corrupted toward the invalid-row rates.

    `near` is `near_segments(truth, cl)`; nicknames come from alternates valid at the true point.
    """
    out = pop.copy()
    r_all, e_all, p_all, c_all = rates
    for split, sub in pop.groupby("split", sort=True):
        for fi, (f, col) in enumerate(FIELDS):
            fr = field_rates(r_all, e_all, p_all, c_all, split, f)
            cl = classify(sub[col].fillna("").astype(str), vocab)
            ids = sub["collision_id"].to_numpy()
            best = pd.DataFrame({"collision_id": ids, "name": cl["best"].to_numpy()})
            best = best[(cl["cls"] == "exact").to_numpy()]
            look = alt_lookup(table, vocab, best, near)
            alts = [look.get((c, b), []) if k == "exact" else []
                    for c, b, k in zip(ids, cl["best"], cl["cls"], strict=True)]
            new, _ = corrupt_field(sub[col].reset_index(drop=True), cl, alts, fr, vocab, mult,
                                   seed, (split_idx[split], fi))
            out.loc[sub.index, col] = new.to_numpy()
    return out


def corrupted_rates(pop_c: pd.DataFrame, vocab: pd.DataFrame) -> pd.DataFrame:
    """Long-form feature rates of corrupted strings (same measurement as 2a), per split."""
    rows = []
    for split, sub in pop_c.groupby("split", sort=True):
        df, _ = with_classes(sub, vocab)
        rows += feature_rows(split, "corrupted", ev.string_features(df, split))
    return pd.DataFrame(rows)


def _se(p1, n1, p2, n2) -> float:
    return float(np.sqrt(p1 * (1 - p1) / max(n1, 1) + p2 * (1 - p2) / max(n2, 1)))


def match_check(rates: pd.DataFrame, corrupted: pd.DataFrame, level: str) -> pd.DataFrame:
    """Corrupted dev rate vs the target (invalid rate at `measured`, p_d + 2 gap at `2x`).

    pass: |difference| <= max(0.5 points, 2 SE), SE of the difference of two proportions.
    exempt: the invalid rate is not above the dev rate, so the rule applies nothing (the
    corrupted rate equals the dev rate); shown, never counted as a failure.
    """
    rows = []
    mult = LEVEL_MULT[level]
    for (split, field, feat), g in rates[rates["feature"].isin(FEATURES)].groupby(
            ["split", "field", "feature"]):
        d = g[g["group"] == "dev"].iloc[0]
        i = g[g["group"] == "invalid"].iloc[0]
        c = corrupted[(corrupted["split"] == split) & (corrupted["field"] == field)
                      & (corrupted["feature"] == feat)].iloc[0]
        if feat == "long":  # categorical: moved either way toward the invalid distribution
            tgt = float(np.clip(d["rate"] + mult * (i["rate"] - d["rate"]), 0.0, 1.0))
        else:
            tgt = target_rate(d["rate"], i["rate"], mult)
        goal = i["rate"] if level == "measured" else tgt
        diff = c["rate"] - goal
        se = _se(goal, int(i["n"]), c["rate"], int(c["n"]))
        tol = max(CHECK_TOL_POINTS / 100.0, CHECK_TOL_SE * se)
        exempt = feat != "long" and not i["rate"] > d["rate"]
        rows.append({"level": level, "split": split, "field": field, "feature": feat,
                     "dev_rate": d["rate"], "invalid_rate": i["rate"], "goal": goal,
                     "corrupted_rate": c["rate"], "diff_points": 100 * diff,
                     "tol_points": 100 * tol, "exempt": exempt,
                     "pass": bool(abs(diff) <= tol) or exempt})
    return pd.DataFrame(rows).sort_values(["level", "split", "field", "feature"]).reset_index(
        drop=True)


def placed_mask(df: pd.DataFrame) -> pd.Series:
    """Placed = resolved and within 200 m of the truth."""
    return (df["status"] == "resolved") & (df["err_m"] <= max(ev.WITHIN_M))


def oracle_headroom(df: pd.DataFrame, true: dict[str, set[str]], vocab: pd.DataFrame
                    ) -> pd.DataFrame:
    """Per row: does a true street name sit among the top-k candidates of BOTH strings?

    headroom_literal: not placed, and both strings have a true name among their candidates
    (the registered rule). headroom_name: additionally the baseline's chosen name is wrong for at
    least one street, so a name choice could change the answer (reported, not decisive).
    """
    fail = ~placed_mask(df)
    ids = df.loc[fail, "collision_id"]
    sub = df[fail]
    strs = list(dict.fromkeys([*sub["on_street_name"].fillna("").astype(str),
                               *sub["cross_street_name"].fillna("").astype(str)]))
    matches = cand.match_strings(strs, vocab, fuzzy=True)

    def has_true(raw, tn):
        m = matches[str(raw) if not pd.isna(raw) else ""]
        return any(c.name in tn for c in m.scopes.get(cand.CITY, ()))

    lit = pd.Series(False, index=df.index)
    nam = pd.Series(False, index=df.index)
    for i, cid, on, cr, om, cm in zip(sub.index, ids, sub["on_street_name"], sub["cross_street_name"],
                                      sub["on_match"], sub["cross_match"], strict=True):
        tn = {normalize(x) for x in true.get(cid, set())}
        if tn and has_true(on, tn) and has_true(cr, tn):
            lit[i] = True
            nam[i] = not (om in tn and cm in tn)
    return pd.DataFrame({"headroom_literal": lit, "headroom_name": nam})


def summarize(cells: dict, truth, cl, vocab) -> dict[str, pd.DataFrame]:
    """placement / categories / headroom tables from {(split, level): (df, clusters)}."""
    place, cats, head = [], [], []
    frames = {}
    for (split, level), (df, _) in sorted(cells.items()):
        need = df.loc[df["status"].isin(ev.NO_CANDIDATE_STATUSES), "collision_id"]
        names = ev.true_names(truth, cl, need) if len(need) else {}
        df = df.assign(category=ev.categorize(df, names), placed=placed_mask(df))
        failed = df.loc[~df["placed"], "collision_id"]
        true = ev.true_names(truth, cl, failed) if len(failed) else {}
        h = oracle_headroom(df, true, vocab)
        df = pd.concat([df, h], axis=1)
        frames[(split, level)] = df
        for b, g in ev._borough_groups(df):
            res = g["status"] == "resolved"
            n = len(g)
            e = g.loc[res, "err_m"]
            place.append({
                "split": split, "level": level, "truth_borough": b, "n": n,
                "n_resolved": int(res.sum()), "pct_resolved": ev._p(int(res.sum()), n),
                "n_ambiguous": int((g["status"] == "ambiguous").sum()),
                "pct_within_50m_of_all": ev._p(int((e <= 50).sum()), n),
                "pct_within_200m_of_all": ev._p(int((e <= 200).sum()), n),
                "n_placed": int(g["placed"].sum()),
                "pct_placed": ev._p(int(g["placed"].sum()), n),
                "median_err_m": float(e.median()) if len(e) else float("nan"),
                "n_headroom_literal": int(g["headroom_literal"].sum()),
                "pct_headroom_literal": ev._p(int(g["headroom_literal"].sum()), n),
                "n_headroom_name": int(g["headroom_name"].sum()),
                "pct_headroom_name": ev._p(int(g["headroom_name"].sum()), n)})
            vc = g["category"].value_counts()
            for c in ("ok", *ev.CATEGORIES, "not_attempted"):
                k = int(vc.get(c, 0))
                cats.append({"split": split, "level": level, "truth_borough": b, "category": c,
                             "n": k, "pct_of_rows": ev._p(k, n)})
    allf = pd.concat([f.assign(_level=k[1]) for k, f in frames.items()], ignore_index=True)
    for level in dict.fromkeys(lv for _, lv in cells):  # pooled over dev and era_dev
        g = allf[allf["_level"] == level]
        n = len(g)
        head.append({"level": level, "n": n, "n_placed": int(g["placed"].sum()),
                     "pct_placed": ev._p(int(g["placed"].sum()), n),
                     "n_headroom_literal": int(g["headroom_literal"].sum()),
                     "pct_headroom_literal": ev._p(int(g["headroom_literal"].sum()), n),
                     "n_headroom_name": int(g["headroom_name"].sum()),
                     "pct_headroom_name": ev._p(int(g["headroom_name"].sum()), n)})
    ex = []
    for (split, level), f in frames.items():
        if level != "measured":
            continue
        for c in ev.CATEGORIES:
            sub = f[f["category"] == c].sort_values("collision_id")
            if len(sub):
                sub = sub.sample(n=min(ev.EXAMPLES_PER_CATEGORY, len(sub)),
                                 random_state=config.STRESS_SEED).sort_values("collision_id")
                ex.append(sub[["split", "category", "collision_id", "on_street_name",
                               "cross_street_name", "status", "reason", "on_match",
                               "cross_match", "err_m"]])
    return {"frames": frames, "placement": pd.DataFrame(place), "categories": pd.DataFrame(cats),
            "pooled": pd.DataFrame(head),
            "examples": pd.concat(ex, ignore_index=True) if ex else pd.DataFrame()}


def decide(pooled: pd.DataFrame, checks_pass: bool) -> dict:
    """The registered rule, applied mechanically at level `measured`, dev + era_dev pooled."""
    p = pooled.set_index("level")
    drop = float(p.loc["clean", "pct_placed"] - p.loc["measured", "pct_placed"])
    head = float(p.loc["measured", "pct_headroom_literal"])
    head_name = float(p.loc["measured", "pct_headroom_name"])
    rule = {"drop_points": drop, "headroom_points": head, "headroom_name_points": head_name,
            "drop_threshold": config.STRESS_DROP_POINTS,
            "headroom_threshold": config.STRESS_HEADROOM_POINTS,
            "drop_met": drop > config.STRESS_DROP_POINTS,
            "headroom_met": head >= config.STRESS_HEADROOM_POINTS,
            "match_check_passed": checks_pass}
    rule["decision"] = ("BLOCKED: match check failed" if not checks_pass else
                        "BUILD DeBERTa" if rule["drop_met"] and rule["headroom_met"]
                        else "DO NOT BUILD DeBERTa")
    rule["decision_if_name_headroom"] = (
        "BUILD DeBERTa" if rule["drop_met"] and head_name >= config.STRESS_HEADROOM_POINTS
        else "DO NOT BUILD DeBERTa")
    return rule


def only_feature_rates(rates, feature: str):
    """Rates tuple where every corruptible feature except `feature` has invalid rate = dev rate,
    so the corrupter changes that one feature only (ablation)."""
    r, e, p, c = rates
    r2 = r.copy()
    dev = r2[r2["group"] == "dev"].set_index(["split", "field", "feature"])["rate"]
    for i, row in r2[(r2["group"] == "invalid") & r2["feature"].isin(FEATURES)
                     & (r2["feature"] != feature)].iterrows():
        r2.loc[i, "rate"] = dev[(row["split"], row["field"], row["feature"])]
    return r2, e, p, c


def run(split_names=config.TUNING_SPLITS, out: Path = STRESS_DIR, rates_dir: Path = STRESS_DIR,
        geocode_fn=None, ablate: bool = True) -> Path:
    """Stage 2c. Corrupt, check, geocode clean / measured / 2x with the borough hidden.

    The ablation (one feature at a time, level measured) is added after the decision rule was
    registered. It explains the result; it is not part of the rule.
    """
    names = check_splits(split_names)
    geocode_fn = geocode_fn or resolve.geocode
    t0 = time.time()
    con, cl, pop, truth = ev._setup(names)
    vocab, table = cand.load_name_index()
    rates = load_rates(rates_dir)
    near = near_segments(truth, cl)
    split_idx = {s: i for i, s in enumerate(sorted(names))}
    out.mkdir(parents=True, exist_ok=True)

    def geocode_all(pop_c, level, cells):
        for split in sorted(names):
            ps = pop_c[pop_c["split"] == split].sort_values("collision_id").reset_index(drop=True)
            cells[(split, level)] = ev.run_cell(ps, truth, geocode_fn, "borough_hidden", True)
            log.info("stress geocoded %s %s: %d rows", split, level, len(ps))

    cells, checks, corrupted_all, changed, pops = {}, [], [], [], {}
    for level in LEVELS:
        pop_c = pop if level == "clean" else corrupt_population(
            pop, near, table, vocab, rates, split_idx, LEVEL_MULT[level])
        pops[level] = pop_c
        if level != "clean":
            cr = corrupted_rates(pop_c, vocab)
            corrupted_all.append(cr.assign(level=level))
            checks.append(match_check(rates[0], cr, level))
            for f, col in FIELDS:
                changed.append({"level": level, "field": f, "n": len(pop),
                                "n_strings_changed": int((pop_c[col] != pop[col]).sum())})
        geocode_all(pop_c, level, cells)
    tables = summarize(cells, truth, cl, vocab)
    frames = tables.pop("frames")
    tables["fail_causes"] = fail_causes(frames, pops, vocab)
    chk = pd.concat(checks, ignore_index=True)
    block = chk[chk["level"] == "measured"]
    tables["decision"] = pd.DataFrame([decide(tables["pooled"], bool(block["pass"].all()))])
    tables["match_check"] = chk
    tables["corrupted_rates"] = pd.concat(corrupted_all, ignore_index=True)
    tables["strings_changed"] = pd.DataFrame(changed)
    if ablate:
        ab_cells = {k: v for k, v in cells.items() if k[1] == "clean"}
        for feat in FEATURES:
            pop_c = corrupt_population(pop, near, table, vocab, only_feature_rates(rates, feat),
                                       split_idx, 1.0)
            geocode_all(pop_c, f"only:{feat}", ab_cells)
        ab = summarize(ab_cells, truth, cl, vocab)
        ab.pop("frames")
        tables["ablation"] = ab["pooled"]
        tables["ablation_by_split"] = ab["placement"][ab["placement"]["truth_borough"] == "ALL"]
        cats = ab["categories"]
        tables["ablation_categories"] = cats[cats["truth_borough"] == "ALL"]
    if ablate:  # counterfactual: what a suffix-completion rule would recover at level measured
        fixed = pops["measured"].copy()
        for _, col in FIELDS:
            fixed[col] = complete_suffix(fixed[col], vocab)
        cf_cells = {k: v for k, v in cells.items() if k[1] in ("clean", "measured")}
        geocode_all(fixed, "measured+suffix_completion", cf_cells)
        cf = summarize({k: v for k, v in cf_cells.items()
                        if k[1] in ("clean", "measured", "measured+suffix_completion")},
                       truth, cl, vocab)
        cf.pop("frames")
        tables["counterfactual_suffix"] = cf["pooled"]
        pl = cf["placement"]
        tables["counterfactual_suffix_by_split"] = pl[pl["truth_borough"] == "ALL"]
    for k, df in tables.items():
        df.round(6).to_csv(out / f"{k}.csv", index=False)
    (out / "run_meta.json").write_text(json.dumps({
        "seed": config.STRESS_SEED, "splits": names, "levels": list(LEVELS),
        "commit": audit.git_commit(), "seconds": round(time.time() - t0, 1)},
        indent=2, sort_keys=True))
    log.info("stress run done in %.1fs: %s", time.time() - t0, out)
    return out


def complete_suffix(strings: pd.Series, vocab: pd.DataFrame) -> pd.Series:
    """Counterfactual rule (evaluation only, not part of the pipeline): for a string classified
    missing_suffix, append the suffix when exactly one short suffix gives an official name."""
    names, _ = _vocab_maps(vocab)
    c = classify(strings, vocab)
    out = strings.fillna("").astype(str).tolist()
    for i, (k, canon) in enumerate(zip(c["cls"], c["best"], strict=True)):
        if k != "missing_suffix":
            continue
        base = normalize(out[i])
        fits = [suf for suf in ev.SHORT_SUFFIXES if f"{base} {suf}" in names]
        if len(fits) == 1:
            out[i] = f"{base} {fits[0]}"
    return pd.Series(out, index=strings.index)


def fail_causes(frames: dict, pops: dict, vocab: pd.DataFrame) -> pd.DataFrame:
    """For every row that was not placed: what is wrong with its strings, and was it headroom?

    Cause (first that applies): missing_suffix, typo, nickname, unmatched (either street's class),
    else `clean strings` (the strings are official names; the failure is ambiguity or geometry).
    """
    rows = []
    for (split, level), df in sorted(frames.items()):
        pc = pops[level]
        pc = pc[pc["split"] == split].sort_values("collision_id").reset_index(drop=True)
        cls = {f: classify(pc[col].fillna("").astype(str), vocab)["cls"].to_numpy()
               for f, col in FIELDS}
        fail = ~df["placed"].to_numpy()
        cause = np.full(len(df), "clean strings", dtype=object)
        for c in ("unmatched", "nickname", "typo", "missing_suffix"):  # later wins
            cause[(cls["on"] == c) | (cls["cross"] == c)] = c
        for cs in sorted(set(cause[fail])):
            m = fail & (cause == cs)
            rows.append({"split": split, "level": level, "cause": cs, "n_not_placed": int(m.sum()),
                         "n_headroom_literal": int((m & df["headroom_literal"].to_numpy()).sum()),
                         "n": len(df)})
    return pd.DataFrame(rows)


def tables_identical(a: Path, b: Path, skip=("run_meta.json",)) -> bool:
    """True when every CSV table in a and b is byte-identical."""
    fa = sorted(p.name for p in Path(a).glob("*.csv"))
    fb = sorted(p.name for p in Path(b).glob("*.csv"))
    if fa != fb or not fa:
        return False
    return all((Path(a) / n).read_bytes() == (Path(b) / n).read_bytes()
               for n in fa if n not in skip)


# ---------------------------------------------------------------- entry point
def run_stress(stage: str, split_names=config.TUNING_SPLITS, out: Path | None = None) -> Path:
    """CLI entry. Every stage refuses test / era_test before touching any data."""
    names = check_splits(split_names)
    if stage == "measure":
        return measure(names, out or STRESS_DIR)
    if stage == "run":
        return run(names, out or STRESS_DIR)
    if stage == "report":
        from crash_geocoder import stress_report

        return stress_report.write_report(out or STRESS_DIR)
    raise ValueError(f"unknown stage {stage!r}")
