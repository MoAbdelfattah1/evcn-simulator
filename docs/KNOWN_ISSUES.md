# Known issues

This page lists documentation defects that were found after the engine versions were fixed by their stored SHA256 hashes. None of them changes a calculation or a reported result. The affected engine files stay unchanged, because `evcn verify`, the runtime reconstruction and the reproduction examples check every engine file against `evcn_release/resources/runtime_specs.json`.

## 1. Incomplete comment on the dispatch switch

In `evcn_release/resources/runtime_bases/shared_private/src/evcn/case_studies/power_case.py` and `evcn_release/resources/runtime_bases/individual_private/src/evcn/case_studies/power_case.py`, line 77 is empty and the comment on lines 78 and 79 starts in the middle of a sentence. The full comment, as in the engine that produced the saved runs and in the engine copy distributed with EVCAR, says that the switch `power.dispatch_basis` (default `total_load`) sizes the proportional generation dispatch either on the total load (`total_load`) or on the load still connected (`connected_load`), so that the slack bus does not absorb the dispatched output of a disconnected district. Lines 80 and 81 and the method `dispatch_total` implement the switch as described. [Model options](MODEL_OPTIONS.md) documents the setting.

## 2. Comment on bus removal and the AC operating point

Line 74 of the same two files states that removing the bus of a district "leaves D4-D6 on the 250 km lines L2/L7 with no AC operating point". The saved electrical replays of the six district study do not support this statement. All forty isolated area replays of the reported Simulator means (`remove_bus` with `total_load`, 672 half hour intervals each) solved the AC power flow in every interval, both for the scenario and for the baseline without electric vehicles. In the 62 outage intervals of each of the thirty D4 outage replays, the converged states lie outside normal operating limits: the lowest bus voltage is between 0.785 and 0.835 per unit, always at bus 6, and line L3 reaches between 199 and 202 percent loading. Removing bus 4 also takes lines L2 and L7 out of service, so the reference to these lines in the comment is unclear.

The six district chronological examples do not use bus removal: they set `disconnect_load` and `connected_load`. The Berlin examples set neither key and therefore run the code default `remove_bus`, which on the Berlin network takes the buses, loads, lines and transformers of the outage areas out of service.

## 3. Replay check files

The six district case dataset contains the forty replay files `district_steps.csv.gz` under `simulation_results/simulator/EVCN_RUNS/W20_POST_OUTAGE_DIAG_20261117_DEV44RULE/replay/W20/p1/` (`simulation_results/` holds the saved analysis inputs), which the simulator paper analysis reads. It does not contain the matching `gate.json` check records. The paper analysis does not need them. The results map route of [Reported Simulator mean](SIMULATOR_REPORTED_MEAN.md) needs a `gate.json` for every separately supplied replay, but that route also needs the full raw run directories, which neither dataset contains; a replay made with `evcn replay-grid --mode isolated-area` writes its own `gate.json`.
