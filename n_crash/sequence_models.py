"""Bounded offline sequence models with chronological feature windows."""

from contextlib import nullcontext
from importlib import import_module
import sys

import numpy as np

from .research_control import check_cancelled
from .diagnostics import calculation_failure
from .optimizer_evidence import hmm_stopping, neural_stopping, receipt as optimizer_receipt
from .storage import ROOT


NEURAL_MODELS = ("LSTM", "GRU", "Temporal Convolutional Network", "Temporal Transformer")
HMM = "Hidden Markov Model"
SETTINGS = {"window": 16, "max_gap_us": 60_000_000, "epochs": 4, "batch": 128,
            "width": 16, "learning_rate": .003, "hmm_states": 2, "hmm_iterations": 30}
HMM_OPTIONS = {"n_components": SETTINGS["hmm_states"], "n_features": 2, "n_iter": SETTINGS["hmm_iterations"],
               "tol": .001, "emissionprob_prior": 1.1, "transmat_prior": 1.1, "startprob_prior": 1.1,
               "implementation": "scaling"}


def enable_optional_runtime():
    runtime = ROOT / "research-runtime"
    if runtime.is_dir() and str(runtime) not in sys.path:
        sys.path.append(str(runtime))


def convolution_precision(torch, allow_tf32):
    if allow_tf32 is None:
        return nullcontext()
    cudnn = torch.backends.cudnn
    return cudnn.flags(enabled=cudnn.enabled, benchmark=cudnn.benchmark, benchmark_limit=cudnn.benchmark_limit,
                       deterministic=cudnn.deterministic, allow_tf32=allow_tf32)


def sequence_starts(rounds):
    begins = np.empty(len(rounds), dtype=np.intp)
    start = 0
    for i, row in enumerate(rounds):
        if i and (row.session != rounds[i - 1].session
                  or row.start - rounds[i - 1].crash > SETTINGS["max_gap_us"]):
            start = i
        begins[i] = start
    return begins


def window_indices(begins, indices, *, lookback=SETTINGS["window"], previous_only=False):
    end = -1 if previous_only else 0
    offsets = np.arange(end - lookback + 1, end + 1)
    past = indices[:, None] + offsets
    valid = past >= begins[indices, None]
    return np.maximum(past, 0), valid


def fit_transform_features(matrix, train, *, receipt=None):
    training = matrix[train].astype(np.float64)
    observed = np.isfinite(training)
    count = np.maximum(observed.sum(axis=0), 1)
    center = np.where(observed, training, 0).sum(axis=0) / count
    variance = np.where(observed, (training - center) ** 2, 0).sum(axis=0) / count
    scale = np.sqrt(np.where(variance > 1e-12, variance, 1))
    if receipt is not None:
        receipt.update(center=center.tolist(), scale=scale.tolist())
    return transform_features(matrix, center, scale)


def transform_features(matrix, center, scale):
    scaled = np.clip((matrix - center) / scale, -10, 10)
    missing = ~np.isfinite(scaled)
    return np.column_stack((np.where(missing, 0, scaled), missing, np.ones(len(matrix)))).astype(np.float32)


def build_network(torch, name, feature_count):
    nn = torch.nn
    width = SETTINGS["width"]
    if name in ("LSTM", "GRU"):
        recurrent = getattr(nn, name)(feature_count, width, batch_first=True)

        class Recurrent(nn.Module):
            def __init__(self):
                super().__init__()
                self.recurrent = recurrent
                self.output = nn.Linear(width, 1)

            def forward(self, inputs):
                sequence, _ = self.recurrent(inputs)
                return self.output(sequence[:, -1]).squeeze(-1)

        return Recurrent()

    if name == "Temporal Convolutional Network":
        class TemporalConv(nn.Module):
            def __init__(self):
                super().__init__()
                self.input = nn.Conv1d(feature_count, width, 1)
                self.blocks = nn.ModuleList(
                    nn.Conv1d(width, width, 3, dilation=d, padding=2 * d) for d in (1, 2, 4)
                )
                self.output = nn.Linear(width, 1)

            def forward(self, inputs):
                hidden = self.input(inputs.transpose(1, 2))
                for conv in self.blocks:
                    hidden = hidden + conv(hidden)[..., :hidden.shape[-1]].relu()
                return self.output(hidden[..., -1]).squeeze(-1)

        return TemporalConv()

    class TemporalTransformer(nn.Module):
        def __init__(self):
            super().__init__()
            size = SETTINGS["window"]
            self.input = nn.Linear(feature_count, width)
            self.positions = nn.Parameter(torch.zeros(size, width))
            layer = nn.TransformerEncoderLayer(width, 2, width * 2, dropout=0, batch_first=True)
            self.encoder = nn.TransformerEncoder(layer, 1, enable_nested_tensor=False)
            self.register_buffer("causal_mask", torch.ones(size, size, dtype=torch.bool).triu(1))
            self.output = nn.Linear(width, 1)

        def forward(self, inputs):
            hidden = self.input(inputs) + self.positions
            sequence = self.encoder(hidden, mask=self.causal_mask)
            return self.output(sequence[:, -1]).squeeze(-1)

    return TemporalTransformer()


