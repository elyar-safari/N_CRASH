"""Independently verify native Julia recorder and frozen PySR optimizer receipts."""

import argparse
import json
import math
from pathlib import Path
import re
import tomllib

import mpmath as mp

from scripts.audit_v4_1_pysr_final import Expression, comparable, fingerprint, meansquare, preparation, save
import numpy as np


def compare_domain(domain):
    finite = domain["finite_x"]
    differences = {}
    for operator in ("abs", "sin", "cos", "exp"):
        model = Expression.parse(f"{operator}(x)", ("x",))
        error = max(abs(float(model.evaluate([mp.mpf(x)], binary32=True))-y)
                    for x, y in zip(finite, domain[operator], strict=True))
        assert error < 3e-7
        differences[operator] = error
    for expression, key in (("1/x", "reciprocal_finite"), ("exp(x)", "exp_finite")):
        model = Expression.parse(expression, ("x",))
        observed = []
        for point in domain["x"]:
            try:
                model.evaluate([mp.mpf(point)], binary32=True)
            except (ValueError, ArithmeticError):
                observed.append(False)
            else:
                observed.append(True)
        assert observed == domain[key]
    return {"max_float32_absolute": differences,
            "division_at_zero_and_exp_overflow_agree_with_julia": True}


def check_logger(case, fixture):
    counts, checked, errors, populations = [], 0, [], []
    for event in case["logger_events"]:
        counts.append(event["num_evals"])
        equations = []
        initialized = min(len(counts), case["populations"])
        expected = initialized * case["population_size"] + case["populations"] - initialized
        assert len(event["population"]["complexities"]) == expected
        populations.append(expected)
        for name, row in event["equations"].items():
            complexity = int(name.removeprefix("complexity="))
            expression = Expression.parse(row["equation"], ("x1",))
            objective = meansquare(expression, fixture)
            assert complexity == expression.complexity
            assert comparable(row["loss"], objective), (name, row, objective)
            if objective is not None:
                errors.append(abs(row["loss"] - objective))
            equations.append(row["loss"])
            checked += 1
        assert equations and min(equations) == event["summaries"]["min_loss"]
    assert counts == sorted(counts) and checked > 0
    for row in case["frontier"]:
        expression = Expression.parse(row["equation"], ("x1",))
        assert expression.complexity == row["complexity"]
        expected = meansquare(expression, fixture)
        assert comparable(row["loss"], expected), (row, expected)
        checked += 1
    return {"callbacks": len(counts), "last_evaluations_reported": counts[-1], "pareto_rows": checked,
            "max_loss_absolute_delta": max(errors), "population_rows_by_callback": populations, "reported_native_stop": None}


def check_recorder(case, fixture, folder):
    path = folder / (case["name"] + "-record.json")
    assert fingerprint(path) == case["recorder_sha256"]
    record = json.loads(path.read_bytes())
    target = fixture[1]
    baseline = float(mp.fsum(value**2 for value in target) / len(target))
    population_keys = [name for name in record if re.fullmatch(r"out1_pop\d+", name)]
    assert len(population_keys) == case["populations"]
    objective_errors, scaled_loss_errors, cost_errors, scaled_cost_errors = [], [], [], []
    nonfinite = 0
    retained_costs, unresolved_costs = [], []
    snapshots = []
    for name in sorted(population_keys):
        iterations = record[name]
        assert set(iterations) == {f"iteration{index}" for index in range(case["niterations"])}
        for key, snapshot in sorted(iterations.items()):
            population = snapshot["population"]
            assert len(population) == case["population_size"]
            for member in population:
                expression = Expression.parse(member["tree"], ("x1",))
                assert expression.complexity == member["complexity"]
                computed = meansquare(expression, fixture)
                reported = member["loss"]
                if not math.isfinite(reported):
                    nonfinite += 1
                    assert computed is None or computed >= float(np.finfo(np.float32).max) / len(target)
                    assert not math.isfinite(member["cost"])
                    continue
                assert comparable(reported, computed), (name, key, member, computed)
                independent_cost = computed / max(.01, baseline) + expression.complexity * case["parsimony"]
                objective_errors.append(abs(reported - computed))
                scaled_loss_errors.append(abs(reported - computed) / max(1., abs(computed)))
                if comparable(member["cost"], independent_cost):
                    cost_errors.append(abs(member["cost"] - independent_cost))
                    scaled_cost_errors.append(abs(member["cost"] - independent_cost) / max(1., abs(independent_cost)))
                    continue
                parent = record["mutations"].get(str(member["parent"]), {})
                tuning = any(event["type"] == "tuning" and event["child"] == member["ref"]
                             for event in parent.get("events", []))
                details = {"population": name, "snapshot": key, "reference": member["ref"],
                           "current_complexity": expression.complexity, "reported_cost": member["cost"],
                           "current_tree_cost": independent_cost}
                if tuning and member["cost"] == parent["cost"] and member["loss"] == parent["loss"]:
                    previous = Expression.parse(parent["tree"], ("x1",))
                    prior_loss = meansquare(previous, fixture)
                    if comparable(parent["loss"], prior_loss):
                        previous_cost = prior_loss / max(.01, baseline) + previous.complexity * case["parsimony"]
                        if comparable(member["cost"], previous_cost):
                            retained_costs.append({**details, "parent_reference": member["parent"],
                                                   "parent_complexity": previous.complexity,
                                                   "parent_tree_cost": previous_cost})
                            continue
                unresolved_costs.append(details)
            finite = [member for member in population if math.isfinite(member["loss"])]
            if finite:
                native_min = min(finite, key=lambda m: m["cost"])
                snapshots.append({"population":name, "snapshot":key, "finite":len(finite),
                                  "lowest_reported_cost":native_min["cost"]})
    assert objective_errors and record["mutations"]
    return {"snapshot_count": len(snapshots), "member_rows": len(objective_errors)+nonfinite,
            "finite_objectives_verified":len(objective_errors), "nonfinite_domain_rows_verified":nonfinite,
            "max_loss_absolute_delta":max(objective_errors), "max_cost_absolute_delta":max(cost_errors),
            "max_loss_scaled_delta":max(scaled_loss_errors), "max_cost_scaled_delta":max(scaled_cost_errors),
            "current_tree_costs_verified": len(cost_errors), "retained_parent_costs_verified": retained_costs,
            "unresolved_current_tree_costs": unresolved_costs,
            "zero_expression_baseline_mse":baseline, "mutation_entries_reported":len(record["mutations"]),
            "raw_sha256":case["recorder_sha256"], "snapshot_summaries":snapshots}


