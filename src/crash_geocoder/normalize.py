"""Street-name normalization.

`normalize()` is one pure function applied identically to raw crash strings and to CSCL
`full_street_name` values, so both sides land in the same canonical form.

Canonical form (CSCL style): uppercase A-Z / 0-9 tokens separated by single spaces, with
  * street types abbreviated: AVE ST BLVD RD PL DR PKWY EXPY BRG CT LN TER CIR CRES HWY TPKE SQ
    PLZ ALY, plus EXTENSION (CSCL spells it out; raw EXT/EXTN map to it) and RDWY (CSCL's ROADWAY)
  * pre-directionals and post-directionals abbreviated: E W N S  (`W 46 ST`, `CENTRAL PARK W`)
  * ordinals as bare numbers: `1ST` / `FIRST` -> `1`, `WEST 46TH STREET` -> `W 46 ST`
  * SAINT -> ST (`ST NICHOLAS AVE`), BEACH before a number -> BCH, MT -> MOUNT, FT -> FORT
  * punctuation removed (apostrophes dropped, other symbols become spaces)
  * EASTBOUND/WESTBOUND/NORTHBOUND/SOUTHBOUND -> EB/WB/NB/SB, trailing SOUTHWEST etc. -> SW
  * a trailing level/roadway qualifier after a bridge dropped (`VERRAZANO BRIDGE UPPER` ->
    `VERRAZANO BRG`, `WILLIAMSBURG BRIDGE OUTER ROADWAY` -> `WILLIAMSBURG BRG`)
  * a trailing RAMP dropped (`CROSS BRONX EXPRESSWAY RAMP` -> `CROSS BRONX EXPY`), so a ramp is
    located on its parent road
  * runs of 3+ single letters joined (`B Q E` -> `BQE`, `G C P` -> `GCP`)

Ambiguous tokens are resolved by position, not by string:
  * ST at index 0 is a saint, ST later is a street type. Both stay `ST`, so `ST JOHNS PL` and
    `ST JOHNS ST` are distinct and `SAINT JOHNS PLACE` equals `ST JOHNS PL`.
  * Type words (STREET, COURT, DRIVE, ...) are abbreviated only at index >= 1, so a name that
    starts with one (`COURT ST`, `DR M L KING JR EXPY`) is not mangled. AVENUE/AV at index 0 is the
    pre-type form (`AVENUE U` -> `AVE U`).
  * A leading directional word is abbreviated unless it is the whole name apart from one type
    word: `EAST RD`, `WEST AVE`, `NORTH ST` are real streets and keep the word.

Aliases (colloquial or renamed streets) are a separate table applied after `normalize()`.
"""

import csv
import math
import re
from functools import cache
from pathlib import Path

import pandas as pd

ALIAS_PATH = Path(__file__).parent / "data" / "street_aliases.csv"
RETIRED_PATH = Path(__file__).parent / "data" / "street_aliases_retired.csv"  # provenance only

# type words, applied at token index >= 1
SUFFIXES = {
    "AVENUE": "AVE", "AV": "AVE", "AVE": "AVE",
    "STREET": "ST", "STR": "ST", "STRT": "ST", "ST": "ST",
    "BOULEVARD": "BLVD", "BLVD": "BLVD", "BL": "BLVD",
    "ROAD": "RD", "RD": "RD",
    "PLACE": "PL", "PL": "PL",
    "DRIVE": "DR", "DRV": "DR", "DR": "DR",
    "PARKWAY": "PKWY", "PKWY": "PKWY", "PKY": "PKWY", "PY": "PKWY",
    "EXPRESSWAY": "EXPY", "EXPWY": "EXPY", "EXPY": "EXPY", "EXPRESSWY": "EXPY",
    "BRIDGE": "BRG", "BRG": "BRG", "BRDG": "BRG", "BR": "BRG",
    "COURT": "CT", "CT": "CT",
    "LANE": "LN", "LN": "LN",
    "TERRACE": "TER", "TER": "TER",
    "CIRCLE": "CIR", "CIR": "CIR",
    "CRESCENT": "CRES", "CRES": "CRES",
    "HIGHWAY": "HWY", "HWY": "HWY",
    "TURNPIKE": "TPKE", "TPKE": "TPKE",
    "SQUARE": "SQ", "SQ": "SQ",
    "PLAZA": "PLZ", "PLZ": "PLZ",
    "ALLEY": "ALY", "ALY": "ALY",
    "EXT": "EXTENSION", "EXTN": "EXTENSION", "EXTENSION": "EXTENSION",
    "ROADWAY": "RDWY", "RDWY": "RDWY",
}

DIRECTIONALS = {"EAST": "E", "WEST": "W", "NORTH": "N", "SOUTH": "S"}
# trailing only: PROSPECT PARK SOUTHWEST -> PROSPECT PARK SW (CSCL spelling)
TRAILING_COMPASS = {"NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW"}
# travel direction words at index >= 1: BELT PARKWAY EXIT 5 EASTBOUND -> ... EB (CSCL uses EB/WB/NB/SB)
BOUND = {"EASTBOUND": "EB", "WESTBOUND": "WB", "NORTHBOUND": "NB", "SOUTHBOUND": "SB"}
_ORD_ATTACHED = re.compile(r"\b(\d+)(?:ST|ND|RD|TH)\b")
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")
_LEVEL_WORDS = {"UPPER", "LOWER", "INNER", "OUTER"}
_LEVEL_NOUNS = {"LEVEL", "LVL", "DECK", "ROADWAY", "RDWY"}

