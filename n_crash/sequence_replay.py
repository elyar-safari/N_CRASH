"""Restore benchmark sequence inference from immutable fitted state."""

from dataclasses import dataclass
from functools import cached_property
from importlib import import_module
from types import SimpleNamespace

import numpy as np

from .sequence_models import (HMM, SETTINGS, build_network, convolution_precision, enable_optional_runtime, forward_hmm,
                              score_network, sequence_starts, transform_features)


@dataclass(frozen=True)
class SequenceInputs:
    rounds: tuple
    matrix: np.ndarray
    score: np.ndarray
    holdout_offset: int
    threshold: float
    segment_starts: np.ndarray | None = None

    @cached_property
    def begins(self):
        return sequence_starts(self.rounds) if self.segment_starts is None else self.segment_starts

    @cached_property
    def targets(self):
        return np.array([row.multiplier >= self.threshold for row in self.rounds], dtype=bool)


def require_settings(metadata, keys):
    if not isinstance(metadata, dict) or not isinstance(metadata.get("settings"), dict):
        raise ValueError("The archived benchmark sequence settings are unavailable.")
    stored = metadata["settings"]
    if any(type(stored.get(key)) is not int or stored[key] != SETTINGS[key] for key in keys):
        raise ValueError("The archived benchmark sequence settings are incompatible with this reader.")


def probability_rows(values, shape):
    array = np.asarray(values, dtype=float)
    if (array.shape != shape or not np.isfinite(array).all() or np.any((array < 0.) | (array > 1.))
            or not np.allclose(array.sum(axis=-1), 1., rtol=0., atol=1.e-8)):
        raise ValueError("The archived Hidden Markov probabilities must have valid dimensions and sum to one.")
    return array


def hmm_kernel(state, metadata):
    require_settings(metadata, ("window", "max_gap_us", "hmm_states"))
    states = SETTINGS["hmm_states"]
    fitted = SimpleNamespace(n_components=states, startprob_=probability_rows(state["initial"], (states,)),
                             transmat_=probability_rows(state["transitions"], (states, states)),
                             emissionprob_=probability_rows(state["emissions"], (states, 2)))

    def predict(_matrix, sequence):
        if sequence is None:
            raise ValueError(f"{HMM} requires the original chronological cohort for replay.")
        scores = forward_hmm(fitted, sequence.rounds, sequence.targets, sequence.score, sequence.begins)
        return scores[sequence.holdout_offset:]

    return predict


def neural_kernel(name, state, metadata, width):
    require_settings(metadata, ("window", "max_gap_us", "width", "batch"))
    device = state["training"]["device"]
    if device not in ("cpu", "cuda") or metadata["models"][name] != device:
        raise ValueError("The archived neural sequence inference device is incompatible with its metadata.")
    tf32 = state["training"].get("cudnn_tf32")
    if "cudnn_tf32" in state["training"] and (type(tf32) is not bool or device != "cuda"
                                              or name != "Temporal Convolutional Network"):
        raise ValueError("The archived cuDNN precision setting is invalid for this model.")
    prep = state["preprocessing"]
    center, scale = (np.asarray(prep[key], dtype=float) for key in ("center", "scale"))
    if (center.shape != (width,) or scale.shape != (width,) or not np.isfinite(center).all()
            or not np.isfinite(scale).all() or np.any(scale <= 0)):
        raise ValueError("The archived neural sequence preprocessing state is invalid.")

    enable_optional_runtime()
    try:
        torch = import_module("torch")
    except (ImportError, OSError) as error:
        raise ValueError("The optional PyTorch runtime is required to restore this archived sequence model.") from error
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("The archived neural sequence model requires its CUDA device for replay.")

    with torch.random.fork_rng(devices=[]):
        model = build_network(torch, name, width * 2 + 1).float()
    expected = model.state_dict()
    network = state["network"]
    if not isinstance(network, dict) or network.keys() != expected.keys():
        raise ValueError("The archived neural sequence tensor names do not match the registered architecture.")
    weights = {}
    for key, template in expected.items():
        restored = torch.as_tensor(network[key], dtype=template.dtype, device="cpu")
        if restored.shape != template.shape or not torch.isfinite(restored).all():
            raise ValueError(f"The archived neural sequence tensor has invalid shape or values: {key}.")
        if key == "causal_mask" and not torch.equal(restored, template):
            raise ValueError("The archived neural sequence causal mask differs from the registered architecture.")
        weights[key] = restored
    model.load_state_dict(weights, strict=True)
    model.to(device)

    def predict(_matrix, sequence, *, cancel=None):
        if sequence is None:
            raise ValueError(f"{name} requires the original chronological cohort for replay.")
        values = transform_features(sequence.matrix, center, scale)
        # Preserve the original inference batch that contains the first holdout row.
        batch_start = sequence.holdout_offset // SETTINGS["batch"] * SETTINGS["batch"]
        with convolution_precision(torch, tf32):
            scores = score_network(torch, model, values, sequence.begins, sequence.score[batch_start:], device, cancel)
        return scores[sequence.holdout_offset - batch_start:]

    return predict
