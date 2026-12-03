"""Check shared detector aliases without opening managers or network connections."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package'))
from node_aliases import node_config_lookup


class NodeAliasTests(unittest.TestCase):
    def test_case_insensitive_aliases_retain_canonical_configuration(self):
        first = dict(directory='FPF4_PLSCI', aliases=['FMF1_PLSCI'])
        second = dict(directory='FMF2_PLSCI', aliases=['fmf3_plsci', 'FHF1_PLSCI'])
        lookup = node_config_lookup([first, second])
        self.assertIs(lookup['FMF1_PLSCI'], first)
        self.assertIs(lookup['FPF4_PLSCI'], first)
        self.assertIs(lookup['FMF3_PLSCI'], second)
        self.assertIs(lookup['FHF1_PLSCI'], second)
        self.assertEqual(first['directory'], 'FPF4_PLSCI')

    def test_ambiguous_alias_is_rejected_instead_of_opening_wrong_pc(self):
        first = dict(directory='FPF4_PLSCI', aliases=['FMF1_PLSCI'])
        for second in [dict(directory='FMF1_PLSCI'),
                       dict(directory='FMF2_PLSCI', aliases=['fmf1_plsci'])]:
            with self.assertRaisesRegex(ValueError, 'more than one node'):
                node_config_lookup([first, second])

    def test_existing_nodes_need_no_alias_field(self):
        node = dict(directory='TimeSorter')
        self.assertEqual(node_config_lookup([node]), {'TIMESORTER': node})

    def test_aliases_must_be_named_in_a_list(self):
        for aliases in ['FMF1_PLSCI', [None], ['']]:
            with self.assertRaises(ValueError):
                node_config_lookup([dict(directory='FPF4_PLSCI', aliases=aliases)])


if __name__ == '__main__':
    unittest.main()
