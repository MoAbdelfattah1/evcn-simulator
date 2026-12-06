# Using your own input data

A case requires linked travel, vehicle, charging and power inputs. Keep these datasets in a separate directory from the software.

```text
data/
  sources/                  source tables read by the selected rules
  population_cache/         driver/vehicle/activity CSV files
  network_cache.../         road graph, districts/areas and station tables
  power_profiles/           case-specific non-EV load profiles, if used
  berlin/                   case-specific proxy-grid JSON, if used
  exact_road/               exact road-access data, if the selected case requires it
  station_path_cache/       optional matching precomputed routes
```

Use `--data-root` to name the `data/` directory itself. For the prepared six district or Berlin inputs, use `--dataset-root` instead: the adapter reads `INPUT_PATH_CONTRACT.json` and places the files the run needs at the paths the unchanged engine expects inside the run workspace. A Berlin package also uses `--shared-dataset-root` for compatible source tables from the six district inputs. The source tables of the current calculations and of the daily activity calculations stay separate. The software never silently combines or swaps alternative connector or network representations. Each example keeps its original relative file names. Input hashes matter: the same file name, population size or charger count alone does not show that a replacement dataset reproduces the original result.

For a new case, start with a copy of an appropriate saved JSON configuration. Point its `population_cache`, network cache, source tables and grid and load profile inputs to matching `data/...` paths. Supply all required columns and links between people, home/work/activity locations, stations and grid nodes. Use `check` to see which referenced paths exist before creating a run workspace.

A population CSV includes the driver and vehicle fields that the chosen calculation reads. Curve based vehicle execution requires model names matching the supplied vehicle/charging curve tables. Finite private sites require the existing site identifiers and capacity columns in the population inputs; a home access percentage alone does not create shared physical sites.

The road builders support the synthetic benchmark construction and the Berlin adaptation. The grid layer has additional configured alternatives. For a different road network, use the documented cache/table format. For a different city, prepare the current cache/table contract or extend and test an adapter explicitly; do not assume that renaming a source is sufficient.

[Network input format](NETWORK_INPUT_FORMAT.md) lists all road and station columns, units and relationships. Check a prepared cache without modifying it:

```bash
python evcn.py inspect-network --network-directory /path/to/network-cache
```

Add `--population /path/to/population.csv` to check its home/work road node references. This structural check is not a general importer. The existing loading routes are the six district construction/cache and Berlin adaptation; another prepared network needs an explicit compatible loading route and electrical mapping.

`check` reports file availability; it is not calibration, scientific validation or proof that the records are mutually consistent. `validate` invokes a separate engine validation entry point only where the chosen calculation provides one. `run` invokes that implementation in its own interpreter and workspace.

Never place results in the input data directory. The interface refuses overlapping data/output locations and nonempty run directories. It copies required inputs rather than symlinking them, so a cache rebuild cannot alter the supplied originals.

To reproduce a study, use the documented `--execution-setup` with `--configuration`; see Verification for the technical mapping. Runtime defaults and rule files are included. A new case supplies its own case specific settings and input data.

## All inputs and the published datasets

The input contracts identify all inputs of each case. The published case datasets do not contain every input group, because some inputs are not entirely the author's own work; their README files list the missing groups and their sources. Users can prepare all inputs following the Supporting Data document. Keep the documented file hashes when you assemble compatible inputs.

## Input variants for different source versions

A dataset binding may include `include_implementations` or `exclude_implementations`, each a list of implementation keys of the original engine versions in `runtime_specs.json`. These fields choose a particular fixed input variant when different engine versions need different files at the same engine path. Bindings without these fields behave as before.

The operational response ensemble uses this mechanism for its original station path caches. Each source family keeps its own cache path and SHA-256 hash; the preparation command checks the bytes of the chosen cache file. These caches are distinct from the ordinary all pairs shortest path table.
