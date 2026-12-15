"""Definition-time contracts for registered fit families."""


def parameter(name, type_, meaning, domain, **settings):
    return {"name": name, "type": type_, "meaning": meaning, "domain": domain,
            "role": "configured" if "default" in settings else "fitted", **settings}


AFFINE = (
    parameter("intercept", "float64", "Affine offset on the fitted response scale.", "Finite real."),
    parameter("coefficients", "float64[]", "One slope per variable in archived order.", "Finite reals."),
    parameter("variables", "str[]", "Ordered names of the transformed predictors.", "Names unique within the fitted design."),
    parameter("response", "str", "Scale of the fitted affine response.", "raw or log."),
)
RIDGE = parameter("alpha", "float64", "L2 shrinkage on standardized slopes.", "Nonnegative real.", default=1.)
STATE = {
    "distribution": (parameter("shape", "float64", "Standard deviation on the log scale.", "Positive real."),
                     parameter("scale", "float64", "Exponent of the fitted log mean.", "Positive multiplier.")),
    "likelihood": (parameter("shift", "float64", "Lower support endpoint before the exponential fit.", "Fixed at 1.", default=1.),
                   parameter("scale", "float64", "Mean excess above the fixed lower endpoint.", "Nonnegative multiplier excess.")),
    "splines": (parameter("knots", "float64[][]", "Spline knots in feature order.", "Finite nondecreasing vectors."),
                parameter("coefficients", "float64[]", "Slope per transformed spline basis column.", "Finite reals."),
                AFFINE[0], parameter("names", "str[]", "Input features in spline transform order.", "Registered input names.")),
    "gaussian-process": (
        parameter("kernel", "str", "Fixed RBF plus white-noise covariance.", "Registered kernel specification."),
        parameter("centers", "float64[][]", "Selected chronological training feature rows.", "At most 256 finite rows."),
        parameter("weights", "float64[]", "Solution of the regularized covariance system.", "One finite value per center."),
        parameter("target_log_mean", "float64", "Location used for response normalization.", "Finite natural log."),
        parameter("target_log_scale", "float64", "Scale used for response normalization.", "Nonnegative real."),
        parameter("names", "str[]", "Predictors in covariance-matrix order.", "Registered names.")),
}
REGULARIZATION = {
    "linear": (RIDGE,), "polynomial": (RIDGE,), "exponential": (RIDGE,), "power": (RIDGE,), "ar": (RIDGE,),
    "calendar-polynomial": (RIDGE,), "adaptive-linear": (RIDGE,),
    "recent-fit": (RIDGE, parameter("modulation_limit", "float64", "Clip on the date-shift contribution.", "Fixed at 0.5.", default=.5)),
    "quantile": (parameter("quantile", "float64", "Target conditional quantile.", "Strictly between zero and one.", default=.5),
                 parameter("alpha", "float64", "L1 penalty on standardized slopes.", "Nonnegative real.", default=.001)),
    "huber": (parameter("epsilon", "float64", "Standardized residual cutoff for linear loss.", "At least 1.", default=1.35),
              parameter("max_iter", "int", "Maximum solver iterations.", "Nonnegative integer.", default=300)),
    "splines": (parameter("n_knots", "int", "Number of knots per input before boundary extension.", "At least two.", default=4),
                parameter("degree", "int", "Spline polynomial degree.", "Nonnegative integer.", default=2),
                parameter("alpha", "float64", "Ridge penalty on transformed basis slopes.", "Nonnegative real.", default=10.)),
    "gaussian-process": (parameter("length_scale", "float64", "RBF distance scale.", "Positive real.", default=1.),
                         parameter("noise_level", "float64", "Diagonal white-noise kernel contribution.", "Nonnegative real.", default=.8)),
}


