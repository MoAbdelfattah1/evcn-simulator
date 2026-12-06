# Monte Carlo analysis of the simulator paper

`evcn monte-carlo` calculates the values of the simulator paper that rest on many runs with different random seeds. It reads the saved results of each run and starts no simulation. It covers:

- the six district outage comparison over 300 sets of runs: the means of the six district rows of Table 3 with their 95% confidence intervals, and the mean and the 5th to 95th percentile band of the curves in the six district outage figure;
- the uncertainty of these values with 10, 25, 50, 100, 150, 200, 250 and 300 runs, during the outage, after power returns and over both periods, and with all 786 completed sets: the values of the uncertainty figure of the experimental design section and of Supporting Data Table S28;
- six district normal operation over 300 runs of 21 days: the uncertainty of the busiest district at its highest half hour, the values and the 5th to 95th percentile band of the six district normal operation figure, and the whole network at its busiest half hour in the normal operation table;
- Berlin normal operation over the 10 runs of each fleet: the whole city at its busiest half hour in the normal operation table.

A set is one normal run of 14 days and the routine, mixed and precautionary outage runs with the same seed. The earlier ten seed comparison, `reproduce --example simulator-response-means`, stays available unchanged; with the ten published seeds, `monte-carlo outage` gives its means again (see [Checks](#checks)).

## Seeds

The seeds are plain files in `evcn_release/resources/monte_carlo/`:

| File | Content |
|---|---|
| `outage_sets.csv` | The 786 completed sets in the order of use: order, seed and `paper_set` (yes for the first 300, the sets of the paper; the first ten are the published seeds 42, 100042, ..., 900042). |
| `outage_set_measurements.csv` | For each set, run and file, the SHA-256 checksum of the saved measurement (9,432 files). |
| `normal_21_day_runs.csv` | The 300 runs of 21 days in the order of the seed list: order, seed, run name and the SHA-256 checksum of the run archive. |
| `berlin_normal_runs.csv` | The 10 seeds of each Berlin fleet (present day and 2030); the same seeds as in the Berlin examples. |

The seeds after the first ten follow one rule: 250,000,042 plus multiples of 25,000,000, with further offsets of the same spacing. No two seeds share a random stream of a driver day: the stream of a driver day is seed + day x 1,000,003 + driver number, and the check covered all seeds over 21 days and 35,000 drivers.

## What each command reads

| Command | Saved results of each run |
|---|---|
| `outage` | For each run of a set: `service_sums.npz` (connection reliability and waiting time sums per district and half hour, from `evcn record-results` and the service calculation of `simulator-response-means`), `aggregated_metrics.csv.gz` (the utilisation columns of the derived aggregated metrics) and `district_steps.csv.gz` (the isolated area electrical replay of `evcn replay-grid`). This is the layout of the six district measurement folders that `simulator-response-recorded-measurements` reads. |
| `normal` | For each run of 21 days: a level record and a service record (`<run>.npz`), written by `record-normal-run` from the run folder or its archive. |
| `berlin-normal` | For each Berlin run: `aggregated_metrics.csv.gz` and either its city service record (`<run>.npz`, written by `record-berlin-service`, given with `--service-records`) or the event files `charging_events.csv.gz`, `deferred_events.csv.gz`, `stranded_events.csv` and the slim movement events. The Berlin dataset holds the aggregated metrics and the service records of the 20 normal runs in `simulation_results/simulator/monte_carlo_berlin/`. |

The runs of 21 days kept their charging, deferred and stranded events and their aggregated metrics, but not their movement events. For these runs `record-normal-run` counts the engine's own stranded events as strandings and closes a deferred attempt at once, since its parking end is unknown; everything else is the service calculation of the release, called unchanged. The six district dataset holds the measurement files of the 786 sets in `simulation_results/simulator/monte_carlo_six_district/outage_measurements/` and the level and service records of the 300 runs in `simulation_results/simulator/monte_carlo_six_district/normal_21_day_records/`.

## Commands

Outage comparison, all 786 sets (the first 300 give Table 3 and the outage figure):

```sh
evcn monte-carlo outage --measurement-root /path/to/measurements --workers 4 \
  --output /path/to/new_outage_results --check-reference
```

Repeat `--measurement-root` when the measurements sit in several folders. `--sets 300` uses only the sets of the paper. `--set-list` takes your own CSV of order and seed. When a set is listed in `outage_set_measurements.csv`, the command checks every file against its stored checksum before it calculates.

Six district normal operation:

```sh
evcn monte-carlo record-normal-run --run-archive /path/to/R_WU7_W20__normal__s42.tar.zst \
  --station-table /path/to/district_stations.csv --output /path/to/normal_records
evcn monte-carlo normal --level-records /path/to/normal_records/level_records \
  --service-records /path/to/normal_records/service_records \
  --published-daily-trace /path/to/normal_data.pkl --output /path/to/new_normal_results --check-reference
```

`record-normal-run` reads a run folder (`--run-directory`) or a run archive; a `.tar.zst` archive needs the zstd program. It checks the run files against the run's `FILE_MANIFEST.json`. `--published-daily-trace` supplies the published daily load trace for the correlation in the normal operation figure: either the published JSON file or `normal_data.pkl` of the six district dataset (`simulation_results/simulator/.../figures_v9/normal/_cache/`). `--normal-statistics` adds the check of Supporting Data Table S27; it takes the statistics file of the 300 runs, `artifacts/w20_vs_dev44_vs_gridfix34.csv`, that `evcn analyse-paper --paper simulator` writes.

Berlin normal operation:

```sh
evcn monte-carlo berlin-normal --berlin-runs evcn_case_data/simulation_results/simulator/monte_carlo_berlin/normal_runs --service-records evcn_case_data/simulation_results/simulator/monte_carlo_berlin/service_records \
  --output /path/to/new_berlin_results --check-reference
```

## Outputs

| File | Content |
|---|---|
| `uncertainty_by_number_of_runs.csv` | For every quantity and number of runs: the value, the ends of its 95% confidence interval, the longer side of the interval and the uncertainty in percent of the value. |
| `table3_six_district.csv` | The 15 six district values of Table 3 with their intervals. |
| `figure9_band_values.csv` | Mean, 5th and 95th percentile of the outage curves at each half hour, and the mean of the matched normal runs for waiting time. The three maps of displaced charging in this figure come from the charging sessions of the runs, which users obtain by running the simulations with the seeds listed in `outage_sets.csv`. |
| `matched_set_envelopes.npz` | For each set and half hour, the worst district among the districts that keep power. |
| `figure7_values.json`, `figure7_band_values.csv` | The values and band curves of the normal operation figure. |
| `normal_table_six_district.json`, `normal_table_berlin.json` | The busiest half hour and, for each indicator, the mean over runs, the 5th and 95th percentile, and the lowest and highest run. |
| `REFERENCE_CHECK.json` | The comparison with the stored values, written only with `--check-reference`. |

## Calculation

The rules are those of the analysis behind the paper, line by line:

- Outage value: for each set and half hour, the change from the matched normal run in the worst of the districts that keep power (D1, D2, D3, D5, D6); the mean over sets; then the largest value in the period, or the lowest for connection reliability. Periods in hours after the outage starts: 0 to 79 for Table 3, 0 to 31 during the outage and 31 to 79 after power returns. These are the rules of `simulator-response-means`, applied to any number of sets.
- Normal operation, busiest district: for each run and half hour the worst of the same five districts, the mean over runs, and the extreme in the same clock hours as the outage comparison, Monday 12:00 of day 8 to 79 hours later.
- Normal operation table: the half hour of the analysed week with the highest mean utilisation factor of the whole network (six district case: days 8 to 14) or the whole city (Berlin: days 3 to 9); all five indicators at that half hour. The 5th and 95th percentiles are order statistics of the runs; with 10 runs they are the lowest and highest run. In Berlin normal operation a car that drives straight to a free charger chosen before departure counts as served at once.
- 95% confidence interval: percentile bootstrap over whole runs, or whole sets for the outage comparison, with 2,000 resamples and the generator `numpy.random.default_rng(20261130)`, started again for each number of runs; the worst district and the time of the extreme are chosen again in every resample.
- Uncertainty: the larger distance from the value to the ends of its interval, in percent of the value.
- Normal operation figure: mean and 5th to 95th percentile of the runs at each half hour of days 8 to 14. This calculation reads the runs in the order of their names, as the figure code did; the order changes only the last digit of a mean.

## Checks

`--check-reference` compares, after the calculation, every value with the values stored in `evcn_release/resources/monte_carlo/approved_references/`: 539 printed numbers of Table 3, the uncertainty figure, Supporting Data Tables S27 and S28 and the normal operation table, the full precision values behind them, the values and band curves of the normal operation figure and the band curves of the outage figure. A printed number counts as equal when the recalculated value, rounded to the printed decimals, gives the printed number. `SOURCES.json` names the source file and checksum of each stored value. The stored band curves were calculated with the original figure code, not with this command.

In December 2026 we ran all commands with the saved results of the runs and the checks found every printed number and every full precision value equal:

| Command | Inputs | Compared | Result |
|---|---|---|---|
| `outage` | 786 sets, 9,432 files checked against their checksums | 1,620 full precision values, 435 printed numbers, 12,096 band values | all equal |
| `normal` | 300 level and service records | 152 full precision values, 74 printed numbers, 29 figure values, 5,568 band values | all equal |
| `berlin-normal` | 20 Berlin runs | 30 printed numbers and their full precision values | all equal |

With the ten published seeds as the set list, `outage` gives the 30 target values of `simulator-response-means` again. Matrix products of the interval calculation depend on the linear algebra library: with one thread the ends of some intervals differ in the last digits (up to about 3e-14) from the stored values, while every printed number stays equal; the checks above used four threads.

The command does not recalculate the maps of the outage figure, which need the charging sessions of each run, and it leaves the Berlin outage values unchanged; the Berlin examples cover them.
