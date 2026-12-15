"""Independent exact-bytecode references for direct fits and dependence calculations."""

import argparse
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
import sys

import mpmath as mp
import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_1_release_solvers import assert_rejected, within


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def central(objective, x):
    step = mp.mpf("1e-25")
    return (objective(x + step) - objective(x - step)) / (2 * step)


def distribution_controls():
    from n_crash.fitted_replay import state_kernel, verify_formula_optimizer
    from n_crash.formula_library import LIBRARY, fit_method

    cases = ((1., 1., 1.25, 1.5, 2., 3., 9.), (1., 1.0001, 1.005, 4., 70., 1e5))
    rows = []
    for values in cases:
        y = np.array(values)
        y.flags.writeable = False
        empty = np.empty((len(y), 0))
        observed = [mp.mpf(x) for x in values]
        for name in ("distribution", "likelihood"):
            method = next(item for item in LIBRARY if item.kind == name)
            fitted = fit_method(method, empty, empty, y, 42)
            state = json.loads(json.dumps(fitted.parameters))
            verify_formula_optimizer(name, fitted.convergence, state, len(y))
            saved, flags = fitted.predict(empty, empty)
            scorer, _ = state_kernel(method, state, ())
            np.testing.assert_array_equal(saved, scorer(empty, empty))
            assert not flags.any()
            n = len(y)
            if name == "distribution":
                logs = list(map(mp.log, observed))
                location = mp.fsum(logs) / n
                spread = mp.sqrt(mp.fsum((v - location)**2 for v in logs) / n)
                actual_mean, actual_spread = mp.log(state["scale"]), mp.mpf(state["shape"])

                def cost(mu, sigma):
                    return n * mp.log(sigma) + mp.fsum((v - mu)**2 for v in logs) / (2 * sigma**2) + mp.fsum(logs) + n * mp.log(2 * mp.pi)/2

                gradients = (mp.fsum(actual_mean - v for v in logs) / actual_spread**2,
                             n / actual_spread - mp.fsum((v-actual_mean)**2 for v in logs) / actual_spread**3)
                numeric = (central(lambda mu: cost(mu, actual_spread), actual_mean),
                           central(lambda sigma: cost(actual_mean, sigma), actual_spread))
                assert cost(location, spread) < cost(location + mp.mpf(".01"), spread)
                delta = max(abs(location - actual_mean), abs(spread - actual_spread))
                exact = mp.exp(location)
                altered = dict(state, shape=0.)
            else:
                total = mp.fsum(v - 1 for v in observed)
                scale = total / n
                actual_scale = mp.mpf(state["scale"])

                def cost(value):
                    return n * mp.log(value) + total / value

                gradients = (n / actual_scale - total / actual_scale**2,)
                numeric = (central(cost, actual_scale),)
                assert cost(scale) < cost(scale * mp.mpf("1.01"))
                delta = abs(scale - actual_scale) / scale
                exact = 1 + mp.log(2) * scale
                altered = dict(state, scale=0.)
            assert_rejected(lambda: state_kernel(method, altered, ()), "outside their domain")
            assert_rejected(lambda: verify_formula_optimizer(name, fitted.convergence, dict(state, scale=state["scale"] * 2),
                                                             len(y)), "conflicts with the fitted state")
            rows.append({"method": method.name, "training_rows": n, "maximum_input": max(values),
                         "parameter_error": within(delta, "2e-14"),
                         "stationarity_max_abs": within(max(map(abs, gradients)), "3e-13"),
                         "central_gradient_max_delta": within(max(abs(a-b) for a,b in zip(gradients,numeric,strict=True)), "2e-44"),
                         "point_replay_relative_delta": within(max(abs(exact - p) / exact for p in saved), "2e-14"),
                         "archive_parameter_domain_checked": True, "modified_parameter_digest_rejected": True})
    return rows


