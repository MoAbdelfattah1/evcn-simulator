# Recording and measurement

The chronological examples with shared private charging sites run the original, unchanged travel, charging and electrical code. When the run finishes, the command automatically creates `derived_results/`, a folder of records derived from the run outputs, inside the run's results directory. The completion message and `execution_record.json` name this directory. No separate conversion is required.

The run's results directory keeps every original engine file. The derived directory contains the stranding and attempt records defined by the rules below, charging episodes, all driver service indicators and the utilisation series of served requests. Use `service_indicators.csv` for the Simulator figure definitions of connection reliability and waiting time. `episode_metrics.csv` is an additional summary of connected episodes. In the derived aggregate, the original engine service columns are labelled `r_conn_engine_raw` and `wt_h_engine_raw`; other engine variants remain diagnostic fields. The original run files keep their names and values unchanged. `RECORDING_MANIFEST.json` lists the rules, source hashes and unchanged movement, charging, energy and electrical files. The software release version and the source hash of the engine that produced the run are stored separately.

## Observation rules

- A critical trip end observation is the first qualifying movement ending below the configured critical state of charge for each vehicle and plan day. The supplied cases use 5%. The record gives the trip end time, destination and battery state. An activity trip qualifies; a return to the plan start qualifies only if it began at or above the critical floor. A movement cut short by the simulation horizon does not qualify. Original idle observations are kept. A critical observation is not itself a command to stop the vehicle. Analyses of depleted vehicles apply their separate battery threshold to these records.
- The attempt records exclude `no_reachable_charger`: this describes the absence of a reachable station, rather than an attempt at one. Other station attempts and private supply loss attempts keep their existing meanings.
- Charging episodes use the supplied historical episode builder. Repeated failures during the same parking stay are linked using the next planned activity departure; a supply loss refusal without an available service window closes immediately. Immediate connection, queueing, renewed station search and unserved episodes remain distinguishable. The additional episode mean covers connected episodes; the main driver service output also applies the specified charging event and stranded vehicle observations described below.
- The utilisation factor used here counts public charging sessions listed in `charging_events.csv`. The request bin is the vehicle's station arrival time. Requested service duration is the smaller of energy need divided by requested grid power and charging efficiency, and the available charging window before queueing. The latter equals the available window stored by the engine plus queue waiting. Within each station and time bin, the service rate is the reciprocal of the mean positive requested duration; a bin without positive durations uses earlier positive durations at that station, or a one hour initial fallback. Area utilisation is total arrival rate divided by the sum of installed points multiplied by their station service rates. The original value over all requests remains in `uf_recorded_all_requests`.

The default policy is `station-attempts`. `--recording-policy raw` runs the same physical model and keeps the original output convention. Earlier daily activity reproduction examples keep their original records and measurement routines; this policy does not replace them.

To derive the same records from an existing finished run, without changing it:

```text
evcn record-results --run-directory RUN_RESULTS --station-table DISTRICT_STATIONS.csv --output NEW_DERIVED_DIRECTORY
```

## Driver service indicators

The main output `service_indicators.csv` applies the original calculation of the simulator paper figures. Connection reliability divides first attempt immediate successes by charging episodes starting in the step plus depleted vehicles observed during towing. A step without a request has no reliability value. Waiting combines queue and rerouting time from charging events, including zero wait home and workplace events, with the preceding unsuccessful search chain and towing of depleted vehicles. An observation counts in a half hour step when it waits or finishes waiting in that step; the value is waiting accumulated by the step end. A step with no waiting observations has a mean of zero. Sums and observation counts are supplied alongside each ratio so areas can be pooled before division.

Waiting outputs are in **minutes**; reliability is a fraction. The depletion filter is state of charge at or below 0.5%, excluding home/work power loss reasons. Towing analysis uses a uniform 15–60 minute delay from `default_rng([20261028, agent_id, day])`. This fixed analysis key is separate from the simulation's random seed. The calculation reads finished records and does not alter the simulated vehicle trajectory or actual charging sessions.

