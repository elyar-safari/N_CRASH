from contextlib import closing
from math import log
from threading import Thread

import mpmath as mp
import numpy as np
import pytest

from n_crash.formula_builder import Formula, inspect
from n_crash.storage import connect, initialize
from n_crash.v4_math import compute


def test_formula_families_against_50_digit_precision_reference():
    x = [0.25, .625, 1.5]
    functions = {"exp": mp.exp, "log": mp.log, "sin": mp.sin, "cos": mp.cos,
                 "sinh": mp.sinh, "cosh": mp.cosh, "tanh": mp.tanh}
    with mp.workdps(50):
        for name, reference in functions.items():
            result = inspect(Formula(name, name + "(x)"), x)
            expected = [float(reference(mp.mpf(value))) for value in x]
            assert result["values"] == pytest.approx(expected, rel=1e-12, abs=1e-12)
            assert result["latex"]
    fold = inspect(Formula("Constants folded", "x + (2*3)"), x)
    assert fold["simplified"] == "x + 6"
    real_domain = inspect(Formula("Log domain", "log(x)"), [-1, 0, 1])
    assert real_domain["values"] == [None, None, 0.]


def test_independent_statistics_for_known_alternation_and_disjoint_samples():
    n = 64
    alternating = compute("randomness", [1., 4.] * (n // 2), threshold=2., draws=24)["findings"]
    expected_correlations = [(-1)**lag * (n - lag) / n for lag in range(1, 11)]
    np.testing.assert_allclose(alternating["acf"], expected_correlations, atol=1e-12)
    expected_q = n * (n + 2) * sum(coefficient**2 / (n - lag)
                                  for lag, coefficient in enumerate(expected_correlations, 1))
    assert alternating["tests"]["Ljung–Box"]["effect"] == pytest.approx(expected_q)
    assert alternating["tests"]["Runs"]["effect"] == n - (1 + n / 2)
    permutation = alternating["tests"]["Lag-1 mutual information permutation"]["p"]
    assert 1 / 25 <= permutation <= 1
    assert permutation * 25 == round(permutation * 25)

    values = [1.] * 32 + [4.] * 32
    distribution = compute("distribution", values, draws=24)["findings"]
    assert distribution["chronological_comparisons"]["KS"]["statistic"] == 1.
    assert distribution["chronological_comparisons"]["Anderson–Darling"]["statistic"] > 0
    assert distribution["fits"]["pareto"]["parameters"][0] == pytest.approx(2 / log(4))
    assert compute("information", values, draws=24)["findings"]["jensen_shannon_bits"] == pytest.approx(1.)
    constant = compute("distribution", [2.] * 32, draws=24)["findings"]
    assert constant["median_bootstrap_95"] == [2., 2.]
    assert not constant["fits"] and not constant["chronological_comparisons"]


def test_sqlite_snapshot_allows_concurrent_background_commit(tmp_path):
    database = tmp_path / "capture.sqlite3"
    initialize(database)
    failures = []

    def write():
        try:
            with closing(connect(database)) as db, db:
                db.execute("INSERT INTO capture_sessions VALUES (1,'fixture','2025-01-01T11:00:00+00:00',NULL,'ended')")
        except Exception as error:
            failures.append(error)

    with closing(connect(database, read_only=True)) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM capture_sessions").fetchone()[0] == 0
        thread = Thread(target=write)
        thread.start()
        thread.join(5)
        assert not thread.is_alive() and not failures
        assert reader.execute("SELECT count(*) FROM capture_sessions").fetchone()[0] == 0
        reader.rollback()
        assert reader.execute("SELECT count(*) FROM capture_sessions").fetchone()[0] == 1


def test_archived_spectral_window_comparison_uses_the_saved_period(tmp_path):
    from n_crash import experiments
    from n_crash.v4_visuals import render_diagnostic

    store = tmp_path / "research.sqlite3"
    config = experiments.Configuration(synthetic="periodic", synthetic_count=128, draws=24)
    identifier = experiments.create(store, "Spectral window fixture", "spectral", config=config)
    experiments.request(store, identifier, "queued")
    assert experiments.run_one(store) == identifier
    archive = experiments.read(store, identifier)
    findings = archive["result"]["calculation"]["findings"]["round_index"]
    assert findings["peak_frequency"] == pytest.approx(1 / 16)
    assert len(findings["hann_psd"]) == len(findings["rectangular_psd"]) == len(findings["frequency"])
    image, caption = render_diagnostic(store, archive, "spectrum")
    assert image.startswith(b"\x89PNG") and "leakage" in caption
    assert experiments.read(store, identifier)["result_sha256"] == archive["result_sha256"]
