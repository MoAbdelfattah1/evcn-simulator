<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/evcn-simulator-banner-dark.svg"><img alt="EVCN-Simulator" src="docs/assets/evcn-simulator-banner-light.svg" width="100%"></picture>

# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/evcn-simulator-symbol-dark.svg"><img alt="" src="docs/assets/evcn-simulator-symbol-light.svg" width="40" height="40" align="absmiddle"></picture> EVCN-Simulator

[![Licence: GPL-3.0-or-later](https://img.shields.io/badge/licence-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.24664738-blue.svg)](https://doi.org/10.5281/zenodo.24664738)
[![ORCID](https://img.shields.io/badge/ORCID-0009--0007--9188--9923-A6CE39.svg)](https://orcid.org/0009-0007-9188-9923)

EVCN-Simulator models electric vehicles as they travel, choose charging locations, wait and charge. The simulator passes the charging demand to power flow calculations, so that users can study station use, driver service, voltage and thermal loading in normal operation and during power outages.

The simulator follows each vehicle and its driver through their daily activities over several simulated days. Battery states, journeys and charging history carry over from one day to the next, so one run follows a power outage and the recovery after power returns, and a matched normal operation run serves as the comparison. Users choose the vehicle population, road network, charging infrastructure, electrical network, driver response to an outage, optional grid controls and partial charging, and the location, start and duration of an outage.

This repository contains the source code, a results dashboard that runs offline in a web browser, examples for a case with six urban districts and for Berlin, and commands that recalculate the results of the associated papers from saved simulation results. EVCN-Simulator version 1.0.0 is archived on Zenodo at https://doi.org/10.5281/zenodo.24664738.

## Contents

- [Start here](#start-here)
- [What the simulator represents](#what-the-simulator-represents)
- [Simulation workflow](#simulation-workflow)
- [Install and run](#install-and-run)
- [Dashboard](#dashboard)
- [Included case examples](#included-case-examples)
- [Outputs](#outputs)
- [Recalculate the paper results](#recalculate-the-paper-results)
- [Adapting the simulator](#adapting-the-simulator)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Citation](#citation)
- [Licences](#licences)

## Start here

| Goal | Guide |
|---|---|
| Install EVCN-Simulator and run the first commands | [Installation](docs/INSTALLATION.md) |
| Look at saved results in a web browser | [Results dashboard](evcn_dashboard/README.md) |
| Choose and run a case example | [Examples and settings](docs/SAVED_STUDIES.md) |
| Recalculate the results of the papers | [Recalculating all paper results](docs/COMPLETE_PAPER_ANALYSES.md) and [Reproducing the paper results](docs/REPRODUCING_RESULTS.md) |
| Prepare your own population, road network or electrical network | [Using your own input data](docs/OWN_INPUTS.md) and [Network input format](docs/NETWORK_INPUT_FORMAT.md) |
| Change model choices or find a calculation in the code | [Model options](docs/MODEL_OPTIONS.md) and [Code map](docs/CODE_MAP.md) |
| Solve installation, dashboard, input or run problems | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| Check the installed engine and read the known documentation errors | [Verification](VERIFICATION.md) and [Known issues](docs/KNOWN_ISSUES.md) |

## What the simulator represents

EVCN-Simulator brings together the parts of an electric vehicle charging network that studies often treat separately:

- **Vehicle agents:** each EV has a vehicle model with its battery capacity, energy use and charging curve, a state of charge, and access to home or workplace charging.
- **Daily travel:** activity plans set where each vehicle drives, when it parks and when it can charge.
- **Charging decisions:** drivers keep the energy needed for their planned trips and use home and workplace charging before public charging. State of charge, parking time and charging cost set the probability that a driver seeks public charging.
- **Public charging stations:** each station has a location, a number of charging points and a queue. Free points, the queue, the parking time and the driver's choice to wait or search again decide the service a driver receives.
- **Road and power networks:** vehicles move on the road network, and each charging location belongs to a node of the electrical network, where its charging demand joins the other demand in the power flow calculation.
- **Power outages:** an outage removes charging at the chosen locations for its duration, while roads stay usable; when power returns, battery states, journeys and charging history continue. Routine, precautionary and mixed driver responses change how drivers notice the outage, when they decide to charge and how they search and retry.
- **Grid controls and partial charging:** optional relay tripping, load shedding and partial charging.
- **Indicators and records:** connection reliability, waiting time, utilisation factor, nodal voltage deviation and thermal loading ratio, with the event records behind them.

## Simulation workflow

Each run starts from a vehicle population, a road network, charging stations, an electrical network and a configuration that sets the simulated days, the warm up days, the driver response and any outage. The vehicles make their daily trips and consider charging as their state of charge, destination, parking time and access to chargers change. A public charging request starts a charging session or joins the station queue, and its demand enters the power flow calculation of the electrical network. The simulator updates vehicles, queues, charging sessions and grid conditions before each time step, so the effects of an outage remain visible after power returns. A matched normal operation run with the same inputs provides the reference for each outage run.

## Install and run

### Install

EVCN-Simulator needs Python 3.11. In the unpacked source folder:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

### First commands

These commands need no input data. They list the case examples, show the settings of one example and check that the installed engine files are unchanged:

```bash
evcn profiles
evcn show --profile six-district-outage-routine
evcn verify
```

Without installation, `python3.11 evcn.py` works the same way once the packages in `requirements.txt` are installed. The software contains no input data. The six district dataset (https://doi.org/10.5281/zenodo.24664742) and the Berlin dataset (https://doi.org/10.5281/zenodo.24664744) hold the settings and simulation results of both cases, and the Supporting Data document (https://doi.org/10.14279/depositonce-27050) explains how the inputs were prepared.

### Run a case example

The six district examples cover normal operation and a 31 hour outage in the residential district D4 with three driver responses: routine, precautionary and mixed. The Berlin examples cover normal operation and a 31.2 hour outage in Köpenick with the same three responses, and the 2030 configuration has its own normal operation example. [Examples and settings](docs/SAVED_STUDIES.md) lists all of them.

Keep the input data separate from the software and choose a new output folder:

```bash
python evcn.py run --profile six-district-normal --dataset-root /path/to/six-district-data --output /path/to/new-normal-run
python evcn.py run --profile berlin-present-day-outage-routine --dataset-root /path/to/berlin-data --shared-dataset-root /path/to/six-district-data --output /path/to/new-berlin-run
```

A new simulation needs the vehicle population, the road and electrical network tables and the source tables of the case. [Using your own input data](docs/OWN_INPUTS.md) describes these files and how they fit together.

### Check the installation

A small example follows 20 drivers for one day:

```bash
python evcn.py profiles --include-install-check
python evcn.py run --profile installation-check --data-root /path/to/data --output /path/to/new-installation-check
```

It checks that the software runs; it does not reproduce a paper result. The first run builds a route cache and can take longer than the small example suggests.

## Dashboard

Open the [results dashboard](evcn_dashboard/index.html) in a web browser. It shows saved results of the six district and Berlin cases and runs offline without installation. The six district map shows the district outlines. Its roads come from the Sioux Falls test network, which the software does not include: after you place the Sioux Falls files in the six district dataset with its source acquisition tool, `python evcn.py dashboard-map --dataset-root evcn_case_data/six_district` adds the roads, charging stations, homes, workplaces and shops to the map, with the roads from your own copy (see `THIRD_PARTY_NOTICES.md`). The [dashboard guide](evcn_dashboard/README.md) explains its settings, indicators and sources.

### Six district case

![The results dashboard during and after the 31 hour outage of district D4 in the six district case](docs/images/evcn-dashboard-six-district-d4-31h.gif)

The 31 hour outage of the residential district D4 with the routine driver response, from 12:00 on Monday to the end of Thursday. The curves show the increase in utilisation factor and the change in connection reliability in the most affected district with power; the map shows the additional public charging sessions per charging point, with the roads, charging stations, homes, workplaces and shops that `evcn dashboard-map` adds to the map. Each curve is the mean of 10 simulations.

### Berlin

![The results dashboard during and after the 31.2 hour Köpenick outage in Berlin](docs/images/evcn-dashboard-berlin-koepenick-31p2h.gif)

The 31.2 hour Köpenick outage with the present day fleet of 65,719 EVs, from 14:10 on Monday to the end of Thursday. The curves cover the 13 planning areas around the outage area; the map shows the increase in utilisation factor in each planning area. Each curve is the mean of 10 simulations.

## Included case examples

The software includes examples for two cases. The six district case couples the Sioux Falls road network with the six bus Roy Billinton Test System, with 35,000 EVs and 1,600 public charging points at 228 stations. The Berlin case covers the city with 65,719 EVs today and 168,595 EVs in 2030.

| Example | What it runs |
|---|---|
| `six-district-normal` | normal operation, six district case |
| `six-district-outage-routine`, `six-district-outage-mixed`, `six-district-outage-precautionary` | 31 hour outage in district D4 from 12:00, with each driver response |
| `berlin-present-day-normal` | normal operation, Berlin today |
| `berlin-present-day-outage-routine`, `berlin-present-day-outage-mixed`, `berlin-present-day-outage-precautionary` | 31.2 hour Köpenick outage from 14:10, with each driver response |
| `berlin-future-normal` | normal operation, Berlin 2030 |
| `installation-check` | 20 drivers for one day, to check the installation |

`evcn show --profile NAME` shows the number of drivers, the simulated days, the outage and the grid settings of an example.

## Outputs

A run writes its results and a run record to the output folder you choose. The case examples above also create a `derived_results/` folder with the charging attempts, the stranded vehicles, the charging sessions, the utilisation of served requests and `service_indicators.csv`, which holds connection reliability and waiting time. The main output folder keeps the engine outputs unchanged. The run record holds the settings, the random seed and the checksums of the source files and inputs. The run works on copies of the inputs, so the supplied datasets stay unchanged. [Recording and measurement](docs/RECORDING_AND_MEASUREMENT.md) defines these indicators and describes `evcn replay-grid`, which repeats the electrical calculation of a finished six district run.

## Recalculate the paper results

`evcn analyse-paper` recalculates the values behind the tables and figures of the simulator, tipping points and operational responses papers from the simulation results in the datasets, and draws simple plots of these values. With `--check-reference` it compares them with the published values. It starts no simulation. It needs the Sioux Falls display tables, which the datasets do not include: rebuild them with the source acquisition tool of the six district dataset and add `--input-profile source-acquired-tntp-v1`. The tool downloads the Sioux Falls network files from Transportation Networks for Research (Transportation Networks for Research Core Team, Transportation Networks for Research, Sioux Falls benchmark data repository, https://github.com/bstabler/TransportationNetworks/tree/master/SiouxFalls). The Berlin values of the simulator paper need the Berlin dataset; `--case six-district` recalculates the six district part of that paper without it. For the six district case, `analyse-paper` gives the Table 3 cells and normal operation values of the earlier analysis with ten runs; `evcn monte-carlo` recalculates the values over 300 runs that the paper now reports, from the saved results of each run ([Monte Carlo analysis](docs/MONTE_CARLO_ANALYSIS.md)). [Paper analyses](docs/COMPLETE_PAPER_ANALYSES.md) gives the three commands, the dataset folders and the required packages.

The source ZIP includes the dashboard. The installable Python package (wheel) contains the command line software and the analysis files, but not the dashboard.

### Rerun the simulations behind a paper result

`reproduce` prepares and runs the simulations behind single paper results with the code and settings that produced them. List the comparisons:

```bash
python evcn.py reproduce --list
```

They cover a normal and outage pair with daily activity plans, four grid control settings for one seed, partial charging for the same outage, and the means of the three driver responses over ten matched seeds in each case. [Reproducing the paper results](docs/REPRODUCING_RESULTS.md) gives the target, runs, seeds, inputs and expected values of each comparison.

```bash
python evcn.py reproduce --example daily-outage-comparison --dataset-root /path/to/six-district-data --output /path/to/new-comparison --prepare-only
```

`--prepare-only` creates the run folders without simulating; leave it out to run the comparison. `simulator-response-means` recalculates the routine, precautionary and mixed means of the earlier ten seed analysis of the simulator paper from forty matching runs, either saved or new; [Reported Simulator mean](docs/SIMULATOR_REPORTED_MEAN.md) explains both routes.

### Further analyses

Further examples recalculate the Berlin response means (`simulator-berlin-response-means`), the Operational Response results from the results of each condition (`daily-operational-reported-mean`, `daily-operational-reported-execution`, `daily-operational-complete-paper-means`) and the Berlin 2030 normal charging energy (`berlin-2030-normal-energy`, and the earlier result `berlin-legacy-future-normal-energy`). [Documentation](#documentation) lists the guide for each.

## Adapting the simulator

The case examples can serve as templates for another study area. A new study area needs its own vehicle population, activity plans, charging stations, road network, electrical network and the links between charging locations and electrical nodes. [Using your own input data](docs/OWN_INPUTS.md) describes these files, and `python evcn.py inspect-network` checks a prepared network without changing it.

To run your own settings, supply one JSON or YAML configuration:

```bash
python evcn.py run --configuration my-settings.json --method chronological-shared-sites --dataset-root /path/to/six-district-data --output /path/to/new-experiment
```

[Model options](docs/MODEL_OPTIONS.md) describes the choices for travel and charging, private charging and station choice. To reproduce a paper value, use the settings, inputs and analysis that the paper used; [Verification](VERIFICATION.md) gives the technical details. [Code map](docs/CODE_MAP.md) links the commands to the vehicle, charging, queue and electrical calculations, and [Network input format](docs/NETWORK_INPUT_FORMAT.md) gives the required tables and their checks. A new network needs matching travel and electrical links as well as a road graph.

## Project layout

| Path | Contents |
|---|---|
| `evcn.py` | Entry point for a source checkout; the same commands as the installed `evcn` |
| `evcn_release/` | Command interface, preparation of run folders, runs, result comparisons, result records, electrical replay and paper analyses |
| `evcn_release/result_metrics/` | Indicator, recovery and mean calculations |
| `evcn_release/resources/runtime_bases/`, `runtime_overlays/` | The engine versions that produced the paper results; every file is checked against its stored SHA256 before use |
| `evcn_release/resources/study_configs/`, `examples/`, `profiles.json` | Case examples and their settings |
| `evcn_dashboard/` | Results dashboard; open `index.html` in a web browser |
| `docs/` | Guides, listed under [Documentation](#documentation) |
| `tests/` | Automated checks |
| `VERIFICATION.md`, `REPRODUCTION_STATUS.md`, `RELEASE_NOTES.md` | Checks, reproduction scope and release notes |
| `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.github/` | How to contribute, the code of conduct and the issue and pull request templates |
| `LICENSE`, `COPYRIGHT`, `THIRD_PARTY_NOTICES.md`, `CITATION.cff`, `.zenodo.json`, `SHA256SUMS.txt` | Licence, notices, citation metadata and checksums |

## Documentation

- [Installation](docs/INSTALLATION.md): the Python environment, the package versions used in the checks and the first commands.
- [Results dashboard](evcn_dashboard/README.md): what the dashboard shows, how to open it and where its data come from.
- [Examples and settings](docs/SAVED_STUDIES.md): the case examples and the paper result comparisons.
- [Model options](docs/MODEL_OPTIONS.md): the calculation methods and the modelling options.
- [Code layout](docs/IMPLEMENTATION_LAYOUT.md) and [Code map](docs/CODE_MAP.md): where the travel, charging, queue and electrical calculations are in the code.
- [Recording and measurement](docs/RECORDING_AND_MEASUREMENT.md): the result files a run writes and how the indicators are calculated from them.
- [Indicator and recovery rules](docs/INDICATOR_AND_RECOVERY_RULES.md): how the analysis commands calculate the indicators and recovery times.
- [Using your own input data](docs/OWN_INPUTS.md) and [Network input format](docs/NETWORK_INPUT_FORMAT.md): the required inputs, their columns and how they fit together.
- [Reproducing the paper results](docs/REPRODUCING_RESULTS.md): the target, runs, seeds, inputs and expected values of each comparison.
- [Recalculating all paper results](docs/COMPLETE_PAPER_ANALYSES.md): the three `analyse-paper` commands, their dataset folders and what the checks cover.
- [Monte Carlo analysis](docs/MONTE_CARLO_ANALYSIS.md): the values of the simulator paper over 300 runs, their confidence intervals, the uncertainty by number of runs and the seeds of these runs.
- [Reported Simulator mean](docs/SIMULATOR_REPORTED_MEAN.md), [Berlin reported response means](docs/BERLIN_REPORTED_MEAN.md), [Berlin 2030 normal charging energy](docs/BERLIN_2030_NORMAL_ENERGY.md) and [Berlin future normal energy reference](docs/NORMAL_ENERGY_REFERENCE.md): the means and energy results of the simulator paper.
- [Reproduce the reported five seed comparison](docs/OPERATIONAL_REPORTED_MEAN.md), [Original runs to the reported comparison](docs/OPERATIONAL_REPORTED_EXECUTION.md), [All operational responses paper means](docs/OPERATIONAL_COMPLETE_PAPER_MEANS.md) and [Two conditions without an external shedding schedule](docs/HISTORICAL_INPUT_STATES.md): the analyses of the operational responses paper.
- [Troubleshooting](docs/TROUBLESHOOTING.md): checks for installation, dashboard, input and run problems.
- [Reproduction scope](REPRODUCTION_STATUS.md), [Verification](VERIFICATION.md) and [Known issues](docs/KNOWN_ISSUES.md): what the checks cover and the documentation errors found after the engine files were fixed.
- [Licence conditions](docs/LICENCE_STATUS.md) and [Third party notices](THIRD_PARTY_NOTICES.md): the licences of the code, the bundled components and the data.
- [Contributing](CONTRIBUTING.md) and [Release notes](RELEASE_NOTES.md).

## Citation

Please cite the software version you used. `CITATION.cff` holds this citation; GitHub reads it and shows a "Cite this repository" button.

> Abdelfattah, M. (2026). *EVCN-Simulator: An Agent Based Simulator for Electric Vehicle Charging Networks under Power Outages* (Version 1.0.0) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.24664738

If you use the case data, please also cite the dataset you used and the Supporting Data document:

> Abdelfattah, M. (2026). *Six district electric vehicle charging network: case inputs and simulation results* (Version 1.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.24664742

> Abdelfattah, M. (2026). *Berlin electric vehicle charging networks: case inputs and simulation results* (Version 1.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.24664744

> Abdelfattah, M. (2026). *Electric Vehicle Charging Networks under Power Outages: Supporting Data for Coupled Traffic, Charging and Power Grid Simulation*. DepositOnce. https://doi.org/10.14279/depositonce-27050

```bibtex
@software{abdelfattah_evcn_simulator,
  author    = {Abdelfattah, Mohamed},
  title     = {{EVCN-Simulator}: An Agent Based Simulator for Electric Vehicle Charging Networks under Power Outages},
  version   = {1.0.0},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.24664738},
  url       = {https://doi.org/10.5281/zenodo.24664738}
}

@dataset{abdelfattah_six_district_data,
  author    = {Abdelfattah, Mohamed},
  title     = {Six district electric vehicle charging network: case inputs and simulation results},
  version   = {1.0},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.24664742},
  url       = {https://doi.org/10.5281/zenodo.24664742}
}

@dataset{abdelfattah_berlin_data,
  author    = {Abdelfattah, Mohamed},
  title     = {Berlin electric vehicle charging networks: case inputs and simulation results},
  version   = {1.0},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.24664744},
  url       = {https://doi.org/10.5281/zenodo.24664744}
}

@misc{abdelfattah_supporting_data,
  author    = {Abdelfattah, Mohamed},
  title     = {Electric Vehicle Charging Networks under Power Outages: Supporting Data for Coupled Traffic, Charging and Power Grid Simulation},
  year      = {2026},
  publisher = {DepositOnce},
  doi       = {10.14279/depositonce-27050},
  url       = {https://doi.org/10.14279/depositonce-27050}
}
```

### Papers

The methods and results are described in:

- Mohamed Abdelfattah and Timo Hartmann. *Agent Based Simulation of Electric Vehicle Charging Network Resilience under Different Driver Responses to Large Scale Power Outages*. DepositOnce, 2026. https://doi.org/10.14279/depositonce-27051
- Mohamed Abdelfattah and Timo Hartmann. *Tipping Points of Urban Electric Vehicle Charging Networks under Large Scale Power Outages of Different Durations and Locations*. DepositOnce, 2026. https://doi.org/10.14279/depositonce-27052
- Mohamed Abdelfattah and Timo Hartmann. *Operational Responses to Large Scale Power Outages of Different Durations and Locations in Urban Electric Vehicle Charging Networks*. DepositOnce, 2026. https://doi.org/10.14279/depositonce-27053

## Licences

EVCN-Simulator is released under the GNU General Public License version 3 or any later version (GPL-3.0-or-later, see `LICENSE`). Bundled third party components keep their own notices (see `THIRD_PARTY_NOTICES.md`). The licence does not cover input data; the case datasets state their own terms. The author's own material in the two case datasets and the Supporting Data document is licensed under the Creative Commons Attribution 4.0 International licence (CC BY 4.0). Source data keep the licences and attribution requirements of their providers; [Licence conditions](docs/LICENCE_STATUS.md) and the dataset records name them.
