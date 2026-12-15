"""Persistent single-worker offline experiment scheduling."""

from contextlib import closing, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import platform
import sys
from time import perf_counter
from uuid import uuid4

from .automatic_discovery import METHOD as DISCOVERY_METHOD
from .bayesian_bands import HYPERPRIOR_VERSION, METHOD as BAYESIAN_BANDS, training_purge
from .datasets import load_dataset
from .diagnostics import DISCOVERY_FAILED, WORKER_LEASE_EXPIRED, calculation_failure, public_worker_failure, worker_activity
from .extreme_values import METHOD as EXTREME_VALUES, RETURN_DIAGNOSTICS_VERSION
from .historical_coverage import METHOD as HISTORICAL_COVERAGE
from .historical_coverage import GRID_DRAWS, GRID_DEFAULT_SIZE, GRID_SEED, GRID_VERSION
from .historical_regimes import BLOCKS as REGIME_BLOCKS, METHOD as HISTORICAL_REGIMES, VERSION as REGIME_VERSION
from .historical_regimes import boundaries as regime_boundaries
from .hierarchical_bayes_sampling import METHOD as HIERARCHY_SAMPLING
from .recurrence_study import METHOD as RECURRENCE
from .parametric_copula import METHOD as PARAMETRIC_COPULA
from .information_metrics import VERSION as INFORMATION_METRICS_VERSION
from .leakage import canonical
from .observation_likelihood import (DIAGNOSTIC_SELECTION_VERSION, METHOD as OBSERVATION_LIKELIHOOD,
                                     SELECTION_METHOD, SELECTION_VERSION)
from .model_provenance import runtime_versions, software_identity, state_digest
from .positive_distributions import VERSION as DISTRIBUTION_FIT_VERSION
from .registry_eval import METHOD as REGISTRY_METHOD
from .research_data import fingerprint, microseconds, utc_text
from .storage import connect, connection_cache, utc
from .gaussian_mixture_distribution import VERSION as GAUSSIAN_MIXTURE_VERSION
from .student_distribution import VERSION as STUDENT_T_FIT_VERSION
from .tail_uncertainty import METHOD as TAIL_UNCERTAINTY
from .temporal_ablation import METHOD as TEMPORAL_ABLATION
from .temporal_research import METHOD as TEMPORAL_RESEARCH
from .v4_math import METHODS, SIMULATION_METHODS, VERSION, compute, synthetic
from .v4_store import initialize, transaction


TRANSITIONS = {
    "draft": {"queued", "cancelling"},
    "queued": {"preparing", "paused", "cancelling"},
    "preparing": {"running", "paused", "cancelling", "failed", "queued"},
    "running": {"paused", "cancelling", "failed", "completed", "queued"},
    "paused": {"queued", "cancelling"},
    "cancelling": {"cancelled"},
    "cancelled": {"archived"},
    "failed": {"queued", "archived"},
    "completed": {"verification pending", "archived"},
    "verification pending": {"verified", "rejected", "completed"},
    "verified": {"archived"},
    "rejected": {"archived"},
    "archived": set(),
}
USER_TARGETS = {"queued", "paused", "cancelling", "archived"}
LEASE = timedelta(seconds=120)
SYNTHETIC = ("iid", "dependent", "shift", "periodic")
WORKER_LIMIT_UNAVAILABLE = -1
WORKER_LIMIT_BELOW_USAGE = -2
PROGRESS_EVENT = "Numerical progress "


