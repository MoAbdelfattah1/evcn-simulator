# Installation

Use Python 3.11. Create an environment, install the runtime dependencies and list the examples:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-observed.txt
python evcn.py profiles
```

`requirements-observed.txt` records the locally checked dependency versions. `requirements.txt` lists the supported dependency ranges. The runtime uses NumPy, pandas, NetworkX, SciPy, pandapower, PyYAML, pyproj, Matplotlib and tqdm. Numba provides an optional speed optimisation.

A source checkout runs through `python evcn.py ...`. Installing the software wheel also provides the `evcn` command, with the same arguments.

Prepare the inputs following the Supporting Data document and keep them separate from the software. Pass a prepared dataset package with `--dataset-root`, or a data directory in the standard layout with `--data-root`; see [Inputs](OWN_INPUTS.md). Keep enough disk space for the input copies made for each run and for the simulation results.

A first run may build caches of the routes to the stations across the whole road network. Supplying a matching cache skips this preparation step. Numba's first compilation can also make the first run slower than later runs. A short installation check can use `NUMBA_DISABLE_JIT=1`; note that choice when comparing outputs.

The results dashboard is separate from this command line interface. It is not needed to run a simulation.
