"""Read-only inference from versioned threshold benchmark state."""

from base64 import b64decode
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from .model_provenance import state_digest
from .optimizer_evidence import fitted_optimizer, model_optimization
from .research import decode_run
from .research_data import FEATURES, fingerprint, load_rounds, make_features, split_indices
from .research_models import BASELINE, MODEL_VERSION, probability_logit
from .sequence_models import HMM, NEURAL_MODELS
from .sequence_replay import SequenceInputs, hmm_kernel, neural_kernel
from .storage import connect


PROBABILITY_TOLERANCE = 1e-12
FORESTS = {"Random forest": "randomforestclassifier", "Extra trees": "extratreesclassifier"}
BOOSTERS = {"CatBoost": ("catboostclassifier", "catboost-cbm"), "LightGBM": ("lgbmclassifier", "lightgbm-text"),
            "XGBoost": ("xgbclassifier", "xgboost-ubj")}


def vector(values, size):
    if (not isinstance(values, list) or len(values) != size
            or any(type(value) not in (int, float) or not np.isfinite(value) for value in values)):
        raise ValueError("The archived benchmark has incompatible numerical state.")
    return np.array(values, dtype=float)


def indices(values, width):
    if not isinstance(values, list) or any(type(i) is not int or not 0 <= i < width for i in values):
        raise ValueError("The archived benchmark has invalid feature indices.")
    return np.array(values, dtype=np.intp)


def imputer(state, width):
    stored = state["fill"]
    if not isinstance(stored, list) or len(stored) != width:
        raise ValueError("The archived imputer does not match the feature order.")
    keep = np.array([value is not None for value in stored])
    fill = vector([value for value in stored if value is not None], int(keep.sum()))
    indicators = indices(state["missing_indicators"], width)
    if np.any(np.diff(indicators) <= 0):
        raise ValueError("The archived missing indicators are out of order.")

    def prepare(inputs):
        missing = np.isnan(inputs)
        values = np.where(missing[:, keep], fill, inputs[:, keep]).astype(inputs.dtype)
        return np.ascontiguousarray(np.column_stack((values, missing[:, indicators])))

    return prepare, len(fill) + len(indicators)


def binary_classes(state):
    if state["classes"] != [False, True] or any(type(label) not in (bool, int) for label in state["classes"]):
        raise ValueError("The archived benchmark requires binary classes ordered negative, positive.")


def logistic_kernel(state, width):
    binary_classes(state)
    coefficients, = state["coefficients"]
    model = LogisticRegression()
    model.coef_ = vector(coefficients, width).reshape(1, width)
    model.intercept_ = vector(state["intercept"], 1)
    model.classes_ = np.array(state["classes"])
    model.n_features_in_ = width
    return lambda matrix: model.predict_proba(matrix)[:, 1]


def logistic_pipeline(state, width):
    prepare, width = imputer(state["simpleimputer"], width)
    scaling = state["standardscaler"]
    mean, scale = vector(scaling["mean"], width), vector(scaling["scale"], width)
    if np.any(scale <= 0):
        raise ValueError("The archived scaler requires positive scales.")
    scaler = StandardScaler(copy=False)
    scaler.mean_, scaler.scale_, scaler.n_features_in_ = mean, scale, width
    predict = logistic_kernel(state["logisticregression"], width)
    # Use the installed scaler's float32 rounding and logistic scoring contract.
    return lambda inputs: predict(scaler.transform(prepare(inputs)))


