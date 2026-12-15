"""Initialize the spawned research process before importing numerical libraries."""

import os
import logging

from .diagnostics import calculation_failure


def run_worker(path, controls, stop, applied_limit):
    # Native pools can reserve memory at import time, before the Windows job can be configured.
    # Individual fits still receive the selected profile ceiling inside experiments.run_one.
    for setting in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS"):
        os.environ[setting] = "1"

    try:
        from .experiments import worker_loop

        worker_loop(path, controls, stop, applied_limit)
    except Exception as error:
        failure = calculation_failure(error)
        logging.getLogger(__name__).error("Research worker · %s · %s", failure.code, failure.detail)
        raise SystemExit(1) from None
