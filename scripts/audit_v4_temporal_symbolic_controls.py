"""Verify known temporal frequencies, a frozen break and symbolic domain controls."""

import argparse
from copy import deepcopy
from hashlib import file_digest
import json
from math import cos, exp, isclose, log, pi, sqrt
from pathlib import Path

import numpy as np

from n_crash import experiments, registry_lab_fixed, v4_verification
from n_crash.datasets import load_dataset
from n_crash.formula_builder import Formula, inspect, safe_equivalence
from n_crash.formula_library import COLUMNS
from n_crash.istanbul import istanbul
from n_crash.sequence_references import chronological_change_references, chronological_spectral_references
from n_crash.v4_diagnostics import chronological_diagnostics
from tests.test_registry_calendar import calendar_fixture


def temporal(output):
    capture, research, cohort = calendar_fixture(output, multiplier_at=lambda i:
        exp((.4 if i < 40 else 1.1) + .05*cos(2*pi*i/8)), days=14)
    with capture.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    frozen = load_dataset(research, cohort["id"])
    rounds = frozen[1]
    job = experiments.create(research, "Known period control", "spectral",
                             config=experiments.Configuration(synthetic="periodic", synthetic_count=512))
    experiments.request(research, job, "queued")
    assert experiments.run_one(research) == job
    archive = experiments.read(research, job)
    report = v4_verification.verify(research, job)
    assert report["passed"]
    fft = archive["result"]["calculation"]["findings"]["round_index"]
    assert fft["peak_frequency"] == 1/16
    peak_power = fft["rectangular_psd"][fft["frequency"].index(1/16)]
    assert isclose(peak_power, 512*.25**2/2, abs_tol=1e-10)

    # Use the first immutable session as a separate structural-break control.
    observations = [row for row in rounds if row.session == rounds[0].session]
    values = np.asarray([row.multiplier for row in observations])
    values.flags.writeable = False
    boundary = next(i for i, value in enumerate(values) if log(value) > .75)
    diagnostics = chronological_diagnostics(values, 199, 42)
    broken = diagnostics["change_point"]
    assert broken["candidate_boundary_after_round"] == boundary
    verified_break = chronological_change_references(values, broken, 199, 42, lambda: None)
    windows = chronological_spectral_references(values, diagnostics["spectral_leakage"], lambda: None)
    assert all(row["passed"] for row in verified_break) and windows["passed"]
    altered = deepcopy(broken)
    altered["candidate_boundary_after_round"] += 1
    assert not all(row["passed"] for row in chronological_change_references(values, altered, 199, 42, lambda: None))

    wavelet = registry_lab_fixed.production_matrix(rounds, 2., lambda: None)
    wavelet_ref = registry_lab_fixed.reference_matrix(rounds, lambda: None)
    used = [COLUMNS.index(name) for name in ("haar_detail_4", "haar_detail_8")]
    assert np.allclose(wavelet[:, used], wavelet_ref[:, used], atol=2e-7, rtol=2e-7, equal_nan=True)
    # Finding an exactly full window makes the orientation of the production contrast explicit.
    i = boundary+5
    assert all(row.available < rounds[i].start for row in rounds[i-8:i])
    logs = [log(row.multiplier) for row in rounds[i-8:i]]
    manual = [(sum(logs[-2:]) - sum(logs[-4:-2])) / (2*sqrt(2)),
              (sum(logs[-4:]) - sum(logs[:4])) / 8]
    assert np.allclose(wavelet[i, used], manual, atol=2e-7, rtol=2e-7)
    with capture.open("rb") as stream:
        assert before == file_digest(stream, "sha256").hexdigest()
    assert load_dataset(research, cohort["id"]) == frozen
    before_istanbul_midnight = "2025-06-01T20:59:59+00:00"
    after_istanbul_midnight = "2025-06-01T21:00:00+00:00"
    return {"capture_sha256": before, "cohort_sha256": cohort["fingerprint"],
            "periodic_result_sha256": archive["result_sha256"], "fft_peak": fft["peak_frequency"],
            "rectangular_peak_power": peak_power, "break": broken, "forged_break_rejected": True,
            "haar_coordinates": int(np.isfinite(wavelet[:, used]).sum()),
            "istanbul_dates": [istanbul(timestamp).date().isoformat() for timestamp in
                               (before_istanbul_midnight, after_istanbul_midnight)]}


def symbolic():
    def control(text, expected_guarded, *, mode="ordinary"):
        sample = (-2., -1., 0., 1., 2.)
        result = inspect(Formula("Synthetic domain control", text, mode=mode), sample)
        assert result["guarded"] == expected_guarded
        return {"expression": text, "mode": mode, "guarded": result["guarded"], "domain": result["real_domain"]}

    examples = [
        control("sqrt(x)", [True, True, False, False, False]),
        control("log1p(x)", [True, True, False, False, False]),
        control("asin(x)", [True, False, False, False, True]),
        control("(x^2 - 1)/(x - 1)", [False, False, False, True, False]),
        control("where_lt(x, 0, sqrt(-x), log1p(x))", [False]*5),
        control("x/(x - 1)", [False, False, False, True, False], mode="protected"),
    ]
    poly = Formula("Expanded", "x^2 + 2*x + 1")
    assert safe_equivalence(poly, Formula("Factored", "(x+1)^2"))["established"]
    assert not safe_equivalence(Formula("Has a hole", "(x^2-1)/(x-1)"),
                                Formula("Everywhere", "x+1"))["established"]
    assert not safe_equivalence(Formula("Precision control", "1.000000000001*x"),
                                Formula("Precision baseline", "x"))["established"]
    return {"domain_controls": examples, "equivalent_polynomial": True,
            "removable_hole_preserved": True, "different_coefficients_rejected": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for capture and evidence")
    output = parser.parse_args().output
    output.mkdir(parents=True)
    audit = {"temporal": temporal(output), "symbolic": symbolic()}
    assert audit["temporal"]["istanbul_dates"][0] != audit["temporal"]["istanbul_dates"][1]
    (output / "temporal-symbolic-controls.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