def pacf_controls():
    from n_crash.research_statistics import statistical_report

    cases = (np.ones(81), 2. + .5*np.sin(np.arange(91)*.24) + .1*np.cos(np.arange(91)*1.72),
             1. + np.exp(np.linspace(-9, 6, 120)))
    evidence = []
    for values in cases:
        values.flags.writeable = False
        saved = statistical_report(values, 2., draws=7)
        original = [mp.log(float(y)) for y in values]
        center = mp.fsum(original) / len(original)
        x = [value - center for value in original]
        energy = mp.fsum(a*a for a in x)
        if not energy:
            assert saved["acf"] == saved["pacf"] == [None]*10
            evidence.append({"rows": len(x), "constant_unavailable": True})
            continue
        acf = [mp.mpf(1)] + [mp.fsum(a*b for a,b in zip(x[k:],x[:-k],strict=True)) / energy for k in range(1,11)]
        predictions, gradient_errors = [], []
        for lag in range(1, 11):
            # The correlation matrix defines an autocorrelation quadratic, solved by independent high-precision Cholesky.
            design = mp.matrix([[acf[abs(a-b)] for b in range(lag)] for a in range(lag)])
            rhs = mp.matrix(acf[1:lag+1])
            solution = mp.cholesky_solve(design, rhs)
            predictions.append(solution[lag - 1])
            gradient_errors.append(max(map(abs, design*solution - rhs)))
        evidence.append({"rows": len(x), "lags": len(predictions), "acf_abs": within(max(abs(a-b) for a,b in zip(acf[1:],saved["acf"],strict=True)), "3e-14"),
                         "pacf_abs": within(max(abs(a-b) for a,b in zip(predictions,saved["pacf"],strict=True)), "3e-12"),
                         "objective_gradient_abs": within(max(gradient_errors),"1e-69")})
    return evidence


def ridge_reference(design, truth, unseen, state, expected):
    from n_crash.formula_library import TINY

    columns = [[mp.mpf(float(v)) for v in col] for col in design.T]
    centers = [median(col) for col in columns]
    n = len(truth)
    means = [mp.fsum(col)/n for col in columns]
    scales = [mp.sqrt(mp.fsum((v-mu)**2 for v in col)/n) for col,mu in zip(columns,means,strict=True)]
    scales = [value if value >= TINY else mp.mpf(1) for value in scales]
    normalized = mp.matrix([[mp.mpf(1), *((v-mu)/scale for v,mu,scale in zip(row,means,scales,strict=True))]
                            for row in zip(*columns, strict=True)])
    log_response = state["response"] == "log"
    response = mp.matrix([mp.log(float(value)) if log_response else mp.mpf(float(value)) for value in truth])
    weights = mp.diag([0, *[1]*len(columns)])
    reference = mp.cholesky_solve(normalized.T*normalized + weights, normalized.T*response)
    coefficients = [mp.mpf(value) for value in state["coefficients"]]
    intercept = state["intercept"] + mp.fsum(beta*mu for beta,mu in zip(coefficients,means,strict=True))
    actual = mp.matrix([intercept, *(beta*s for beta,s in zip(coefficients,scales,strict=True))])

    def cost(param):
        errors = normalized*param - response
        return (mp.fsum(x*x for x in errors) + (param.T*weights*param)[0])/2

    stationarity = normalized.T*(normalized*actual-response) + weights*actual
    perturb = mp.matrix(len(reference), 1)
    perturb[1] = 1
    gradient_delta = abs(stationarity[1] - central(lambda delta: cost(actual + delta*perturb), 0))
    predictions = []
    for row in unseen:
        normalized_row = [(mp.mpf(float(x))-mu)/s for x,mu,s in zip(row,means,scales,strict=True)]
        value = reference[0] + mp.fsum(x*reference[k] for k,x in enumerate(normalized_row,1))
        predictions.append(max(1, mp.exp(value) if log_response else value))
    return {"training_rows": n, "holdout_rows":len(unseen), "variables":len(columns),
            "raw_design_rank": int(np.linalg.matrix_rank(design)), "unit_penalty_verified": True,
            "constant_columns": sum(max(col)==min(col) for col in columns), "source_median_finite": all(mp.isfinite(x) for x in centers),
            "parameters_abs": within(max(abs(a-b) for a,b in zip(actual,reference,strict=True)), "2e-10"),
            "objective_delta": within(abs(cost(actual)-cost(reference)), "2e-16"),
            "per_row_stationarity_abs": within(max(map(abs,stationarity))/n, "2e-11"),
            "central_gradient_abs": within(gradient_delta,"2e-44"),
            "holdout_abs": within(max(abs(a-b) for a,b in zip(predictions,expected,strict=True)), "2e-9")}