def feature_contract(name, order, description, availability):
    if name in ("eligible log history", "causal outcome history", "eligible outcome history", "past timestamps and outcomes",
                "training multipliers"):
        kind = "ordered observations"
        unit = "natural log of multiplier" if name == "eligible log history" else "timestamped completed multiplier"
        description = description or "Chronological eligible outcomes from the frozen cohort."
    elif name in ("Istanbul clock", "Istanbul minute", "Hour of day", "Minute of hour", "Day of week",
                  "Time-of-day quarter hour"):
        kind, unit = "calendar coordinate", "Europe/Istanbul local time"
        description = description or "Istanbul local calendar coordinate at the scoring cutoff."
    elif name == "eligible component estimates":
        kind, unit = "float64[]", "multiplier"
    elif description is None:
        kind, unit = None, None
    else:
        kind = "float64"
        if (name.startswith(("lag_", "haar_detail_")) or name.endswith(("_log", "_log_shift"))
                or name in ("mean_8", "median_8", "std_8", "quantile_75", "session_mean_64", "session_median_64",
                            "same_clock_date_shift")):
            unit = "natural log of multiplier"
        elif name.endswith("_seconds"):
            unit = "seconds"
        elif name.startswith("local_") or name == "iso_week":
            unit = "Istanbul " + name.removeprefix("local_").replace("_", " ")
        elif "count" in name:
            unit = "observations"
        elif name.startswith(("hour_sin", "hour_cos", "weekday_", "weekly_")):
            unit = "dimensionless harmonic"
        elif "rate" in name:
            unit = "fraction"
        elif "entropy" in name:
            unit = "bits"
        elif name == "variance_8":
            unit = "multiplier squared"
        elif name.endswith("_8"):
            unit = "multiplier"
        else:
            unit = "see registered feature definition"
    return {"name": name, "position": order, "required": True, "type": kind, "unit": unit,
            "definition": description or "Original transformation unavailable in the registry.", "availability": availability}


def point_parameters(kind, existing):
    if kind in STATE:
        declared = [*STATE[kind], *REGULARIZATION.get(kind, ())]
    elif kind in REGULARIZATION or kind in ("bayes", "adaptive-bayes"):
        declared = [*AFFINE, *REGULARIZATION.get(kind, ())]
    else:
        return existing
    response = "log multiplier" if kind in ("exponential", "power", "ar", "calendar-polynomial", "adaptive-linear",
                                            "splines", "gaussian-process", "recent-fit") else "multiplier"
    units = {"intercept": response, "coefficients": f"{response} per input unit", "variables": "feature names",
             "response": "response scale", "alpha": "penalty weight", "epsilon": "standardized residual",
             "max_iter": "iterations", "quantile": "fraction", "n_knots": "knots", "degree": "polynomial degree",
             "knots": "input units", "names": "feature names", "kernel": "covariance specification",
             "centers": "input units", "weights": "normalized response weights", "target_log_mean": "log multiplier",
             "target_log_scale": "log multiplier", "shape": "log multiplier", "scale": "multiplier", "shift": "multiplier",
             "length_scale": "input distance", "noise_level": "covariance", "modulation_limit": "log multiplier"}
    result = [dict(row, unit=units[row["name"]], user_editable=False) for row in declared]
    if kind == "gaussian-process":
        from .adaptive_time import GAUSSIAN_PROCESS_MAX_ROWS

        result.append(fixed_setting("maximum_training_rows", GAUSSIAN_PROCESS_MAX_ROWS, "observations",
                                    "Maximum equally spaced centers selected for fixed-kernel fitting.", lower=1))
    if kind in ("bayes", "adaptive-bayes"):
        from sklearn.linear_model import BayesianRidge

        defaults = BayesianRidge(compute_score=True).get_params()
        result.extend((fixed_setting("max_iter", defaults["max_iter"], "iterations", "Evidence maximization budget.", lower=1),
                       fixed_setting("tol", defaults["tol"], "coefficient change", "Native stopping tolerance.", lower=0)))
    return result


def fixed_setting(name, value, unit, meaning, *, lower=None, upper=None, type_=None):
    return parameter(name, type_ or type(value).__name__, meaning, "Fixed for this definition version.",
                     default=value, unit=unit, lower=lower, upper=upper, user_editable=False)


def fitted_setting(name, type_, unit, domain, *, lower=None, upper=None):
    return parameter(name, type_, "Estimated from the frozen training partition.", domain,
                     unit=unit, lower=lower, upper=upper, user_editable=False)


