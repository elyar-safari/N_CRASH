"""Plots derived from verified saved experiment inputs and results."""

from collections import Counter
from datetime import timedelta
from io import BytesIO
import json

import numpy as np
from matplotlib.figure import Figure
from scipy.special import ndtri

from .experiments import Configuration, study_inputs
from .extreme_values import METHOD as EXTREME_VALUES
from .istanbul import istanbul
from .research_data import EPOCH
from .v4_diagnostics import uncertainty

SAVED_CHARTS = {
    "distribution": ("ecdf", "value", "probability", "Multiplier (×)", "Cumulative probability"),
    "bayesian": ("posterior_density", "p", "density", "Historical event rate", "Posterior density"),
    "spectral": ("round_index", "frequency", "hann_psd", "Cycles per observed round", "Power spectral density"),
}
HISTORY_POINTS = 512
CALENDAR_WEEKS = 13
HISTORICAL_SERIES = ("histogram", "ecdf", "quantile", "rolling")


def saved_series(calculation):
    if calculation["method"] == EXTREME_VALUES:
        rows = calculation["findings"]["hill_sensitivity"]
        return ([row["tail_percent"] for row in rows], [row["hill_shape"] for row in rows],
                "Top order statistics (% of observations)", "Hill tail shape")
    recipe = SAVED_CHARTS.get(calculation["method"])
    if recipe is None:
        return None
    group, x_key, y_key, x_label, y_label = recipe
    data = calculation["findings"][group]
    return data[x_key], data[y_key], x_label, y_label


def render_saved(calculation):
    series = saved_series(calculation)
    if series is None:
        return None
    x, y, x_label, y_label = series
    figure = Figure(figsize=(6.6, 3.1), layout="constrained")
    axes = figure.subplots()
    axes.plot(x, y, color="#145b91", linewidth=1.5)
    axes.set(xlabel=x_label, ylabel=y_label)
    axes.grid(alpha=.24)
    return png(figure)


def png(figure):
    with BytesIO() as stream:
        figure.savefig(stream, format="png", dpi=130)
        return stream.getvalue()


def lag_correlation(values):
    matrix = np.lib.stride_tricks.sliding_window_view(np.log1p(values - 1), 5)[:, ::-1]
    centered = matrix - matrix.mean(axis=0)
    product = centered.T @ centered
    scales = np.sqrt(product.diagonal())
    scales[np.ptp(matrix, axis=0) == 0] = 0
    denominator = np.outer(scales, scales)
    return np.clip(np.divide(product, denominator, out=np.full_like(product, np.nan),
                             where=denominator > 0), -1, 1)


def posterior_diagnostics(prior_row, seed, draws):
    a, b = prior_row["posterior"]
    mean = a / (a + b)
    variance = (a * b) / ((a + b)**2 * (a + b + 1))
    sample = np.random.default_rng(np.random.SeedSequence([seed, 413])).beta(a, b, draws)
    steps = np.arange(1, draws + 1)
    return steps, sample.cumsum() / steps, mean, np.sqrt(variance / steps)


def archived_inputs(path, archive):
    if archive["result"] is None:
        raise ValueError("Choose an experiment with an archived result.")
    row = archive["experiment"]
    config = Configuration(**json.loads(row["config"]))
    config.validate()
    info, values, timestamps = study_inputs(path, row, config)
    if archive["result"]["dataset"].get("fingerprint") != info.get("fingerprint"):
        raise ValueError("The recovered inputs differ from the saved dataset fingerprint.")
    if not len(values):
        raise ValueError("This experiment has no multiplier observations to plot.")
    return np.asarray(values, dtype=float), timestamps


def display_indices(count):
    return np.linspace(0, count - 1, min(count, HISTORY_POINTS), dtype=int)


