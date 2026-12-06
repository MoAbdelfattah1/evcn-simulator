# Reproducing the paper results

Reproducing a reported result needs the implementation, configuration, inputs and calculation that produced it. The examples below supply all four for small comparisons from the tipping point and operational response studies. These studies used daily activity implementations of the simulator, which are kept separately from the chronological implementation of the case examples. A separate workflow recalculates the original means over ten seeds of the earlier Simulator analysis; `evcn monte-carlo` recalculates the means over 300 sets of runs that the simulator paper now reports. Choosing a comparison automatically chooses its matching implementation.

## Choose the comparison

| Name | Paper result | Seed / layout seed | Simulation days, including warm up |
|---|---|---|---|
| `daily-outage-comparison` | Tipping point study, Table 3: D4 outage lasting 24 h. | 42 / 42 | Normal 14; outage 9. |
| `daily-grid-controls` | Operational response study, Figure 2: one single seed result for each grid control setting at D4/24 h. | 100042 / 42 | Normal 14; each outage 9. |
| `daily-partial-charging` | Single seed results that contribute to the operational response study's Figure 5/Table 3, paired with full charge conditions. | 100042 / 42 | Normal 14; full charge outage 9; partial charge outage 12. |

All these runs use 35,000 drivers, a 30 minute time step and two warm up days. The outage begins on simulation day 3 at 12:00 in D4, the largest residential district. Each run keeps its original number of simulation days. The control examples use simulation seed 100042 and layout seed 42; their metadata also carry the original label 42, but this label does not replace the simulation seed.

The four grid settings are no controls, relay tripping, load shedding, and both controls. In the partial charging cases, the requested energy is capped at 60% during the outage after a one hour awareness lag. They are compared with the corresponding full charge cases, with and without both grid controls. These examples reproduce single seed results. They are not the five seed means or the pooled table values of the operational response study.

## Supply the matching data

Use the six district dataset with the `six_district_1600` network, the `legacy_35000` population and the `legacy_source_tables` group. The dataset's `INPUT_PATH_CONTRACT.json` maps these groups to the file paths that the simulator reads. Do not replace them with a different charger inventory or population if you want to reproduce these results.

The command checks the SHA-256 hashes of four input files: `city_network.json`, `population_35k_seed42.csv`, `rbts_hourly_base_load_profile.csv` and `german_tariffs_2026.csv`. When `city_network.json` is not supplied, as in the six district dataset, the command builds this network file at the start, as each run does, and then checks it; its map coordinates may differ in the last digits between computers. The full hash values are in `evcn_release/resources/reproduction_examples.json`. The other files of the matching network and source table groups are also needed; the four checked hashes do not confirm those other files. See [input preparation](OWN_INPUTS.md).

## Prepare or run

List the comparisons, then prepare their workspaces without simulating:

```bash
python evcn.py reproduce --list
python evcn.py reproduce --example daily-outage-comparison --dataset-root /path/to/six-district-data --output /path/to/new-comparison --prepare-only
```

To execute, omit `--prepare-only` and choose another new output directory:

```bash
python evcn.py reproduce --example daily-outage-comparison --dataset-root /path/to/six-district-data --output /path/to/executed-comparison
```

To run a control comparison, use its name in the same command. These runs simulate the full population over several days; the 20 driver installation check is a separate command. Each comparison runs only its listed configurations. It does not run all the study's simulations or recalibrate the model.

You can also run a single condition on its own. From the source distribution, the following command runs the D4 condition with a 24 hour outage, simulation seed 100042 and the 60% charging limit with both grid controls:

```bash
python evcn.py run --configuration evcn_release/resources/study_configs/reproduction/daily-controls-partial-both-controls.json --execution-setup daily-activities-controls-replicates --dataset-root /path/to/complete-operational-inputs --output /path/to/new-single-condition
```

This condition uses the station layout of seed 42, twelve simulation days including two warm up days, and the original one hour awareness lag. Its output is a single condition; the commands for the reported means average over seeds and locations.

Each run gets its own copy of the matching source code, inputs and configuration and writes its outputs to the new workspace. The numerical settings and scenario identifiers stay as in the original. The portable configurations leave out the descriptive `_doc` notes. `evcn_release/resources/reproduction_sources.json` lists the hashes of the original and portable configurations; the changes to the source documentation have their own list of old and new hashes.

## Measure existing results

To check existing results, create a JSON file that maps each run role to its result directory. For `daily-outage-comparison`:

