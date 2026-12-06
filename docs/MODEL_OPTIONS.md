# Model options

Choose a calculation method for travel and charging that is compatible with the case and its input data.

| Method | Representation |
|---|---|
| `chronological-shared-sites` | Chronological travel and charging, with private site capacity read from the population inputs. Site identifiers, connectors and power limits define sharing. |
| `chronological-individual-sites` | Chronological travel and charging with individual private charging access. |
| `daily-activity` | Travel and charging calculated by daily activities, with its associated time aggregation. |

Each example uses its documented calculation method. For a new experiment, supply the appropriate method and numerical settings. [Verification](../VERIFICATION.md) gives the source and execution details for reproducing a study.

## Named modelling options

The chronological model provides the following choices. A JSON or YAML file passed with `--model-options` selects them by descriptive names:

| Public option | Values | Meaning |
|---|---|---|
| `private_charging_decision` | `threshold`, `fuzzy_willingness` | Charge at home/work when the physical and battery level conditions are met, or include fuzzy willingness in that decision. The threshold option uses the configured workplace battery trigger. |
| `anticipate_later_home_charging` | `true`, `false` | Defer voluntary public charging when a later home charge can meet the projected need, or allow public charging without that deferral. |
| `post_response_queue_patience` | `persistent_soc_bands`, `response_window_only` | Continue patience based on the state of charge for reacting drivers in the specified lower battery bands after the response window, or restrict that rule to the response window. |
| `public_station_choice` | `occupancy_aware`, `nearest_drive_time` | Existing station selectors within the drive to station access routine. This option requires explicit `causal_access_mode: free`; an incompatible saved access routine is refused rather than silently ignored. |

For example, a new experiment can supply:

```json
{
  "private_charging_decision": "threshold",
  "anticipate_later_home_charging": true
}
```

```bash
python evcn.py show --profile six-district-normal --model-options my-model-options.json
python evcn.py run --profile six-district-normal --model-options my-model-options.json --data-root /path/to/data --output /path/to/new-experiment
```

The interface translates these labels to configuration settings. It does not change the underlying equations, infer missing input data, select a calibrated setting, or claim that every combination has been assessed. Any explicit option changes the reproduction label to a modified experiment. The full configuration that the run actually uses is saved in the new run directory.

Use `show --raw` to inspect the full configuration. To reproduce a study, use the documented execution setup (`--execution-setup`) and settings described in Verification.

Relay protection and load shedding are specified independently in `grid_reactive`, using `relay_trip_enabled` and `load_shedding_enabled`. Partial charging has two existing settings: `charging_policy.partial_charge_alpha` for the outage public charge fraction, and the `partial_charging` block for a requested energy cap with its own activation window. The reproduction examples use the latter. These settings can be supplied in an external configuration. The catalogue lists the case examples, the paper result comparisons and the separate installation check.

## Understand the kinds of settings

A configuration describes the full experiment: inputs, vehicle population, simulation horizon, seed, outage, response and model settings. A switch is one setting within that description. The implementation choice picks the calculation code itself; a daily activity calculation is not converted into chronological execution by changing an outage or control flag. The reproduction examples set their required implementation and settings together.

## Grid representation and controls

The following are distinct choices. Availability depends on the chosen implementation; do not transfer a setting between calculations solely because the key has the same name.

| Setting | Meaning | Availability |
|---|---|---|
| `outage.enabled`, affected districts, onset and duration | The scheduled loss of charging supply defining the scenario. | All example families, with their matching electrical representation. |
| `power.district_disconnection_mode`: `remove_bus` / `disconnect_load` | Remove the affected bus and associated equipment, or disconnect the district load while keeping the upstream bus and connections. | The two chronological source families; daily reference calculations keep their original bus removal routine. |
| `power.dispatch_basis`: `total_load` / `connected_load` | Calculate proportional generation dispatch against total scenario demand or demand still connected. | Chronological calculations; the daily reference routines keep their original dispatch calculation. |
| `grid_reactive.relay_trip_enabled` | Activate relay tripping under the configured loading and persistence rule. | Matching chronological and daily control calculations; use each example's original settings. |
| `grid_reactive.load_shedding_enabled` | Activate the configured load shedding control triggered by overload. | Matching chronological and daily control calculations. This is separate from scheduled outages and emergency handling when the AC power flow does not converge. |
| `grid_reactive.emergency_shed_mode`: `district` / `stepwise` | Shed whole district loads or progressively shed modelled load/charging groups during emergency voltage related handling. | The chronological source with shared private sites; default `district`. |
| `grid_reactive.emergency_shed_step_fraction`, `emergency_shed_max_steps` | Fraction per emergency step and number of steps before escalation; defaults 0.05 and 5. | Chronological source with shared private sites in `stepwise` mode. The groups are a model representation, not measured feeder topology. |
| `grid_reactive.undervoltage_load_shedding_enabled` | Activate the separately configured undervoltage threshold and delay rule. | Chronological source with shared private sites; default off. |
| `charging_policy.partial_charge_alpha` | Upper fraction applied to qualifying public charging during an active outage. | Calculations that implement this policy; keep the eligibility rules of the chosen implementation. |
| `partial_charging.enabled`, `cap_percent`, `active_window`, `awareness_lag_h` | Cap a fraction of the requested top up energy during the configured window, after the awareness lag. | The daily control examples use 60%, the outage window and a one hour lag. This does not rename the separate `partial_charge_alpha` rule. |

In the chronological source with shared private sites, emergency load shedding following an unsolved AC power flow remains active independently of the ordinary `load_shedding_enabled` flag. Therefore two disabled relay/overload control flags do not mean that every grid response is disabled. Other source families have their own electrical routines; the source mapping in the reproduction guide identifies which one is used.

The supplied chronological six district examples use `disconnect_load` and `connected_load`. The daily activity result examples use their original bus removal and dispatch routines. These are explicit model representations, not claims that either one reproduces an actual distribution network.



## Recording and measurement policy

The supplied six district and Berlin examples with shared private charging sites use the chronological source code and automatically create `derived_results/`, a folder of records derived from the run outputs. `--recording-policy station-attempts` produces these derived records; `--recording-policy raw` keeps the original output convention. This changes only how results are saved and measured, not travel, charging, energy or electrical dynamics. Older daily activity and individual private charging examples keep their original records. See [Recording and measurement](RECORDING_AND_MEASUREMENT.md) for the rules, the charging willingness calculation used and the separate electrical replay.