def point_history_settings(method):
    from . import adaptive_time as time_fit, formula_library as library
    from .optimizer_evidence import conditional_arima_settings

    kind = method.kind
    minimum = 1
    if kind == "direct":
        return [fixed_setting("window", library.DIRECT_WINDOW, "observations", "Trailing same-session outcomes.", lower=1)], minimum
    if kind == "robust-rolling":
        operation, window, minimum, _ = method.settings
        settings = [fixed_setting("operation", operation, "algorithm", "Registered aggregation."),
                    fixed_setting("window", window, "observations", "Maximum window size.", lower=1),
                    fixed_setting("min_history", minimum, "observations", "Minimum finite history.", lower=1, upper=window)]
        if operation in ("trimmed", "winsorized"):
            settings.append(fixed_setting("tail_fraction", library.ROLLING_TRIM, "fraction", "Tail weight on each side.", lower=0, upper=.5))
        if operation in ("decay-geometric", "decay-median"):
            settings.append(fixed_setting("half_life", library.ROLLING_HALF_LIFE, "observations", "Observation-weight half-life.", lower=1))
        if operation == "blocks":
            settings.append(fixed_setting("blocks", library.ROLLING_BLOCKS, "blocks", "Number of consecutive blocks.", lower=1))
        if operation == "damped-trend":
            settings.extend((fixed_setting("level_window", library.TREND_WINDOW, "observations", "Trailing log level.", lower=1),
                             fixed_setting("slope_step", library.TREND_STEP, "observations", "Extrapolation step.", lower=0),
                             fixed_setting("slope_clip", library.TREND_CLIP, "log multiplier", "Absolute log adjustment limit.", lower=0)))
        return settings, minimum
    if kind == "arima":
        period = method.settings[-1]
        options = conditional_arima_settings(period, library.ARIMA_MAX_EVALUATIONS)
        lower, upper = options["bounds"]
        fitted = [fitted_setting(name, "float64", "dimensionless", "Bounded conditional innovation coefficient.",
                                 lower=lower, upper=upper)
                  for name in (("phi", "theta", "seasonal_phi") if period else ("phi", "theta"))]
        settings = [fixed_setting("order", list(method.settings), "lags", "Registered autoregressive and seasonal order.", type_="int[]"),
                    fixed_setting("max_nfev", options["max_nfev"], "evaluations", "Least-squares budget.", lower=1),
                    fixed_setting("maximum_training_windows", options["maximum_training_windows"], "windows", "Bounded fitting sample.", lower=24)]
        return [*fitted, *settings], max(12, period + 4)
    if kind in ("markov", "hmm"):
        settings = [fixed_setting("buckets", list(library.POINT_BUCKETS), "multiplier", "Ordered classification boundaries.", type_="float64[]"),
                    fitted_setting("transition", "float64[][]", "probability", "Nonnegative rows that sum to one.", lower=0, upper=1)]
        if kind == "markov":
            settings.extend((fixed_setting("min_bucket_observations", library.MARKOV_MINIMUM, "observations", "Minimum conditional sample.", lower=1),
                             fitted_setting("conditional_medians", "nullable float64[]", "multiplier", "Finite medians or unavailable buckets.", lower=1)))
        else:
            settings.extend((fixed_setting("filter_window", library.POINT_HMM_WINDOW, "observations", "Maximum replay history.", lower=1),
                             fixed_setting("min_training_pairs", library.POINT_HMM_MIN_PAIRS, "pairs", "Minimum consecutive training pairs.", lower=1),
                             fixed_setting("max_training_pairs", library.POINT_HMM_MAX_PAIRS, "pairs", "Maximum consecutive training pairs.", lower=1),
                             fitted_setting("starting", "float64[]", "probability", "Initial state simplex.", lower=0, upper=1),
                             fitted_setting("emission", "float64[][]", "probability", "State-conditional symbol rows.", lower=0, upper=1),
                             fitted_setting("bucket_medians", "nullable float64[]", "multiplier", "Finite medians or unavailable buckets.", lower=1)))
            settings.extend(typed_benchmark_settings(library.POINT_HMM_OPTIONS))
            symbol_count = next(row for row in settings if row["name"] == "n_features")
            symbol_count.update(lower=4, upper=4, domain="Fixed at four outcome buckets.")
        return settings, minimum
    if kind == "streak-median":
        return [fixed_setting("streak_window", library.STREAK_WINDOW, "observations", "Maximum trailing streak.", lower=1),
                fixed_setting("streak_threshold", library.STREAK_THRESHOLD, "multiplier", "Strict upper bound for streak membership.", lower=1),
                fixed_setting("prior_weight", library.STREAK_PRIOR_WEIGHT, "observations", "Median shrinkage weight.", lower=0),
                fitted_setting("shrinkage_prior", "float64", "multiplier", "Training median.", lower=1),
                fitted_setting("group_medians", "nullable float64[]", "multiplier", "Finite medians or unavailable buckets.", lower=1),
                fitted_setting("counts", "int[]", "observations", "Nonnegative bucket counts.", lower=0)], minimum
    if kind == "kalman":
        return [fitted_setting("prior", "float64", "multiplier", "Finite training median.", lower=1),
                fitted_setting("noise", "float64", "squared log multiplier", "Finite measurement variance.", lower=time_fit.LEVEL_NOISE_FLOOR),
                fixed_setting("process_ratio", time_fit.LEVEL_PROCESS_RATIO, "ratio", "Process-to-measurement variance ratio.", lower=0)], minimum
    if kind == "switching":
        return [fixed_setting("maxiter", time_fit.SWITCHING_MAX_ITERATIONS, "iterations", "BFGS iteration budget.", lower=1),
                fixed_setting("filter_window", time_fit.SWITCHING_WINDOW, "observations", "Trailing filter window.", lower=2),
                fixed_setting("min_training_rows", time_fit.SWITCHING_MIN_ROWS, "observations", "Minimum varying consecutive-history rows.", lower=1),
                fixed_setting("max_training_rows", time_fit.SWITCHING_MAX_ROWS, "observations", "Chronological training cap.", lower=1),
                fitted_setting("const[0], const[1]", "float64[]", "log multiplier", "Finite regime intercepts."),
                fitted_setting("x1[0], x1[1]", "float64[]", "dimensionless", "Finite lag slopes."),
                fitted_setting("sigma2[0], sigma2[1]", "float64[]", "squared log multiplier", "Positive regime variances.", lower=0),
                fitted_setting("transition", "float64[][]", "probability", "Nonnegative rows that sum to one.", lower=0, upper=1)], minimum
    return None, None


