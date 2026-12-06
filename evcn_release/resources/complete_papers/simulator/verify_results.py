"""Compare completed calculations with separately preserved approved targets.

This module is deliberately separate from the calculation entry point. It
never supplies a target value to an analysis, changes an input or fits a model.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import re


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def table_cells(text):
    found = []
    for line in text.splitlines():
        if not any(line.startswith(k) for k in ['Utilisation factor increase', '$\\Delta$',
                                               'Waiting time rise', 'Nodal voltage deviation rise',
                                               'Thermal loading ratio change']):
            continue
        for cell in line.split(' & ')[1:]:
            match = re.search(r'(?:\+|\$-\$)\d+(?:\.\d+)?', cell)
            if not match:
                raise ValueError(f'Cannot read target cell: {cell}')
            found.append(match.group(0))
    assert len(found) == 30
    return found


def verify(output, references, case='both'):
    six_only = case == 'six-district'
    result = json.load((output / 'REPRODUCTION_RESULT.json').open())
    if result['status'] != 'complete_simulation_results' or result['requested_scope'] != 'all':
        raise ValueError('Run the complete calculation before checking approved targets')
    target = output / 'verification'
    target.mkdir(exist_ok=False)
    artifacts = output / 'artifacts'
    report = {'reference_policy': 'Targets first read after complete calculation', 'checks': {}}
    for row in json.load((references / 'REFERENCE_MANIFEST.json').open())['files']:
        ref = references.parent / row['path']
        assert digest(ref) == row['sha256'], f'Changed approved reference: {ref}'
    checks = report['checks']
    for filename in ['w20_vs_dev44_vs_gridfix34.csv', 'replication_metrics_w20.csv', 'daily_w20.csv']:
        checks[filename] = dict(byte_identical=digest(artifacts / filename) == digest(references / filename),
                                calculated_sha256=digest(artifacts / filename),
                                approved_sha256=digest(references / filename))
        assert checks[filename]['byte_identical'], filename
    rows = list(csv.DictReader((artifacts / 'table3_selected_values.csv').open()))
    assert len(rows) == (15 if six_only else 30)
    nd = {'uf': 0, 'rel': 2, 'wt': 0, 'nvd': 3, 'tlr': 2}
    shown = [('+' if float(r['value']) >= 0 else '$-$') + f"{abs(float(r['value'])):.{nd[r['indicator']]}f}" for r in rows]
    expected = table_cells((references / 'table3.tex').read_text())[:len(rows)]
    assert shown == expected, list(zip(shown, expected))
    checks['table3'] = dict(approved_display_cells=len(rows), equal_cells=len(rows), figures_or_targets_used_as_data=False)
    report['status'] = 'pass'
    (target / 'APPROVED_EXHIBIT_CHECKS.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--references', type=Path, default=Path(__file__).resolve().parent / 'approved_references')
    args = p.parse_args()
    print(json.dumps(verify(args.output.resolve(), args.references.resolve()), indent=2))