_UNIT_ORD = {
    "FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5, "SIXTH": 6, "SEVENTH": 7,
    "EIGHTH": 8, "NINTH": 9, "TENTH": 10, "ELEVENTH": 11, "TWELFTH": 12, "THIRTEENTH": 13,
    "FOURTEENTH": 14, "FIFTEENTH": 15, "SIXTEENTH": 16, "SEVENTEENTH": 17, "EIGHTEENTH": 18,
    "NINETEENTH": 19,
}


def _ordinal_words(tokens: list[str]) -> list[str]:
    """FIRST -> 1, THIRD -> 3. A lone word is left alone (it needs a following type word)."""
    return [str(_UNIT_ORD[t]) if t in _UNIT_ORD and i + 1 < len(tokens) else t
            for i, t in enumerate(tokens)]


def _join_letter_runs(tokens: list[str]) -> list[str]:
    """`B Q E SERVICE RD` -> `BQE SERVICE RD`. Only runs of >= 3 single letters."""
    out: list[str] = []
    run: list[str] = []
    for t in [*tokens, "0"]:  # sentinel flushes the last run
        if len(t) == 1 and t.isalpha():
            run.append(t)
            continue
        out.extend(["".join(run)] if len(run) >= 3 else run)
        run = []
        out.append(t)
    return out[:-1]


@cache
def normalize(s: str | None) -> str:
    """Canonical form of one street string (raw crash string or CSCL name). Pure."""
    if s is None or (isinstance(s, float) and math.isnan(s)):
        return ""
    s = str(s).upper().replace("&", " AND ")
    s = re.sub(r"[’'`]", "", s)  # O'GORMAN -> OGORMAN
    s = _NON_ALNUM.sub(" ", s).strip()
    s = _ORD_ATTACHED.sub(r"\1", s)
    tokens = _ordinal_words(_join_letter_runs(s.split()))
    if not tokens:
        return ""

    out: list[str] = []
    n = len(tokens)
    for i, t in enumerate(tokens):
        if i == 0:
            if t in ("AVENUE", "AV"):
                t = "AVE"
            elif t == "SAINT":
                t = "ST"
            elif t in DIRECTIONALS and n > 1:
                rest = tokens[1:]
                only_type = len(rest) == 1 and SUFFIXES.get(rest[0]) is not None
                if not only_type:
                    t = DIRECTIONALS[t]
            elif t == "BEACH" and n > 1 and tokens[1].isdigit():
                t = "BCH"
            elif t == "MT" and n > 1:
                t = "MOUNT"
            elif t == "FT" and n > 1:
                t = "FORT"
        else:
            if t == "SAINT":
                t = "ST"
            elif i == n - 1 and t in DIRECTIONALS:
                t = DIRECTIONALS[t]
            elif i == n - 1 and t in TRAILING_COMPASS:
                t = TRAILING_COMPASS[t]
            elif t in BOUND:
                t = BOUND[t]
            elif t in SUFFIXES:
                t = SUFFIXES[t]
            elif t == "MT" and i < n - 1:
                t = "MOUNT"
            elif t == "FT" and i < n - 1:
                t = "FORT"
        out.append(t)

    # trailing bridge qualifier: BRG UPPER / BRG LOWER LEVEL / BRG OUTER ROADWAY -> BRG
    if len(out) >= 3 and out[-1] in _LEVEL_NOUNS and out[-2] in _LEVEL_WORDS and out[-3] == "BRG":
        out = out[:-2]
    elif len(out) >= 2 and out[-1] in _LEVEL_WORDS and out[-2] == "BRG":
        out = out[:-1]
    if len(out) >= 2 and out[-1] in ("RAMP", "RAMPS"):
        out = out[:-1]
    return " ".join(out)


def normalize_series(s: pd.Series) -> pd.Series:
    """`normalize` over a Series. Rules run once per unique value, not per row."""
    uniq = s.drop_duplicates()
    mapping = {u: normalize(u) for u in uniq}
    return s.map(mapping).astype("object")


# ------------------------------------------------------------------ aliases
ALIAS_SOURCES = ("invalid", "dev", "era_dev", "lion")
ALIAS_COLUMNS = ["alias", "target", "source", "evidence_n", "example_collision_id", "added"]


def load_alias_table(path: Path = ALIAS_PATH) -> pd.DataFrame:
    """The raw alias CSV as a DataFrame (all columns as strings except evidence_n)."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df["evidence_n"] = df["evidence_n"].astype(int)
    return df


def load_retired_table(path: Path = RETIRED_PATH) -> pd.DataFrame:
    """Aliases retired because LION names now cover them (same columns plus `retired`)."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df["evidence_n"] = df["evidence_n"].astype(int)
    return df


@cache
def _load_aliases(path: Path) -> dict[str, str]:
    with open(path, newline="") as f:
        return {r["alias"]: r["target"] for r in csv.DictReader(f)}


def load_aliases(path: Path = ALIAS_PATH) -> dict[str, str]:
    """alias (normalized) -> target (normalized CSCL name)."""
    return dict(_load_aliases(Path(path)))


def apply_aliases(canonical: str, aliases: dict[str, str] | None = None) -> str:
    """Map a normalized string to its curated target, or return it unchanged."""
    table = aliases if aliases is not None else _load_aliases(ALIAS_PATH)
    return table.get(canonical, canonical)