def quick_contract(key):
    from .formula_forecast import CLOCK_DAYS, CLOCK_MIN_DATES, CLOCK_WINDOWS, HISTORY, MINIMUM, RECENT

    settings = [fixed_setting("minimum_matches", MINIMUM, "observations", "Minimum eligible outcomes.", lower=1)]
    if key == "clock":
        settings.extend((fixed_setting("clock_days", CLOCK_DAYS, "Istanbul calendar days", "Maximum earlier-date lookback.", lower=1),
                         fixed_setting("minimum_dates", CLOCK_MIN_DATES, "dates", "Minimum distinct supporting dates.", lower=1),
                         fixed_setting("clock_windows", list(CLOCK_WINDOWS), "seconds", "Candidate radii in widening order.", type_="int[]")))
    else:
        settings.append(fixed_setting("history", HISTORY, "observations", "Maximum preceding round starts considered.", lower=1))
        if key in ("rolling", "geometric", "weighted"):
            settings.append(fixed_setting("recent", RECENT, "observations", "Most recent eligible outcomes used.", lower=1))
    return settings, MINIMUM


def point_observations(minimum, *, dated=False):
    from .formula_lab import MINIMUM_PARTITION, MINIMUM_ROUNDS

    return {"minimum_verified_rounds": MINIMUM_ROUNDS, "minimum_after_purging_per_partition": MINIMUM_PARTITION,
            "partitions": ["train", "validation", "calibration", "holdout"],
            "minimum_prior_outcomes_at_scoring": minimum,
            "ordering": "Non-overlapping rounds with verified receipt strictly before the scoring cutoff.",
            "outcome_domain": "Finite multiplier greater than or equal to 1.",
            "requires_earlier_istanbul_dates": dated}


def announcement_contract(name, features, availability):
    from .round_context import BOOSTING_SETTINGS, CALENDAR_FEATURES, ID_FEATURES, MIN_CONTEXT_ROUNDS, STAGE_WINDOW_US

    descriptions = (
        ("int", "Gregorian day ordinal", "Date of the verified local receipt in Europe/Istanbul."),
        ("int", "day of month", "Day of the month of the verified local Istanbul receipt."),
        ("float64", "dimensionless harmonic", "Sine of the Istanbul local second of day on a 24-hour cycle."),
        ("float64", "dimensionless harmonic", "Cosine of the Istanbul local second of day on a 24-hour cycle."),
        ("float64", "dimensionless harmonic", "Sine of the Istanbul weekday on a seven-day cycle starting Monday."),
        ("float64", "dimensionless harmonic", "Cosine of the Istanbul weekday on a seven-day cycle starting Monday."),
        ("int", "provider round number", "Numeric round identity in the verified pre-start receipt."),
        *(("int", "integer remainder", f"Provider round number modulo {base}.") for base in (10, 32, 100)),
    )
    specifications = dict(zip((*CALENDAR_FEATURES, *ID_FEATURES), descriptions, strict=True))
    inputs = []
    for position, coordinate in enumerate(features):
        kind, unit, definition = specifications[coordinate]
        inputs.append({"name": coordinate, "position": position, "required": True, "type": kind, "unit": unit,
                       "definition": definition, "availability": availability})
    if name == "Time, date and round ID regression":
        parameters = point_parameters("quantile", ())
        complexity = {"measure": "Median regression", "units": "Finite predictors per training and scoring row"}
    else:
        units = {"loss": "loss function", "quantile": "fraction", "max_iter": "trees", "max_leaf_nodes": "leaves",
                 "min_samples_leaf": "observations", "l2_regularization": "penalty weight", "early_stopping": "boolean",
                 "random_state": "seed"}
        parameters = [fixed_setting(key, value, units[key], f"Effective histogram boosting setting for {key}.")
                      for key, value in BOOSTING_SETTINGS.items()]
        parameters.extend((fitted_setting("intercept", "float64", "log multiplier", "Finite median starting value."),
                           fitted_setting("trees", "numeric tree[]", "tree nodes", "Ordered fitted trees and finite node values.")))
        complexity = {"measure": "Histogram gradient boosting", "units": "Trees traversed per scored row",
                      "fixed_sizes_or_budgets": {"trees": BOOSTING_SETTINGS["max_iter"],
                                                "maximum_leaves": BOOSTING_SETTINGS["max_leaf_nodes"]}}
    missing = "Exclude rows without an eligible frozen local announcement or complete registered coordinates."
    observations = {"minimum_verified_training_receipts": MIN_CONTEXT_ROUNDS, "minimum_verified_holdout_receipts": 2,
                    "maximum_announcement_lead_microseconds": STAGE_WINDOW_US,
                    "ordering": "The linked local receipt must strictly precede the same round's start.",
                    "outcome_domain": "Finite multiplier greater than or equal to 1."}
    return {"parameter_definitions": parameters, "input_definitions": inputs, "observation_requirements": observations,
            "complexity": complexity, "missing_policy": {"kind": "verified pre-start local receipt", "summary": missing},
            "missing": missing}