def network_batch(torch, features, begins, indices, device):
    past, valid = window_indices(begins, indices)
    return torch.as_tensor(np.where(valid[..., None], features[past], 0), device=device)


def score_network(torch, model, features, begins, score, device, cancel=None):
    model.eval()
    result = []
    with torch.inference_mode():
        for start in range(0, len(score), SETTINGS["batch"]):
            check_cancelled(cancel)
            batch = network_batch(torch, features, begins, score[start:start + SETTINGS["batch"]], device)
            result.append(model(batch).sigmoid().cpu().numpy())
    return np.concatenate(result).astype(float)


def neural_predictions(torch, name, features, target, train, score, begins, device, seed, cancel, *, receipt=None,
                       diagnostics=None):
    train = np.asarray(train)
    rng = np.random.default_rng(seed)
    devices = [torch.cuda.current_device()] if device == "cuda" else []
    with torch.random.fork_rng(devices=devices):
        torch.manual_seed(seed)
        model = build_network(torch, name, features.shape[1]).to(device)
        optimizer = torch.optim.AdamW(model.parameters(), lr=SETTINGS["learning_rate"])
        objective = torch.nn.BCEWithLogitsLoss()
        updates = 0
        for _ in range(SETTINGS["epochs"]):
            shuffled = rng.permutation(train)
            total = torch.zeros((), device=device) if diagnostics is not None else None
            for start in range(0, len(train), SETTINGS["batch"]):
                check_cancelled(cancel)
                indices = shuffled[start:start + SETTINGS["batch"]]
                labels = torch.as_tensor(target[indices].astype(np.float32), device=device)
                optimizer.zero_grad()
                batch = network_batch(torch, features, begins, indices, device)
                loss = objective(model(batch), labels)
                loss.backward()
                optimizer.step()
                updates += 1
                if total is not None:
                    total += loss.detach() * len(indices)
            if diagnostics is not None:
                diagnostics.setdefault("epoch_losses", []).append(float(total.item() / len(train)))
        if diagnostics is not None:
            settings = {"optimizer": type(optimizer).__name__, "objective": type(objective).__name__,
                        "objective_reduction": objective.reduction, "device": device, "seed": seed,
                        "epoch_limit": SETTINGS["epochs"], "batch_size": SETTINGS["batch"],
                        "shuffle": "numpy.default_rng.permutation", "learning_rate_schedule": "constant",
                        "parameters": {key: value for key, value in optimizer.param_groups[0].items() if key != "params"}}
            observations = neural_stopping(settings, diagnostics["epoch_losses"], len(train), updates)
            diagnostics["optimization"] = optimizer_receipt("neural", settings, observations)
        result = score_network(torch, model, features, begins, score, device, cancel)
        if receipt is not None:
            receipt.update({key: value.detach().cpu().tolist() for key, value in model.state_dict().items()})
    return result


def forward_hmm(model, rounds, target, score, begins):
    """Infer with only earlier outcomes received before the current round."""
    past, valid = window_indices(begins, score, previous_only=True)
    available = np.asarray([row.available for row in rounds], dtype=np.int64)
    cutoffs = np.asarray([rounds[index].start for index in score], dtype=np.int64)
    states = np.broadcast_to(model.startprob_, (len(score), model.n_components)).copy()
    emissions = model.emissionprob_
    for index, active in zip(past.T, valid.T):
        visible = active & (available[index] < cutoffs)
        row = states[visible] * emissions[:, target[index[visible]].astype(int)].T
        states[visible] = row / row.sum(axis=1, keepdims=True)
        states[active] = states[active] @ model.transmat_
    return states @ emissions[:, 1]


def hmm_predictions(factory, rounds, target, train, score, begins, seed, *, receipt=None):
    train = np.asarray(train)
    edges = np.flatnonzero((np.diff(train) != 1) | (np.diff(begins[train]) != 0)) + 1
    lengths = np.diff(np.r_[0, edges, len(train)])
    model = factory(random_state=seed, **HMM_OPTIONS)
    settings = model.get_params(deep=False) if receipt is not None else None
    model.fit(target[train].astype(int).reshape(-1, 1), lengths=lengths)
    if receipt is not None:
        history = [float(value) if np.isfinite(value) else None for value in model.monitor_.history]
        stopping = hmm_stopping(settings, model.monitor_.iter, history)
        receipt.update(initial=model.startprob_.tolist(), transitions=model.transmat_.tolist(),
                       emissions=model.emissionprob_.tolist(), seed=seed, segment_lengths=lengths.tolist(),
                       optimization=optimizer_receipt("hmm", settings, stopping),
                       convergence={"iterations": model.monitor_.iter, "iteration_limit": model.n_iter,
                                    "tolerance": model.tol, "converged": bool(model.monitor_.converged),
                                    "log_likelihood": history})
    return forward_hmm(model, rounds, target, score, begins)


