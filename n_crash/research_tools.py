"""Typed offline tools shared by the Research Center and the local export CLI."""

from dataclasses import asdict
from math import isfinite

from .model_provenance import state_digest
from .research_fixtures import FIXTURES, fixture_payload
from .research_redaction import redact


VERSION = 1
APPROVED_FORMULAS = frozenset({"model:Haar wavelet analysis", "model:Fourier analysis", "model:Rolling median"})
MANIFEST_KEYS = frozenset({"tool", "arguments"})
EXPRESSION_CONTROL = "(x^2-1)/(x-1)"


def resolve(name, arguments):
    if name in ("synthetic_fixture", "mathematical_specification", "sanitized_summary"):
        if arguments.keys() != {"fixture"} or arguments["fixture"] not in FIXTURES:
            raise ValueError("Select a registered synthetic fixture.")
        key = arguments["fixture"]
        payload = fixture_payload(key)
        if name == "mathematical_specification":
            return {"fixture": key, "specification": payload["question"],
                    "claim_type": payload.get("claim_type", "expression_equivalence")}
        if name == "sanitized_summary":
            return {"fixture": key, "observations": len(payload["observations"]), "sha256": state_digest(payload),
                    "data_class": "registered synthetic fixture"}
        return payload
    if name == "formula_registry":
        from .formula_registry import definitions

        if arguments.keys() != {"key"} or arguments["key"] not in APPROVED_FORMULAS:
            raise ValueError("Select an allowlisted built-in Registry formula.")
        formula = definitions()[arguments["key"]]
        return {key: value for key, value in asdict(formula).items()
                if key in {"key", "name", "family", "version", "features", "description"}}
    if arguments:
        raise ValueError("The selected reference takes no caller inputs.")
    if name == "independent_references":
        from .v4_verification import reference_checks

        return reference_checks()
    if name == "numerical_stability":
        from .v4_diagnostics import supplementary_references

        return supplementary_references()
    if name == "expression_verification":
        from .ai_research import independent_check

        return independent_check("rational", EXPRESSION_CONTROL)
    if name == "statistical_assumptions":
        from .v4_diagnostics import observed_assumptions

        values = [1.1, 1.4, 3., 1.5, 4., 8., 1.3, 2.2] * 8
        time = [1_000_000 * index for index in range(len(values))]
        return {"data_class": "built-in synthetic time-series control",
                "checks": observed_assumptions(values, time),
                "limitations": "Observed serial diagnostics do not establish exchangeability."}
    if name == "regression_evidence":
        return {"release_revision": "0b3efd515471e7b4f2e55f8fbac1ae285766fd8d", "python": 652, "javascript": 4,
                "packaged_native_checks": 374, "evidence": "Accepted V4.1 distribution release receipt"}
    raise ValueError("Choose a registered offline research tool.")


def preview(request):
    if not isinstance(request, dict) or request.keys() != MANIFEST_KEYS:
        raise ValueError("Supply an exact tool name and its typed arguments.")
    name, arguments = request["tool"], request["arguments"]
    if (not isinstance(name, str) or not isinstance(arguments, dict)
            or not all(isinstance(value, str) for value in arguments.values())):
        raise ValueError("Each allowed research tool argument is a string identifier.")
    result = resolve(name, arguments)
    validate_result(result)
    payload = {"version": VERSION, "request": request, "result": result, "data_scope": "synthetic or public built-in metadata"}
    return {"payload": payload, "sha256": state_digest(payload)}


def approved_export(request, approval_digest):
    result = preview(request)
    if result["sha256"] != approval_digest:
        raise ValueError("Approve the exact offline research tool preview before export.")
    return result

TOOL_LABELS = {
    "mathematical_specification": "Fixture specification",
    "formula_registry": "Formula Registry metadata",
    "synthetic_fixture": "Synthetic dataset",
    "independent_references": "Independent mathematical references",
    "numerical_stability": "Numerical stability controls",
    "expression_verification": "Symbolic expression verification",
    "statistical_assumptions": "Statistical assumptions",
    "regression_evidence": "Accepted regression evidence",
    "sanitized_summary": "Sanitized synthetic summary",
}
FIXTURE_TOOLS = frozenset({"mathematical_specification", "synthetic_fixture", "sanitized_summary"})


def validate_result(value):
    """Reject non-JSON, nonfinite and credential-shaped values before preview."""
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float and isfinite(value):
        return
    if type(value) is str and len(value) <= 2000 and redact(value) == value:
        return
    if isinstance(value, (list, tuple)) and len(value) <= 200:
        for item in value:
            validate_result(item)
        return
    if isinstance(value, dict) and len(value) <= 40 and all(type(key) is str for key in value):
        for item in value.values():
            validate_result(item)
        return
    raise ValueError("The research material contains an unsupported or sensitive value.")


