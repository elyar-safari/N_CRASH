"""Metadata shared by immutable records of fitted model state."""

from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import subprocess
import sys

from .leakage import canonical

LEGACY_FEED_VERSION = "legacy-feed-forecast-1"
SUPPORTING_STATES = ("search", "walk_forward", "negative_control", "optimization", "feature_study", "adversarial",
                     "drift", "independent_control", "checkpoint")
RUNTIME_PACKAGES = ("numpy", "scipy", "scikit-learn", "statsmodels", "threadpoolctl", "gplearn", "catboost",
                    "lightgbm", "xgboost", "torch", "hmmlearn", "optuna", "pysr", "tzdata")


def legacy_fit_id(session, round_id):
    return f"{LEGACY_FEED_VERSION}:{session}:{round_id}"


def state_digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def numeric_input_identity(values):
    """Fingerprint the exact numerical array supplied at a named fit boundary."""
    import numpy as np

    array = np.asarray(values)
    if array.dtype.kind not in "fiu" or np.isinf(array).any():
        raise ValueError("Fit input receipts require native numeric values without infinities.")
    little = np.array(array, dtype=array.dtype.newbyteorder("<"), order="C", copy=True)
    missing = np.isnan(little)
    # Missing entries have a separate bitmap, so the identity ignores NaN payload bits.
    little[missing] = 0
    return {"dtype": little.dtype.str, "shape": list(little.shape),
            "values_sha256": sha256(little.tobytes()).hexdigest(),
            "missing_sha256": sha256(np.packbits(missing, bitorder="little").tobytes()).hexdigest(),
            "missing_count": int(missing.sum())}


@lru_cache(maxsize=1)
def software_identity():
    if getattr(sys, "frozen", False):
        bundle = Path(sys._MEIPASS)
        identity = bundle / f"{Path(sys.executable).stem}.build-identity.json"
        if not identity.is_file():
            identity = bundle / "build-identity.json"
        try:
            build = json.loads(identity.read_text(encoding="utf-8"))
            return {"revision": build["revision"], "source_sha256": build["source_sha256"],
                    "build_sha256": build["build_sha256"], "origin": "embedded-build-identity"}
        except (OSError, ValueError, KeyError):
            return {"revision": None, "origin": "unavailable"}

    package = Path(__file__).resolve().parent
    source = {path.name: sha256(path.read_bytes()).hexdigest() for path in package.glob("*.py")}
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=package, text=True, stderr=subprocess.DEVNULL,
            timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
    except (OSError, subprocess.SubprocessError):
        revision = None
    return {"revision": revision, "source_sha256": state_digest(source), "origin": "source-tree"}


def runtime_versions():
    # Optional estimators can add their runtime to sys.path after the first fit.
    return _runtime_versions(tuple(sys.path))


@lru_cache(maxsize=4)
def _runtime_versions(_search_path):
    installed = {}
    for name in RUNTIME_PACKAGES:
        try:
            installed[name] = version(name)
        except PackageNotFoundError:
            continue
    return {"python": sys.version.split()[0], "platform": sys.platform, "packages": installed}


def with_fit_provenance(result, configuration, model_version):
    state = next((name for name in ("fitted_models", "artifact", "frozen_candidates", "candidates", "fit")
                  if result.get(name)), None)
    if state is None and result.get("stage") == "search" and result.get("search", {}).get("ranking"):
        state = "search"
    if state is None and result.get("search", {}).get("status") in ("cancelled", "time_limit"):
        state = "search"
    if (state is None and result.get("status") == "cancelled"
            and result.get("optimization", {}).get("receipt", {}).get("kind") == "phase2_nested_search"):
        state = "optimization"
    if state is None:
        return result
    if state in ("candidates", "frozen_candidates") and not any(
        row.get("parameters") is not None for row in result[state]
    ):
        return result
    dataset = result["dataset"]
    family = model_version.removesuffix("-checkpoint")
    identifier, _, version_tag = family.rpartition("-")
    return dict(result, fit_provenance={
        "schema_version": 1,
        "formula": {"identifier": identifier, "version": version_tag, "archive_version": model_version},
        "historical_cutoff": dataset["cutoff"],
        "development_cohort_sha256": dataset["sha256"],
        "fitted_inputs": result.get("fitted_inputs", {}),
        "feature_definitions": result.get("feature_definitions", result.get("features", {})),
        "preprocessing": result.get("preprocessing", {"location": state}),
        "configuration_sha256": state_digest(configuration),
        "software": software_identity(), "runtime": runtime_versions(),
        "fitted_state": {"location": state, "sha256": state_digest(result[state])},
        "supporting_state_sha256": {key: state_digest(result[key]) for key in SUPPORTING_STATES
                                    if key in result and key != state},
        "encoding": "UTF-8 canonical JSON, SHA-256",
    })


def check_fit_provenance(result, configuration, model_version):
    if "fit_provenance" not in result:
        return
    receipt = result["fit_provenance"]
    dataset = result["dataset"]
    state = receipt["fitted_state"]
    if (receipt["schema_version"] != 1 or receipt["formula"]["archive_version"] != model_version
            or receipt["historical_cutoff"] != dataset["cutoff"]
            or receipt["development_cohort_sha256"] != dataset["sha256"]
            or receipt["configuration_sha256"] != state_digest(configuration)
            or state["sha256"] != state_digest(result[state["location"]])
            or any(expected != state_digest(result[key])
                   for key, expected in receipt.get("supporting_state_sha256", {}).items())):
        raise ValueError("The fitted model provenance does not match the saved record.")
