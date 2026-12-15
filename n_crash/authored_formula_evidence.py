"""Archive a scalar numerical cross-check of an exact saved expression version."""

from contextlib import closing
import json
import math
import operator
from uuid import uuid4

import numpy as np

from .datasets import load_dataset
from .formula_builder import decode_authored_formula, inspect
from .formula_expression import BOUND, EPSILON
from .leakage import canonical
from .model_provenance import state_digest
from .storage import connect, utc
from .v4_store import transaction


VERSION = "authored-evaluation-1"
TABLE = "authored_formula_evaluations"
ATOL = 1e-10
RTOL = 1e-10
SCALAR = {
    "add": operator.add, "sub": operator.sub, "mul": operator.mul, "pow": math.pow,
    "div": operator.truediv, "sqrt": math.sqrt, "abs": abs, "log": math.log, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "sinh": math.sinh, "cosh": math.cosh,
    "tanh": math.tanh, "asin": math.asin, "acos": math.acos, "atan": math.atan, "log1p": math.log1p,
    "min": min, "max": max,
}


def scalar_value(tree, inputs, protected):
    op, *operands = tree
    if op == "var":
        return inputs[operands[0]], False
    if op == "const":
        return operands[0], False
    children = [scalar_value(node, inputs, protected) for node in operands]
    values = [value for value, _ in children]
    guard = any(flag for _, flag in children)
    first = values[0]
    last = values[-1]
    if op == "where_lt":
        left, right, yes, no = values
        return (yes if left < right else no) if math.isfinite(left) and math.isfinite(right) else math.nan, False
    if protected:
        if op == "sqrt":
            guard |= first < 0
            values = [abs(first)]
        elif op in ("log", "pow"):
            guard |= first < EPSILON or (op == "pow" and abs(last) > 8)
            values = [max(abs(first), EPSILON), max(-8, min(8, last))] if op == "pow" else [max(abs(first), EPSILON)]
        elif op == "exp":
            guard |= abs(first) > 27
            values = [max(-27, min(27, first))]
        elif op == "div" and abs(last) < EPSILON:
            return 1., True
    try:
        if op in ("min", "max") and any(map(math.isnan, values)):
            answer = math.nan
        elif not protected and ((op == "log" and first == 0) or (op == "log1p" and first == -1)):
            answer = -math.inf
        else:
            answer = SCALAR[op](*values)
    except ZeroDivisionError:
        sign = math.copysign(1., first) * math.copysign(1., last)
        answer = math.copysign(math.inf, sign) if first else math.nan
    except OverflowError:
        negative = first < 0 and (op == "sinh" or (op == "pow" and float(last).is_integer() and abs(last) % 2 == 1))
        answer = -math.inf if negative else math.inf
    except ValueError:
        answer = math.inf if op == "pow" and first == 0 and last < 0 else math.nan
    if protected and abs(answer) > BOUND:
        return math.copysign(BOUND, answer), True
    return answer, guard


def scalar_check(formula, observations):
    if len(observations) < 2:
        raise ValueError("Independent evaluation requires at least two frozen observations.")
    values = sorted(round_.multiplier for round_ in observations)
    grid = [values[index] for index in np.linspace(0, len(values) - 1, min(len(values), 512), dtype=int)]
    original = inspect(formula, grid)
    tree = formula.tree()
    protected = formula.mode == "protected"
    coordinates = {parameter.name: parameter.value for parameter in formula.parameters}
    mismatches = verified_finite = 0
    for x, value, guard in zip(grid, original["values"], original["guarded"], strict=True):
        coordinates[formula.variable] = x
        reference, expected_guard = scalar_value(tree, coordinates, protected)
        finite = math.isfinite(reference)
        trusted = expected_guard if protected else not finite
        agrees = (value is not None and math.isclose(reference, value, abs_tol=ATOL, rel_tol=RTOL)) if finite else value is None
        mismatches += int(not agrees or trusted != guard)
        verified_finite += int(agrees and finite and not guard and not trusted)
    verdict = ("independent_reference_disagreement" if mismatches else "sampled_evaluation_verified"
               if verified_finite else "no_unguarded_finite_coordinates")
    return {"method": "Independent scalar arithmetic at evenly spaced ordered historical coordinates",
            "verdict": verdict, "sample_count": len(grid), "agreement_unguarded_finite": verified_finite,
            "guarded": sum(original["guarded"]), "mismatches": mismatches, "absolute_tolerance": ATOL,
            "relative_tolerance": RTOL, "coordinate_sha256": state_digest(grid),
            "output_sha256": state_digest([original["values"], original["guarded"]])}


def evaluate_version(research, formula_id, version, dataset_id):
    with closing(connect(research, read_only=True)) as db:
        formula = db.execute("SELECT * FROM formula_versions WHERE id=? AND version=?", (formula_id, version)).fetchone()
    if formula is None:
        raise ValueError("Choose a saved formula version.")
    definition = decode_authored_formula(*formula)
    dataset, observations = load_dataset(research, dataset_id)
    return {"version": VERSION, "formula_id": formula_id, "formula_version": version,
            "formula_sha256": formula["digest"], "dataset_id": dataset_id,
            "dataset_sha256": dataset["fingerprint"], "cutoff": dataset["research_cutoff"],
            "verification": scalar_check(definition, observations)}


def archive_evaluation(research, formula_id, version, dataset_id):
    evidence = evaluate_version(research, formula_id, version, dataset_id)
    identifier, created = uuid4().hex, utc()
    digest = state_digest([identifier, created, evidence])
    with transaction(research) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS authored_formula_evaluations(
            id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
            digest TEXT NOT NULL)""")
        for event in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS authored_evaluations_no_{event.lower()}
                BEFORE {event} ON authored_formula_evaluations
                BEGIN SELECT RAISE(ABORT,'authored evaluations are immutable'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS authored_evaluations_no_replace
            BEFORE INSERT ON authored_formula_evaluations
            WHEN EXISTS(SELECT 1 FROM authored_formula_evaluations WHERE id=NEW.id)
            BEGIN SELECT RAISE(ABORT,'authored evaluations are immutable'); END""")
        db.execute("INSERT INTO authored_formula_evaluations VALUES (?,?,?,?)",
                   (identifier, created, canonical(evidence), digest))
    return identifier, evidence["verification"]


def authored_registry_evidence(research, identifier):
    with closing(connect(research, read_only=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (TABLE,)).fetchone() is None:
            raise ValueError("The development archive was not found.")
        row = db.execute("SELECT * FROM authored_formula_evaluations WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("The development archive was not found.")
    evidence = json.loads(row["payload"])
    if evidence.get("version") != VERSION or state_digest([identifier, row["created"], evidence]) != row["digest"]:
        raise ValueError("The authored evaluation failed its archive integrity check.")
    expected = evaluate_version(research, evidence["formula_id"], evidence["formula_version"], evidence["dataset_id"])
    if evidence != expected:
        raise ValueError("The authored evaluation differs from its frozen version and dataset.")
    link = {"key": evidence["formula_id"], "version": evidence["formula_version"], "identity": "exact",
            "fitted_state": "not_applicable_declared_parameters", "formula_sha256": evidence["formula_sha256"],
            "dataset_id": evidence["dataset_id"], "development_verdict": evidence["verification"]["verdict"],
            "independent_evaluation": evidence["verification"]}
    record = {"id": identifier, "dataset": {"sha256": evidence["dataset_sha256"]}}
    return record, row["digest"], evidence["cutoff"], [link]
