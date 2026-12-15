"""Replay archived fits with independently assembled inference operations."""

from base64 import b64decode
import json

import numpy as np
import pytest
from scipy.special import expit
from sklearn.isotonic import IsotonicRegression
from threadpoolctl import threadpool_limits

from n_crash.formula_library import COLUMNS, LIBRARY, fit_method, replay_matrix
from n_crash.adaptive_time import TIME_COLUMNS, TIME_LIBRARY, fit_time_method
from n_crash.formula_search import adapter_expressions, ranked_expressions
from n_crash.formula_lab import Configuration, Control, synthetic_rounds
from n_crash.phase2_models import forward_folds, tune
from n_crash.research import read_run, save_run
from n_crash.research_data import FEATURES, Round, fingerprint, make_features, split_indices
from n_crash.research_models import benchmark, factories, fit_predict, fitted_state
from n_crash.sequence_models import HMM, NEURAL_MODELS, enable_optional_runtime, sequence_predictions
from n_crash.storage import initialize


def imputed(matrix, state):
    source = matrix.astype(float)
    missing = np.isnan(source)
    keep = np.array([value is not None for value in state["fill"]])
    replaced = np.where(missing[:, keep], np.asarray(state["fill"], dtype=float)[keep], source[:, keep])
    return np.column_stack((replaced, missing[:, state["missing_indicators"]]))


def logistic_probability(matrix, state):
    x = imputed(matrix, state["simpleimputer"])
    scaling = state["standardscaler"]
    logistic = state["logisticregression"]
    return expit(((x - scaling["mean"]) / scaling["scale"]) @ logistic["coefficients"][0] + logistic["intercept"][0])


def tree_probability(matrix, state):
    def predict(row, tree):
        node = 0
        while tree["left"][node] >= 0:
            value = row[tree["feature"][node]]
            go_left = tree["missing_goes_left"][node] if np.isnan(value) else value <= tree["threshold"][node]
            node = tree["left" if go_left else "right"][node]
        count = tree["value"][node][0]
        return count[1] / sum(count)

    return np.array([np.mean([predict(row, tree) for tree in state["trees"]]) for row in matrix.astype(np.float32)])


def archive(tmp_path, states, *, configuration=None):
    database = tmp_path / "fixture.sqlite3"
    initialize(database)
    cutoff = "2026-01-01T00:00:00+00:00"
    saved = save_run(database, {"dataset": {"sha256": "synthetic-fixture", "cutoff": cutoff}, **states},
                     configuration or {"seed": 71}, "offline-reconstruction-fixture-1")
    return read_run(database, saved["id"])


@pytest.fixture
def data():
    rng = np.random.default_rng(71)
    x = rng.normal(size=(320, len(FEATURES)))
    y = x[:, 0] + .4 * x[:, 1] > 0
    x[::9, 2] = np.nan
    rounds = [Round(str(i), i * 100, i * 100 + 1, i * 100 + 2, float(1 + 2 * int(value)), 1)
              for i, value in enumerate(y)]
    return x, y, rounds


@pytest.mark.parametrize("family", ["Logistic regression", "Random forest", "Extra trees", "CatBoost", "LightGBM", "XGBoost"])
def test_classifiers_reconstruct_from_database_receipt(tmp_path, data, family):
    x, y, _ = data
    active, unavailable = factories(71, family in ("CatBoost", "LightGBM", "XGBoost"))
    if family in unavailable:
        pytest.skip(f"{family} is unavailable in this runtime")
    state = {}
    with threadpool_limits(limits=2):
        expected = fit_predict(active[family], x, y, np.arange(260), np.arange(260, 320),
                               impute=family != "Logistic regression", receipt=state)
    state = archive(tmp_path, {"fitted_models": {family: state}})["fitted_models"][family]
    probe = x[260:]
    if family == "Logistic regression":
        replay = logistic_probability(probe, state)
    else:
        probe = imputed(probe, state["simpleimputer"])
        name = family.casefold().replace(" ", "")
        if family in ("Random forest", "Extra trees"):
            replay = tree_probability(probe, state[name + "classifier"])
        elif family == "CatBoost":
            from catboost import CatBoostClassifier

            native = tmp_path / "fixture.cbm"
            native.write_bytes(b64decode(state["catboostclassifier"]["state_base64"], validate=True))
            replay = CatBoostClassifier().load_model(str(native)).predict_proba(probe)[:, 1]
        elif family == "LightGBM":
            from lightgbm import Booster

            replay = Booster(model_str=state["lgbmclassifier"]["state"]).predict(probe, num_threads=2)
        else:
            from xgboost import Booster, DMatrix

            model = Booster(params={"nthread": 2})
            model.load_model(bytearray(b64decode(state["xgbclassifier"]["state_base64"], validate=True)))
            replay = model.predict(DMatrix(probe, nthread=2))
    np.testing.assert_allclose(replay, expected, atol=1e-7, rtol=1e-7)


