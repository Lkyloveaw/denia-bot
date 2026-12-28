"""Grafana 告警纯逻辑：解析、消息格式、状态机。"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import grafana_alert_logic as logic  # noqa: E402

T0 = 1_800_000_000.0


def raw_alert(
    name='HighCPU',
    severity='critical',
    fingerprint='fp-1',
    *,
    instance='host1:9100',
    summary='CPU 使用率过高',
    description='CPU 使用率 95%',
    starts_at='2026-12-28T12:00:00Z',
    labels=None,
    annotations=None,
    generator_url='https://grafana.example/alert/1',
):
    item = {
        'labels': labels if labels is not None else {
            'alertname': name,
            'severity': severity,
            'instance': instance,
        },
        'annotations': annotations if annotations is not None else {
            'summary': summary,
            'description': description,
        },
        'startsAt': starts_at,
        'endsAt': '0001-01-01T00:00:00Z',
        'status': {'state': 'active', 'silencedBy': [], 'inhibitedBy': []},
        'generatorURL': generator_url,
    }
    if fingerprint is not None:
        item['fingerprint'] = fingerprint
    return item


def parsed(*alerts):
    return logic.parse_alerts(list(alerts))


def mark_all_sent(state, notifications, sent_at):
    for notification in notifications:
        state = logic.mark_notification_sent(state, notification, sent_at=sent_at)
    return state


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def test_parse_alerts_maps_alertmanager_v2_fields():
    alerts = parsed(raw_alert())
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert['fingerprint'] == 'fp-1'
    assert alert['alertname'] == 'HighCPU'
    assert alert['severity'] == 'critical'
    assert alert['instance'] == 'host1:9100'
    assert alert['summary'] == 'CPU 使用率过高'
    assert alert['description'] == 'CPU 使用率 95%'
    assert alert['labels']['severity'] == 'critical'
    assert alert['annotations']['summary'] == 'CPU 使用率过高'
    assert alert['startsAt'] == '2026-12-28T12:00:00Z'
    assert alert['endsAt'] == '0001-01-01T00:00:00Z'
    assert alert['status']['state'] == 'active'
    assert alert['generatorURL'] == 'https://grafana.example/alert/1'
    assert logic.format_cst(alert['starts_at_ts']) == '2026-12-28 20:00:00 CST'


def test_parse_alerts_accepts_wrapped_payload_and_empty_list():
    assert parsed() == []
    wrapped = logic.parse_alerts({'alerts': [raw_alert()]})
    data_wrapped = logic.parse_alerts({'data': [raw_alert(fingerprint='fp-2')]})
    assert wrapped[0]['fingerprint'] == 'fp-1'
    assert data_wrapped[0]['fingerprint'] == 'fp-2'


def test_missing_fingerprint_hashes_alertname_and_sorted_labels():
    one = parsed(raw_alert(fingerprint=None))[0]
    reordered = parsed(raw_alert(
        fingerprint=None,
        labels={'instance': 'host1:9100', 'severity': 'critical', 'alertname': 'HighCPU'},
    ))[0]
    other = parsed(raw_alert(name='DiskFull', fingerprint=None))[0]
    assert one['fingerprint'] == reordered['fingerprint']
    assert one['fingerprint'] != other['fingerprint']
    assert len(one['fingerprint']) == 64


def test_parse_and_format_missing_severity_fall_back_to_unknown():
    item = raw_alert(fingerprint='fp-no-sev')
    item['labels'].pop('severity', None)
    alert = logic.parse_alerts([item])[0]
    assert alert['severity'] == 'unknown'
    assert '严重级别: unknown' in logic.format_alert_text(alert)


def test_parse_rejects_invalid_payload_instead_of_looking_empty():
    with pytest.raises(logic.AlertParseError):
        logic.parse_alerts(None)
    with pytest.raises(logic.AlertParseError):
        logic.parse_alerts({'error': 'forbidden'})
    with pytest.raises(logic.AlertParseError):
        logic.parse_alerts(['not-an-object'])
    with pytest.raises(logic.AlertParseError):
        logic.parse_alerts([{'labels': 'not-a-dict'}])


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------

def test_format_alert_text_is_plain_text_with_cst_and_fields():
    alert = parsed(raw_alert())[0]
    text = logic.format_alert_text(alert, 'firing')
    assert '[firing]' in text
    assert 'HighCPU' in text
    assert 'critical' in text
    assert '2026-12-28 20:00:00 CST' in text
    assert 'host1:9100' in text
    assert 'CPU 使用率过高' in text
    assert 'CPU 使用率 95%' in text
    assert 'https://grafana.example/alert/1' in text
    assert '**' not in text and '`' not in text


def test_resolved_text_contains_resolved_status_and_times():
    alert = parsed(raw_alert())[0]
    resolved_at = 1_800_000_000.0  # 2027-01-15 16:00:00 CST
    text = logic.format_alert_text(alert, 'resolved', resolved_at=resolved_at)
    assert '[resolved]' in text
    assert '开始时间: 2026-12-28 20:00:00 CST' in text
    assert '时间: 2027-01-15 16:00:00 CST' in text


def test_message_parts_prefix_at_segments_and_empty_ats():
    parts = logic.build_message_parts('正文', '10000001,10000002')
    assert parts[0] == {'type': 'at', 'data': {'qq': '10000001'}}
    assert parts[2] == {'type': 'at', 'data': {'qq': '10000002'}}
    assert parts[-1] == {'type': 'text', 'data': {'text': '正文'}}
    assert all('@' not in part['data'].get('text', '') for part in parts)

    no_at = logic.build_message_parts('正文', '')
    assert no_at == [{'type': 'text', 'data': {'text': '正文'}}]


def test_parse_at_qqs_dedupes_and_ignores_non_numeric():
    assert logic.parse_at_qqs('10000001, 10000001，all; abc 10000002') == [
        '10000001', '10000002',
    ]
    assert logic.parse_at_qqs('') == []
    assert logic.parse_at_qqs(None) == []


def test_notification_parts_use_configured_ats_and_truncate_long_text():
    alert = parsed(raw_alert(description='长' * 5000))[0]
    parts = logic.build_notification_parts(
        {'kind': 'firing', 'fingerprint': 'fp-1', 'alert': alert, 'created_at': T0},
        at_qqs='', max_chars=1200,
    )
    assert len(parts) == 1
    body = parts[0]['data']['text']
    assert len(body) <= 1200
    assert '…' in body
    assert body.startswith('【Grafana 告警】[firing]')
    assert '链接: https://grafana.example/alert/1' in body

    with_ats = logic.build_notification_parts(
        {'kind': 'firing', 'fingerprint': 'fp-1', 'alert': alert, 'created_at': T0},
        at_qqs='10000001,10000002',
        max_chars=100,
    )
    assert with_ats[0]['type'] == 'at'
    assert with_ats[-1]['data']['text'].startswith('【Grafana 告警】')
    assert len(with_ats[-1]['data']['text']) <= 100


def test_control_characters_are_removed_from_fields():
    alert = parsed(raw_alert(summary='摘要\x00\x1b[31m红', description='详情\r\n第二行'))[0]
    text = logic.format_alert_text(alert)
    assert '\x00' not in text and '\x1b' not in text
    assert '摘要[31m红' in text
    assert '详情\n第二行' in text


# ---------------------------------------------------------------------------
# 状态机
# ---------------------------------------------------------------------------

def test_firing_is_notified_once_and_repeats_after_interval():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()

    state, notifications = logic.process_poll(state, [alert], T0, repeat_seconds=14400)
    assert [item['kind'] for item in notifications] == ['firing']
    assert state['alerts']['fp-1']['last_notified'] is None
    state = mark_all_sent(state, notifications, T0)
    assert state['pending'] == []
    assert state['alerts']['fp-1']['last_notified'] == T0

    state, notifications = logic.process_poll(state, [alert], T0 + 14399, repeat_seconds=14400)
    assert notifications == []

    state, notifications = logic.process_poll(state, [alert], T0 + 14401, repeat_seconds=14400)
    assert [item['kind'] for item in notifications] == ['repeat']
    state = mark_all_sent(state, notifications, T0 + 14401)
    state, notifications = logic.process_poll(state, [alert], T0 + 14402, repeat_seconds=14400)
    assert notifications == []


def test_resolved_requires_two_successful_absences_and_only_once():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)

    state, notifications = logic.process_poll(state, [], T0 + 30)
    assert notifications == []
    assert state['alerts']['fp-1']['missing_polls'] == 1
    assert state['alerts']['fp-1']['status'] == 'firing'

    state, notifications = logic.process_poll(state, [], T0 + 60)
    assert [item['kind'] for item in notifications] == ['resolved']
    assert state['alerts']['fp-1']['status'] == 'resolved'
    state = mark_all_sent(state, notifications, T0 + 60)
    assert state['alerts']['fp-1']['resolved_notified_at'] == T0 + 60

    state, notifications = logic.process_poll(state, [], T0 + 90)
    assert notifications == []


def test_poll_error_never_resolves_and_resets_absence_streak():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)

    state, notifications = logic.process_poll(state, [], T0 + 30)
    assert notifications == []
    assert state['alerts']['fp-1']['missing_polls'] == 1

    state = logic.handle_poll_error(state)
    assert state['alerts']['fp-1']['status'] == 'firing'
    assert state['alerts']['fp-1']['missing_polls'] == 0

    state, notifications = logic.process_poll(state, [], T0 + 60)
    assert notifications == []
    assert state['alerts']['fp-1']['missing_polls'] == 1
    state, notifications = logic.process_poll(state, [], T0 + 90)
    assert [item['kind'] for item in notifications] == ['resolved']


def test_firing_again_after_resolved_notifies_again():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)
    state, _ = logic.process_poll(state, [], T0 + 30)
    state, notifications = logic.process_poll(state, [], T0 + 60)
    state = mark_all_sent(state, notifications, T0 + 60)

    state, notifications = logic.process_poll(state, [alert], T0 + 120)
    assert [item['kind'] for item in notifications] == ['firing']
    assert state['alerts']['fp-1']['status'] == 'firing'
    assert state['alerts']['fp-1']['last_notified'] is None
    assert state['alerts']['fp-1']['first_seen'] == T0 + 120

    state = mark_all_sent(state, notifications, T0 + 120)
    state, notifications = logic.process_poll(state, [alert], T0 + 150)
    assert notifications == []


def test_multiple_alerts_are_tracked_independently():
    first = parsed(raw_alert(name='HighCPU', fingerprint='fp-a'))[0]
    second = parsed(raw_alert(name='DiskFull', fingerprint='fp-b'))[0]
    state = logic.new_state()

    state, notifications = logic.process_poll(state, [first, second], T0)
    assert {item['fingerprint'] for item in notifications} == {'fp-a', 'fp-b'}
    state = mark_all_sent(state, notifications, T0)

    # 只看到第二条：第一条缺席一次，第二条重置缺席计数
    state, notifications = logic.process_poll(state, [second], T0 + 30)
    assert notifications == []
    assert state['alerts']['fp-a']['missing_polls'] == 1
    assert state['alerts']['fp-b']['missing_polls'] == 0

    # 再只看到第二条：第一条恢复，第二条仍 firing
    state, notifications = logic.process_poll(state, [second], T0 + 60)
    assert [item['kind'] for item in notifications] == ['resolved']
    assert notifications[0]['fingerprint'] == 'fp-a'
    assert state['alerts']['fp-a']['status'] == 'resolved'
    assert state['alerts']['fp-b']['status'] == 'firing'


def test_failed_delivery_keeps_pending_and_does_not_duplicate():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    assert len(notifications) == 1
    # 模拟发送失败：不调用 mark_notification_sent，下一轮仍在 pending 中。
    state, notifications = logic.process_poll(state, [alert], T0 + 30)
    assert len(notifications) == 1
    assert notifications[0]['kind'] == 'firing'
    assert state['alerts']['fp-1']['last_notified'] is None

    state = logic.mark_notification_sent(state, notifications[0], sent_at=T0 + 30)
    assert state['pending'] == []
    assert state['alerts']['fp-1']['last_notified'] == T0 + 30


def test_pending_firing_is_preserved_if_alert_resolves_before_delivery():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    assert [item['kind'] for item in notifications] == ['firing']

    state, _ = logic.process_poll(state, [], T0 + 30)
    state, notifications = logic.process_poll(state, [], T0 + 60)
    assert [item['kind'] for item in notifications] == ['firing', 'resolved']
    # 先成功投递 firing，再投递 resolved，两条都不丢。
    state = mark_all_sent(state, notifications[:1], T0 + 60)
    assert [item['kind'] for item in state['pending']] == ['resolved']
    state = mark_all_sent(state, state['pending'][:], T0 + 61)
    assert state['pending'] == []


def test_persisted_state_roundtrip_avoids_duplicate_alert_on_restart():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)

    restored = logic.normalize_state(json.loads(json.dumps(state)))
    restored, notifications = logic.process_poll(restored, [alert], T0 + 90)
    assert notifications == []

    # 上次运行没记录过的在报告警（例如手改状态/启动后新增）仍会补发。
    fresh = logic.new_state()
    fresh, notifications = logic.process_poll(fresh, [alert], T0 + 90)
    assert [item['kind'] for item in notifications] == ['firing']


def test_old_firing_state_still_repeats_after_restart():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)
    restored = logic.normalize_state(json.loads(json.dumps(state)))

    restored, notifications = logic.process_poll(restored, [alert], T0 + 14401, repeat_seconds=14400)
    assert [item['kind'] for item in notifications] == ['repeat']


def test_state_normalize_tolerates_corrupt_input_and_filters_pending():
    assert logic.normalize_state(None) == logic.new_state()
    assert logic.normalize_state('broken') == logic.new_state()
    normalized = logic.normalize_state({
        'version': 1,
        'alerts': {
            'fp-1': {'status': 'resolved', 'alert': raw_alert(), 'missing_polls': -2},
            'bad': 'not-a-dict',
        },
        'pending': [
            {'kind': 'firing', 'fingerprint': 'fp-1', 'alert': raw_alert()},
            {'kind': 'unknown', 'fingerprint': 'fp-1'},
            {'kind': 'resolved'},
        ],
    })
    assert set(normalized['alerts']) == {'fp-1'}
    assert normalized['alerts']['fp-1']['status'] == 'resolved'
    assert normalized['alerts']['fp-1']['missing_polls'] == 0
    assert len(normalized['pending']) == 1


def test_process_poll_does_not_mutate_input_state_or_alert():
    alert = parsed(raw_alert())[0]
    original_state = logic.new_state()
    snapshot_state = copy.deepcopy(original_state)
    snapshot_alert = copy.deepcopy(alert)
    logic.process_poll(original_state, [alert], T0)
    assert original_state == snapshot_state
    assert alert == snapshot_alert

def test_resolved_entries_are_pruned_after_retention_period():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0)
    state = mark_all_sent(state, notifications, T0)
    state, _ = logic.process_poll(state, [], T0 + 30)
    state, notifications = logic.process_poll(state, [], T0 + 60)
    state = mark_all_sent(state, notifications, T0 + 60)
    assert state['alerts']['fp-1']['status'] == 'resolved'
    assert state['alerts']['fp-1']['resolved_at'] == T0 + 60

    before_expiry = T0 + 60 + logic.RESOLVED_RETENTION_SECONDS - 1
    state, notifications = logic.process_poll(state, [], before_expiry)
    assert notifications == []
    assert 'fp-1' in state['alerts']

    at_expiry = T0 + 60 + logic.RESOLVED_RETENTION_SECONDS
    state, notifications = logic.process_poll(state, [], at_expiry)
    assert notifications == []
    assert 'fp-1' not in state['alerts']


def test_prune_state_caps_entries_but_keeps_pending_entry():
    state = logic.new_state()
    for index in range(510):
        fp = f'fp-{index:04d}'
        state['alerts'][fp] = {
            'status': 'resolved',
            'alert': raw_alert(fingerprint=fp),
            'first_seen': T0 + index,
            'last_notified': T0 + index,
            'missing_polls': 2,
            'resolved_at': T0 + index,
            'resolved_notified_at': T0 + index,
        }
    state['pending'].append({
        'kind': 'resolved', 'fingerprint': 'fp-0000', 'alert': raw_alert(fingerprint='fp-0000'),
        'first_seen': T0, 'created_at': T0,
    })
    pruned = logic.prune_state(state, T0 + 1000, retention_seconds=10**9, max_alerts=500)
    assert len(pruned['alerts']) == 500
    assert 'fp-0000' in pruned['alerts']
    assert 'fp-0509' in pruned['alerts']
    assert 'fp-0010' not in pruned['alerts']


def test_invalid_repeat_seconds_does_not_repeat_every_poll():
    alert = parsed(raw_alert())[0]
    state = logic.new_state()
    state, notifications = logic.process_poll(state, [alert], T0, repeat_seconds=14400)
    state = mark_all_sent(state, notifications, T0)

    for bad in (float('nan'), float('inf'), 0, -1, 'bad'):
        state, notifications = logic.process_poll(state, [alert], T0 + 1, repeat_seconds=bad)
        assert notifications == []
    state, notifications = logic.process_poll(state, [alert], T0 + 14401, repeat_seconds=14400)
    assert [item['kind'] for item in notifications] == ['repeat']
