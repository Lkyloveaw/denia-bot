import tempfile
import time
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bilibili.store import SOURCE_COOLDOWN_SECONDS, Store


class SourceCooldownTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / 'state.sqlite3'
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def test_fixed_deadline_is_not_extended_by_more_reports(self):
        self.store.record_error(None, 'REMOTE_RESTRICTED', now=1000.0)
        until = 1000.0 + SOURCE_COOLDOWN_SECONDS
        self.assertTrue(self.store.source_stopped)
        self.assertEqual(self.store.source_stop_until, until)

        self.store.record_error(None, 'REMOTE_RESTRICTED', now=until - 1)
        self.assertEqual(self.store.source_stop_until, until)

        self.assertFalse(self.store.refresh_source_stop(until - 1))
        self.assertTrue(self.store.source_stopped)
        self.assertTrue(self.store.refresh_source_stop(until))
        self.assertFalse(self.store.source_stopped)
        self.assertEqual(self.store.source_stop_until, 0.0)

        row = self.store.db.execute(
            "SELECT value FROM meta WHERE key='source_stop'").fetchone()
        self.assertEqual(row[0], '0')

    def test_deadline_persists_across_restart(self):
        self.store.record_error(None, 'REMOTE_RESTRICTED', now=1000.0)
        until = self.store.source_stop_until
        self.store.close()

        self.store = Store(self.path)
        self.assertTrue(self.store.source_stopped)
        self.assertEqual(self.store.source_stop_until, until)

    def test_legacy_pause_without_deadline_gets_one_cooldown(self):
        self.store.db.execute("UPDATE meta SET value='1' WHERE key='source_stop'")
        self.store.db.execute("DELETE FROM meta WHERE key='source_stop_until'")
        self.store.db.commit()
        self.store.close()

        started = time.time()
        self.store = Store(self.path)
        self.assertTrue(self.store.source_stopped)
        self.assertGreaterEqual(self.store.source_stop_until, started + SOURCE_COOLDOWN_SECONDS)
        self.assertLessEqual(self.store.source_stop_until, time.time() + SOURCE_COOLDOWN_SECONDS)


if __name__ == '__main__':
    unittest.main()
