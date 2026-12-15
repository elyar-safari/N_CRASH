# N_CRASH V4 closeout guide

## Formula Registry

Open **Formula Builder → Browse registry** and select a formula. The availability line explains whether it has a typed historical evaluator, belongs to an archived or compatibility calculation, drives the observation display, needs an optional package, or requires external evidence. The definition pane records the same classification alongside inputs and parameters. Scientific verification appears with saved evidence for the selected calculation.

Use **Historical evaluation** with an immutable development dataset and the formula's stated inputs. **Open saved evaluation** reopens the archived result. Formula Comparison and Scientific Verification use the same result identities and locked holdout. The exclusive development cutoff applies, and a successful historical replay establishes how the result was produced.

## Experiment draft review and diagnostics

In Experiment Manager, enter a title, choose a method and cohort, and configure assumptions and settings. Enter an ISO-8601 timestamp with a UTC offset for a scheduled run. Leave the schedule empty to start when the worker is available. **Review draft** shows the selected cohort, the method's assumptions, and the scheduled Istanbul time. **Save reviewed draft** keeps a draft. **Queue reviewed experiment** submits the reviewed configuration to the existing worker.

In System Health, open **Health and recovery → Failure history**. The table shows a bounded recent sample of recorded collector, renderer, and worker failures and recoveries. Its codes and descriptions use safe messages. The measurements and raw samples tabs contain the current resource readings. In **Built-in Browser**, reload the page after a renderer interruption.

## Historical and betting observations

In Historical Comparison, enter individual dates as `YYYY-MM-DD` values separated by commas, or set a date range. Choose a timestamp type and use the Istanbul comparison clock and tolerance where applicable. Find the matching rounds before opening sequences, calendar cells, archived formula errors, or export. The display uses Istanbul time and the exported provenance includes UTC timestamps.

In **Data Intelligence → Betting Activity**, use **Coverage and data quality** to check the eight provider qualification requirements. **Receipt sample** shows raw fields, both receipt clocks, and candidate provider timestamps and round fields where available. Candidate fields describe stored evidence. Qualified stake statistics and model eligibility require independent provider evidence.

## Optional discovery and Windows candidate

Native and gplearn are available through Automatic Discovery on supported local installations. Use a frozen development cohort or the supplied synthetic control. A completed search can report that it found no supported relationship. PySR runs in an optional source environment with Python, Julia and a prepared Julia project. See the environment report in the closeout audit for the verified local setup.

Keep `_internal` beside the packaged executable. Use the exact path and SHA-256 in the closeout audit. The Authenticode and shortcut status are reported there.