def tree_kernel(tree, width):
    size = len(tree["left"])
    node_vectors = [tree[name] for name in ("left", "right", "feature", "missing_goes_left")]
    if not size or any(not isinstance(values, list) or len(values) != size for values in node_vectors):
        raise ValueError("The archived tree has incompatible node arrays.")
    if any(type(value) not in (int, bool) for value in node_vectors[-1]) or any(
            type(value) is not int for values in node_vectors[:3] for value in values):
        raise ValueError("The archived tree has invalid node indices.")
    left, right, features, missing_left = (np.array(values, dtype=np.intp) for values in node_vectors)
    thresholds = vector(tree["threshold"], size)
    values = np.asarray(tree["value"], dtype=float)
    branch = left != -1
    children = np.column_stack((left[branch], right[branch]))
    if (np.any(right[~branch] != -1) or np.any(children <= np.flatnonzero(branch)[:, None])
            or not np.array_equal(np.sort(children.ravel()), np.arange(1, size))
            or np.any((features[branch] < 0) | (features[branch] >= width))
            or np.any((missing_left < 0) | (missing_left > 1))):
        raise ValueError("The archived tree has invalid topology or split features.")
    if values.shape != (size, 1, 2) or not np.isfinite(values).all() or np.any(values < 0):
        raise ValueError("The archived tree has invalid class values.")
    totals = values[~branch, 0].sum(axis=1)
    if not np.isfinite(totals).all() or np.any(totals <= 0):
        raise ValueError("The archived tree has empty leaves.")
    probabilities = np.zeros(size)
    probabilities[~branch] = values[~branch, 0, 1] / totals

    def predict(inputs):
        nodes = np.zeros(len(inputs), dtype=np.intp)
        rows = np.flatnonzero(branch[nodes])
        while len(rows):
            splits = nodes[rows]
            values = inputs[rows, features[splits]]
            go_left = np.where(np.isnan(values), missing_left[splits], values <= thresholds[splits])
            nodes[rows] = np.where(go_left, left[splits], right[splits])
            rows = rows[branch[nodes[rows]]]
        return probabilities[nodes]

    return predict


def forest_kernel(state, width):
    binary_classes(state)
    trees = state["trees"]
    if not isinstance(trees, list) or not trees:
        raise ValueError("The archived ensemble has no fitted trees.")
    predictors = [tree_kernel(tree, width) for tree in trees]

    def predict(inputs):
        # scikit-learn trees coerce feature coordinates to float32 before traversal.
        with np.errstate(over="ignore"):
            values = inputs.astype(np.float32, copy=False)
        if np.isinf(values).any():
            raise ValueError("Tree features exceed the benchmark's float32 range.")
        probabilities = np.zeros(len(values))
        for tree in predictors:
            probabilities += tree(values)
        return probabilities / len(predictors)

    return predict


def decode_booster(model, state):
    _, expected = BOOSTERS[model]
    if state["format"] != expected:
        raise ValueError("The archived boosted-tree format is incompatible with the selected model.")
    try:
        if model == "LightGBM":
            from lightgbm import Booster

            return Booster(model_str=state["state"])
        payload = b64decode(state["state_base64"], validate=True)
        if model == "CatBoost":
            from catboost import CatBoostClassifier

            with TemporaryDirectory(prefix="ncrash-catboost-replay-") as folder:
                model_path = Path(folder) / "benchmark.cbm"
                model_path.write_bytes(payload)
                native = CatBoostClassifier().load_model(str(model_path))
            binary_classes({"classes": native.classes_.tolist()})
            return native
        from xgboost import Booster

        native = Booster(params={"nthread": 2})
        native.load_model(bytearray(payload))
        return native
    except ImportError as error:
        raise ValueError(f"The optional {model} runtime is required to restore this archived benchmark.") from error


def booster_kernel(model, state):
    native = decode_booster(model, state)
    if model == "LightGBM":
        return lambda inputs: native.predict(inputs, num_threads=2)
    if model == "CatBoost":
        return lambda inputs: native.predict_proba(inputs, thread_count=2)[:, 1]
    return native.inplace_predict


