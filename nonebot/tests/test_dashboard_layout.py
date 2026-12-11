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

# Design §3.1 defines the 12 primary entries of the v2 information architecture.
# Three of them still route to /legacy until their trains land (T4).  The
# implementation also retains a single legacy "群话题" entry because the
# handoff explicitly forbids deleting it; it is documented here as the one
# extra primary navigation entry.
IA_PRIMARY_ROUTES = {
    'overview',
    'assistant',
    'memory',
    'bot.info',
    'subscriptions',
    'timeline',
    'memes',
    'tools.generate',
    'parsers',
    'status',
    'logs',
    'settings',
}
LEGACY_NAV_EXCEPTION = 'topics'
T4_LEGACY_PRIMARY = {'subscriptions', 'parsers', 'settings'}
# The component gallery is intentionally not part of the main navigation
# (design §4.3); it is the only secondary route without a primary parent.
NON_NAV_ROUTES = {'dev.gallery'}


def _contract():
    return json.loads(CONTRACT.read_text(encoding='utf-8'))


def _primary_parent_for(route_id: str, primary: dict[str, dict]) -> list[dict]:
    segment = route_id.split('.', 1)[0]
    return [
        candidate
        for candidate in primary.values()
        if candidate['id'] == segment or candidate['id'].startswith(f'{segment}.')
    ]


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


def test_navigation_has_twelve_ia_primaries_plus_documented_legacy_exception():
    data = _contract()
    primary = {
        route['id']: route for route in data['routes'] if route['nav'] == 'primary'
    }
    assert len(primary) == len(IA_PRIMARY_ROUTES) + 1
    assert set(primary) - IA_PRIMARY_ROUTES == {LEGACY_NAV_EXCEPTION}
    assert set(primary) - {LEGACY_NAV_EXCEPTION} == IA_PRIMARY_ROUTES
    assert LEGACY_NAV_EXCEPTION in primary
    exception = primary[LEGACY_NAV_EXCEPTION]
    assert exception['status'] == 'legacy'
    assert exception.get('legacyHash', '').startswith('#')
    assert exception.get('page') is None

    legacy = {route_id for route_id, route in primary.items() if route['status'] == 'legacy'}
    assert legacy == T4_LEGACY_PRIMARY | {LEGACY_NAV_EXCEPTION}
    for route in primary.values():
        assert route.get('page') or route.get('legacyHash', '').startswith('#'), route


def test_every_secondary_route_has_a_primary_parent():
    data = _contract()
    primary = {
        route['id']: route for route in data['routes'] if route['nav'] == 'primary'
    }
    secondary = {
        route['id']: route for route in data['routes'] if route['nav'] == 'secondary'
    }
    for route_id, route in secondary.items():
        if route_id in NON_NAV_ROUTES:
            assert route.get('page'), route
            continue
        parents = _primary_parent_for(route_id, primary)
        assert len(parents) == 1, (route_id, [parent['id'] for parent in parents])
        parent = parents[0]
        assert parent['status'] == 'v2', (route_id, parent['id'])
        assert parent.get('page'), (route_id, parent['id'])
        assert route.get('page'), route


def test_navigation_has_no_orphan_routes_or_empty_groups():
    data = _contract()
    routes = {route['id']: route for route in data['routes']}
    primary = {route_id: route for route_id, route in routes.items() if route['nav'] == 'primary'}
    nav_route_ids = [item['route'] for group in data['groups'] for item in group['items']]

    assert data['groups']
    for group in data['groups']:
        assert group['id'] and group['label']
        assert group['items'], group['id']
        for item in group['items']:
            assert item['label'] and item['route'] in routes, item
            assert item['status'] in {'v2', 'legacy', 'new'}, item
            if item['status'] == 'legacy':
                assert item.get('legacyHash', '').startswith('#'), item

    assert len(nav_route_ids) == len(set(nav_route_ids))
    assert set(nav_route_ids) == set(primary)
    assert len({route['path'] for route in routes.values()}) == len(routes)

    for route in routes.values():
        assert route['title'], route
        if route['status'] == 'legacy':
            assert route.get('legacyHash', '').startswith('#'), route
            assert route['path'] == f"/legacy{route['legacyHash']}", route
            assert route.get('page') is None, route
        else:
            assert route['status'] == 'v2', route
            assert route.get('page'), route
            assert route.get('legacyHash') is None, route
        if route['nav'] == 'secondary' and route['id'] not in NON_NAV_ROUTES:
            assert _primary_parent_for(route['id'], primary), route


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
        if '<datalist' in text.lower() or re.search(r'<input\b[^>]*\blist\s*=', text, re.I):
            offenders.append((str(path.relative_to(SRC)), 'native datalist'))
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
    assert 'class="skip-link"' in shell
    assert 'href="#main"' in shell
    assert 'id="main"' in shell
    assert header.count('<h1>') == 1
    assert 'id="nav-toggle"' in header
    assert 'aria-controls="app-sidebar"' in header


def test_cutover_has_no_legacy_when_release_flag_is_set():
    if not os.environ.get('DASHBOARD_V2_CUTOVER'):
        pytest.skip('cutover is checked on the release branch')
    data = _contract()
    assert [r for r in data['routes'] if r['status'] == 'legacy'] == []
