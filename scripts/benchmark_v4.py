"""Measure read-only database and synthetic calculation paths for the V4 audit."""

import argparse
from contextlib import closing
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter


def main():
    from n_crash import experiments
    from n_crash.datasets import DEVELOPMENT_END, create_dataset, load_dataset, microseconds, quality_report
    from n_crash.feature_store import verify
    from n_crash.storage import connect
    from n_crash.v4_health import create_backup, gpu_status
    from n_crash.v4_math import compute, synthetic

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.snapshot.is_file():
        parser.error("Choose a verified SQLite snapshot.")
    timings = {}

    def measure(label, work, repeats=5):
        result, samples = None, []
        for _ in range(repeats):
            start = perf_counter()
            result = work()
            samples.append((perf_counter() - start) * 1000)
        timings[label] = {"median_ms": median(samples), "samples_ms": samples}
        return result

    with TemporaryDirectory(dir=args.output.parent) as directory, closing(connect(args.snapshot, read_only=True)) as db:
        storage = Path(directory) / "research.sqlite3"
        select = """SELECT first_seen,session_id,round_id FROM rounds
                    WHERE first_seen<? ORDER BY first_seen,session_id,round_id"""
        page = measure("historical offset page", lambda: [tuple(row) for row in
                       db.execute(select + " LIMIT 200 OFFSET 15000", (DEVELOPMENT_END,))])
        anchor = db.execute(select + " LIMIT 1 OFFSET 14999", (DEVELOPMENT_END,)).fetchone()
        seek = """SELECT first_seen,session_id,round_id FROM rounds
                  WHERE first_seen<? AND (first_seen,session_id,round_id)>(?,?,?)
                  ORDER BY first_seen,session_id,round_id LIMIT 200"""
        page_seek = measure("historical indexed cursor page", lambda: [tuple(row) for row in
                            db.execute(seek, (DEVELOPMENT_END, *anchor))])
        assert page and page == page_seek
        plans = [tuple(row)[3] for row in db.execute("EXPLAIN QUERY PLAN " + seek, (DEVELOPMENT_END, *anchor))]
        quality = measure("quality report", lambda: quality_report(args.snapshot), 3)
        manifest = measure("freeze dataset", lambda: create_dataset(args.snapshot, storage), 3)
        measure("reconstruct immutable dataset", lambda: load_dataset(storage, manifest["id"]), 3)
        profile = db.execute("SELECT profile FROM feature_materializations LIMIT 1").fetchone()
        feature_count = db.execute("SELECT count(*) FROM candidate_features").fetchone()[0]
        feature = None
        if profile:
            feature = measure("independently verify feature materialization", lambda: verify(args.snapshot, profile[0]), 1)
        values = synthetic("iid", 41, 16384)
        measure("spectral CPU", lambda: compute("spectral", values))
        job = experiments.create(storage, "Local benchmark", "simulation",
                                 config=experiments.Configuration(seed=777, draws=80))
        experiments.request(storage, job, "queued")
        measure("persistent experiment", lambda: experiments.run_one(storage), 1)
        saved = measure("online capture and research backup",
                        lambda: create_backup(Path(directory) / "backup", args.snapshot, storage), 1)
    gpu = gpu_status()
    comparison = None
    try:
        from n_crash.sequence_models import enable_optional_runtime

        enable_optional_runtime()
        import numpy as np
        import torch

        if torch.cuda.is_available():
            aligned = np.log(values)
            expected = measure("CPU NumPy FFT (16384 Float64 values)", lambda: np.fft.rfft(aligned), 15)

            def fft():
                tensor = torch.from_numpy(aligned).to("cuda")
                result = torch.fft.rfft(tensor).cpu().numpy()
                torch.cuda.synchronize()
                return result

            fft()
            result = measure("GPU FFT with transfers (16384 Float64 values)", fft, 15)
            cpu = timings["CPU NumPy FFT (16384 Float64 values)"]["median_ms"]
            device = timings["GPU FFT with transfers (16384 Float64 values)"]["median_ms"]
            comparison = {"torch": torch.__version__, "cuda_runtime": torch.version.cuda,
                          "max_absolute_error": float(np.max(np.abs(expected - result))),
                          "cpu_ms": cpu, "gpu_ms": device, "gpu_speedup": cpu / device}
    except (ImportError, RuntimeError, OSError, AttributeError):
        pass
    output = {"timings": timings, "pagination": {"matched_rows": len(page), "index_plan": plans},
              "dataset": {"count": manifest["count"], "fingerprint": manifest["fingerprint"],
                          "cutoff_us": microseconds(manifest["research_cutoff"])},
              "quality": {"classes": quality["quality"], "features": quality["features"]},
              "feature_count": feature_count, "feature_verification": feature, "gpu": gpu, "fft": comparison,
              "backup": {kind: {"bytes": row["bytes"], "schema": row["schema"], "integrity": row["integrity"]}
                         for kind, row in saved["databases"].items()}}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(output, stream, indent=2)


if __name__ == "__main__":
    main()