def test_phase2_folds_and_calibration_reconstruct(tmp_path, data):
    x, y, rounds = data
    train = np.arange(240)
    tuning = tune(rounds, x, y, train, trials=3, time_limit=15.)
    source = np.array([.1, .2, .35, .4, .7, .85, .9])
    target = [0, 0, 1, 0, 1, 1, 1]
    iso = IsotonicRegression(out_of_bounds="clip").fit(source, target)
    saved = archive(tmp_path, {"fitted_models": {"isotonic": fitted_state(iso)}, "optimization": tuning})
    tuned = saved["optimization"]
    assert "optimization" in saved["fit_provenance"]["supporting_state_sha256"]
    outer = list(forward_folds(rounds, train, train[120:], 3))
    for trial in [row for row in tuned["trials"] if row["stage"] == "final_training_search"]:
        for (fit, score), fitted, partition, loss in zip(outer, trial["fitted_folds"],
                tuned["search_partitions"][trial["stage"]], trial["fold_brier"], strict=True):
            assert partition["training_sha256"] == fingerprint(rounds[i] for i in fit)
            assert partition["latest_training_receipt_us"] < partition["first_scoring_cutoff_us"]
            np.testing.assert_allclose(np.mean((logistic_probability(x[score], fitted) - y[score]) ** 2), loss, atol=1e-13)
    state = saved["fitted_models"]["isotonic"]
    probe = np.linspace(0, 1, 40)
    np.testing.assert_allclose(np.interp(probe, state["inputs"], state["outputs"]), iso.predict(probe))


def test_symbolic_fold_receipts_reconstruct_and_adapter_records_program(data):
    values, _, _ = data
    x = values[:, :2]
    y = 2.5 + .4 * x[:, 0] ** 2
    folds = [(x[:180], y[:180], x[180:], y[180:])]
    config = Configuration(engine="gplearn", optimizer="Grid", candidates=30, finalists=3, seconds=80)
    adapter = {}
    expressions, engine = adapter_expressions(x[:180], y[:180], config, Control(80), columns=("x", "z"), receipt=adapter)
    assert engine.startswith("gplearn") and expressions
    assert adapter["worker"]["diagnostics"]["program"] and adapter["worker"]["settings"]["random_state"] == config.seed
    receipt = {}
    ranked_expressions(folds, config, Control(80), expressions, columns=("x", "z"), receipt=receipt)
    stored = json.loads(json.dumps(receipt))
    sample = next(item for item in stored["trials"] if item["tree"] == ["var", "x"])
    params = sample["fold_fits"][0]
    replay = np.maximum(1, params["intercept"] + params["slope"] * x[180:, 0])
    assert np.mean(np.abs(y[180:] - replay)) == pytest.approx(params["mae"], abs=1e-13)


@pytest.mark.parametrize("family", ["Logarithmic regression", "Lognormal distribution fit",
                                    "Shifted exponential maximum likelihood", "Streak-conditioned median", "Markov chain"])
