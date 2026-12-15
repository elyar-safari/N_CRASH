# N_CRASH Research Studio V4 engineering candidate

## Launch and build details

Use the separate **N_CRASH V4 Engineering Candidate (Unsigned)** desktop shortcut or open the executable under `dist-research-v4-stable-candidate-20261205/N_CRASH_RESEARCH_STUDIO_V4`. Keep its `_internal` folder alongside the executable. Windows applies the normal trust checks. The existing **N_CRASH Studio V3** shortcut remains available for production rollback.

Select **Build details** in the application header to view or copy the full build fingerprint and source revision.

## Offline discovery

Open **Formula Laboratory → Automatic Discovery**. The selected backend shows its availability, supported data sources and dependencies. Native and gplearn accept compatible immutable historical datasets or versioned synthetic fixtures. For PySR choose a synthetic fixture and configure its verified local Python, Julia, project, cached depot and package paths. Set the Research worker limit to at least 2,560 MiB in **System Health**. The PySR process tree has a separate 2,048 MiB Windows commit limit. Choose 120 search seconds for a cold initialization.

The result area shows the executing backend, search result and independent verification status. Use **Cancel discovery** to stop an active search. Retry from the same backend after reviewing the failure message and Diagnostics tab. Use **Run independent verification** once expressions are available. A reproduced expression is retrospective evidence. Candidate acceptance still requires held-out support.

## CPU and CUDA

In **Formula Laboratory → Benchmark**, choose Off, CPU or CUDA under **Sequence compute**. CUDA is optional for eligible neural models. The benchmark records the actual backend and any CPU fallback. Hidden Markov uses CPU. **System Health** shows the latest NVIDIA-wide telemetry timestamp and memory/utilization measurements when the driver supplies them. The saved GPU budget field is metadata. PyTorch allocator measurements are scoped to that process and device.

## Historical evidence

Open **Temporal Analysis → Historical Comparison** for Istanbul date and clock filters, archived sequences, heatmaps, individual rounds and exports. For clock comparisons, tolerance is inclusive and tied distances use the earlier UTC observation. **Data Intelligence → Betting Activity → Coverage and data quality** explains the qualifications required for the original raw n and Raw bid fields. The comparison cutoff remains exclusive, and separate sealed cohorts retain their existing boundaries.
