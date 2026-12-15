"""Stress-test corrupter: target rates, no-op when the gap is not positive, determinism, guard."""

import numpy as np
import pandas as pd
import pytest

from crash_geocoder import config, evaluate, stress

WORDS = ["HAWTHORNE", "CARLYLE", "MONTGOMERY", "WELLINGTON", "LAFAYETTE", "FAIRMOUNT", "OAKRIDGE",
         "BRISTOL", "CHESTNUT", "DOGWOOD", "ELMHURST", "FERNDALE", "GLENWOOD", "HARTFORD",
         "IVYWOOD", "JUNIPER", "KILDARE", "LINWOOD", "MAPLETON", "NORTHFIELD", "ORCHARD",
         "PINECREST", "QUARRY", "ROSEDALE", "SYCAMORE", "TAMARACK", "UNDERHILL", "VALLEYVIEW",
         "WHITMAN", "YORKSHIRE"]
SUF = [("AVENUE", "AVE"), ("STREET", "ST"), ("ROAD", "RD"), ("BOULEVARD", "BLVD")]


def vocab() -> pd.DataFrame:
    names = sorted(f"{w} {s}" for w in WORDS for _, s in SUF)
    return pd.DataFrame({"name": names, "boroughcodes": [("1",)] * len(names),
                         "n_segments": 1, "official_names": [(n,) for n in names],
                         "name_source": "cscl"})


def raw_strings(n: int, long_: bool = True) -> pd.Series:
    rng = np.random.default_rng(0)
    out = []
    for _ in range(n):
        w = WORDS[int(rng.integers(len(WORDS)))]
        lo, sh = SUF[int(rng.integers(len(SUF)))]
        out.append(f"{w} {lo if long_ else sh}")
    return pd.Series(out)


def rates(**inv) -> stress.FieldRates:
    dev = dict.fromkeys(stress.FEATURES, 0.0)
    invalid = {**dev, **inv}
    return stress.FieldRates(
        dev=dev, inv=invalid, n_edits=(0.6, 0.3, 0.1),
        ops={"insert": 0.4, "delete": 0.3, "substitute": 0.2, "transpose": 0.1},
        punct=((".", 0.6), (",", 0.4)), case={"lower": 0.5, "title": 0.3, "other": 0.2})


def run(raw, r, mult=1.0, seed=7, key=(0, 0), alts=None):
    v = vocab()
    cls = stress.classify(raw, v)
    return stress.corrupt_field(raw, cls, alts or [[] for _ in raw], r, v, mult, seed, key)


def within(p_hat, p, n, k=4.0):
    return abs(p_hat - p) <= k * np.sqrt(p * (1 - p) / n) + 1e-9


def test_osa_ops_counts_each_kind():
    assert stress.osa_ops("AVENUE", "AVENEU")["transpose"] == 1
    assert stress.osa_ops("AVENUE", "AVNUE")["delete"] == 1
    assert stress.osa_ops("AVENUE", "AVENUEE")["insert"] == 1
    assert stress.osa_ops("AVENUE", "AVENUA")["substitute"] == 1
    assert sum(stress.osa_ops("STREET", "STREET").values()) == 0


def test_gap_rate_applies_only_the_gap():
    assert stress.gap_rate(0.1, 0.3, 1.0) == pytest.approx(0.2)
    assert stress.gap_rate(0.1, 0.3, 2.0) == pytest.approx(0.4)
    assert stress.gap_rate(0.5, 0.9, 2.0) == pytest.approx(0.5)      # capped at 1 - p_d
    assert stress.gap_rate(0.3, 0.3, 1.0) == 0.0
    assert stress.gap_rate(0.4, 0.1, 2.0) == 0.0


@pytest.mark.parametrize("p", [0.1, 0.35])
def test_binary_features_hit_target_rate(p):
    raw = raw_strings(5000)
    for feat, check in (("lowercase", lambda s: any(c.islower() for c in s)),
                        ("whitespace", lambda s: s != " ".join(s.split())),
                        ("punct", lambda s: bool(evaluate.punct_chars(s)))):
        out, flags = run(raw, rates(**{feat: p}))
        got = np.mean([check(s) for s in out])
        assert within(got, p, len(raw)), (feat, got)
        assert abs(flags[feat].mean() - got) < 1e-9


