"""Candidate generation: raw street string -> accepted official CSCL street names.

Pipeline per unique raw string:  canonical = apply_aliases(normalize(raw)); exact lookup in the
vocabulary; if that fails and fuzzy=True, score against the vocabulary with rapidfuzz.

Scorer: `rapidfuzz.fuzz.ratio` (normalized Indel similarity, 0-100) on canonical strings.
Chosen over WRatio, token_set_ratio and Jaro-Winkler from string-level evidence on real invalid-row
pairs (scores below are ratio / WRatio / token_set_ratio / Jaro-Winkler):
  * Typos and spacing variants are all >= 95 under ratio, well above MIN_SCORE:
    VANDERVORT AVE -> VANDERVOORT AVE 96.6; KEW GARDEN RD -> KEW GARDENS RD 96.3;
    HOME LAWN ST -> HOMELAWN ST 95.7; CROSSBAY BLVD -> CROSS BAY BLVD 96.3.
  * WRatio and token_set_ratio use partial matching, so a short official name that is a fragment of
    a long raw string scores high: CROSS BRONX EXPY SERVICE RD vs `E RD` is 25.8 under ratio but
    90.0 under WRatio; TUNNEL EXIT ST vs `T ST` 44.4 vs 90.0; WILLIS AVE BRG APPROACH vs `AVE B`
    35.7 vs 90.0; token_set_ratio gives 100 for `CROSS BRONX EXPY SERVICE RD` vs `CROSS BRONX EXPY`
    (a subset) and 100 for EINSTEIN LOOP vs EINSTEIN LOOP E. Ratio does not.
  * Token-order methods lose the one-letter direction that separates real streets:
    VANCORTLANDT PARK S vs VAN CORTLANDT PARK S 97.4 but vs ... PARK E 92.3 under ratio
    (token_set_ratio 82.1 / 71.8 gives less margin); Jaro-Winkler 90.2 / 87.4 compresses it.
  * Ratio is a plain edit-distance measure, supported by `process.cdist` with multithreading.
Known weakness of any string scorer: numbered streets (W 110 ST vs W 10 ST is 93.3, E 16 ST vs E 17
ST is 85.7). A number is not a typo, so a candidate must carry exactly the same digit tokens as the
raw string; names are only compared inside the same digit-signature group.
The same holds for direction tokens (N S E W NE NW SE SW NB SB EB WB, as left by normalize): E 16 ST
vs W 16 ST scores 85.7, and `HUTCHINSON RVR PKWY ET 2 A SB` was fuzzy-accepted as `... ET 2 NB` 589 m
away (dev). A fuzzy candidate must have the same multiset of direction tokens as the raw string.
Exact and alias matches are not affected. The signature is (digit tokens, direction tokens).

Scopes. Every raw string gets candidates for the scope "city" (all names) and for each borough code
"1".."5" (names present in that borough), all taken from one scoring pass. A known borough therefore
cannot lose its in-borough name behind k names from other boroughs.

Acceptance (pure, see `accept_candidates`): an exact match accepts only itself (score 100); else a
candidate needs score >= MIN_SCORE and score >= best - TIE_BAND. With a known borough, "best" is the
best score in that borough scope.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from crash_geocoder import config, db
from crash_geocoder.normalize import apply_aliases, normalize

CITY = "city"
SCOPES = (CITY, *sorted(set(config.BOROUGH_CODES.values())))
NO_CANDIDATE = "no_candidate"
NO_CANDIDATE_IN_BOROUGH = "no_candidate_in_borough"

SCORE_FLOOR = config.SCORE_FLOOR  # see config.py
CHUNK = 1000

VOCAB_COLUMNS = ["name", "boroughcodes", "n_segments", "official_names"]


class Candidate(NamedTuple):
    name: str                      # canonical (normalized) official name
    score: float                   # 0-100, 100 for an exact match
    boroughcodes: tuple[str, ...]  # boroughs in which the name exists (CSCL boroughcode)


@dataclass(frozen=True)
class StringMatch:
    raw: str
    canonical: str                 # apply_aliases(normalize(raw))
    exact: bool
    scopes: dict[str, tuple[Candidate, ...]] = field(default_factory=dict)  # best first


# ------------------------------------------------------------------ vocabulary
# Name table: one row per (canonical name, CSCL segment that carries it). The geometry always
# stays CSCL; LION only adds names (primary and alternate) to CSCL segments joined by physicalid.
# A CSCL segment can therefore carry several canonical names, and a name can span boroughs
# (`6 AVE` = Brooklyn/Queens 6 AVE segments plus the Manhattan AVE OF THE AMERICAS segments).
NAME_SOURCES = ("cscl", "lion_primary", "lion_alt")  # strongest first; src column is the index
TABLE_COLUMNS = ["name", "seg", "code", "src", "official"]
NAME_INDEX_VERSION = 6  # bump when the hygiene rules or table layout change (part of cache key)
VOCAB_COLUMNS = ["name", "boroughcodes", "n_segments", "official_names", "name_source"]

# Hygiene: LION-only names containing these tokens are roadbed/ramp artifacts, e.g.
# `1 AVENUE NORTHBOUND ROADBED`, `130 PLACE SB EXIT I 678`, `BRUCKNER BLVD OUTER EB RB`,
# `1 X RT NORTH`. They multiply the vocabulary (about half of the LION-only names) without adding
# a street a crash string would name, and they crowd fuzzy matching. Names that CSCL itself
# carries are never dropped, whatever they contain.
ARTIFACT_TOKENS = frozenset({"ROADBED", "ENTRANCE", "ENTRY", "EXIT", "EXITS", "EN", "ET", "RB"})
_X_ROUTE = re.compile(r"\bX RTE?\b")
MIN_NAME_LEN = 3  # LION names of 2 characters or fewer are dropped (route letters)


def lion_name_artifact(name: str) -> bool:
    return bool(ARTIFACT_TOKENS.intersection(name.split())) or bool(_X_ROUTE.search(name))


def _code_int(c) -> int:
    c = str(c)
    return int(c) if c.isdigit() else 0


def build_name_table(centerline: pd.DataFrame, lion: pd.DataFrame | None = None
                     ) -> tuple[pd.DataFrame, dict]:
    """(table, stats). `seg` is the positional row of `centerline`. lion=None means CSCL only.

    lion: rows with physical_id, name, name_type ('primary' / 'alternate'); joined to the
    centerline column `physicalid`. Rows without physical_id are dropped.

    Hygiene (always on) drops LION-only names that are empty or generic, shorter than MIN_NAME_LEN,
    or roadbed/ramp artifacts; names CSCL itself carries are never dropped. No other filtering:
    on dev and era_dev, filters on alternates (crowded lists, self-listing, nearby namesakes) lost
    accuracy against the unfiltered LION names once the ingest join was fixed.
    """
    generic = {normalize(g) for g in config.GENERIC_NAMES}
    official = centerline["full_street_name"].to_numpy(object)
    uniq = pd.unique(centerline["full_street_name"].dropna())
    nm = {u: normalize(u) for u in uniq}
    name = centerline["full_street_name"].map(nm).to_numpy(object)
    code = np.array([_code_int(c) for c in centerline["boroughcode"]], np.int8)
    seg = np.flatnonzero(centerline["full_street_name"].notna().to_numpy())
    base = pd.DataFrame({"name": name[seg], "seg": seg.astype(np.int32), "code": code[seg],
                         "src": np.int8(0), "official": official[seg]})
    base = base[(base["name"] != "") & ~base["name"].isin(generic)]
    stats: dict = {"cscl_names": int(base["name"].nunique())}
    if lion is None:
        table = base
    else:
        cscl_names = set(base["name"])
        l = lion[lion["physical_id"].notna()][["physical_id", "name", "name_type"]]
        l = l.drop_duplicates()
        stats["lion_rows_with_physical_id"] = len(l)
        l = l.assign(norm=l["name"].map({u: normalize(u) for u in l["name"].unique()}))
        known = l["norm"].isin(cscl_names)
        empty = (l["norm"] == "") | l["norm"].isin(generic)
        short = (l["norm"].str.len() < MIN_NAME_LEN) & ~known & ~empty
        art = pd.Series([lion_name_artifact(n) for n in l["norm"]], index=l.index) & ~known \
            & ~empty & ~short
        stats["lion_names_empty_or_generic"] = int(l.loc[empty, "norm"].nunique())
        stats["lion_names_short"] = int(l.loc[short, "norm"].nunique())
        stats["lion_names_artifact"] = int(l.loc[art, "norm"].nunique())
        l = l[~(empty | short | art)]
        ids = pd.DataFrame({"physical_id": centerline["physicalid"].astype(str).to_numpy(),
                            "seg": np.arange(len(centerline), dtype=np.int32)})
        m = l.merge(ids, on="physical_id")
        stats["lion_rows_joined"] = len(m)
        lion_t = pd.DataFrame({
            "name": m["norm"].to_numpy(), "seg": m["seg"].to_numpy(),
            "code": code[m["seg"].to_numpy()],
            "src": np.where(m["name_type"].eq("primary"), 1, 2).astype(np.int8),
            "official": m["name"].to_numpy()})
        table = pd.concat([base, lion_t], ignore_index=True)
    table = (table.sort_values(["name", "seg", "src", "official"], kind="stable")
             .drop_duplicates(["name", "seg"]).reset_index(drop=True))
    table["src"] = table["src"].astype(np.int8)
    return table[TABLE_COLUMNS], stats


def vocabulary_from_table(table: pd.DataFrame) -> pd.DataFrame:
    """One row per canonical name; boroughcodes and n_segments are over the attached segments."""
    g = table.groupby("name", sort=True)
    out = pd.DataFrame({
        "boroughcodes": g["code"].agg(lambda s: tuple(sorted({str(c) for c in s}))),
        "n_segments": g.size(),
        "official_names": g["official"].agg(lambda s: tuple(sorted(set(s)))),
        "name_source": g["src"].min().map(dict(enumerate(NAME_SOURCES))),
    }).reset_index()
    return out[VOCAB_COLUMNS]


def build_vocabulary(centerline: pd.DataFrame, lion: pd.DataFrame | None = None) -> pd.DataFrame:
    """Vocabulary from a centerline (and optionally LION names). See `build_name_table`."""
    return vocabulary_from_table(build_name_table(centerline, lion)[0])


def _snapshot_id(root: Path, kind: str = "centerline") -> str | None:
    done = sorted(Path(root).glob(f"{kind}/snapshot=*/_SUCCESS"))
    return done[-1].parent.name.split("=", 1)[1] if done else None


def name_index_path(root: Path, interim: Path, use_lion: bool) -> Path | None:
    """Cache file. The key holds the CSCL snapshot, the LION snapshot, the switch and the version."""
    snap = _snapshot_id(root)
    if snap is None:
        return None
    lion = (_snapshot_id(root, "lion") or "none") if use_lion else "off"
    return Path(interim) / f"names_v{NAME_INDEX_VERSION}_{snap}_lion-{lion}.parquet"


def load_name_index(cache: bool = True, root: Path = config.RAW_DIR,
                    interim: Path = config.INTERIM_DIR, use_lion: bool | None = None
                    ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(vocab, name table) for the newest snapshots. use_lion=None reads config.USE_LION_NAMES."""
    use_lion = config.USE_LION_NAMES if use_lion is None else use_lion
    path = name_index_path(root, interim, use_lion)
    if cache and path is not None and path.exists():
        table = pd.read_parquet(path)
    else:
        lion = None
        if use_lion and _snapshot_id(root, "lion") is not None:
            lion = db.load_lion(root)
        table, _ = build_name_table(db.load_centerline(root), lion)
        if cache and path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            table.to_parquet(path)
    return vocabulary_from_table(table), table