POINT_POLICIES = {
    "direct": ("prepared feature", "Score only rows where the registered trailing feature is finite.",
               "Trailing feature lookups", "One prepared feature per scored row"),
    "robust-rolling": ("finite trailing outcomes", "Exclude missing outcomes and require the registered minimum history.",
                       "Trailing window aggregations", "Eligible observations per scored window"),
    "arima": ("contiguous history", "Omit windows without enough preceding outcomes and reject a fit with fewer than 24 usable windows.",
              "Conditional innovations", "Training windows per objective evaluation and preceding positions per scored row"),
    "markov": ("last released outcome", "Require a prior bucket with enough training examples and at least two occupied training states.",
               "Bucket transitions and conditional medians", "Training pairs plus a bucket lookup per scored row"),
    "hmm": ("released outcome sequence", "Require eligible training pairs. Skip missing filter positions and omit outcomes without a bucket median.",
            "Hidden-state filtering", "Training pairs per iteration and prior observations per scored filter"),
    "streak-median": ("finite streak group", "Require the latest released outcome and a streak group observed during training.",
                      "Streak buckets", "Trailing streak positions inspected per row"),
    "kalman": ("latest released outcome", "Skip missing earlier filter values and require the latest released outcome.",
               "Local-level updates", "One state and variance update per eligible historical value"),
    "switching": ("available lagged pairs", "Require sufficient varying training pairs and a finite latest lag. Skip missing pairs in the scoring filter.",
                  "Two-regime likelihood and filtering", "Lagged pairs per likelihood evaluation and state updates per scored row"),
    "distribution": ("verified outcomes", "Fit only eligible verified multipliers. Scoring uses the fitted median without a row-specific feature.",
                     "Fixed-location lognormal fit", "Training outcomes reduced to fitted state and one constant per scored row"),
    "likelihood": ("verified outcomes", "Fit only eligible verified multipliers. Scoring uses the fitted median without a row-specific feature.",
                   "Fixed-location exponential fit", "Training outcomes reduced to fitted scale and one constant per scored row"),
}


def point_work_policy(method, parameters):
    defaults = {item["name"]: item["default"] for item in parameters if "default" in item}
    if method.kind in POINT_POLICIES:
        policy, missing, measure, units = POINT_POLICIES[method.kind]
        bound_names = ("window", "max_nfev", "maximum_training_windows", "filter_window", "n_iter", "max_training_pairs",
                       "streak_window", "maxiter", "max_training_rows")
        bounds = {key: defaults[key] for key in bound_names if key in defaults}
    else:
        policy = "training median imputation"
        missing = ("Fill missing features with frozen training medians and use zero for an all-missing training column. "
                   "Infinite features reject the fit. Targets are never imputed.")
        dimensions = len(method.features)
        if method.kind == "splines":
            measure, units = "Spline basis and Ridge", "Expanded spline basis columns per row"
            dimensions *= defaults["n_knots"] + defaults["degree"] - 2
        elif method.kind == "gaussian-process":
            measure, units = "Fixed-kernel covariance", "Training covariance entries and kernel evaluations per scored row"
        else:
            measure, units = "Fitted design and coefficient terms", "Transformed design columns per training and scoring row"
            dimensions += 2 if method.kind in ("polynomial", "calendar-polynomial") else 0
        bounds = {"design_columns": dimensions}
        if method.kind == "gaussian-process":
            bounds["centers"] = defaults["maximum_training_rows"]
    return {"kind": policy, "summary": missing}, {"measure": measure, "units": units, "fixed_sizes_or_budgets": bounds}


