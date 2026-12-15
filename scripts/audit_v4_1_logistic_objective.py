"""Verify benchmark logistic holdout and first-order evidence from the frozen regression archive."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import mpmath as mp
import numpy as np

from n_crash.research import decode_run
from n_crash.research_data import make_features, split_indices
from tests.test_v4_benchmark_replay import benchmark_rounds


def verify(regression):
    proof_path, = regression.glob("test_logistic_probabilities*/logistic-replay.json")
    proof = json.loads(proof_path.read_bytes())
    source = proof_path.with_name("benchmark.sqlite3").resolve()
    original = sha256(source.read_bytes()).hexdigest()
    assert original == proof["fixture_sha256_before"] == proof["fixture_sha256_after"]
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        db.row_factory = sqlite3.Row
        archive = decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (proof["run_id"],)).fetchone())

    rounds = benchmark_rounds()
    partitions = split_indices(rounds)[0]
    matrix = make_features(rounds, 2.)[0]
    labels = [int(round_.multiplier >= 2.) for round_ in rounds]
    model = archive["fitted_models"]["Logistic regression"]
    imputer = model["simpleimputer"]
    kept = [i for i,value in enumerate(imputer["fill"]) if value is not None]
    fill = [imputer["fill"][i] for i in kept]
    missing = np.isnan(matrix)
    prepared = np.column_stack((np.where(missing[:, kept], fill, matrix[:, kept]),
                                missing[:, imputer["missing_indicators"]])).astype(matrix.dtype)
    prepared -= model["standardscaler"]["mean"]
    prepared /= model["standardscaler"]["scale"]
    state = model["logisticregression"]
    settings, stop = state["optimization"]["settings"], state["optimization"]["stopping"]
    assert settings["solver"] == "lbfgs" and settings["C"]==state["c"] and settings["l1_ratio"]==0.
    assert stop["status"]=="completed_without_convergence_warning" and stop["iterations"]==state["iterations"]
    with mp.workdps(60):
        coef = mp.matrix([*state["coefficients"][0], state["intercept"][0]])
        coordinates = [[*map(mp.mpf,map(float,row)), mp.mpf(1)] for row in prepared]
        train = partitions["train"]
        coef_penalty = 1/(mp.mpf(state["c"])*len(train))

        def objective(parameters, *, gradient=False):
            result = mp.fsum(value*value for value in parameters[:-1])*coef_penalty/2
            derivative = [coef_penalty*value for value in parameters[:-1]]+[mp.mpf(0)]
            for index in train:
                row = coordinates[index]
                logit = mp.fdot(row, parameters)
                loss = max(logit, 0)+mp.log1p(mp.exp(-abs(logit)))-labels[index]*logit
                result += loss/len(train)
                if gradient:
                    residual = (1/(1+mp.exp(-logit))-labels[index])/len(train)
                    derivative = [value+residual*x for value,x in zip(derivative,row,strict=True)]
            return result, derivative

        value, gradient = objective(coef, gradient=True)
        direction = mp.matrix([mp.mpf((-1)**j)/(j+1) for j in range(len(coef))])
        step = mp.mpf("1e-10")
        numeric = (objective(coef+step*direction)[0]-objective(coef-step*direction)[0])/(2*step)
        derivative_error = abs(numeric-mp.fdot(gradient,direction))
        probabilities = [float(1/(1+mp.exp(-mp.fdot(coordinates[i],coef)))) for i in partitions["holdout"]]
        recorded = archive["holdout_replay"]["probabilities"]["Logistic regression"]
        output_error = max(abs(a-b) for a,b in zip(probabilities,recorded,strict=True))
        grad_max = max(map(abs,gradient))
    # A separate scalar reference bounds error with the archived binary32 preprocessing contract.
    assert grad_max <= settings["tol"] and derivative_error < 1e-17 and output_error < 1e-9, (
        float(grad_max), float(derivative_error), output_error)
    assert original == sha256(source.read_bytes()).hexdigest()
    return {"input_archive_sha256":original,"fit_rows":len(train),"holdout_rows":len(probabilities),
            "average_penalized_objective":float(value),"maximum_penalized_gradient":float(grad_max),
            "configured_tolerance":settings["tol"],"central_directional_derivative_error":float(derivative_error),
            "absolute_holdout_probability_error":output_error,"holdout_absolute_tolerance":1e-9,
            "iterations":stop["iterations"],"archive_unchanged":True}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regression",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    args.output.write_text(json.dumps(verify(args.regression), indent=2)+"\n",encoding="utf-8")
