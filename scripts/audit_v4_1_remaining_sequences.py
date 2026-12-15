"""Independently check binary HMM updates and bounded CPU AdamW execution."""

import argparse
from dataclasses import replace
from hashlib import file_digest
import json
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch

import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_1_release_solvers import assert_rejected


def hamilton(model, segments):
    start, transition, emission = model
    log_likelihood = 0.
    initial = np.full(2,.1)
    movement = np.full((2,2),.1)
    symbols = np.full((2,2),.1)
    for segment in segments:
        forward = [start * emission[:,segment[0]]]
        for label in segment[1:]:
            forward.append((forward[-1] @ transition)*emission[:,label])
        denominator = forward[-1].sum()
        assert denominator > 0
        log_likelihood += np.log(denominator)
        backward = [np.ones(2)]
        for label in reversed(segment[1:]):
            backward.append(transition @ (emission[:,label] * backward[-1]))
        backward.reverse()
        for index,label in enumerate(segment):
            marginal = forward[index]*backward[index]/denominator
            symbols[:,label] += marginal
            if index==0:
                initial += marginal
            else:
                movement += forward[index-1][:,None] * transition * (emission[:,label]*backward[index])[None,:]/denominator
    return log_likelihood, (initial/initial.sum(),movement/movement.sum(axis=1,keepdims=True),
                            symbols/symbols.sum(axis=1,keepdims=True))


