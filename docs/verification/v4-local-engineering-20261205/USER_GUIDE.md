# N_CRASH Research Studio V4 local engineering candidate

## Launch and rollback

Open `dist-research-v4-local-engineering-20261205-final/N_CRASH_RESEARCH_STUDIO_V4/N_CRASH_RESEARCH_STUDIO_V4.exe` from the project directory. Keep the neighboring `_internal` directory with the executable. This is an unsigned engineering candidate while an authorized signing certificate is unavailable. Use the existing N_CRASH Studio V3 desktop shortcut for production rollback.

## Run PySR on a synthetic fixture

1. Open **System Health** and save a custom worker RAM budget of at least **2,560 MiB** when this much memory is available. The isolated PySR process tree has a **2,048 MiB** Windows commit cap and runs with one Julia and numerical-library thread.
2. Open **Research Lab**, then **Automatic Discovery**. Choose **Synthetic formula fixture** and **PySR**.
3. Select **Configure PySR source runtime**. Review the local Python executable, Julia executable, project, cached depot and package directories. Save only runtimes you intend to authorize. A detected installation pre-fills the fields. The profile is stored locally under `data/research-v4` and can be updated from the same dialog.
4. Choose **120** search seconds for a cold startup. Start with **Linear**, then repeat with **Independent random negative control**. **Cancel discovery** stops an active search and releases the experiment lease.
5. Inspect **Diagnostics** for dependency, startup and solver evidence. **Run independent verification** compares the frozen holdout against independent scalar and high-precision SymPy reconstruction. Save or export the evidence from the same workspace.

The worker expects PySR 1.5.9, Julia 1.10.14, JuliaCall 0.9.37 and JuliaPkg 0.1.28. It uses Julia and JuliaPkg offline mode with cached packages and a disposable writable depot overlay. The offline receipt describes those runtime checks. An unavailable runtime, timed-out search and a completed search without supported relationships have distinct results. PySR returns an equation table and the current integration records an unreported backend stopping condition.

## Historical research

Use **Data Intelligence** to create an immutable development dataset before opening Formula Laboratory, Historical Comparison, Formula Comparison or an Experiment Manager job. Historical input eligibility follows the existing exclusive development cutoff and sealed evaluation cohorts. A registered, fitted or independently reproduced expression is still a retrospective research candidate. Betting inputs remain unavailable until the source fields, units, timing and round joins are independently established.