@dataclass(frozen=True)
class Configuration:
    seed: int = 42
    draws: int = 199
    threshold: float = 2.
    size: int = 64
    prior: tuple[float, float] = (1., 1.)
    synthetic: str = "iid"
    synthetic_count: int = 1024
    objective: str = ""
    numerical_threads: int | None = None
    information_metrics_version: int | None = None
    distribution_fit_version: int | None = None
    band_hyperprior_version: int | None = None
    tail_diagnostics_version: str | None = None
    student_t_fit_version: int | None = None
    gaussian_mixture_version: int | None = None
    coverage_grid_version: str | None = None
    instrument_selection_version: str | None = None
    regime_windows: tuple[tuple[str, str], tuple[str, str]] | None = None
    regime_version: str | None = None
    temporal_study: dict | None = None

    def validate(self):
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError("The seed must be an integer in [0, 2³²).")
        if type(self.draws) is not int or not 20 <= self.draws <= 1999:
            raise ValueError("Choose 20–1999 draws.")
        if type(self.size) is not int or not 8 <= self.size <= 4096:
            raise ValueError("Choose 8–4096 synthetic trials per simulation replicate.")
        if not math.isfinite(self.threshold) or not 1 < self.threshold <= 10_000_000:
            raise ValueError("Choose a finite threshold above 1× and at most 10,000,000×.")
        try:
            valid_prior = len(self.prior) == 2 and all(
                math.isfinite(value) and .01 <= value <= 10_000 for value in self.prior)
        except (TypeError, OverflowError):
            valid_prior = False
        if not valid_prior:
            raise ValueError('Set prior to two numbers from 0.01 to 10,000, for example {"prior":[2,4]}.')
        if self.synthetic not in SYNTHETIC or type(self.synthetic_count) is not int or not 40 <= self.synthetic_count <= 50_000:
            raise ValueError("Choose a registered synthetic control with 40–50,000 observations.")
        if not isinstance(self.objective, str) or len(self.objective) > 480 or any(ord(c) < 32 for c in self.objective):
            raise ValueError("Enter a single-line research objective of up to 480 characters.")
        if self.numerical_threads is not None and (type(self.numerical_threads) is not int or
                                                   not 1 <= self.numerical_threads <= 12):
            raise ValueError("Choose a numerical thread ceiling between 1 and 12.")
        if self.information_metrics_version is not None and (type(self.information_metrics_version) is not int
                                                             or self.information_metrics_version != INFORMATION_METRICS_VERSION):
            raise ValueError("The information metrics version is unavailable.")
        if self.distribution_fit_version is not None and (type(self.distribution_fit_version) is not int
                                                           or self.distribution_fit_version != DISTRIBUTION_FIT_VERSION):
            raise ValueError("The positive distribution fit version is unavailable.")
        if self.band_hyperprior_version is not None and (type(self.band_hyperprior_version) is not int
                                                           or self.band_hyperprior_version != HYPERPRIOR_VERSION):
            raise ValueError("The Bayesian multiplier-band concentration hierarchy is unavailable.")
        if self.tail_diagnostics_version not in (None, RETURN_DIAGNOSTICS_VERSION):
            raise ValueError("The extreme-value return diagnostics version is unavailable.")
        if self.student_t_fit_version is not None and (
                type(self.student_t_fit_version) is not int or self.student_t_fit_version != STUDENT_T_FIT_VERSION):
            raise ValueError("The log-Student-t fit version is unavailable.")
        if self.gaussian_mixture_version is not None and (
                type(self.gaussian_mixture_version) is not int or self.gaussian_mixture_version != GAUSSIAN_MIXTURE_VERSION):
            raise ValueError("The log-Gaussian mixture version is unavailable.")
        if self.coverage_grid_version is not None and (
                self.coverage_grid_version != GRID_VERSION
                or (self.seed, self.draws, self.size) != (GRID_SEED, GRID_DRAWS, GRID_DEFAULT_SIZE)):
            raise ValueError("Use the registered block-length grid, 199 draws and seed 42.")
        if self.instrument_selection_version not in (None, SELECTION_VERSION, DIAGNOSTIC_SELECTION_VERSION):
            raise ValueError("The instrument selection version is unavailable.")


class Interrupted(Exception):
    """The worker lost authority to compute or complete an experiment."""


def _lease():
    return (datetime.now(timezone.utc) + LEASE).isoformat(timespec="microseconds")


