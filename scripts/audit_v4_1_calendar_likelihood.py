"""Independently verify the archived switching objective and fixed calendar kernel limits."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import mpmath as mp
import numpy as np

from n_crash.adaptive_time import smoothed
from n_crash.datasets import load_dataset
from n_crash.experiments import jobs, read
from n_crash.model_provenance import numeric_input_identity
from n_crash.registry_history import groups
from n_crash.registry_sequences import released_history
from n_crash.research_data import split_indices


def likelihood(parameters, x, y, *, gradient=False):
    """Forward Gaussian filter with sensitivities in the unconstrained BFGS coordinates."""
    p = [1/(1+mp.exp(-parameters[j])) for j in range(2)]
    variances = [parameters[j+6]**2 for j in range(2)]
    weights = [mp.mpf(".5"), mp.mpf(".5")]
    sensitivities = [[mp.mpf(0)]*8 for _ in range(2)]
    score = [mp.mpf(0)]*8
    total = mp.mpf(0)

    def advance(weights, sensitivities):
        left = mp.fdot(weights,p)
        slope = [mp.mpf(0)]*8
        if gradient:
            slope = [mp.fdot([sensitivities[0][j],sensitivities[1][j]],p) for j in range(8)]
            for j in range(2):
                slope[j] += weights[j]*p[j]*(1-p[j])
        return [left,1-left], [slope,[-z for z in slope]]

    # The pinned Hamilton filter seeds the pre-observation joint state with one transition.
    weights,sensitivities = advance(weights,sensitivities)
    for lag,target in zip(x,y,strict=True):
        predicted,predicted_sensitivities = advance(weights,sensitivities)
        step = []
        raw = []
        for regime, variance in enumerate(variances):
            error = target-parameters[2+regime]-lag*parameters[4+regime]
            density = mp.exp(-error**2/(2*variance))/mp.sqrt(2*mp.pi*variance)
            u = density*predicted[regime]
            raw.append(u)
            if gradient:
                derivative = [density*z for z in predicted_sensitivities[regime]]
                derivative[2+regime] += u*error/variance
                derivative[4+regime] += u*lag*error/variance
                derivative[6+regime] += u*(error**2/variance-1)/parameters[6+regime]
                step.append(derivative)
        mass = mp.fsum(raw)
        total += mp.log(mass)
        weights = [u/mass for u in raw]
        if gradient:
            scale = [mp.fsum(column)/mass for column in zip(*step,strict=True)]
            score = [previous+item for previous,item in zip(score,scale,strict=True)]
            sensitivities = [[z/mass-weights[i]*g for z,g in zip(row,scale,strict=True)]
                             for i,row in enumerate(step)]
    return total,score


def switching(regression):
    folder, = regression.glob("test_switching_keeps_sparse_ho*")
    path = folder/"research.sqlite3"
    before = {p:sha256(p.read_bytes()).hexdigest() for p in (path,folder/"capture.sqlite3")}
    job, = [row for row in jobs(path) if row["state"] == "verified"]
    archive = read(path,job["id"])
    candidate, = groups(archive)["multiplier"]["candidates"]
    _,rounds = load_dataset(path,job["dataset"])
    train = split_indices(rounds)[0]["train"]
    history = released_history(rounds, lambda:None)[train,-1]
    response = np.log(np.asarray([row.multiplier for row in rounds])[train])
    settings = candidate["convergence"]["optimization"]["settings"]
    stop = candidate["convergence"]["optimization"]["stopping"]
    selected = settings["subset_positions"]
    assert list(np.flatnonzero(np.isfinite(history))[-len(selected):])==selected
    x,y = history[selected],response[selected]
    expected = {"design":numeric_input_identity(np.c_[np.ones(len(x)),x]),"response":numeric_input_identity(y)}
    assert expected==settings["transformed_fit_inputs"] and settings["state_initialization"]==[.5,.5]
    state = candidate["parameters"]
    with mp.workdps(65):
        coordinates = [mp.mpf(state[name]) for name in ("p[0->0]","p[1->0]","const[0]","const[1]",
                                                        "x1[0]","x1[1]","sigma2[0]","sigma2[1]")]
        assert all(0 < p < 1 for p in coordinates[:2]) and min(coordinates[-2:])>0
        assert state["transition"]==[[p,1-p] for p in list(map(float,coordinates[:2]))]
        unconstrained = [mp.log(p/(1-p)) for p in coordinates[:2]]+coordinates[2:-2]+[mp.sqrt(v) for v in coordinates[-2:]]
        x,y = [mp.mpf(float(v)) for v in x],[mp.mpf(float(v)) for v in y]
        total,analytic = likelihood(unconstrained,x,y,gradient=True)
        differences = []
        for j,g in enumerate(analytic):
            low,high = unconstrained.copy(),unconstrained.copy()
            step = mp.mpf("1e-12")
            low[j]-=step
            high[j]+=step
            independent = (likelihood(high,x,y)[0]-likelihood(low,x,y)[0])/(2*step)
            differences.append(abs(independent-g)/len(y))
        error = abs(float(total)-stop["log_likelihood"])
        normalized = float(max(map(abs,analytic))/len(y))
    assert error < 1e-10 and max(differences)<1e-18 and normalized<=settings["gtol"], (
        error, float(max(differences)), normalized, float(total), stop["log_likelihood"])
    assert all(sha256(p.read_bytes()).hexdigest()==value for p,value in before.items())
    limited_folder, = regression.glob("test_incompatible_typed_group*")
    limited_path = limited_folder/"research.sqlite3"
    limited_hash = sha256(limited_path.read_bytes()).hexdigest()
    fits = [item for entry in jobs(limited_path) for group in groups(read(limited_path,entry["id"])).values()
            for item in group["candidates"] if item.get("convergence",{}).get("optimization",{}).get("kind")=="switching"]
    limited, = fits
    limiting = limited["convergence"]["optimization"]
    assert limiting["settings"]["maxiter"]==1 and limiting["stopping"]["status"]=="iteration_limit"
    assert not limited.get("parameters") and "holdout" not in limited
    assert sha256(limited_path.read_bytes()).hexdigest()==limited_hash
    return {"result_sha256":archive["result_sha256"],"archive_sha256":before[path],"training_rows":len(x),
            "frozen_transformed_inputs_match":True,"log_likelihood":float(total),
            "absolute_likelihood_error":error,"maximum_scaled_gradient":normalized,"gradient_tolerance":settings["gtol"],
            "central_difference_error":float(max(differences)),"budget_limited_archive_sha256":limited_hash,
            "budget_limited_status":limiting["stopping"]["status"],"budget_limited_state_available":False}


def gaussian():
    x = np.repeat(np.linspace(-1,1,6),2).reshape(-1,1)
    y = np.exp(.3+.25*np.cos(np.arange(len(x))))
    queries = np.array([[-1.], [0.], [.000000000001], [1.]])
    results = []
    for spacing in (0.,1e-12):
        design = x.copy()
        design[1::2] += spacing
        design.setflags(write=False)
        y.setflags(write=False)
        digest = sha256(design.tobytes()+y.tobytes()).hexdigest()
        fitted = smoothed("gaussian-process",design,y,[0],["fixture_coordinate"])
        state = fitted.parameters
        trace = fitted.convergence["optimization"]
        assert trace["stopping"]["iterations"] is None and trace["settings"]["optimizer"] is None
        with mp.workdps(70):
            coordinates = list(map(mp.mpf,design[:,0]))
            n = len(coordinates)
            observed = [mp.log(mp.mpf(float(value))) for value in y]
            mean = mp.fsum(observed)/n
            scale = mp.sqrt(mp.fsum((value-mean)**2 for value in observed)/n)
            z = mp.matrix([(value-mean)/scale for value in observed])
            noise = mp.mpf(".8")+mp.mpf("1e-10")
            kernel = lambda a,b: mp.exp(-(a-b)**2/2)
            raw = mp.matrix([[kernel(a,b) for b in coordinates] for a in coordinates])
            covariance = raw+noise*mp.eye(n)
            lower = mp.cholesky(covariance)
            weights = mp.lu_solve(covariance,z)
            objective = -.5*mp.fdot(z,weights)-mp.fsum(mp.log(lower[j,j]) for j in range(n))-n*mp.log(2*mp.pi)/2
            expected = [float(mp.exp(mean+scale*mp.fdot([kernel(float(q),a) for a in coordinates],weights)))
                        for q in queries[:,0]]
            if spacing == 0.:
                assert all(raw[0,j]==raw[1,j] for j in range(n))
            bound = min(lower[j,j] for j in range(n))
        actual,_ = fitted.predict(queries,np.empty((len(queries),0)))
        weight_error = max(abs(float(a)-b) for a,b in zip(weights,state["weights"],strict=True))
        prediction_error = max(abs(a-b) for a,b in zip(expected,actual,strict=True))
        objective_error = abs(float(objective)-trace["stopping"]["log_marginal_likelihood"])
        assert max(weight_error,prediction_error,objective_error)<2e-11
        assert sha256(design.tobytes()+y.tobytes()).hexdigest()==digest
        results.append({"input_sha256":digest,"coordinate_separation":spacing,"fit_rows":n,"predict_rows":len(expected),
                        "fixed_white_noise":.8,"diagonal_alpha":1e-10,"smallest_cholesky_diagonal":float(bound),
                        "maximum_weight_error":weight_error,"maximum_prediction_error":prediction_error,
                        "absolute_likelihood_error":objective_error})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("regression",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    receipt={"switching":switching(args.regression),"fixed_calendar_gp":gaussian()}
    args.output.write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")
