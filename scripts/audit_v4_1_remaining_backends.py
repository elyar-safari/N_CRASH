"""Check exact numerical archive loading for optional gplearn and CatBoost backends."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_1_release_solvers import assert_rejected


def estimate_gp_worker(directory):
    from n_crash.discovery_archive import scalar_value
    from n_crash.formula_search import adapter_worker

    x = np.linspace(-2, 2, 120)
    z = np.sin(np.arange(len(x)) * .19)
    matrix = np.column_stack((x, z))
    observed = 2. - x + .35*z**2
    path, result = directory/"input.npz", directory/"gplearn.json"
    np.savez(path, x=matrix, y=observed, columns=np.array(["x", "z"]))
    with path.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    adapter_worker("gplearn", path, result, 42, 20)
    payload = json.loads(result.read_bytes())
    diagnostics, settings = payload["diagnostics"], payload["settings"]
    tokens = iter(diagnostics["program"])

    def reconstruct():
        symbol = next(tokens)
        if type(symbol) is int:
            return "var", ("x", "z")[symbol]
        if type(symbol) is float:
            return "const", symbol
        operation = {"div": "gp_div", "sqrt": "gp_sqrt", "log": "gp_log"}.get(symbol, symbol)
        if symbol in ("sqrt", "log", "abs", "sin", "cos"):
            return operation, reconstruct()
        assert symbol in ("add", "sub", "mul", "div", "min", "max")
        return operation, reconstruct(), reconstruct()

    tree = reconstruct()
    assert next(tokens, None) is None
    values, flags = zip(*(scalar_value(tree, {"x": float(a), "z": float(b)}) for a, b in matrix), strict=True)
    mae = float(np.mean(abs(np.array(values)-observed)))
    error = abs(mae-diagnostics["generations"]["best_fitness"][-1])
    assert error < 2e-12 and not any(flags)
    assert diagnostics["generations_completed"] <= 5 and settings["generations"] == 5
    assert settings["population_size"] == 120 and settings["n_jobs"] == 1
    assert settings["parsimony_coefficient"] == .003 and settings["random_state"] == 42
    with path.open("rb") as stream:
        assert file_digest(stream,"sha256").hexdigest()==before
    return {"source_sha256":before,"objective":"mean absolute error",
            "independent_training_mae":mae,"mae_difference":error,"generations":diagnostics["generations_completed"],
            "stopping":diagnostics["status"],"native_settings":settings,"gplearn_version":payload["version"]}


def catboost_control():
    from n_crash.benchmark_replay import decode_booster
    from n_crash.registry_booster_reference import catboost_reference, independently_verify
    from n_crash.research_models import factories, fit_predict

    index = np.arange(300,dtype=float)
    features = np.column_stack((np.sin(index*.28), np.cos(index*.19), index*.2))
    label = features[:,0] + .5*features[:,1] >= 0.
    features.flags.writeable = label.flags.writeable = False
    train, holdout = np.arange(230),np.arange(230,300)
    options,unavailable = factories(42,True)
    assert "CatBoost" not in unavailable
    state={}
    expected=fit_predict(options["CatBoost"],features,label,train,holdout,impute=True,receipt=state)
    blob=state["catboostclassifier"]
    model=decode_booster("CatBoost",blob)
    independent=catboost_reference(model,features[holdout].astype(np.float32))
    difference=float(np.max(abs(independent-expected)))
    assert difference<1e-11 and independently_verify("CatBoost",state,features[holdout])
    assert_rejected(lambda:decode_booster("CatBoost",dict(blob,format="lightgbm-text")),"incompatible")
    stop=blob["optimization"]["stopping"]
    assert stop["status"]=="fixed_round_budget" and model.tree_count_==48
    return {"archived_format":blob["format"],"fixed_rounds":model.tree_count_,
            "holdout_rows":len(expected),"max_probability_abs_delta":difference,
            "backend_format_tamper_rejected":True}


def benchmark_fit_paths():
    from n_crash.benchmark_replay import benchmark_kernel
    from n_crash.diagnostics import InsufficientData
    from n_crash.research_models import factories, fit_predict

    x=np.arange(190,dtype=float)
    values=np.column_stack((x/190,np.cos(x*.2)))
    response=x%5<2
    values.flags.writeable=response.flags.writeable=False
    train,test=np.arange(130),np.arange(130,190)
    methods,_=factories(76,False)
    outcomes={}
    for name,factory in methods.items():
        frozen={}
        impute=name!="Logistic regression"
        archived=fit_predict(factory,values,response,train,test,impute=impute,receipt=frozen)
        ordinary=fit_predict(factory,values,response,train,test,impute=impute)
        replay=benchmark_kernel(name,{name:frozen},values.shape[1],set(),None)(values[test], None)
        branch_delta=float(np.max(abs(archived-ordinary)))
        assert branch_delta<=1e-12
        error=float(np.max(abs(replay-archived)))
        assert error<=1e-12
        outcomes[name]={"holdout_rows":len(archived),"with_without_receipt_max_abs_delta":branch_delta,"archive_max_abs_delta":error}
    try:
        fit_predict(methods["Logistic regression"],values,np.ones_like(response),train,test,receipt={})
    except InsufficientData:
        pass
    else:
        raise AssertionError("A single-class training partition attempted a fit.")
    return outcomes


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("identity",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    identity=json.loads(args.identity.read_bytes())
    with Path(identity["executable"]).open("rb") as stream:
        digest=file_digest(stream,"sha256").hexdigest()
    assert digest==identity["executable_sha256"]
    loader=FrozenProject(Path(identity["executable"]))
    sys.meta_path.insert(0,loader)
    with TemporaryDirectory(prefix="ncrash-optional-backends-") as folder:
        report={"executable_sha256":digest,"gplearn":estimate_gp_worker(Path(folder)),"catboost":catboost_control(),
                "fit_paths":benchmark_fit_paths(),"exact_project_modules":sorted(loader.loaded)}
    args.output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