HISTORICAL_METHOD = "historical-interval-coverage"
COPULA_METHOD = "parametric-copula"
REGIME_METHOD = "historical-regime-comparison"
QUALITY_METHOD = "dataset-quality-qualification"
PLAN_METHOD = "completed-research-plan"
RETROSPECTIVE_REVIEW_METHODS = (REGIME_METHOD, QUALITY_METHOD, PLAN_METHOD)


def quality_aggregate(path, identifier):
    from .dataset_qualification import LIMITATIONS, qualify
    from .datasets import DEVELOPMENT_END
    from .research_data import microseconds

    if path is None:
        raise ValueError("Choose a frozen development dataset for quality review.")
    report = qualify(path, identifier)
    snapshot, counts = report["snapshot"], report["observations"]
    if microseconds(snapshot["exclusive_cutoff"]) > microseconds(DEVELOPMENT_END):
        raise ValueError("Choose a snapshot confined to the exclusive development cutoff.")
    coverage = report["coverage"]
    timestamps = report["timestamps"]
    exclusions = ("started_without_completion", "missing_completion", "missing_provider_timestamps",
                  "missing_matching_receipt", "duplicate_observation", "conflicting_round_identifier",
                  "invalid_provider_identifier", "invalid_timestamp", "incorrect_event_order", "late_receipt",
                  "overlapping_rounds", "receipt_outside_cutoff", "invalid_multiplier", "unverified_source")
    observed_exclusions = counts["exclusions"] or {}
    summary = {"method": QUALITY_METHOD, "version": report["version"],
               "data_scope": "Aggregate evidence from an immutable retrospective development snapshot",
               "cohort_sha256": snapshot["fingerprint"], "exclusive_cutoff": snapshot["exclusive_cutoff"],
               "qualification_sha256": report["qualification_sha256"], "scope_records": counts["scoped_source_records"],
               "eligible_completed": counts["valid_completed"],
               "frozen_exclusion_counts_available": report["verification"]["frozen_exclusions_reconciled"],
               "original_receipt_links_available": report["verification"]["original_receipt_links_verified"],
               "exclusions": {name: observed_exclusions[name] for name in exclusions if name in observed_exclusions},
               "other_exclusions": sum(value for key, value in observed_exclusions.items() if key not in exclusions),
               "capture_sessions": len(coverage["sessions"]), "capture_completeness": "unknown",
               "identifier_discontinuities": coverage["identifier_discontinuities"],
               "timing_discontinuities": coverage["timing_discontinuities"],
               "longest_documented_run": max(row["longest_documented_run"] for row in coverage["sessions"]),
               "receipt_order_reversals": timestamps["receipt_order_reversals"],
               "receipt_lag_median_seconds": timestamps["receipt_lag_median_seconds"],
               "receipt_lag_maximum_seconds": timestamps["receipt_lag_maximum_seconds"],
               "qualification": report["qualification"]["status"], "limitations": list(LIMITATIONS)}
    validate_result(summary)
    return summary


def historical_candidates(path):
    from .experiments import jobs

    return [(row["name"], row["id"]) for row in jobs(path)
            if row["method"] in (HISTORICAL_METHOD, COPULA_METHOD, REGIME_METHOD)
            and row["dataset"] and row["state"] in ("verified", "archived")]


