"""Formula metadata shared by saved experiments, the registry and Studio results."""

from dataclasses import asdict, dataclass, replace
from contextlib import closing
from functools import cache
from hashlib import sha256
from importlib.machinery import PathFinder
from importlib.util import find_spec
from types import MappingProxyType
import unicodedata
from uuid import uuid4

from .formula_contracts import (announcement_contract, benchmark_contract, feature_contract, parameter as typed_parameter,
                                point_history_settings, point_observations, point_parameters, point_work_policy, quick_contract,
                                time_comparison_contract)

@dataclass(frozen=True)
class FormulaDefinition:
    key: str
    name: str
    family: str
    description: str
    version: str = "1"
    parameters: tuple = ()
    features: tuple = ()
    availability: str = "Use observations received strictly before the prediction cutoff."
    domain: str = "Finite multipliers of at least 1 and finite model inputs."
    missing: str = "Unavailable when the method's minimum input support is unmet."
    baseline: bool = False
    implementation: str = ""
    provenance: str = "Archive records carry the dataset, cutoff, software, fit parameters and evaluation partitions when recorded."
    validation: str = "Registered. Check the saved evaluation for the applicable cohort."
    role: str = "experiment"
    precision: str = "See implementation and the associated numerical verification receipt."
    reproducibility: str = "Inspect the archived method, software, data and fitted-state receipts."


def save_user_formula(research, formula, identifier=None):
    """Archive a new version in the Studio catalog using a stable identity."""
    from .leakage import canonical
    from .model_provenance import state_digest
    from .storage import utc
    from .v4_store import initialize, transaction

    payload = formula.payload()
    initialize(research)
    with transaction(research) as db:
        if identifier is None:
            identifier = f"user:{uuid4().hex}"
            version = 1
        else:
            current = db.execute("SELECT max(version) FROM formula_versions WHERE id=?", (identifier,)).fetchone()[0]
            if current is None:
                raise ValueError("The formula identity is absent from this registry.")
            version = current + 1
        created = utc()
        digest = state_digest([identifier, version, created, payload])
        db.execute("INSERT INTO formula_versions VALUES (?,?,?,?,?)",
                   (identifier, version, created, canonical(payload), digest))
    return identifier, version


