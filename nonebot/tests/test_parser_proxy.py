"""Shared proxy selector and BaseParser runtime tests.

The dashboard panel and the parser runtime must resolve proxy priority with
the same rules: platform proxy -> general proxy -> direct.  These tests are
pure unit tests; they never touch the real config or network.
"""

from __future__ import annotations

import sys
import unittest
from abc import ABC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from media_parser.core.config import ParserItem
from media_parser.core.data import Platform
from media_parser.core.parsers.base import BaseParser
from media_parser.core.proxy import (
    mask_proxy_url,
    select_proxy,
    validate_proxy_url,
)

PLATFORM_URL = 'http://platform.internal:7890'
GENERAL_URL = 'https://general.internal:8443'


class ProxySelectorTest(unittest.TestCase):
    def test_platform_proxy_wins(self):
        selection = select_proxy(True, True, PLATFORM_URL, GENERAL_URL)
        self.assertEqual(selection.source, 'platform_proxy')
        self.assertEqual(selection.effective, 'proxy')
        self.assertEqual(selection.priority, 1)
        self.assertEqual(selection.url, PLATFORM_URL)
        self.assertTrue(selection.configured)
        self.assertTrue(selection.valid)

    def test_general_proxy_fallback(self):
        selection = select_proxy(True, True, '', GENERAL_URL)
        self.assertEqual(selection.source, 'general_proxy')
        self.assertEqual(selection.priority, 2)
        self.assertEqual(selection.url, GENERAL_URL)
        self.assertTrue(selection.valid)

    def test_use_proxy_off_is_direct(self):
        selection = select_proxy(True, False, PLATFORM_URL, GENERAL_URL)
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.effective, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertTrue(selection.configured)
        self.assertIsNone(selection.valid)

    def test_disabled_platform_is_direct(self):
        selection = select_proxy(False, True, PLATFORM_URL, GENERAL_URL)
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertIn('平台未启用', selection.reason)

    def test_empty_config_is_direct(self):
        selection = select_proxy(True, True, None, None)
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertFalse(selection.configured)
        self.assertIsNone(selection.valid)

    def test_invalid_platform_falls_back_to_general(self):
        selection = select_proxy(True, True, 'ftp://bad.internal:1', GENERAL_URL)
        self.assertEqual(selection.source, 'general_proxy')
        self.assertEqual(selection.priority, 2)
        self.assertEqual(selection.url, GENERAL_URL)
        self.assertIn('无效', selection.reason)

    def test_invalid_platform_without_general_is_direct(self):
        selection = select_proxy(True, True, 'ftp://bad.internal:1', '')
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertTrue(selection.configured)
        self.assertFalse(selection.valid)

    def test_invalid_general_is_direct(self):
        selection = select_proxy(True, True, '', 'ftp://bad.internal:2')
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertTrue(selection.configured)
        self.assertFalse(selection.valid)
        self.assertIn('通用代理地址无效', selection.reason)

    def test_invalid_both_is_direct(self):
        selection = select_proxy(
            True, True, 'ftp://bad-platform:1', 'ftp://bad-general:2'
        )
        self.assertEqual(selection.source, 'direct')
        self.assertEqual(selection.priority, 3)
        self.assertIsNone(selection.url)
        self.assertFalse(selection.valid)
        self.assertIn('均无效', selection.reason)

    def test_selector_does_not_mutate_inputs(self):
        platform = {'value': PLATFORM_URL}
        selection = select_proxy(True, True, platform, None)
        self.assertEqual(platform, {'value': PLATFORM_URL})
        self.assertIsNone(selection.url)
        raw = f' {GENERAL_URL} '
        selection = select_proxy(True, True, '', raw)
        self.assertEqual(raw, f' {GENERAL_URL} ')
        self.assertEqual(selection.url, GENERAL_URL)


