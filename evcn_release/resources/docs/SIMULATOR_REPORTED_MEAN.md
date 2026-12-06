# Reported Simulator mean

These examples reproduce the routine, mixed and precautionary response means of the earlier ten seed analysis for the six district case with 35,000 EVs and 1,600 charging points (228 stations). The combined comparison uses ten normal runs and ten matched 31 hour D4 outage runs for each response: forty distinct results in total. The relaxed variant with 1,991 charging points, used in an earlier normal operation assessment, is separate. The simulator paper now reports the means over 300 sets; `evcn monte-carlo outage` calculates them with the same rules ([Monte Carlo analysis](MONTE_CARLO_ANALYSIS.md)).

The seeds are 42, 100042, 200042, 300042, 400042, 500042, 600042, 700042, 800042 and 900042. They share the original seed 42 population input. Each run lasts 14 days with two warm up days. The source configurations and input hashes are fixed in the example manifest.

## Analyse existing results

### Quick check from saved measurements

This shorter route, with its own example name, calculates the same statistics of the forty runs from checked saved service sums, the needed columns of the aggregate result tables and the original files of the isolated area electrical replay. It does not rebuild the raw charging events or start a vehicle or grid simulation:

```bash
python evcn.py reproduce --example simulator-response-recorded-measurements --recorded-measurement-root /path/to/six-district-recorded-measurements --output /path/to/new-compact-check --check-recorded-reference
```

The Berlin counterpart is `simulator-berlin-response-recorded-measurements`; it needs its own directory of saved Berlin measurements. The optional reference check reads the supplied copies of the published curves only after it has calculated every statistic and curve.

Write the map template, then replace its paths with those of your finished runs and their saved result tables:

```bash
python evcn.py reproduce --example simulator-response-means --write-results-map-template results-map.json
python evcn.py reproduce --example simulator-response-means --results-map results-map.json --output /path/to/new-mean-check
```

The combined map needs forty entries, each with its own name. The examples for a single response, `simulator-routine-mean`, `simulator-mixed-mean` and `simulator-precautionary-mean`, each use twenty entries: the same ten normal seeds and the ten outage seeds of that response. The earlier routine command still works. Each entry has a `raw` results directory and may add `records`, an external `episodes` file, an isolated area `grid_replay` file of district time steps and its matching `runtime` directory. By default, `records` is the `derived_results` folder (the saved result tables) inside the raw run. The replay needs the `gate.json` file next to it, which stores `remove_bus` and `total_load`; the grid outputs that the simulation engine itself saves come from a different calculation.

New runs of the default cases already save these result tables. For older raw results without them, supply the full input data with `--dataset-root`; the command then derives the result tables in the new comparison directory and leaves the supplied raw files unchanged. If no replay is supplied, the command uses a matching runtime directory, or prepares one from the full input data, and runs the existing isolated area replay. It does not rerun vehicles when it analyses an existing results map. `stage_evidence.json` lists every supplied or derived stage.

## Generate the matching results

To prepare the inputs and workspaces without running vehicles:

```bash
python evcn.py reproduce --example simulator-response-means --dataset-root /path/to/complete-six-district-inputs --prepare-only --output /path/to/new-prepared-mean
```

To execute the forty matching runs and the existing calculation chain:

```bash
python evcn.py reproduce --example simulator-response-means --dataset-root /path/to/complete-six-district-inputs --output /path/to/new-full-mean
```

This command takes longer than a single case example: it runs forty full population simulations one after another. Use existing matching results when available. It needs the full inputs of the six district case; the published dataset alone does not contain them. The command overwrites no source, data or existing result directory.

## Calculation and target

For each seed and half hour, the original calculation takes the worst district among D1, D2, D3, D5 and D6. It averages this worst district curve over the ten seeds, then takes its peak (the minimum for reliability) over intervals starting in [0,79) hours after the outage onset at simulation hour 60. The post restoration value uses [31,79). This is the peak of the mean over seeds, rather than the mean of each seed’s peak.

UF (utilisation factor) uses the normal profile by day type and time bin of the matching normal run, the original denominator floor of 0.05 and the original float32 intermediate curves. Reliability and waiting use the full service scoring code supplied, including the random key of its original towing analysis. Waiting in this table is outage waiting minus the matched normal waiting; the waiting figure of the paper shows outage waiting and normal waiting separately. The electrical rows use the unchanged AC only aggregation of the separate isolated area replay. The results keep full precision; the result table also shows them with the original sign, zero and decimal formatting.

| Response | Indicator | Reported mean target | Post restoration target |
|---|---|---:|---:|
| Routine | UF increase (%) | 409.6297668457031 | 60.64517059326172 |
| Routine | Connection reliability change | -0.9157732713085206 | -0.5137405573871393 |
| Routine | Waiting increase (min) | 61.54348828672296 | 61.54348828672296 |
| Routine | Nodal voltage deviation increase (p.u.) | 0.04517147226054123 | 0.016026017191846702 |
| Routine | Thermal loading ratio increase | 1.3354574224488036 | 0.07819368690808079 |
| Mixed | UF increase (%) | 381.07419738769534 | 62.05113334655762 |
| Mixed | Connection reliability change | -0.9365073261125272 | -0.5390901798156568 |
| Mixed | Waiting increase (min) | 93.15768540096978 | 93.15768540096978 |
| Mixed | Nodal voltage deviation increase (p.u.) | 0.04839805504485936 | 0.011541381272973 |
| Mixed | Thermal loading ratio increase | 1.3299279033195643 | 0.06692684808786786 |
| Precautionary | UF increase (%) | 464.4354217529297 | 122.85971450805664 |
| Precautionary | Connection reliability change | -0.9853338906309703 | -0.12627762562514885 |
| Precautionary | Waiting increase (min) | 103.41202659253763 | 37.90373498007604 |
| Precautionary | Nodal voltage deviation increase (p.u.) | 0.08113265592247847 | 0.0055892503633203795 |
| Precautionary | Thermal loading ratio increase | 1.3453352787879438 | 0.06954759723200128 |

The command compares the results with these reference values only after the analysis. They never enter the vehicle, charging, grid or service calculations.

The output includes `reported_results.csv`, the original reported mean service and UF curves named by response, the service sums of each run, the evidence of the source stages and `comparison_report.json` with thirty checks for the combined comparison (ten for each single response example). These examples cover the three response means and their post restoration values. They do not claim to reproduce every figure or the Berlin results; `evcn monte-carlo` covers the 300 sets of the outage comparison and the 300 runs of normal operation.

The verification recalculated these means from the forty saved sets of raw results and result tables and from their forty saved isolated area replays. For this release, only the normal and routine pair at seed 42 was also rerun with the full population; the check of the forty results is not described as a new set of runs.
