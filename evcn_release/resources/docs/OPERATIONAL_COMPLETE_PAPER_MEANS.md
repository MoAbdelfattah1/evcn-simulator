# All operational responses paper means

This command recalculates all 320 means behind Table 3 and Figure 5 of the operational responses paper. It uses the two full original CSV files of per condition measurements supplied with the software: 3,936 rows for the later seeds and 3,456 paired rows for seed 42. It does not run vehicles or remeasure raw charging events.

```bash
python -m evcn_release reproduce --example daily-operational-complete-paper-means --output /path/to/new-complete-paper-means
```

The calculation covers seeds 42, 100042, 200042, 300042 and 400042; six outage locations; 12, 24, 48 and 120 hour durations; grid controls on and off; and charging limits from 10% to 100%. Each of the four indicators has 80 reported records. The original helper functions keep the location choice for each indicator, censoring, rounding of recovery to half hours, the treatment of dashes as zero, the calculations within each seed, the five seed means, the signs used in the plots and the formatted and bold cells. `evcn_release/resources/operational_complete_means/input_manifest.json` lists the original source file names and function hashes.

The command calculates all means, 1,600 seed values and display records before it opens the expected values. These checks compare the results with the original analysis records, which are stored independently. They are not model inputs or substituted measurements. The paper displays 192 of these values.

## Outputs

- `complete_results.json`: all means, the values of each seed, the number of locations counted, the location changes and the original source pairings.
- `all_recalculated_means.csv`: 320 means, plotted values and the formatted and bold cells.
- `REFERENCE_VERIFICATION.json`: checks for agreement with the original analysis records, made after the calculation.
- `comparison_report.json`: input hashes, row counts, the scope of the calculation and the overall check result.

`--prepare-only` writes the plan of input files without calculating or simulating. To analyse another full set of measurements with the same columns, supply `--results-map` containing `{"observation_stage": "/path/to/complete-measurements"}`. Both CSV files must be present under their file names and with all their columns; the original expected targets are still checked only after the calculation.

The supplied CSV files are unchanged byte for byte. Some cells keep the original file locations of the runs as provenance. The command never opens those locations: it reads only the two measurement CSVs in the given measurement directory.

## How this command differs from the other routes

`daily-operational-reported-mean` remains the smaller comparison of eight cells from measurements: 60% versus 100% charging after a 24 hour outage. `daily-operational-reported-execution` measures its 120 original outage conditions and five normal references from matching raw results. The ordinary single condition run examples remain available. Recalculating all means from measurements does not mean that all underlying conditions were rerun for this release.

The historical full charge seed 42 D4+D6 and D3+D4+D5 configurations now state explicitly that no external schedule is loaded, as the original logs of their failed file reads show. Both the single run and the 125 run routes check the hashes of their original source code and inputs before preparing a workspace. The original and portable configurations keep separate hashes; analysis of matching original raw results remains supported. This configuration change does not alter the original calculation from measurements or disable the configured grid controls, which still act during the run. See [Conditions without an external shedding schedule](HISTORICAL_INPUT_STATES.md).
