"""Reference leaf probabilities, context pinball loss, and threshold calibration."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from hashlib import file_digest
import json
from math import exp, fsum, log
from pathlib import Path
import sys
from unittest.mock import patch

import mpmath as mp
import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_1_release_solvers import assert_rejected, within


def tree_probabilities(node, probes):
    values = []
    for row in probes:
        index = 0
        while node["left"][index] >= 0:
            col = node["feature"][index]
            left = row[col] <= node["threshold"][index]
            index = node["left" if left else "right"][index]
        negative, positive = node["value"][index][0]
        values.append(positive / (negative + positive))
    return values


def audit_nodes(native, archived, x, y, sample, weight):
    members = {0: Counter(sample)}
    error = 0.
    checked = 0
    for node in range(len(archived["left"])):
        rows = members[node]
        assert len(rows) == native.n_node_samples[node]
        counts = [sum(n * weight[y[i]] for i,n in rows.items() if y[i] == value) for value in (0,1)]
        total = sum(counts)
        fractions = [count / total for count in counts]
        impurity = 1-sum(value**2 for value in fractions)
        error = max(error, abs(float(impurity)-native.impurity[node]),
                    *(abs(float(a)-b) for a,b in zip(fractions,archived["value"][node][0],strict=True)))
        if archived["left"][node] < 0:
            continue
        feature, limit = archived["feature"][node], archived["threshold"][node]
        left = {i:n for i,n in rows.items() if x[i,feature] <= limit}
        right = {i:n for i,n in rows.items() if i not in left}
        assert left and right
        members[archived["left"][node]] = left
        members[archived["right"][node]] = right
        checked += 1
    assert error < 1e-12
    return checked, error


def forest_reference(model, state, matrix, target, holdout, *, balanced=False):
    x, probe = matrix.astype(np.float32), holdout.astype(np.float32)
    weights = ([Fraction(len(target), 2 * int(sum(target==i))) for i in (0,1)]
               if balanced else [Fraction(1),Fraction(1)])
    all_predictions, splits, error = [], 0, 0.
    for native, archived, sample in zip(model.estimators_,state["trees"],model.estimators_samples_,strict=True):
        count, deviation = audit_nodes(native.tree_,archived,x,target,sample.tolist(),weights)
        splits += count
        error = max(error,deviation)
        all_predictions.append(tree_probabilities(archived,probe))
    reconstructed = [fsum(p)/len(all_predictions) for p in zip(*all_predictions,strict=True)]
    difference = max(abs(a-b) for a,b in zip(reconstructed,model.predict_proba(probe)[:,1],strict=True))
    assert difference < 1e-12 and splits > 0
    stop = state["optimization"]["stopping"]
    assert stop["status"]=="fixed_round_budget" and len(all_predictions)==model.n_estimators==48
    return {"trees":len(all_predictions),"tested_splits":splits,"gini_and_weighted_class_proportion_abs_error":error,
            "holdout_rows":len(probe),"holdout_probability_max_abs_error":difference}, reconstructed


def ensemble_controls():
    from n_crash import phase2_models, research_models
    from n_crash.formula_lab import synthetic_rounds
    from n_crash.research_data import FEATURES

    rounds = synthetic_rounds("known",42,400)
    x = np.arange(400)
    matrix = np.column_stack([np.sin(x*(i+1)/20)+x/(25+i) for i in range(len(FEATURES))])
    labels = (x%11 < 4).astype(int)
    matrix.flags.writeable = labels.flags.writeable = False
    out = {}
    models,_ = research_models.factories(42,False)
    train,holdout=matrix[:280],matrix[280:]
    for name in ("Random forest","Extra trees"):
        model = models[name]().fit(train,labels[:280])
        state = research_models.fitted_state(model,training_rows=len(train))
        out[name],_ = forest_reference(model,state,train,labels[:280],holdout)
    captured = {}
    original = phase2_models.fitted_state

    def capture(model,**options):
        result=original(model,**options)
        captured.update(pipeline=model,state=result)
        return result
    fitting_groups=(np.arange(200),np.arange(220,400))
    with patch.object(phase2_models,"fitted_state",capture):
        report=phase2_models.adversarial_report(rounds,matrix,*fitting_groups,42)
    model=captured["pipeline"]
    boundaries=[int(.65*len(group)) for group in fitting_groups]
    training=np.concatenate([group[:n] for group,n in zip(fitting_groups,boundaries,strict=True)])
    scoring=np.concatenate([group[n:] for group,n in zip(fitting_groups,boundaries,strict=True)])
    counts=[len(group)-n for group,n in zip(fitting_groups,boundaries,strict=True)]
    out["Phase 2 balanced Extra Trees"],scores=forest_reference(model[1],captured["state"]["extratreesclassifier"],
                                      matrix[training], np.repeat([0,1],boundaries), matrix[scoring],balanced=True)
    wins=fsum(1. if a>b else .5 if a==b else 0. for a in scores[counts[0]:] for b in scores[:counts[0]])
    assert abs(report["auc"]-wins/(counts[0]*counts[1]))<1e-12
    out["Phase 2 balanced Extra Trees"]["pairwise_auc"]=wins/(counts[0]*counts[1])
    return out


def context_controls():
    from n_crash.round_context import CONTEXT_FEATURES, BOOSTING_SETTINGS, context_boosting_points, fit_context_method

    x = np.arange(400, dtype=float)
    features = np.zeros((len(x), len(CONTEXT_FEATURES)))
    features[:, :2] = np.column_stack((x / len(x), x**2))
    features[::13,0]=np.nan
    target=1.+.03*x+.5*np.sin(x)
    features.flags.writeable=target.flags.writeable=False
    train, holdout=features[:320],features[320:]
    fit=fit_context_method(("audit",slice(0,2),"context-boosting"),train,target[:320])
    estimates,protected=fit.predict(holdout,None)
    state=json.loads(json.dumps(fit.parameters))
    receipt=fit.convergence["optimization"]
    assert receipt["stopping"]["rounds_completed"]==len(state["trees"])==BOOSTING_SETTINGS["max_iter"]
    truth=[log(value) for value in target[:320]]
    assert abs(state["intercept"]-float(np.median(truth)))<1e-14
    assert not protected.any()
    np.testing.assert_allclose(context_boosting_points(holdout[:,:2],state,receipt),estimates,rtol=1e-13,atol=1e-13)

    def leaf(tree,row):
        node=0
        for _ in tree["value"]:
            if tree["is_leaf"][node]:
                return tree["value"][node]
            observation=row[tree["feature_idx"][node]]
            goes_left=tree["missing_go_to_left"][node] if np.isnan(observation) else observation<=tree["num_threshold"][node]
            node=tree["left" if goes_left else "right"][node]
        raise AssertionError("No terminal tree node.")

    means=[state["intercept"]+fsum(leaf(tree,row) for tree in state["trees"]) for row in holdout[:,:2]]
    assert max(abs(exp(value)-native) for value,native in zip(means,estimates,strict=True))<2e-13
    training_predictions=[state["intercept"]+fsum(leaf(tree,row) for tree in state["trees"]) for row in train[:,:2]]
    constant=fsum(abs(value-state["intercept"])/2 for value in truth)
    fitted=fsum(abs(value-predicted)/2 for value,predicted in zip(truth,training_predictions,strict=True))
    assert fitted < constant
    assert_rejected(lambda:context_boosting_points(holdout[:,:2],dict(state,intercept=state["intercept"]+.1),receipt),
                    "conflicts")
    return {"fixed_rounds":len(state["trees"]),"training_rows":len(train),"holdout_rows":len(holdout),
            "constant_median_pinball_loss":constant,"archived_model_pinball_loss":fitted,
            "archived_intercept_mismatch_rejected":True}


def calibration_controls():
    from n_crash.formula_lab import probabilities, probability_fit
    from n_crash.optimizer_evidence import verify_probability_calibration

    x=np.geomspace(1,12,80)
    actual=np.where((np.arange(80)%11 + np.arange(80)/20)>7,3.,1.3)
    x.flags.writeable=actual.flags.writeable=False
    diagnostics={}
    intercept,slope=probability_fit(x,actual,2.,diagnostics=diagnostics)
    evidence=diagnostics["optimization"]
    verify_probability_calibration(evidence,(intercept,slope))
    points=[mp.log(float(p)) for p in x]
    labels=list(map(int,actual>=2))
    a,b=mp.mpf(intercept),mp.mpf(slope)
    logits=[a+b*point for point in points]
    residuals=[1/(1+mp.exp(-t))-label for t,label in zip(logits,labels,strict=True)]
    gradient=(mp.fsum(residuals),mp.fsum(r*p for r,p in zip(residuals,points,strict=True))+b)
    def cost(a,b):
        scores=[a+b*p for p in points]
        return mp.fsum(max(t,0)+mp.log1p(mp.exp(-abs(t)))-y*t for t,y in zip(scores,labels,strict=True))+b*b/2
    step=mp.mpf("1e-22")
    central=((cost(a+step,b)-cost(a-step,b))/(2*step),(cost(a,b+step)-cost(a,b-step))/(2*step))
    assert cost(a,b) <= cost(mp.mpf(0),mp.mpf(0))
    probes=np.array([1.,1.1,2.,10.,1e12])
    expected=[]
    for p in probes:
        value=min(25,max(-25,a+b*mp.log(float(p))))
        expected.append(1/(1+mp.exp(-value)))
    observed=probabilities(probes,(intercept,slope))
    controls={}
    for label,points,targets in (("single_class",x,np.ones(len(x))),("constant_log_points",np.full(len(x),2.),actual)):
        receipt={}
        params=probability_fit(points,targets,2.,diagnostics=receipt)
        assert params[1]==0. and receipt["optimization"]["stopping"]["status"]==label
        assert abs(probabilities(probes,params)[0]-(sum(targets>=2)+1)/(len(targets)+2))<1e-15
        controls[label]=True
    return {"settings":evidence["settings"],"stopping":evidence["stopping"],
            "per_row_gradient_abs":within(max(map(abs,gradient))/len(x),"1e-4"),
            "gradient_central_abs":within(max(abs(u-v) for u,v in zip(central,gradient,strict=True)),"1e-36"),
            "clipped_holdout_abs":within(max(abs(a-b) for a,b in zip(expected,observed,strict=True)),"2e-15"),
            "fallback_checks":controls}


def isolation_controls():
    from n_crash.research_models import data_drift
    from n_crash.research_data import FEATURES

    x=np.arange(300,dtype=float)
    matrix=np.column_stack([np.sin(x / (j+3)) + x/(x.max()+j) for j in range(len(FEATURES))])
    matrix[20::27,0]=np.nan
    matrix[270:,0] += 12
    target=np.arange(len(x))%4==0
    matrix.flags.writeable=target.flags.writeable=False
    train, holdout=np.arange(220),np.arange(220,len(x))
    saved=data_drift(matrix,target,train,holdout,np.full(len(holdout),.25),42)
    state, receipt=saved["fitted_isolation"],saved["isolation_optimization"]
    settings, stopping = (receipt[name] for name in ("settings","stopping"))
    assert settings["effective"]["max_samples"]==256 and settings["resolved_max_samples"]==220
    assert stopping["status"]=="fixed_round_budget" and len(state["trees"])==48 and stopping["native_warnings"]

    def harmonic_path(count):
        if count <= 2:
            return 0. if count <= 1 else 1.
        return 2*(log(count-1)+0.5772156649015329)-2*(count-1)/count

    def depth(tree,row):
        node, steps=0,0
        while tree["left"][node]>=0:
            col=tree["columns"][tree["feature"][node]]
            node=tree["left" if row[col] <= tree["threshold"][node] else "right"][node]
            steps+=1
        return steps+harmonic_path(tree["counts"][node])

    def score(points):
        return [-2**(-fsum(depth(tree,row) for tree in state["trees"])/(48*harmonic_path(220))) for row in points]

    finite=np.nan_to_num(matrix,nan=0.).astype(np.float32)
    trained=sorted(score(finite[train]))
    index=(len(trained)-1)*.02
    lower=int(index)
    offset=trained[lower]+(index-lower)*(trained[lower+1]-trained[lower])
    flags=np.array([point<offset for point in score(finite[holdout])], dtype=np.uint8)
    from n_crash.model_provenance import numeric_input_identity

    assert abs(offset-state["offset"])<1e-14
    assert int(flags.sum())==saved["isolation_forest_flags"]
    assert numeric_input_identity(flags)==settings["holdout_flags"]
    return {"fixed_rounds":len(state["trees"]),"requested_samples":256,"resolved_samples":220,
            "native_clamping_warning":True,"independent_offset_delta":abs(offset-state["offset"]),
            "holdout_rows":len(flags),"holdout_flags":int(flags.sum()),"archived_flag_digest_matches":True}


def time_stacking():
    from n_crash import research_models, time_validation
    from tests.test_v4_benchmark_replay import benchmark_rounds
    from scripts.audit_v4_1_release_calibration import logistic_reference

    from dataclasses import replace
    rounds=tuple(replace(row, multiplier=1.1+(index%11)*.22) for index,row in enumerate(benchmark_rounds()))
    originals=[]
    fit=research_models.fit_with_solver_observations

    def capture(estimator,x,y):
        if isinstance(estimator,research_models.LogisticRegression):
            originals.append((x.copy(),y.copy()))
        return fit(estimator,x,y)

    with patch.object(research_models,"fit_with_solver_observations",capture):
        result=time_validation.compare_time_features(rounds,registry_trace=True)
    assert result["status"]=="completed" and result["audit"]["passed"]
    out={}
    held=result["holdout_replay"]["probabilities"]
    assert len(originals)==2
    for suffix,(x,y) in zip(("no time","Istanbul time"),originals,strict=True):
        name=f"Stacked ensemble · {suffix}"
        state=result["fitted_models"][name]
        assert x.tolist()==state["frozen_training_probabilities"]
        out[suffix]=logistic_reference(state,x,y,np.column_stack([held[part] for part in state["components"]]),held[name])
    return out


def bayesian_contract():
    from n_crash.formula_contracts import point_parameters
    from n_crash.formula_library import linear_formula
    from n_crash.optimizer_evidence import verify_linear_formula

    fixture = np.linspace(-1.25,1.5,72)
    x = np.column_stack((fixture,fixture, np.sin(fixture)))
    response = 2.5 + .4*fixture + .09*np.cos(np.arange(len(fixture)))
    x.flags.writeable = response.flags.writeable = False
    fit = linear_formula(x,response,["original","duplicate","curve"],"bayes")
    evidence=fit.convergence["optimization"]
    settings,stopping=evidence["settings"],evidence["stopping"]
    effective=settings["effective"]
    kinds = ("bayes","adaptive-bayes")
    for kind in kinds:
        declared={parameter["name"]:parameter for parameter in point_parameters(kind,[])}
        for key in ("tol","max_iter"):
            assert declared[key]["default"]==effective[key] and not declared[key]["user_editable"]
    verify_linear_formula(evidence,"bayes",fit.convergence,fit.parameters,len(x))
    history=stopping["objective_history"]
    assert effective["compute_score"] and len(history)==stopping["iterations"]+1 and np.isfinite(history).all()
    standardized=mp.matrix([[mp.mpf(float(v)) for v in row] for row in
                            ((x-x.mean(axis=0))/x.std(axis=0))])
    target = mp.matrix([mp.mpf(float(v))-mp.mpf(float(response.mean())) for v in response])
    precision = fit.convergence["noise_precision"]
    penalty = fit.convergence["coefficient_precision"]
    reference = mp.cholesky_solve(precision*(standardized.T*standardized)+penalty*mp.eye(x.shape[1]),
                                  precision*standardized.T*target)
    weights=fit.parameters["coefficients"]*x.std(axis=0)
    gap=within(max(abs(observed-ref) for observed,ref in zip(weights,reference,strict=True)),"3e-12")
    return {"contract_kinds":kinds,"declared_max_iter":effective["max_iter"],"declared_tolerance":effective["tol"],
            "finite_native_score_trace":len(history),"native_stop":stopping["status"],"conditional_coefficients_abs":gap,
            "global_evidence_optimum_claim":False}


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("identity",type=Path)
    parser.add_argument("output",type=Path)
    opts=parser.parse_args()
    identity=json.loads(opts.identity.read_bytes())
    exe=Path(identity["executable"])
    with exe.open("rb") as stream:
        digest=file_digest(stream,"sha256").hexdigest()
    assert digest==identity["executable_sha256"]
    loader=FrozenProject(exe)
    sys.meta_path.insert(0,loader)
    mp.mp.dps=75
    result={"executable_sha256":digest,"ensemble":ensemble_controls(),"context_boosting":context_controls(),
            "calibration":calibration_controls(),"bayesian_contract":bayesian_contract(),"time_stacking":time_stacking(),"isolation_forest":isolation_controls(),"exact_project_modules":sorted(loader.loaded)}
    opts.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
