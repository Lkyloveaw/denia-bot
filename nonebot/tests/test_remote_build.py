"""Use a disposable runner and real OneBot message objects, never a live bot or CI."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from tests.event_helpers import GROUP, group_event, private_event
from nonebot.adapters.onebot.v11 import Message
from plugins import remote_build as plugin
import remote_build_logic as logic


RUNNER = '''
import json, sys
from pathlib import Path
if sys.argv[1:] == ['--allowed-group']:
    print('123456789')
    sys.exit(0)
group, tag, directory, *options = sys.argv[1:]
assert group == '123456789'
assert options in ([], ['protect'])
assert tag in ('1.2.3', '0.0.0')
out = Path(directory)
(out / 'artifact.exe').write_bytes(b'MZ' + tag.encode())
meta = {
    'commit': 'a'*40, 'target': 'desktop', 'subject': '<b>test</b>', 'total time': '75s (1m 15s)',
    'filename': 'Ybbubble-1217-001-protect.exe' if options == ['protect'] else 'Ybbubble-1217-001.exe',
}
meta['version'] = tag
(out / 'result.json').write_text(json.dumps(meta), encoding='utf-8')
sys.exit(1 if tag == '0.0.0' else 0)
'''


def test_build_options():
    assert logic.parse_build_options('1.2.3') == logic.BuildOptions('1.2.3')
    assert logic.parse_build_options('1.2.3 protect') == logic.BuildOptions('1.2.3', True)
    assert logic.parse_build_options('feature/demo') == logic.BuildOptions('feature/demo', False, 'branch')
    assert logic.parse_build_options('feature/demo protect') == logic.BuildOptions('feature/demo', True, 'branch')
    for value in ('1.2.3 protect protect', '1.2.3 prod',
                  '1.2.3 1.2.4', '1.2', 'v1.2.3', '1.2.3 shell'):
        assert logic.parse_build_options(value) is None


def test_tag_and_branch_names():
    for tag in ('1.0.0', '1.2.3-beta.1', '1.2.3+build.5'):
        assert logic.valid_tag(tag)
    for tag in ('', '1.2', 'v1.0.0', '1.2.3 protect', '1.2.3/evil', '1.2.3;cmd'):
        assert not logic.valid_tag(tag), tag
    assert logic.valid_branch('feature/function')
    assert not logic.valid_branch('feature//function')
    assert not logic.valid_branch('refs/heads/main')


def test_runner_report_and_nonzero_exit(tmp_path):
    runner = tmp_path / 'test runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    report = logic.run(runner, GROUP, '1.2.3', tmp_path)
    assert not report.error and report.size and report.filename == 'Ybbubble-1217-001.exe'
    assert '&lt;b&gt;test&lt;/b&gt;' in report.html() and '<b>test</b>' not in report.html()
    assert '75s (1m 15s)' in report.plain()
    (tmp_path / 'artifact.exe').unlink()
    failed = logic.run(runner, GROUP, '0.0.0', tmp_path)
    assert failed.error and not failed.filename
    runner.write_text('pass', encoding='utf-8')
    empty = tmp_path / 'empty'
    empty.mkdir()
    assert logic.run(runner, GROUP, '1.2.3', empty).error


def test_protected_filename_is_accepted(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    report = logic.run(runner, GROUP, '1.2.3 protect', tmp_path)
    assert not report.error
    assert report.filename == 'Ybbubble-1217-001-protect.exe'

def test_rejects_invalid_exe_or_upload_name(tmp_path):
    runner = tmp_path / 'runner.py'
    for code in (RUNNER.replace("b'MZ'", "b'PK'"), RUNNER.replace('Ybbubble-', '../Ybbubble-'),
                 RUNNER.replace('001.exe', '001.zip')):
        runner.write_text(code, encoding='utf-8')
        report = logic.run(runner, GROUP, '1.2.3', tmp_path)
        assert report.error and not report.filename


def test_group_policy_fails_closed(tmp_path):
    runner = tmp_path / 'runner.py'
    assert logic.allowed_group(runner) is None
    for code in ('pass', 'print("123456 456789")', 'print(0)', 'print(123456); exit(1)'):
        runner.write_text(code, encoding='utf-8')
        assert logic.allowed_group(runner) is None
    runner.write_text(RUNNER, encoding='utf-8')
    assert logic.allowed_group(runner) == GROUP


def test_unauthorized_invalid_and_busy_do_not_start():
    bot = AsyncMock()
    other = group_event('.build 1.2.3')
    other.group_id += 1
    other.sender.role = 'owner'
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(logic, 'run') as run):
        for event in (private_event('.build 1.2.3'), other):
            asyncio.run(plugin.handle(bot, event, Message('1.2.3')))
        with patch.object(plugin, '_GROUP', None):
            asyncio.run(plugin.handle(bot, group_event('.build 1.2.3'), Message('1.2.3')))
        bot.send.assert_not_awaited()
        bot.call_api.assert_not_awaited()
        asyncio.run(plugin.handle(bot, group_event('.build 1.2.3 prod'), Message('1.2.3 prod')))
        assert '用法' in bot.send.await_args.args[1]
        with patch.object(plugin._slot, 'locked', return_value=True):
            asyncio.run(plugin.handle(bot, group_event('.build 1.2.3'), Message('1.2.3')))
        assert '稍后' in bot.send.await_args.args[1]
        run.assert_not_called()


def test_handle_upload_and_fallback(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir=None)
    with (patch.object(plugin, '_RUNNER', runner),
          patch.object(plugin, '_GROUP', logic.allowed_group(runner)),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin.render_client, 'render_card', side_effect=RuntimeError)):
        for role, user in [('member', '789012'), ('admin', '345678'), ('owner', '123456')]:
            bot = AsyncMock()
            event = group_event('.build 1.2.3', user=user)
            event.sender.role = role
            asyncio.run(plugin.handle(bot, event, Message('1.2.3')))
            assert bot.call_api.await_args_list[0] == call(
                'set_msg_emoji_like', message_id=event.message_id, emoji_id='289', set=True)
            upload = bot.call_api.await_args
            assert upload.args == ('upload_group_file',) and upload.kwargs['name'] == 'Ybbubble-1217-001.exe'
            assert upload.kwargs['group_id'] == GROUP and 'user_id' not in upload.kwargs
            assert not Path(upload.kwargs['file']).exists()
            bot.send.assert_awaited_once()  # Only the final report, not a start notice.
            assert '已回传' in str(bot.send.await_args.args[1])
            assert upload.kwargs['name'] in str(bot.send.await_args.args[1])
        bot = AsyncMock()
        bot.call_api.side_effect = RuntimeError('private diagnostic')
        config.container_cache_dir = '/shared'
        asyncio.run(plugin.handle(bot, group_event('.build 1.2.3'), Message('1.2.3')))
        assert bot.call_api.await_args.kwargs['file'].startswith('/shared/')
        assert not list(tmp_path.glob('*.exe'))
        assert '回传失败' in str(bot.send.await_args.args[1])
        assert bot.call_api.await_count == 2
        bot.reset_mock()
        asyncio.run(plugin.handle(bot, group_event('.build 0.0.0'), Message('0.0.0')))
        bot.call_api.assert_awaited_once_with('set_msg_emoji_like', message_id=1, emoji_id='289', set=True)
        assert '构建失败' in str(bot.send.await_args.args[1])


def test_ack_errors_never_cancel_an_accepted_build():
    bot = AsyncMock()
    bot.call_api.side_effect = RuntimeError('reaction unavailable')
    report = logic.Report('1.2.3', '', '', '', error='CI unavailable')
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(logic, 'run', return_value=report) as run,
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        event = group_event('.build 1.2.3')
        asyncio.run(plugin.handle(bot, event, Message('1.2.3')))
        bot.send.assert_not_awaited()
        run.assert_called_once()
        send.assert_awaited_once_with(bot, event, report)