def _lookup(db, identifier):
    row = db.execute("SELECT * FROM v4_experiments WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("Experiment was not found.")
    return row


def _event(db, identifier, old, new, detail):
    db.execute("INSERT INTO v4_experiment_events(experiment,created,old_state,new_state,detail) VALUES (?,?,?,?,?)",
               (identifier, utc(), old, new, detail))


def _transition(db, row, target, detail, *, release=False):
    old = row["state"]
    if target not in TRANSITIONS[old]:
        raise ValueError(f"Experiment cannot move from {old} to {target}.")
    db.execute("""UPDATE v4_experiments SET state=?,detail=?,
                  owner=CASE WHEN ? THEN NULL ELSE owner END, lease=CASE WHEN ? THEN NULL ELSE lease END
                  WHERE id=?""", (target, detail, release, release, row["id"]))
    _event(db, row["id"], old, target, detail)


def temporal_configuration(path, settings, cutoff=None):
    from .temporal_research import Study

    study = Study(**settings)
    study.validate()
    start = study.boundaries(cutoff)[0] if cutoff else study.boundaries()[0]
    if study.tracked_pattern is not None:
        prior = read(path, study.tracking_experiment)
        previous = prior["result"]
        if (prior["experiment"]["method"] != TEMPORAL_RESEARCH or not previous
                or prior["result_sha256"] != study.tracking_result_sha256):
            raise ValueError("The previous temporal result does not match its tracking receipt.")
        evidence = previous["calculation"]["findings"]
        if not any(row["definition"] == study.tracked_pattern for row in evidence["patterns"]):
            raise ValueError("The tracked pattern does not match the earlier temporal archive.")
        if start < microseconds(evidence["partitions"]["holdout"]["end_exclusive"]):
            raise ValueError("Begin tracking on dates after the earlier archived holdout. The development cutoff still applies.")
    return study


def validate_draft(path, name, method, *, dataset=None, config=Configuration(), scheduled=None):
    if not name.strip() or len(name) > 120 or method not in METHODS:
        raise ValueError("Enter a name and select a registered method.")
    config.validate()
    if method == DISCOVERY_METHOD:
        from .automatic_discovery import Configuration as DiscoveryConfig

        if not isinstance(config, DiscoveryConfig) or bool(dataset) == bool(config.fixture):
            raise ValueError("Choose one immutable historical dataset or one versioned synthetic fixture.")
    if method == REGISTRY_METHOD:
        from .registry_eval import Configuration as RegistryConfig, plans

        if dataset is None or not isinstance(config, RegistryConfig):
            raise ValueError("Choose a frozen dataset and configured Formula Registry versions.")
        plans(path, config)
    if method == TEMPORAL_RESEARCH:
        if dataset is None or not isinstance(getattr(config, "temporal_study", None), dict):
            raise ValueError("Use Research Intelligence to configure a temporal study on a frozen dataset.")
        temporal_study = temporal_configuration(path, config.temporal_study)
    elif getattr(config, "temporal_study", None) is not None:
        raise ValueError("Temporal study settings apply to Chronological temporal research.")
    if method == TEMPORAL_ABLATION and dataset is None:
        raise ValueError("Choose a frozen development dataset for temporal feature ablation.")
    if method in (HISTORICAL_COVERAGE, TAIL_UNCERTAINTY) and dataset is None:
        raise ValueError(f"Choose an immutable development dataset for {METHODS[method].title.lower()}.")
    if method != HISTORICAL_COVERAGE and getattr(config, "coverage_grid_version", None) is not None:
        raise ValueError("The registered block-length grid applies to historical interval coverage.")
    if method != SELECTION_METHOD and getattr(config, "instrument_selection_version", None) is not None:
        raise ValueError("The selection version applies to synthetic instrument model comparison.")
    cohort = {"kind": "synthetic", "control": getattr(config, "synthetic", None)}
    if method in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD):
        if dataset or config.synthetic_count < METHODS[method].minimum:
            raise ValueError("Choose the registered synthetic instruments with at least 160 records per family.")
        from .observation_likelihood import JOINT_VERSION

        cohort = {"kind": "registered synthetic observation instruments", "version": JOINT_VERSION,
                  "records_per_family": config.synthetic_count}
    if method == HIERARCHY_SAMPLING:
        if dataset is not None:
            raise ValueError("Choose the registered synthetic count fixtures for hierarchical sampling.")
        cohort = {"kind": "registered synthetic count fixtures", "control": "balanced and heterogeneous"}
    if method == RECURRENCE:
        if not 8 <= config.size <= 128:
            raise ValueError("Choose a seasonal period between 8 and 128 retained rounds.")
        if dataset is None:
            cohort = {"kind": "registered temporal controls", "control": "known period, structural break and independent random"}
    if method == PARAMETRIC_COPULA and dataset is None:
        cohort = {"kind": "registered synthetic copula controls", "control": "dependent and independent pairs"}
    if method == HISTORICAL_REGIMES:
        if dataset is None or config.size not in REGIME_BLOCKS or not 99 <= config.draws <= 399:
            raise ValueError("Choose an immutable development dataset, a block length of 8, 16 or 32, and 99–399 draws.")
        if config.regime_version not in (None, REGIME_VERSION):
            raise ValueError("The historical regime definition version is unavailable.")
    elif getattr(config, "regime_windows", None) is not None or getattr(config, "regime_version", None) is not None:
        raise ValueError("Historical windows are only available for Historical regime comparison.")
    if dataset is not None:
        if method in SIMULATION_METHODS:
            raise ValueError("The Monte Carlo experiment uses synthetic trials.")
        manifest, _ = load_dataset(path, dataset)
        if not METHODS[method].minimum <= manifest["count"] <= 50_000:
            raise ValueError("The selected dataset does not meet the method's sample-size bounds.")
        cohort = {"kind": "immutable development dataset", "id": dataset, "rounds": manifest["count"]}
        if method == TEMPORAL_RESEARCH:
            cohort["partition_boundaries"] = [
                utc_text(item) for item in temporal_study.boundaries(manifest["research_cutoff"])]
        if method == HISTORICAL_REGIMES:
            cohort["windows"] = [[utc_text(t) for t in window] for window in
                                 regime_boundaries(config.regime_windows, manifest["research_cutoff"])]
    elif method == EXTREME_VALUES and config.synthetic_count < METHODS[method].minimum:
        raise ValueError(f"Choose at least {METHODS[method].minimum} synthetic observations for extreme values.")
    try:
        run_at = utc_text(microseconds(scheduled or utc()))
    except (ValueError, OverflowError) as error:
        raise ValueError("Enter an ISO-8601 scheduled time with a UTC offset.") from error
    return {"name": name.strip(), "method": METHODS[method].title, "assumption": METHODS[method].assumption,
            "cohort": cohort, "scheduled": run_at, "objective": getattr(config, "objective", "")}