def history_series(path, archive, kind, window=30):
    values, _ = archived_inputs(path, archive)
    if kind == "histogram":
        counts, edges = np.histogram(np.log(values), bins=32 if np.ptp(values) else 1)
        # Repeat each edge to draw a step histogram with exact bin counts.
        curves = [("Bin count", edges.repeat(2), np.r_[0, counts.repeat(2), 0])]
        return curves, "ln(multiplier)", "Observations", f"Histogram of all {len(values):,} archived observations."
    if kind == "ecdf":
        support, counts = np.unique(values, return_counts=True)
        indices = display_indices(len(support))
        cumulative = counts.cumsum()
        if len(indices) == len(support):
            x = np.log(support).repeat(2)
            y = np.column_stack((cumulative - counts, cumulative)).ravel() / len(values)
        else:
            x, y = np.log(support[indices]), cumulative[indices] / len(values)
        curves = [("Empirical fraction", x, y)]
        caption = f"Uses all {len(values):,} observations. Large cohorts join up to {HISTORY_POINTS} exact CDF values."
        findings = archive["result"]["calculation"]["findings"]
        for key, label in (("log_student_t_fit", "Log-Student-t quantiles"), ("log_gaussian_mixture", "Log-Gaussian mixture quantiles")):
            fit = findings.get(key, {})
            if fit.get("status") == "fitted":
                curves.append((label, np.log(fit["quantiles"]), fit["quantile_cdf"]))
        if len(curves) > 1:
            caption += " Each fitted line joins five archived quantile checkpoints."
        return curves, "ln(multiplier)", "Cumulative fraction", caption
    if kind == "quantile":
        ordered = np.sort(np.log(values))
        indices = display_indices(len(ordered))
        theoretical = ndtri((indices + .5) / len(ordered))
        lower, upper = np.quantile(ordered, [.25, .75])
        reference = (lower + upper) / 2 + theoretical * (upper - lower) / (ndtri(.75) - ndtri(.25))
        curves = [("Interquartile reference", theoretical[[0, -1]], reference[[0, -1]]),
                  ("Observed quantiles", theoretical, ordered[indices])]
        return curves, "Standard normal quantile", "Observed ln(multiplier)", (
            "Normal Q–Q plot of logged multipliers with an interquartile reference line.")
    if kind == "rolling":
        if not 2 <= window <= len(values):
            raise ValueError(f"Choose a rolling window from 2 to {len(values):,} observations.")
        windows = np.lib.stride_tricks.sliding_window_view(values, window)
        indices = display_indices(len(windows))
        bands = np.quantile(windows[indices], [.25, .5, .75], axis=1)
        curves = [(label, indices + window, band) for label, band in zip(("25th percentile", "Median", "75th percentile"),
                                                                        bands, strict=True)]
        return curves, "Trailing window end (archived observation)", "Multiplier", (
            f"Each of {len(indices):,} plotted positions uses exactly {window} trailing observations.")
    raise ValueError("Unknown historical series.")


def monday(day):
    return day - timedelta(days=day.weekday())


def calendar_pages(first, last):
    return (monday(last) - monday(first)).days // (7 * CALENDAR_WEEKS) + 1


