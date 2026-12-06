# Berlin future normal energy reference

This guide describes an earlier Berlin 2030 energy result with twelve vehicle models. For the energy shown in Figure 8 of the simulator paper, use [Berlin 2030 normal energy](BERLIN_2030_NORMAL_ENERGY.md). The command for the earlier result is `berlin-legacy-future-normal-energy`.

The normal operation comparison uses the original fleet of 168,595 vehicles with twelve model labels, seed 42 and nine simulated days. Days 1–2 are warm up; the comparison summarises days 3–9. The separate `berlin-future-normal` usage example keeps its own population with fourteen models, its fourteen simulated days and its chronological implementation.

## Recalculate the reported comparison

```bash
python evcn.py reproduce --example berlin-legacy-future-normal-energy --output /path/to/new-energy-comparison
```

The command reads the supplied original daily charging energy values, takes the seven future normal days, sums home, workplace and public energy in the original column order, and calculates the mean, minimum and maximum. It then compares these values with separately stored reference values. The mean is 785.4221232818572 MWh/day, the minimum is 722.974616196 MWh/day, and the maximum is 841.8805496990001 MWh/day. The figure displays the mean as 785 MWh/day.

`normal_energy_reference.json` contains the calculated summary and, for each of the seven days, the totals per charging location. `analysed_daily_energy.csv` provides these daily values, `reference_check.json` records the comparisons, and `execution_receipt.json` identifies the input and the software environment. No target value enters the calculation. The supplied CSV contains 36 original daily records from four runs; this command uses only the seven future normal records of the comparison.

These are daily results saved from the original runs, not newly simulated vehicle trajectories. Their source is the original `OFFICIAL_DAILY_ENERGY.csv`, which the original analysis of normal operation used. The calculation repeats the expressions in `normal_data.dev38_energy`, `normal_common.berlin_energy` and `normal_berlin.energy_numbers`, without loading a Python pickle or running a plotting module.

To inspect or supply these daily results yourself:

```bash
python evcn.py reproduce --example berlin-legacy-future-normal-energy --output /path/to/new-observation-stage --prepare-only
python evcn.py reproduce --example berlin-legacy-future-normal-energy --write-results-map-template /path/to/new-map.json
python evcn.py reproduce --example berlin-legacy-future-normal-energy --results-map /path/to/map.json --output /path/to/new-recalculation
```

A map must name the stage `recorded-daily-charging-energy` and its `observations_csv`. Relative paths are read from the folder of the map. The source file must match its original hash; the command does not accept a different fleet, changed daily values or final summary statistics in its place. `--prepare-only` copies this small table of daily results without calculating a summary or running a fleet.

## Inspect the original run settings and inputs

```bash
python evcn.py show --profile berlin-future-energy-reference
python evcn.py check --profile berlin-future-energy-reference --dataset-root /path/to/future-reference-input-edition
```

This profile uses the implementation `chronological-city-energy-reference`. Its sixty-eight Python source files match the manifest of the original run. Five core rule files come from the stored source commit; the original source manifest of each run covered the Python files. The portable configuration changes only the population path and the output folder. Its seed, nine simulated days, warm up, original population with twelve models, station inventory and `require_match` road routing policy stay fixed.

The input check hashes every supplied file listed in the dedicated input contract and checks the combined identity of the seven original network files. The original population hash begins `57fcba327f7c9c0b`; the original future SQLite hash begins `0e804ca99debf98b`. The current population with fourteen models and the present day routing database do not match these hashes. The manifest lists separately the supporting files that have no original hash for each run. The data rights of each source still apply.

The optional new simulation run uses a new workspace and an empty directory for the node candidate cache. Before it creates the workspace, it rejects supplied cache files, changed reference settings and inputs with different hashes. The unchanged original engine can then build its own node candidate cache, named by its fingerprint, inside that runtime directory:

```bash
python evcn.py prepare --profile berlin-future-energy-reference --dataset-root /path/to/future-reference-input-edition --output /path/to/new-physical-workspace
python evcn.py run --profile berlin-future-energy-reference --dataset-root /path/to/future-reference-input-edition --output /path/to/another-new-physical-workspace
```

A conditional review of the source code finds that the road level site selection discards valid preliminary node candidate choices; the cleanup of their expired reservations does not alter accepted charging decisions in this chronological branch. The identity of the original historical cache is not established and is not claimed. This route builds the cache with the original builder instead of using a later engine or an unverified saved pickle. Cache files, logging, resource use and wall clock time can differ. The review of the source code does not cover arbitrary malformed cache contents, so this strict route does not accept them.

That this run route exists does not mean that a new run with 168,595 vehicles reproduces the original outputs. The separate command above verifies the reported seven day statistic from the saved daily results. Through the map route below, the original functions that wrote the daily CSV can now be applied to the stored raw charging records of the original run. Whether a new full run matches numerically, and the provenance from its execution to its analysis, remain unverified.

Any later simulation run must copy the inputs into a new output workspace and keep the caches and outputs it generates there. Never use the archived input edition or its SQLite database as the working directory of the engine. No new simulation with 168,595 vehicles has been run for this route.

## Calculate from the original raw charging records

A second map stage starts one step earlier: it reads the stored raw charging event records from which the daily table was made. Create a JSON map:

```json
{
  "stage": "native-normal-charging-energy",
  "run_directory": "path/to/original-future-normal-run"
}
```

Then use the same comparison command:

```bash
python evcn.py reproduce --example berlin-legacy-future-normal-energy --results-map /path/to/native-map.json --output /path/to/new-native-energy-calculation
```

The run directory must contain the original `charging_events.csv` and `daily_metrics.csv` as stored; `native_calculation_manifest.json` fixes their identities. Relative run paths are read from the folder of the map. The original function reads `daily_metrics.csv`, although that file does not enter its energy arithmetic. The command reads the source records without copying or changing them and keeps its output separate from that directory.

The original `rd` and `daily` functions, kept unchanged, group battery energy by the session day stored in the records and by charging location, divide kilowatt hours by 1,000 and write the daily CSV in the original pandas output format. The comparison then reads that nine row CSV back before applying the unchanged seven day calculation. This write and read step matters: before writing, two values differ by one unit in the last binary place, while every written row and every value read back matches the original. No rounding adjustment or new energy formula is introduced.

`native_daily_energy.csv` contains the nine calculated daily records. The usual seven day summary and reference checks follow only after this calculation. The execution receipt gives the hashes of both raw input files, the original compiler source and the CSV writing step; it reports zero new fleet runs. With this map, `--prepare-only` checks the identities of the raw input files and records the stage without running the daily calculation or copying the large input file.

The full original source of the compiler and the identity of its archive are included as provenance. This numerical replay of one run does not rebuild the historical launcher aliases of the four runs, verify every result in that report or show that a new simulation run matches. The default command, which uses the original 36 row CSV of daily results, remains unchanged.