def create(path, name, method, *, dataset=None, config=Configuration(), scheduled=None):
    draft = validate_draft(path, name, method, dataset=dataset, config=config, scheduled=scheduled)
    initialize(path)
    identifier = uuid4().hex
    settings = asdict(config)
    if method == TEMPORAL_RESEARCH:
        from .temporal_research import Study

        settings["temporal_study"] = asdict(Study(**config.temporal_study))
    else:
        settings.pop("temporal_study", None)
    if method == HISTORICAL_REGIMES:
        settings["regime_windows"] = draft["cohort"]["windows"]
        settings["regime_version"] = REGIME_VERSION
    else:
        settings.pop("regime_windows", None)
        settings.pop("regime_version", None)
    if method == SELECTION_METHOD:
        settings["instrument_selection_version"] = settings["instrument_selection_version"] or DIAGNOSTIC_SELECTION_VERSION
    else:
        settings.pop("instrument_selection_version", None)
    if settings.get("coverage_grid_version") is None:
        settings.pop("coverage_grid_version", None)
    if method == "information":
        settings["information_metrics_version"] = INFORMATION_METRICS_VERSION
    else:
        settings.pop("information_metrics_version", None)
    if method == "distribution":
        settings["distribution_fit_version"] = DISTRIBUTION_FIT_VERSION
        settings["student_t_fit_version"] = STUDENT_T_FIT_VERSION
        settings["gaussian_mixture_version"] = GAUSSIAN_MIXTURE_VERSION
    else:
        settings.pop("distribution_fit_version", None)
        settings.pop("student_t_fit_version", None)
        settings.pop("gaussian_mixture_version", None)
    if method == BAYESIAN_BANDS:
        settings["band_hyperprior_version"] = HYPERPRIOR_VERSION
    else:
        settings.pop("band_hyperprior_version", None)
    if method == EXTREME_VALUES:
        settings["tail_diagnostics_version"] = RETURN_DIAGNOSTICS_VERSION
    else:
        settings.pop("tail_diagnostics_version", None)
    with transaction(path) as db:
        db.execute("""INSERT INTO v4_experiments(id,name,method,created,dataset,config,state,scheduled)
                      VALUES (?,?,?,?,?,?,'draft',?)""",
                   (identifier, draft["name"], method, utc(), dataset, canonical(settings), draft["scheduled"]))
        _event(db, identifier, None, "draft", "Experiment specification saved.")
    return identifier


