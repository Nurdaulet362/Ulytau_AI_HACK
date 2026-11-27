# Silver crossover: candidate return, not verified identity

Two adjacent official MEVA r13 files show visually matching silver crossovers stopping behind the same white pickup. Conservative stationary intervals are **151–160 s** in the 15:00 file and **169–181 s** in the 15:05 file. The body shape, side windows, wheels and trim match, but there is no readable plate or unique mark and no continuous observed path between them. These are **two stops of visually matching vehicles**, not a strict same-vehicle ground-truth test.

See `g340-silver-return-candidate-review.json` and `silver-identity-pair.jpg`. This is AI-agent visual review without model inference or an independent human identity check. The long earlier stop at 93–105 s in the second file belongs to a different burgundy SUV.

## Source-file boundary

Both AVI containers report 9,006 frames at 30 fps and 300.2 seconds. Their filename starts differ by exactly 300 seconds. No exact decoded image matches were found among the last/first 30 frames; a nearly static background does not establish an overlap or a gap. The author’s cross-camera time table provides only ±30-frame synchronisation precision, not an exact adjacent-file join.

A full concatenation retaining all source frames would contain 18,012 frames, last 600.4 seconds, and have a source-file seam at 300.2 seconds. It must be labelled as a constructed media timeline with an uncertain source-clock join. Do not silently remove six frames. This reviewer has not concatenated or modified either input. Details and hashes: `boundary-review.json`.

Review timestamps use zero-based image index / 30. Raw PyAV PTS begins at 1/30 s in both files; this constant offset does not affect duration calculations.

## Attribution

MEVA by Kitware Inc. and IARPA, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Official dataset](https://mevadata.org/), [licence](https://mevadata.org/resources/MEVA-data-license.txt). Real cameras recorded actors in scripted and non-scripted scenarios. Review sheets select and crop original frames, enlarge by nearest-neighbour interpolation, and add source-time labels; no AI image enhancement.

KPF track IDs are not a verified cross-clip vehicle identity map. [MEVID](https://github.com/Kitware/MEVID) adds global identities for people, while the MEVA GPS metadata describes person loggers. Neither establishes this vehicle’s identity.

## Actual validation composite

The frozen plan is `validation/real-identity-20261127/plan-return-candidate.json`. It retains first-source zero-based frames **4049–9005** (4,957 frames), followed by second-source frames **0–5848** (5,849 frames). The result has **10,806 frames / 360.2 s**, with the explicit source seam at **165.233333 s**. The earlier boundary warning still applies; this is not an uninterrupted original.

The one-frame difference between the first requested trim time and zero-based image time follows the native first PTS of 1/30 s. The exact frame mapping is recorded in the plan and `boundary-review.json`; no frames were removed on a guessed overlap. This reviewer read the frozen plan but did not inspect model outputs.
