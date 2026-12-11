import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory_logic as m


class RecallScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.db = Path(self.tmp.name) / 'memory.sqlite3'

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self, text, source, scope_id):
        m.store(self.db, '1', [text], source, 0, scope_id=scope_id)
        row = next(row for row in m.list_memories(self.db, '1') if row['text'] == text)
        m.set_vector(self.db, '1', row['id'], text, [1.0, 0.0])
        return row['id']

    def _ids(self, **kwargs):
        return {row['id'] for row in m.recall(self.db, '1', [1.0, 0.0], '完全无关', **kwargs)}

    def test_group_recall_is_isolated_per_group_but_none_stays_global(self):
        group_a = self._seed('A群群友喜欢猫', 'group', '111')
        group_b = self._seed('B群群友喜欢狗', 'group', '222')

        self.assertEqual(self._ids(scope_id='111'), {group_a})
        self.assertEqual(self._ids(scope_id='222'), {group_b})
        self.assertEqual(self._ids(), {group_a, group_b})

    def test_private_recall_includes_legacy_private_rows_only(self):
        legacy_private = self._seed('用户喜欢咖啡', 'private', '')
        current_private = self._seed('用户喜欢茶', 'private', 'private')
        group_row = self._seed('群友喜欢猫', 'group', '111')

        self.assertEqual(self._ids(scope_id='private'), {legacy_private, current_private})
        self.assertEqual(self._ids(scope_id='111'), {group_row})

    def test_group_recall_does_not_fall_back_to_legacy_unscoped_rows(self):
        legacy_group = self._seed('旧的群记忆', 'group', '')
        current_group = self._seed('本群记忆', 'group', '111')

        self.assertEqual(self._ids(scope_id='111'), {current_group})
        self.assertNotIn(legacy_group, self._ids(scope_id='111'))
        self.assertEqual(self._ids(), {legacy_group, current_group})

    def test_has_memories_matches_recall_scope(self):
        legacy_private = self._seed('用户喜欢咖啡', 'private', '')
        group_row = self._seed('群友喜欢猫', 'group', '111')

        self.assertTrue(m.has_memories(self.db, '1', 'private'))
        self.assertTrue(m.has_memories(self.db, '1', '111'))
        self.assertFalse(m.has_memories(self.db, '1', '222'))
        self.assertTrue(m.has_memories(self.db, '1', None))
        self.assertEqual(self._ids(scope_id='private'), {legacy_private})
        self.assertEqual(self._ids(scope_id='111'), {group_row})


if __name__ == '__main__':
    unittest.main()
