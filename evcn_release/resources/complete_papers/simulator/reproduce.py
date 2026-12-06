#!/usr/bin/env python3
"""Recalculate selected Simulator paper exhibits from retained observations.

No simulation, download, optimisation or publication takes place. Original
analysis code is copied into a new output folder, with file locations changed
and every other source byte preserved. Recorded inputs remain read only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ORIGINAL_HOME = '<original_home>'
ORIGINAL_MC = '<original_archive_drive>/W20_NORMAL_MC_20261114_engine-1.1.0.dev44+gridfix34variants1'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def read_json(path):
    with path.open() as stream:
        return json.load(stream)


def located(row, data_root):
    rel = Path(row['package_path'])
    if rel.parts[0] == 'recorded_inputs':
        return data_root / Path(*rel.parts[1:])
    return HERE / rel


def berlin_rows(manifest):
    """Package paths used only by the Berlin exhibits (Figures 8 and 10, Berlin Table 3 cells)."""
    split = read_json(HERE / 'CODE_DATA_REFERENCE_SPLIT.json')['groups']['berlin_recorded_data']['files']
    berlin = {row['package_path'] for row in split}
    return berlin | {row['package_path'] for row in manifest['files'] if row['package_path'].endswith('/static/berlin.geojson')}


def verify(data_root, input_profile='retained-exact', case='both'):
    manifest = read_json(HERE / 'INPUT_SOURCE_MANIFEST.json')
    if case == 'six-district':
        skipped = berlin_rows(manifest)
        manifest['files'] = [row for row in manifest['files'] if row['package_path'] not in skipped]
    acquired_members = {}
    accepted = []
    if input_profile not in ('retained-exact', 'source-acquired-tntp-v1'):
        raise ValueError('Unknown recorded display input profile')
    if input_profile == 'source-acquired-tntp-v1':
        import importlib.util
        helper_path = HERE / 'source_acquired_tntp/verify_display_tables.py'
        spec = importlib.util.spec_from_file_location('evcn_acquired_display_tables', helper_path)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        certificate = read_json(HERE / 'source_acquired_tntp/DISPLAY_TABLE_CERTIFICATE.json')
        acquired_members = {row['relative_path']: row for row in certificate['members']
                            if row['component'] == 'Simulator six_district_recorded_data'}
        if len(acquired_members) != 3:
            raise ValueError('The acquired display certificate must identify exactly three Simulator tables')
    for row in manifest['files']:
        p = located(row, data_root)
        alternate = acquired_members.get(row['package_path'])
        if alternate is not None:
            if row['sha256'] != alternate['retained_sha256']:
                raise ValueError('The acquired profile does not match this retained input edition')
            evidence = helper.verify(p, alternate['reconstructed_file'], input_profile)
            accepted.append(dict(path=row['workspace_path'], retained_sha256=row['sha256'], **evidence))
            continue
        if p.stat().st_size != row['bytes'] or sha(p) != row['sha256']:
            raise ValueError(f'Changed or missing input: {p}')
    manifest['input_profile'] = input_profile
    manifest['source_acquired_display_tables'] = accepted
    return manifest


def materialise(output, manifest, data_root):
    output.mkdir(parents=True, exist_ok=False)
    work = output / 'workspace'
    work.mkdir()
    changes = []
    for row in manifest['files']:
        source = located(row, data_root)
        dest = work / row['workspace_path']
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == '.py':
            original = source.read_text()
            updated = original.replace(ORIGINAL_MC, str(work / 'mc')).replace(ORIGINAL_HOME, str(work))
            # Three historical input constants derive their location from the
            # author's home. Relocate only those path expressions. Never
            # repurpose the system HOME environment variable.
            home_expression = f'Path({str(work)!r}) / "EVCN_RUNS/'
            updated = updated.replace('Path.home() / "EVCN_RUNS/', home_expression)
            back = updated.replace(home_expression, 'Path.home() / "EVCN_RUNS/')
            back = back.replace(str(work / 'mc'), ORIGINAL_MC).replace(str(work), ORIGINAL_HOME)
            if back != original:
                raise ValueError(f'Unreversible path transformation: {source}')
            dest.write_text(updated)
            changes.append(dict(original_package_path=row['package_path'], generated_path=str(dest),
                                original_sha256=row['sha256'], generated_sha256=sha(dest),
                                path_replacements=original.count(ORIGINAL_HOME) + original.count(ORIGINAL_MC),
                                home_input_path_relocations=original.count('Path.home() / "EVCN_RUNS/')))
        else:
            shutil.copyfile(source, dest)
    (output / 'SOURCE_PATH_TRANSFORMATIONS.json').write_text(json.dumps(changes, indent=2) + '\n')
    return work


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output', type=Path, help='New directory; never overwrites an existing result')
    ap.add_argument('--data-root', type=Path, default=HERE / 'recorded_inputs',
                    help='Root of the recorded input bundle, separate from code if desired')
    ap.add_argument('--input-profile', choices=['retained-exact', 'source-acquired-tntp-v1'], default='retained-exact',
                    help='Optional documented display-table reconstruction; all other identities remain exact')
    ap.add_argument('--check-reference', action='store_true', help='Check approved targets only after calculation')
    ap.add_argument('--reference-root', type=Path, default=HERE / 'approved_references')
    ap.add_argument('--verify-only', action='store_true')
    ap.add_argument('--only', choices=['all', 'values', 'table3', 'mc300'], default='all')
    ap.add_argument('--case', choices=['both', 'six-district'], default='both',
                    help='six-district: the 15 six district Table 3 cells, the six district normal values and the Monte Carlo statistics, without the Berlin inputs')
    args = ap.parse_args()
    six_only = args.case == 'six-district'
    manifest = verify(args.data_root.resolve(), args.input_profile, args.case)
    if args.verify_only:
        print(json.dumps(dict(verified_files=len(manifest['files']), bytes=manifest['bytes'],
                              input_profile=manifest['input_profile'],
                              source_acquired_display_tables=manifest['source_acquired_display_tables'])))
        return
    if args.output is None:
        ap.error('--output is required unless --verify-only is used')
    out = args.output.resolve()
    if out.exists():
        raise SystemExit(f'Refusing to overwrite: {out}')
    work = materialise(out, manifest, args.data_root.resolve())
    jobs = out / 'jobs'
    jobs.mkdir()
    logs = out / 'logs'
    logs.mkdir()
    artifacts = out / 'artifacts'
    artifacts.mkdir()
    rebuild = work / 'EVCN_RUNS/W20_BERLIN_FIGURE_REBUILD_20261123'
    six = rebuild / 'six_district/rr_W20RS'
    berlin = rebuild / 'rrB_W20RS'
    berlin_normal = rebuild / 'rrB_W20S'
    source_guards = f'''
import sys, os
from pathlib import Path
WORK = Path({str(work)!r})
ENVIRONMENT = Path(sys.prefix).resolve()
def guard(event, args):
    if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = Path(os.fsdecode(args[0])).absolute()
        if (str(p).startswith({ORIGINAL_HOME!r} + '/EVCN_RUNS/') or str(p).startswith('<original_archive_drive>/')) and not p.is_relative_to(WORK) and not p.is_relative_to(ENVIRONMENT):
            raise PermissionError('External historical input read blocked: ' + str(p))
    if event in ('subprocess.Popen','os.system','os.exec','os.fork','socket.connect'):
        raise PermissionError('Execution or network access blocked inside an analysis: ' + event)
sys.addaudithook(guard)
'''
    commands = []

    def run(name, body):
        if six_only and name in ('normal_berlin_values', 'table3_berlin_service', 'table3_berlin_grid'):
            return
        p = jobs / (name + '.py')
        p.write_text(source_guards + '\n' + body + '\n')
        env = os.environ.copy()
        env.update(PYTHONDONTWRITEBYTECODE='1', MPLBACKEND='Agg',
                   MPLCONFIGDIR=str(out / 'matplotlib'), SOURCE_DATE_EPOCH='0')
        started = time.time()
        with (logs / (name + '.log')).open('w') as stream:
            result = subprocess.run([sys.executable, '-B', str(p)], cwd=work, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT, timeout=180)
        commands.append(dict(name=name, command=[sys.executable, '-B', str(p)],
                             returncode=result.returncode, seconds=round(time.time()-started, 3)))
        (out / 'COMMAND_RESULTS.json').write_text(json.dumps(commands, indent=2) + '\n')
        if result.returncode:
            raise RuntimeError(f'{name} failed; see {logs / (name + ".log")}')

    if args.only in ('all', 'values'):
        # The figure builders of Figures 7 to 10 are not part of this release; only the numerical values are calculated.
        run('normal_six_values', f'''import json, numpy as np
sys.path.insert(0,{str(six / 'scripts/v9')!r})
import normal_common as N
out={{k: float(v) for k,v in N.tang_shapes().items() if isinstance(v,(int,float,np.floating))}}
out['district_weekday_uf_mean']={{str(k):float(v['uf_wd'][0]) for k,v in N.six_district_table().items()}}
out['peak_charging_kw_per_ev']={{kind:float(np.nanmax(N.R1.per_ev_power('six',kind=kind)[1])) for kind in ['home','work','public']}}
Path({str(artifacts/'normal_six_values.json')!r}).write_text(json.dumps(out,indent=2)+'\\n')''')
        run('normal_berlin_values', f'''import json, numpy as np, pandas as pd
sys.path.insert(0,{str(berlin_normal / 'scripts/v9')!r})
import normal_common as N
# Regenerate the 140 present/future records through the original data function,
# independently of the retained normal-data pickle used for the figure.
fresh=N.ND.dev38_energy()
pd.testing.assert_frame_equal(fresh,N.DATA['dev38'])
energy=N.berlin_energy()
future=energy['y2030'].sum(axis=1)
today=np.asarray(energy['today'],float).ravel()
out={{'present_mean_mwh_day':float(np.mean(today)), 'present_min_mwh_day':float(np.min(today)),
     'present_max_mwh_day':float(np.max(today)), 'future_mean_mwh_day':float(future.mean()),
     'future_min_mwh_day':float(future.min()),'future_max_mwh_day':float(future.max()),
     'future_records':len(future),'fresh_daily_records_match_figure_cache':True}}
out['peak_charging_kw_per_ev']={{kind:float(np.nanmax(N.R1.per_ev_power('ber',kind=kind)[1])) for kind in ['home','work','public']}}
u=N.berlin_uf_area()[0]
out['area_weekday_uf_mean']={{str(k):float(v) for k,v in u.items()}}
Path({str(artifacts/'normal_berlin_values.json')!r}).write_text(json.dumps(out,indent=2)+'\\n')''')

    if args.only in ('all', 'table3'):
        # The original paired service builder needs its stored grid arrays even
        # though selected Berlin grid rows use the subsequent original rule.
        run('table3_six_service', f'''import runpy
sys.argv=['table3_post.py',{str(six / 'scripts')!r},{str(artifacts / 'table3_six_service.csv')!r}]
runpy.run_path({str(rebuild / 'six_district/tools/table3_post.py')!r},run_name='__main__')''')
        run('table3_berlin_service', f'''sys.path.insert(0,{str(berlin / 'scripts/v25_outage_table_options')!r})
import v25_final3 as V
V.main()''')
        run('table3_berlin_grid', f'''sys.path.insert(0,{str(berlin / 'scripts/v25_outage_table_options')!r})
import v25_final4_grid as V
V.CASES={{'berlin':V.CASES['berlin']}}
V.main()''')
        for filename in ([] if six_only else ['v25_final3_ring.csv','v25_final4_grid_long.csv','v25_final4_grid_perseed.csv']):
            shutil.copyfile(berlin / 'tables_v25_outage_options/data' / filename, artifacts / filename)
        run('table3_six_grid', f'''import numpy as np, pandas as pd, json
sys.path.insert(0,str(WORK/'EVCN_RUNS/SIMULATOR_PAPER_EXTREME_GRID_20261112/tipping_replay/tools'))
import indicators as I
base=WORK/'EVCN_RUNS/W20_POST_OUTAGE_DIAG_20261117_DEV44RULE/replay/W20/p1'
get=lambda tag,seed:pd.read_csv(base/f'W20__{{tag}}__s{{seed}}'/'district_steps.csv.gz')
result=I.table3(get,'ac_only',np.arange(0.0,14*24.0,0.5))
Path({str(artifacts/'table3_six_grid.json')!r}).write_text(json.dumps(result,indent=2)+'\\n')''')
        cases, berlin_reads = ['six_district'], ''
        if not six_only:
            cases.append('berlin')
            berlin_reads = '''ber=pd.read_csv(A/'v25_final3_ring.csv').set_index(['ind','resp'])
grid=pd.read_csv(A/'v25_final4_grid_long.csv').query("window == 'window'").set_index('resp')
'''
        run('table3_selected_cells', f'''import pandas as pd, json
A=Path({str(artifacts)!r})
six=pd.read_csv(A/'table3_six_service.csv').set_index(['ind','resp'])
{berlin_reads}sg=json.load((A/'table3_six_grid.json').open())
rows=[]
for case in {cases!r}:
 for ind in ['uf','rel','wt','nvd','tlr']:
  for response in ['none','het','uniform']:
   if case=='six_district':
    value=sg[ind][response]['value'] if ind in ['nvd','tlr'] else float(six.loc[(ind,response),'table'])
   else:
    value=float(grid.loc[response,ind+'_own_mean']) if ind in ['nvd','tlr'] else float(ber.loc[(ind,response),'value'])
   rows.append(dict(case=case,indicator=ind,response=response,value=value))
pd.DataFrame(rows).to_csv(A/'table3_selected_values.csv',index=False)
''')
        # This template preserves the approved caption, layout and bold marks.
        # It contains no numerical target cells.
        import csv
        template = (HERE / 'layout/table3_template.tex').read_text()
        decimals = {'uf':0,'rel':2,'wt':0,'nvd':3,'tlr':2}
        for row in csv.DictReader((artifacts / 'table3_selected_values.csv').open()):
            value = float(row['value'])
            display = ('+' if value >= 0 else '$-$') + f"{abs(value):.{decimals[row['indicator']]}f}"
            token = '@@' + '_'.join([row['case'],row['indicator'],row['response']]) + '@@'
            assert template.count(token) == 1
            template = template.replace(token, display)
        if six_only:
            # The Berlin cells need the Berlin inputs; this six district table shows them as n/a.
            import re
            template = re.sub(r'@@berlin_[a-z]+_[a-z]+@@', 'n/a', template)
        assert '@@' not in template
        (artifacts / ('table3_six_district.tex' if six_only else 'table3.tex')).write_text(template)

    if args.only in ('all', 'mc300'):
        (work / 'mc/review_vs_dev44_gridfix34/analysis').mkdir(parents=True, exist_ok=True)
        run('mc300', f'''import runpy
runpy.run_path({str(work / 'mc/review_vs_dev44_gridfix34/scripts/compare_w20.py')!r},run_name='__main__')''')
        for filename in ['replication_metrics_w20.csv','daily_w20.csv','w20_vs_dev44_vs_gridfix34.csv','result.json']:
            shutil.copyfile(work / 'mc/review_vs_dev44_gridfix34/analysis' / filename, artifacts / filename)
        shutil.copyfile(work / 'mc/review_vs_dev44_gridfix34/W20_VS_DEV44_GRIDFIX34.md', artifacts / 'mc300_original_statistical_report.md')
    products = [dict(path=str(p.relative_to(out)), bytes=p.stat().st_size, sha256=sha(p))
                for p in sorted(artifacts.iterdir()) if p.is_file()]
    result = dict(status='complete_simulation_results', requested_scope=args.only, case=args.case,
                  verified_source_and_input_files=len(manifest['files']),
                  input_profile=manifest['input_profile'],
                  source_acquired_display_tables=manifest['source_acquired_display_tables'],
                  products=products, fresh_simulations=0, source_environment=sys.executable,
                  limits='Recorded analysis with basic plots of the calculated values; does not regenerate MC or 80 response simulations.')
    (out / 'REPRODUCTION_RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
    from plain_plots import draw
    draw(out)
    if args.check_reference:
        if args.only != 'all':
            raise ValueError('--check-reference requires --only all')
        from verify_results import verify as check_results
        result['approved_reference_check'] = check_results(out, args.reference_root.resolve(), args.case)['status']
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
