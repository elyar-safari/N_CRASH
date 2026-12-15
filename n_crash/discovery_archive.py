"""Independent scalar replay and immutable registry records for discovery candidates."""

from contextlib import closing
import json
import math
import operator

import numpy as np

from .automatic_discovery import Configuration, DOMAIN, KNOWN, METHOD, VERSION, basis_matrix, prepare
from .formula_expression import BOUND, EPSILON, archived_symbolic_tree, structural_hash
from .leakage import canonical
from .model_provenance import numeric_input_identity, state_digest
from .research_control import check_cancelled
from .storage import connect, utc
from .v4_store import transaction


BINARY = {"add": operator.add, "sub": operator.sub, "mul": operator.mul, "min": min, "max": max}
UNARY = {name: getattr(math, name) for name in ("sin", "cos", "exp", "log", "sqrt")} | {"abs": abs}


def scalar_value(tree, values):
    op, *args = tree
    if op == "const":
        return args[0], False
    if op == "var":
        return values[args[0]], False
    a, guard = scalar_value(args[0], values)
    if len(args) == 2:
        b, right_guard = scalar_value(args[1], values)
        guard |= right_guard
        if op in ("div", "gp_div"):
            gp = op == "gp_div"
            small = abs(b) <= .001 if gp else abs(b) < EPSILON
            computed = 1. if small else a / b
            guard |= small and not gp
        elif op == "pow":
            guard |= a < EPSILON or abs(b) > 8
            computed = max(abs(a), EPSILON) ** min(8, max(-8, b))
        else:
            computed = BINARY[op](a, b)
    elif op == "gp_sqrt":
        return math.sqrt(abs(a)), guard
    elif op == "gp_log":
        return (math.log(abs(a)) if abs(a) > .001 else 0.), guard
    else:
        if op == "sqrt":
            guard |= a < 0
            a = abs(a)
        elif op == "log":
            guard |= a < EPSILON
            a = max(abs(a), EPSILON)
        elif op == "exp":
            guard |= abs(a) > 27
            a = min(27, max(-27, a))
        computed = UNARY[op](a)
    return min(BOUND, max(-BOUND, computed)), guard or abs(computed) > BOUND


def independent_fit(item, train, columns, cancel):
    from scipy.linalg import lstsq

    evidence = item["fit"]
    terms = tuple(archived_symbolic_tree(node, columns) for node in item["basis_trees"])
    design, actual = train
    original = basis_matrix(terms, design, columns)
    recovered = np.ones_like(original)
    for i, row in enumerate(design):
        if i % 128 == 0:
            check_cancelled(cancel)
        values = dict(zip(columns, map(float, row), strict=True))
        for j, term in enumerate(terms, 1):
            value, protected = scalar_value(term, values)
            if protected:
                return {"passed": False, "reason": "training_reference_domain"}
            recovered[i, j] = value

    rcond = max(recovered.shape) * np.finfo(np.float64).eps
    coefficients, _, rank, _ = lstsq(recovered, actual, cond=rcond, lapack_driver="gelsy")
    expected = original @ np.asarray(item["coefficients"])
    output = recovered @ coefficients
    residual = float(np.square(output - actual).sum())
    reference = {"design_identity": evidence["inputs"]["design"] == numeric_input_identity(original),
                 "response_identity": evidence["inputs"]["response"] == numeric_input_identity(actual),
                 "matrix_agreement": bool(np.allclose(original, recovered, atol=2e-11, rtol=1e-10)),
                 "solver_settings": evidence["settings"] == {"solver": "numpy.linalg.lstsq", "rcond": None,
                                                             "effective_rcond": rcond},
                 "stop": evidence["stop"] == "direct_full_rank_solution" and evidence["rank"] == rank == original.shape[1],
                 "estimate_agreement": bool(np.allclose(expected, output, atol=1e-8, rtol=1e-9)),
                 "objective_agreement": math.isclose(evidence["residual_sum_squares"], residual,
                                                      rel_tol=1e-9, abs_tol=1e-10)}
    return {"method": "Independent scalar transforms and SciPy gelsy pivoted QR", "checks": reference,
            "training_rows": len(actual), "rank": int(rank), "residual_sum_squares": residual,
            "maximum_estimate_delta": float(np.max(abs(expected - output))), "passed": all(reference.values())}