def benchmark_work(name, settings, canonical_features):
    if name in ("Random forest", "Extra trees", "CatBoost", "LightGBM", "XGBoost"):
        return {"measure": "Tree traversal", "units": "Tree paths per scored row",
                "tree_budget": settings.get("n_estimators", settings.get("iterations")),
                "maximum_depth": settings.get("max_depth", settings.get("depth"))}
    if "n_components" in settings:
        return {"measure": "Categorical hidden-state filtering", "units": "States and positions per filtered sequence",
                "states": settings["n_components"], "filter_window": settings["window"], "iteration_budget": settings["n_iter"]}
    if "epochs" in settings:
        return {"measure": "Sequence minibatches", "units": "Windows per batch and optimizer steps per epoch",
                "window": settings["window"], "epochs": settings["epochs"], "batch": settings["batch"],
                "hidden_width": settings["width"]}
    if "max_iter" in settings:
        columns = 1 if name == "Platt calibration" else ("available components" if "Stacked" in name else len(canonical_features))
        return {"measure": "Logistic objective and linear predictor", "units": "Prepared terms per row and solver iterations",
                "source_columns": columns, "iteration_budget": settings["max_iter"]}
    if name == "Isotonic calibration":
        return {"measure": "Ordered calibration mapping", "units": "Distinct fitted probability knots and one lookup per scored row"}
    if name in ("Simple average", "Weighted average"):
        return {"measure": "Probability aggregation", "units": "Retained component predictions per scored row"}
    return {"measure": "Threshold count or seeded reference", "units": "Training observations and one output per scored row"}


BENCHMARK_SETTINGS = {
    "C": ("float64", "Inverse regularization strength.", "Strictly positive.", "dimensionless", None, None),
    "max_iter": ("int", "Maximum solver iterations.", "Nonnegative integer.", "iterations", 0, None),
    "n_estimators": ("int", "Number of component trees.", "Positive integer.", "trees", 1, None),
    "iterations": ("int", "Boosting iteration budget.", "Positive integer.", "iterations", 1, None),
    "max_depth": ("int", "Requested maximum tree depth.", "Positive integer in the registered fit.", "levels", 1, None),
    "depth": ("int", "Requested CatBoost tree depth.", "Positive integer in the registered fit.", "levels", 1, None),
    "min_samples_leaf": ("int", "Minimum observations per leaf.", "Positive integer.", "observations", 1, None),
    "n_jobs": ("int", "Requested parallel jobs.", "Positive integer in the registered fit.", "jobs", 1, None),
    "thread_count": ("int", "Requested CatBoost thread count.", "Positive integer in the registered fit.", "threads", 1, None),
    "verbosity": ("int", "Provider logging setting.", "Registered provider integer.", "logging level", None, None),
    "verbose": ("bool", "Enable provider fit logs.", "False or true.", "boolean", None, None),
    "allow_writing_files": ("bool", "Allow CatBoost to write training files.", "False or true.", "boolean", None, None),
    "eval_metric": ("str", "Boosting evaluation metric.", "Registered provider metric name.", "metric", None, None),
    "n_components": ("int", "Number of hidden states.", "Positive integer.", "states", 1, None),
    "n_features": ("int", "Size of the observed threshold alphabet.", "Fixed at the binary alphabet size.", "symbols", 2, 2),
    "n_iter": ("int", "Maximum EM iterations.", "Positive integer.", "iterations", 1, None),
    "tol": ("float64", "EM log likelihood improvement tolerance.", "Nonnegative real.", "natural log likelihood", 0., None),
    "emissionprob_prior": ("float64", "Dirichlet emission pseudocount.", "Strictly positive.", "pseudocount", None, None),
    "transmat_prior": ("float64", "Dirichlet transition pseudocount.", "Strictly positive.", "pseudocount", None, None),
    "startprob_prior": ("float64", "Dirichlet initial-state pseudocount.", "Strictly positive.", "pseudocount", None, None),
    "implementation": ("str", "Forward and backward numerical implementation.", "Registered scaling implementation.", "algorithm", None, None),
    "window": ("int", "Length of the bounded input window.", "Positive integer.", "observations", 1, None),
    "max_gap_us": ("int", "Largest gap within a continuous sequence segment.", "Nonnegative integer.", "microseconds", 0, None),
    "epochs": ("int", "Training passes through the frozen partition.", "Positive integer.", "epochs", 1, None),
    "batch": ("int", "Maximum batch size.", "Positive integer.", "observations", 1, None),
    "width": ("int", "Hidden width used by the registered network.", "Positive integer.", "hidden channels", 1, None),
    "learning_rate": ("float64", "AdamW step size.", "Strictly positive here.", "dimensionless", None, None),
}