def test_2x_doubles_the_gap_and_measured_is_nested():
    raw = raw_strings(5000)
    r = rates(lowercase=0.1)
    _, f1 = run(raw, r, 1.0)
    _, f2 = run(raw, r, 2.0)
    assert within(f2["lowercase"].mean(), 0.2, len(raw))
    assert (f1["lowercase"] & ~f2["lowercase"]).sum() == 0


def test_no_change_when_invalid_rate_not_above_dev_rate():
    raw = raw_strings(500)
    dev = dict.fromkeys(stress.FEATURES, 0.2)
    r = stress.FieldRates(dev=dev, inv=dict(dev, lowercase=0.1, typo=0.2, nickname=0.0),
                          n_edits=(1, 0, 0), ops={"insert": 1, "delete": 0, "substitute": 0,
                                                  "transpose": 0},
                          punct=((".", 1.0),), case={"lower": 1.0})
    out, flags = run(raw, r)
    assert out.tolist() == raw.tolist() and not flags.to_numpy().any()
    out0, _ = run(raw, rates(lowercase=0.3), mult=0.0)
    assert out0.tolist() == raw.tolist()


def test_deterministic_and_seed_sensitive():
    raw = raw_strings(2000)
    r = rates(lowercase=0.2, typo=0.05, punct=0.1)
    a, _ = run(raw, r)
    b, _ = run(raw, r)
    c, _ = run(raw, r, seed=8)
    assert a.tolist() == b.tolist()
    assert a.tolist() != c.tolist()


def test_typo_rate_hits_target_and_strings_are_real_typos():
    raw = raw_strings(4000)
    out, flags = run(raw, rates(typo=0.05))
    cls = stress.classify(out, vocab())
    assert within((cls["cls"] == "typo").mean(), 0.05, len(raw))
    assert (cls["cls"][flags["typo"].to_numpy()] == "typo").all()
    # only the typo class is touched: unflagged strings are unchanged
    assert (out[~flags["typo"]] == raw[~flags["typo"]]).all()


def test_missing_suffix_class_hits_target():
    raw = raw_strings(4000)
    out, _ = run(raw, rates(missing_suffix=0.04))
    cls = stress.classify(out, vocab())
    assert within((cls["cls"] == "missing_suffix").mean(), 0.04, len(raw))


def test_nickname_uses_real_alternates_and_hits_target():
    v = vocab()
    raw = raw_strings(4000)
    cls = stress.classify(raw, v)
    nick = "SPECIALNICK"
    v2 = pd.concat([v, pd.DataFrame({"name": [nick], "boroughcodes": [("1",)], "n_segments": 1,
                                     "official_names": [(nick,)], "name_source": "lion_alt"})],
                   ignore_index=True)
    alts = [[nick] if i % 2 == 0 else [] for i in range(len(raw))]  # half the rows have an alternate
    out, flags = stress.corrupt_field(raw, cls, alts, rates(nickname=0.04), v2, 1.0, 7, (0, 0))
    got = stress.classify(out, v2)["cls"]
    assert within((got == "nickname").mean(), 0.04, len(raw))
    assert set(out[flags["nickname"]]) == {nick}
    assert not flags["nickname"][1::2].any()  # rows without an alternate are never changed