def test_numerical_point_families_reconstruct(data, family):
    rng = np.random.default_rng(110)
    x = rng.normal(size=(320, len(COLUMNS)))
    raw = rng.choice([1.3, 3., 8., 14.], size=(320, 32))
    y = raw[:, -2] * .5 + rng.random(320) + 1
    method = next(method for method in LIBRARY if method.name == family)
    fitted = fit_method(method, x, np.log(raw), y, 42)
    p = json.loads(json.dumps(fitted.parameters))
    observed, _ = fitted.predict(x[:9], np.log(raw[:9]))
    if family == "Logarithmic regression":
        replay = p["intercept"] + x[:9, COLUMNS.index("lag_1")] * p["coefficients"][0]
    elif family == "Lognormal distribution fit":
        replay = np.full(9, p["scale"])
    elif family == "Shifted exponential maximum likelihood":
        replay = np.full(9, p["shift"] + np.log(2) * p["scale"])
    elif family == "Streak-conditioned median":
        groups = [next((i for i, value in enumerate(row[-3:][::-1]) if value >= 2), 3) for row in raw[:9]]
        replay = [p["group_medians"][index] for index in groups]
    else:
        replay = [p["conditional_medians"][sum(value > edge for edge in p["buckets"])] for value in raw[:9, -1]]
    np.testing.assert_allclose(np.asarray(replay, dtype=float), observed, atol=1e-12)


def test_adaptive_kernel_and_filter_reconstruct():
    rng = np.random.default_rng(309)
    x = rng.random((260, len(TIME_COLUMNS)))
    y = 1 + rng.exponential(size=len(x))
    past = rng.normal(size=(len(x), 32))
    for kind in ("gaussian-process", "kalman"):
        method = next(item for item in TIME_LIBRARY if item.kind == kind)
        fit = fit_time_method(method, x, past, y)
        state = json.loads(json.dumps(fit.parameters))
        reference = []
        for probe, history in zip(x[:10], past[:10]):
            if kind == "kalman":
                point, sigma = np.log(state["prior"]), state["noise"]
                for sample in history:
                    sigma += state["noise"] * state["process_ratio"]
                    gain = sigma / (sigma + state["noise"])
                    point += (sample - point) * gain
                    sigma *= 1 - gain
            else:
                columns = [TIME_COLUMNS.index(name) for name in state["names"]]
                distance_squared = np.square(np.array(state["centers"]) - probe[columns]).sum(axis=1)
                point = state["target_log_mean"] + state["target_log_scale"] * np.dot(
                    np.exp(-distance_squared / 2), state["weights"])
            reference.append(np.exp(point))
        np.testing.assert_allclose(reference, fit.predict(x[:10], past[:10])[0], atol=1e-10)


