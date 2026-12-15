"""Read saved experiments for Studio without fitting or modifying predictions."""

import logging

from ..formula_lab import with_comparison_observations
from ..forecast_records import read_forecast_records
from ..istanbul import istanbul
from ..point_tolerance import matched_replay
from ..research import ADAPTIVE_VERSION, verified_runs


def load_archive(path, on_issue=None):
    for source in read_forecast_records(path, on_issue=on_issue):
        if source["kind"] != "historical-experiment":
            continue
        raw = source["record"]
        try:
            record = with_comparison_observations(path, raw)
            record = dict(record, historical_training_provenance=source["provenance"]["training"])
            matched = matched_replay(record)
            if matched[0]:
                for index in matched[0]:
                    istanbul(record["holdout_observations"][index]["started"])
                return record, matched
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            logging.getLogger(__name__).warning("Skipped a research archive with invalid replay structure")
            if on_issue:
                on_issue()
    return None, ((), {})


def load_regime_archive(path):
    for record in verified_runs(path, (ADAPTIVE_VERSION,)):
        if isinstance(record.get("adaptive_diagnostics"), dict) and record["adaptive_diagnostics"].get("regimes"):
            return {"adaptive_diagnostics": {"regimes": record["adaptive_diagnostics"]["regimes"]}}
    return None
