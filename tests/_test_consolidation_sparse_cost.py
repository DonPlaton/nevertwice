"""A180: sparse rejected candidates must not add source filesystem work."""
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine
from _test_consolidation_candidate_cost import ConsolidationCandidateCost, cm


class ConsolidationSparseCost(unittest.TestCase):
    def setUp(self):
        self.fixture = ConsolidationCandidateCost()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_sparse_orthogonal_pairs_need_no_source_reads(self):
        for i in range(16):
            token = 'fixture' + chr(97 + i)
            for j, vector in enumerate(((1., 0.), (0., 1.))):
                self.fixture.add_note(f'pair-{i}-{j}', token=token, vector=vector)
        with patch.object(cm, '_note_payload_identity', wraps=cm._note_payload_identity) as read:
            self.assertEqual(self.fixture.clusters(), [])
        self.assertEqual(read.call_count, 0)

    def test_sparse_exact_pair_still_merges(self):
        first = self.fixture.add_note('first', token='marigold')
        second = self.fixture.add_note('second', token='marigold')
        for i in range(8):
            self.fixture.add_note(f'isolated-{i}', token='fixture' + chr(97 + i))
        self.assertEqual(self.fixture.clusters(), [[first, second]])


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConsolidationSparseCost)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 2 and not result.skipped else 1)