def request(path, identifier, target):
    from .research_plans import owning_plan

    if target not in USER_TARGETS:
        raise ValueError("Choose a supported experiment action.")
    with transaction(path) as db:
        row = _lookup(db, identifier)
        if owning_plan(db, identifier):
            raise ValueError("Manage this study from its Research Coordinator plan.")
        if target == "queued" and row["owner"]:
            raise ValueError("Wait for the previous worker to acknowledge the pause.")
        if target == "queued" and row["state"] == "failed" and row["method"] == DISCOVERY_METHOD and db.execute(
                "SELECT 1 FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone():
            raise ValueError("This discovery has archived diagnostics. Start a new search to change the settings.")
        _transition(db, row, target, f"User requested {target}.")
        if target == "cancelling" and row["owner"] is None:
            _transition(db, _lookup(db, identifier), "cancelled", "Cancelled before execution.")


def _recover(db, now):
    for row in db.execute("SELECT * FROM v4_experiments WHERE owner IS NOT NULL AND lease<=?", (now,)).fetchall():
        if row["state"] == "paused":
            db.execute("UPDATE v4_experiments SET owner=NULL,lease=NULL WHERE id=?", (row["id"],))
        else:
            target = {"preparing": "queued", "running": "queued", "cancelling": "cancelled",
                      "verification pending": "completed"}[row["state"]]
            _transition(db, row, target, WORKER_LEASE_EXPIRED, release=True)


def claim(path, worker):
    from .research_plans import claimable

    if not path.is_file():
        return None
    with transaction(path) as db:
        now = utc()
        _recover(db, now)
        if db.execute("""SELECT 1 FROM v4_experiments WHERE owner IS NOT NULL
                          AND state IN ('preparing','running','paused','cancelling') LIMIT 1""").fetchone():
            return None
        row = db.execute("""SELECT * FROM v4_experiments WHERE state='queued' AND scheduled<=?
                           ORDER BY scheduled,created,id LIMIT 1""", (now,)).fetchone()
        if row is None or not claimable(db, row):
            return None
        _transition(db, row, "preparing", "Worker claimed the scheduled job.")
        db.execute("UPDATE v4_experiments SET owner=?,lease=? WHERE id=?", (worker, _lease(), row["id"]))
        return row["id"]


def _checkpoint(path, identifier, worker, progress, checkpoint=None, *, detail=None):
    with transaction(path) as db:
        row = _lookup(db, identifier)
        if row["owner"] != worker or row["state"] != "running":
            raise Interrupted
        payload = (canonical({"experiment": identifier, "method_version": VERSION, "state": checkpoint,
                              "sha256": state_digest([identifier, VERSION, checkpoint])})
                   if checkpoint is not None else None)
        db.execute("""UPDATE v4_experiments SET progress=max(progress,?), lease=?,
                      checkpoint=coalesce(?,checkpoint) WHERE id=?""", (progress, _lease(), payload, identifier))
        if row["progress"] < progress < 1:
            _event(db, identifier, "running", "running", PROGRESS_EVENT + repr(float(progress)))
        if detail is not None:
            _event(db, identifier, "running", "running", worker_activity(detail))


def study_inputs(path, row, config):
    """Resolve the immutable cohort or reconstruct the seeded synthetic input."""
    timestamps = None
    if row["dataset"]:
        info, items = load_dataset(path, row["dataset"])
        values = [item.multiplier for item in items]
        timestamps = [item.start for item in items]
        if row["method"] == BAYESIAN_BANDS:
            purged = training_purge(items)
            excluded = set(purged)
            split = len(items) * 3 // 4
            info["bayesian_band_partition"] = {"purged_training_indices": purged,
                "training_sha256": fingerprint(item for index, item in enumerate(items[:split]) if index not in excluded),
                "holdout_sha256": fingerprint(items[split:]), "holdout_start": utc_text(items[split].start)}
    elif row["method"] in SIMULATION_METHODS:
        values = ()
        info = {"kind": "synthetic trials", "seed": config.seed, "rounds": 0}
    else:
        values = synthetic(config.synthetic, config.seed, config.synthetic_count)
        info = {"kind": "synthetic control", "generator": config.synthetic, "seed": config.seed, "rounds": len(values),
                "fingerprint": state_digest(values.tolist())}
    return info, values, timestamps


def calculate(path, row, *, callback=None, cancel=None):
    """Run the frozen specification and return the calculation plus dataset identity."""
    method = row["method"]
    if method == DISCOVERY_METHOD:
        from .automatic_discovery import Configuration as DiscoveryConfig, execute

        return execute(path, row["dataset"], DiscoveryConfig(**json.loads(row["config"])),
                       callback=callback, cancel=cancel)
    if method == REGISTRY_METHOD:
        from .registry_eval import Configuration as RegistryConfig, LEGACY_VERSION, evaluate

        info, observations = load_dataset(path, row["dataset"])
        settings = json.loads(row["config"])
        settings.setdefault("evaluation_version", LEGACY_VERSION)
        config = RegistryConfig(**settings)
        return {"dataset": info, "calculation": evaluate(path, info, observations, config, callback=callback, cancel=cancel)}
    config = Configuration(**json.loads(row["config"]))
    config.validate()
    if method == TEMPORAL_RESEARCH:
        from .temporal_research import evaluate

        if not row["dataset"] or config.temporal_study is None:
            raise ValueError("Choose a frozen development dataset and saved temporal study settings.")
        manifest, rounds = load_dataset(path, row["dataset"])
        settings = temporal_configuration(path, config.temporal_study, manifest["research_cutoff"])
        return {"dataset": manifest, "calculation": evaluate(manifest, rounds, asdict(settings),
                                                              callback=callback, cancel=cancel)}
    if method == HISTORICAL_REGIMES:
        from .historical_regimes import evaluate

        if config.regime_version != REGIME_VERSION or config.size not in REGIME_BLOCKS or not 99 <= config.draws <= 399:
            raise ValueError("The archived regime definition or resampling settings are unavailable.")
        manifest, rounds = load_dataset(path, row["dataset"])
        return {"dataset": manifest, "calculation": evaluate(manifest, rounds, config, callback=callback, cancel=cancel)}
    if method == TEMPORAL_ABLATION:
        from .temporal_ablation import evaluate

        manifest, rounds = load_dataset(path, row["dataset"])
        return {"dataset": manifest, "calculation": evaluate(rounds, config, callback=callback, cancel=cancel)}
    if method == TAIL_UNCERTAINTY:
        from .tail_uncertainty import evaluate

        if row["dataset"] is None:
            raise ValueError("Choose an immutable development dataset for historical tail uncertainty.")
        manifest, rounds = load_dataset(path, row["dataset"])
        return {"dataset": manifest, "calculation": evaluate(rounds, config, callback=callback, cancel=cancel)}
    if method == HISTORICAL_COVERAGE:
        from .historical_coverage import evaluate

        if row["dataset"] is None:
            raise ValueError("Choose an immutable development dataset for historical interval coverage.")
        manifest, rounds = load_dataset(path, row["dataset"])
        return {"dataset": manifest, "calculation": evaluate(rounds, config, callback=callback, cancel=cancel)}
    if method in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD):
        from .observation_likelihood import compare_models, evaluate, instruments

        if row["dataset"] or config.synthetic_count < METHODS[method].minimum:
            raise ValueError("The instrument likelihood uses registered synthetic inputs.")
        manifest, data = instruments(config.seed, config.synthetic_count)
        if method == SELECTION_METHOD:
            calculation = compare_models(data, version=config.instrument_selection_version or SELECTION_VERSION,
                                         callback=callback, cancel=cancel)
        else:
            calculation = evaluate(data, callback=callback, cancel=cancel)
        return {"dataset": manifest, "calculation": calculation}
    if method == HIERARCHY_SAMPLING:
        from .hierarchical_bayes_sampling import evaluate, instruments

        if row["dataset"] is not None:
            raise ValueError("Hierarchical sampling uses the registered synthetic count fixtures.")
        return {"dataset": instruments(), "calculation": evaluate(config, callback=callback, cancel=cancel)}
    if method == PARAMETRIC_COPULA:
        from .parametric_copula import evaluate, historical_pairs, instruments

        if row["dataset"] is None:
            manifest, cases = instruments(config.seed, config.synthetic_count)
        else:
            manifest, observations = load_dataset(path, row["dataset"])
            cases = historical_pairs(observations)
        return {"dataset": manifest, "calculation": evaluate(cases, config, callback=callback, cancel=cancel)}
    if method == RECURRENCE:
        from .recurrence_study import evaluate, historical_case, instruments

        if not 8 <= config.size <= 128:
            raise ValueError("The archived seasonal period is outside the registered range.")
        if row["dataset"] is None:
            manifest, cases = instruments(config.seed, config.synthetic_count, config.size)
        else:
            manifest, observations = load_dataset(path, row["dataset"])
            cases = historical_case(observations)
        return {"dataset": manifest, "calculation": evaluate(cases, config, callback=callback, cancel=cancel)}
    info, values, timestamps = study_inputs(path, row, config)
    resume = None
    if callback is not None and row["checkpoint"] and method in SIMULATION_METHODS:
        saved = json.loads(row["checkpoint"])
        resume = saved["state"]
        if (saved["experiment"] != row["id"] or saved["method_version"] != VERSION
                or state_digest([row["id"], VERSION, resume]) != saved["sha256"]):
            raise ValueError("The saved experiment checkpoint failed integrity verification.")
    result = compute(method, values, timestamps=timestamps, seed=config.seed, threshold=config.threshold,
                     draws=config.draws, size=config.size, prior=config.prior, checkpoint=callback, resume=resume,
                     band_purge=info.get("bayesian_band_partition", {}).get("purged_training_indices", ()),
                     tail_iid=not row["dataset"] and config.synthetic == "iid", cancel=cancel,
                     extended_information=config.information_metrics_version is not None,
                     extended_distribution=config.distribution_fit_version is not None,
                     student_t=config.student_t_fit_version is not None,
                     gaussian_mixture=config.gaussian_mixture_version is not None,
                     hierarchical_bands=config.band_hyperprior_version is not None,
                     tail_diagnostics=config.tail_diagnostics_version is not None)
    return {"dataset": info, "calculation": result}


