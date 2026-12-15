"""Resolve on-street + cross-street pairs to intersection points.

Interface contract (shared by street-normalizer and evaluator; change only with both):

    geocode(rows, fuzzy=True) -> (result, clusters)

`rows` holds only INPUT_COLUMNS. Coordinate columns are rejected, so the pipeline never sees
the answer. A blank borough means: search all boroughs.

Implementation (plan step 4). Per unique (borough code, on string, cross string):
  1. status before geometry (not_attempted, no_candidate*, same_street) from `candidates`;
  2. candidate points for every accepted on-name x accepted cross-name, searched citywide:
     `node` (segment endpoints within NODE_SNAP_FT), `crossing` (segments intersect away from
     shared endpoints, e.g. an expressway over a street), and, only if there is neither,
     `near` (closest approach within NEAR_MISS_M, taken as the midpoint of the nearest points);
  3. with a known borough, points whose touching segments do not include that borough are dropped;
  4. single-linkage clustering at CLUSTER_M: one cluster is resolved (point = candidate point
     nearest the cluster centroid), several are ambiguous (no point), none is no_intersection.
All geometry is in EPSG:2263 (feet); output coordinates are EPSG:4326.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from shapely import STRtree

from crash_geocoder import candidates as cand
from crash_geocoder import config, db

INPUT_COLUMNS = ("collision_id", "borough", "on_street_name", "cross_street_name")
FORBIDDEN_INPUT = ("latitude", "longitude", "location")

RESULT_COLUMNS = (
    "collision_id", "status", "reason", "method", "latitude", "longitude",
    "borough_inferred", "borough_boundary", "on_match", "cross_match", "on_score", "cross_score",
    "n_clusters",
)
CLUSTER_COLUMNS = (
    "collision_id", "cluster_id", "latitude", "longitude", "boroughcodes", "n_points", "via_names",
)

# status values. "No match" in reports = NO_MATCH_STATUSES.
STATUSES = (
    "resolved", "ambiguous", "no_candidate", "no_candidate_in_borough", "no_intersection",
    "same_street", "not_attempted",
)
NO_MATCH_STATUSES = ("no_candidate", "no_candidate_in_borough", "no_intersection")
AMBIGUOUS_REASONS = ("multi_borough", "multi_location", "multi_name")
METHODS = ("node", "crossing", "near")  # how a resolved point was found


def check_input(rows: pd.DataFrame) -> None:
    bad = [c for c in rows.columns if c.lower() in FORBIDDEN_INPUT]
    if bad:
        raise ValueError(f"geocode input must not contain coordinates: {bad}")
    missing = [c for c in INPUT_COLUMNS if c not in rows.columns]
    if missing:
        raise ValueError(f"geocode input missing columns: {missing}")




WORK_CRS = "EPSG:2263"
FT_PER_M = 3937 / 1200  # US survey feet per metre (EPSG:2263 unit)
KIND_NODE, KIND_CROSSING, KIND_NEAR = 0, 1, 2
_KIND_METHOD = {KIND_NODE: "node", KIND_CROSSING: "crossing", KIND_NEAR: "near"}
_CODE_LABEL = {int(v): k for k, v in config.BOROUGH_CODES.items()}
_EMPTY = (np.empty(0), np.empty(0), np.empty(0, np.int8), np.empty(0, np.int8), np.empty(0, np.int8))


# ------------------------------------------------------------------ geometry context
class _Name:
    """All line parts of one canonical street name (EPSG:2263) with their boroughcodes."""

    def __init__(self, lines: np.ndarray, code: np.ndarray):
        self.lines, self.code = lines, code
        s, e = shapely.get_point(lines, 0), shapely.get_point(lines, -1)
        self.xs = (shapely.get_x(s), shapely.get_x(e))
        self.ys = (shapely.get_y(s), shapely.get_y(e))
        self._tree: STRtree | None = None

    @property
    def tree(self) -> STRtree:
        if self._tree is None:
            self._tree = STRtree(self.lines)
        return self._tree


class Context:
    """Vocabulary plus the name -> segments index. Build once; reuse across geocode() calls."""

    def __init__(self, vocab: pd.DataFrame, parts: dict[str, tuple[np.ndarray, np.ndarray]]):
        self.vocab = vocab
        self._parts = parts
        self._names: dict[str, _Name] = {}
        self._pair_cache: dict[tuple[str, str], tuple] = {}
        self._near_cache: dict[tuple[str, str], tuple] = {}
        self._solve_cache: dict[tuple, _Solved] = {}

    @classmethod
    def from_centerline(cls, centerline, vocab: pd.DataFrame | None = None,
                        table: pd.DataFrame | None = None) -> Context:
        """centerline: GeoDataFrame with full_street_name, boroughcode, geometry (any CRS).

        table: the name table from `candidates.build_name_table` (name, seg, code, ...), where
        `seg` is the positional row of `centerline`. Default: CSCL names only. Names map to CSCL
        geometry only; one segment can carry several names (LION alternates).
        """
        if table is None:
            table, _ = cand.build_name_table(centerline)
        if vocab is None:
            vocab = cand.vocabulary_from_table(table)
        g = centerline.to_crs(WORK_CRS) if centerline.crs is not None else centerline
        parts, pseg = shapely.get_parts(g.geometry.to_numpy(), return_index=True)
        nseg = len(g)
        cnt = np.bincount(pseg, minlength=nseg)
        start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
        seg = table["seg"].to_numpy()
        c = cnt[seg]
        row = np.repeat(np.arange(len(table)), c)
        within = np.arange(len(row)) - np.repeat(np.cumsum(c) - c, c)
        part_idx = start[seg][row] + within
        names = table["name"].to_numpy(object)[row]
        codes = table["code"].to_numpy(np.int8)[row]
        groups = pd.DataFrame({"n": names}).groupby("n").indices
        lines = parts[part_idx]
        return cls(vocab, {n: (lines[i], codes[i]) for n, i in groups.items()})

    def has(self, name: str) -> bool:
        return name in self._parts

    def name(self, name: str) -> _Name:
        n = self._names.get(name)
        if n is None:
            n = self._names[name] = _Name(*self._parts[name])
        return n

    def _oriented(self, a: str, b: str):
        key = (a, b) if a <= b else (b, a)
        A, B = self.name(key[0]), self.name(key[1])
        return key, (A, B) if len(A.lines) <= len(B.lines) else (B, A)

    def pair_points(self, a: str, b: str) -> tuple:
        """node and crossing points of two names: (x, y, kind, code1, code2). Cached, symmetric."""
        key, (Q, T) = self._oriented(a, b)
        if key not in self._pair_cache:
            self._pair_cache[key] = _node_crossing_points(Q, T)
        return self._pair_cache[key]

    def pair_near(self, a: str, b: str) -> tuple:
        key, (Q, T) = self._oriented(a, b)
        if key not in self._near_cache:
            self._near_cache[key] = _near_points(Q, T)
        return self._near_cache[key]


def _cat(parts: list[tuple]) -> tuple:
    parts = [p for p in parts if len(p[0])]
    if not parts:
        return _EMPTY
    return tuple(np.concatenate([p[i] for p in parts]) for i in range(5))


def _node_crossing_points(Q: _Name, T: _Name) -> tuple:
    snap = config.NODE_SNAP_FT
    q, t = T.tree.query(Q.lines, predicate="dwithin", distance=snap)
    if len(q) == 0:
        return _EMPTY
    out: list[tuple] = []
    is_node = np.zeros(len(q), bool)
    for qe in (0, 1):
        for te in (0, 1):
            dx, dy = Q.xs[qe][q] - T.xs[te][t], Q.ys[qe][q] - T.ys[te][t]
            m = np.hypot(dx, dy) <= snap
            if m.any():
                is_node |= m
                x = (Q.xs[qe][q[m]] + T.xs[te][t[m]]) / 2
                y = (Q.ys[qe][q[m]] + T.ys[te][t[m]]) / 2
                out.append((x, y, np.full(m.sum(), KIND_NODE, np.int8), Q.code[q[m]], T.code[t[m]]))
    rest = ~is_node
    if rest.any():
        qi, ti = q[rest], t[rest]
        hit = shapely.intersects(Q.lines[qi], T.lines[ti])
        if hit.any():
            qi, ti = qi[hit], ti[hit]
            inter = shapely.intersection(Q.lines[qi], T.lines[ti])
            pointlike = np.isin(shapely.get_type_id(inter), (0, 4))
            geoms = np.where(pointlike, inter, shapely.centroid(inter))
            xy, gi = shapely.get_coordinates(geoms, return_index=True)
            out.append((xy[:, 0], xy[:, 1], np.full(len(gi), KIND_CROSSING, np.int8),
                        Q.code[qi][gi], T.code[ti][gi]))
    return _cat(out)


def _near_points(Q: _Name, T: _Name) -> tuple:
    q, t = T.tree.query(Q.lines, predicate="dwithin", distance=config.NEAR_MISS_M * FT_PER_M)
    if len(q) == 0:
        return _EMPTY
    xy = shapely.get_coordinates(shapely.shortest_line(Q.lines[q], T.lines[t])).reshape(-1, 2, 2)
    mid = xy.mean(axis=1)
    return (mid[:, 0], mid[:, 1], np.full(len(q), KIND_NEAR, np.int8), Q.code[q], T.code[t])


_context: Context | None = None
_context_key: bool | None = None  # config.USE_LION_NAMES the context was built with


def set_context(ctx: Context | None) -> None:
    """Inject a context (tests use tiny centerlines). None resets to lazy default loading."""
    global _context, _context_key
    _context = ctx
    _context_key = None


def get_context() -> Context:
    global _context, _context_key
    if _context is not None and _context_key is not None and _context_key != config.USE_LION_NAMES:
        _context = None  # the LION switch changed: rebuild
    if _context is None:
        vocab, table = cand.load_name_index()
        _context = Context.from_centerline(db.load_centerline(), vocab, table)
        _context_key = config.USE_LION_NAMES
    return _context


# ------------------------------------------------------------------ clustering and decision
def _single_linkage(x: np.ndarray, y: np.ndarray, radius: float) -> np.ndarray:
    """Component labels (0..k-1, ordered by first member) of the graph linking points <= radius."""
    n = len(x)
    if n == 1:
        return np.zeros(1, int)
    if n <= 1500:
        d2 = (x[:, None] - x[None, :]) ** 2 + (y[:, None] - y[None, :]) ** 2
        i, j = np.nonzero(np.triu(d2 <= radius**2, 1))
    else:
        pts = shapely.points(x, y)
        i, j = STRtree(pts).query(pts, predicate="dwithin", distance=radius)
        keep = i < j
        i, j = i[keep], j[keep]
    lab = np.arange(n)
    while True:
        new = lab.copy()
        m = np.minimum(lab[i], lab[j])
        np.minimum.at(new, i, m)
        np.minimum.at(new, j, m)
        new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    return np.unique(lab, return_inverse=True)[1]


@dataclass
class _Solved:
    status: str
    reason: str | None = None
    method: str | None = None
    x: float = math.nan
    y: float = math.nan
    code: int | None = None            # inferred boroughcode
    boundary: bool = False
    pair: tuple[int, int] | None = None  # indices into (on_names, cross_names) behind the point
    clusters: list = field(default_factory=list)  # (x, y, codes, n_points, via)

    @property
    def n_clusters(self) -> int:
        return len(self.clusters)


def _solve(ctx: Context, code: int | None, on_names: tuple[str, ...], cross_names: tuple[str, ...]
           ) -> _Solved:
    key = (code, on_names, cross_names)
    hit = ctx._solve_cache.get(key)
    if hit is None:
        hit = ctx._solve_cache[key] = _solve_uncached(ctx, code, on_names, cross_names)
    return hit


def _gather(ctx, pairs, fn, code):
    parts = []
    for p, (_, _, a, b) in enumerate(pairs):
        if ctx.has(a) and ctx.has(b):
            pts = fn(a, b)
            if len(pts[0]):
                parts.append((*pts, np.full(len(pts[0]), p, np.int32)))
    if not parts:
        return None
    x, y, kind, c1, c2, pid = (np.concatenate([p[i] for p in parts]) for i in range(6))
    if code:
        m = (c1 == code) | (c2 == code)
        if not m.any():
            return None
        x, y, kind, c1, c2, pid = x[m], y[m], kind[m], c1[m], c2[m], pid[m]
    return x, y, kind, c1, c2, pid


def _solve_uncached(ctx, code, on_names, cross_names) -> _Solved:
    pairs = [(i, j, a, b) for i, a in enumerate(on_names) for j, b in enumerate(cross_names)
             if a != b]
    pts = _gather(ctx, pairs, ctx.pair_points, code) or _gather(ctx, pairs, ctx.pair_near, code)
    if pts is None:
        return _Solved("no_intersection")
    x, y, kind, c1, c2, pid = pts
    lab = _single_linkage(x, y, config.CLUSTER_M * FT_PER_M)
    k = int(lab.max()) + 1
    info = []
    for c in range(k):
        idx = np.flatnonzero(lab == c)
        cx, cy = x[idx].mean(), y[idx].mean()
        rep = idx[np.argmin((x[idx] - cx) ** 2 + (y[idx] - cy) ** 2)]
        codes = sorted((set(c1[idx].tolist()) | set(c2[idx].tolist())) - {0})
        pset = sorted(set(pid[idx].tolist()))
        info.append({"rep": rep, "idx": idx, "codes": codes, "pairs": pset})
    info.sort(key=lambda d: (round(float(x[d["rep"]]), 3), round(float(y[d["rep"]]), 3)))
    clusters = []
    for d in info:
        via = ";".join(f"{on_names[pairs[p][0]]} | {cross_names[pairs[p][1]]}" for p in d["pairs"])
        rep = d["rep"]
        clusters.append((float(x[rep]), float(y[rep]), ",".join(map(str, d["codes"])),
                         len(d["idx"]), via))
    if k > 1:
        sets = [tuple(d["codes"]) for d in info]
        pairsets = [tuple(d["pairs"]) for d in info]
        if len(set(sets)) > 1:
            reason = "multi_borough"
        elif len(set(pairsets)) > 1:
            reason = "multi_name"
        else:
            reason = "multi_location"
        return _Solved("ambiguous", reason, clusters=clusters)
    d = info[0]
    rep = d["rep"]
    kinds = set(kind[d["idx"]].tolist())
    method = _KIND_METHOD[min(kinds)]
    near = np.hypot(x - x[rep], y - y[rep]) <= config.NODE_SNAP_FT
    cnt = Counter(v for v in (*c1[near].tolist(), *c2[near].tolist()) if v)
    inferred = min(cnt, key=lambda v: (-cnt[v], v)) if cnt else None
    best = min(d["pairs"], key=lambda p: (pairs[p][0] + pairs[p][1], p))
    return _Solved("resolved", None, method, float(x[rep]), float(y[rep]), inferred,
                   len(d["codes"]) > 1, (pairs[best][0], pairs[best][1]), clusters)


# ------------------------------------------------------------------ public entry point
def _blank(s: pd.Series) -> np.ndarray:
    return (s.isna() | s.astype(str).str.strip().eq("")).to_numpy()


def geocode(rows: pd.DataFrame, *, fuzzy: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (result with RESULT_COLUMNS, one row per input row; clusters with CLUSTER_COLUMNS).

    fuzzy=False: exact canonical-name matches only (the floor that shows what rapidfuzz adds).
    """
    check_input(rows)
    ctx = get_context()
    n = len(rows)
    cid = rows["collision_id"].to_numpy()
    on = rows["on_street_name"].reset_index(drop=True)
    cr = rows["cross_street_name"].reset_index(drop=True)
    blank = _blank(on) | _blank(cr)
    bmap = {b: cand.borough_code(b) for b in rows["borough"].drop_duplicates()}
    code_s = rows["borough"].map(bmap).fillna("").reset_index(drop=True)

    keys = pd.DataFrame({"b": code_s, "on": on.astype(str), "cr": cr.astype(str)})[~blank]
    kid = keys.groupby(["b", "on", "cr"], sort=False).ngroup()
    ukeys = keys.assign(kid=kid).drop_duplicates("kid").sort_values("kid")
    matches = cand.match_strings([*ukeys["on"], *ukeys["cr"]], ctx.vocab, fuzzy=fuzzy)

    nk = len(ukeys)
    cols = {c: [None] * nk for c in ("status", "reason", "method", "borough_inferred",
                                     "on_match", "cross_match")}
    on_score, cross_score = np.full(nk, np.nan), np.full(nk, np.nan)
    kx, ky = np.full(nk, np.nan), np.full(nk, np.nan)
    boundary, nclus = np.zeros(nk, bool), np.zeros(nk, int)
    clus_rows: list[tuple] = []
    for r, (b, o, c) in enumerate(zip(ukeys["b"], ukeys["on"], ukeys["cr"], strict=True)):
        bcode = b or None
        acc_o, sc_o, rs_o = cand.resolve_scope(matches[o], bcode)
        acc_c, sc_c, rs_c = cand.resolve_scope(matches[c], bcode)
        on_score[r], cross_score[r] = sc_o, sc_c
        cols["on_match"][r] = acc_o[0].name if acc_o else None
        cols["cross_match"][r] = acc_c[0].name if acc_c else None
        if rs_o or rs_c:
            cols["status"][r] = (cand.NO_CANDIDATE if cand.NO_CANDIDATE in (rs_o, rs_c)
                                 else cand.NO_CANDIDATE_IN_BOROUGH)
            continue
        if acc_o[0].name == acc_c[0].name:
            cols["status"][r] = "same_street"
            continue
        names_o, names_c = tuple(a.name for a in acc_o), tuple(a.name for a in acc_c)
        s = _solve(ctx, int(b) if b else None, names_o, names_c)
        cols["status"][r], cols["reason"][r], cols["method"][r] = s.status, s.reason, s.method
        nclus[r] = s.n_clusters
        for cl, (cx, cy, codes, npts, via) in enumerate(s.clusters):
            clus_rows.append((r, cl, cx, cy, codes, npts, via))
        if s.status == "resolved":
            kx[r], ky[r], boundary[r] = s.x, s.y, s.boundary
            cols["borough_inferred"][r] = _CODE_LABEL.get(s.code)
            cols["on_match"][r], cols["cross_match"][r] = names_o[s.pair[0]], names_c[s.pair[1]]

    tr = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True)
    lon, lat = tr.transform(kx, ky)  # non-finite input is masked below
    ok = np.isfinite(kx)
    lat, lon = np.where(ok, lat, np.nan), np.where(ok, lon, np.nan)

    # expand unique-key results to rows
    pos = np.full(n, -1, int)
    pos[np.flatnonzero(~blank)] = kid.to_numpy()

    def take(a, fill=None):
        arr = np.asarray(a, dtype=object) if not isinstance(a, np.ndarray) else a
        out = arr[np.where(pos >= 0, pos, 0)] if nk else np.full(n, fill, dtype=object)
        if nk and (pos < 0).any():
            out = out.copy()
            out[pos < 0] = fill
        return out

    status = take(cols["status"], "not_attempted")
    result = pd.DataFrame({
        "collision_id": cid,
        "status": status,
        "reason": take(cols["reason"]),
        "method": take(cols["method"]),
        "latitude": take(lat, np.nan).astype(float),
        "longitude": take(lon, np.nan).astype(float),
        "borough_inferred": take(cols["borough_inferred"]),
        "borough_boundary": take(boundary, False).astype(bool),
        "on_match": take(cols["on_match"]),
        "cross_match": take(cols["cross_match"]),
        "on_score": take(on_score, np.nan).astype(float),
        "cross_score": take(cross_score, np.nan).astype(float),
        "n_clusters": take(nclus, 0).astype(int),
    })[list(RESULT_COLUMNS)]

    if clus_rows:
        c = pd.DataFrame(clus_rows, columns=["kid", "cluster_id", "x", "y", "boroughcodes",
                                             "n_points", "via_names"])
        clon, clat = tr.transform(c["x"].to_numpy(), c["y"].to_numpy())
        c["latitude"], c["longitude"] = clat, clon
        rowmap = pd.DataFrame({"pos": pos, "collision_id": cid, "row": np.arange(n)})
        rowmap = rowmap[rowmap["pos"] >= 0]
        clusters = (rowmap.merge(c, left_on="pos", right_on="kid")
                    .sort_values(["row", "cluster_id"]))[list(CLUSTER_COLUMNS)]
        clusters = clusters.reset_index(drop=True)
    else:
        clusters = pd.DataFrame({k: pd.Series(dtype=object) for k in CLUSTER_COLUMNS})
    return result, clusters
