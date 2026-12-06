# Berlin 2030 normal charging energy in the simulator paper

This comparison rebuilds the future energy bar in Figure 8 from the original daily results saved from the simulation runs. It uses ten normal operation runs, each with 168,595 EVs, fourteen named vehicle models, fourteen simulated days and two warm up days. It does not start a vehicle simulation.

```bash
python evcn.py reproduce --example berlin-2030-normal-energy --output /path/to/new-energy-comparison
```

The unchanged supplied CSV contains 140 rows: seventy present day and seventy future run days. The command keeps the rows with `horizon == "2030"`, simulation days 3–9 and seeds 42, 100042, 200042, 300042, 400042, 500042, 600042, 700042, 800042 and 900042. Every seed must supply one row for each of these days, with the original cohort count. The command rejects missing or duplicate days and other seeds.

## Calculation and interpretation

As in the original analysis code, the command sums home, workplace and public charging energy in MWh for each of these run days, then calculates the mean, minimum and maximum across all seventy daily totals. The separate `trace_total_mwh` check column does not enter the bar. The command rebuilds the sum over locations rather than reading a final reported mean. The lower and upper values are the lowest and highest of the seventy daily totals; they are not a confidence interval or the range of the means of the ten runs.

The command writes the full precision results and the figure labels without decimals to `berlin_2030_normal_energy.json`, and the seventy daily values used to `analysed_daily_energy.csv`. The original comparison bands are RLI 540–658 MWh/day and Straub 882–983 MWh/day. These bands are already scaled to the fleet as in Figure 8, so the command does not scale them again. The result states whether the calculated mean lies above, below or inside each band.

`execution_receipt.json` records the identity of the daily results file, the rows used, the software environment and the links to the original runs, configurations and inputs. Only after the calculation does `reference_check.json` compare the calculated statistics and labels with independently stored reference values. The command copies the original 140 row CSV unchanged to the output. The manifest supplied with the software names the ten configurations that produced the CSV, the W20 engine source and the input hashes; this analysis does not read those large simulation inputs again and does not claim that a new full fleet run matches.

## Supply the same daily results from another location

```bash
python evcn.py reproduce --example berlin-2030-normal-energy --write-results-map-template /path/to/new-map.json
python evcn.py reproduce --example berlin-2030-normal-energy --results-map /path/to/new-map.json --output /path/to/new-energy-comparison
```

Set `observations_csv` to the unchanged original CSV; relative paths are read from the folder of the map. Its SHA256 must match the stored hash of the original file. The command rejects a final mean file, the historical reference or an unrelated run before it prepares an output directory. `--prepare-only` copies the checked daily results without calculating or claiming a reproduction. The command does not overwrite existing nonempty output directories.

## Earlier result and new simulation runs

The separate `berlin-legacy-future-normal-energy` example keeps the earlier result with twelve vehicle models from one run; it does not run this calculation. See [the guide to the earlier result](NORMAL_ENERGY_REFERENCE.md).

The `berlin-future-normal` usage profile, a named setup for new runs, starts a new simulation with its own compatible inputs and strict preparation checks. Running one case is different from rebuilding the result of ten saved runs. This command checks only the calculation from the saved daily results; it does not check an entire paper and is not an empirical validation.

The name `berlin-future-normal-energy` without a qualifier is an alias for this current 2030 calculation. The `berlin-legacy-future-normal-energy` command keeps the earlier result with twelve models and 785 MWh per day.