@pytest.mark.parametrize("q_d,q_i,q_t", [(0.0, 0.5, 0.5), (1.0, 0.5, 0.5), (0.2, 0.9, 0.9)])
def test_suffix_style_moves_in_either_direction(q_d, q_i, q_t):
    n = 4000
    rng = np.random.default_rng(3)
    raw = pd.Series([f"{WORDS[i % len(WORDS)]} {'AVENUE' if rng.random() < q_d else 'AVE'}"
                     for i in range(n)])
    dev = dict.fromkeys(stress.FEATURES, 0.0)
    r = stress.FieldRates(dev=dict(dev, long=q_d), inv=dict(dev, long=q_i), n_edits=(1, 0, 0),
                          ops={"insert": 1, "delete": 0, "substitute": 0, "transpose": 0},
                          punct=((".", 1.0),), case={"lower": 1.0})
    out, _ = run(raw, r)
    st = out.map(evaluate.suffix_style)
    got = (st == "long").sum() / st.isin(["long", "short"]).sum()
    assert within(got, q_t, n)


def test_match_check_pass_fail_and_exempt():
    def rows(group, rate, n=1000):
        return [{"split": "dev", "group": group, "field": "on", "feature": f, "n": n,
                 "k": int(rate[f] * n), "rate": rate[f]} for f in stress.FEATURES]
    dev = dict.fromkeys(stress.FEATURES, 0.0)
    inv = dict(dev, lowercase=0.30, punct=0.0)
    rates_df = pd.DataFrame(rows("dev", dev) + rows("invalid", inv))
    ok = pd.DataFrame(rows("corrupted", dict(dev, lowercase=0.305)))
    bad = pd.DataFrame(rows("corrupted", dict(dev, lowercase=0.10)))
    c_ok = stress.match_check(rates_df, ok, "measured").set_index("feature")
    c_bad = stress.match_check(rates_df, bad, "measured").set_index("feature")
    assert c_ok.loc["lowercase", "pass"] and not c_bad.loc["lowercase", "pass"]
    assert c_ok.loc["punct", "exempt"]  # invalid rate not above dev rate


@pytest.mark.parametrize("splits", [["test"], ["era_test"], ["dev", "test"]])
@pytest.mark.parametrize("stage", ["measure", "run", "report"])
def test_stress_refuses_test_splits(stage, splits):
    with pytest.raises(ValueError, match="refuses test splits"):
        stress.run_stress(stage, splits)
    with pytest.raises(ValueError):
        stress.check_splits(splits)


def test_tables_identical(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        (d / "t.csv").write_text("x\n1\n")
    assert stress.tables_identical(a, b)
    (b / "t.csv").write_text("x\n2\n")
    assert not stress.tables_identical(a, b)


def test_decide_is_mechanical():
    def pooled(drop, head):
        return pd.DataFrame({"level": ["clean", "measured", "2x"],
                             "pct_placed": [99.0, 99.0 - drop, 90.0],
                             "pct_headroom_literal": [0.0, head, 3.0],
                             "pct_headroom_name": [0.0, head, 3.0]})
    assert stress.decide(pooled(3.0, 1.5), True)["decision"] == "BUILD DeBERTa"
    assert stress.decide(pooled(3.0, 0.5), True)["decision"] == "DO NOT BUILD DeBERTa"
    assert stress.decide(pooled(1.5, 5.0), True)["decision"] == "DO NOT BUILD DeBERTa"
    assert stress.decide(pooled(2.0, 5.0), True)["drop_met"] is False   # strictly more than 2.0
    assert stress.decide(pooled(3.0, 1.5), False)["decision"].startswith("BLOCKED")
    assert config.STRESS_DROP_POINTS == 2.0 and config.STRESS_HEADROOM_POINTS == 1.0


def test_complete_suffix_only_when_unique():
    v = vocab()
    names = pd.Series(["HAWTHORNE", "CARLYLE AVENUE", "HAWTHORNE AVE"])  # first: 4 suffixes fit
    out = stress.complete_suffix(names, v)
    assert out.tolist()[1:] == ["CARLYLE AVENUE", "HAWTHORNE AVE"]
    assert out[0] == "HAWTHORNE"   # ambiguous completion: left alone
    v2 = v[v["name"] != "HAWTHORNE RD"]
    v2 = v2[~v2["name"].isin(["HAWTHORNE ST", "HAWTHORNE BLVD"])]
    assert stress.complete_suffix(pd.Series(["HAWTHORNE"]), v2).tolist() == ["HAWTHORNE AVE"]
