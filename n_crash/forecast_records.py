"""Version-aware lookup for legacy estimates and immutable research archives."""

from contextlib import closing
from hashlib import sha256
from math import isfinite

from .diagnostics import InvalidProvenance
from .formula_performance import valid_point
from .formula_registry import definitions, historical_method
from .leakage import canonical
from .model_provenance import legacy_fit_id
from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION, decode_run, verified_runs
from .storage import connect

RESEARCH_VERSIONS = (CATALOG_VERSION, ADAPTIVE_VERSION, FORMULA_VERSION)


def classify_candidate(candidate):
    if candidate.get("status") in ("Unavailable", "Invalid", "Cancelled") or candidate.get("failure_code"):
        return "unavailable"
    definition = definitions().get(candidate.get("live_key") or candidate.get("id"))
    if (definition and definition.baseline) or candidate.get("formula_family") == "Statistical baseline":
        return "statistical-baseline"
    if candidate.get("status") == "Validated":
        return "validated-historical-result"
    return "historical-experiment"


def training_provenance(record):
    dataset = record.get("dataset", {})
    proof = record.get("input_verification")
    if proof is not None and (not isinstance(proof, dict) or proof.get("verified") is not True or
                              proof.get("dataset_sha256") != dataset.get("sha256")):
        raise InvalidProvenance("The saved input verification does not match the archive cohort.")
    for candidate in record.get("candidates", ()):
        expected = candidate.get("parameter_sha256")
        if expected and sha256(canonical(candidate.get("parameters")).encode()).hexdigest() != expected:
            raise InvalidProvenance("Saved fitted parameters do not match their receipt.")
    verified = proof is not None or (record.get("audit") or {}).get("passed") is True
    return {"record_integrity": "verified", "cutoff": dataset.get("cutoff"),
            "training": "input verification recorded" if verified else "not independently established",
            "fitted_parameters": "recorded" if record.get("fitted_models") or any(
                item.get("parameter_sha256") for item in record.get("candidates", ())) else "no separate parameter receipt"}


def read_forecast_records(path, *, include_legacy=False, versions=RESEARCH_VERSIONS,
                          on_issue=None, legacy_limit=-1, legacy_offset=0):
    """Yield normalized envelopes. A quarantined archive produces an explicit state, never an estimate."""
    if versions:
        issues = []

        def report():
            issues.append("corrupted")
            if on_issue:
                on_issue()

        for record in verified_runs(path, versions, report):
            while issues:
                yield {"kind": issues.pop(), "record": None}
            try:
                provenance = training_provenance(record)
            except (AttributeError, TypeError, ValueError):
                if on_issue:
                    on_issue()
                yield {"kind": "corrupted", "record": None, "failure_code": "invalid-provenance"}
                continue
            yield {"kind": "historical-experiment" if record.get("status") == "completed" else "unavailable",
                   "version": record["version"], "record": record,
                   "provenance": provenance}
        while issues:
            yield {"kind": issues.pop(), "record": None}
    if include_legacy:
        registry = definitions()
        aliases = {}
        with closing(connect(path, read_only=True)) as db:
            for row in db.execute("""SELECT session_id,round_id,created,started,estimated_multiplier,baseline_multiplier,
                                     actual,method,multiplier_method,threshold,probability,trained_rounds FROM round_forecasts
                                     ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?""", (legacy_limit, legacy_offset)):
                estimate = row["estimated_multiplier"]
                method = row["multiplier_method"]
                if method not in aliases:
                    aliases[method] = historical_method(method, registry=registry)
                definition = aliases[method]
                baseline = definition.baseline or (not method and estimate == row["baseline_multiplier"])
                kind = ("unavailable" if not valid_point(estimate) else "legacy-baseline" if baseline
                        else "legacy-estimate")
                probability = row["probability"]
                probability_available = type(probability) in (int, float) and isfinite(probability) and 0 <= probability <= 1
                probability_method = row["method"]
                key = probability_method, "probability"
                if key not in aliases:
                    aliases[key] = historical_method(probability_method, probability=True, registry=registry)
                fit_id = legacy_fit_id(row["session_id"], row["round_id"])
                fit_row = db.execute("SELECT * FROM research_runs WHERE id=?", (fit_id,)).fetchone()
                provenance = {"record_integrity": "legacy", "training": "not independently established",
                              "cutoff": row["started"], "calculated": row["created"], "source": "round_forecasts",
                              "fitted_parameters": "no separate parameter receipt"}
                display = dict(row)
                if fit_row is not None:
                    try:
                        fit = decode_run(fit_row)
                        if (not fit.get("fit_provenance") or fit["created"] != row["created"]
                                or fit.get("round_id") != row["round_id"] or fit.get("session_id") != row["session_id"]):
                            raise ValueError("The fit receipt does not match the forecast.")
                    except ValueError:
                        provenance["fitted_parameters"] = "invalid receipt"
                        if on_issue:
                            on_issue()
                    else:
                        provenance.update(fitted_parameters="recorded", fit_record=fit_id,
                                          cutoff=fit["dataset"]["cutoff"])
                        if fit.get("prediction_id"):
                            from .occurrences import verdict
                            from .research_data import microseconds
                            from .storage import utc

                            scoring = verdict(db, fit["prediction_id"], microseconds(utc()))
                            display.update(actual=scoring["actual"])
                            provenance.update(prediction_id=fit["prediction_id"],
                                              occurrence_id=fit.get("occurrence_id"),
                                              scoring_status=scoring["status"])
                yield {"kind": kind, "formula_key": "stat:historical-median" if baseline else definition.key,
                       "version": "legacy-point-forecast", "record": display,
                       "probability": {"status": "available" if probability_available else "unavailable",
                                       "formula_key": aliases[key].key,
                                       "classification": aliases[key].role,
                                       "value": probability if probability_available else None, "threshold": row["threshold"]},
                       "provenance": provenance}


def read_evaluation_records(path, *, on_issue=None):
    """Read all supported saved estimate and evaluation families without rewriting their source."""
    from .database_intelligence import HIGH_VERSION, TOLERANCE_VERSIONS
    from .time_validation import VERSION as TIME_VERSION
    from .live_formula_models import BANK_VERSION

    versions = (*RESEARCH_VERSIONS, HIGH_VERSION, *TOLERANCE_VERSIONS, TIME_VERSION, "offline-research-2", BANK_VERSION)
    for entry in read_forecast_records(path, versions=versions, include_legacy=True, on_issue=on_issue):
        version = entry.get("version")
        if version in (*TOLERANCE_VERSIONS, HIGH_VERSION, TIME_VERSION):
            entry["kind"] = "validation-record"
        if version == BANK_VERSION:
            entry["kind"] = "model-fit-record"
        yield entry

