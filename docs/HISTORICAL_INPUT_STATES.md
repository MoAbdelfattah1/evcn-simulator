# Two operational response conditions without an external shedding schedule

Two Operational Response configurations set `shed_schedule_source: null` explicitly: `s42-d4d6-c100-on` and `s42-d3d4d5-c100-on`. Their original logs show that reading the declared external schedule failed with `FileNotFoundError [Errno 2]`. The original loader therefore assigned no external schedule, and the driver calculation used no external schedule windows.

The null setting reproduces that state without depending on a file path of the original machine. It does not disable calculated load shedding or relay tripping: both original grid control flags and their operation during the run remain as configured. The software creates no empty input file and uses no simulation output in place of the historical input.

This is an explicit change to the configuration, so the original and portable configurations are not identical byte for byte. `evcn_release/resources/historical_schedule_states.json` and the ensemble manifest record separately the hashes of the original saved configuration and settings, the declared reference, the original logs and warnings, and the portable settings. Every other active setting of the case stays unchanged.

## Source code and input checks

The command accepts only the original scientific settings documented by the original records, their earlier disabled descriptors and the matching portable settings. These settings require the original implementation `daily-activities-controls-historical` and the original dataset of that source. Before creating a workspace for one of these two cases, the command checks all five original input hashes, including the hash of the saved K=30 station path cache. It rejects an added nonempty external schedule, a reactivated historical reference, an unknown disabled descriptor or a different implementation.

For example, from the source distribution:

```bash
python -m evcn_release run --configuration evcn_release/resources/operational_reported_execution/configurations/s42-d4d6-c100-on.json --execution-setup daily-activities-controls-historical --dataset-root /path/to/complete-operational-inputs --output /path/to/new-d4d6-run
```

The configuration keeps 35,000 EVs, seed 42, nine days including warm up, the 24 hour outage and both grid controls. The data contract must point to the original station path cache of the historical implementation; another cache with the same graph fingerprint is not interchangeable.

Preparing or running these conditions on their own or within the fixed set of 125 runs applies the same schedule and input checks. Matching original raw results remain valid inputs to `daily-operational-reported-execution --results-map`; their analysis does not activate or recreate the old external path. The command for all 320 means is a separate, unchanged calculation from the original per condition measurements. Neither route claims a new simulation set of all 125 conditions.
