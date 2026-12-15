# Automatic Formula Discovery

Open **Formula Laboratory** and select **Automatic Discovery**. You can also use **Configure discovery** in Formula Registry. **Formula Research** still opens the historical research and predefined formula controls.

1. Select a versioned synthetic fixture or use **V4 Data Intelligence** to freeze a historical dataset. Open **Automatic Discovery**, choose **Historical dataset**, and select the immutable dataset. Choose prior multipliers, Istanbul calendar, round metadata, or a combination.
2. Choose Native, gplearn, or PySR. Open **Diagnostics** to read the backend version and availability. PySR requires an existing local source installation of both PySR and Julia. The frozen Windows application reports it as unavailable. Native is supplied in the application. gplearn runs a local bounded child process.
3. Set the expression evaluation budget, search seconds, seed, and absolute tolerance. The candidate budget limits evaluated structures. gplearn and PySR also report their own search settings where available.
4. Select **Start discovery**. The worker records initialization, immutable data checks, search counts, evaluation, and saving. **Cancel discovery** requests cancellation. **No supported relationship found** is a complete research result.
5. Choose a candidate to inspect the expression, coefficients, input definitions, training and evaluation identities, and warnings. **Estimated and actual** shows matched holdout outcomes, absolute and relative error, and guard flags. Historical dates display in Europe/Istanbul. The export preserves original UTC microsecond coordinates.
6. Select **Run independent verification** to replay the saved expression against the same frozen holdout using independent scalar arithmetic. A replay verifies the calculations and input identity. Scientific validation of future performance requires separate evidence.
7. Use **Save research candidate** after the selected formula passes both the held-out screen and independent replay. Reopen it under **Research candidate** or find the **Discovered research candidate** family in **Formula Builder → Browse registry**. Select **Open discovery candidate evidence** to return to that exact run.
8. Select **Export discovery report** and choose a new JSON filename. It includes the immutable result checksum, backend settings, prepared input fingerprints, estimates, tolerance coverage, diagnostics, and the saved verification receipt.

The search uses chronological training and validation partitions. The locked holdout is consulted only after choosing which expressions to score. Preregistered prospective cohorts remain sealed. Raw betting receipts are excluded when their units, completeness, timely release, or round linkage cannot be independently established.

For descriptive time comparisons, open **Temporal Analysis → Historical Comparison**. Find matching rounds, then use **Calendar heatmap** to aggregate the matches or drill into individual observations. **Export heatmap summary** saves all populated cells and **Export selected calendar cell** saves the observations underlying a single cell.