def calendar_counts(timestamps, page):
    days = Counter(istanbul(EPOCH + timedelta(microseconds=int(stamp))).date() for stamp in timestamps)
    first, last = min(days), max(days)
    last_monday = monday(last)
    pages = calendar_pages(first, last)
    if not 1 <= page <= pages:
        raise ValueError("Choose a calendar page within the archived observation dates.")
    start = max(monday(first), last_monday - timedelta(weeks=CALENDAR_WEEKS * page - 1))
    end = last_monday - timedelta(weeks=CALENDAR_WEEKS * (page - 1))
    weeks = [start + timedelta(weeks=index) for index in range((end - start).days // 7 + 1)]
    matrix = np.full((7, len(weeks)), np.nan)
    for index, week in enumerate(weeks):
        for weekday in range(7):
            day = week + timedelta(days=weekday)
            if first <= day <= last:
                matrix[weekday, index] = days[day]
    return weeks, matrix, pages


def render_diagnostic(path, archive, kind, page=1):
    result = archive["result"]
    if result is None:
        raise ValueError("Choose an experiment with an archived result.")
    calculation = result["calculation"]
    row = archive["experiment"]
    figure = Figure(figsize=(7.1, 3.9), layout="constrained")
    axes = figure.subplots()
    if kind == "mean-excess":
        diagnostics = calculation["findings"].get("return_diagnostics") if calculation["method"] == EXTREME_VALUES else None
        if diagnostics is None:
            raise ValueError("Open an extreme-value result that includes mean-excess diagnostics.")
        for key, label in (("empirical_mean_excess", "Observed"), ("fitted_mean_excess", "Fitted GPD")):
            points = [(row["threshold"], row[key]) for row in diagnostics["mean_excess"] if row[key] is not None]
            if points:
                axes.plot(*zip(*points), marker="o", label=label)
        if axes.lines:
            axes.legend()
        axes.set(xlabel="Threshold (×)", ylabel="Mean excess (×)")
        caption = "Mean amount above each threshold among strictly higher observed multipliers."
    elif kind in ("uncertainty", "hierarchical-uncertainty"):
        entries = uncertainty(calculation, hierarchical=kind == "hierarchical-uncertainty")
        if not entries:
            if kind == "hierarchical-uncertainty":
                raise ValueError("Open a Bayesian multiplier-band result with a saved concentration hierarchy.")
            raise ValueError("This saved method has no interval estimates.")
        for index, entry in enumerate(entries, 1):
            axes.hlines(index, *entry["interval"], color="#145b91", linewidth=2)
            axes.scatter(entry["estimate"], index, color="#145b91")
        labels = [f"Prior {entry['prior']}" if "prior" in entry else entry["metric"].replace("_", " ")
                  for entry in entries]
        axes.set(yticks=range(1, len(entries) + 1), yticklabels=labels, xlabel="Archived estimate and interval")
        caption = entries[0]["meaning"] + ". Values come from the immutable result."
    elif kind == "spectrum":
        if calculation["method"] != "spectral":
            raise ValueError("Window comparison requires an archived spectral experiment.")
        series = calculation["findings"]["round_index"]
        axes.plot(series["frequency"], series["hann_psd"], label="Hann")
        axes.plot(series["frequency"], series["rectangular_psd"], label="Rectangular", alpha=.75)
        axes.set(xlabel="Cycles per observed round", ylabel="Power spectral density")
        axes.legend(fontsize=8)
        caption = "Compare stored spectral windows for leakage. Irregular sampling can affect interpretation."
    elif kind == "posterior":
        if calculation["method"] != "bayesian":
            raise ValueError("Posterior diagnostics are available for Bayesian results.")
        config = Configuration(**json.loads(row["config"]))
        config.validate()
        steps, running, mean, error = posterior_diagnostics(
            calculation["findings"]["priors"][0], config.seed, config.draws)
        axes.plot(steps, running, label="Running mean")
        axes.axhline(mean, color="#1a7551", label="Exact posterior mean")
        axes.plot(steps, mean - error * 1.96, "--", color="#486581", linewidth=.8)
        axes.plot(steps, mean + error * 1.96, "--", color="#486581", linewidth=.8,
                  label="Approximate ±1.96 Monte Carlo SE")
        axes.legend(fontsize=8)
        axes.set(xlabel="Independent posterior draws", ylabel="Estimated mean")
        caption = "Independent beta samples with an analytical reference. Bands describe Monte Carlo error."
    else:
        values, timestamps = archived_inputs(path, archive)
        if kind == "violin":
            groups = np.array_split(np.log(values), 2)
            for index, group in enumerate(groups, 1):
                if len(group) >= 2 and np.ptp(group):
                    axes.violinplot([group], positions=[index], showmedians=True, points=80)
                elif len(group):
                    axes.scatter([index], [group[0]], color="#145b91", zorder=3)
            axes.set(xticks=(1, 2), xticklabels=("First half", "Second half"), ylabel="ln(multiplier)", xlim=(.5, 2.5))
            caption = "Chronological halves of the archived inputs. Constant groups appear as points."
        elif kind == "correlation":
            if len(values) < 6:
                raise ValueError("Lag correlation needs at least six observations.")
            matrix = lag_correlation(values)
            image = axes.imshow(matrix, vmin=-1, vmax=1, cmap="coolwarm")
            ticks = range(matrix.shape[0])
            labels = ["Current", *(f"Lag {lag}" for lag in range(1, len(ticks)))]
            axes.set(xticks=ticks, yticks=ticks, xticklabels=labels, yticklabels=labels)
            for i, j in np.ndindex(matrix.shape):
                score = matrix[i, j]
                axes.text(j, i, f"{score:.2f}" if np.isfinite(score) else "NA", ha="center", va="center",
                          color="white" if abs(score) > .72 else "#111827")
            figure.colorbar(image, ax=axes, label="Pearson r")
            caption = f"Pearson correlation of logged multipliers over {len(values) - 4:,} aligned round windows."
        elif kind == "box":
            groups = [group for group in np.array_split(np.log(values), 2) if len(group)]
            axes.boxplot(groups, showfliers=False)
            axes.set(xticks=range(1, len(groups) + 1), xticklabels=("First half", "Second half")[:len(groups)],
                     ylabel="ln(multiplier)")
            caption = "Chronological halves. Boxes show the middle 50%. Whiskers use 1.5 IQR. Outlier points are hidden."
        elif kind == "calendar":
            if not timestamps:
                raise ValueError("A calendar heatmap requires a dated historical dataset.")
            weeks, counts, pages = calendar_counts(timestamps, page)
            image = axes.imshow(counts, aspect="auto", cmap="Blues", vmin=0)
            years = str(weeks[0].year) if weeks[0].year == weeks[-1].year else f"{weeks[0].year}–{weeks[-1].year}"
            axes.set(xticks=range(len(weeks)), xticklabels=[date.strftime("%d %b") for date in weeks],
                     yticks=range(7), yticklabels=("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
                     title=f"Week beginning (Istanbul) · {years}")
            axes.tick_params(axis="x", labelrotation=45, labelsize=8)
            figure.colorbar(image, ax=axes, label="Archived observations")
            caption = (f"Calendar page {page} of {pages} · {int(np.nansum(counts)):,} observations. "
                       "Zero denotes no archived observation on a day within the cohort's date range.")
        else:
            raise ValueError("Unknown diagnostic plot.")
    return png(figure), caption
