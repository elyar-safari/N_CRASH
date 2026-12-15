from n_crash.chart_rounds import ChartTracker, multiplier_from_text


def test_chart_text_requires_only_a_multiplier():
    assert multiplier_from_text(" 1.52x ") == 152
    assert multiplier_from_text("27,30 ×") == 2730
    for text in ("1.5x", "1.52", "0.99x", "1.52x 1.33x", "3.25 CAD"):
        assert multiplier_from_text(text) is None


def trace(rows, tracker=None):
    tracker = tracker or ChartTracker()
    return [result for t, value, segment in rows
            if (result := tracker.sample(value, t, f"time {t}", segment)) is not None]


def test_chart_records_each_plateau_after_continuous_reset():
    sequence = [100, 107, 131, 152, 152, 152, None, 101, 106,
                109, 132, 152, 152, 152, None, 101, 115]
    results = trace([(i / 4, value, "segment") for i, value in enumerate(sequence)])
    assert len(results) == 2
    assert [row.hundredths for row in results] == [152, 152]
    assert results[0].first_seen == "time 0.0"
    assert results[0].plateau_seen == "time 0.75"


def test_chart_rejects_reset_without_plateau_or_after_sampling_gap():
    values = [100, 108, 129, 168, 101, 105]
    assert trace([(i / 4, value, "segment") for i, value in enumerate(values)]) == []

    values = [100, 108, 129, 168, 168, 168]
    prefix = [(i / 4, value, "segment") for i, value in enumerate(values)]
    assert trace(prefix + [(4, 101, "segment"), (4.25, 109, "segment")]) == []
    assert trace(prefix + [(1.5, 101, "next"), (1.75, 109, "next")]) == []
