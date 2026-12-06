# Code map

Start with `evcn.py` for a source checkout, or the installed `evcn` command. Both call `evcn_release/cli.py`.

## Preparing and starting a run

| File | Responsibility |
|---|---|
| `evcn_release/cli.py` | Read settings, apply explicit options, prepare a separate workspace and save its configuration and input hashes. |
| `evcn_release/input_layout.py` | Map the supplied dataset to the required relative input paths. |
| `evcn_release/runtime.py` | Assemble the source and rule files of the chosen implementation and check them against their full manifest. |
| `evcn_release/worker.py` | Import and execute that calculation in a separate interpreter. |
| `evcn_release/reproduction.py` | Prepare, run or measure a paper result comparison with fixed settings and reference values. |
| `evcn_release/network_inputs.py` | Inspect the structure and linked IDs of prepared road/station tables without changing them. |

## Scientific calculations

The scientific code is in `evcn_release/resources/runtime_bases/<family>/src/evcn/`; its default rules are in the adjacent `config/` directory. The three families provide chronological calculation with shared private charging capacities, chronological calculation with individual private charging, and daily activity calculation. The example selects the matching family automatically.

`runtime_overlays/` contains the full versions of the files that differ in particular implementations. `runtime_specs.json` states how those files are assembled. This way of storing the files does not make different calculations numerically equivalent. Public model options switch between implemented rules; the implementation choice picks the source code itself.

| Scientific module | Responsibility |
|---|---|
| `agents/ev_agent.py`, `agents/population.py`, `agents/trip_chain.py` | Vehicle/driver state, population inputs and activity/travel choices. |
| `simulation/master.py` | Organise the calculation over several days, with its inputs, outputs and metadata. |
| `simulation/agent_day.py` | EV activity, travel, charging and response decisions. |
| `simulation/causal_driver.py` | Connect driver decisions to chronological execution where that method is used. |
| `simulation/causal_runtime.py` | Advance the shared chronological clock, queues and charging sessions. |
| `simulation/causal_grid.py`, `simulation/interval_causal_grid.py` | Electrical coupling and controls in the corresponding chronological implementation. |
| `simulation/outage.py`, `simulation/outage_response.py` | Scheduled availability and specified driver responses. |
| `charging/` | Charging eligibility, willingness, hierarchy, station choice and charging curves. |
| `network/`, `case_studies/` | Road representation, electrical case construction, power flow and case adapters. |
| `queuing/` | Station queues and related service calculations. |
| `qos/`, `analysis/` | Indicator calculations and output aggregation. |

Daily activity calculations keep their own scheduling and grid routines. Their configurations are not passed through the chronological kernel. Each reproduction example fixes the source, input data, settings and analysis together.

## Run directory contents

A new output directory contains `runtime/` (copies of the code, rules and inputs the run uses), `input_configuration.json`, `input_manifest.json`, `execution_record.json` and `results/`. The result metadata store the configuration the engine actually used and the hashes of its outputs. Settings that change numerical behaviour must be explicit; an output directory or human readable example name does not choose a model rule.

See [Model options](MODEL_OPTIONS.md), [Inputs](OWN_INPUTS.md), [Reproducing the paper results](REPRODUCING_RESULTS.md) and [Verification](../VERIFICATION.md).

## Observation and electrical analysis

`evcn_release/recording.py` creates the derived records after the engine run has finished. The unchanged episode algorithm is in `evcn_release/result_metrics/charging_episodes.py`. These modules read the finished event files; they do not move vehicles, request charging or solve the grid. `grid_replay_worker.py` performs the separate six district electrical replay from the stored interval loads, in a separate matching runtime. The command interface names the derived directory and lists the source and input hashes in its manifests.

`result_metrics/simulator_service.py` contains the full service rule of the simulator paper figures: queue and rerouting waits of charging events, charging observations with zero wait, unsuccessful search before depletion, towing, and first attempt success counts for each step. It automatically writes `service_indicators.csv`, the main service output. The paired `measure-service` command states explicitly whether the reporting steps are aligned to the clock or to the outage onset.
