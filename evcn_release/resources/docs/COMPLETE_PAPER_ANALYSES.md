# Recalculating all paper results

These commands calculate the results of the simulator, tipping points and operational responses papers from results saved from the simulation runs. They keep the original indicator definitions, eligibility rules, clocks, seeds, location choices, censoring, averaging and rounding. They do not run a new fleet simulation. EVCAR has its own software and analysis commands.

Install the software with its paper analysis dependencies, using Python 3.11:

```sh
python -m pip install '.[paper-analysis]'
evcn analyse-paper --help
```

`requirements-paper-analysis-observed.txt` lists the package versions used in the checks. The checks used Python 3.11.7 on macOS on Apple Silicon. They did not cover Linux or containers.

To get the tested versions, install both supplied requirement lists together before installing the source. The full precision comparisons of `--check-reference` expect these versions: with newer versions the calculated table values stay the same, but the checks of the last digits in the Simulator and Operational Response analyses can fail.

Install them as follows:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-observed.txt -r requirements-paper-analysis-observed.txt
python -m pip install --no-deps '.[paper-analysis]'
```

For the wheel, keep the two requirement files supplied beside it and use:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-observed.txt -r requirements-paper-analysis-observed.txt
python -m pip install --no-deps evcn_simulator-1.0.0-py3-none-any.whl
evcn analyse-paper --help
```

The scientific requirements include NumPy, pandas, SciPy and Matplotlib. The additional analysis requirements include Shapely and pypdf; Pillow and fontTools appear in the list as Matplotlib dependencies. One check installed the wheel into a new target directory and reused the existing tested Python 3.11.7 environment. A separate check on 28 November 2026 installed the source and the wheel, each into a new Python 3.11.7 virtual environment without system packages, from the two supplied requirement files; the tests passed in both.

The calculations and the basic plots use Python only; `--check-reference` compares numbers and needs no Poppler. These commands do not call qpdf, Tectonic or any other LaTeX compiler. They write LaTeX table snippets without compiling them; typesetting these snippets in a document is a separate LaTeX task.

The analyses read the results saved from the simulation runs in the six district and Berlin case datasets. Users who prepare the inputs themselves can follow the Supporting Data document and the papers. Extract the six district and Berlin datasets into the same parent directory; their common root folder is `evcn_case_data`. `evcn_release/resources/complete_papers/DATA_EXTRACTION_CONTRACT.json` lists this root and the path, size and SHA-256 hash of every file. The simulation results stay in the datasets; the software supplies the calculation code and a small set of independent reference checks.

## simulator paper

```sh
evcn analyse-paper --paper simulator \
  --data-root /path/to/evcn_case_data/simulation_results/simulator \
  --output /path/to/new_simulator_results \
  --check-reference
```

This calculates the 30 Table 3 cells of the earlier analysis with ten runs in each case, the original assessment of normal operation over 300 runs (Supporting Data Table S27) and the normal operation values of both cases. The simulator paper now reports the six district outage values over 300 sets and further values over 300 runs; `evcn monte-carlo` calculates them ([Monte Carlo analysis](MONTE_CARLO_ANALYSIS.md)). Its inputs include 300 records with one result per run, 6,300 daily records, the service summaries used in the paper, the Berlin 2030 energy records and the time steps of the original electrical replay. The Berlin normal values use the 2030 configuration with fourteen vehicle models and 70 analysed days. The earlier energy result with twelve vehicle models remains available only through the command `berlin-legacy-future-normal-energy`. The Berlin cells of Table 3 and the Berlin normal values need the Berlin case data.

The output contains unrounded values, the Table 3 LaTeX snippet, the normal operation values, statistical records and basic plots of these values in `plain_plots/`, drawn in the default Matplotlib style. After the calculation, separate checks compare all printed table cells and the full Monte Carlo matrices. The code that draws the manuscript's Figures 7 to 10 is not part of this release; the conceptual and case description Figures 1 to 6 stay with the manuscript's source.

### Preparing the display network tables from their source

The default input profile, `retained-exact`, requires every input file to match its original hash, including the original Sioux Falls display tables, which the datasets do not include. Rebuild the three display network tables with the dataset's Sioux Falls tool, which obtains the original Sioux Falls network files from their source, and add `--input-profile source-acquired-tntp-v1`:

```sh
evcn analyse-paper --paper simulator \
  --data-root /path/to/evcn_case_data/simulation_results/simulator \
  --input-profile source-acquired-tntp-v1 \
  --output /path/to/new_source_acquired_simulator_results \
  --check-reference
```

First run this tool, which the dataset supplies separately. This analysis command neither downloads the source files nor replaces missing inputs. The profile accepts only the three documented hashes of the rebuilt files, and their columns, row counts and all contents other than coordinates must match the originals. Every other input must still match its original hash.

The original layout code can give coordinates that differ in the last bit on different numerical libraries. The node and station coordinates rebuilt with the tool differ from the original layout by at most about `2e-16`; the link table is identical byte for byte. This optional profile affects only the display geometry. It does not change the physical simulation inputs, model settings, indicator calculations or the saved charging and travel results. Its reference check compares all numerical targets.

### Six district part without the Berlin data

The option `--case six-district` calculates the 15 six district cells of Table 3 with ten runs, the six district normal operation values and all Monte Carlo statistics from the six district case data alone. It checks the hashes of the 409 source and six district input files and leaves out the 73 Berlin inputs. Its Table 3 snippet, `table3_six_district.tex`, shows the Berlin cells as n/a. With `--check-reference` it compares the 15 cells and the three Monte Carlo files with the same reference values as the full calculation. The six district dataset does not contain the three display tables, so first rebuild them with the tool described above:

```sh
evcn analyse-paper --paper simulator --case six-district \
  --data-root /path/to/evcn_case_data/simulation_results/simulator \
  --input-profile source-acquired-tntp-v1 \
  --output /path/to/new_six_district_results \
  --check-reference
```

## Tipping Points paper

```sh
evcn analyse-paper --paper tipping-points \
  --data-root /path/to/evcn_case_data/simulation_results/tipping_points \
  --output /path/to/new_tipping_points_results \
  --check-reference
```

The original daily activity calculations cover all 180 combinations of location and duration. As in the original analysis, the command then keeps the 84 conditions shown in the paper and reproduces all 532 printed values in Tables 3 and 4. The outputs include the full arrays, the tables of these 84 conditions, recovery curves and the data for Figures 3 to 5, with basic plots of these values in `plain_plots/`. The plots use the default Matplotlib style; they do not reproduce the manuscript's figures.

These results come from the daily activity implementation used in that study; the command does not replace it with the chronological implementation of the simulator paper.

## Operational responses paper

```sh
evcn analyse-paper --paper operational-response \
  --data-root /path/to/evcn_case_data/simulation_results/operational_response/grid \
  --partial-data-root /path/to/evcn_case_data/simulation_results/operational_response/partial_charging \
  --output /path/to/new_operational_response_results \
  --check-reference
```

The grid part calculates all 112 Table 2 cells and the values of Figures 3 and 4. The partial charging part calculates all 320 Table 3 and Figure 5 means and keeps the individual values of all five seeds. The command then draws basic plots of these values in `plain_plots/`; the code that draws the manuscript's Figures 2 to 5 is not part of this release. The partial charging input directory contains the two original CSV files of per condition measurements. It does not contain a table of target means in place of these measurements.

If `--partial-data-root` is omitted, the command uses the `partial_charging` directory next to the supplied `grid` directory. The earlier single case examples and the separate partial charging calculation remain available through `evcn reproduce`; they cover less than this combined command.

## Output and verification

Every output directory must be new. The commands check the hashes of the required scientific files and do not change the supplied inputs. `PAPER_ANALYSIS_REPORT.json` records the scope and the input location and states that no new fleet runs took place. Each calculation also writes its original detailed reports and the hashes of its source files.

`--check-reference` reads the separately stored target values after the calculations. It never chooses scientific inputs or changes a result to match a target. All checks are numerical; this release does not compare figure images. The commands leave the system HOME directory unchanged.

The source ZIP includes the results dashboard; its six district map shows the district outlines, and `evcn dashboard-map` adds the roads, charging stations, homes, workplaces and shops, with the roads from the user's own copy of the Sioux Falls files. The wheel supplies the command line software and these analysis resources, but not the dashboard. New simulations remain possible through the matching run examples, each with its own population, network, routing and configuration contracts. Analysis of saved results and new simulations have separate execution and verification records.
