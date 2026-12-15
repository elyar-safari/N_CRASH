import sys
from pathlib import Path

if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    if sys.argv[1:2] == ["--research-mcp"]:
        if len(sys.argv) != 4:
            raise SystemExit(2)
        from n_crash.research_mcp import main

        try:
            main(*sys.argv[2:])
        except (OSError, ValueError, KeyError, TypeError):
            if sys.stderr is not None:
                sys.stderr.write("The approved research tool server could not open its verified inputs.\n")
            raise SystemExit(2) from None
    elif sys.argv[1:2] == ["--benchmark-studio-v4"]:
        from n_crash.studio.v4_stress import main

        main(sys.argv[2:])
    elif sys.argv[1:2] == ["--smoke-test-tls"] and len(sys.argv) == 4:
        from n_crash.studio.v4_tls_acceptance import audit

        audit(Path(sys.argv[2]), Path(sys.argv[3]))
    elif sys.argv[1:2] == ["--gplearn-worker"] and len(sys.argv) == 5:
        from n_crash.formula_search import adapter_worker

        source, target, seed = sys.argv[2:]
        adapter_worker("gplearn", Path(source), Path(target), int(seed), 15)
    elif sys.argv[1:] == ["--smoke-test-math"]:
        from tempfile import TemporaryDirectory

        import numpy as np

        from n_crash.formula_expression import compare_expressions, evaluate, parse
        from n_crash.formula_library import fitted_expression
        from n_crash.model_provenance import state_digest
        from n_crash.research import FORMULA_VERSION, read_run, save_run
        from n_crash.storage import initialize

        coordinates = np.linspace(-1, 1, 80)[:, None]
        columns = ("x",)
        tree = parse("x*x", columns)
        identity = compare_expressions(parse("x+x", columns), parse("2*x", columns), coordinates, columns)
        expected = 2.0 + .5 * coordinates[:, 0]**2
        fit = fitted_expression(tree, coordinates, expected, columns)
        prediction, guarded = fit.predict(coordinates, None)
        _, protected = evaluate(parse("x/0", columns), coordinates, columns)
        with TemporaryDirectory(prefix="ncrash-fit-smoke-") as directory:
            fixture = Path(directory) / "fit.sqlite3"
            initialize(fixture)
            fingerprint = state_digest(np.column_stack((coordinates, expected)).tolist())
            recorded = save_run(fixture, {
                "dataset": {"sha256": fingerprint, "cutoff": "2026-01-01T00:00:00+00:00"},
                "fitted_inputs": {"training_sha256": fingerprint}, "feature_definitions": {"x": "Synthetic coordinate"},
                "fitted_models": {"quadratic": fit.parameters}, "preprocessing": {"imputation": "None"},
            }, {"formula": "x*x"}, FORMULA_VERSION)
            saved = read_run(fixture, recorded["id"])
            model = saved["fitted_models"]["quadratic"]
            reconstructed = model["intercept"] + model["slope"] * coordinates[:, 0] ** 2
            software = saved["fit_provenance"]["software"]
            packages = saved["fit_provenance"]["runtime"]["packages"]
            provenance = (saved["fit_provenance"]["fitted_inputs"]["training_sha256"] == fingerprint
                          and software["source_sha256"]
                          and {"numpy", "scipy", "scikit-learn"} <= packages.keys()
                          and (not getattr(sys, "frozen", False) or software.get("build_sha256")))
        raise SystemExit(0 if identity["algebraic_polynomial_equality"] and not guarded.any() and provenance
                         and protected.all() and np.max(np.abs(prediction-expected)) < .05
                         and np.allclose(prediction, reconstructed, rtol=0, atol=1e-12) else 1)
    elif sys.argv[1:] == ["--smoke-test-gplearn"]:
        import numpy as np

        from n_crash.formula_lab import Configuration, Control
        from n_crash.formula_search import adapter_expressions

        values = np.random.default_rng(42).normal(size=(60, 2))
        configuration = Configuration(engine="gplearn", seconds=90)
        trees, detail = adapter_expressions(values, 2 * values[:, 0], configuration,
                                            Control(configuration.seconds), columns=("x", "z"))
        raise SystemExit(0 if trees and detail.startswith("gplearn →") else 1)
    elif sys.argv[1:2] == ["--smoke-test-parquet"] and len(sys.argv) == 3:
        from tempfile import TemporaryDirectory

        from pyarrow.parquet import read_table

        from n_crash.exporting import export

        with TemporaryDirectory(prefix="ncrash-parquet-") as directory:
            destination = Path(directory) / "fixture.parquet"
            export(Path(sys.argv[2]), destination, ("",) * 6)
            table = read_table(destination)
            raise SystemExit(0 if table.num_rows and "parsed" in table.column_names else 1)
    else:
        from n_crash.gui import main

        main()