def load_vocabulary(cache: bool = True, root: Path = config.RAW_DIR,
                    interim: Path = config.INTERIM_DIR, use_lion: bool | None = None
                    ) -> pd.DataFrame:
    return load_name_index(cache, root, interim, use_lion)[0]


def borough_code(label: str | None) -> str | None:
    """Crash `borough` label -> CSCL boroughcode; None when blank or unknown."""
    if label is None or (isinstance(label, float) and np.isnan(label)):
        return None
    return config.BOROUGH_CODES.get(str(label).strip().upper())


# ------------------------------------------------------------------ acceptance (pure)
def accept_candidates(candidates: Sequence[Candidate], exact: bool = False) -> tuple[Candidate, ...]:
    """Accepted subset of one scope's candidates (sorted best first)."""
    if not candidates:
        return ()
    if exact:
        return (candidates[0],)
    best = candidates[0].score
    return tuple(c for c in candidates
                 if c.score >= config.MIN_SCORE and c.score >= best - config.TIE_BAND)


def accept(match: StringMatch, scope: str = CITY) -> tuple[Candidate, ...]:
    return accept_candidates(match.scopes.get(scope, ()), match.exact)


def resolve_scope(match: StringMatch, borough: str | None = None
                  ) -> tuple[tuple[Candidate, ...], float, str | None]:
    """(accepted, score, reason) for a raw string given a CSCL boroughcode (None = unknown).

    reason is None when something was accepted, else NO_CANDIDATE (nothing accepted citywide) or
    NO_CANDIDATE_IN_BOROUGH (accepted citywide, nothing in the known borough). `score` is the best
    accepted score, or the best citywide score (0.0 if none) when nothing was accepted.
    """
    city = match.scopes.get(CITY, ())
    city_best = city[0].score if city else 0.0
    city_acc = accept_candidates(city, match.exact)
    if borough not in SCOPES or borough == CITY:
        return city_acc, (city_acc[0].score if city_acc else city_best), (
            None if city_acc else NO_CANDIDATE)
    if not city_acc:
        return (), city_best, NO_CANDIDATE
    acc = accept_candidates(match.scopes.get(borough, ()), match.exact)
    if not acc:
        return (), city_best, NO_CANDIDATE_IN_BOROUGH
    return acc, acc[0].score, None


