"""Structural guardrails for the dashboard v2 SPA.

These tests read files only: no NoneBot/FastAPI imports, so they can run in a
minimal CI job.  The old single-file layout contract lives in git history; this
file is the v2 equivalent.
"""
import json
import os
import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / 'web'
SRC = WEB / 'src'
CONTRACT = WEB / 'contract.json'

SKINS = [
    'default',
    'macos',
    'neumorphism',
    'ghibli',
    'watercolor',
    'photo',
    'korean',
    'shader',
    'holy',
    'scandi',
    'liquid',
    'academia',
]


def _contract():
    return json.loads(CONTRACT.read_text(encoding='utf-8'))


def test_contract_is_consistent_and_pages_exist():
    data = _contract()
    routes = {route['id']: route for route in data['routes']}
    nav_ids = [item['route'] for group in data['groups'] for item in group['items']]
    primary = [route['id'] for route in data['routes'] if route['nav'] == 'primary']
    assert len(nav_ids) == len(set(nav_ids))
    assert sorted(nav_ids) == sorted(primary)
    assert len(routes) == len(data['routes'])
    for route in routes.values():
        assert route['path'].startswith('/')
        if route.get('page'):
            assert (SRC / route['page']).is_file(), route
        else:
            assert route.get('legacyHash', '').startswith('#'), route


def test_no_native_dialogs_or_selects_in_v2_sources():
    allowed = {SRC / 'composables' / 'useConfirm.ts'}
    offenders = []
    for path in SRC.rglob('*'):
        if path.suffix not in {'.vue', '.ts'} or path in allowed:
            continue
        text = path.read_text(encoding='utf-8')
        if re.search(r'(?<![.\w])(?:window\.)?(?:confirm|prompt|alert)\s*\(', text):
            offenders.append((str(path.relative_to(SRC)), 'native dialog'))
        if '<select' in text:
            offenders.append((str(path.relative_to(SRC)), 'native select'))
    assert offenders == []


def test_all_twelve_skins_have_token_entries():
    required = json.loads((SRC / 'design' / 'theme-contract.json').read_text(encoding='utf-8'))
    for skin in SKINS:
        path = SRC / 'design' / 'skins' / f'{skin}.css'
        assert path.is_file(), skin
        css = path.read_text(encoding='utf-8')
        assert f'[data-skin="{skin}"]' in css
        assert f'[data-skin="{skin}"][data-theme="dark"]' in css
        for token in required:
            assert token in css, (skin, token)


def test_skin_registry_lists_every_skin():
    text = (SRC / 'design' / 'skins' / 'index.ts').read_text(encoding='utf-8')
    for skin in SKINS:
        assert f"id: '{skin}'" in text


def test_navigation_shell_keeps_one_page_header_and_mobile_hook():
    shell = (SRC / 'layouts' / 'AppShell.vue').read_text(encoding='utf-8')
    header = (SRC / 'components' / 'shell' / 'PageHeader.vue').read_text(encoding='utf-8')
    assert '<PageHeader' in shell
    assert '<router-view' in shell
    assert header.count('<h1>') == 1
    assert 'id="nav-toggle"' in header
    assert 'aria-controls="app-sidebar"' in header


def test_cutover_has_no_legacy_when_release_flag_is_set():
    if not os.environ.get('DASHBOARD_V2_CUTOVER'):
        pytest.skip('cutover is checked on the release branch')
    data = _contract()
    assert [r for r in data['routes'] if r['status'] == 'legacy'] == []
