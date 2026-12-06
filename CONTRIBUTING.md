# Contributing

Thank you for your interest in EVCN-Simulator. Bug reports, documentation improvements and support for further input data are welcome.

## Quick start for contributors

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install .
evcn verify
python -m unittest discover -s tests
```

## Ground rules

- Please open an issue before you propose a change to simulation behaviour, default settings or numerical results, and include a test for it.
- The engine versions under `evcn_release/resources/runtime_bases/` and `runtime_overlays/` produced the paper results. Every file is checked against its stored SHA256, so a change to them needs a new engine version rather than an edit.
- Documentation and packaging changes can go directly to a pull request.

## Code style

Python 3.11. Keep new dependencies optional unless the simulation needs them.

## Tests

The automated checks are in `tests/` and use the Python standard library `unittest`. `evcn verify` checks every packaged engine file against its stored hash.

## Reporting issues

Please give the operating system, the Python version, the command, the example or configuration you used and the end of the log.

## Licence

By contributing, you agree that your contribution is licensed under the GNU General Public License version 3 or any later version (see `LICENSE`).