def binary_hmm():
    from hmmlearn.hmm import CategoricalHMM
    from n_crash.sequence_models import HMM_OPTIONS, SETTINGS, hmm_predictions, sequence_starts
    from n_crash.formula_lab import synthetic_rounds

    source=synthetic_rounds("known",42,230)
    start=source[0].start
    times=[start+12_000_000*i for i in range(len(source))]
    rounds=tuple(replace(row,start=t,crash=t+1_000_000,available=t+(13_000_000 if i%19==0 else 2_000_000),
                         session=1+(i>=76)+(i>=146)) for i,(row,t) in enumerate(zip(source,times,strict=True)))
    rng=np.random.default_rng(17)
    hidden=np.where((np.arange(len(rounds))//15)%2, .85,.15)
    target=rng.random(len(rounds))<hidden
    target.flags.writeable=False
    train=np.r_[0:75,76:145,146:184]
    hold=np.arange(184,230)
    begins=sequence_starts(rounds)
    captured=[]

    def snapshot(model):
        return tuple(array.copy() for array in (model.startprob_,model.transmat_,model.emissionprob_))

    class Observed(CategoricalHMM):
        def _do_mstep(self,stats):
            old=snapshot(self)
            super()._do_mstep(stats)
            captured.append((old,snapshot(self)))

    archive={}
    point=hmm_predictions(Observed,rounds,target,train,hold,begins,42,receipt=archive)
    lengths=archive["segment_lengths"]
    assert lengths==[75,69,38]
    segments=np.split(target[train].astype(int),np.cumsum(lengths)[:-1])
    receipts=archive["convergence"]["log_likelihood"]
    error, likelihood_error=0.,0.
    assert len(captured)==len(receipts)
    for (old,new),saved in zip(captured,receipts,strict=True):
        objective, settings=hamilton(old,segments)
        likelihood_error=max(likelihood_error,abs(saved-objective))
        error=max(error,*(float(np.max(abs(a-b))) for a,b in zip(settings,new,strict=True)))
        assert all(np.all(array>0) and np.allclose(array.sum(axis=-1),1,atol=1e-13) for array in new)
    assert error<2e-13 and likelihood_error<2e-11
    assert archive["convergence"]["iterations"]<=HMM_OPTIONS["n_iter"]
    prior, transition, emission=(np.asarray(archive[name]) for name in ("initial","transitions","emissions"))
    reference=[]
    for index in hold:
        state=prior.copy()
        for past in range(max(int(begins[index]), index-SETTINGS["window"]),index):
            if rounds[past].available<rounds[index].start:
                state *= emission[:,int(target[past])]
                state /= state.sum()
            state=state@transition
        reference.append(state@emission[:,1])
    replay=float(np.max(abs(np.asarray(reference)-point)))
    assert replay<2e-14
    return {"em_iterations":len(captured),"actual_stop":archive["optimization"]["stopping"]["status"],
            "segment_lengths":lengths,"transition_emission_and_prior_abs_error":error,
            "objective_abs_delta":float(likelihood_error),"holdout_rows":len(point),"holdout_max_abs_delta":replay,
            "native_em_intra_iteration_cancellation_claim":False}


def cpu_adamw(torch):
    from n_crash import sequence_models
    from n_crash.research_control import ResearchCancelled

    torch.set_num_threads(1)
    x=np.arange(205,dtype=float)
    features=np.column_stack((np.sin(x*.13), np.cos(x*.31), x/205)).astype(np.float32)
    target=(x%9)<4
    features.flags.writeable=target.flags.writeable=False
    starts=np.zeros(len(x),dtype=np.intp)
    train,holdout=np.arange(150),np.arange(150,205)
    records=[]
    objectives=[]
    AdamW, BCE=torch.optim.AdamW,torch.nn.BCEWithLogitsLoss

    class CheckedLoss(BCE):
        def forward(self, logits, labels):
            value=super().forward(logits,labels)
            raw=logits.detach().cpu().numpy().astype(float)
            truth=labels.detach().cpu().numpy().astype(float)
            reference=np.mean(np.maximum(raw,0)+np.log1p(np.exp(-abs(raw)))-truth*raw)
            objectives.append((len(raw),float(value.detach()),float(reference)))
            return value

    class CheckedAdam(AdamW):
        def step(self,closure=None):
            plan=[]
            for group in self.param_groups:
                beta1,beta2=group["betas"]
                for param in group["params"]:
                    if param.grad is None:
                        continue
                    state=self.state[param]
                    weight=param.detach().numpy().astype(float)
                    derivative=param.grad.detach().numpy().astype(float)
                    m = state["exp_avg"].detach().numpy().astype(float) if state else 0.
                    v = state["exp_avg_sq"].detach().numpy().astype(float) if state else 0.
                    step=int(state["step"].item())+1 if state else 1
                    m=beta1*m+(1-beta1)*derivative
                    v=beta2*v+(1-beta2)*derivative**2
                    expected=weight*(1-group["lr"]*group["weight_decay"])-group["lr"]*(m/(1-beta1**step))/(np.sqrt(v/(1-beta2**step))+group["eps"])
                    plan.append((param,expected))
            result=super().step(closure)
            records.append(max(float(np.max(abs(param.detach().numpy()-expected))) for param,expected in plan))
            return result

    model=sequence_models.NEURAL_MODELS[1]
    state, evidence={},{}
    with patch.object(torch.optim,"AdamW",CheckedAdam),patch.object(torch.nn,"BCEWithLogitsLoss",CheckedLoss):
        scores=sequence_models.neural_predictions(torch,model,features,target,train,holdout,starts,"cpu",17,Event(),
                                                  receipt=state,diagnostics=evidence)
    assert len(records)==len(objectives)==8
    assert max(records)<2e-7 and max(abs(a-b) for _,a,b in objectives)<2e-7
    network=sequence_models.build_network(torch,model,features.shape[1])
    network.load_state_dict({key:torch.tensor(value) for key,value in state.items()})
    replay=sequence_models.score_network(torch,network,features,starts,holdout,"cpu")
    np.testing.assert_array_equal(scores,replay)
    cancel=Event()
    cancel.set()
    assert_rejected(lambda:sequence_models.neural_predictions(torch,model,features,target,train,holdout,starts,"cpu",17,cancel),
                    "cancelled",ResearchCancelled)
    return {"model":model,"device":"cpu","configured_epochs":sequence_models.SETTINGS["epochs"],"updates":len(records),
            "parameter_update_abs_delta":max(records),"batch_objective_abs_delta":max(abs(a-b) for _,a,b in objectives),
            "fitted_network_replayed_exactly":True,"holdout_rows":len(holdout),"minibatch_checkpoint_cancelled":True,
            "torch_version":str(torch.__version__)}


def device_control(torch):
    from n_crash import sequence_models as models
    from n_crash.formula_lab import synthetic_rounds

    x = np.arange(190)
    rounds = tuple(synthetic_rounds("known", 21, len(x)))
    values = np.column_stack((np.sin(.3*x), np.cos(.1*x)))
    labels = x%5 < 3
    values.flags.writeable = labels.flags.writeable = False
    training, holdout = np.arange(145), np.arange(145,len(x))
    name = models.NEURAL_MODELS[1]
    arguments = (rounds, values, labels, training, holdout, "cuda", 42, Event())
    output, failures, runtime = models.sequence_predictions(*arguments, methods=(name,))
    assert not failures and len(output[name]) == len(holdout)
    trained = runtime["fitted_models"][name]["optimization"]
    device = runtime["models"][name]
    assert trained["settings"]["device"] == device
    result = {"requested": "cuda", "native_selected": device, "torch_cuda_available": bool(torch.cuda.is_available()),
              "holdout_rows": len(holdout), "fallback": runtime.get("fallbacks", {}).get(name)}
    if device != "cuda":
        assert result["fallback"]["reason"] == "cuda_unavailable"
        return result
    original = models.neural_predictions
    def fail_gpu(*args, **options):
        if args[7] == "cuda":
            raise torch.cuda.OutOfMemoryError("disposable optimizer fixture")
        return original(*args, **options)

    with patch.object(models, "neural_predictions", fail_gpu):
        scores, errors, fallback = models.sequence_predictions(*arguments, methods=(name,))
    assert not errors and len(scores[name]) == len(holdout)
    assert fallback["models"][name] == "cpu" and fallback["fallbacks"][name]["reason"] == "cuda_out_of_memory"
    result["injected_oom_recovered_on_cpu"] = True
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("torch_runtime",type=Path)
    args=parser.parse_args()
    identity=json.loads(args.identity.read_bytes())
    exe=Path(identity["executable"])
    with exe.open("rb") as stream:
        checksum=file_digest(stream,"sha256").hexdigest()
    assert checksum==identity["executable_sha256"]
    sys.path.append(str(args.torch_runtime.resolve(strict=True)))
    import torch
    assert Path(torch.__file__).resolve().is_relative_to(args.torch_runtime.resolve())
    loader=FrozenProject(exe)
    sys.meta_path.insert(0,loader)
    result={"executable_sha256":checksum,"binary_hmm":binary_hmm(),"cpu_adamw":cpu_adamw(torch),"device_selection":device_control(torch),
            "exact_project_modules":sorted(loader.loaded)}
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