def benchmark_kernel(model, states, width, active, sequence_metadata):
    if model in active:
        raise ValueError("The archived benchmark has a cyclic model dependency.")
    if model not in states:
        raise ValueError("The selected benchmark model has no archived fitted state.")
    state = states[model]
    if model == HMM:
        return hmm_kernel(state, sequence_metadata)
    if model in NEURAL_MODELS:
        return neural_kernel(model, state, sequence_metadata, width)
    if model == "Logistic regression":
        predict = logistic_pipeline(state, width)
        return lambda inputs, _: predict(inputs)
    if model in FORESTS or model in BOOSTERS:
        prepare, width = imputer(state["simpleimputer"], width)
        predict = (forest_kernel(state[FORESTS[model]], width) if model in FORESTS else
                   booster_kernel(model, state[BOOSTERS[model][0]]))
        return lambda inputs, _: predict(prepare(inputs))
    if model in (BASELINE, "Empirical distribution"):
        value, = vector([state["probability"]], 1)
        if not 0 <= value <= 1:
            raise ValueError("The archived baseline is outside the probability range.")
        return lambda inputs, _: np.full(len(inputs), value)
    if model in ("Simple average", "Weighted average", "Stacked logistic regression"):
        names = state["components"]
        if (not isinstance(names, list) or not names or any(type(name) is not str for name in names)
                or len(set(names)) != len(names)):
            raise ValueError("The archived ensemble has invalid components.")
        components = [benchmark_kernel(name, states, width, active | {model}, sequence_metadata) for name in names]
        if model == "Stacked logistic regression":
            combine = logistic_kernel(state, len(names))
        elif model == "Weighted average":
            weights = vector(state["weights"], len(names))
            if np.any(weights < 0) or not np.isclose(weights.sum(), 1., rtol=0, atol=PROBABILITY_TOLERANCE):
                raise ValueError("The archived ensemble weights are outside the probability domain.")
            combine = lambda values: values @ weights
        else:
            combine = lambda values: values.mean(axis=1)
        return lambda inputs, sequence: combine(np.column_stack([predict(inputs, sequence) for predict in components]))
    if model in ("Platt calibration", "Isotonic calibration"):
        source = state["source"]
        if type(source) is not str:
            raise ValueError("The archived calibration source is invalid.")
        raw = benchmark_kernel(source, states, width, active | {model}, sequence_metadata)
        if model == "Platt calibration":
            platt = logistic_kernel(state, 1)
            return lambda inputs, sequence: platt(probability_logit(raw(inputs, sequence)))
        knots = vector(state["inputs"], len(state["inputs"]))
        values = vector(state["outputs"], len(knots))
        if (not len(knots) or np.any(np.diff(knots) <= 0) or np.any((knots < 0) | (knots > 1))
                or np.any(np.diff(values) < 0) or np.any((values < 0) | (values > 1))):
            raise ValueError("The archived isotonic calibration has invalid knots or probabilities.")
        if evidence := state.get("optimization"):
            settings = evidence["settings"]
            expected = {"status": "pool_adjacent_violators_solution", "iterations": None, "knots": len(knots)}
            if (settings["training_rows"] < len(knots) or settings["effective"]["out_of_bounds"] != "clip"
                    or settings["effective"]["increasing"] is not True
                    or evidence != fitted_optimizer("isotonic", settings, expected,
                                                    {"inputs": state["inputs"], "outputs": state["outputs"]})):
                raise ValueError("The isotonic optimizer receipt conflicts with the fitted mapping.")
        return lambda inputs, sequence: np.interp(raw(inputs, sequence), knots, values)
    raise ValueError("The archived model has no verified benchmark restorer.")


@dataclass(frozen=True)
class RestoredBenchmark:
    model: str
    columns: tuple
    predict: object
    run_id: str
    record_sha256: str
    state_sha256: str
    dataset_sha256: str
    threshold: float
    holdout: dict | None
    cutoff: str
    since: str | None
    recorded_session: int | None
    cutoff_exclusive: bool = False

    def evaluate(self, matrix, *, columns):
        return self._evaluate(matrix, columns, None)

    def _evaluate(self, matrix, columns, sequence):
        values = np.asarray(matrix)
        if tuple(columns) != self.columns or values.ndim != 2 or values.shape[1] != len(self.columns) or not len(values):
            raise ValueError("Probe columns must match the archived benchmark preprocessing order.")
        values = values.astype(np.float32 if values.dtype == np.float32 else np.float64, copy=False)
        if np.isinf(values).any():
            raise ValueError("Benchmark probes require finite features or missing values.")
        result = np.asarray(self.predict(values, sequence), dtype=float)
        if (result.shape != (len(values),) or not np.isfinite(result).all()
                or np.any((result < -PROBABILITY_TOLERANCE) | (result > 1 + PROBABILITY_TOLERANCE))):
            raise ValueError("The restored benchmark did not produce valid probabilities.")
        return result

    def replay_holdout(self, rounds):
        """Evaluate the exact archived cohort and compare its recorded probabilities when available."""
        rounds = tuple(rounds)
        if fingerprint(rounds) != self.dataset_sha256 or self.columns != tuple(FEATURES):
            raise ValueError("The probe cohort or feature definitions differ from the archived benchmark.")
        partitions, _ = split_indices(rounds)
        holdout = partitions["holdout"]
        matrix, _ = make_features(rounds, self.threshold)
        cohort = [rounds[index] for index in holdout]
        identifiers = [round_.identifier for round_ in cohort]
        cohort_hash = fingerprint(cohort)
        score = np.concatenate(tuple(partitions.values())).astype(np.intp, copy=False)
        sequence = SequenceInputs(rounds, matrix, score, len(score) - len(holdout), self.threshold)
        observed = self._evaluate(matrix[holdout], self.columns, sequence)
        expected = None
        if self.holdout is not None:
            if not isinstance(self.holdout, dict) or not isinstance(self.holdout.get("probabilities"), dict):
                raise ValueError("The archived benchmark holdout trace is malformed.")
            if self.holdout.get("cohort_sha256") != cohort_hash or self.holdout.get("round_ids") != identifiers:
                raise ValueError("The archived benchmark holdout identities differ from the probe cohort.")
            expected = self.holdout["probabilities"].get(self.model)
        max_error = None
        if expected is not None:
            archived = vector(expected, len(observed))
            max_error = float(np.max(np.abs(observed - archived)))
            if max_error > PROBABILITY_TOLERANCE:
                raise ValueError("Reconstructed probabilities differ from the archived benchmark holdout.")
        return {"round_ids": identifiers, "cohort_sha256": cohort_hash, "probabilities": observed.tolist(),
                "archive_trace_verified": max_error is not None, "max_absolute_difference": max_error}

    def replay_capture(self, path):
        """Recover the original benchmark cohort from the capture using its archived time window."""
        rounds, _ = load_rounds(path, self.cutoff, recorded_session=self.recorded_session, since=self.since,
                                cutoff_exclusive=self.cutoff_exclusive)
        return self.replay_holdout(rounds)


