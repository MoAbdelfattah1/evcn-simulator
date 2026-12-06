from argparse import Namespace
import importlib.util
from pathlib import Path
import tempfile
import unittest

from evcn_release.cli import parser
from evcn_release import paper_analysis


class SourceAcquiredDisplayProfileTests(unittest.TestCase):
    def test_the_default_remains_exact_retained_inputs(self):
        args=parser().parse_args(['analyse-paper','--paper','simulator',
                                  '--data-root','/inputs','--output','/new'])
        self.assertEqual(args.input_profile,'retained-exact')

    def test_display_profile_cannot_select_another_paper(self):
        with tempfile.TemporaryDirectory() as temporary:
            base=Path(temporary);data=base/'inputs';data.mkdir()
            args=Namespace(paper='tipping-points',data_root=str(data),output=str(base/'new'),
                           asset_root=None,partial_data_root=None,check_reference=False,
                           input_profile='source-acquired-tntp-v1')
            with self.assertRaises(ValueError):paper_analysis.main(args)
            self.assertFalse((base/'new').exists())

    def test_canonical_similarity_does_not_bypass_an_unknown_file_hash(self):
        helper=paper_analysis.ROOT/'simulator/source_acquired_tntp/verify_display_tables.py'
        spec=importlib.util.spec_from_file_location('test_strict_acquired_geometry',helper)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'district_nodes.csv'
            path.write_text('node,x,y\n1,0,0\n')
            for profile in ['retained-exact','source-acquired-tntp-v1']:
                with self.assertRaises(ValueError):module.verify(path,'district_nodes.csv',profile)


if __name__=='__main__':unittest.main()
