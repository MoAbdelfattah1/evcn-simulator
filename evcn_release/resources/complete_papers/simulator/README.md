# simulator paper: recalculating the results

This command recalculates the normal operation statistics and Table 3 of the simulator paper and draws basic plots of these values. The code that draws the manuscript's results Figures 7 to 10 is not part of this release. It uses the original analysis code and the observations saved from the W20 runs chosen for the paper. It does not run a new simulation.

Both case studies report utilisation from the charging requests that obtain a charger. The response keys and numerical arrays keep their original order. In prose, the driver responses are routine, precautionary and mixed.

## Run the full calculation

Use Python 3.11.7 and the dependency versions listed in `environment/requirements-observed-macos-arm64.txt`. The checked environment was macOS on Apple Silicon. No Linux or container execution is claimed.

From any working directory, run the `reproduce.py` script of this analysis package and choose a new output directory:

```sh
python /path/to/simulator_recorded/reproduce.py \
  --data-root /path/to/merged_recorded_inputs \
  --output /path/to/new_results \
  --check-reference
```

When a release separates the two datasets, extract their members into one input directory at the relative paths listed in `CODE_DATA_REFERENCE_SPLIT.json`. The source code remains separate. None of these paths depends on a particular computer.

The command checks the hashes of all 484 source and input files before it creates a result directory. It copies the originals into the new result workspace and changes only their file locations. It refuses to overwrite an existing result. `SOURCE_PATH_TRANSFORMATIONS.json` records the original and generated source hashes. The original source files are kept byte for byte in `original_sources`. The system `HOME` remains unchanged.

For a file check without calculations:

```sh
python /path/to/simulator_recorded/reproduce.py \
  --data-root /path/to/merged_recorded_inputs \
  --verify-only
```

`--only values`, `--only table3` and `--only mc300` select a smaller analysis. The full `--check-reference` option requires `--only all`, the default. Reference files are first read after every calculation has finished. They never supply input values to the analyses.

## What the command produces

| Output | Saved observations and original calculation |
|---|---|
| Table 3, all 30 displayed cells, with ten runs in each case | Original paired service calculations for both cases, original six district AC replay step calculations and original Berlin grid summary |
| Monte Carlo statistics | All 300 saved per run records, their 6,300 daily observations, the original seed order and original `compare_w20.py` |
| Numerical summaries | The normal demand correlation, charging power and area utilisation values, present day and current 2030 energy summaries, unrounded Table 3 values and intermediate calculations |
| Basic plots in `plain_plots/` | Default Matplotlib bar and line plots of the Table 3 values, the Monte Carlo daily energy and the normal values |

The LaTeX Table 3 snippet keeps the caption, layout and bold marks of the paper. Its presentation template contains placeholders for all 30 cells. The analysis fills them from the newly calculated values. The snippet omits obsolete historical source comments from earlier table editions.

The original statistical comparison script also reads two earlier comparison records of normal operation. They provide the context its original code requires. They are distinct from the observations of the W20 runs chosen for the paper. Its weekly statistics, confidence intervals, percentile limits and comparisons between weeks remain unchanged. The original metric extraction script is kept to show where the values come from; this command starts from its saved per run observation records rather than reopening the large raw Monte Carlo archives.

The Berlin normal data code keeps an internal key named `dev38`. Its data function replaces that earlier record with the 140 daily records of the ten runs, including the 70 records of the 2030 configuration. The analysis package independently recalculates that data frame from the saved daily CSV and requires it to equal the saved cache. It does not use the earlier records of the twelve model future case.

## Checks done

All 30 Table 3 values match at the printed precision. The original Monte Carlo statistical CSV, full per run matrix and full daily table match their saved records byte for byte.

The calculation processes cannot read historical model inputs outside their new workspace or launch an engine. The portability checks cover rejection of changed inputs, protection of existing results, separate data directories, restoration of the source files and the numerical checks above. No full set of physical runs was repeated.

## Source, input and rights records

`INPUT_SOURCE_MANIFEST.json` identifies every original path, resolved source, copied member, byte count and SHA256. The 40 Berlin grid CSVs keep all rows and, as unchanged text, the eight columns read by the original grid calculation. Their records include both original hashes and ordered cell hashes. This removes unrelated columns without changing any scientific value or filtering a row.

`SCIENTIFIC_SOURCE_ANCHORS.json` identifies the original functions and line numbers. `CODE_DATA_REFERENCE_SPLIT.json` separates 35 original source files, 375 six district records, 72 Berlin records and the independent reference values. The dataset groups also include intermediate observations and display geometry that only the original figure code read; the dataset is unchanged. The geometry keeps its external source attribution and licence conditions; it is not relabelled as original author data.

This analysis package adds a full route that recalculates the numerical results listed above from saved observations. A new simulation remains a separate workflow with the matching engine, configurations, scientific inputs, seeds and routing caches. Completing this analysis does not by itself establish that a new download can regenerate every physical run on every platform.