def typed_benchmark_settings(values):
    result = []
    for name, value in values.items():
        type_, meaning, domain, units, lower, upper = BENCHMARK_SETTINGS[name]
        exclusive = name in ("C", "learning_rate", "emissionprob_prior", "transmat_prior", "startprob_prior")
        result.append(parameter(name, type_, meaning, domain, default=value, unit=units,
                                lower=0. if exclusive else lower, upper=upper, lower_inclusive=not exclusive,
                                user_editable=False, source="native estimator"))
    return result


def benchmark_contract(name, canonical_features):
    from .research_models import (BASELINE, LOGISTIC_ITERATIONS, LOGISTIC_STRENGTH, MINIMUM_PARTITION, MINIMUM_ROUNDS,
                                  OPTIONAL_SETTINGS, RANDOM_REFERENCE, TREE_SETTINGS)
    from .sequence_models import HMM, HMM_OPTIONS, NEURAL_MODELS, SETTINGS

    parameters = [
        parameter("threshold", "float64", "Minimum multiplier counted as an event.", "Greater than 1 and at most 1,000.",
                  default=2., unit="multiplier", lower=1., upper=1000., lower_inclusive=False, user_editable=True),
        parameter("seed", "int", "Seed for registered randomness and fit diagnostics.", "Unsigned 31-bit integer.",
                  default=42, unit="seed", lower=0, upper=2**31 - 1, user_editable=True),
    ]
    numeric_inputs = name in ("Logistic regression", "Random forest", "Extra trees", *OPTIONAL_SETTINGS, *NEURAL_MODELS)
    settings = {}
    missing = "The full benchmark is unavailable if the purged partitions or training outcome classes are insufficient."
    policy = "verified training outcomes"
    if name in LOGISTIC_STRENGTH:
        settings = {"C": LOGISTIC_STRENGTH[name], "max_iter": LOGISTIC_ITERATIONS}
    elif name in ("Random forest", "Extra trees"):
        settings = TREE_SETTINGS
    elif name in OPTIONAL_SETTINGS:
        settings = OPTIONAL_SETTINGS[name]
    elif name == HMM:
        settings = {**HMM_OPTIONS, **{key: SETTINGS[key] for key in ("window", "max_gap_us")}}
    elif name in NEURAL_MODELS:
        settings = {key: value for key, value in SETTINGS.items() if not key.startswith("hmm_")}
    parameters.extend(typed_benchmark_settings(settings))

    if numeric_inputs:
        if name in NEURAL_MODELS:
            policy = "scaled zero replacement and sequence padding"
            missing += " Training-only scaling precedes zero replacement and missing indicators. Short windows are padded."
        else:
            policy = "zero imputation with fitted feature indicators"
            missing += " Missing features use zero replacement and indicators learned from the training partition."
        inputs = [dict(feature_contract(key, index, description, "Inputs are causal at the scoring round's start."),
                       type="float32", required=False, missing="Provided by the registered imputer when unavailable.")
                  for index, (key, description) in enumerate(canonical_features.items())]
    else:
        coordinate = "training multipliers"
        kind, units = "ordered outcome observations", "timestamped multiplier"
        description = "Observed training outcomes and timestamps establish the threshold event rate."
        if name == HMM:
            policy = "verified earlier binary outcomes"
            coordinate = "released threshold sequence"
            kind, units = "ordered binary observations", "threshold event in {0, 1}"
            description = "Verified earlier threshold outcomes in the same continuous session segment."
            missing += " Missing or unreleased outcomes are excluded from the forward filter."
        elif name not in (BASELINE, RANDOM_REFERENCE, "Empirical distribution"):
            policy = "available component probabilities"
            coordinate = "selected model probability" if "calibration" in name else "component probabilities"
            kind, units = "model probability vector", "probabilities in [0, 1]"
            description = "The selected model probability on the calibration partition." if "calibration" in name else (
                "Causal component model probabilities in the frozen component order.")
            missing += " The fitted components or selected probability must be available."
            if "calibration" in name:
                missing += " Calibration requires both outcome classes in the calibration partition."
            elif name == "Stacked logistic regression":
                missing += " Stacking requires both classes in the purged stacking partition."
        inputs = [{"name": coordinate, "position": 0, "type": kind, "unit": units, "required": True,
                   "definition": description, "availability": "Fit and calibration use only their chronological partitions."}]
    observations = {"minimum_verified_rounds": MINIMUM_ROUNDS, "minimum_after_purging_per_partition": MINIMUM_PARTITION,
                    "partitions": ["train", "validation", "calibration", "holdout"], "training_classes": 2,
                    "outcome_domain": "Finite multipliers greater than or equal to 1.",
                    "observation_fields": ["round identity", "session", "start", "crash", "verified availability", "multiplier"],
                    "ordering": "UTC start, crash and verified availability, before the exclusive development boundary."}
    return {"parameter_definitions": parameters, "input_definitions": inputs, "observation_requirements": observations,
            "complexity": benchmark_work(name, settings, canonical_features), "missing_policy": {"kind": policy, "summary": missing},
            "features": [row["name"] for row in inputs],
            "optional_inputs": [row["name"] for row in inputs if not row["required"]], "missing": missing}