def ridge_controls(directory):
    from n_crash import experiments, registry_calendar, registry_eval, registry_features, temporal_ablation
    from n_crash.datasets import load_dataset
    from n_crash.formula_lab import imputation, impute
    from n_crash.research_control import ResearchCancelled
    from n_crash.v4_reports import export
    from n_crash.v4_verification import verify
    from tests.test_registry_calendar import calendar_fixture

    capture, research, dataset = calendar_fixture(directory, days=6)
    digest = file_sha(capture)
    _, rounds = load_dataset(research, dataset["id"])
    rounds = tuple(rounds)
    cancelled = Event()
    cancelled.set()
    config = experiments.Configuration(draws=20, size=16)
    assert_rejected(lambda: temporal_ablation.evaluate(rounds, config, cancel=cancelled), "cancelled", ResearchCancelled)

    def archived(method, settings, name):
        job = experiments.create(research, name, method, dataset=dataset["id"], config=settings)
        experiments.request(research, job, "queued")
        assert experiments.run_one(research) == job
        proof = verify(research, job)
        assert proof["passed"], [ref for ref in proof["references"] if not ref.get("passed")]
        reopened = experiments.read(research, job)
        assert reopened["experiment"]["state"] == "verified" and reopened["result_sha256"] == proof["result_sha256"]
        target = directory/(name+".json")
        export(research, job, target)
        assert json.loads(target.read_bytes())["result_sha256"] == reopened["result_sha256"]
        return reopened["result"]["calculation"], reopened["result_sha256"], file_sha(target)

    ablation, archive, export_sha = archived(temporal_ablation.METHOD, config, "calendar-ablations")
    arms = ablation["findings"]["arms"]
    inputs, target, split, _, _ = temporal_ablation.prepare(rounds, lambda: None)
    direct = {}
    for arm, (_, x, unseen, _, _, _) in inputs.items():
        direct[arm] = ridge_reference(x, target[split["train"]], unseen, arms[arm]["parameters"], arms[arm]["estimates"])
    assert {arm for arm, row in arms.items() if row["status"]=="Unavailable"} == {"C","F","G","H"}

    formulas = ((registry_features.POINT,"1"), *tuple((key,"1") for key in registry_calendar.AFFINE_MODELS))
    settings = registry_eval.Configuration(formulas, evaluation_version=registry_eval.AFFINE_CALENDAR_VERSION,
                                          feature_groups=("multipliers","calendar"))
    registry, receipt, registry_export = archived(registry_eval.METHOD, settings, "registry-ridge")
    from n_crash.registry_history import groups
    rows = groups({"result":{"calculation":registry}})["multiplier"]["candidates"]
    prepared = registry_features.Prepared(rounds, None)
    design, _ = prepared.design(settings.feature_groups)
    matrix = registry_calendar.fit_matrix(rounds, settings, lambda: None, include_affine=True)
    for row in rows:
        name = row["live_key"]
        raw = design if name == registry_features.POINT else registry_calendar.selected(registry_calendar.METHODS[name],matrix)
        fill = imputation(raw[prepared.train])
        x, unseen = impute(raw[prepared.train],fill), impute(raw[prepared.holdout],fill)
        direct[name] = ridge_reference(x, prepared.target[prepared.train], unseen, row["parameters"], row["holdout"]["point_estimates"])
        assert row["holdout"]["protection_flags"] == [False]*len(unseen)
        if name != registry_features.POINT:
            forged = deepcopy(row)
            forged["parameters"]["intercept"] += 1.
            assert_rejected(lambda: registry_calendar.verify_ridge(forged, x, np.log(prepared.target[prepared.train]),
                                                                   registry_calendar.METHODS[name].kind), "archive")
    assert file_sha(capture) == digest
    return {"checks":direct, "immutable_capture_sha256":digest, "ablation_archive_sha256":archive,
            "registry_archive_sha256":receipt,"export_sha256":[export_sha,registry_export], "betting_arms_unavailable":True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--exports",type=Path)
    args=parser.parse_args()
    identity=json.loads(args.identity.read_bytes())
    exe=Path(identity["executable"])
    assert file_sha(exe)==identity["executable_sha256"]
    loader=FrozenProject(exe)
    sys.meta_path.insert(0,loader)
    mp.mp.dps=75
    with TemporaryDirectory(prefix="ncrash-remaining-") as directory:
        result={"fixed_location": distribution_controls(), "pacf": pacf_controls(), "ridge":ridge_controls(Path(directory))}
        if args.exports:
            args.exports.mkdir(exist_ok=False)
            for name in ("calendar-ablations.json", "registry-ridge.json"):
                copyfile(Path(directory) / name, args.exports / name)
    result.update(executable_sha256=identity["executable_sha256"], reference_digits=mp.mp.dps,
                  exact_project_modules=sorted(loader.loaded))
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