def independent_review(path, archive, configuration, cancel):
    result = archive["result"]
    if result["calculation"]["version"] != VERSION:
        raise ValueError("Unsupported discovery archive version.")
    config = Configuration(**configuration)
    config.validate()
    findings = result["calculation"]["findings"]
    manifest, columns, partitions, keys, inputs = prepare(
        path, archive["experiment"]["dataset"], config, lambda: check_cancelled(cancel))
    design, actual = partitions[-1]
    observations = [dict(key, actual=float(y)) for key, y in zip(keys, actual, strict=True)]
    checks = {"configuration_identity": configuration == result["configuration"],
              "dataset_identity": manifest == result["dataset"],
              "input_partitions": inputs == findings["inputs"],
              "holdout_observations": observations == findings["observations"]}
    references = []
    backend = findings["backend"]
    symbolic = bool(backend.get("managed_source")) or backend.get("symbolic_reference") == "ordinary-sympy-1"
    for item in findings["candidates"]:
        tree = archived_symbolic_tree(item["tree"], columns)
        errors = []
        valid = structural_hash(tree) == item["identity"] and list(columns) == item["columns"]
        for i, row in enumerate(design):
            if i % 128 == 0:
                check_cancelled(cancel)
            estimate, protected = scalar_value(tree, dict(zip(columns, map(float, row), strict=True)))
            actual_error = abs(estimate - actual[i])
            valid &= math.isclose(estimate, item["estimates"][i], abs_tol=1e-9, rel_tol=1e-10)
            valid &= bool(protected) == item["protection"][i]
            valid &= math.isclose(actual_error, item["abs_error"][i], abs_tol=1e-9, rel_tol=1e-10)
            errors.append(float(actual_error))
        maximum = max(errors, default=None)
        references.append({"method": METHOD, "check": item["expression"], "identity": item["identity"],
                           "actual": math.fsum(errors) / len(errors), "expected": item["mae"], "passed": bool(valid),
                           "holdout_rows": len(errors), "max_error_against_actual": maximum,
                           "synthetic_equivalence_within_1e_8": maximum <= 1e-8 if config.fixture in KNOWN else None,
                           "within_configured_tolerance": maximum <= config.tolerance})
        if "fit" in item:
            fit = independent_fit(item, partitions[0], columns, cancel)
            valid &= fit["passed"]
            references[-1].update(training_fit=fit, passed=bool(valid))
        if symbolic:
            from .symbolic_reference import review

            reference = review(tree, columns, design, item["estimates"], item["protection"], cancel)
            references[-1].update(sympy=reference, passed=bool(valid and reference["passed"]))
    checks["independent_references"] = bool(references) and all(ref["passed"] for ref in references)
    return {"checks": checks, "references": references, "assumptions": result["calculation"]["assumptions"],
            "passed": all(checks.values()),
            "scope": ("Independent scalar arithmetic, SymPy ordinary-domain reconstruction and frozen holdout replay."
                      if symbolic else
                      "Independent scalar arithmetic and frozen holdout replay. This receipt does not validate forecasting.")}


