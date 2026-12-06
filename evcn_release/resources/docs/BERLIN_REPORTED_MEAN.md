# Berlin reported response means

This comparison reproduces the present day Berlin ring table from ten matched pairs of normal and outage runs for each of three driver responses. It analyses forty finished runs: ten normal runs shared by thirty outage runs. It also exports the original utilisation, connection reliability and waiting curves for groups of areas: the ring, the remaining supplied areas, all supplied areas and the four ring sectors.

The command calculates the table from the run results before it checks the published values. The stored target values serve only as checks, not as inputs to the calculation. This command does not fit a model or revise the paper's definitions.

## Analyse finished runs

From the software directory, write a path template:

```bash
python -m evcn_release reproduce --example simulator-berlin-response-means --write-results-map-template /path/to/berlin_results_map.json
```

Replace every placeholder with the matching finished run directory, the directory of its saved result tables and its charging episode file. Keep the forty original run IDs in the template. They identify the normal case, driver response and seed; they are not new engine names. The saved result tables must include the original `aggregated_metrics`, `stranded_events` and `deferred_events` tables. The episode path can point to a compressed CSV outside that directory. The command only reads the raw event files and saved result tables.

```bash
python -m evcn_release reproduce --example simulator-berlin-response-means --results-map /path/to/berlin_results_map.json --output /path/to/new_berlin_comparison
```

Before the analysis, the command checks the saved configuration of each run, or the start settings saved by the portable execution wrapper if their scientific settings match. Either way, the original seed is required. The command uses the original saved result tables named in the map: it does not silently substitute an arrival based waiting summary or another grid replay.

With the full Berlin inputs, the general reproduction command can also prepare or run the forty matching configurations through its separate execution wrapper. The numerical module itself always reads an explicit results map of finished runs. Preparing configurations does not mean that a new set of forty runs has finished. See [Reproducing the paper results](REPRODUCING_RESULTS.md) for the options and resource requirements of new runs.

## Original calculations

The ring contains planning areas 1, 3, 4, 17, 19, 39, 41, 43, 45, 46, 47, 49 and 50. The six outage areas are 51, 52, 53, 54, 55 and 42. The remaining supplied areas and all supplied areas contain 39 and 52 planning areas respectively. These are area identifiers used in the input tables.

For connection reliability and waiting, the original service scoring code rebuilds counts and sums for each area from the raw charging events and the episode, deferred request and stranded vehicle records named in the map. The ring sums are added together before division. The outage value of each seed is then compared with the normal value of the same seed. Reliability stays undefined for a step without requests; under the original rule, a step without waiting observations has a mean waiting of zero. The calculation for fewer than ten observations is kept as a diagnostic column and does not replace the reported table.

Utilisation uses the original normal profile by day type, half hour and planning area. UF (utilisation factor) is weighted by the number of charging points within each group. The increase of each group is set to zero where it would be negative and uses the original normal UF floor of 0.05. The group series keeps the original float32 precision before the averaging over ten seeds.

The electrical values come from the saved interval results, with their original `nvd_valid` and `tlr_valid` masks. The table takes the mean across the thirteen ring areas separately for each seed, subtracts the normal mean of the same seed, averages across the ten seeds at each step, then takes the peak. It does not use the worst area curve or the isolated area electrical replay of the six district example.

The window runs from the outage onset until 48 hours after restoration: intervals starting in [0, 79.2) hours after onset. For UF and grid values, which follow the clock, the original rule includes the half hour interval that contains the 14:10 onset. Reliability takes the minimum mean change; the other indicators take the maximum mean change.

## Outputs and timing

- `reported_results.csv`: the fifteen unrounded table values, peak times, ranges over seeds and diagnostics of observation counts, plus the rounded or dash display values of the original.
- `*_reliability_change.csv`: the original service curves of each group, with means and ranges over ten seeds.
- `*_waiting_minutes.csv` and `*_normal_waiting_minutes.csv`: absolute waiting curves for outage and matched normal runs. The table instead reports their change.
- `*_utilisation_increase_percent.csv`: UF increases of each group, weighted by charging points, with ranges over ten seeds.
- `analysis/<run-id>/service_sums.npz`: recalculated arrays of numerators and counts for each area.
- `stage_evidence.json`: the input paths used, their hashes, the identity of the configuration and the calculation stages.
- `comparison_report.json`: the scope, the original rules and the results of the fifteen checks.

Service plot files label half hour intervals by their ends; table peak times label their starts. This half hour difference is deliberate and follows the original plotting and table code.

The comparison definition lists the file names and SHA-256 hashes of the original analysis scripts. The portable module keeps their numerical rules with new input and output paths; it never imports or runs the original scripts.