def _stop(path, identifier, worker, error):
    with transaction(path) as db:
        row = _lookup(db, identifier)
        if row["owner"] != worker:
            return
        if row["state"] == "paused":
            db.execute("UPDATE v4_experiments SET owner=NULL,lease=NULL WHERE id=?", (identifier,))
        elif row["state"] == "cancelling":
            _transition(db, row, "cancelled", "Worker acknowledged cancellation.", release=True)
        elif row["state"] in ("preparing", "running"):
            failure = calculation_failure(error)
            _transition(db, row, "failed", f"{failure.code} — {failure.detail}", release=True)


def run_one(path, stop=None, *, thread_ceiling=None):
    from .research_control import check_cancelled
    from .research_plans import BudgetExpired, PhaseControl, phase_policy

    worker = uuid4().hex
    identifier = claim(path, worker)
    if identifier is None:
        return None
    try:
        with transaction(path) as db:
            row = _lookup(db, identifier)
            if row["owner"] != worker or row["state"] != "preparing":
                raise Interrupted
            _transition(db, row, "running", "Execution started.")
            if not row["progress"]:
                _event(db, identifier, "running", "running", PROGRESS_EVENT + "0")
            policy = phase_policy(db, row)
        started = utc()
        clock = perf_counter()

        control = PhaseControl(path, identifier, *policy, stop=None) if policy else None

        def callback(fraction, snapshot=None, *, detail=None):
            if stop is not None and stop.is_set():
                with transaction(path) as db:
                    current = _lookup(db, identifier)
                    if current["owner"] == worker and current["state"] == "running":
                        _transition(db, current, "queued", "Application closed. Job can resume.", release=True)
                raise Interrupted
            if control is not None:
                check_cancelled(control)
            if detail is None:
                _checkpoint(path, identifier, worker, fraction, snapshot)
            else:
                _checkpoint(path, identifier, worker, fraction, snapshot, detail=detail)

        configuration = json.loads(row["config"])
        requested_threads = configuration.get("numerical_threads")
        ceilings = [limit for limit in (requested_threads, thread_ceiling, 1 if control else None) if limit is not None]
        applied_threads = min(ceilings) if ceilings else None
        from threadpoolctl import threadpool_limits

        with threadpool_limits(limits=applied_threads) if applied_threads is not None else nullcontext():
            receipt = calculate(path, row, callback=callback, cancel=control) if control else calculate(path, row, callback=callback)
        if control:
            check_cancelled(control)
        receipt.update({"experiment": identifier, "configuration": configuration,
                        "started": started, "elapsed_seconds": perf_counter() - clock,
                        "software": software_identity(), "runtime": runtime_versions(),
                        "resource_allocation": {"numerical_thread_ceiling": applied_threads,
                                                "requested_numerical_threads": requested_threads,
                                                "worker_profile_thread_ceiling": thread_ceiling},
                        "hardware": {"machine": platform.machine(), "processor": platform.processor()}})
        with transaction(path) as db:
            current = _lookup(db, identifier)
            if current["owner"] != worker or current["state"] != "running":
                raise Interrupted
            finished = utc()
            db.execute("INSERT INTO v4_experiment_results VALUES (?,?,?,?)",
                       (identifier, finished, canonical(receipt), state_digest([finished, receipt])))
            calculation = receipt["calculation"]
            discovery = calculation["findings"] if row["method"] == DISCOVERY_METHOD else {}
            target = "failed" if discovery.get("status") == "failed" else "completed"
            if target == "completed" and not discovery:
                _event(db, identifier, "running", "running", PROGRESS_EVENT + "1")
            detail = DISCOVERY_FAILED if target == "failed" else "Result and provenance archived."
            _transition(db, current, target, detail, release=True)
    except BudgetExpired:
        with transaction(path) as db:
            current = _lookup(db, identifier)
            if current["owner"] == worker and current["state"] == "running":
                _transition(db, current, "failed", "plan-budget — Research plan calculation time budget expired.", release=True)
        _stop(path, identifier, worker, Interrupted())
    except Exception as error:
        _stop(path, identifier, worker, error)
    return identifier


