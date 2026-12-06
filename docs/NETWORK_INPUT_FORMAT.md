# Network input format

A case that couples travel, charging and the power grid requires road, charging, population and activity, and electrical inputs linked by consistent identifiers. A road graph alone is not enough. This guide describes the prepared cache format of the six district case and points to the separate loading route for Berlin.

## Start from the six district example

The full six district inputs include `inputs/networks/six_district_1600/`, a full road and station cache, and separate tables for the relaxed variant (1,991 charging points) and for the reduced configuration. Use the input group that the example requires. Keep input files outside the software and outside the new output directory.

```text
network-cache/
  district_nodes.csv
  district_links.csv
  district_stations.csv
  district_centers.csv
  district_shortest_paths.csv
  all_pairs_shortest_paths.csv
  shortest_paths.pkl
  city_network.json
  network_summary.json
  network_cache_key.json       # newer cache builds identify their inputs here
```

## Tables and relationships

| Table | Meaning |
|---|---|
| `district_nodes.csv` | Unique integer road node ID, coordinates, area membership, activity/station attributes and construction metadata. A node can belong to more than one adjoining area. |
| `district_links.csv` | Directed links between existing road nodes. A reverse direction needs a separate row. The current DiGraph representation does not hold multiple parallel edges with the same ordered node pair. |
| `district_stations.csv` | Unique station ID, valid road node, area and number of charging points. The matching station configuration supplies or assigns the power ratings. |
| `district_centers.csv` | Valid representative road node for each area. |
| `all_pairs_shortest_paths.csv` | Distance and travel time lookup by road node pair. |
| `district_shortest_paths.csv` | Corresponding lookup between area centres. |

Distances are kilometres, travel times hours, capacities vehicles/hour and speeds kilometres/hour. Coordinates must have a documented reference system. The abstract benchmark geometry and Berlin's coordinate systems are case specific; do not assume that another city uses either one. Population home/work/activity locations and public stations must link to valid road nodes, and intended routes must be reachable.

The adjacent `network_table_schema.json` lists all columns consumed by this prepared representation. Original node and construction fields belong to this adapter format; they are not evidence that an arbitrary road network has been imported automatically.

## Electrical and population inputs

A case also needs electrical buses, lines and any transformers/generators, their ratings, non EV demand profiles and a mapping from charging demand/areas to the electrical representation. The six district example constructs its electrical case from configuration; the Berlin adapter reads its prepared proxy grid JSON and area/load mappings. A different city requires an explicit compatible mapping, not simply the same number of rows.

The population needs the vehicle, energy consumption and charging access fields required by its calculation. Shared private charging additionally needs physical site identifiers and capacity fields. A home access percentage alone does not define a shared charging site. External activity plans must use valid locations, units and time conventions.

## Inspect a prepared cache

```bash
python evcn.py inspect-network --network-directory /path/to/network-cache
python evcn.py inspect-network --network-directory /path/to/network-cache --population /path/to/population.csv
```

The command reads CSVs without modifying them. It checks required columns, unique node/station/link IDs, positive road quantities, referenced road nodes, station area membership and optional population home/work references. It reports weak road components. It does not read the binary path cache, prove full route reachability, validate the electrical model, calibrate the data or import a network.

## Load another network

The existing entry function selects the Berlin loader when `network.source` is `berlin`; otherwise it uses the six district construction/cache verifier. Another prepared network needs a compatible loader/adapter with explicit electrical and population mappings. Renaming `network.source` or copying arbitrary CSVs is not sufficient. The required schemas, mappings and checks above provide the preparation contract; a universal importer is not included.

Use the existing builders to create their route/cache products. A new adapter must create consistent products and identify the inputs from which they were made. Do not bypass a cache mismatch by treating file presence as proof that the files match. The dataset's `INPUT_PATH_CONTRACT.json` maps its relative folders to the paths used inside each run.
