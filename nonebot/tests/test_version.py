"""当前产品的展示版本与 Python 包版本。"""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.responses import HTMLResponse

import app_version
import dashboard


class VersionTest(unittest.TestCase):
    def test_display_and_package_versions_are_defined(self):
        self.assertEqual(app_version.VERSION, 'V0.1.0-RC1')
        self.assertEqual(app_version.PACKAGE_VERSION, '0.1.0rc1')

    def test_dashboard_index_injects_display_version(self):
        # `/` serves the built SPA shell; the display version reaches it via
        # `/api/meta`.  The legacy page still gets it injected server-side.
        index = dashboard.index()
        self.assertIsInstance(index, HTMLResponse)
        index_body = index.body.decode('utf-8')
        self.assertIn('<div id="app">', index_body)
        self.assertNotIn('{{APP_VERSION}}', index_body)
        self.assertEqual(dashboard.meta()['version'], app_version.VERSION)

        legacy = dashboard.legacy_index()
        self.assertIsInstance(legacy, HTMLResponse)
        legacy_body = legacy.body.decode('utf-8')
        self.assertIn('V0.1.0-RC1', legacy_body)
        self.assertNotIn('{{APP_VERSION}}', legacy_body)


if __name__ == '__main__':
    unittest.main()