def package_archive_consistency(native, objectives):
    equations = objectives["receipts"]
    archive = json.loads(native.read_bytes())
    names = ("linear", "random")
    receipt = {}
    for name in names:
        rows = equations[name]["frontier"]
        raw_by_export = {row["sympy_export"]: row for row in rows}
        case = archive["cases"]["pysr_" + name]["result"]["calculation"]["findings"]
        worker = case["backend"]["worker"]
        checked = []
        for equation, saved in zip(worker["expressions"], worker["diagnostics"]["equations"], strict=True):
            raw = raw_by_export[equation]
            assert raw["complexity"] == saved["complexity"]
            assert math.isclose(raw["loss"], saved["loss"], rel_tol=0., abs_tol=5.1e-10)
            assert ((raw["score"] is None and saved["score"] is None) or
                    math.isclose(raw["score"], saved["score"], rel_tol=0., abs_tol=5.1e-10))
            checked.append({"identity":raw["raw_identity"],"archived_loss":saved["loss"],"full_precision_loss":raw["loss"]})
        assert checked
        receipt[name] = {"archived_frontier_rows_checked":len(checked),"rows":checked}
    recovered = equations["linear"]["frontier"][equations["linear"]["selected_index"]]
    tree = Expression.parse(recovered["raw_equation"], ("x",))
    intercept = tree.evaluate([mp.mpf(0)])
    slope = tree.evaluate([mp.mpf(1)]) - intercept
    coordinates = [mp.mpf(i)/8 for i in range(-16,17)]
    error = max(abs(tree.evaluate([x]) - (mp.mpf("2.5")*x-3)) for x in coordinates)
    assert abs(intercept+3) < mp.mpf("1e-12") and abs(slope-mp.mpf("2.5"))<mp.mpf("1e-12") and error<mp.mpf("1e-12")
    assert any(row["archived_loss"] == 0. < row["full_precision_loss"] for row in receipt["linear"]["rows"])
    receipt["linear"]["known_law"] = {"intercept":float(intercept),"slope":float(slope),
                                      "independent_grid_max_abs":float(error),"grid_rows":len(coordinates)}
    return receipt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("julia", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("objectives", type=Path)
    parser.add_argument("output", type=Path)
    args=parser.parse_args()
    mp.mp.dps=75
    with args.julia.open("rb") as stream:
        raw=tomllib.load(stream)
    assert raw["julia"]=="1.10.14" and raw["symbolic_regression"]=="1.11.3" and raw["offline"]
    assert raw["symbolic_regression_tree"]=="d51c0ff45f3ad127872a338aa774acfd05f57ca1"
    failure=raw["recorder_negative_control_failure"]
    assert failure["exception"]=="KeyError" and not failure["recorder_result_written"]
    summaries = {}
    for case in raw["fixture"]:
        fixture=preparation(np.asarray(case["x"]).reshape(-1,1), np.asarray(case["y"]))
        logger=check_logger(case, fixture)
        summaries[case["name"]]={"logger":logger}
        if case["recorded"]:
            summaries[case["name"]]["recorder"]=check_recorder(case,fixture,args.julia.parent)
    assert summaries["linear"]["recorder"]["snapshot_count"]==15
    result={"scope":"standalone Julia 1.11.3 controls, separate from released PySR adapter",
            "version":{"julia":raw["julia"], "symbolic_regression":raw["symbolic_regression"],"json3":raw["json3"]},
            "native_recorder_failure_negative_control":failure,
            "source_cases":summaries,"domain":compare_domain(raw["domain"]),
            "packaged_archive_reported_values":package_archive_consistency(args.native,json.loads(args.objectives.read_bytes())),
            "population_tournament_order_available":False,"explicit_native_stop_code_available":False}
    save(args.output,result)


if __name__=="__main__":
    main()
