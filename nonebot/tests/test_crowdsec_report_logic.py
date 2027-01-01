"""CrowdSec 每日封禁日报纯逻辑测试：校验、时间/时长、分页、状态与 runner 协议。"""
from __future__ import annotations

import copy
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import crowdsec_report_logic as logic  # noqa: E402


def _fmt_z(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%SZ')


def _window(report_id):
    day = date.fromisoformat(report_id)
    end = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    start = end - timedelta(days=1)
    return start, end


def make_item(**overrides):
    # 默认对齐 server 生成器/校验器：2026-01-01 报告（窗口 [2025-12-31, 2026-01-01)）。
    item = {
        'target': '203.0.113.10',
        'scope': 'Ip',
        'scenario': 'crowdsecurity/ssh-bf',
        'origin': 'crowdsec',
        'created_at': '2025-12-31T01:00:00Z',
        'expires_at': '2025-12-31T05:00:00Z',
        'duration_seconds': 14400,
        'elapsed_seconds': 14400,
    }
    item.update(overrides)
    return item


def make_report(report_id='2026-01-01', **overrides):
    start, end = _window(report_id)
    report = {
        'schema_version': 1,
        'report_id': report_id,
        'generated_at': _fmt_z(end + timedelta(minutes=5)),
        'window_start': _fmt_z(start),
        'window_end': _fmt_z(end),
        'backfilled': False,
        'items': [],
        'capi': {'count': 0, 'by_scenario': []},
    }
    report.update(overrides)
    return report


def valid_item(index=0, report_id='2026-01-01', origin=None, **overrides):
    start, end = _window(report_id)
    created = start + timedelta(hours=1, seconds=index)
    if index % 2 == 0:
        expires = created + timedelta(hours=1)
        expires_at = _fmt_z(expires)
        duration = 3600
        elapsed = 3600
    else:
        expires_at = None
        duration = None
        elapsed = int((end - created).total_seconds())
    target = (
        f'203.0.113.{index + 1}' if index < 250
        else f'10.0.{index // 250}.{index % 250 + 1}'
    )
    item = {
        'target': target,
        'scope': 'Ip',
        'scenario': f'scenario-{index:02d}-' + 'x' * 20,
        'origin': origin or ('crowdsec' if index % 2 == 0 else 'cscli'),
        'created_at': _fmt_z(created),
        'expires_at': expires_at,
        'duration_seconds': duration,
        'elapsed_seconds': elapsed,
    }
    item.update(overrides)
    return item


def rich_report():
    return make_report(
        items=[
            make_item(
                target='203.0.113.10',
                scope='Ip',
                scenario='crowdsecurity/ssh-bf',
                origin='crowdsec',
                created_at='2025-12-31T01:02:03Z',
                expires_at='2025-12-31T02:02:03Z',
                duration_seconds=3600,
                elapsed_seconds=3600,
            ),
            make_item(
                target='198.51.100.0/24',
                scope='Range',
                scenario='manual/traversal',
                origin='cscli',
                created_at='2025-12-31T03:00:00Z',
                expires_at=None,
                duration_seconds=None,
                elapsed_seconds=75600,
            ),
        ],
        capi={
            'count': 3,
            'by_scenario': [
                {'scenario': 'crowdsecurity/http-probing', 'count': 2},
                {'scenario': 'crowdsecurity/ssh-bf', 'count': 1},
            ],
        },
    )


# ---------------------------------------------------------------------------
# 配置解析辅助
# ---------------------------------------------------------------------------

def test_parse_enabled_truthy_set_and_false_values():
    for value in ('1', 'true', 'TRUE', ' yes ', 'On', '是', '开'):
        assert logic.parse_enabled(value) is True
    for value in (None, '', '0', 'false', 'no', 'off', '关', 'random', False, 0):
        assert logic.parse_enabled(value) is False
    assert logic.parse_enabled(True) is True
    assert logic.parse_enabled(1) is True
    assert logic.parse_enabled(0) is False


def test_resolve_group_id_primary_fallback_and_invalid():
    assert logic.resolve_group_id('10000001', '20000002') == '10000001'
    assert logic.resolve_group_id(' 10000001 ', '20000002') == '10000001'
    assert logic.resolve_group_id('', '20000002') == '20000002'
    assert logic.resolve_group_id(None, ' 20000002 ') == '20000002'
    assert logic.resolve_group_id('', '') == ''
    assert logic.resolve_group_id('abc', '20000002') == ''
    assert logic.resolve_group_id('', 'abc') == ''
    assert logic.is_valid_group_id('123456789')
    assert not logic.is_valid_group_id('12a')
    assert not logic.is_valid_group_id('')


def test_parse_at_qqs_splits_and_dedupes():
    assert logic.parse_at_qqs('10000001, 10000002 10000001,\n10000003') == [
        '10000001', '10000002', '10000003',
    ]
    assert logic.parse_at_qqs('all, ,123,１２３') == ['123']
    assert logic.parse_at_qqs(['1', '2', '1']) == ['1', '2']
    assert logic.parse_at_qqs(None) == []
    assert logic.parse_at_qqs('') == []


def test_parse_poll_seconds_default_minimum_and_invalid():
    assert logic.parse_poll_seconds(None) == 300.0
    assert logic.parse_poll_seconds('') == 300.0
    assert logic.parse_poll_seconds('abc') == 300.0
    assert logic.parse_poll_seconds('0') == 300.0
    assert logic.parse_poll_seconds('-5') == 300.0
    assert logic.parse_poll_seconds('nan') == 300.0
    assert logic.parse_poll_seconds('inf') == 300.0
    assert logic.parse_poll_seconds('1') == 30.0
    assert logic.parse_poll_seconds('30') == 30.0
    assert logic.parse_poll_seconds('45') == 45.0
    assert logic.parse_poll_seconds(600) == 600.0


def test_resolve_state_path_absolute_relative_default(tmp_path):
    assert logic.resolve_state_path(None, tmp_path) == tmp_path / logic.DEFAULT_STATE_FILE_REL
    assert logic.resolve_state_path('custom/state.json', tmp_path) == tmp_path / 'custom/state.json'
    absolute = tmp_path / 'abs' / 'state.json'
    assert logic.resolve_state_path(str(absolute), tmp_path) == absolute
    with pytest.raises(ValueError):
        logic.resolve_state_path(
            '~this-user-should-not-exist-ybb-9f3/state.json', tmp_path,
        )


# ---------------------------------------------------------------------------
# validate_report
# ---------------------------------------------------------------------------

def test_validate_report_accepts_minimal_and_rich():
    minimal = logic.validate_report(make_report())
    assert minimal['report_id'] == '2026-01-01'
    assert minimal['items'] == []

    report = rich_report()
    normalized = logic.validate_report(report)
    assert normalized == report
    assert normalized is not report
    assert normalized['items'][0] is not report['items'][0]

    # 规范目标：无前缀 Ip、规范 CIDR Range、IPv6；时间/时长与窗口一致。
    ok = make_report(items=[
        make_item(target='203.0.113.10', scope='Ip'),
        make_item(target='2001:db8::1', scope='Ip',
                  expires_at=None, duration_seconds=None, elapsed_seconds=82800),
        make_item(target='2001:db8::/64', scope='Range',
                  origin='cscli', expires_at=None, duration_seconds=None,
                  elapsed_seconds=82800),
    ])
    assert len(logic.validate_report(ok)['items']) == 3
    assert logic.validate_report(ok)['items'][0]['scope'] == 'Ip'
    # 边界：created_at 正好等于窗口起点、scenario 128 字符。
    boundary = make_report(items=[make_item(
        created_at='2025-12-31T00:00:00Z',
        expires_at='2026-01-01T00:00:00Z',
        duration_seconds=86400,
        elapsed_seconds=86400,
        scenario='s' * 128,
    )])
    assert logic.validate_report(boundary)['items'][0]['elapsed_seconds'] == 86400
    # capi 相同 count 时按 scenario 升序。
    sorted_capi = make_report(capi={
        'count': 4,
        'by_scenario': [
            {'scenario': 'a', 'count': 2},
            {'scenario': 'b', 'count': 2},
        ],
    })
    assert logic.validate_report(sorted_capi)['capi']['count'] == 4


@pytest.mark.parametrize('mutate', [
    lambda r: r.pop('capi'),
    lambda r: r.update(extra=1),
    lambda r: r.update(schema_version=2),
    lambda r: r.update(schema_version=True),
    lambda r: r.update(report_id='2026-02-30'),
    lambda r: r.update(report_id='2026-1-1'),
    lambda r: r.update(report_id='2026-01-02'),  # 窗口与 report_id 不一致
    lambda r: r.update(generated_at='2026-01-01T00:05:00+00:00'),
    lambda r: r.update(generated_at='2026-01-01T00:05:00.123Z'),
    lambda r: r.update(generated_at='2026-01-01 00:05:00Z'),
    lambda r: r.update(generated_at='2025-12-31T23:59:59Z'),  # 早于窗口结束
    lambda r: r.update(window_start='not-time'),
    lambda r: r.update(window_start='2025-12-31T00:00:00+00:00'),
    lambda r: r.update(window_start='2025-12-31T00:00:00.123Z'),
    lambda r: r.update(window_start='2025-12-30T00:00:00Z'),
    lambda r: r.update(window_end='2026-01-02T00:00:00Z'),
    lambda r: r.update(window_end='2026-13-01T00:00:00Z'),
    lambda r: r.update(backfilled=1),
    lambda r: r.update(backfilled=None),
    lambda r: r.update(items={}),
    lambda r: r.update(capi={'count': 0}),
    lambda r: r.update(capi={'count': 0, 'by_scenario': [], 'extra': 1}),
    lambda r: r.update(capi={'count': -1, 'by_scenario': []}),
    lambda r: r.update(capi={'count': True, 'by_scenario': []}),
    lambda r: r.update(capi={'count': 0, 'by_scenario': {}}),
    lambda r: r.update(capi={'count': 0, 'by_scenario': [{'scenario': 'x'}]}),
    lambda r: r.update(capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': 1, 'y': 1}]}),
    lambda r: r.update(capi={'count': 1, 'by_scenario': [{'scenario': 'a\nb', 'count': 1}]}),
    lambda r: r.update(capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': True}]}),
    lambda r: r.update(capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': -1}]}),
    lambda r: r.update(capi={'count': 1, 'by_scenario': [{'scenario': 'x', 'count': 0}]}),
    lambda r: r.update(capi={'count': 2, 'by_scenario': [{'scenario': 'x', 'count': 1}]}),
    lambda r: r.update(capi={'count': 2, 'by_scenario': [
        {'scenario': 'x', 'count': 1}, {'scenario': 'x', 'count': 1},
    ]}),
    lambda r: r.update(capi={'count': 2, 'by_scenario': [
        {'scenario': 'b', 'count': 1}, {'scenario': 'a', 'count': 1},
    ]}),
    lambda r: r.update(capi={'count': 3, 'by_scenario': [
        {'scenario': 'a', 'count': 1}, {'scenario': 'b', 'count': 2},
    ]}),
])
def test_validate_report_rejects_bad_top_level_and_capi(mutate):
    report = make_report()
    mutate(report)
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report(report)


@pytest.mark.parametrize('item_mutate', [
    lambda i: i.pop('target'),
    lambda i: i.update(extra=1),
    lambda i: i.update(target='not-an-ip'),
    lambda i: i.update(target='999.1.1.1'),
    lambda i: i.update(target='203.0.113.1/24', scope='Range'),
    lambda i: i.update(target=' 203.0.113.1'),
    lambda i: i.update(target='fe80::1%eth0'),
    lambda i: i.update(target='203.0.113.1/33', scope='Range'),
    lambda i: i.update(target='203.0.113.0/24', scope='Ip'),
    lambda i: i.update(target='203.0.113.10', scope='Range'),
    lambda i: i.update(target='203.0.113.10', scope='ip'),
    lambda i: i.update(target='203.0.113.10/32', scope='Range'),
    lambda i: i.update(target='::ffff:203.0.113.10', scope='Ip'),
    lambda i: i.update(target=123),
    lambda i: i.update(origin='other'),
    lambda i: i.update(scenario=''),
    lambda i: i.update(scenario='x' * 129),
    lambda i: i.update(scenario='bad\nscenario'),
    lambda i: i.update(scenario=' leading'),
    lambda i: i.update(scenario='trailing '),
    lambda i: i.update(scenario='   '),
    lambda i: i.update(scenario=123),
    lambda i: i.update(created_at='2025-12-31'),
    lambda i: i.update(created_at='2025-12-31T01:00:00'),
    lambda i: i.update(created_at='2025-12-31T01:00:00+00:00'),
    lambda i: i.update(created_at='2025-12-31T01:00:00.5Z'),
    lambda i: i.update(created_at='2026-01-01T00:00:00Z'),
    lambda i: i.update(created_at='2025-12-30T23:59:59Z'),
    lambda i: i.update(expires_at='bad'),
    lambda i: i.update(expires_at='2025-12-31T05:00:00+00:00'),
    lambda i: i.update(expires_at='2025-12-31T05:00:00.123Z'),
    lambda i: i.update(expires_at=None, duration_seconds=14400),
    lambda i: i.update(duration_seconds=None),
    lambda i: i.update(duration_seconds=14401),
    lambda i: i.update(duration_seconds=-1),
    lambda i: i.update(duration_seconds=True),
    lambda i: i.update(duration_seconds=1.5),
    lambda i: i.update(elapsed_seconds=None),
    lambda i: i.update(elapsed_seconds=14399),
    lambda i: i.update(elapsed_seconds=-1),
    lambda i: i.update(elapsed_seconds=False),
])
def test_validate_report_rejects_bad_items(item_mutate):
    item = make_item()
    item_mutate(item)
    report = make_report(items=[item])
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report(report)


@pytest.mark.parametrize('scenario', [
    'crowdsecurity/ssh-bf',
    '场景-测试',
    'a b',              # 中间 ASCII 空格可打印
    's' * 128,
    '😀',
    '~!@#$%^&*()_+',
])
def test_validate_report_accepts_printable_scenarios(scenario):
    normalized = logic.validate_report(make_report(items=[make_item(scenario=scenario)]))
    assert normalized['items'][0]['scenario'] == scenario


@pytest.mark.parametrize('scenario', [
    'a\u00a0b',   # NBSP
    'a\u200bb',   # 零宽空格
    'a\u200db',   # ZWJ
    'a\u3000b',   # 全角空格
    'a\u200eb',   # LRM
    'a\ufeffb',   # BOM / ZWNBSP
    'a\u2028b',   # 行分隔符
    ' leading',
    'trailing ',
    'a\nb',
    'a\x1bb',
    's' * 129,
    '',
])
def test_validate_report_rejects_nonprintable_or_bad_scenarios(scenario):
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report(make_report(items=[make_item(scenario=scenario)]))
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report(make_report(capi={
            'count': 1,
            'by_scenario': [{'scenario': scenario, 'count': 1}],
        }))


def test_validate_report_scenario_matrix_matches_printable_rule():
    # 与 server CLI 完全一致：strip 不变 + isprintable + 无控制符 + 1..128。
    samples = [
        'ok', 'a b', '场景', '😀', 'x' * 128,
        'a\u00a0b', 'a\u200bb', 'a\u200db', 'a\u3000b',
        ' lead', 'trail ', 'a\tb', 'a\nb', '', 'x' * 129,
    ]
    for scenario in samples:
        expected = (
            isinstance(scenario, str)
            and 1 <= len(scenario) <= 128
            and scenario == scenario.strip()
            and scenario.isprintable()
            and logic._has_control(scenario) is False
        )
        assert logic._valid_scenario(scenario) is expected, repr(scenario)


def test_validate_report_rejects_non_dict_and_item_not_object():
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report([])
    with pytest.raises(logic.ReportValidationError):
        logic.validate_report(make_report(items=['bad']))


# ---------------------------------------------------------------------------
# 时间与时长
# ---------------------------------------------------------------------------

def test_format_cst_conversion_and_failure():
    assert logic.format_cst('2027-01-01T00:00:00Z') == '2027-01-01 08:00:00 CST'
    assert logic.format_cst('2026-12-31T16:00:00Z') == '2027-01-01 00:00:00 CST'
    assert logic.format_cst('2027-01-01T08:00:00+08:00') == '2027-01-01 08:00:00 CST'
    assert logic.format_cst('2027-01-01T00:00:00.123456Z') == '2027-01-01 08:00:00 CST'
    for bad in (None, '', 'bad', '2027-01-01T00:00:00', 123, '2027-13-01T00:00:00Z'):
        assert logic.format_cst(bad) == '-'


@pytest.mark.parametrize('seconds, expected', [
    (None, '永久'),
    (0, '0秒'),
    (59, '59秒'),
    (60, '1分钟'),
    (3599, '59分钟'),
    (3600, '1小时'),
    (3660, '1小时1分钟'),
    (86399, '23小时59分钟'),
    (86400, '1天'),
    (90000, '1天1小时'),
    (365 * 86400, '1年'),
    (365 * 86400 + 2 * 86400, '1年2天'),
    (2 * 365 * 86400 + 86400, '2年1天'),
])
def test_humanize_duration_boundaries(seconds, expected):
    assert logic.humanize_duration(seconds) == expected


# ---------------------------------------------------------------------------
# render_pages 与 build_message_parts
# ---------------------------------------------------------------------------

def test_render_pages_exact_single_page_layout():
    pages = logic.render_pages(rich_report())
    assert len(pages) == 1
    page = pages[0]
    assert len(page) <= 1200
    assert '（第 ' not in page
    lines = page.splitlines()
    assert lines[0] == '【CrowdSec 每日封禁日报】2026-01-01（CST）'
    assert lines[1] == '统计窗口：2025-12-31 08:00:00 CST ~ 2026-01-01 08:00:00 CST'
    assert lines[2] == '摘要：本机检测 1 条｜手动 1 条'
    assert lines[3] == '一、本机检测（origin=crowdsec，1 条）'
    assert lines[4] == '1. 203.0.113.10｜scope=Ip｜crowdsecurity/ssh-bf｜来源 crowdsec'
    assert lines[5] == (
        '   创建 2025-12-31 09:02:03 CST｜封禁 1小时｜已封 1小时｜'
        '到期 2025-12-31 10:02:03 CST'
    )
    assert lines[6] == '二、手动封禁（origin=cscli，1 条）'
    assert lines[7] == '2. 网段 198.51.100.0/24｜scope=Range｜manual/traversal｜来源 cscli'
    assert lines[8] == (
        '   创建 2025-12-31 11:00:00 CST｜封禁 永久｜已封 21小时｜到期 永久'
    )
    assert len(lines) == 9
    assert 'CAPI' not in page
    assert '三、' not in page


def test_render_pages_empty_sections_backfill_and_zero_capi():
    report = make_report(backfilled=True, capi={'count': 0, 'by_scenario': []})
    page = logic.render_pages(report)[0]
    assert page.splitlines()[0] == '【CrowdSec 每日封禁日报】2026-01-01（CST）（补发）'
    assert '摘要：本机检测 0 条｜手动 0 条' in page
    assert page.count('（无）') == 2
    assert 'CAPI' not in page
    assert '\n- ' not in page
    assert page.splitlines()[2] == '摘要：本机检测 0 条｜手动 0 条'


def test_render_pages_many_items_paginates_without_loss():
    items = [valid_item(index) for index in range(60)]
    report = make_report(items=items, capi={'count': 0, 'by_scenario': []})
    pages = logic.render_pages(report)
    assert len(pages) > 1
    total = len(pages)
    for number, page in enumerate(pages, start=1):
        assert len(page) <= 1200
        assert page.endswith(f'\n（第 {number}/{total} 页）')
    contents = [page[: -(len(f'\n（第 {number}/{total} 页）'))] for number, page in enumerate(pages, start=1)]
    rebuilt = '\n'.join(contents)
    for index in range(60):
        assert f'203.0.113.{index + 1}' in rebuilt
        assert f'scenario-{index:02d}' in rebuilt
    # 两组编号跨组连续：最后一条手动组编号 = 30 本机 + 30 手动 = 60。
    assert '\n60. 203.0.113.60' in rebuilt
    assert '\n1. 203.0.113.1' in rebuilt
    assert 'CAPI' not in rebuilt
    assert '三、' not in rebuilt


def test_render_pages_local_and_manual_pagination_boundaries_without_capi():
    items = [valid_item(index) for index in range(30)]
    report = make_report(items=items, capi={'count': 0, 'by_scenario': []})
    pages = logic.render_pages(report)
    assert len(pages) >= 2
    total = len(pages)
    for number, page in enumerate(pages, start=1):
        assert len(page) <= 1200
        assert page.endswith(f'\n（第 {number}/{total} 页）')
        assert 'CAPI' not in page and '三、' not in page
        assert '摘要：本机检测' not in page or number == 1
    contents = [
        page[: -(len(f'\n（第 {number}/{total} 页）'))]
        for number, page in enumerate(pages, start=1)
    ]
    rebuilt = '\n'.join(contents)
    assert '摘要：本机检测 15 条｜手动 15 条' in rebuilt
    assert '一、本机检测（origin=crowdsec，15 条）' in rebuilt
    assert '二、手动封禁（origin=cscli，15 条）' in rebuilt
    for index in range(30):
        assert f'203.0.113.{index + 1}' in rebuilt
        assert f'scenario-{index:02d}' in rebuilt
    # 分页重算后仍不超 1200 / 不截断（抽检首尾页）。
    for page in (pages[0], pages[-1]):
        assert len(page) <= 1200


def test_render_pages_can_exceed_200_pages_marker():
    # 章节/条目无数量上限；插件层对 >200 页发送前拦截（B1）。
    items = [valid_item(index, scenario=f'scenario-{index:04d}-' + 'x' * 20)
             for index in range(2000)]
    pages = logic.render_pages(make_report(items=items))
    assert len(pages) > 200
    for page in pages[:3]:
        assert len(page) <= 1200


def test_render_pages_custom_max_chars_and_overlong_block_slicing():
    report = make_report(items=[make_item(
        scenario='s' * 128, origin='crowdsec',
    )])
    pages = logic.render_pages(report, max_chars=140)
    assert len(pages) > 1
    for number, page in enumerate(pages, start=1):
        assert len(page) <= 140
        assert page.endswith(f'\n（第 {number}/{len(pages)} 页）')
    contents = []
    for number, page in enumerate(pages, start=1):
        footer = f'\n（第 {number}/{len(pages)} 页）'
        contents.append(page[:-len(footer)])
    joined = ''.join(contents)
    assert 's' * 128 in joined
    assert '203.0.113.10' in joined
    assert 'CAPI' not in joined
    assert '三、' not in joined


def test_build_message_parts_at_only_first_page():
    assert logic.build_message_parts('body', at_qqs='1001,1002') == [
        {'type': 'text', 'data': {'text': 'body'}},
    ]
    parts = logic.build_message_parts('body', at_qqs='10000001, 10000002 10000001', include_at=True)
    assert parts == [
        {'type': 'at', 'data': {'qq': '10000001'}},
        {'type': 'text', 'data': {'text': ' '}},
        {'type': 'at', 'data': {'qq': '10000002'}},
        {'type': 'text', 'data': {'text': ' '}},
        {'type': 'text', 'data': {'text': 'body'}},
    ]
    assert logic.build_message_parts('body', at_qqs='', include_at=True) == [
        {'type': 'text', 'data': {'text': 'body'}},
    ]


def test_backoff_increments_and_caps():
    assert [logic.backoff(n) for n in range(1, 11)] == [
        60, 120, 240, 480, 960, 1800, 1800, 1800, 1800, 1800,
    ]
    assert logic.backoff(0) == 60


# ---------------------------------------------------------------------------
# 本地状态
# ---------------------------------------------------------------------------

def make_state_record(**overrides):
    record = {
        'status': 'sending',
        'total_pages': 2,
        'message_ids': [11],
        'updated_at': '2027-01-01T00:00:00Z',
        'acked_at': None,
    }
    record.update(overrides)
    return record


def test_normalize_state_keeps_valid_and_drops_bad_entries():
    raw = {
        'schema_version': 1,
        'reports': {
            '2027-01-01': make_state_record(),
            '2027-01-02': make_state_record(
                status='acked', message_ids=[1, 2],
                acked_at='2027-01-02T00:00:00Z', extra='drop',
            ),
            'bad-date': make_state_record(),
            '2027-02-30': make_state_record(),
            '2027-01-03': make_state_record(status='unknown'),
            '2027-01-04': make_state_record(total_pages=0),
            '2027-01-05': make_state_record(message_ids=[1, 1], total_pages=2),
            '2027-01-06': make_state_record(message_ids=[1, 2, 3], total_pages=2),
            '2027-01-07': make_state_record(message_ids=[True]),
            '2027-01-08': make_state_record(updated_at='bad'),
            '2027-01-09': make_state_record(acked_at='bad'),
            '2027-01-10': make_state_record(message_ids=[10 ** 64], total_pages=2),
            '2027-01-11': make_state_record(message_ids=[-(10 ** 64)], total_pages=2),
            '2027-01-12': make_state_record(message_ids=[-930645990], total_pages=2),
            '2027-01-13': make_state_record(message_ids=[-1, 2], total_pages=2),
            '2027-01-14': make_state_record(message_ids=[-1, -1], total_pages=2),
        },
    }
    state = logic.normalize_state(raw)
    assert set(state['reports']) == {
        '2027-01-01', '2027-01-02', '2027-01-12', '2027-01-13',
    }
    assert state['reports']['2027-01-12']['message_ids'] == [-930645990]
    assert state['reports']['2027-01-13']['message_ids'] == [-1, 2]
    assert set(state['reports']['2027-01-02']) == {
        'status', 'total_pages', 'message_ids', 'updated_at', 'acked_at',
    }
    assert logic.normalize_state(None) == logic.new_state()
    assert logic.normalize_state({'schema_version': 2, 'reports': {}}) == logic.new_state()
    assert logic.normalize_state({'schema_version': 1, 'reports': []}) == logic.new_state()


def test_prune_acked_retention_30_days():
    now = datetime(2027, 3, 1, tzinfo=timezone.utc).timestamp()
    raw = {
        'schema_version': 1,
        'reports': {
            '2027-01-01': make_state_record(
                status='acked', message_ids=[1, 2],
                acked_at='2027-01-01T00:00:00Z',
            ),
            '2027-01-31': make_state_record(
                status='acked', message_ids=[3, 4],
                acked_at='2027-01-31T00:00:00Z',
            ),
            '2027-01-31': make_state_record(
                status='sent_unacked', message_ids=[5, 6],
                acked_at='2027-01-01T00:00:00Z',
            ),
            '2027-02-01': make_state_record(
                status='conflict', message_ids=[7, 8],
            ),
        },
    }
    pruned = logic.prune_acked(raw, now)
    assert '2027-01-01' not in pruned['reports']
    assert set(pruned['reports']) == {'2027-01-31', '2027-02-01'}
    # 30 天边界：正好 30 天也被清理。
    exact_raw = {'schema_version': 1, 'reports': {
        '2027-01-30': make_state_record(
            status='acked', message_ids=[1, 2],
            acked_at='2027-01-30T00:00:00Z',
        ),
    }}
    exact = logic.prune_acked(exact_raw, now)
    assert exact['reports'] == {}


# ---------------------------------------------------------------------------
# runner argv 与响应解析
# ---------------------------------------------------------------------------

def test_runner_argv_builders_and_validation():
    assert logic.build_pending_argv('/usr/bin/python', '/opt/runner.py') == [
        '/usr/bin/python', '-I', '/opt/runner.py', 'report-pending',
    ]
    assert logic.build_ack_argv(
        '/usr/bin/python', '/opt/runner.py', '2027-01-01', [101, 202],
    ) == [
        '/usr/bin/python', '-I', '/opt/runner.py',
        'report-ack', '2027-01-01', '101,202',
    ]
    for bad_id in ('', '2027-02-30', '2027-1-1', 'not-date', 20270101):
        with pytest.raises(ValueError):
            logic.build_ack_argv('py', '/r.py', bad_id, [1])
    for bad_ids in (
        [], [0], [True], [1, 1], [-1, -1], list(range(1, 202)), ['1'], '1',
        [10 ** 64], [logic.MAX_MESSAGE_ID + 1],
        [-(10 ** 64)], [-(logic.MAX_MESSAGE_ID + 1)],
        [1.5], ['-1'], 123,
    ):
        with pytest.raises(ValueError):
            logic.build_ack_argv('py', '/r.py', '2027-01-01', bad_ids)
    ids_200 = list(range(1, 201))
    argv = logic.build_ack_argv('py', '/r.py', '2027-01-01', ids_200)
    assert argv[-1] == ','.join(str(i) for i in ids_200)
    assert len(argv[-1].split(',')) == 200
    # 支持负数与正负混合；64 位绝对值边界可接受。
    max_id = logic.MAX_MESSAGE_ID
    signed = [282238862, -930645990, max_id, -max_id]
    assert logic.validate_message_ids(signed) == signed
    argv = logic.build_ack_argv('py', '/r.py', '2027-01-01', signed)
    assert argv[-1] == '282238862,-930645990,' + str(max_id) + ',' + str(-max_id)
    mixed_200 = [index if index % 2 else -index for index in range(1, 201)]
    argv = logic.build_ack_argv('py', '/r.py', '2027-01-01', mixed_200)
    parts = argv[-1].split(',')
    assert len(parts) == 200 and parts[0] == '1' and parts[1] == '-2'
    assert len(argv[-1]) <= logic.MAX_ACK_CSV_CHARS


def test_parse_runner_stdout_and_pending_response():
    assert logic.parse_runner_stdout('{"ok": true}') == {'ok': True}
    for bad in ('', 'not-json', '[]', None, 123):
        with pytest.raises(logic.RunnerProtocolError):
            logic.parse_runner_stdout(bad)

    report = rich_report()
    reports = logic.parse_pending_response({'ok': True, 'reports': [report]})
    assert reports == [report]
    assert logic.parse_pending_response({'ok': True, 'reports': []}) == []

    # 严格升序且无重复。
    first = make_report(report_id='2027-01-01')
    second = make_report(report_id='2027-01-02')
    assert [r['report_id'] for r in logic.parse_pending_response(
        {'ok': True, 'reports': [first, second]}
    )] == ['2027-01-01', '2027-01-02']
    for bad_reports in (
        [second, first],
        [first, first],
        [make_report(schema_version=2)],
        [first, second, first],
        'not-list',
    ):
        with pytest.raises(logic.RunnerProtocolError):
            logic.parse_pending_response({'ok': True, 'reports': bad_reports})
    with pytest.raises(logic.RunnerProtocolError) as exc_info:
        logic.parse_pending_response({'ok': False, 'error_code': 'FORBIDDEN'})
    assert exc_info.value.category == 'FORBIDDEN'
    with pytest.raises(logic.RunnerProtocolError):
        logic.parse_pending_response({'ok': 'yes', 'reports': []})


def test_parse_ack_response_branches():
    ok = {
        'ok': True,
        'report_id': '2027-01-01',
        'message_ids': [101, 202],
        'idempotent_replay': False,
        'delivered_at': '2027-01-02T00:00:05Z',
    }
    result = logic.parse_ack_response(ok, '2027-01-01', [101, 202])
    assert result.outcome == 'acked' and result.idempotent_replay is False
    assert logic.parse_ack_response(
        dict(ok, idempotent_replay=True), '2027-01-01', [101, 202],
    ).idempotent_replay is True

    for bad in (
        dict(ok, report_id='2027-01-02'),
        dict(ok, message_ids=[202, 101]),
        dict(ok, message_ids=[101]),
        dict(ok, message_ids=[101, True]),
        dict(ok, idempotent_replay=1),
        dict(ok, delivered_at='bad'),
        dict(ok, delivered_at='2027-01-02T00:00:05+00:00'),
        dict(ok, delivered_at='2027-01-02T00:00:05.123Z'),
        dict(ok, message_ids=[0]),
        dict(ok, message_ids=[10 ** 64]),
        {'ok': True},
    ):
        with pytest.raises(logic.RunnerProtocolError):
            logic.parse_ack_response(bad, '2027-01-01', [101, 202])
    conflicted = logic.parse_ack_response(
        {'ok': False, 'outcome': 'rejected', 'uncertain': True, 'error_code': 'REPORT_NOT_FOUND'},
        '2027-01-01', [101, 202],
    )
    assert conflicted.outcome == 'unknown'

    def ack(payload):
        return logic.parse_ack_response(payload, '2027-01-01', [101, 202])

    assert ack({
        'ok': False, 'outcome': 'rejected', 'uncertain': False,
        'error_code': 'REPORT_NOT_FOUND',
    }).outcome == 'done'
    assert ack({
        'ok': False, 'outcome': 'rejected', 'uncertain': False,
        'error_code': 'REPORT_NOT_PENDING',
    }).outcome == 'done'
    conflict = ack({
        'ok': False, 'outcome': 'rejected', 'uncertain': False,
        'error_code': 'ACK_CONFLICT',
    })
    assert conflict.outcome == 'conflict'
    rejected = ack({
        'ok': False, 'outcome': 'rejected', 'uncertain': False,
        'error_code': 'VALIDATION_ERROR',
    })
    assert rejected.outcome == 'rejected' and rejected.error_code == 'VALIDATION_ERROR'
    unknown = ack({
        'ok': False, 'outcome': 'unknown', 'uncertain': True,
        'error_code': 'HOST_OPERATION_FAILED',
    })
    assert unknown.outcome == 'unknown'
    assert ack({
        'ok': False, 'outcome': 'unknown', 'uncertain': True,
    }).error_code == 'HOST_OPERATION_FAILED'
    internal = ack({
        'ok': False, 'outcome': 'unknown', 'uncertain': True,
        'error_code': 'INTERNAL_ERROR',
    })
    assert internal.outcome == 'unknown' and internal.error_code == 'INTERNAL_ERROR'


def test_parse_ack_response_signed_message_ids():
    ok = {
        'ok': True,
        'report_id': '2027-01-01',
        'message_ids': [282238862, -930645990, -1906043843],
        'idempotent_replay': False,
        'delivered_at': '2027-01-02T00:00:05Z',
    }
    result = logic.parse_ack_response(
        ok, '2027-01-01', [282238862, -930645990, -1906043843],
    )
    assert result.outcome == 'acked'
    # 精确值与顺序比较：符号翻转、重排、缺项、0、bool、超 64 位均拒绝。
    expected = [282238862, -930645990, -1906043843]
    for bad_ids in (
        [-282238862, -930645990, -1906043843],
        [-1906043843, -930645990, 282238862],
        [282238862, -930645990],
        [282238862, 0, -1906043843],
        [282238862, True, -1906043843],
        [282238862, -930645990, -(10 ** 64)],
    ):
        with pytest.raises(logic.RunnerProtocolError):
            logic.parse_ack_response(
                dict(ok, message_ids=bad_ids), '2027-01-01', expected,
            )
    assert logic.parse_ack_response(
        dict(ok, message_ids=[-logic.MAX_MESSAGE_ID]),
        '2027-01-01', [-logic.MAX_MESSAGE_ID],
    ).outcome == 'acked'
