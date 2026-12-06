# Operational Response: reproduce the reported five seed comparison

This example recalculates the eight Table 3 cells for a 60% charging limit after a 24 hour outage, compared with 100% charging under the same grid setting. It uses all five original seeds and the six outage configurations, with both grid controls active and with no grid controls. The supplied inputs are the original **per condition measurements**, before the choice of locations and the averaging over seeds. They are not the final table means.

```bash
python -m evcn_release reproduce --example daily-operational-reported-mean --output /path/to/new/operational-mean
```

The output gives the unrounded mean and displayed value for utilisation, connection reliability, waiting time and recovery. It also lists the value of each seed, the six location changes and the locations chosen by the original rule. The expected displayed values are −519 and −341 percentage points of utilisation increase, +0.03 and +0.07 connection reliability, −36 and −23 minutes of waiting, and +2.2 hours and a dash for recovery, with controls and without controls respectively. The separate reference checks run **after** the calculation and test every seed value and mean at full precision. This example does not recompute the bold ranking across the paper's other charging limits.

## Calculation and input stage

For each seed, the calculation pairs 60% and 100% charging at each outage location. It counts location changes using the original thresholds: 10 percentage points for utilisation increase, 0.01 for connection reliability, 2 minutes for waiting and 2 hours for recovery. It applies the original decimal half up rounding and threshold rules. A seed cell displayed as a dash counts as zero in the mean over seeds; all five seeds must be present. Absolute recovery values are rounded to half hours before pairing, and censored inputs follow the original end of observation rule. The final five seed mean is displayed with the original display rule.

The later four seeds use their original measurements against the normal run of the same seed. Seed 42 uses its original paired measurement input, with its stored precision and reliability units. Its reliability is stored as a positive loss in percentage points: the original calculation subtracts the two losses, negates the difference and divides by 100. The inputs of the later seeds already store signed fractions. Each form is converted by its own original calculation; the command does not substitute a later engine or a newly rounded reference.

`evcn_release/resources/operational_reported_mean/measurement_manifest.json` lists the two small input CSVs and their source hashes. `run_source_bindings.json` records the contributing seeds, outage locations, control settings, source implementations, configuration hashes and original input hashes. It links 114 conditions to their original saved configurations and metadata. The six seed 42 references with full charging and no controls are marked as published per location measurements, rather than linked to a single raw result and configuration. The implementation reuses the original numerical helper functions; the manifest includes the map of their sources.

## Inspect or supply the same original measurements

To copy and inspect the measurement inputs without calculating or simulating:

```bash
python -m evcn_release reproduce --example daily-operational-reported-mean --prepare-only --output /path/to/new/operational-inputs
```

This prepares the **analysis inputs only**, not the 120 contributing outage simulations or their normal references. To read a copy of the same original measurements from another location, create a JSON file containing:

```json
{"observation_stage": "/path/to/original_measurement_inputs"}
```

Then run:

```bash
python -m evcn_release reproduce --example daily-operational-reported-mean --results-map /path/to/map.json --output /path/to/new/operational-mean
```

The directory must contain the two CSV files named in the manifest. The command checks these files before the calculation, and outputs must go to a new directory separate from the inputs. You can also write a template with `--write-results-map-template /path/to/new/map.json`.

## What this command covers

This command verifies the original calculation from measurements to the table. It does not launch a fleet simulation or measure raw events again. The separate `daily-grid-controls` and `daily-partial-charging` examples run single seed comparisons from raw results; their numbers are not the five seed means of Table 3.

The separate `daily-operational-reported-execution` example now covers the full route from preparing each run with the source code that produced it to analysing raw results, including the original pairings with normal runs, the historical treatment of private site control where it applies and the step that rounds the seed 42 reference values to their published precision. See [Operational Response: original runs to the reported comparison](OPERATIONAL_REPORTED_EXECUTION.md). The smaller command on this page still starts from the original stored measurements and does not claim that all 125 runs have been rerun.
