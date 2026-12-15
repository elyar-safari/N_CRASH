# V4.1 release dependency stabilization

The accepted Windows package uses CPython 3.11.18, scikit-learn 1.8.0, NumPy 2.2.6 and SciPy 1.15.3. Its executable SHA-256 is 3f092ed2a96378fc8b7b13a5d20c6cb14b370443ad84c97f6c3c55352153103e. This work adds a source verification launcher and isolated compatibility study. It leaves the packaged runtime and its archived probability tolerance of 1e-12 intact.

## Running source verification in isolation

Use the release interpreter and an explicitly provisioned package directory. Provision dependencies using the applicable requirements and the existing constraints in requirements-studio-lock.txt. The launcher fails before running the requested module if the three core installed distributions are missing, duplicated, outside the chosen directory or at a different version.

~~~powershell
$releasePython = '.\build\v4-closeout-20261202\verified-cpython-3510\python.exe'
$releasePackages = '.\build\stabilization\venv-isolated\Lib\site-packages'
& $releasePython -I -S -B .\scripts\run_v4_1_locked_verification.py --site-packages $releasePackages
& $releasePython -I -S -B .\scripts\run_v4_1_locked_verification.py --site-packages $releasePackages --module pytest -- -q tests/test_v4_benchmark_replay.py
~~~

The launcher requires Python's isolated flags, disables automatic site initialization and .pth startup, and explicitly selects the release package directory. It checks metadata before imports, then checks actual module versions and file origins. The diagnostic receipt includes both the interpreter version and the lock digest. Regression controls reject non-isolated invocation, a mismatched distribution, and an explicitly selected user-site directory when present. Poisoned Python path and user-site .pth controls exercise the isolated launch. A separate exact executable smoke check also passed with both poison controls in its ambient environment.

## Isolated archive compatibility

Both environments used the same NumPy 2.2.6 and SciPy 1.15.3. The alternate scikit-learn 1.9.1 distribution was copied into a disposable explicit overlay. Each verification child started with -I -S -B. The 420 synthetic rounds produced 76 chronological holdout probabilities per archived method. The original archive file hashes were checked after each replay.

| Fitted by | Reopened by | Logistic and stacked logistic | Platt and isotonic |
| --- | --- | --- | --- |
| 1.8.0 | 1.8.0 | Reproduced within the existing tolerance | Reproduced |
| 1.8.0 | 1.9.1 | Reproduced on this fixture | Reproduced |
| 1.9.1 | 1.9.1 | Rejected at the existing tolerance | Reproduced |
| 1.9.1 | 1.8.0 | Rejected at the existing tolerance | Reproduced |

The fit with scikit-learn 1.9.1 retains float32 coefficients for the float32 base design. The frozen replay promotes serialized coefficients to float64, and the dependent stack inherits the base probability difference. The earlier single-dependency control measured an 8.05e-8 difference with NumPy held fixed. Archive verification preserves its strict rejection. The one successful cross-version direction on this fixture does not establish a supported migration path.

[evidence/locked-dependencies.json](evidence/locked-dependencies.json) · [evidence/dependency-replay-matrix.json](evidence/dependency-replay-matrix.json)
