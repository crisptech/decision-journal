"""Calibration: how often stated confidence turns out right.

Pure functions over (confidence, outcome) pairs. No database, no clock, no printing,
so the arithmetic can be checked by hand. Exact fractions are used for every comparison
so that a gap of exactly 10 points is never misjudged by floating-point rounding.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction

MIN_GRADED = 10
MIN_BUCKET_N = 5
GAP_POINTS = 10
BUCKET_STARTS = (50, 60, 70, 80, 90)

SCORES = {"right": Fraction(1), "partly": Fraction(1, 2), "wrong": Fraction(0)}

OVERCONFIDENT = "overconfident"
UNDERCONFIDENT = "underconfident"
ABOUT_RIGHT = "about right"
TOO_FEW = "too few to judge"


@dataclass(frozen=True)
class Bucket:
    low: int
    n: int
    avg_confidence: float | None  # percent, e.g. 74.0
    hit_rate: float | None  # percent, e.g. 30.0
    verdict: str

    @property
    def label(self) -> str:
        return f"{self.low}-{self.low + 9}"


@dataclass(frozen=True)
class Calibration:
    graded: int
    ready: bool
    brier: float | None
    buckets: tuple[Bucket, ...]


def score_for(outcome: str) -> Fraction:
    """right = 1, partly = 1/2, wrong = 0."""
    try:
        return SCORES[outcome]
    except KeyError:
        raise ValueError(f"unknown outcome {outcome!r}") from None


def bucket_low(confidence: int) -> int:
    """The lower edge of the 10-point bucket holding ``confidence`` (50, 60, ... 90)."""
    if not BUCKET_STARTS[0] <= confidence <= BUCKET_STARTS[-1] + 9:
        raise ValueError(f"confidence {confidence} is outside 50 to 99")
    return confidence // 10 * 10


def brier_score(pairs: Iterable[tuple[int, str]]) -> float | None:
    """Mean of (confidence/100 - score)^2. Lower is better; None when there are no pairs."""
    total = Fraction(0)
    count = 0
    for confidence, outcome in pairs:
        forecast = Fraction(confidence, 100)
        total += (forecast - score_for(outcome)) ** 2
        count += 1
    if count == 0:
        return None
    return float(total / count)


def verdict_for(n: int, avg_confidence: Fraction, hit_rate: Fraction) -> str:
    """Compare hit rate with stated average, both in percent."""
    if n < MIN_BUCKET_N:
        return TOO_FEW
    gap = hit_rate - avg_confidence
    if gap < -GAP_POINTS:
        return OVERCONFIDENT
    if gap > GAP_POINTS:
        return UNDERCONFIDENT
    return ABOUT_RIGHT


def build_buckets(pairs: Iterable[tuple[int, str]]) -> tuple[Bucket, ...]:
    """One bucket per 10 points of stated confidence, always all five, in order."""
    groups: dict[int, list[tuple[int, Fraction]]] = {low: [] for low in BUCKET_STARTS}
    for confidence, outcome in pairs:
        groups[bucket_low(confidence)].append((confidence, score_for(outcome)))

    buckets: list[Bucket] = []
    for low in BUCKET_STARTS:
        items = groups[low]
        n = len(items)
        if n == 0:
            buckets.append(Bucket(low=low, n=0, avg_confidence=None, hit_rate=None, verdict=TOO_FEW))
            continue
        avg = Fraction(sum(confidence for confidence, _ in items), n)
        hit = Fraction(100) * sum((score for _, score in items), Fraction(0)) / n
        buckets.append(
            Bucket(
                low=low,
                n=n,
                avg_confidence=float(avg),
                hit_rate=float(hit),
                verdict=verdict_for(n, avg, hit),
            )
        )
    return tuple(buckets)


def summarize(pairs: Iterable[tuple[int, str]]) -> Calibration:
    """Full calibration, or a not-ready result below the MIN_GRADED gate."""
    rows = list(pairs)
    if len(rows) < MIN_GRADED:
        return Calibration(graded=len(rows), ready=False, brier=None, buckets=())
    return Calibration(
        graded=len(rows),
        ready=True,
        brier=brier_score(rows),
        buckets=build_buckets(rows),
    )


@dataclass(frozen=True)
class TagSummary:
    tag: str
    graded: int
    avg_confidence: float  # percent, e.g. 74.0
    hit_rate: float  # percent, e.g. 30.0
    verdict: str


def tag_summary(tag: str, pairs: Iterable[tuple[int, str]]) -> TagSummary:
    """Count, average stated confidence and hit rate for one tag's graded decisions.

    The verdict waits until a tag has MIN_GRADED graded decisions; before that it is TOO_FEW.
    """
    rows = list(pairs)
    n = len(rows)
    if n == 0:
        raise ValueError(f"tag {tag!r} has no graded decisions")
    avg = Fraction(sum(confidence for confidence, _ in rows), n)
    hit = Fraction(100) * sum((score_for(outcome) for _, outcome in rows), Fraction(0)) / n
    verdict = verdict_for(n, avg, hit) if n >= MIN_GRADED else TOO_FEW
    return TagSummary(tag=tag, graded=n, avg_confidence=float(avg), hit_rate=float(hit), verdict=verdict)


def _pct(value: float) -> str:
    return f"{value:.1f}%"


def insight_lines(calibration: Calibration) -> list[str]:
    """Plain-language sentences, one per bucket that has decisions in it."""
    lines: list[str] = []
    for bucket in calibration.buckets:
        if bucket.n == 0:
            continue
        head = f"{bucket.label}%: "
        if bucket.verdict == TOO_FEW:
            lines.append(f"{head}too few to judge yet ({bucket.n} graded, {MIN_BUCKET_N} needed).")
        elif bucket.verdict == OVERCONFIDENT:
            lines.append(
                f"{head}overconfident. You said {_pct(bucket.avg_confidence)} on average, "
                f"but your hit rate was {_pct(bucket.hit_rate)}."
            )
        elif bucket.verdict == UNDERCONFIDENT:
            lines.append(
                f"{head}underconfident. You said {_pct(bucket.avg_confidence)} on average, "
                f"but your hit rate was {_pct(bucket.hit_rate)}."
            )
        else:
            lines.append(
                f"{head}about right. You said {_pct(bucket.avg_confidence)} on average "
                f"and your hit rate was {_pct(bucket.hit_rate)}."
            )
    return lines