Automatic output covers the whole run on clock aligned half hours and includes a `production` flag derived from the warm up setting. Positive `unit_id` values identify areas; unit 0 pools network sums before division. `SERVICE_INDICATOR_DEFINITION.json` identifies the grid, units and source calculation. The CSV time columns label interval starts; the additional interval end columns supply the paper/dashboard plotting labels. For the curve of the most affected district with power in the six district case, use the individual area changes for 1, 2, 3, 5 and 6; unit 0 is a separate network pool.

For the original paper's onset aligned comparison, use:

```text
evcn measure-service --normal-run NORMAL_RESULTS --outage-run OUTAGE_RESULTS --grid paper --output NEW_COMPARISON
```

Both runs use the outage configuration's onset, including for the normal reference with no outage. The original reporting steps start at -12 h and end before 96 h relative to onset. The command writes normal/outage service tables and `matched_service_changes.csv`, with change defined as outage minus the matched normal. `SERVICE_COMPARISON.json` records the origin, window, source hashes and common seed. A single comparison is not a ten replication mean. The supplied Table 3 outcome window selects interval starts from onset up to, but excluding, the outage duration plus 48 hours; the comparison metadata states that window separately from the wider plotting grid.

By default, the command reads the derived records from `derived_results/` inside each run; `--normal-records` and `--outage-records` can point to derived records prepared separately. `--grid clock` instead uses common clock aligned steps. Pooled groups are named explicitly, for example the surrounding planning areas of the Berlin paper:

```text
--group surrounding=1,3,4,17,19,39,41,43,45,46,47,49,50
```

The grouping adds the numerator and observation counts before forming reliability and waiting means. The six district figure's receiving districts are 1, 2, 3, 5 and 6; per area outputs keep their separate values for the later worst district and replication summaries.

## Charging decisions in the supplied cases

The supplied chronological case configurations use deterministic private charging decisions: access, parking time, state of charge and safety requirements govern home and workplace charging. Public charging beyond the safety requirement remains probabilistic. The supplied configurations calculate its willingness from three inputs with the supplied interpolated probability table and endpoint bounds. A nonempty `fis_27rule_override` instead activates the original Mamdani evaluator using the configured membership functions and rule table. The tabulated model is a numerical design choice, not an empirically calibrated behavioural model. Do not confuse the plots of the underlying rules and membership functions with the tabulated evaluator used in the supplied cases.

These choices affect the physical model dynamics and are set in the supplied configurations. The recording policy applied after the run does not change them.

## Electrical replay

The supplied electrical replay supports the six district case. It reads the stored interval loads of the finished run and uses a separate matching runtime; Berlin keeps the grid outputs saved from its runs. Replay does not rerun vehicle movement, charging sessions or response decisions.

```text
evcn replay-grid --run-directory RAW_RESULTS --runtime-directory PREPARED_RUNTIME --mode recorded --output NEW_REPLAY_DIRECTORY
evcn replay-grid --run-directory RAW_RESULTS --runtime-directory PREPARED_RUNTIME --mode isolated-area --output ANOTHER_NEW_REPLAY_DIRECTORY
```

`recorded` repeats the grid settings of the original run and reports differences against stored interval and CSV outputs. `isolated-area` removes the represented area's grid connection and incident components, uses total load dispatch, keeps relay and load shedding controls disabled, and suppresses emergency voltage collapse shedding. It is an additional electrical analysis of the same stored charging loads, not the unchanged raw grid trajectory or a new coupled fleet simulation. The replay check output records solver modes, topology and dispatch settings, differences, validity and the number of compared intervals. Original files remain unchanged.

## Reported mean reproduction

`reproduce --example simulator-routine-mean` uses these derived records and the full service calculation for ten seeds, each with a matched normal and routine outage run. It keeps the original UF baseline, the original statistic of the mean envelope and its peak, and the separate electrical replay rule. [Reported Simulator mean](SIMULATOR_REPORTED_MEAN.md) gives the configurations, windows and assertions.