def read_benchmark_archive(path, run_id):
    with closing(connect(path, read_only=True)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone()
        archive = decode_run(row)
    if (archive is None or archive["version"] != MODEL_VERSION or archive.get("status") != "completed"
            or archive.get("fit_provenance", {}).get("fitted_state", {}).get("location") != "fitted_models"):
        raise ValueError("The selected archive lacks supported benchmark fitted-state provenance.")
    return archive, row["digest"]


def read_benchmark_optimization(path, run_id):
    """Read archived solver settings and stopping evidence without fitting or loading estimators."""
    archive, digest = read_benchmark_archive(path, run_id)
    states = archive["fitted_models"]
    settings = archive.get("sequence_models", {}).get("settings", {})
    training_rows = archive.get("fitted_inputs", {}).get("training_partition", {}).get("training_count")
    models = {}
    for name, kind in (("Logistic regression", "logistic"), ("Stacked logistic regression", "logistic"),
                       ("Platt calibration", "logistic"), (HMM, "hmm"), *((name, "neural") for name in NEURAL_MODELS)):
        if name not in states:
            models[name] = {"status": "unavailable", "recorded": {}}
            continue
        state = states[name]
        model = state.get("logisticregression", state) if name == "Logistic regression" and isinstance(state, dict) else state
        models[name] = {"state_sha256": state_digest(state), **model_optimization(kind, model, settings, training_rows)}
    for name, key in (*FORESTS.items(), *((name, config[0]) for name, config in BOOSTERS.items())):
        if name in states:
            state = states[name]
            models[name] = {"state_sha256": state_digest(state), **model_optimization("tree", state[key], settings, training_rows)}
    return {"run_id": run_id, "record_sha256": digest,
            "fitted_state_sha256": archive["fit_provenance"]["fitted_state"]["sha256"], "models": models}


def restore_benchmark(path, run_id, model):
    """Restore one fitted benchmark classifier without refitting or changing its archive."""
    archive, digest = read_benchmark_archive(path, run_id)
    return restore_benchmark_state(archive, digest, model)


def restore_benchmark_state(archive, digest, model):
    try:
        names = archive["preprocessing"]["columns"]
        if not isinstance(names, list) or not names or any(type(name) is not str for name in names) or len(names) != len(set(names)):
            raise ValueError("The archive has invalid benchmark preprocessing columns.")
        states = archive["fitted_models"]
        threshold, = vector([archive["threshold"]], 1)
        if threshold <= 1:
            raise ValueError("The archived benchmark threshold must exceed 1×.")
        predict = benchmark_kernel(model, states, len(names), set(), archive.get("sequence_models"))
        dataset, config = archive["dataset"], archive["configuration"]
        return RestoredBenchmark(model, tuple(names), predict, archive["id"], digest, state_digest(states[model]),
                                 dataset["sha256"], threshold, archive.get("holdout_replay"), dataset["cutoff"],
                                 dataset.get("since", config.get("since")), config.get("recorded_session"),
                                 dataset.get("cutoff_exclusive") is True)
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("The archived benchmark model state or preprocessing is incomplete.") from error
