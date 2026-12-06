# Examples and settings

The case examples examine normal charging network operation and power outages under three driver responses. In the six district case, D4 is the largest residential district. The Berlin outage covers the Köpenick planning areas chosen for the case.

| Case | Normal operation | Outage examples |
|---|---|---|
| Six district case | `six-district-normal` | `six-district-outage-routine`, `six-district-outage-mixed`, `six-district-outage-precautionary`; 31 h in D4. |
| Berlin present day | `berlin-present-day-normal` | `berlin-present-day-outage-routine`, `berlin-present-day-outage-mixed`, `berlin-present-day-outage-precautionary`; 31.2 h in Köpenick. |
| Berlin 2030 | `berlin-future-normal` | Normal operation with the 2030 population and station inventory. |

Use `show --profile NAME` to inspect the driver count, simulation horizon, warm up, outage and grid settings. The configuration contains the numerical response settings. Each example selects its matching implementation automatically. These are configured cases; reproducing a particular reported number requires its matching source, inputs and analysis.

The separate `installation-check` follows 20 existing drivers for one day. List it with `profiles --include-install-check`. It checks execution and is not a paper result estimate. The previous `synthetic-*`, `berlin-*` and `small-example` command names remain accepted aliases. Renaming these commands does not change the scenario identifiers stored inside their configurations.

## Paper result comparisons

| Command name for `reproduce --example` | Comparison | Runs |
|---|---|---:|
| `daily-outage-comparison` | Normal operation and a 24 hour outage in D4; the utilisation and recovery values in the tipping point study. | 2 |
| `daily-grid-controls` | One seed under four grid control settings, with its matched normal reference. | 5 |
| `daily-partial-charging` | Charging requests limited to 60%, compared with full requests, with and without both grid controls; one matched normal reference. | 5 |
| `simulator-routine-mean` | Routine response mean in the full configuration of the six district case (35,000 EVs, 1,600 charging points); the ten original seeds, the original utilisation factor (UF) and service analysis, and a separate electrical replay in isolated area mode. | 20 |
| `simulator-mixed-mean` | Mixed response mean using the matching ten normal and ten outage seeds. | 20 |
| `simulator-precautionary-mean` | Precautionary response mean using the matching ten normal and ten outage seeds. | 20 |
| `simulator-response-means` | All three six district response means, sharing the ten normal results. | 40 |

[Reproducing the paper results](REPRODUCING_RESULTS.md) gives the target, seeds, input hashes, horizons and expected measurements. The two control comparisons share some runs; when they are measured through a results map, a normal result they share needs to exist only once.

For another configuration, use `run --configuration` with the matching method or execution setup. [Model options](MODEL_OPTIONS.md) explains how model choices differ from study settings. [Input preparation](OWN_INPUTS.md) describes the required datasets.

The six district and Berlin case examples use the chronological model with shared private charging sites and automatically derive their result records after each run. The Berlin case also keeps the two source files of the engine that produced its results; they cache charging eligibility information that does not change during a run. Earlier Berlin configurations with individual private charging remain available under their own explicit names. This choice of model code is separate from the scenario settings and from the recording policy applied after the run.

[Reported Simulator mean](SIMULATOR_REPORTED_MEAN.md) explains the combined results map of forty runs, the twenty run maps for each response, the target mean values and the stages derived automatically.

`simulator-berlin-response-means` has its own results map of forty runs and its own route for preparing the forty original configurations. It keeps Berlin’s own original area grouping and the electrical outputs saved from its runs; see [Berlin reported means](BERLIN_REPORTED_MEAN.md).

`daily-operational-reported-mean` starts from the original observations of each condition and reproduces the printed mean over five seeds. [Operational response reported mean](OPERATIONAL_REPORTED_MEAN.md) describes its input stage and the source code it is checked against.

`daily-operational-reported-execution` supplies the 120 outage configurations and five normal references behind this mean, with matching preparation and analysis of the raw results. It automatically keeps the routing inputs that belong to each source version. Use ordinary `run --configuration` for one condition, as shown in [Reproducing the paper results](REPRODUCING_RESULTS.md).