def worker_loop(path, controls, stop, applied_limit=None):
    """Entry point for the isolated offline Windows worker."""
    import sqlite3

    from .v4_health import load_resource_profile
    from .research_plans import advance

    memory = None
    if sys.platform == "win32":
        import psutil

        from .windows_job import MIB, WorkerMemory

        memory = WorkerMemory()
        process = psutil.Process()
    try:
        while not stop.is_set():
            idle_poll = 2
            try:
                profile = load_resource_profile(controls)
                profile.validate()
                idle_poll = profile.idle_poll_seconds
                if memory is not None:
                    try:
                        # Commitment that predates job membership is not retroactively released.
                        if process.memory_info().private > profile.ram_mib * MIB:
                            if applied_limit is not None:
                                applied_limit.value = WORKER_LIMIT_BELOW_USAGE
                            stop.wait(2)
                            continue
                        memory.configure(profile.ram_mib)
                    except (OSError, psutil.Error):
                        if applied_limit is not None:
                            applied_limit.value = WORKER_LIMIT_UNAVAILABLE
                        stop.wait(2)
                        continue
                    if applied_limit is not None:
                        applied_limit.value = profile.ram_mib
                if profile.ready():
                    with connection_cache(profile.cache_mib * 1024):
                        if advance(path, stop):
                            continue
                        if run_one(path, stop, thread_ceiling=profile.workers) is not None:
                            continue
            except (OSError, sqlite3.Error, ValueError, TypeError):
                # A subsequent control refresh or restart can recover the queue.
                pass
            stop.wait(idle_poll)
    finally:
        if memory is not None:
            memory.close()