```json
{
  "normal": "/path/to/normal-results",
  "outage": "/path/to/outage-results"
}
```

Then run:

```bash
python evcn.py reproduce --example daily-outage-comparison --results-map results-map.json --output /path/to/new-measurement
```

This reads the supplied results without simulating or changing them. For `daily-grid-controls`, the roles are `normal`, `no-controls`, `relay`, `shedding` and `both-controls`. For `daily-partial-charging`, they are `normal`, `no-controls`, `both-controls`, `partial-no-controls` and `partial-both-controls`. `reproduction_examples.json` lists the configuration of each role. The supplied results must come from runs with the expected seeds, population size, number of simulation days, outage, charging and grid settings.

The tipping point measurement needs `aggregated_metrics.csv` and the saved configuration of the run. The control measurements also need the charging event data, as the original CSV, its gzip version or the slim gzip version kept from the data transfer. The command checks the original hashes where they exist and the row counts of the slim transfer files. The software package does not contain the full raw simulation outputs.

## Expected measurements

For `daily-outage-comparison`, the peak utilisation increase is 1001.3125344936816%, printed as 1001% in Table 3, and recovery occurs 42.5 h after restoration. The analysis keeps the original grouping of normal days, the minimum baseline of 0.05, the envelope (worst value) across the receiving districts, the rolling medians and the sustained recovery rule. The original recovery calculation smooths the curve twice; smoothing it only once would change the analysis.

| Control setting | Utilisation increase (%) | Connection reliability change | Waiting time increase (min) | Recovery after restoration (h) |
|---|---:|---:|---:|---:|
| No controls | 1096.6271449248195 | -0.521475 | 128.00001 | 43 |
| Relay | 1096.6271449248195 | -0.521475 | 128.00001 | 42.5 |
| Shedding | 1096.6271449248195 | -0.521475 | 128.00001 | 43 |
| Both controls | 1232.1885 | -0.515502 | 135.19998 | 43.5 |
| 60% request, no controls | 905.011 | -0.459228 | 94.95696 | 43 |
| 60% request, both controls | 847.1078 | -0.628797 | 69.99999 | 43 |

Connection reliability changes are fractions, not percentages. Waiting and recovery follow the original study definitions; as in the original study, normal waiting and outage waiting use different summary statistics. The manifest gives the unrounded target values, their units and the absolute tolerance of `1e-8`. Some control settings give identical values; these are reported as the simulation produced them, not adjusted to make the settings differ.

The command writes `comparison_report.json` with each measured value, its target, the tolerance and whether it passed. A match confirms these measurements for the supplied or newly generated outputs. It is not an empirical validation and does not reproduce every figure in a paper. A different numerical environment can change the result of a stochastic rerun; the execution record names the environment used.

## What has been checked

Reruns in November 2026 reproduced these examples: the tipping point normal and outage pair, and seven distinct operational response runs shared between the two control comparisons. Both tipping point targets and all 24 distinct operational response values matched within the same absolute tolerance of `1e-8`. As a regression test of the commands, the current release also recalculates the same targets from these new outputs. No new set of study runs or calibration was needed.

For the tipping point pair, all 26 raw CSV hashes of the rerun matched the saved original hashes. The waiting column kept in the original results holds a later recalculation and therefore differs: the rerun `wt_h` equals the original column `wt_h_old`, while all other 78 shared aggregate columns match. The raw aggregates match the hashes saved before the waiting column was rewritten. This rewrite does not affect the utilisation and recovery targets; reproducing the later waiting analysis built on it is outside this example. For the operational response runs, all 94 checked scientific output hashes matched the originals. The saved configurations differ only in the documented portable output paths and descriptive notes. These checks cover these runs only, not pooled printed means or an entire paper. See [Verification](../VERIFICATION.md).

## Simulator response means

`simulator-response-means` reproduces the six district means for the routine, mixed and precautionary driver responses from ten matched seeds: ten normal results plus thirty outage results. The examples `simulator-routine-mean`, `simulator-mixed-mean` and `simulator-precautionary-mean` each use the twenty results of one response. [Reported Simulator means](SIMULATOR_REPORTED_MEAN.md) documents their chronological configurations, vehicle input hashes, original analysis windows, isolated area grid replay and the thirty numerical checks of the combined comparison. These are true means over several seeds. They are separate from the earlier daily activity studies and from the Berlin results. The paper now reports these means over 300 sets; [Monte Carlo analysis](MONTE_CARLO_ANALYSIS.md) describes `evcn monte-carlo outage`, which applies the same rules to any number of sets and, with the ten published seeds, gives these thirty values again.

