# Operational Response: original runs to the reported comparison

The `daily-operational-reported-execution` example links the original run configurations, the implementations that produced them, the measurement of raw results and the calculation of the reported Table 3 values. It covers a 60% charging limit versus 100% charging after a 24 hour outage, with both grid controls and with neither control. The reported comparison includes five seeds and six outage configurations: **120 outage conditions plus five normal references**.

The software supplies the configurations; the command does not generate a new experimental design or recalibrate the model. Each historical condition runs with the implementation that produced it, including the private site control treatment used in the older grid control runs. Each normal reference run is prepared or run once and reused for the outage runs paired with it in the original study.

The saved station path cache is also a required input. The original implementation with the historical private site control and the three later daily activity implementations use separately stored cache files. Their road and station fingerprints and K=30 agree, but their candidate paths differ, so they are not interchangeable. The dataset contract chooses the file by implementation, and the adapter checks its hash, fingerprint and K before running. The historical run metadata did not include this cache hash; the stored lists of source files and versions show which implementation it belongs to. New execution receipts name the cache file used.

## Two runs without an external shedding schedule

The original logs of the full charge seed 42 D4+D6 and D3+D4+D5 runs show that reading the external shedding schedule failed, so no external schedule was loaded. Their portable configurations therefore set that source to null. This reproduces the original state without relying on the old file path staying absent. Both original reactive grid controls remain active as configured.

Before it creates a workspace, the command accepts this change only with the original and portable settings, the original implementation `daily-activities-controls-historical` and the five original input hashes. It keeps separate hashes for the original and portable configurations, rejects an external schedule added to these runs and never uses a later output or an invented empty file instead. See [Conditions without an external shedding schedule](HISTORICAL_INPUT_STATES.md).

Analysis of matching original raw results, the eight cell example from measurements and the calculation of all 320 means from measurements remain separate routes. None of these routes claims a new run of all 125 conditions.

## Prepare the original 125 runs

```bash
python -m evcn_release reproduce --example daily-operational-reported-execution --prepare-only --dataset-root /path/to/six_district_input_product --output /path/to/new/operational-workspaces
```

Use the full directory of operational inputs that contains `INPUT_PATH_CONTRACT.json` and the two original station path caches, each checked separately. This command prepares the 125 workspaces and checks the supplied configurations, implementations and the hashes of the required inputs. Before preparation, it applies the documented null schedule setting to the two runs described above. It launches no simulations and claims no numerical reproduction. Each workspace has its own configuration and receipts for its inputs and source code.

## Measure existing matching raw results

Write the full map template:

```bash
python -m evcn_release reproduce --example daily-operational-reported-execution --write-results-map-template /path/to/new/raw-map.json
```

Replace its paths with the matching raw result directories. Every normal and outage condition is required. Each entry normally has the form:

```json
{"raw": "/path/to/completed/run"}
```

If the original charging events are stored separately from the aggregate records, use:

```json
{"raw": "/path/to/completed/run", "charging_events": "/path/to/original/charging_events.csv"}
```

Before calculating, the adapter checks the configuration, the aggregate records and the identities of the charging event files. It accepts the original records, analysis records kept from the original study that are named as such, and new outputs that come with matching implementation and input receipts from this software. Charging event tables copied in the original data transfer keep their checked numerical columns and the identities saved at the transfer. The adapter rejects unrelated event files or a different simulation configuration.

```bash
python -m evcn_release reproduce --example daily-operational-reported-execution --results-map /path/to/raw-map.json --output /path/to/new/operational-results
```

This route launches no fleet simulations. It rebuilds the measurements of each run from the supplied raw records, writes their input receipts, writes them in the format of the two original measurement input files, and calls the same reported mean calculation as `daily-operational-reported-mean`. It reads the reference values only after it has written the calculated results.

## Run all 125 conditions

Without `--prepare-only` and `--results-map`, the command runs the 125 supplied configurations and then measures them:

```bash
python -m evcn_release reproduce --example daily-operational-reported-execution --dataset-root /path/to/six_district_input_product --output /path/to/new/operational-execution
```

This runs all 125 original runs and takes much longer than the single examples. The release records its preparation and analysis checks separately from actual fleet runs; preparing the runs does not mean that they have been simulated again.

## Original measurement and precision rules

The four later seeds use their own normal runs. Seed 42 uses the normal reference of the Tipping Points study for its reference based measurements. For its six full charge cases without grid controls, the adapter calculates the original first recovery statistic and rounds the values to the precision published per location before pairing: utilisation to whole percentage points, reliability loss to two decimals and waiting to whole minutes; recovery keeps the reported half hour values. It applies this rounding to these six reference inputs only. The other conditions keep the original sustained recovery and censoring rules.

Waiting is calculated from the queue and reroute times in the charging events, aggregated by district and half hour as in the original. It does not substitute a later aggregate `wt_h` column. Where a stored analysis aggregate differs byte for byte from its earlier raw record, the receipt names that stage; the original aggregate columns used and the event based waiting calculation remain separate.

As in the original analysis, the adapter first writes the reliability fractions of seed 42 to a CSV file and reads them back before converting them to percentage points. It saves this file as `seed42_v6_reliability_fractions.csv` so that this step can be inspected. This keeps the original order of writing and reading without extra rounding. The adapter writes the measured values in the original input units before the reported mean calculation. The paired inputs of seed 42 keep positive reliability loss in percentage points, while the inputs of the later seeds keep signed reliability fractions. The original location thresholds, half up rounding, dash treatment and five seed mean then produce the eight table cells. `location_changes.csv`, `seed_cells.csv`, `operational_reported_mean.json` and `reference_checks.json` make these steps reviewable.

The command that starts from the stored measurements, described in [Operational Response: reproduce the reported five seed comparison](OPERATIONAL_REPORTED_MEAN.md), remains available as a smaller check of the final analysis step. It does not replace this raw result route or the separate single seed simulation examples.

The check of the CSV writing and reading step used Python 3.11.7 and pandas 2.2.2, with NumPy 1.26.3 and SciPy 1.15.2. See [the tested environment](../requirements-observed.txt) and `operational_reported_execution/analysis_environment.json`. These files name the tested parser and numerical environment; identical binary intermediate values under any future package versions are not claimed.
