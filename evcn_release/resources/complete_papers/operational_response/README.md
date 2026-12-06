# Operational Response: grid control analysis

This command recalculates the grid control results of the operational responses paper from its original case observations. It keeps the original numerical modules, seeds, location selection, the normal reference of each case, censoring, half hour recovery treatment and display conventions. The code that draws the manuscript's figures is not part of this release; the original analysis scripts keep only the calculation code from which Table 2 and the Figure 3 and 4 values come.

## Run

Use Python 3.11 with the versions in requirements-analysis.txt. Name the separately extracted folder of saved observations explicitly:

    python reproduce_operational_grid.py --data-root /path/to/recorded_inputs --output /path/to/new_results

The output directory must be new. The program checks the hashes of all 13 required observation inputs and never follows the historical machine paths and file names stored in them. It makes a working copy, adapts only the absolute references to the source folder, and calculates the results. No simulation runs.

Verify independently after calculation:

    python verify_operational_grid.py --output /path/to/new_results --assertions assertions

All checks are numerical. Reference assertions enter only this second command; they do not supply calculated means or plot values.

## Outputs

- Table2_recalculated.tex and Table2_recalculated_cells.csv: all 112 printed grid control table cells.
- runtime_tree/86_results_plain_durations_reference_rules_20261012_v4/audit/calculated_grid_full/: per case values, seed vectors, duration curves, event shares and the calculated values passed to Figure 4.
- ANALYSIS_REPORT.json: the inputs and portability changes covered, and the hashes of the generated files.
- REFERENCE_VERIFICATION.json: numerical checks after calculation.
- EXPERIMENTAL_DESIGN_COUNT_CHECK.json: six run count entries from the saved observation collections, excluding normal references.

## Code and data

runtime_code contains 39 original calculation modules, some with dormant plotting functions, and two original TeX resources with captions and self checks. recorded_inputs, the folder of saved observations, contains 13 unchanged observation and availability inputs. CODE_DATA_SPLIT.json identifies every required file, its stage and hash.

The seed 42 source layer keeps, for each case, the no control and control observations, paired sustained outcomes, one control gap fills and event counts. The other four seeds use the 3,936 row measurement collection with each case's own normal reference. These are saved intermediate scientific observations, not the final five seed means of the paper. The 84 case no control source is the original baseline observation stage of each case, not a printed target table of the operational responses paper.

Final assertions stay in assertions. The value free table layout contains no result numbers. Figure4_calculated_values.json is generated from observations. The two historical TeX resources supply captions and self checks, not numeric estimates for the final table.

## Verified scope

A clean run with the minimal code tree and a separately named data folder reproduced:

- 112 printed Table 2 cells, including all 84 change and 28 reference cells;
- 756 change numeric fields and 224 baseline numeric fields, including all per seed values and ranges;
- 280 duration curve seed values and 184 Figure 4 values/labels;
- 840 event count/share fields;
- all six experimental design run counts: 168, 168, 864, 672, 672 and 2592.

The full export of the source stage contains 6,720 metric values across 1,680 seed/location/duration/control conditions. Every numerical source module kept here matches its original syntax tree once the absolute folder paths replaced for portability are restored; all original source and input hashes remain unchanged.

The separate existing route for the 320 partial charging means supplies the paper's Table 3/Figure 5 calculation. Neither route claims a new simulation of the full set of underlying fleet runs. The contracts for raw engine runs and their routing inputs for each source version remain separate.
