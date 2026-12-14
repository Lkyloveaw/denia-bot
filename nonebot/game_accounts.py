"""Verified game -> official Bilibili account mapping.

The mapping is configuration, not a network lookup: this module only reads a
JSON file, validates every entry and returns usable accounts. The default file
lives next to the code (``configs/game_official_accounts.json``); tests may
point :func:`load_accounts` at another file.

Schema (``schema_version == 1``)::

    {"schema_version": 1,
     "accounts": {"<game_id>": [{"source": "bilibili", "uid": "...",
                                 "name": "...", "space_url": "...",
                                 "verified_at": "...", "evidence_url": "..."}]}}

A missing file is an empty mapping, not an error. Malformed entries are
skipped with a warning so one bad line cannot hide the rest of the mapping.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parent / 'configs' / 'game_official_accounts.json'
SCHEMA_VERSION = 1

_UID = re.compile(r'[1-9][0-9]{0,19}')
_GAME_ID = re.compile(r'[A-Za-z0-9_-]{1,40}')
_WHITESPACE = re.compile(r'\s+')
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    return _WHITESPACE.sub(' ', _CONTROL.sub('', value)).strip()[:limit]


def _public_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > 500 or _CONTROL.search(url) or re.search(r'\s', url):
        return None
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return None
    if parsed.username or parsed.password or port is not None:
        return None
    return url


def _space_url(value: Any, uid: str) -> str | None:
    url = _public_url(value)
    if url is None:
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https'):
        return None
    if (parsed.hostname or '').lower() != 'space.bilibili.com':
        return None
    if parsed.query or parsed.fragment:
        return None
    if not re.fullmatch(rf'/{re.escape(uid)}/?', parsed.path):
        return None
    return f'https://space.bilibili.com/{uid}'


def _entry(game_id: str, raw: Any, seen_uids: set[str]) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        log.warning('game official account skipped for %s: entry is not an object', game_id)
        return None
    if raw.get('source') != 'bilibili':
        log.warning('game official account skipped for %s: unsupported source', game_id)
        return None
    uid_value = raw.get('uid')
    if isinstance(uid_value, int) and not isinstance(uid_value, bool):
        uid_value = str(uid_value)
    uid = uid_value.strip() if isinstance(uid_value, str) else ''
    if not _UID.fullmatch(uid):
        log.warning('game official account skipped for %s: invalid uid', game_id)
        return None
    name = _text(raw.get('name'), 80)
    if not name:
        log.warning('game official account skipped for %s: missing name', game_id)
        return None
    space_url = _space_url(raw.get('space_url'), uid)
    if space_url is None:
        log.warning('game official account skipped for %s: space_url does not match uid', game_id)
        return None
    verified_at = _text(raw.get('verified_at'), 40)
    if not verified_at:
        log.warning('game official account skipped for %s: missing verified_at', game_id)
        return None
    evidence_url = _public_url(raw.get('evidence_url'))
    if evidence_url is None:
        log.warning('game official account skipped for %s: missing evidence_url', game_id)
        return None
    if uid in seen_uids:
        log.warning('game official account skipped for %s: duplicate uid %s', game_id, uid)
        return None
    return {
        'source': 'bilibili',
        'uid': uid,
        'name': name,
        'space_url': space_url,
        'verified_at': verified_at,
        'evidence_url': evidence_url,
    }


def load_accounts(path: Path | str | None = None) -> dict[str, list[dict[str, str]]]:
    """Return ``game_id -> [verified account]``; never raises on bad config."""
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw = json.loads(target.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        log.warning('game official account mapping unreadable: %s', type(exc).__name__)
        return {}
    if not isinstance(raw, dict) or raw.get('schema_version') != SCHEMA_VERSION:
        log.warning('game official account mapping has an unsupported schema')
        return {}
    accounts = raw.get('accounts')
    if not isinstance(accounts, dict):
        log.warning('game official account mapping is missing accounts')
        return {}

    result: dict[str, list[dict[str, str]]] = {}
    seen_uids: set[str] = set()
    for game_id, entries in accounts.items():
        if not isinstance(game_id, str) or not _GAME_ID.fullmatch(game_id):
            log.warning('game official account mapping skipped an invalid game id')
            continue
        if not isinstance(entries, list):
            log.warning('game official account mapping skipped %s: accounts is not a list', game_id)
            continue
        valid: list[dict[str, str]] = []
        for entry in entries:
            checked = _entry(game_id, entry, seen_uids)
            if checked is None:
                continue
            seen_uids.add(checked['uid'])
            valid.append(checked)
        if valid:
            result[game_id] = valid
    return result


def accounts_for(
    game_id: Any, accounts: dict[str, list[dict[str, str]]] | None = None
) -> list[dict[str, str]]:
    """Verified accounts for one game; an absent game has no accounts."""
    mapping = load_accounts() if accounts is None else accounts
    if not isinstance(game_id, str):
        return []
    return list(mapping.get(game_id, ()))


def space_url_for_game(
    game_id: Any, accounts: dict[str, list[dict[str, str]]] | None = None
) -> str | None:
    """The official space URL only when exactly one account is verified."""
    entries = accounts_for(game_id, accounts)
    return entries[0]['space_url'] if len(entries) == 1 else None


def index_by_uid(
    accounts: dict[str, list[dict[str, str]]] | None = None
) -> dict[str, dict[str, str]]:
    """Return ``uid -> {game_id, ...entry}`` for official-content matching."""
    mapping = load_accounts() if accounts is None else accounts
    result: dict[str, dict[str, str]] = {}
    for game_id, entries in mapping.items():
        for entry in entries:
            result[entry['uid']] = {'game_id': game_id, **entry}
    return result
