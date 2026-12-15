"""Check the existing discrete symbolic and nested Phase 2 optimizer objectives."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from math import exp, fsum, isfinite, sqrt
from pathlib import Path
from statistics import median
import sys
from threading import Event

import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject


def structure_cost(tree):
    op, *args = tree
    if op in ("const", "var"):
        return 1
    return (2 if op in ("pow", "log", "exp", "sin", "cos") else 1) + sum(map(structure_cost, args))


def reference_trial(tree, folds):
    from n_crash.discovery_archive import scalar_value

    def convert(x):
        return [scalar_value(tree, {"x": float(value), "z": float(other)}) for value, other in x]

    errors, fitted = [], []
    for training, target, scoring, actual in folds:
        a, b = convert(training), convert(scoring)
        if any(sum(flag for _, flag in values) / len(values) > .01 for values in (a, b)):
            return None, fitted
        x = [value for value, _ in a]
        center = median(x)
        mean = fsum(x)/len(x)
        scale = max(sqrt(fsum((v-mean)**2 for v in x)/len(x)), 1e-12)
        z = [(v-center)/scale for v in x]
        sorted_y = sorted(map(float,target))
        index = .95*(len(target)-1)
        position = int(index)
        cap = sorted_y[position] + (index-position)*(sorted_y[min(position+1,len(target)-1)]-sorted_y[position])
        clipped = [min(float(y),cap) for y in target]
        mean_z = fsum(z)/len(z)
        mean_y = fsum(clipped)/len(z)
        cov = fsum((a-mean_z)*(b-mean_y) for a,b in zip(z,clipped,strict=True))/len(z)
        slope = cov / ((fsum((a-mean_z)**2 for a in z)/len(z)+.02)*scale)
        bias = median(float(y)-slope*a for a,y in zip(x,target,strict=True))
        misses = [abs(float(y)-max(1.,bias+slope*v)) for (v,_),y in zip(b,actual,strict=True)]
        errors.extend(misses)
        fitted.append((bias,slope,fsum(misses)/len(misses)))
    return fsum(errors)/len(errors) + .001*structure_cost(tree), fitted


def symbolic_scope():
    from n_crash.formula_lab import Configuration, Control, FormulaTimeout
    from n_crash.formula_search import ranked_expressions
    from n_crash.model_provenance import state_digest
    from n_crash.research_control import ResearchCancelled

    x = np.linspace(-.875, 1.875, 80)
    z = np.linspace(.125, 1.25, 80)[::-1] + np.sin(np.arange(80))*.05
    matrix = np.column_stack((x,z))
    response = 2. + .45*x + .3*z**2
    matrix.flags.writeable = response.flags.writeable = False
    folds = ((matrix[:32], response[:32],matrix[32:48],response[32:48]),
             (matrix[:48], response[:48],matrix[48:72],response[48:72]))
    source = state_digest([matrix.tolist(),response.tolist()])
    results = {}
    configurations = ("Differential evolution","Bayesian","Optuna")
    for algorithm in configurations:
        config = Configuration(optimizer=algorithm, candidates=30, finalists=4, seconds=15, workers=1)
        first = {}
        finalists, attempts, distinct = ranked_expressions(folds,config,Control(15),columns=("x","z"),receipt=first)
        second = {}
        rerun = ranked_expressions(folds,config,Control(15),columns=("x","z"),receipt=second)
        assert rerun == (finalists,attempts,distinct) and first["trials"] == second["trials"]
        settings = first["optimization"]["settings"]
        stopping = first["optimization"]["stopping"]
        assert settings["candidate_limit"] == 30 and attempts <= 30
        assert stopping["trials_sha256"] == state_digest(first["trials"]) and len(first["trials"])==attempts
        assert stopping["status"] in ("backend_terminated","proposal_budget_completed","candidate_limit")
        deltas = []
        finite_trials = []
        for record in first["trials"]:
            result, states = reference_trial(record["tree"],folds)
            if result is None or record["objective"] is None:
                assert result is None and record["objective"] is None
            else:
                deltas.append(abs(result-record["objective"]))
                if record["distinct"]:
                    finite_trials.append((result, structure_cost(record["tree"]), repr(record["tree"]), record["tree"]))
            for archived, reference in zip(record["fold_fits"],states,strict=True):
                deltas.extend(abs(archived[key]-value) for key,value in zip(("intercept","slope","mae"),reference,strict=True))
        assert deltas and max(deltas) < 2e-10
        if algorithm == "Differential evolution":
            optimizer = first["optimizer_result"]
            assert settings["polish"] is False and optimizer["iterations"] <= settings["maxiter"]
            assert settings["bounds"][0] <= optimizer["best_point"][0] <= settings["bounds"][1]
        else:
            assert settings["direction"] == "minimize"
            assert settings["sampler"] == ("TPE" if algorithm == "Bayesian" else "random")
            proposals = first["optimizer_result"]["proposals"]
            assert len(proposals) == settings["proposal_budget"]
            assert all(type(row["parameters"]["expression_index"]) is int and isfinite(row["objective"]) for row in proposals)
            assert all(0 <= row["parameters"]["expression_index"] < 2 + 2*6 + 3*7 for row in proposals)
        assert set(map(repr,finalists)) <= {repr(row[3]) for row in finite_trials}
        results[algorithm] = {"attempts":attempts, "unprotected_unique_trials":len(finite_trials),
                              "scope_stop":stopping["status"], "fit_and_objective_max_abs_difference":max(deltas),
                              "settings":settings, "same_seed_reproduced":True}
    cancel = Event()
    def stop(detail):
        cancel.set()
    evidence = {}
    try:
        ranked_expressions(folds,Configuration(optimizer="Differential evolution"),Control(10,progress=stop,cancel=cancel),
                           columns=("x","z"),receipt=evidence)
    except ResearchCancelled:
        assert evidence["optimization"]["stopping"]["status"]=="interrupted"
        assert evidence["trials"]
    else:
        raise AssertionError("Symbolic cancellation did not reach a checkpoint.")
    evidence = {}
    try:
        ranked_expressions(folds, Configuration(), Control(0), columns=("x","z"), receipt=evidence)
    except FormulaTimeout:
        assert not evidence["trials"] and evidence["optimization"]["stopping"]["status"] == "interrupted"
    else:
        raise AssertionError("An expired symbolic search accepted more work.")
    assert source == state_digest([matrix.tolist(),response.tolist()])
    return {"controllers":results, "fold_fixture_sha256":source, "cancelled_after_seeds":True,
            "expired_budget_rejected":True, "continuous_global_optimum_claim":False}


def nested_optuna():
    from n_crash.formula_lab import synthetic_rounds
    from n_crash.phase2_models import Phase2SearchCancelled, SEARCH_IMPROVEMENT, tune
    from n_crash.research_data import fingerprint

    rounds = tuple(synthetic_rounds("known",21,290))
    x = np.arange(len(rounds))
    matrix = np.column_stack((x*.01,np.sin(x*.32),np.cos(x*.12)))
    labels = x % 7 < 3
    matrix.flags.writeable = labels.flags.writeable = False
    before = fingerprint(rounds)
    computed = tune(rounds,matrix,labels,np.arange(230),trials=3,time_limit=30,optimizer="optuna")
    position = {row.start:i for i,row in enumerate(rounds)}
    folds = computed["search_partitions"]
    deltas=[]
    for row in computed["trials"]:
        for fold,fit,stored in zip(folds[row["stage"]],row["fitted_folds"],row["fold_brier"],strict=True):
            # Consecutive chronological fixture positions reconstruct the declared evaluation interval.
            first = position[fold["first_scoring_cutoff_us"]]
            score = range(first, first + fold["scoring_count"])
            assert fingerprint(rounds[i] for i in score) == fold["scoring_sha256"]
            assert fold["latest_training_receipt_us"] < fold["first_scoring_cutoff_us"]
            scaler, state = fit["standardscaler"], fit["logisticregression"]
            assert state["c"] == row["c"]
            losses=[]
            for i in score:
                vector = [(float(v)-mu)/s for v,mu,s in zip(matrix[i],scaler["mean"],scaler["scale"],strict=True)]
                logit = state["intercept"][0]+fsum(v*w for v,w in zip(vector,state["coefficients"][0],strict=True))
                prediction = 1/(1+exp(-logit))
                losses.append((int(labels[i])-prediction)**2)
            deltas.append(abs(stored-fsum(losses)/len(losses)))
        assert abs(row["brier"]-fsum(row["fold_brier"])/len(row["fold_brier"]))<1e-15
    assert deltas and max(deltas)<1e-12
    final=[row for row in computed["trials"] if row["stage"]=="final_training_search"]
    best=final[0]
    for row in final[1:]:
        if row["brier"] < best["brier"]-SEARCH_IMPROVEMENT:
            best=row
    assert computed["chosen_c"]==best["c"]
    settings, stop = (computed["receipt"][key] for key in ("settings","stopping"))
    assert settings["sampler"]["n_startup_trials"]==2 and stop["status"]=="completed"
    assert all(scope["trials_completed"]<=3 for scope in stop["scopes"].values())
    expired = tune(rounds,matrix,labels,np.arange(230),trials=3,time_limit=0,optimizer="optuna")
    assert expired["receipt"]["stopping"]["status"]=="time_limit" and not expired["trials"]
    event=Event()
    event.set()
    try:
        tune(rounds,matrix,labels,np.arange(230),trials=3,time_limit=30,optimizer="optuna",cancel=event)
    except Phase2SearchCancelled as error:
        assert error.optimization["receipt"]["stopping"]["status"]=="cancelled"
    else:
        raise AssertionError("Pre-cancelled Phase 2 tuning ran.")
    assert fingerprint(rounds)==before
    return {"objective":"scalar forward-fold Brier from archived coefficients",
            "maximum_abs_difference":max(deltas),"completed_trials":len(computed["trials"]),
            "chosen_c":best["c"],"fit_fixture_sha256":before,"deadline_and_cancellation":True}


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("identity",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    info=json.loads(args.identity.read_bytes())
    exe=Path(info["executable"])
    with exe.open("rb") as stream:
        checksum=file_digest(stream,"sha256").hexdigest()
    assert checksum==info["executable_sha256"]
    loader=FrozenProject(exe)
    sys.meta_path.insert(0,loader)
    result={"executable_sha256":checksum,"discrete_symbols":symbolic_scope(),"nested_optuna":nested_optuna(),
            "exact_project_modules":sorted(loader.loaded)}
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