# ------------------------------------------------------------------ matching
DIRECTION_TOKENS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW", "NB", "SB", "EB", "WB"})


def _signature(s: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(digit tokens in order, sorted direction tokens): must match for a fuzzy candidate."""
    toks = s.split()
    return (tuple(t for t in toks if t.isdigit()),
            tuple(sorted(t for t in toks if t in DIRECTION_TOKENS)))


def match_strings(raws: Iterable[str | None], vocab: pd.DataFrame, *, fuzzy: bool = True
                  ) -> dict[str, StringMatch]:
    """StringMatch for every unique raw string (None/NaN are keyed as ""). Pure and deterministic."""
    k = config.CANDIDATE_K
    names = vocab["name"].tolist()
    index = {n: i for i, n in enumerate(names)}
    codes = vocab["boroughcodes"].tolist()
    in_b = {b: np.fromiter((b in c for c in codes), bool, len(codes)) for b in SCOPES[1:]}

    uniq_raw = list(dict.fromkeys("" if r is None or (isinstance(r, float) and np.isnan(r))
                                  else str(r) for r in raws))
    canon = {r: apply_aliases(normalize(r)) for r in uniq_raw}

    def cand(i: int, score: float) -> Candidate:
        return Candidate(names[i], score, codes[i])

    by_canon: dict[str, dict[str, tuple[Candidate, ...]]] = {}
    exact_set: set[str] = set()
    todo: list[str] = []
    for c in dict.fromkeys(canon.values()):
        if c in index:
            i = index[c]
            sc = {CITY: (cand(i, 100.0),)}
            for b in SCOPES[1:]:
                sc[b] = sc[CITY] if in_b[b][i] else ()
            by_canon[c] = sc
            exact_set.add(c)
        else:
            by_canon[c] = {}
            if fuzzy and c:
                todo.append(c)

    if todo:
        sig = [_signature(n) for n in names]
        groups: dict[tuple, list[int]] = {}
        for i, s in enumerate(sig):
            groups.setdefault(s, []).append(i)
        q_by_sig: dict[tuple, list[str]] = {}
        for c in todo:
            q_by_sig.setdefault(_signature(c), []).append(c)
        for s, qs in q_by_sig.items():
            sub = np.array(groups.get(s, []), dtype=np.int64)
            if sub.size == 0:
                continue
            sub_names = [names[i] for i in sub]
            for start in range(0, len(qs), CHUNK):
                chunk = qs[start:start + CHUNK]
                m = process.cdist(chunk, sub_names, scorer=fuzz.ratio, dtype=np.float32,
                                  score_cutoff=SCORE_FLOOR, workers=-1)
                for q, row in zip(chunk, m, strict=True):
                    nz = np.flatnonzero(row)
                    if nz.size == 0:
                        continue
                    gi, sc = sub[nz], np.round(row[nz].astype(np.float64), 2)
                    scopes = {}
                    for scope in SCOPES:
                        sel = np.arange(gi.size) if scope == CITY else np.flatnonzero(in_b[scope][gi])
                        if sel.size == 0:
                            scopes[scope] = ()
                            continue
                        order = sel[np.lexsort((gi[sel], -sc[sel]))][:k]  # score desc, name asc
                        scopes[scope] = tuple(cand(int(gi[j]), float(sc[j])) for j in order)
                    by_canon[q] = scopes

    return {r: StringMatch(r, canon[r], canon[r] in exact_set, by_canon[canon[r]])
            for r in uniq_raw}
