"""Complete paper analyses from separately supplied recorded observations.

Historical scientific implementations stay separate from this dispatcher.
No physical simulation, download or publication takes place here.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent / 'resources/complete_papers'
PAPERS = ('simulator', 'tipping-points', 'operational-response')


def read_json(path):
    with path.open() as stream:
        return json.load(stream)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _execute(command, env):
    result = subprocess.run([sys.executable, '-B', *map(str, command)], env=env, check=False)
    if result.returncode:
        raise ValueError('The recorded analysis stopped. Its output directory retains the calculation log.')


def _partial_charging(inputs, output):
    from .result_metrics import operational_complete_means as original
    manifest = read_json(ROOT.parent / 'operational_complete_means/input_manifest.json')
    for row in manifest['inputs']:
        path = inputs / row['file']
        if not path.is_file() or digest(path) != row['sha256']:
            raise ValueError(f'Missing or changed original partial-charging observations: {path}')
    # The unchanged original functions calculate all means and seed vectors.
    result = original.calculate(inputs)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'complete_results.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    fields = ['metric', 'grid_controls', 'duration_h', 'limit_pct', 'mean', 'plotted_value', 'table_cell', 'bold']
    with (output / 'all_recalculated_means.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: row[key] for key in fields} for row in result['cells'])
    return result


def main(args):
    data = Path(args.data_root).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    software = Path(__file__).resolve().parents[1]
    if not data.is_dir():
        raise ValueError(f'The selected recorded-observation root does not exist: {data}')
    if output.exists():
        raise ValueError('Choose a new output directory; existing results remain unchanged.')
    for protected in (data, software):
        if output == protected or output.is_relative_to(protected) or protected.is_relative_to(output):
            raise ValueError('Keep new results separate from the software and observations.')
    env = os.environ.copy()
    env.update(PYTHONDONTWRITEBYTECODE='1', MPLBACKEND='Agg',
               MPLCONFIGDIR=str(output.parent / (output.name + '_plot_cache')))
    parent = str(Path(__file__).resolve().parent.parent)
    env['PYTHONPATH'] = parent + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    home = env.get('HOME')
    input_profile = getattr(args, 'input_profile', 'retained-exact')
    if input_profile != 'retained-exact' and args.paper != 'simulator':
        raise ValueError('The source-acquired profile applies only to the Simulator display tables.')
    case = getattr(args, 'case', 'both') or 'both'
    if case != 'both' and args.paper != 'simulator':
        raise ValueError('--case six-district applies only to the Simulator paper.')
    if args.paper == 'simulator':
        command = [ROOT / 'simulator/reproduce.py', '--data-root', data,
                   '--input-profile', input_profile, '--output', output]
        if case != 'both':
            command += ['--case', case]
        if args.check_reference:
            command.append('--check-reference')
        _execute(command, env)
        six_only = case == 'six-district'
        report = dict(paper=args.paper, stage='recorded observations to original statistics and basic plots', case=case,
                      plain_plots=sorted(p.name for p in (output / 'plain_plots').glob('*.png')), table3_cells=15 if six_only else 30, monte_carlo_runs=300,
                      monte_carlo_daily_observations=6300, reference_check_requested=args.check_reference)
    elif args.paper == 'tipping-points':
        command = [ROOT / 'tipping_points/reproduce.py', '--analysis-inputs', data, '--output', output]
        if args.check_reference:
            command.append('--check-reference')
        _execute(command, env)
        report = dict(paper=args.paper, stage='original daily-activity observations to selected paper arrays',
                      conditions=180, selected_conditions=84, displayed_values=532,
                      plain_plots=sorted(p.name for p in (output / 'plain_plots').glob('*.png')),
                      reference_check_requested=args.check_reference)
    else:
        partial_data = Path(args.partial_data_root).expanduser().resolve() if args.partial_data_root else data.parent / 'partial_charging'
        if not partial_data.is_dir():
            raise ValueError(f'Supply --partial-data-root with both original measurement CSVs: {partial_data}')
        # Validate both separate observation groups before initiating calculations.
        manifest = read_json(ROOT.parent / 'operational_complete_means/input_manifest.json')
        for row in manifest['inputs']:
            path = partial_data / row['file']
            if not path.is_file() or digest(path) != row['sha256']:
                raise ValueError(f'Missing or changed original partial-charging observations: {path}')
        if output == partial_data or output.is_relative_to(partial_data) or partial_data.is_relative_to(output):
            raise ValueError('Keep results separate from the partial-charging observations.')
        output.mkdir(parents=True)
        resource = ROOT / 'operational_response'
        _execute([resource / 'reproduce_operational_grid.py', '--data-root', data,
                  '--output', output / 'grid'], env)
        partial = _partial_charging(partial_data, output / 'partial_charging')
        _execute([resource / 'plain_plots.py', '--output', output], env)
        # Assertions are read only after the grid and partial charging calculations exist.
        if args.check_reference:
            _execute([resource / 'verify_operational_grid.py', '--output', output / 'grid',
                      '--assertions', resource / 'assertions'], env)
            from .result_metrics.operational_complete_means import check_references
            checks = check_references(partial, ROOT.parent / 'operational_complete_means/assertions')
            if not checks['all98_exact'] or not checks['all92_exact']:
                raise ValueError('Partial-charging calculations differ from retained assertions.')
            (output / 'partial_charging/REFERENCE_VERIFICATION.json').write_text(json.dumps(checks, indent=2) + '\n')

        report = dict(paper=args.paper, stage='original case observations to grid and partial-charging analyses',
                      table2_cells=112, partial_charging_means=320, partial_charging_seed_values=1600,
                      plain_plots=sorted(p.name for p in (output / 'plain_plots').glob('*.png')), reference_check_requested=args.check_reference)
    report.update(fresh_simulations=0, data_root=str(data), input_profile=input_profile, HOME_unchanged=env.get('HOME') == home)
    (output / 'PAPER_ANALYSIS_REPORT.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f'Completed {args.paper} recorded analysis: {output}')
    return 0