def user_formula_versions(research):
    from .formula_builder import decode_authored_formula
    from .storage import connect

    if not research.is_file():
        return []
    with closing(connect(research, read_only=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            return []
        records = []
        for identifier, version, created, data, digest in db.execute(
                "SELECT id,version,created,payload,digest FROM formula_versions ORDER BY id,version DESC"):
            records.append((identifier, version, decode_authored_formula(identifier, version, created, data, digest)))
        return records


def registry(research):
    entries = dict(definitions())
    for identifier, version, formula in user_formula_versions(research):
        entries.setdefault(identifier, FormulaDefinition(
            identifier, formula.name, "User expression", formula.expression, str(version),
            tuple(parameter.name for parameter in formula.parameters), (formula.variable,),
            availability="Offline expression preview and evaluation.",
            domain=f"{formula.mode.title()} real arithmetic.", missing="No value for an invalid real-domain coordinate.",
            implementation="n_crash.formula_builder:inspect", provenance="Immutable version in V4 research storage.",
            validation="User-authored. Scientific validation requires a separate experiment.",
            precision="IEEE 754 binary64 numerical evaluation.",
            reproducibility="Expression and declared parameter values persisted with a structural hash."))
    return MappingProxyType(entries)


def registry_records(research):
    from .discovery_archive import registry_records as discovered

    entries = [registry_record(item) for item in definitions().values()]
    for identifier, version, formula in user_formula_versions(research):
        payload = formula.payload()
        entries.append({"key": identifier, "version": version, "name": formula.name, "family": "User expression",
                        "description": formula.expression, "features": [formula.variable],
                        "parameter_definitions": list(payload["parameters"]),
                        "parameter_settings": [dict(row, type="float64", unit="declared expression coefficient",
                                                    default=row["value"], lower=row["minimum"], upper=row["maximum"],
                                                    role="configured", user_editable=True)
                                               for row in payload["parameters"]],
                        "complexity": payload["complexity"],
                        "implementation": "n_crash.formula_builder:inspect",
                        "input_definitions": [{"name": formula.variable, "position": 0, "required": True, "type": "float64",
                                               "unit": "declared coordinate or historical multiplier",
                                               "definition": "Independent real coordinate. Historical evaluation uses the latest "
                                                             "received multiplier in the same session within 60 seconds.",
                                               "availability": "A historical receipt must precede the evaluation round's start."}],
                        "optional_inputs": [], "output_types": ["real", "protection_flag"],
                        "observation_requirements": {"minimum_eligible_holdout_coordinates": 2,
                                                     "maximum_same_session_receipt_age_seconds": 60},
                        "implementation_version": payload["grammar_version"] if "grammar_version" in payload else version,
                        "fitted_state_availability": "declared_parameters",
                        "assumptions": ["The selected arithmetic mode defines the real-domain and protection behavior."],
                        "domain": f"Finite {formula.mode} real evaluation with the declared parameter bounds.",
                        "missing": ("Invalid coordinates are rejected or return no finite result in ordinary mode."
                                    if formula.mode == "ordinary" else
                                    "Missing coordinates are rejected. Protected operations expose guard flags."),
                        "missing_policy": {"kind": "released coordinate required",
                                           "summary": "Omit rows without an eligible released prior multiplier. "
                                                      "Mark non-finite or guarded estimates as unsupported in the study."},
                        "precision": "IEEE 754 binary64 for numerical evaluation.",
                        "provenance": {"structural_sha256": payload["structural_sha256"], "archive_version": version},
                        "validation": "User authored. Scientific validation requires separate evidence.",
                        "validation_status": "user_authored_unvalidated",
                        "reproducibility_status": "exact_definition_available",
                        "reproducibility": "Exact archived expression and declared parameters."})
    return entries + discovered(research)


def registry_record(item):
    from .adaptive_time import TIME_DEFINITIONS, TIME_LIBRARY
    from .formula_catalog import QUICK_KEYS
    from .formula_library import DEFINITIONS, LIBRARY, ROLLING_FORMULAS
    from .research_data import FEATURES

    feature_docs = {**DEFINITIONS, **TIME_DEFINITIONS}
    if isinstance(FEATURES, dict):
        feature_docs.update(FEATURES)
    method = next((model for model in (*LIBRARY, *TIME_LIBRARY)
                   if item.key == f"model:{model.name}"), None)
    legacy = item.key.startswith("legacy:") or "legacy" in item.name.casefold() or "Saved legacy" in item.provenance
    parameters = []
    for parameter in item.parameters:
        if isinstance(parameter, tuple):
            name, value = parameter
            parameters.append(typed_parameter(name, type(value).__name__, "Registered setting passed to the implementation.",
                                              "See the implementation and versioned estimator settings.", default=value))
        else:
            definition = {"name": parameter, "role": "fitted or supplied", "type": None, "domain": None,
                          "meaning": "See the original definition or fitted archive.", "recorded_in": item.implementation}
            if legacy:
                definition.update(default=None, unit=None, provenance_status="unavailable_in_legacy_definition")
            parameters.append(definition)
    missing, domain = item.missing, item.domain
    missing_policy = None
    complexity = {"measure": "Input and fitted state size", "scope": "See the linked implementation and fitted archive."}
    point_inputs = None
    if method:
        history_settings, minimum_history = point_history_settings(method)
        parameters = history_settings if history_settings is not None else point_parameters(method.kind, parameters)
        point_inputs = point_observations(minimum_history)
        if method.kind == "robust-rolling":
            operation, window, _, _ = ROLLING_FORMULAS[method.name]
            domain = "Finite multiplicative outcomes at or above 1, represented as log history."
            complexity = {"measure": "bounded history", "window": window, "operation": operation}
        elif method.kind == "arima":
            period = method.settings[-1]
            domain = f"Finite log history with {max(12, period + 4)} contiguous preceding observations."
            complexity = {"measure": "bounded conditional replay", "training_windows": 768, "max_objective_evaluations": 35}
        elif method.features:
            complexity = {"measure": "training rows and feature columns", "registered_feature_count": len(method.features)}
        missing_policy, work = point_work_policy(method, parameters)
        complexity.update(work)
        missing = missing_policy["summary"]
    elif item.key in QUICK_KEYS:
        parameters, minimum = quick_contract(item.key)
        point_inputs = point_observations(minimum, dated=item.key == "clock")
        missing = ("Requires enough earlier Istanbul dates and available rounds in a registered clock window."
                   if item.key == "clock" else "Requires the minimum eligible outcome history for this baseline.")
        missing_policy = {"kind": "eligible historical observations", "summary": missing}
        complexity = {"measure": "Clock history queries" if item.key == "clock" else "Trailing outcome aggregation",
                      "units": "Matched earlier observations per scored row",
                      "fixed_sizes_or_budgets": {row["name"]: row["default"] for row in parameters}}
    elif legacy:
        missing = "Availability follows the original archive. Undocumented missing-data behavior is unknown."
        complexity = {"measure": "unavailable where the original implementation is unverified"}
        missing_policy = {"kind": "unknown from legacy definition", "summary": missing}
    status = "legacy_archive_required" if legacy else "registered_definition_available"
    precision = ("See the selected archive and runtime; original numerical precision is unavailable."
                 if legacy else "Finite results and family-specific replay tolerances apply. Point arithmetic uses float64 where implemented.")
    if method:
        precision = "IEEE 754 binary64 point evaluation. Solver-specific tolerances are available with the fitted receipt."
    validation = item.validation if legacy else "Registered definition. See independent verification for a selected result."
    features = item.features
    if method and method.kind in ("distribution", "likelihood"):
        features = ("training multipliers",)
    elif item.key in QUICK_KEYS and item.key not in ("clock", "istanbul"):
        features = ("causal outcome history",)
    inputs = [feature_contract(name, index, feature_docs.get(name), item.availability)
              for index, name in enumerate(features)]
    if method and method.features and method.kind != "direct":
        inputs = [dict(row, required=False, missing="Filled from the frozen training partition.") for row in inputs]
    record = dict(asdict(item), parameter_definitions=parameters, domain=domain, missing=missing, precision=precision,
                implementation_version=item.version,
                features=list(features), input_definitions=inputs,
                optional_inputs=[row["name"] for row in inputs if not row["required"]],
                output_types=(["threshold_probability"] if "probability:" in item.key else
                              ["point_multiplier", "threshold_probability"] if item.family == "Historical point and probability model"
                              else ["point_multiplier"]),
                assumptions=[item.availability, domain], missing_policy=missing_policy,
                fitted_state_availability="archive_required" if legacy else "depends_on_saved_run",
                complexity=complexity, reproducibility_status=status,
                validation_status="historical_evidence_required" if legacy else "definition_registered",
                validation=validation)
    if item.implementation in ("n_crash.research_models:benchmark", "n_crash.sequence_models:sequence_predictions"):
        record.update(benchmark_contract(item.name, FEATURES))
    elif item.implementation == "n_crash.round_context:fit_context_method":
        record.update(announcement_contract(item.name, item.features, item.availability))
    elif item.implementation == "n_crash.time_validation:compare_time_features":
        record.update(time_comparison_contract(item.name, item.features, FEATURES))
    if point_inputs is not None:
        record["observation_requirements"] = point_inputs
    from .registry_features import describe

    if profile := describe(record):
        record["versioned_feature_contract"] = profile
    record["research_availability"] = formula_availability(record)
    return record


def formula_availability(record):
    """Describe the current runtime without changing the registered contract or archive."""
    from .feed_features import SIGNAL_NAMES
    from .feed_model import SIGNAL_FAMILIES
    from .research_models import OPTIONAL_SETTINGS
    from .sequence_models import HMM, NEURAL_MODELS
    from .storage import ROOT

    contract = record.get("versioned_feature_contract")
    name, implementation = record["name"], record.get("implementation")
    dependency = ("torch" if name in NEURAL_MODELS else "hmmlearn" if name == HMM else
                  name.casefold() if name in OPTIONAL_SETTINGS else None)
    if contract and dependency and not (find_spec(dependency) or
                                       PathFinder.find_spec(dependency, [str(ROOT / "research-runtime")])):
        category = "Optional dependency unavailable"
        explanation = f"This typed historical evaluator requires {dependency} in the installed numerical runtime."
    elif contract:
        category = "Executable typed Registry contract"
        explanation = "Select the required inputs and an eligible immutable development dataset to evaluate."
        if dependency:
            explanation += f" The {dependency} package was located. The worker also checks that it loads successfully."
    elif name in {SIGNAL_NAMES[field] for family in SIGNAL_FAMILIES[1:] for field in family}:
        category = "External evidence required"
        explanation = "This signal requires independent provider evidence for its fields, timing and round association."
    elif implementation in ("n_crash.context_model:apply_context_forecast", "n_crash.feed_model:apply_feed_model"):
        category = "Legacy compatibility definition"
        explanation = "Available for interpreting the original recorded compatibility output."
    elif implementation == "n_crash.analysis:forecast_for_db":
        category = "Archived research definition"
        explanation = "Open a saved result to inspect the original calculation and available fitted evidence."
    elif implementation in ("n_crash.high_threshold:live_probability", "n_crash.formula_forecast:same_minute_forecast",
                             "n_crash.formula_forecast:FormulaForecast.snapshot"):
        category = "Display-only definition"
        explanation = "This calculation belongs to the existing observation display."
    else:
        category = "Unsupported mathematical configuration"
        explanation = "An executable historical input contract has not been established for this configuration."
    return {"category": category, "explanation": explanation, "typed_contract": bool(contract), "dependency": dependency}


def registry_archive_evidence(capture, run_id, *, maximum=1000, selected_key=None, research=None):
    """Read one explicitly selected development archive and verify exact-version links."""
    from .bayesian_predictive import BAYESIAN_KINDS
    from .datasets import research_cutoff
    from .fitted_replay import MODELS, restore_archive_candidate
    from .research import ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION, decode_run
    from .research_models import MODEL_VERSION
    from .storage import connect

    if len(run_id) != 32 or any(character not in "0123456789abcdef" for character in run_id):
        raise ValueError("Enter the 32-character archived run ID.")
    with closing(connect(capture, read_only=True)) as db:
        db.execute("BEGIN")
        header = db.execute("SELECT cutoff,model_version,digest FROM research_runs WHERE id=?", (run_id,)).fetchone()
        if header is None and research is not None:
            from .authored_formula_evidence import authored_registry_evidence

            return archive_registry_evidence(*authored_registry_evidence(research, run_id))
        if header is None or header["model_version"] not in (ADAPTIVE_VERSION, CATALOG_VERSION, FORMULA_VERSION,
                                                             MODEL_VERSION, "offline-research-1"):
            raise ValueError("Select a saved Formula Laboratory, calendar or threshold benchmark run.")
        cutoff = research_cutoff(header["cutoff"])
        run = decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone())
    if run["dataset"]["cutoff"] != header["cutoff"]:
        raise ValueError("The archive's research window is inconsistent.")
    # Use exact keys and versions for links. Legacy display names can identify a possible definition only.
    registry = definitions()
    if header["model_version"] in (MODEL_VERSION, "offline-research-1"):
        links = benchmark_registry_links(capture, run, header["digest"], registry, selected_key, maximum)
        return archive_registry_evidence(run, header["digest"], cutoff, links)
    links = []
    for candidate in run.get("candidates", ())[:maximum]:
        key, version = candidate.get("live_key"), candidate.get("formula_version")
        definition = registry.get(key)
        exact = definition is not None and version == definition.version
        if not exact:
            possible = definition or registry.get(f"model:{candidate.get('method')}")
            if possible is not None:
                links.append({"key": possible.key, "version": version,
                              "candidate_id": candidate.get("id"), "identity": "unverified_legacy_or_version"})
            continue
        state = "missing"
        reconstructed = None
        if candidate.get("parameters") is not None:
            state = "legacy_unverified" if not run.get("fit_provenance") or not candidate.get("parameter_sha256") else "unverified"
            if state == "unverified":
                try:
                    reconstructed = restore_archive_candidate(run, candidate["id"], header["digest"])
                except ValueError:
                    if key.startswith("model:") and definition.implementation in (
                            "n_crash.formula_library:fit_method", "n_crash.adaptive_time:fit_time_method"):
                        state = "reconstruction_rejected"
                else:
                    state = "reconstruction_verified"
        link = {"key": key, "version": version, "candidate_id": candidate["id"], "identity": "exact",
                "development_verdict": candidate.get("status"), "fitted_state": state,
                "parameter_sha256": candidate.get("parameter_sha256")}
        if key in MODELS and MODELS[key].kind in BAYESIAN_KINDS and reconstructed is not None:
            if reconstructed.posterior is None:
                link["posterior_predictive"] = {"status": "legacy_covariance_unavailable"}
            else:
                calibration = (candidate.get("holdout") or {}).get("posterior_predictive")
                optimization = candidate["convergence"].get("optimization") or {}
                predictive = {"status": "fitted_covariance_available", "optimizer_stop": optimization.get("stopping", {}).get("status")}
                if reconstructed.predictive_holdout_verified:
                    predictive.update(status="holdout_verified", calibration=calibration["calibration"],
                                      conditional_prior_sensitivity=calibration["conditional_prior_sensitivity"])
                elif calibration:
                    predictive["status"] = "holdout_observations_unavailable"
                link["posterior_predictive"] = predictive
        links.append(link)
    return archive_registry_evidence(run, header["digest"], cutoff, links)


def archive_registry_evidence(run, digest, cutoff, links):
    return {"run_id": run["id"], "record_sha256": digest, "dataset_sha256": run["dataset"]["sha256"],
            "cutoff": cutoff, "scope": "Archived development assessment", "links": links}


def benchmark_registry_links(capture, run, digest, registry, selected_key, maximum):
    from .benchmark_replay import restore_benchmark_state
    from .datasets import DEVELOPMENT_END, research_cutoff
    from .model_provenance import state_digest
    from .research_models import BASELINE, RANDOM_REFERENCE

    links = []
    states = run.get("fitted_models", {})
    fit_receipt = run.get("fit_provenance", {}).get("fitted_state", {})
    for name, assessment in list(run.get("models", {}).items())[:maximum]:
        key = f"probability:{normalized_name(name).replace(' ', '-')}"
        definition = registry.get(key)
        if definition is None:
            continue
        if definition.version != run["version"]:
            links.append({"key": key, "version": run["version"], "identity": "unverified_legacy_or_version"})
            continue
        if not isinstance(assessment, dict):
            raise ValueError("The archived benchmark assessment is malformed.")
        baseline = name == BASELINE
        control = name == RANDOM_REFERENCE
        selected = name == run.get("selected_on_validation")
        improved = selected and run.get("single_holdout_improvement") is True
        verdict = ("negative_control" if control else "reference_baseline" if baseline
                   else "selected_historical_improvement" if improved else "selected_historical_improvement_unestablished"
                   if selected else "archived_holdout_comparison")
        link = {"key": key, "version": definition.version, "identity": "exact", "development_verdict": verdict,
                "selected_on_validation": selected, "holdout_metrics": assessment.get("holdout"),
                "holdout_gain_vs_baseline": assessment.get("gain"), "fitted_state": "missing"}
        if name in states:
            if fit_receipt.get("location") != "fitted_models":
                link["fitted_state"] = "legacy_unverified"
            else:
                link.update(fitted_state="archived_fit_available", parameter_sha256=state_digest(states[name]))
                if key == selected_key:
                    try:
                        model = restore_benchmark_state(run, digest, name)
                        if research_cutoff(model.cutoff) == DEVELOPMENT_END and not model.cutoff_exclusive:
                            link["holdout_replay"] = "legacy_inclusive_boundary_unavailable"
                        else:
                            replay = model.replay_capture(capture)
                            link["holdout_replay"] = {field: replay[field] for field in (
                                "archive_trace_verified", "max_absolute_difference", "cohort_sha256")}
                            link["fitted_state"] = ("reconstruction_verified" if replay["archive_trace_verified"]
                                                    else "reconstructed_without_archived_holdout")
                    except ValueError:
                        link["fitted_state"] = "reconstruction_rejected"
        links.append(link)
    return links


def registry_counts(research):
    authored = versions = 0
    if research.is_file():
        from .storage import connect

        with closing(connect(research, read_only=True)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                authored, versions = db.execute("SELECT count(DISTINCT id), count(*) FROM formula_versions").fetchone()
    return {"built_in": len(definitions()), "authored": authored, "versions": versions}


def search_registry(entries, query="", family=None):
    tokens = query.casefold().split()
    return [item for item in entries if (family is None or item["family"] == family)
            and all(term in " ".join(str(item[key]) for key in ("key", "name", "version", "family", "description")).casefold()
                    for term in tokens)]


MODEL_SPECIFICATIONS = {
    "direct": "Return the registered rolling feature over up to eight received session outcomes.",
    "linear": "Fit standardized ridge (alpha=1) against the raw point outcome, then transform coefficients to the input scale.",
    "polynomial": "Expand log lag one with its square and cube and fit raw-response ridge (alpha=1).",
    "exponential": "Exponentiate log lag one as an input, fit ridge to log response and exponentiate the fitted point.",
    "power": "Fit ridge to log response on log lag one and exponentiate the fitted point.",
    "quantile": "Minimize median pinball loss with L1 penalty 0.001 on standardized features.",
    "ar": "Fit ridge (alpha=1) to log response using available log lags and exponentiate the fitted point.",
    "arima": "Fit bounded conditional innovations to differenced log history. Predict with the last difference, innovation and optional seasonal lag.",
    "bayes": "Fit Bayesian ridge with standardized features against the raw point response.",
    "distribution": "Fit a lognormal distribution with location fixed at zero and return its median.",
    "likelihood": "Fit an exponential scale to outcome minus one. Return 1 + scale × log(2).",
    "markov": "Bucket the last multiplier at 2, 5 and 10. Fit smoothed transitions and return the observed median for the prior bucket with at least eight observations.",
    "hmm": "Fit a two-state categorical HMM to verified pairs, filter up to eight past results and take the median bucket of the predictive distribution.",
    "streak-median": "Group by the trailing run below 2, capped at three. Shrink group medians toward the training median with weight 12.",
    "huber": "Fit standardized Huber regression with epsilon 1.35 and at most 300 optimization iterations.",
    "calendar-polynomial": "Add quadratic and cubic terms of normalized local clock seconds. Fit log-response ridge and exponentiate.",
    "adaptive-linear": "Fit standardized ridge to log response using the listed causal calendar and rolling features and exponentiate.",
    "adaptive-bayes": "Fit Bayesian ridge on the listed calendar and rolling features against the raw response.",
    "splines": "Fit quadratic B-splines with four knots per feature, constant extrapolation and ridge penalty 10 on log response.",
    "gaussian-process": "Fit a normalized log-response Gaussian process on up to 256 chronological training locations using RBF(1) + WhiteKernel(0.8).",
    "kalman": "Filter received log outcomes with a local-level Kalman model. Initialize at the fitted median and use process-to-measurement variance ratio 0.04.",
    "recent-fit": "Fit a log-response ridge, then modulate its first four calendar coefficients by the available date shift clipped to ±0.5.",
    "switching": "Fit a two-regime log AR(1) model and filter recent received log outcomes to obtain regime-weighted point estimates.",
}

LEGACY_ALIASES = {
    "historical median": "stat:historical-median",
    "historical baseline": "stat:historical-median",
    "streak-adjusted median": "legacy:streak-median",
    "log-chart adjusted median": "legacy:log-chart-median",
    "previous-round median model": "legacy:previous-round-median",
}

PARAMETERS = {
    "direct": ("window",), "linear": ("intercept", "coefficients", "variables", "response"),
    "arima": ("order", "coefficients"), "distribution": ("shape", "scale"),
    "likelihood": ("shift", "scale"), "markov": ("buckets", "conditional_medians", "transition"),
    "hmm": ("buckets", "starting", "transition", "emission", "bucket_medians"),
    "streak-median": ("shrinkage_prior", "group_medians", "counts"),
    "robust-rolling": ("operation", "window", "minimum"),
    "kalman": ("prior", "noise", "process_ratio"),
    "switching": ("intercepts", "slopes", "variances", "transition"),
    "splines": ("knots", "coefficients", "intercept", "names"),
    "gaussian-process": ("kernel", "centers", "weights", "target_log_mean", "target_log_scale", "names"),
    "recent-fit": ("intercept", "coefficients", "variables", "response", "modulation_limit"),
}


def normalized_name(name):
    return " ".join(unicodedata.normalize("NFKC", name or "").casefold().split())


def historical_method(name, *, probability=False, registry=None):
    registry = definitions() if registry is None else registry
    normalized = normalized_name(name)
    if not probability and normalized in LEGACY_ALIASES:
        return registry[LEGACY_ALIASES[normalized]]
    if probability:
        key = f"probability:{normalized.replace(' ', '-')}"
        key = {"probability:recent-historical-rate": "probability:above-seven-rate",
               "probability:previous-round-model-(exploratory)": "probability:legacy-previous-round",
               "probability:validated-istanbul-and-prior-round-model": "probability:above-seven-istanbul"}.get(key, key)
        if key in registry:
            return registry[key]
    elif normalized:
        match = registry.get(f"model:{name}") or registry.get(f"legacy:point:{normalized.removesuffix(' · adjusted median')}")
        if match:
            return match
    if not normalized:
        normalized = "unrecorded"
    kind = "probability" if probability else "point"
    identifier = sha256(normalized.encode("utf-8")).hexdigest()
    return FormulaDefinition(f"legacy:{kind}:{identifier}", name or "Unrecorded legacy method", "Legacy",
                             "Original method retained in its versioned historical record.",
                             version="unrecorded", validation="Historical implementation provenance unverified.",
                             provenance="Unrecognized method name retained verbatim in the source record.")


@cache
def definitions():
    from .adaptive_time import TIME_LIBRARY
    from .context_model import COMBINED_MODEL, FEATURES as CONTEXT_SIGNALS, PRIOR_ROUNDS, TODAY_WINDOW
    from .feed_features import SIGNAL_NAMES
    from .feed_model import LEGACY_UNVERIFIED_SIGNALS, MODEL_NAME as FEED_MODEL
    from .formula_forecast import CONSENSUS, METHODS, MINIMUM, MINUTE_FORMULA, VERSION as PREVIEW_VERSION
    from .formula_library import LIBRARY, ROLLING_FORMULAS
    from .research_models import BASELINE, OPTIONAL_SETTINGS, RANDOM_REFERENCE, TREE_SETTINGS
    from .research_data import FEATURES
    from .round_context import CONTEXT_FEATURES, METHODS as CONTEXT_METHODS
    from .sequence_models import HMM, NEURAL_MODELS, SETTINGS as SEQUENCE_SETTINGS
    from .time_validation import CALENDAR as TIME_FEATURES, VERSION as TIME_VALIDATION_VERSION

    entries = {}
    for family, methods in (("Point library", LIBRARY), ("Calendar and regime", TIME_LIBRARY)):
        for method in methods:
            key = f"model:{method.name}"
            group = "Statistical baseline" if method.kind in ("direct", "robust-rolling") and (
                method.name != "Damped log trend") else family
            description = (ROLLING_FORMULAS[method.name][-1] if method.kind == "robust-rolling"
                           else MODEL_SPECIFICATIONS[method.kind])
            description = f"Registered form: {description}\nInput features: {', '.join(method.features) or 'Eligible outcome history'}"
            version = "2" if method.kind == "switching" else "1"
            implementation = ("n_crash.adaptive_time:fit_time_method" if family == "Calendar and regime"
                              else "n_crash.formula_library:fit_method")
            parameters = PARAMETERS.get(method.kind, PARAMETERS["linear"])
            entries[key] = FormulaDefinition(key, method.name, group, description, version, parameters,
                                             method.features or ("eligible log history",), baseline=group == "Statistical baseline",
                                             implementation=implementation)
    for key, (name, expression) in METHODS.items():
        entries[key] = FormulaDefinition(key, name, "Statistical baseline", expression, PREVIEW_VERSION,
                                         (("minimum_matches", MINIMUM),), ("causal outcome history", "Istanbul clock"),
                                         baseline=True, implementation=("n_crash.formula_forecast:ClockHistory.match"
                                             if key == "clock" else "n_crash.formula_forecast:calculate"))
    for name, fields, kind in CONTEXT_METHODS:
        key = f"model:{name}"
        entries[key] = FormulaDefinition(key, name, "Announcement regression",
                                         "Median quantile regression on the listed verified announcement fields."
                                         if kind == "median regression" else
                                         "Fit histogram-gradient boosting for the median on listed announcement fields.",
                                         features=CONTEXT_FEATURES[fields],
                                         availability="Verified announcement receipt must precede round start within its evidence window.",
                                         implementation="n_crash.round_context:fit_context_method")
    probabilities = {
        BASELINE: "Laplace-smoothed count of threshold events in the training cohort.",
        RANDOM_REFERENCE: "Independent seed-controlled random reference used as a negative control.",
        "Logistic regression": "Fit standardized logistic regression (C=0.3) with zero imputation and missing indicators.",
        "Random forest": "Average class probabilities from 48 bootstrapped randomized trees of maximum depth six.",
        "Extra trees": "Average class probabilities from 48 extra-randomized trees of maximum depth six.",
        "Empirical distribution": "Return the unadjusted fraction of threshold events in the training cohort.",
        "Simple average": "Return the arithmetic mean of the fitted component probabilities.",
        "Weighted average": "Average the component probabilities with weights proportional to inverse ensemble-fit Brier loss.",
        "Stacked logistic regression": "Fit logistic regression (C=0.3) on the base probability vector on the purged ensemble-fit prefix.",
        "Platt calibration": "Fit logistic regression (C=1) on the clipped logit of the selected probability on the calibration partition.",
        "Isotonic calibration": "Fit a nondecreasing piecewise-linear probability mapping on the held calibration partition with clipped extrapolation.",
        HMM: "Forward-filter a categorical HMM using causally available threshold events.",
        **{name: "Fit the registered gradient-boosting classifier with the recorded settings and seed."
           for name in OPTIONAL_SETTINGS},
        **{name: "Train the registered seeded PyTorch sequence classifier on bounded past-outcome windows."
           for name in NEURAL_MODELS},
    }
    for name, description in probabilities.items():
        key = f"probability:{normalized_name(name).replace(' ', '-')}"
        settings = OPTIONAL_SETTINGS.get(name, TREE_SETTINGS if name in ("Random forest", "Extra trees") else {})
        if name in (*NEURAL_MODELS, HMM):
            settings = SEQUENCE_SETTINGS
        baseline = name in (BASELINE, "Empirical distribution")
        entries[key] = FormulaDefinition(key, name, "Threshold probability", description,
                                         "offline-research-2", tuple(settings.items()), tuple(FEATURES),
                                         domain="Finite probability in [0, 1] for the configured threshold.",
                                         baseline=baseline,
                                         role="negative-control" if name == RANDOM_REFERENCE else
                                         "statistical-baseline" if baseline else "experiment",
                                         implementation=("n_crash.sequence_models:sequence_predictions"
                                             if name in (*NEURAL_MODELS, HMM) else "n_crash.research_models:benchmark"))
    for definition in (
        FormulaDefinition("stat:historical-median", "Legacy historical median", "Statistical baseline",
                          "Median of the eligible historical outcomes used by the legacy calculation."),
        FormulaDefinition("legacy:streak-median", "Streak-adjusted median", "Historical experiment",
                          "Maximum of 1 and historical median plus the fitted streak adjustment."),
        FormulaDefinition("legacy:log-chart-median", "Log-chart adjusted median", "Historical experiment",
                          "Maximum of 1 and historical median multiplied by the fitted chart scale."),
        FormulaDefinition("legacy:previous-round-median", "Previous-round median model", "Historical experiment",
                          "Split prior outcomes by whether their predecessor reached 2×. Use the eligible group's median when the historical improvement gate passes."),
        FormulaDefinition("probability:historical-baseline", "Historical baseline", "Statistical baseline",
                          "Laplace-smoothed count of earlier outcomes at or above the chosen threshold."),
        FormulaDefinition("probability:legacy-previous-round", "Previous-round model (exploratory)", "Historical experiment",
                          "Fit a Laplace-smoothed conditional exceedance rate given the preceding threshold indicator."),
        FormulaDefinition("probability:above-seven-rate", "Recent historical rate above 7×", "Statistical baseline",
                          "Laplace-smoothed rate: (1 + count of scores > 7) / (2 + eligible round count)."),
        FormulaDefinition("probability:above-seven-istanbul", "Istanbul and prior-round rate above 7×",
                          "Threshold probability",
                          "(group hits + 80 × historical rate) / (group round count + 80)."),
    ):
        probability = definition.key.startswith("probability:")
        entries[definition.key] = replace(definition, baseline=definition.family == "Statistical baseline",
            role="statistical-baseline" if definition.family == "Statistical baseline" else "experiment",
            features=("eligible outcome history",),
            implementation=("n_crash.high_threshold:live_probability" if probability and definition.key.startswith(
                            "probability:above-seven") else "n_crash.analysis:forecast_for_db"),
            provenance="Saved legacy records retain their original method and estimates. Fitted parameter receipts may be absent.")
    entries[MINUTE_FORMULA] = FormulaDefinition(MINUTE_FORMULA, "Istanbul same-minute density mode", "Statistical baseline",
        "Among observed multipliers from the same Istanbul minute on earlier dates, select the highest Gaussian kernel density in log space.",
        PREVIEW_VERSION, (("log_bandwidth", .25),), ("Istanbul minute", "past timestamps and outcomes"), baseline=True,
        implementation="n_crash.formula_forecast:same_minute_forecast")
    entries[CONSENSUS] = FormulaDefinition(CONSENSUS, "Library median consensus", "Composite point model",
        "Return the unweighted median of the point estimates available at the announcement cutoff.", PREVIEW_VERSION,
        ("contributing forecast IDs",), ("eligible component estimates",),
        implementation="n_crash.formula_forecast:FormulaForecast.snapshot")
    for name in (*CONTEXT_SIGNALS, COMBINED_MODEL, FEED_MODEL):
        source = "n_crash.feed_model:apply_feed_model" if name == FEED_MODEL else "n_crash.context_model:apply_context_forecast"
        key = f"legacy:point:{normalized_name(name)}"
        if name == COMBINED_MODEL:
            specification = "Average the eligible estimates within each signal family and blend the family means with the historical baseline."
        elif name == FEED_MODEL:
            specification = "Group verified public telemetry into timing, betting-activity and cash-out families, then average their fitted adjustments with the historical baseline."
        else:
            specification = "Group by the specified signal and shrink the matched threshold-event rate toward the historical rate. Adjust the point by the geometric mean of the baseline and matched medians."
        params = (("prior_rounds", PRIOR_ROUNDS), ("today_history_limit", TODAY_WINDOW))
        status = ("Retained in historical records and excluded from compatibility training." if
                  name in {SIGNAL_NAMES[field] for field in LEGACY_UNVERIFIED_SIGNALS}
                  else "Legacy training must be independently established.")
        entries[key] = FormulaDefinition(key, name, "Historical point and probability model", specification,
                                         parameters=params, features=(name, "verified historical baseline"),
                                         implementation=source, validation=status)
        risk_key = f"probability:{normalized_name(name).replace(' ', '-')}"
        entries.setdefault(risk_key, replace(entries[key], key=risk_key, family="Historical threshold probability"))
    for name in ("Historical frequency", "Hour of day", "Minute of hour", "Day of week", "Time-of-day quarter hour"):
        key = f"time-probability:{normalized_name(name).replace(' ', '-')}"
        baseline = name == "Historical frequency"
        entries[key] = FormulaDefinition(key, name, "Calendar threshold probability",
            "Laplace-smoothed event rate of the training cohort." if baseline else
            "Fit subgroup event counts with 30 pseudocounts at the training baseline rate.", TIME_VALIDATION_VERSION,
            ("threshold", "counts", "subgroup hits"), (name,), baseline=baseline,
            implementation="n_crash.time_validation:compare_time_features")
    time_methods = {name: name for name in ("Logistic regression", "Random forest", "Extra trees")}
    time_methods.update({"Simple ensemble": "Simple average", "Weighted ensemble": "Weighted average",
                         "Stacked ensemble": "Stacked logistic regression"})
    for name, source in time_methods.items():
        source_key = f"probability:{normalized_name(source).replace(' ', '-')}"
        for suffix in ("Istanbul time", "no time"):
            key = f"time-probability:{normalized_name(name).replace(' ', '-')}:{normalized_name(suffix).replace(' ', '-')}"
            features = tuple(FEATURES) if suffix == "Istanbul time" else tuple(key for key in FEATURES if key not in TIME_FEATURES)
            entries[key] = replace(entries[source_key], key=key, name=f"{name} · {suffix}", features=features,
                                   version=TIME_VALIDATION_VERSION,
                                   implementation="n_crash.time_validation:compare_time_features")
    return MappingProxyType({key: replace(value, role="statistical-baseline") if value.baseline else value
                             for key, value in entries.items()})


def candidate_metadata(candidate, archive=None, registry=None):
    key = candidate.get("live_key") or candidate.get("id")
    if registry is None:
        registry = definitions()
    definition = registry.get(key)
    family = candidate.get("formula_family") or (definition.family if definition else
             "Symbolic" if key and key.startswith("symbol:") else "Unclassified")
    version = candidate.get("formula_version") or (f"{archive['version']} (archive)" if archive and archive.get("version")
                                                   else "Unrecorded")
    return family, version