def time_comparison_contract(name, features, canonical_features):
    from .time_validation import (BIN_PRIOR_STRENGTH, ENSEMBLE_ERROR_FLOOR, MINIMUM_CALIBRATION, MINIMUM_ROUNDS,
                                  MINIMUM_VALIDATION_OR_HOLDOUT, STACKING_SETTINGS)

    method = name.split(" · ", 1)[0]
    definitions = {feature: canonical_features[feature] for feature in features if feature in canonical_features}
    result = benchmark_contract(method, definitions)
    parameters = result["parameter_definitions"]
    if " · " in name:
        result["input_definitions"] = [dict(feature_contract(feature, position, definition,
                                                             "Built from causal rows at the scoring round's start."),
                                            type="float32", required=False, missing="Handled by the registered classifier pipeline.")
                                       for position, (feature, definition) in enumerate(definitions.items())]
        result["features"] = list(definitions)
        result["optional_inputs"] = list(definitions)
        if method == "Stacked ensemble":
            parameters.extend(typed_benchmark_settings(STACKING_SETTINGS))
            result["complexity"] = benchmark_work("Stacked logistic regression", STACKING_SETTINGS, definitions)
        elif method in ("Simple ensemble", "Weighted ensemble"):
            result["complexity"] = benchmark_work("Weighted average", {}, definitions)
        if method == "Weighted ensemble":
            parameters.extend((fixed_setting("minimum_component_brier_loss", ENSEMBLE_ERROR_FLOOR, "dimensionless",
                                             "Floor applied before inverting the fitted component Brier losses."),
                               fitted_setting("weights", "float64[]", "normalized weights", "Nonnegative weights summing to 1.")))
        policy = "registered causal feature preprocessing"
        missing = "Fit the original classifier pipelines on the purged training prefix. Ensembles use its later training rows."
    else:
        frequency = method == "Historical frequency"
        result["optional_inputs"] = []
        result["complexity"] = {"measure": "Training threshold counts", "units": "Verified observations and one lookup per scored row"}
        if not frequency:
            coordinate = features[0]
            result["input_definitions"].append(feature_contract(coordinate, 1, "Istanbul calendar bin at the round start.",
                                                               "Known at the round's start from the frozen timestamp."))
            parameters.extend((fixed_setting("prior_strength", BIN_PRIOR_STRENGTH, "pseudocounts", "Training baseline weight."),
                               fitted_setting("counts", "int map", "observations", "Nonnegative counts per Istanbul calendar bin."),
                               fitted_setting("hits", "int map", "threshold events", "Counts within the corresponding bin totals.")))
        result["features"] = [item["name"] for item in result["input_definitions"]]
        policy = "verified training outcomes"
        missing = "Use verified training outcomes. Empty calendar bins use the training baseline probability."
    result["observation_requirements"].update(minimum_verified_rounds=MINIMUM_ROUNDS,
                                              minimum_after_purging_per_partition={"validation": MINIMUM_VALIDATION_OR_HOLDOUT,
                                                  "holdout": MINIMUM_VALIDATION_OR_HOLDOUT, "calibration": MINIMUM_CALIBRATION},
                                              training_scope="Purged chronological training prefix and later ensemble-training rows.")
    result.update(missing=missing, missing_policy={"kind": policy, "summary": missing})
    return result
