"""Numerical references for the benchmark's registered binary tree formats."""

from math import fsum, log
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.special import expit

from .benchmark_replay import BOOSTERS, decode_booster, imputer


def catboost_reference(native, values):
    with TemporaryDirectory(prefix="ncrash-tree-reference-") as folder:
        path = Path(folder) / "numeric-trees.json"
        native.save_model(str(path), format="json")
        model = json.loads(path.read_bytes())
    indices = {item["feature_index"]: item["flat_feature_index"] for item in model["features_info"]["float_features"]}
    scale, (bias,) = model["scale_and_bias"]
    margin = np.zeros(len(values))
    for tree in model["oblivious_trees"]:
        leaf = np.zeros(len(values), dtype=np.intp)
        for depth, split in enumerate(tree.get("splits") or ()):
            if split["split_type"] != "FloatFeature":
                raise ValueError("Registered CatBoost references require numerical splits.")
            column = indices[split["float_feature_index"]]
            leaf += (values[:, column] > np.float32(split["border"])) * (1 << depth)
        margin += np.asarray(tree["leaf_values"])[leaf]
    return expit(scale * margin + bias)


def lightgbm_leaf(node, row):
    while "leaf_value" not in node:
        if node["decision_type"] != "<=":
            raise ValueError("Registered LightGBM references require numerical splits.")
        value = row[node["split_feature"]]
        missing = np.isnan(value) or (node["missing_type"] == "Zero" and value == 0.)
        left = node["default_left"] if missing else value <= node["threshold"]
        node = node["left_child"] if left else node["right_child"]
    return node["leaf_value"]


def lightgbm_reference(native, values):
    model = native.dump_model()
    if model["average_output"] or model["objective"] != "binary sigmoid:1" or model["num_tree_per_iteration"] != 1:
        raise ValueError("The LightGBM objective differs from the registered benchmark.")
    roots = [tree["tree_structure"] for tree in model["tree_info"]]
    return expit([fsum(lightgbm_leaf(root, row) for root in roots) for row in values])


def xgboost_reference(native, values):
    model = json.loads(native.save_raw(raw_format="json"))["learner"]
    booster = model["gradient_booster"]
    if model["objective"]["name"] != "binary:logistic" or booster["name"] != "gbtree":
        raise ValueError("The XGBoost objective differs from the registered benchmark.")
    base = json.loads(model["learner_model_param"]["base_score"])
    if isinstance(base, list):
        base, = base
    margin = np.full(len(values), log(base / (1. - base)), dtype=np.float32)
    for tree in booster["model"]["trees"]:
        left, right = tree["left_children"], tree["right_children"]
        splits = np.asarray(tree["split_conditions"], dtype=np.float32)
        for index, row in enumerate(values):
            node = 0
            while left[node] != -1:
                if tree["split_type"][node]:
                    raise ValueError("Registered XGBoost references require numerical splits.")
                value = row[tree["split_indices"][node]]
                branch_left = tree["default_left"][node] if np.isnan(value) else value < splits[node]
                child = left[node] if branch_left else right[node]
                if not node < child < len(splits):
                    raise ValueError("An archived XGBoost split points outside its tree.")
                node = child
            margin[index] += splits[node]
    return expit(margin)


def independently_verify(name, state, matrix):
    prepare, _ = imputer(state["simpleimputer"], matrix.shape[1])
    values = prepare(matrix)
    native = decode_booster(name, state[BOOSTERS[name][0]])
    if name == "CatBoost":
        expected = catboost_reference(native, values.astype(np.float32))
        observed = native.predict_proba(values, thread_count=1)[:, 1]
    elif name == "LightGBM":
        expected = lightgbm_reference(native, values)
        observed = native.predict(values, num_threads=1)
    else:
        values = values.astype(np.float32)
        expected = xgboost_reference(native, values)
        observed = native.inplace_predict(values)
    tolerance = 4 * np.finfo(np.float32).eps if name == "XGBoost" else 1e-11
    return bool(np.allclose(expected, observed, atol=tolerance, rtol=0.))