def historical_summary(path, identifier, cancel=None):
    from . import ai_research
    from .datasets import DEVELOPMENT_END, load_dataset
    from .research_data import microseconds
    from .experiments import Configuration, read
    from .historical_coverage_references import reference
    from .research_control import check_cancelled
    from .v4_verification import receipt

    if path is None or not ai_research.HEX_ID.fullmatch(identifier):
        raise ValueError("Choose a verified historical report from the development archive.")
    archive = read(path, identifier)
    job, result = archive["experiment"], archive["result"]
    method = job["method"]
    if method not in (HISTORICAL_METHOD, COPULA_METHOD, REGIME_METHOD) or not job["dataset"] or not result:
        raise ValueError("Choose an independently verified descriptive development report.")
    verified = receipt(path, identifier)
    method_reference = {HISTORICAL_METHOD: "historical_coverage_references",
                        COPULA_METHOD: "parametric_copula_references", REGIME_METHOD: "historical_regime_references"}
    required = ("dataset_identity", "configuration_identity", "exclusive_observation_cutoff",
                method_reference[method])
    if (not verified or not verified.get("passed") or verified.get("result_sha256") != archive["result_sha256"]
            or verified.get("development_cutoff") != DEVELOPMENT_END
            or not all(verified.get("checks", {}).get(key) is True for key in required)):
        raise ValueError("Independently verify the historical result before attaching it.")
    manifest, rows = load_dataset(path, job["dataset"])
    cutoff = microseconds(manifest["research_cutoff"])
    if manifest != result["dataset"] or any(not row.start <= row.crash <= row.available < cutoff for row in rows):
        raise ValueError("The result does not match its frozen development data.")
    config = Configuration(**result["configuration"])
    config.validate()
    calculation = result["calculation"]
    if method == REGIME_METHOD:
        from .historical_regimes import MINIMUM
        from .regime_references import verify

        findings = calculation["findings"]
        if any(item["count"] < MINIMUM for item in findings["windows"]):
            raise ValueError("Each verified window needs at least 64 completed observations for aggregate review.")
        checks = verify(calculation, rows, config, manifest["research_cutoff"], cancel)
        if not checks or not all(item["passed"] for item in checks):
            raise ValueError("The regime report failed independent reconstruction.")
        summary = regime_aggregate(archive, verified, manifest, len(checks))
        validate_result(summary)
        return summary
    if method == COPULA_METHOD:
        from .parametric_copula_references import historical_reference_pairs, verify

        checks = verify(calculation, historical_reference_pairs(rows), config, cancel)
        if not checks or not all(row["passed"] for row in checks):
            raise ValueError("The copula report failed independent reconstruction.")
        item, = calculation["findings"].values()
        if item["status"] != "estimated":
            raise ValueError("Choose an estimable independently verified copula report.")
        summary = {"data_scope": "retrospective descriptive development aggregates",
                   "method": COPULA_METHOD, "cohort_sha256": manifest["fingerprint"],
                   "result_sha256": archive["result_sha256"], "verification_sha256": verified["verification_sha256"],
                   "development_cutoff": DEVELOPMENT_END, "independent_checks_passed": len(checks),
                   "pairs": item["count"], "rank_fit": item["rank_fit"], "rho_bootstrap_95": item["rho_bootstrap_95"],
                   "tail_models": {name: [{"quantile": row["q"], "conditional_probability": row["p_y_gt_q_given_x_gt_q"]}
                                          for row in model["finite_upper_tail"]]
                                   for name, model in item["models"].items()},
                   "assumptions": "The archived Gaussian and fixed-degree Student-t copulas describe retained historical pairs."}
        validate_result(summary)
        return summary
    checks = reference(calculation, rows, config, lambda: check_cancelled(cancel))
    if not checks or not all(row["passed"] for row in checks):
        raise ValueError("The coverage report failed independent reconstruction.")
    findings = calculation["findings"]
    targets = []
    for nominal in ("80", "90"):
        measured = findings["coverage"].get(nominal, {})
        if measured.get("status") == "available":
            targets.append({"nominal_percent": int(nominal), "holdout_count": measured["rounds"],
                            "covered_count": measured["covered"], "observed_coverage": measured["coverage"]})
    summary = {
        "data_scope": "retrospective descriptive development aggregates",
        "method": HISTORICAL_METHOD,
        "cohort_sha256": manifest["fingerprint"],
        "result_sha256": archive["result_sha256"],
        "verification_sha256": verified["verification_sha256"],
        "development_cutoff": DEVELOPMENT_END,
        "independent_checks_passed": len(checks),
        "targets": targets,
        "assumptions": "Calibration and holdout are chronological. Coverage guarantees require exchangeability.",
    }
    validate_result(summary)
    return summary


def regime_aggregate(archive, verified, manifest, check_count):
    from .datasets import DEVELOPMENT_END

    calculation = archive["result"]["calculation"]
    findings = calculation["findings"]
    windows = []
    for item in findings["windows"]:
        summary = {key: item[key] for key in ("start", "end_exclusive", "count", "mean", "median", "variance",
                                             "quantiles", "entropy_bits", "tail_rate", "log_acf")}
        summary["collection"] = {key: value for key, value in item["collection"].items() if key != "session_counts"}
        windows.append(summary)
    inference = findings["inference"]
    changes = findings["change_points"]
    return {"data_scope": "retrospective descriptive development aggregates", "method": REGIME_METHOD,
            "version": calculation["version"], "cohort_sha256": manifest["fingerprint"],
            "result_sha256": archive["result_sha256"], "verification_sha256": verified["verification_sha256"],
            "development_cutoff": DEVELOPMENT_END, "independent_checks_passed": check_count,
            "windows": windows, "threshold": findings["threshold"], "comparison": findings["comparison"],
            "inference": {key: value for key, value in inference.items() if key != "paired_blocks_sha256"},
            "change_points": {"status": changes["status"],
                              "alarm_counts": {name: detector["count"] for name, detector in changes.get("detectors", {}).items()}},
            "assumptions": calculation["assumptions"], "alternative_explanations": findings["alternative_explanations"]}