def register(path, experiment, identity):
    from .experiments import read
    from .v4_verification import receipt

    archive = read(path, experiment)
    result = archive["result"]
    verified = receipt(path, experiment)
    if (result is None or result["calculation"]["method"] != METHOD or not verified or not verified["passed"]
            or verified["result_sha256"] != archive["result_sha256"]):
        raise ValueError("Run independent verification before saving a research candidate.")
    item = next((c for c in result["calculation"]["findings"]["candidates"] if c["identity"] == identity), None)
    if item is None or not item["supported"] or not any(
            row["identity"] == identity and row["passed"] for row in verified["references"]):
        raise ValueError("Choose an independently reproduced expression with held-out support.")
    key = "discovery:" + state_digest([experiment, identity])[:32]
    created = utc()
    payload = {"schema": VERSION, "experiment": experiment, "identity": identity, "expression": item["expression"],
               "candidate": dict(item, independent_verification="Reproducible"),
               "result_sha256": archive["result_sha256"], "dataset": result["dataset"],
               "configuration": result["configuration"], "verification": verified,
               "training_scope": result["calculation"]["findings"]["inputs"],
               "backend": result["calculation"]["findings"]["backend"],
               "precision": "IEEE 754 binary64", "domain": DOMAIN, "scientific_verdict": "Unvalidated research candidate"}
    with transaction(path) as db:
        # Optional versioned evidence leaves the older authored-formula catalog readable by rollback builds.
        db.execute("""CREATE TABLE IF NOT EXISTS discovery_versions(
            id TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL,
            experiment TEXT NOT NULL REFERENCES v4_experiment_results(experiment),
            payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL, PRIMARY KEY(id,version))""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS discovery_versions_no_update BEFORE UPDATE ON discovery_versions
                      BEGIN SELECT RAISE(ABORT, 'discovery versions are immutable'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS discovery_versions_no_delete BEFORE DELETE ON discovery_versions
                      BEGIN SELECT RAISE(ABORT, 'discovery versions are immutable'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS discovery_versions_no_replace BEFORE INSERT ON discovery_versions
                      WHEN EXISTS(SELECT 1 FROM discovery_versions WHERE id=NEW.id AND version=NEW.version)
                      BEGIN SELECT RAISE(ABORT, 'discovery versions are immutable'); END""")
        existing = db.execute("SELECT created,payload,digest FROM discovery_versions WHERE id=? AND version=1",
                              (key,)).fetchone()
        if existing is None:
            db.execute("INSERT INTO discovery_versions VALUES (?,1,?,?,?,?)",
                       (key, created, experiment, canonical(payload), state_digest([key, 1, created, payload])))
        elif (canonical(payload) != existing["payload"]
              or state_digest([key, 1, existing["created"], payload]) != existing["digest"]):
            raise ValueError("The existing candidate has different archived evidence.")
    return key


def records(path):
    if not path.is_file():
        return []
    with closing(connect(path, read_only=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='discovery_versions'").fetchone():
            return []
        rows = db.execute("SELECT id,version,created,experiment,payload,digest FROM discovery_versions "
                          "ORDER BY created DESC").fetchall()
    results = []
    for key, version, created, experiment, raw, digest in rows:
        payload = json.loads(raw)
        if (payload["schema"] != VERSION or payload["experiment"] != experiment
                or state_digest([key, version, created, payload]) != digest):
            raise ValueError("A discovery candidate failed archive verification.")
        results.append(dict(payload, key=key, version=version, created=created))
    return results


def registry_records(path):
    from .calendar_features import VERSION as CALENDAR_VERSION

    results = []
    for payload in records(path):
        candidate = payload["candidate"]
        available = bool(payload["dataset"].get("id") and
                         payload["training_scope"].get("feature_version") == CALENDAR_VERSION and
                         payload["training_scope"].get("train_imputation") is not None)
        parameters = [{"name": "intercept", "value": candidate["coefficients"][0]}, *(
            {"name": f"coefficient {number}", "value": value, "definition": term}
            for number, (term, value) in enumerate(zip(candidate["basis"], candidate["coefficients"][1:], strict=True), 1))]
        results.append({"key": payload["key"], "version": payload["version"], "name": payload["expression"],
                        "family": "Discovered research candidate", "description": payload["expression"],
                        "features": candidate["columns"], "implementation": "n_crash.automatic_discovery:execute",
                        "implementation_version": VERSION, "domain": payload["domain"], "complexity": candidate["complexity"],
                        "input_definitions": payload["training_scope"]["input_definitions"],
                        "parameter_definitions": parameters, "parameter_settings": parameters,
                        "precision": payload["precision"], "validation": payload["scientific_verdict"],
                        "validation_status": "research_candidate", "fitted_state_availability": "archived",
                        "reproducibility_status": "independent_scalar_replay", "reproducibility": payload["verification"]["scope"],
                        "reevaluation": {"available": available, "groups": payload["configuration"]["groups"] if available else [],
                                         "feature_version": CALENDAR_VERSION if available else None,
                                         "reason": None if available else "Synthetic coordinates have no historical input mapping."},
                        "provenance": {"experiment": payload["experiment"], "result_sha256": payload["result_sha256"],
                                       "dataset_fingerprint": payload["dataset"]["fingerprint"],
                                       "expression_identity": payload["identity"]}})
    return results