def jobs(path):
    if not path.is_file():
        return []
    with closing(connect(path, read_only=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            return []
        rows = [dict(row) for row in db.execute("""SELECT id,name,method,dataset,state,progress,scheduled,detail
                                                  FROM v4_experiments ORDER BY created DESC,id""")]
        for row in rows:
            if row["state"] == "failed":
                row["detail"] = public_worker_failure(row["detail"])
        return rows


def read(path, identifier):
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        row = dict(_lookup(db, identifier))
        if row["state"] == "failed":
            row["detail"] = public_worker_failure(row["detail"])
        events = [dict(item) for item in db.execute("""SELECT created,old_state,new_state,detail
                FROM v4_experiment_events WHERE experiment=? ORDER BY sequence""", (identifier,))]
        progress = []
        transitions = []
        for event in events:
            if event["old_state"] == event["new_state"] == "running":
                if event["detail"].startswith(PROGRESS_EVENT):
                    try:
                        fraction = float(event["detail"][len(PROGRESS_EVENT):])
                    except ValueError:
                        fraction = None
                    if fraction is not None and 0 <= fraction <= 1:
                        progress.append({"created": event["created"], "fraction": fraction})
                    continue
                event["detail"] = worker_activity(event["detail"])
            elif event["new_state"] == "failed":
                event["detail"] = public_worker_failure(event["detail"])
            transitions.append(event)
        data = db.execute("SELECT created,payload,digest FROM v4_experiment_results WHERE experiment=?",
                          (identifier,)).fetchone()
        result = json.loads(data["payload"]) if data else None
        if data and state_digest([data["created"], result]) != data["digest"]:
            raise ValueError("The saved experiment result failed its checksum.")
        return {"experiment": row, "events": transitions, "progress_history": progress,
                "result": result, "result_sha256": data["digest"] if data else None}