class ProxyValidationTest(unittest.TestCase):
    def test_valid_urls(self):
        for url in (
            'http://127.0.0.1:7890',
            'https://user:pass@proxy.example:8443',
            'http://[::1]:7890',
            'http://proxy.example',
            'http://proxy.example/',
        ):
            with self.subTest(url=url):
                self.assertEqual(validate_proxy_url(url), url)
        self.assertEqual(validate_proxy_url(f' {GENERAL_URL} '), GENERAL_URL)

    def test_invalid_urls(self):
        for url in (
            123,
            '',
            '   ',
            'not a url',
            'ftp://127.0.0.1:21',
            'http://',
            'http://127.0.0.1:0',
            'http://127.0.0.1:99999',
            'http://127.0.0.1:7890/path',
            'http://127.0.0.1:7890?x=1',
            'http://127.0.0.1:7890#frag',
            r'http://127.0.0.1:7890\evil',
            'http://127.0.0.1:78 90',
            'http://127.0.0.1:7890\nx',
            'http://' + 'a' * 2100,
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_proxy_url(url)

    def test_socks_branch_follows_aiohttp_socks(self):
        with patch('media_parser.core.proxy.find_spec', return_value=None):
            with self.assertRaisesRegex(ValueError, 'SOCKS'):
                validate_proxy_url('socks5://127.0.0.1:1080')
        for scheme in ('socks4', 'socks4a', 'socks5', 'socks5h'):
            with self.subTest(scheme=scheme):
                with patch('media_parser.core.proxy.find_spec', return_value=object()):
                    self.assertEqual(
                        validate_proxy_url(f'{scheme}://127.0.0.1:1080'),
                        f'{scheme}://127.0.0.1:1080',
                    )

    def test_mask_never_returns_the_raw_url(self):
        self.assertEqual(mask_proxy_url(PLATFORM_URL), 'http://***')
        self.assertEqual(mask_proxy_url(GENERAL_URL), 'https://***')
        self.assertEqual(mask_proxy_url('ftp://bad.internal:1'), '')
        self.assertEqual(mask_proxy_url(''), '')
        self.assertEqual(mask_proxy_url(None), '')


class _RuntimeParser(BaseParser):
    platform = Platform(name='bilibili', display_name='B 站')


def make_runtime_parser(
    *,
    platform_proxy=PLATFORM_URL,
    general_proxy=GENERAL_URL,
    use_proxy=True,
    enabled=True,
    provide_proxy_field=True,
):
    entry = {'enable': enabled, 'use_proxy': use_proxy}
    if provide_proxy_field:
        entry['proxy'] = platform_proxy
    cfg = SimpleNamespace(
        data_dir=Path('.'),
        proxy=general_proxy,
        parser=SimpleNamespace(bilibili=SimpleNamespace(**entry)),
    )
    return _RuntimeParser(cfg, downloader=SimpleNamespace())


class BaseParserProxyRuntimeTest(unittest.TestCase):
    def test_runtime_prefers_platform_proxy(self):
        self.assertEqual(make_runtime_parser().proxy, PLATFORM_URL)

    def test_runtime_falls_back_to_general_proxy(self):
        parser = make_runtime_parser(platform_proxy='')
        self.assertEqual(parser.proxy, GENERAL_URL)

    def test_runtime_invalid_platform_falls_back_to_general(self):
        parser = make_runtime_parser(platform_proxy='ftp://bad.internal:1')
        self.assertEqual(parser.proxy, GENERAL_URL)

    def test_runtime_direct_when_use_proxy_off(self):
        parser = make_runtime_parser(use_proxy=False)
        self.assertIsNone(parser.proxy)

    def test_runtime_direct_when_platform_disabled(self):
        parser = make_runtime_parser(enabled=False)
        self.assertIsNone(parser.proxy)

    def test_old_config_without_platform_proxy_field(self):
        parser = make_runtime_parser(provide_proxy_field=False)
        self.assertEqual(parser.proxy, GENERAL_URL)

    def test_parser_item_without_proxy_field_reads_as_none(self):
        with patch('media_parser.core.config.logger'):
            item = ParserItem(
                {'__template_key': 'bilibili', 'enable': True, 'use_proxy': True}
            )
        self.assertIsNone(getattr(item, 'proxy', None))
        cfg = SimpleNamespace(
            data_dir=Path('.'),
            proxy=GENERAL_URL,
            parser=SimpleNamespace(bilibili=item),
        )
        self.assertEqual(_RuntimeParser(cfg, downloader=SimpleNamespace()).proxy, GENERAL_URL)

    def test_missing_platform_entry_is_direct(self):
        cfg = SimpleNamespace(
            data_dir=Path('.'),
            proxy=GENERAL_URL,
            parser=SimpleNamespace(),
        )
        self.assertIsNone(_RuntimeParser(cfg, downloader=SimpleNamespace()).proxy)


if __name__ == '__main__':
    unittest.main()
