# Licences and notices

EVCN-Simulator is released under the GNU General Public License version 3 or any later version (GPL-3.0-or-later); the full text is in `LICENSE`. This applies to all code in this distribution written by the author, including the original engine versions kept under `evcn_release/resources/runtime_bases/` and `runtime_overlays/`.

## Original engine versions

The engine versions under `evcn_release/resources/runtime_bases/` keep the executable code with which they produced the saved results. For this release only their comments and docstrings were revised; `evcn_release/resources/source_documentation_changes.json` lists each revised file with its original and revised SHA256, and `runtime_specs.json` keeps the original source tree digests. The software checks every file of each engine version against its stored SHA256 before it runs or reproduces anything. Two of these engine versions, `individual_private` and `shared_private`, still contain the file `LICENSE` with an earlier MIT text by Mohamed Abdelfattah. Four of them (`city_energy_reference`, `daily_activities`, `individual_private` and `shared_private`) also keep a source label in `src/evcn/network/network_source.py` that calls the engine "MIT" and the Sioux Falls trip table "public-domain", and `city_energy_reference` keeps a label in `src/evcn/viz/network_adapters.py` that calls the Sioux Falls data "CC-BY-SA"; these labels are wrong, and the correct terms are given below. The overlay `runtime_overlays/chronological_assessment/` also keeps an engine version label from the development history in `src/evcn/__init__.py`. The copyright holder releases these engine versions, like the rest of this distribution, under GPL-3.0-or-later; the earlier text is kept only so that the stored file hashes stay unchanged. Some original scripts and provenance records also keep the file paths of the machines on which the original runs were made, and the original engine comments keep internal development labels (version and review item numbers). The software does not open these paths, and the labels do not affect any calculation.

## Third party components included in this distribution

- Plotly.js (basic bundle), MIT License, `evcn_dashboard/docs/PLOTLY_LICENSE.txt` and `evcn_dashboard/static/vendor/plotly/plotly-basic.min.js.LICENSE.txt`.
- Leaflet, BSD 2-Clause License, `evcn_dashboard/docs/LEAFLET_LICENSE.txt`.

Python dependencies are not bundled; they keep their own licences when installed.

## Data

The software licence does not cover input data. The case datasets carry their own licences and source notices. The road network of the six district case is adapted from the Sioux Falls test network (LeBlanc, Morlok and Pierskalla 1975), which Transportation Networks for Research (https://github.com/bstabler/TransportationNetworks) provides for academic research use without an open licence, and it is therefore not included here. The six district map of the dashboard shows the district outlines; `evcn dashboard-map` adds the roads, charging stations, homes, workplaces and shops to the file `evcn_dashboard/data/maps_six_local.js`, with the roads from the user's own copy of the Sioux Falls files. The file is not part of the software and keeps the conditions of that source. The Berlin map layers keep the credits shown in the dashboard: © OpenStreetMap contributors (Open Database License 1.0), MATSim Open Berlin scenario version 7.0 (CC BY 4.0) and the Berlin planning areas (LOR, CC BY 3.0 DE).