def sequence_predictions(rounds, matrix, target, train, score, device, seed, cancel, *, methods=None):
    enable_optional_runtime()
    selected = (*NEURAL_MODELS, HMM) if methods is None else methods
    neural = tuple(name for name in NEURAL_MODELS if name in selected)
    predictions, unavailable = {}, {}
    runtime = {"requested_device": device, "models": {}, "settings": SETTINGS, "fitted_models": {}}
    fallback_reason = None
    check_cancelled(cancel)
    torch = hmm = None
    if neural:
        try:
            torch = import_module("torch")
        except (ImportError, OSError):
            unavailable.update(dict.fromkeys(neural, "The optional PyTorch runtime could not load."))
    if torch is not None and device == "cuda":
        if not torch.cuda.is_available():
            fallback_reason = "cuda_unavailable"
        else:
            runtime["gpu"] = torch.cuda.get_device_name()
            runtime["cuda_version"] = torch.version.cuda
    if torch is not None:
        runtime["torch_version"] = str(torch.__version__)
    if HMM in selected:
        try:
            hmm = import_module("hmmlearn.hmm").CategoricalHMM
            runtime["hmmlearn_version"] = import_module("hmmlearn").__version__
        except (ImportError, OSError):
            unavailable[HMM] = "The optional hmmlearn runtime could not load."
    if np.unique(target[train]).size < 2:
        reason = "The training partition contains only one outcome class."
        unavailable.update(dict.fromkeys(selected, reason))
        return predictions, unavailable, runtime

    begins = sequence_starts(rounds)
    if torch is not None:
        torch.set_num_threads(2)
        preprocessing = {}
        features = fit_transform_features(matrix, train, receipt=preprocessing)
        for name in neural:
            check_cancelled(cancel)

            def fit(actual_device):
                state, diagnostics = {}, {"seed": seed, "device": actual_device, "optimizer": "AdamW"}
                if actual_device == "cuda" and name == "Temporal Convolutional Network":
                    diagnostics["cudnn_tf32"] = False
                with convolution_precision(torch, diagnostics.get("cudnn_tf32")):
                    values = neural_predictions(torch, name, features, target, train, score, begins,
                                                actual_device, seed, cancel, receipt=state, diagnostics=diagnostics)
                return values, {"preprocessing": preprocessing, "network": state,
                                "optimization": diagnostics.pop("optimization"), "training": diagnostics}

            try:
                actual_device, reason = ("cpu", fallback_reason) if fallback_reason else (device, None)
                try:
                    scored = fit(actual_device)
                except torch.cuda.OutOfMemoryError:
                    if actual_device != "cuda":
                        raise
                    actual_device, reason = "cpu", "cuda_out_of_memory"
                if reason == "cuda_out_of_memory":
                    check_cancelled(cancel)
                    scored = fit(actual_device)
                if reason:
                    runtime.setdefault("fallbacks", {})[name] = {"from": "cuda", "to": actual_device, "reason": reason}
                predictions[name], runtime["fitted_models"][name] = scored
                runtime["models"][name] = actual_device
            except Exception as exc:
                failure = calculation_failure(exc)
                if failure.code == "cancelled":
                    raise
                unavailable[name] = f"{failure.code} · {failure.detail}"
    if hmm is not None:
        check_cancelled(cancel)
        state = {}
        try:
            predictions[HMM] = hmm_predictions(hmm, rounds, target, train, score, begins, seed, receipt=state)
            runtime["models"][HMM] = "cpu"
            runtime["fitted_models"][HMM] = state
        except Exception as exc:
            failure = calculation_failure(exc)
            if failure.code == "cancelled":
                raise
            unavailable[HMM] = f"{failure.code} · {failure.detail}"
    if "cuda" in runtime["models"].values():
        runtime["cuda_allocator"] = {
            "scope": "PyTorch process allocator on the selected CUDA device",
            "allocated_bytes_after_scoring": torch.cuda.memory_allocated(),
            "reserved_bytes_after_scoring": torch.cuda.memory_reserved(),
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
            "memory_limit_enforced": False,
        }
    return predictions, unavailable, runtime
