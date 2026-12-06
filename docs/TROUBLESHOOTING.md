# Troubleshooting

This page lists direct checks for installation, dashboard, input and run problems. Run the commands from the unpacked source folder.

## Check the Python environment

EVCN-Simulator needs Python 3.11. `requirements-observed.txt` lists the package versions used in the checks and `requirements.txt` the supported ranges. A source checkout runs through `python evcn.py ...`; installing the wheel also provides the `evcn` command with the same arguments.

## Check the engine files

`evcn verify` checks every packaged engine file against its stored hash. It needs no input data.

## A first run takes long

A first run may build route caches for all stations; supplying a matching cache avoids that step. The first compilation by Numba can also take longer than later runs. A short installation check can use `NUMBA_DISABLE_JIT=1`; note that choice when you compare outputs.

## Inputs are missing or rejected

The software contains no input data. Pass a prepared dataset with `--dataset-root`, or a data folder with `--data-root`; a Berlin dataset also needs `--shared-dataset-root`. `check` lists which referenced files exist before a run folder is created, and `inspect-network` checks a prepared network without changing it. See [Using your own input data](OWN_INPUTS.md).

## The six district map shows no roads

The software does not include the road layout of the six district case (see `THIRD_PARTY_NOTICES.md`), so the map shows the district outlines. Place the Sioux Falls files in the six district dataset with its source acquisition tool, run `python evcn.py dashboard-map --dataset-root evcn_case_data/six_district` and reload the page. The command writes `evcn_dashboard/data/maps_six_local.js`; it writes nothing if the network or the map built from your files differs from the original. Open `evcn_dashboard/index.html` directly, or run `python3 -m http.server 8000` in that folder and open http://127.0.0.1:8000/.

## Results differ from a paper value

A paper value needs the source code, inputs, seeds and analysis that produced it; [Reproducing the paper results](REPRODUCING_RESULTS.md) names them for each comparison, and [Known issues](KNOWN_ISSUES.md) lists the documentation errors found after the engine files were fixed.
