"""Check model-selection eligibility under fixed numerical and cancellation controls."""

import argparse
from itertools import product
import json
from pathlib import Path
from threading import Event
from unittest.mock import patch

import numpy as np
import mpmath as mp
from scipy.optimize import OptimizeResult

from n_crash import observation_likelihood as model
from n_crash.research_control import ResearchCancelled


def operating_limits():
    names = model.CANDIDATES
    edges = np.log(np.arange(model.LEFT_BIN, model.RIGHT_BIN+1)/model.RESOLUTION)
    with mp.workdps(65):
        knots = [-mp.inf, *(mp.log(mp.mpf(code)/model.RESOLUTION)
                            for code in range(model.LEFT_BIN, model.RIGHT_BIN+1)), mp.inf]

        def component_tail(z, family):
            if family == model.MODELS[0]:
                half = mp.betainc(mp.mpf("2.5"), mp.mpf(".5"), 0, 5/(5+z*z), regularized=True)/2
                return half if z >= 0 else 1-half
            return mp.erfc(z/mp.sqrt(2))/2

        corners = 0
        quantiles, log_probabilities = [], []
        maximum_log_error = maximum_quantile_error = 0.
        for name in names:
            for parameters in product(*model.SETTINGS[name]["bounds"]):
                corners += 1
                params = list(map(mp.mpf, parameters))
                if name == model.MODELS[1]:
                    location, gap, log_left, log_right, weight = params
                    components = ((weight,location,mp.exp(log_left)),(1-weight,location+gap,mp.exp(log_right)))
                else:
                    mean, scale = params
                    components = ((1,mean,mp.exp(scale)),)
                archived = model.log_bins(edges, parameters, name)
                assert np.isfinite(archived).all() and abs(np.logaddexp.reduce(archived)) < 2e-12
                log_probabilities.extend(map(float,archived))
                for left,right,observed in zip(knots[:-1],knots[1:],archived,strict=True):
                    terms = []
                    for weight,location,scale in components:
                        lo,hi=(left-location)/scale,(right-location)/scale
                        prob = (component_tail(lo,name)-component_tail(hi,name) if lo >= 0
                                else component_tail(-hi,name)-component_tail(-lo,name))
                        terms.append(weight*prob)
                    expected = mp.log(mp.fsum(terms))
                    maximum_log_error=max(maximum_log_error,abs(float(expected)-observed))
                fitted = model.fitted_summary(name, parameters)["quantiles"]
                assert 0 < fitted[0] < fitted[1] < fitted[2]
                quantiles.extend(fitted)
                for probability,value in zip(model.QUANTILES,fitted,strict=True):
                    cdf=mp.fsum(weight*component_tail((location-mp.log(value))/scale,name)
                               for weight,location,scale in components)
                    maximum_quantile_error=max(maximum_quantile_error,float(abs(cdf-probability)))
        assert corners==40 and maximum_log_error<3e-9 and maximum_quantile_error<1e-10
    return {"constraint_corners":corners,"quantiles":len(quantiles),"log_masses":len(log_probabilities),
            "maximum_log_mass_error":float(maximum_log_error),"maximum_quantile_cdf_error":maximum_quantile_error,
            "minimum_log_mass":min(log_probabilities),"minimum_quantile":min(quantiles),"maximum_quantile":max(quantiles)}


def verify():
    _, fixtures = model.instruments(161803, 400)
    data = fixtures[model.MODELS[1]]
    digest = model.digest(data)
    original = model.minimize

    def restricted(objective, start, **options):
        return original(objective, start, **{**options, "options": {**options["options"], "maxiter": 1}})

    with patch.object(model, "minimize", restricted):
        limited = model.fit_joint(model.MODELS[1], data, diagnostics=True)
    attempts = limited["optimization"]["attempts"]
    assert limited["status"] == "no_verified_interior_fit" and all(
        not row["eligible"] and not row["converged"] and row["iterations"] == 1 and "backend_stopped" in row["rejected_for"]
        for row in attempts)

    def nonfinite(_objective, start, **_options):
        return OptimizeResult(x=np.asarray(start), fun=float("nan"), jac=np.full(len(start), np.nan),
                              nit=0, nfev=1, status=2, success=False)

    with patch.object(model, "minimize", nonfinite):
        failed = model.fit_joint(model.MODELS[1], data, diagnostics=True)
    assert failed["status"] == "no_verified_interior_fit"
    assert all(row["objective"] is None and "nonfinite_result" in row["rejected_for"]
               for row in failed["optimization"]["attempts"])
    json.dumps(failed, allow_nan=False)

    cancel = Event()
    calls = 0

    def interrupted(objective, start, **options):
        def observe(values):
            nonlocal calls
            value = objective(values)
            calls += 1
            cancel.set()
            return value
        return original(observe, start, **options)

    try:
        with patch.object(model, "minimize", interrupted):
            model.fit_joint(model.MODELS[1], data, cancel=cancel, diagnostics=True)
    except ResearchCancelled:
        assert calls == 1
    else:
        raise AssertionError("The requested in-solver cancellation did not stop the fit.")
    assert model.digest(data) == digest
    edges = np.log(np.arange(model.LEFT_BIN,model.RIGHT_BIN+1)/model.RESOLUTION)
    histogram = np.zeros(len(edges)+1,dtype=np.int64)
    histogram[1:7] = (10,20,30,20,10,10)
    before = histogram.tobytes()
    overlap = model.mixture_diagnostics(edges,histogram,[.3,.04,-.2,-.2,.5])
    missing = model.mixture_diagnostics(edges,histogram,[.3,2.4,-1.,-2.,.6])
    assert overlap["nearly_indistinguishable"] and not overlap["low_component_support"]
    assert missing["low_component_support"] and not missing["nearly_indistinguishable"]
    assert histogram.tobytes()==before
    return {"input_sha256": digest, "records": len(data), "one_iteration_attempts": attempts,
            "injected_nonfinite_result": failed, "in_solver_cancellation_after_objective_calls": calls,
            "overlapping_components":overlap,"unsupported_component":missing,"operating_limits":operating_limits()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(verify(), allow_nan=False, indent=2) + "\n", encoding="utf-8")
