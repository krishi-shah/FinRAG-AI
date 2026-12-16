"""Number extraction and matching, used to check that every figure in an answer comes from evidence.

Filings print "$383,285" in a table captioned "in millions", while an answer says "$383.3 billion". Matching
therefore allows a power of a thousand between the two, and allows for the rounding the answer shows.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

_SCALE_WORDS = {
    "thousand": 1e3,
    "k": 1e3,
    "million": 1e6,
    "mm": 1e6,
    "m": 1e6,
    "billion": 1e9,
    "bn": 1e9,
    "b": 1e9,
    "trillion": 1e12,
}

_NUM_RE = re.compile(
    r"(?P<cur0>\$)?(?P<neg>\()?(?P<sign>[-\u2212])?(?P<cur>\$)?\s?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<pct>%|percent\b)|\s?(?P<scale>thousand|million|billion|trillion|bn|mm)\b)?(?P<close>\))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedNumber:
    value: float  # with any scale word applied, sign included
    raw: str
    decimals: int  # digits shown after the decimal point
    scale: float  # 1 when no scale word
    is_percent: bool
    is_currency: bool

    @property
    def looks_like_year(self) -> bool:
        return (
            not self.is_percent
            and not self.is_currency
            and self.scale == 1
            and self.decimals == 0
            and 1990 <= abs(self.value) <= 2100
            and "," not in self.raw
        )

    @property
    def is_material(self) -> bool:
        """Whether a number in an answer is a figure that needs a source (not an Item number, a count or a year)."""
        if self.looks_like_year:
            return False
        return (
            self.is_percent
            or self.is_currency
            or self.scale > 1
            or self.decimals > 0
            or "," in self.raw
            or abs(self.value) >= 100
        )


def extract_numbers(text: str) -> list[ParsedNumber]:
    out: list[ParsedNumber] = []
    for m in _NUM_RE.finditer(text):
        num = m.group("num")
        # Skip digits glued to letters, such as "10-K", "Q3" or "FY2023".
        start = m.start("num")
        if start > 0 and text[start - 1].isalpha():
            continue
        if text[m.end("num") : m.end("num") + 2].lower().startswith("-k") or text[
            m.end("num") : m.end("num") + 2
        ].lower().startswith("-q"):
            continue
        value = float(num.replace(",", ""))
        decimals = len(num.split(".")[1]) if "." in num else 0
        scale = _SCALE_WORDS.get((m.group("scale") or "").lower(), 1.0)
        negative = bool(m.group("sign")) or (bool(m.group("neg")) and bool(m.group("close")))
        value = -value * scale if negative else value * scale
        out.append(
            ParsedNumber(
                value=value,
                raw=m.group(0).strip(),
                decimals=decimals,
                scale=scale,
                is_percent=bool(m.group("pct")),
                is_currency=bool(m.group("cur") or m.group("cur0")),
            )
        )
    return out


def matches(shown: ParsedNumber, candidate: float, rel_tol: float = 0.005) -> bool:
    """True if `shown` (as printed in an answer) is `candidate` rounded, up to a power of 1000. Sign is ignored
    because answers say "decreased 2.8%" for a value of -2.8."""
    a = abs(shown.value)
    for power in (1.0, 1e3, 1e6, 1e9, 1e-3, 1e-6, 1e-9, 100.0, 0.01):
        c = abs(candidate) * power
        if c == 0 and a == 0:
            return True
        rounding = 0.5 * (10**-shown.decimals) * shown.scale
        if abs(a - c) <= rounding + 1e-9 or (c and abs(a - c) / c <= rel_tol):
            return True
    return False


def supported_by(shown: ParsedNumber, sources: Sequence[str | float], rel_tol: float = 0.005) -> bool:
    for src in sources:
        if isinstance(src, (int, float)):
            if matches(shown, float(src), rel_tol):
                return True
            continue
        for n in extract_numbers(src):
            if matches(shown, n.value, rel_tol):
                return True
    return False