## Berlin response means

`simulator-berlin-response-means` produces the separate present day Berlin ring table and the curves for groups of areas for all three driver responses. It uses ten normal results and thirty matched outage results with the original configurations and city implementation. [Berlin reported means](BERLIN_REPORTED_MEAN.md) explains the source grids, how areas are pooled, the required saved result tables, the targets and the results map of finished runs.

Prepare all forty configurations with the full Berlin and shared input packages:

```bash
python evcn.py reproduce --example simulator-berlin-response-means --dataset-root /path/to/berlin-package --shared-dataset-root /path/to/synthetic-package --prepare-only --output /path/to/new-berlin-plan
```

To run the forty saved configurations one after another, omit `--prepare-only` and use a new output directory. After each run, the existing interface saves the result tables that the analysis needs; the command then passes a map of the raw outputs, saved result tables and charging episode files to the original Berlin analysis. The run manifest fixes the seeds, the configurations as run, the city implementation, which is kept unchanged, and the input hashes. The Berlin electrical indicators use the grid values that the original runs saved.

For this release we recalculated the means from the forty saved Berlin results and checked the preparation of the inputs and configurations; we did not rerun the forty Berlin runs.

## Operational response reported means

`daily-operational-reported-mean` recalculates the original comparison of charging limits after a 24 hour outage, over five seeds and six locations, from the supplied measurements of each condition. It keeps the original definitions for each seed and the original rule for choosing locations before averaging. This calculation starts from these measurements and runs no simulation; the single seed examples above are separate. See [Operational response reported mean](OPERATIONAL_REPORTED_MEAN.md) for the eight printed targets, the original inputs of the calculation and the source runs it currently covers.

```bash
python evcn.py reproduce --example daily-operational-reported-mean --output /path/to/new-operational-mean
```

The companion example `daily-operational-reported-execution` supplies the 120 outage configurations and five matched normal reference runs, the implementations that produced them, the station path caches that each implementation requires and the original calculation from raw outputs to reported means. To prepare these 125 runs without running vehicles:

```bash
python evcn.py reproduce --example daily-operational-reported-execution --dataset-root /path/to/complete-operational-inputs --prepare-only --output /path/to/new-operational-plan
```

To run these conditions and apply their original analysis, omit `--prepare-only` and choose a new output directory. To use matching results that already exist, write the map template with `--write-results-map-template`, fill in its 125 named entries and pass it with `--results-map`. Each condition keeps its own original source code, seed and input variant. Preparing these runs or measuring their results does not mean that every condition was rerun for this release.

The original logs of the full charge seed 42 D4+D6 and D3+D4+D5 conditions show that these runs loaded no external shedding schedule, because reading the declared schedule failed. Their portable configurations therefore state explicitly that no schedule is loaded; the command keeps the original controls, source code and inputs and checks their hashes before it creates the workspace. See [Conditions without an external shedding schedule](HISTORICAL_INPUT_STATES.md) for this configuration change and the hash checks.

## All Operational Response Table 3 / Figure 5 means

`daily-operational-complete-paper-means` recalculates all 320 original reported means from the two supplied per condition measurement tables with 3,936 and 3,456 rows. It keeps the values of all five seeds behind each mean and the original rules for plots and tables. The command reads the expected values only after the calculation and runs no fleet simulation. The smaller eight cell command remains available.

```bash
python -m evcn_release reproduce --example daily-operational-complete-paper-means --output /path/to/new-complete-paper-means
```

See [All operational responses paper means](OPERATIONAL_COMPLETE_PAPER_MEANS.md) for the inputs, outputs and original numerical helper functions, and for the difference between analysing measurements, analysing raw results and running new simulations.

For the earlier comparison of daily charging energy in future normal operation, use `berlin-legacy-future-normal-energy`; [its guide](NORMAL_ENERGY_REFERENCE.md) separates the calculation from saved daily results, the optional new run with the original source code and an empty cache, and the current future usage example.

## Berlin 2030 energy editions

The ten run normal energy bar in the current paper uses `berlin-2030-normal-energy`; [its guide](BERLIN_2030_NORMAL_ENERGY.md) describes the original source table with 140 rows and the 70 run days used. The separate `berlin-legacy-future-normal-energy` keeps the earlier result from one run. The name `berlin-future-normal-energy` without a qualifier now runs the current 2030 calculation. These commands never use one result in place of the other and do not launch new fleet runs.