def independent_network(torch, family, features, state):
    from torch.nn import functional as f

    p = {name: torch.as_tensor(value) for name, value in state.items()}

    def linear(x, name):
        return x @ p[name + ".weight"].T + p[name + ".bias"]

    if family in ("LSTM", "GRU"):
        width = p["recurrent.weight_hh_l0"].shape[1]
        h = torch.zeros(features.shape[0], width)
        cell = torch.zeros_like(h)
        for timestep in features.unbind(1):
            incoming = timestep @ p["recurrent.weight_ih_l0"].T + p["recurrent.bias_ih_l0"]
            hidden = h @ p["recurrent.weight_hh_l0"].T + p["recurrent.bias_hh_l0"]
            if family == "LSTM":
                gate_in, gate_forget, proposed, gate_out = (incoming + hidden).chunk(4, dim=-1)
                cell = gate_forget.sigmoid() * cell + gate_in.sigmoid() * proposed.tanh()
                h = gate_out.sigmoid() * cell.tanh()
            else:
                ir, iz, inn = incoming.chunk(3, dim=-1)
                hr, hz, hn = hidden.chunk(3, dim=-1)
                z = (iz + hz).sigmoid()
                h = (1 - z) * (inn + (ir + hr).sigmoid() * hn).tanh() + z * h
        value = h
    elif family == "Temporal Convolutional Network":
        h = linear(features, "input").transpose(1, 2) if p["input.weight"].ndim == 2 else f.conv1d(
            features.transpose(1, 2), p["input.weight"], p["input.bias"])
        for index, dilation in enumerate((1, 2, 4)):
            key = f"blocks.{index}"
            values = f.conv1d(f.pad(h, (2 * dilation, 0)), p[key + ".weight"], p[key + ".bias"], dilation=dilation)
            h = h + values.relu()
        value = h[..., -1]
    else:
        h = linear(features, "input") + p["positions"]
        prefix = "encoder.layers.0."
        q, k, v = (h @ p[prefix + "self_attn.in_proj_weight"].T + p[prefix + "self_attn.in_proj_bias"]).chunk(3, dim=-1)
        batch, steps, width = q.shape
        q, k, v = [item.reshape(batch, steps, 2, width // 2).transpose(1, 2) for item in (q, k, v)]
        attention = (q @ k.transpose(-1, -2)) / (width // 2) ** .5
        attention = attention.masked_fill(p["causal_mask"], -float("inf")).softmax(dim=-1)
        transformed = (attention @ v).transpose(1, 2).reshape(batch, steps, width)
        for index in (1, 2):
            residual = (linear(transformed, prefix + "self_attn.out_proj") if index == 1 else
                        linear(linear(h, prefix + "linear1").relu(), prefix + "linear2"))
            norm = prefix + f"norm{index}"
            h = f.layer_norm(h + residual, (width,), p[norm + ".weight"], p[norm + ".bias"])
        value = h[:, -1]
    return linear(value, "output").squeeze(-1).sigmoid().numpy()


def test_reconstruct_each_sequence_architecture_and_hmm(tmp_path, data):
    enable_optional_runtime()
    torch = pytest.importorskip("torch")
    pytest.importorskip("hmmlearn")
    x, y, rounds = data
    train, score = np.arange(180), np.arange(180, 190)
    expected, unavailable, runtime = sequence_predictions(rounds, x, y, train, score, "cpu", 71, None)
    assert not unavailable
    states = archive(tmp_path, {"fitted_models": runtime["fitted_models"]})["fitted_models"]
    for family in NEURAL_MODELS:
        model = states[family]
        assert len(model["training"]["epoch_losses"]) == runtime["settings"]["epochs"]
        prep = model["preprocessing"]
        scaled = np.clip((x - prep["center"]) / prep["scale"], -10, 10)
        missing = np.isnan(scaled)
        prepared = np.column_stack((np.where(missing, 0, scaled), missing, np.ones(len(x))))
        windows = np.stack([prepared[i - 15:i + 1] for i in score]).astype(np.float32)
        actual = independent_network(torch, family, torch.from_numpy(windows), model["network"])
        np.testing.assert_allclose(actual, expected[family], atol=2e-7, rtol=2e-7)
    state = states[HMM]
    probabilities = []
    for index in score:
        posterior = np.array(state["initial"])
        emissions = np.array(state["emissions"])
        for n in range(index - 16, index):
            posterior = posterior * emissions[:, int(y[n])]
            posterior = posterior / sum(posterior) @ np.array(state["transitions"])
        probabilities.append(posterior @ emissions[:, 1])
    np.testing.assert_allclose(probabilities, expected[HMM], atol=1e-12)


@pytest.mark.parametrize("family", ["ARIMA", "SARIMA", "Hidden Markov model"])
def test_reconstruct_sequential_point_formulas(family):
    rounds = synthetic_rounds("known", 42, 540)
    x, history, _ = replay_matrix(rounds, 2., lambda: None)
    method = next(item for item in LIBRARY if item.name == family)
    y = np.asarray([row.multiplier for row in rounds[:300]])
    fit = fit_method(method, x[:300], history[:300], y, 42)
    assert fit.convergence
    p = json.loads(json.dumps(fit.parameters))
    manual = []
    for past in history[310:322]:
        if family == "Hidden Markov model":
            transition = np.asarray(p["transition"])
            emissions = np.asarray(p["emission"])
            state = np.asarray(p["starting"])
            for step, value in enumerate(past[-8:]):
                if step:
                    state = state @ transition
                symbol = sum(np.exp(value) > edge for edge in p["buckets"])
                state = state * emissions[:, symbol]
                state /= state.sum()
            probabilities = state @ transition @ emissions
            manual.append(p["bucket_medians"][np.searchsorted(np.cumsum(probabilities), .5)])
        else:
            period = p["order"][-1]
            phi, theta, seasonal = (*p["coefficients"], 0.)[:3]
            differences = np.diff(past[-32:])
            residual = 0.
            for i, difference in enumerate(differences):
                innovation = difference - (phi * differences[i - 1] if i else 0.)
                if period and i >= period:
                    innovation -= seasonal * differences[i - period]
                    if i > period:
                        innovation += phi * seasonal * differences[i - period - 1]
                residual = innovation - theta * residual
            delta = phi * differences[-1]
            if period:
                delta += seasonal * (differences[-period] - phi * differences[-period - 1])
            manual.append(np.exp(past[-1] + delta + theta * residual))
    np.testing.assert_allclose(manual, fit.predict(x[310:322], history[310:322])[0], rtol=1e-12)


def test_reconstruct_benchmark_ensembles_and_isolation(tmp_path, data):
    _, labels, rounds = data
    with threadpool_limits(limits=2):
        report = benchmark(rounds, 2., 71)
    saved = archive(tmp_path, report)
    state = saved["fitted_models"]
    portions, _ = split_indices(rounds)
    split = portions["holdout"]
    matrix = make_features(rounds, 2.)[0][split]
    models = {
        "Logistic regression": logistic_probability(matrix, state["Logistic regression"]),
        "Historical frequency": np.full(len(split), state["Historical frequency"]["probability"]),
        "Empirical distribution": np.full(len(split), state["Empirical distribution"]["probability"]),
    }
    for family in ("Random forest", "Extra trees"):
        fitted = state[family]
        prepared = imputed(matrix, fitted["simpleimputer"])
        models[family] = tree_probability(prepared, fitted[family.replace(" ", "").casefold() + "classifier"])
    weighted = state["Weighted average"]
    combined = np.column_stack([models[member] for member in weighted["components"]])
    observed = models["Weighted average"] = combined @ weighted["weights"]
    assert np.mean((labels[split] - observed) ** 2) == pytest.approx(saved["models"]["Weighted average"]["holdout"]["brier"])

    isolation = saved["drift"]["fitted_isolation"]

    def extra(n):
        if n <= 2:
            return float(n == 2)
        return 2 * (np.log(n - 1) + np.euler_gamma) - 2 * (n - 1) / n

    scores = []
    for row in np.nan_to_num(matrix).astype(np.float32):
        depth = 0.
        for tree in isolation["trees"]:
            i, edges = 0, 0
            while tree["left"][i] >= 0:
                feature = tree["columns"][tree["feature"][i]]
                i = tree["left" if row[feature] <= tree["threshold"][i] else "right"][i]
                edges += 1
            depth += edges + extra(tree["counts"][i])
        scores.append(-2 ** (-depth / (len(isolation["trees"]) * extra(isolation["max_samples"]))))
    assert sum(value < isolation["offset"] for value in scores) == saved["drift"]["isolation_forest_flags"]
    from base64 import b64decode
    from zlib import decompress

    from n_crash.model_provenance import numeric_input_identity, state_digest

    receipt = saved["drift"]["isolation_optimization"]
    settings, stopping = receipt["settings"], receipt["stopping"]
    assert settings["effective"]["max_samples"] == 256 and settings["resolved_max_samples"] == min(256, len(portions["train"]))
    assert stopping["status"] == "fixed_round_budget" and stopping["rounds_completed"] == 48
    assert not stopping["objective_history_available"] and stopping["state_sha256"] == state_digest(isolation)
    prepared = make_features(rounds, 2.)[0]
    for label, partition in (("training_matrix", "train"), ("scoring_matrix", "holdout")):
        serialized = settings[label]
        expected = np.ascontiguousarray(np.nan_to_num(prepared[portions[partition]]), dtype="<f4")
        assert decompress(b64decode(serialized["bytes_base64"])) == expected.tobytes()
        assert numeric_input_identity(expected)["values_sha256"] == serialized["values_sha256"]
    flags = np.asarray([value < isolation["offset"] for value in scores], dtype=np.uint8)
    assert settings["holdout_flags"] == numeric_input_identity(flags)
