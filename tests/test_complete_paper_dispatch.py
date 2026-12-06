from argparse import Namespace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evcn_release.cli import parser
from evcn_release import paper_analysis as analysis


class CompletePaperDispatchTests(unittest.TestCase):
    def test_named_command_requires_an_explicit_observation_root(self):
        args = parser().parse_args(['analyse-paper','--paper','simulator',
                                    '--data-root','/observations','--output','/new-results'])
        self.assertEqual(args.paper, 'simulator')
        self.assertEqual(args.data_root, '/observations')
        self.assertFalse(args.check_reference)

    def test_simulator_dispatch_keeps_home_and_explicit_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            data = base / 'observations'
            data.mkdir()
            output = base / 'new_results'
            args = Namespace(paper='simulator',data_root=str(data),output=str(output),
                             asset_root=None,partial_data_root=None,check_reference=True)
            called = []
            def fake(command, env):
                called.append((command, env.copy()))
                output.mkdir()
            with patch.object(analysis, '_execute', side_effect=fake):
                self.assertEqual(analysis.main(args), 0)
            command, env = called[0]
            self.assertIn('--check-reference', command)
            self.assertEqual(command[command.index('--data-root') + 1], data.resolve())
            self.assertEqual(env.get('HOME'), os.environ.get('HOME'))
            result = json.loads((output/'PAPER_ANALYSIS_REPORT.json').read_text())
            self.assertEqual(result['fresh_simulations'], 0)

    def test_existing_output_is_preserved_before_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            data = base / 'observations';data.mkdir()
            output = base / 'results';output.mkdir()
            marker = output / 'keep';marker.write_text('author result')
            args = Namespace(paper='tipping-points',data_root=str(data),output=str(output),
                             asset_root=None,partial_data_root=None,check_reference=False)
            with patch.object(analysis, '_execute') as execute:
                with self.assertRaises(ValueError):analysis.main(args)
                execute.assert_not_called()
            self.assertEqual(marker.read_text(),'author result')

    def test_operational_requires_original_partial_observations(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);data=base/'grid';data.mkdir()
            args=Namespace(paper='operational-response',data_root=str(data),output=str(base/'new'),
                           asset_root=None,partial_data_root=None,check_reference=False)
            with patch.object(analysis,'_execute') as execute:
                with self.assertRaises(ValueError):analysis.main(args)
                execute.assert_not_called()
            self.assertFalse((base/'new').exists())

    def test_six_district_case_leaves_out_only_the_berlin_inputs(self):
        args = parser().parse_args(['analyse-paper','--paper','simulator',
                                    '--data-root','/observations','--output','/new-results'])
        self.assertEqual(args.case, 'both')
        import importlib.util
        spec = importlib.util.spec_from_file_location('simulator_reproduce_case', analysis.ROOT/'simulator/reproduce.py')
        module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        manifest = module.read_json(analysis.ROOT/'simulator/INPUT_SOURCE_MANIFEST.json')
        skipped = module.berlin_rows(manifest)
        self.assertEqual(len(skipped), 73)
        kept = [row['package_path'] for row in manifest['files'] if row['package_path'] not in skipped]
        self.assertEqual(len(kept), 409)
        self.assertFalse(any(path.endswith('berlin.geojson') for path in kept))

    def test_large_recorded_observations_are_external_to_analysis_resources(self):
        contract=json.loads((analysis.ROOT/'DATA_EXTRACTION_CONTRACT.json').read_text())
        counts={key:group['file_count'] for key,group in contract['groups'].items()}
        self.assertEqual(counts,{'simulator':447,'tipping-points':544,
                                 'operational-response-grid':13,'operational-response-partial':2})
        for folder in ['simulator','tipping_points','operational_response']:
            self.assertFalse((analysis.ROOT/folder/'recorded_inputs').exists())


if __name__=='__main__':unittest.main()
