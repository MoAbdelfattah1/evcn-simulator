# Tipping Points: recalculating the results

This command recalculates the full numerical analysis for *Tipping Points of Urban Electric Vehicle Charging Networks under Large Scale Power Outages of Different Durations and Locations*. It reads the saved observations for 180 outage conditions and the matching normal run. It does not run the physical simulation.

Run it from any working directory with the matching dataset of saved analysis inputs:

```sh
python /path/to/reproduce.py \
  --analysis-inputs /path/to/tipping_points_recorded_inputs \
  --output /path/to/new_results \
  --check-reference
```

The input directory must contain `INPUTS_MANIFEST.json` and `runs/`. The output must be new or empty. Every supplied observation/configuration file is checked against its manifest before calculation. The code and observation directories may be stored separately. Python 3.11 and the versions in `requirements.txt` describe the checked environment.

The command produces:

- All 180 location duration rows, covering twelve configurations and fifteen durations.
- The 84 conditions used in the paper: six configurations and fourteen durations, excluding 7.5 hours.
- Tables 3 and 4 as numerical CSVs and formatted display CSVs.
- Figure 3 utilisation/recovery series, Figure 4 consequences using the paper's rounded values, and all 180 original utilisation trajectories including the twelve D4 trajectories shown in Figure 5.
- Basic plots of the paper values and the D4 trajectories in `plain_plots/` (default Matplotlib style) and a check after calculation against the stored arrays and all 532 printed table values.

The numerical functions and the code that chooses and rounds the values come unchanged from the original analysis. Portable copies change file and output locations and guard old standalone LaTeX rendering calls; they do not change scientific functions. The reduced observation tables keep the calculation columns, the original eligible rows and their order, and keep particular cells as their original text. The matching outage configuration is included. These observations are not a dataset for a new physical simulation.

`portable_builders/` and `selection_chain/` supply the executed calculations; their figure functions are not called, and the recovery builder runs only up to its plotting step. `reference_targets/` contains assertions opened only after all results have been calculated; it supplies no result used in calculation.

The simple plots show the recalculated quantities in the default Matplotlib style. The code, fonts and styling of the manuscript figures are not part of this release; the original analysis scripts keep only their calculation code. The manuscript's conceptual diagrams and literature/scenario tables remain part of its separate LaTeX source.

The route keeps the original eligibility, clocks, fixed normal references, smoothing, units, rounding and recovery convention, including the old treatment of grid records. It does not substitute a newer indicator definition or silently correct a historical numerical convention. The report keeps a successful reproduction of the analysis from saved observations apart from the separate requirements of a physical run and its inputs.
