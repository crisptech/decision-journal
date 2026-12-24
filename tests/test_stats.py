import pytest

from journal import stats
from journal.stats import Calibration

# Six fixed graded decisions, checked by hand.
#
#   confidence  outcome  forecast  score  (forecast - score)^2
#      70        right     0.70      1.0    (0.70 - 1.0)^2 = 0.0900
#      72        wrong     0.72      0.0    (0.72 - 0.0)^2 = 0.5184
#      74        wrong     0.74      0.0    (0.74 - 0.0)^2 = 0.5476
#      76        partly    0.76      0.5    (0.76 - 0.5)^2 = 0.0676
#      78        wrong     0.78      0.0    (0.78 - 0.0)^2 = 0.6084
#      90        right     0.90      1.0    (0.90 - 1.0)^2 = 0.0100
#
#   Brier sum = 1.8420, mean = 1.8420 / 6 = 0.307
#
#   Bucket 70-79 holds the first five: stated average (70+72+74+76+78)/5 = 74.0%,
#   hit rate (1 + 0 + 0 + 0.5 + 0) / 5 = 30.0%. Gap -44 points: overconfident.
#   Bucket 90-99 holds one decision: average 90.0%, hit rate 100.0%, too few to judge.
#   Buckets 50-59, 60-69 and 80-89 are empty.
SIX = [(70, "right"), (72, "wrong"), (74, "wrong"), (76, "partly"), (78, "wrong"), (90, "right")]


def test_brier_score_matches_hand_computation():
    assert stats.brier_score(SIX) == pytest.approx(0.307, abs=1e-12)


def test_bucket_counts_averages_and_hit_rates_match_hand_computation():
    buckets = {bucket.low: bucket for bucket in stats.build_buckets(SIX)}
    assert [bucket.low for bucket in buckets.values()] == [50, 60, 70, 80, 90]

    seventies = buckets[70]
    assert seventies.label == "70-79"
    assert seventies.n == 5
    assert seventies.avg_confidence == 74.0
    assert seventies.hit_rate == 30.0
    assert seventies.verdict == "overconfident"

    nineties = buckets[90]
    assert nineties.label == "90-99"
    assert nineties.n == 1
    assert nineties.avg_confidence == 90.0
    assert nineties.hit_rate == 100.0
    assert nineties.verdict == "too few to judge"

    for empty in (50, 60, 80):
        assert buckets[empty].n == 0
        assert buckets[empty].avg_confidence is None
        assert buckets[empty].hit_rate is None
        assert buckets[empty].verdict == "too few to judge"


def test_fewer_than_ten_graded_is_not_ready():
    calibration = stats.summarize(SIX)
    assert calibration == Calibration(graded=6, ready=False, brier=None, buckets=())
    assert stats.insight_lines(calibration) == []


def test_ten_graded_is_ready_at_the_gate():
    calibration = stats.summarize(SIX + [(80, "right")] * 4)
    assert calibration.ready is True
    assert calibration.graded == 10
    assert calibration.brier is not None


def test_always_saying_50_scores_quarter_on_right_or_wrong():
    pairs = [(50, "right"), (50, "wrong"), (50, "right"), (50, "wrong")]
    assert stats.brier_score(pairs) == pytest.approx(0.25, abs=1e-12)


def test_perfect_forecasts_score_near_zero():
    assert stats.brier_score([(99, "right")] * 10) == pytest.approx(0.0001, abs=1e-12)


def test_partly_counts_as_half_in_brier():
    assert stats.brier_score([(50, "partly")]) == 0.0
    assert stats.brier_score([(80, "partly")]) == pytest.approx(0.09, abs=1e-12)


def test_brier_of_nothing_is_none():
    assert stats.brier_score([]) is None


def test_score_values():
    assert stats.score_for("right") == 1
    assert stats.score_for("partly") == 0.5
    assert stats.score_for("wrong") == 0
    with pytest.raises(ValueError):
        stats.score_for("maybe")


@pytest.mark.parametrize(
    ("confidence", "low"),
    [(50, 50), (59, 50), (60, 60), (69, 60), (70, 70), (89, 80), (90, 90), (99, 90)],
)
def test_bucket_edges(confidence, low):
    assert stats.bucket_low(confidence) == low


@pytest.mark.parametrize("confidence", [49, 100])
def test_bucket_rejects_out_of_range(confidence):
    with pytest.raises(ValueError):
        stats.bucket_low(confidence)


def test_exactly_ten_points_below_is_about_right():
    # 5 decisions at 60%: right, right, partly, wrong, wrong -> hit rate 2.5 / 5 = 50%.
    # Gap is exactly -10 points, which the rule allows ("more than 10" is the trigger).
    pairs = [(60, "right"), (60, "right"), (60, "partly"), (60, "wrong"), (60, "wrong")]
    (bucket,) = [b for b in stats.build_buckets(pairs) if b.n]
    assert bucket.hit_rate == 50.0
    assert bucket.verdict == "about right"


def test_just_over_ten_points_below_is_overconfident():
    # 8 decisions, stated average (60*4 + 61*4) / 8 = 60.5%.
    # Four right and four wrong: hit rate 50%, gap -10.5 points.
    pairs = [(60, "right")] * 2 + [(60, "wrong")] * 2 + [(61, "right")] * 2 + [(61, "wrong")] * 2
    (bucket,) = [b for b in stats.build_buckets(pairs) if b.n]
    assert bucket.avg_confidence == 60.5
    assert bucket.hit_rate == 50.0
    assert bucket.verdict == "overconfident"


def test_gap_inside_ten_points_is_about_right():
    # Same 8 decisions, but one partly in place of a wrong: hit rate 56.25%, gap -4.25.
    pairs = [(60, "right")] * 2 + [(60, "wrong")] * 2 + [(61, "right")] * 2 + [(61, "partly")] + [(61, "wrong")]
    (bucket,) = [b for b in stats.build_buckets(pairs) if b.n]
    assert bucket.hit_rate == 56.25
    assert bucket.verdict == "about right"


def test_underconfident_when_hit_rate_is_well_above_stated():
    pairs = [(50, "right")] * 5
    (bucket,) = [b for b in stats.build_buckets(pairs) if b.n]
    assert bucket.hit_rate == 100.0
    assert bucket.verdict == "underconfident"


def test_under_five_decisions_gets_no_verdict():
    pairs = [(80, "wrong")] * 4
    (bucket,) = [b for b in stats.build_buckets(pairs) if b.n]
    assert bucket.n == 4
    assert bucket.verdict == "too few to judge"


def test_insight_lines_describe_each_populated_bucket():
    calibration = Calibration(
        graded=6, ready=True, brier=stats.brier_score(SIX), buckets=tuple(stats.build_buckets(SIX))
    )
    lines = stats.insight_lines(calibration)
    assert lines == [
        "70-79%: overconfident. You said 74.0% on average, but your hit rate was 30.0%.",
        "90-99%: too few to judge yet (1 graded, 5 needed).",
    ]
