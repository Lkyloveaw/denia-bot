"""Use a disposable runner and real OneBot message objects, never a live bot or CI."""
import asyncio
import zipfile

import pytest
from io import BytesIO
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
group, branch, directory = sys.argv[1:]
assert group == '123456789'
out = Path(directory)
(out / 'artifact.exe').write_bytes(b'MZ' + branch.encode())
(out / 'result.json').write_text(json.dumps({
    'commit': 'a'*40, 'target': 'desktop', 'subject': '<b>test</b>', 'total time': '75s (1m 15s)',
    'filename': 'Ybbubble-1217-001.exe',
}), encoding='utf-8')
sys.exit(1 if branch == 'failed' else 0)
'''


def test_branch_names():
    for branch in ('main', 'feature/demo', 'release/v1.2-rc', 'fix/中文'):
        assert logic.valid_branch(branch)
    for branch in ('', '-f', 'refs/heads/a', 'HEAD', 'a:main', 'a..b', 'a/.git', 'a//b', 'a.lock',
                   'main other', 'main;cmd', '$(id)', 'main\nmore', 'foo\\bar', 'a' * 129):
        assert not logic.valid_branch(branch), branch


def test_runner_report_and_nonzero_exit(tmp_path):
    runner = tmp_path / 'test runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    report = logic.run(runner, GROUP, 'feature/demo', tmp_path)
    assert not report.error and report.size and report.filename == 'Ybbubble-1217-001.exe'
    assert '&lt;b&gt;test&lt;/b&gt;' in report.html() and '<b>test</b>' not in report.html()
    assert '75s (1m 15s)' in report.plain()
    (tmp_path / 'artifact.exe').unlink()
    failed = logic.run(runner, GROUP, 'failed', tmp_path)
    assert failed.error and not failed.filename
    runner.write_text('pass', encoding='utf-8')
    empty = tmp_path / 'empty'
    empty.mkdir()
    assert logic.run(runner, GROUP, 'missing', empty).error


def test_rejects_invalid_exe_or_upload_name(tmp_path):
    runner = tmp_path / 'runner.py'
    for code in (RUNNER.replace("b'MZ'", "b'PK'"), RUNNER.replace('Ybbubble-', '../Ybbubble-'),
                 RUNNER.replace('001.exe', '001.zip')):
        runner.write_text(code, encoding='utf-8')
        report = logic.run(runner, GROUP, 'main', tmp_path)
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
    other = group_event('.build main')
    other.group_id += 1
    other.sender.role = 'owner'
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(logic, 'run') as run):
        for event in (private_event('.build main'), other):
            asyncio.run(plugin.handle(bot, event, Message('main')))
        with patch.object(plugin, '_GROUP', None):
            asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
        bot.send.assert_not_awaited()
        bot.call_api.assert_not_awaited()
        asyncio.run(plugin.handle(bot, group_event('.build a b'), Message('a b')))
        assert '用法' in bot.send.await_args.args[1]
        with patch.object(plugin._slot, 'locked', return_value=True):
            asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
        assert '稍后' in bot.send.await_args.args[1]
        run.assert_not_called()


def delivery_bot(cache=None):
    """Capture the actual upload while the temporary file still exists."""
    bot = AsyncMock()
    files = []
    uploads = []

    async def api(action, **params):
        if action == 'upload_group_file':
            path = Path(params['file'])
            data = (cache / path.name if cache else path).read_bytes()
            uploads.append((params, data))
            files.append(dict(file_id='/new', file_name=params['name'], file_size=len(data)))
            return {'file_id': '/new'}
        if action == 'get_group_root_files':
            return {'files': files}

    bot.call_api.side_effect = api
    return bot, uploads


def check_zip(upload, exe_name, expected):
    params, data = upload
    assert params['name'] == exe_name.removesuffix('.exe') + '.zip'
    assert params['file'].endswith('.zip')
    with zipfile.ZipFile(BytesIO(data)) as archive:
        assert archive.namelist() == [exe_name]
        assert archive.getinfo(exe_name).compress_type == zipfile.ZIP_DEFLATED
        assert archive.read(exe_name) == expected


def test_handle_upload_and_fallback(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir=None)
    with (patch.object(plugin, '_RUNNER', runner),
          patch.object(plugin, '_GROUP', logic.allowed_group(runner)),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin.render_client, 'render_card', side_effect=RuntimeError)):
        for role, user in [('member', '789012'), ('admin', '345678'), ('owner', '123456')]:
            bot, uploads = delivery_bot()
            event = group_event('.build main', user=user)
            event.sender.role = role
            asyncio.run(plugin.handle(bot, event, Message('main')))
            assert bot.call_api.await_args_list[0] == call(
                'set_msg_emoji_like', message_id=event.message_id, emoji_id='289', set=True)
            upload = bot.call_api.await_args_list[1]
            assert upload.args == ('upload_group_file',) and len(uploads) == 1
            check_zip(uploads[0], 'Ybbubble-1217-001.exe', b'MZmain')
            assert bot.call_api.await_args.args == ('get_group_root_files',)
            assert bot.call_api.await_args.kwargs['group_id'] == GROUP
            assert upload.kwargs['group_id'] == GROUP and 'user_id' not in upload.kwargs
            assert upload.kwargs['_timeout'] == 600  # A slow Highway transfer can outlive 180s.
            assert not Path(upload.kwargs['file']).exists()
            bot.send.assert_awaited_once()  # Only the final report, not a start notice.
            assert '已回传' in str(bot.send.await_args.args[1])
            assert upload.kwargs['name'] in str(bot.send.await_args.args[1])
        bot = AsyncMock()
        bot.call_api.side_effect = RuntimeError('private diagnostic')
        config.container_cache_dir = '/shared'
        asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
        assert bot.call_api.await_args.kwargs['file'].startswith('/shared/')
        assert not list(tmp_path.glob('*.exe')) and not list(tmp_path.glob('*.zip'))
        assert bot.call_api.await_args.kwargs['file'].endswith('.zip')
        assert '回传失败' in str(bot.send.await_args.args[1])
        assert bot.call_api.await_count == 2
        bot.reset_mock()
        asyncio.run(plugin.handle(bot, group_event('.build failed'), Message('failed')))
        bot.call_api.assert_awaited_once_with('set_msg_emoji_like', message_id=1, emoji_id='289', set=True)
        assert '构建失败' in str(bot.send.await_args.args[1])


def test_ack_errors_never_cancel_an_accepted_build():
    bot = AsyncMock()
    bot.call_api.side_effect = RuntimeError('reaction unavailable')
    report = logic.Report('main', '', '', '', error='CI unavailable')
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(logic, 'run', return_value=report) as run,
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        event = group_event('.build main')
        asyncio.run(plugin.handle(bot, event, Message('main')))
        bot.send.assert_not_awaited()
        run.assert_called_once()
        send.assert_awaited_once_with(bot, event, report)


def test_build_mode_is_opt_in_and_strict():
    assert logic.parse_request('feature/demo') == ('feature/demo', False)
    assert logic.parse_request('protect') == ('protect', False)
    assert logic.parse_request('  fix/中文   protect  ') == ('fix/中文', True)
    for value in ('', 'main typo', 'main protect extra', 'main --protect', 'main;id protect',
                  'main\nprotect', 'refs/heads/main protect', 'main protect protect'):
        assert logic.parse_request(value) is None, value


def test_protected_upload_requires_matching_runner(tmp_path):
    runner = tmp_path / 'runner.py'
    protected = RUNNER.replace('group, branch, directory = sys.argv[1:]',
                               "group, branch, directory, mode = sys.argv[1:]\nassert mode == 'protect'")
    protected = protected.replace("'desktop'", "'windows-protected'").replace('001.exe', '001-protect.exe')
    for invalid in (RUNNER, protected.replace('windows-protected', 'windows-real'),
                    protected.replace('001-protect.exe', '001.exe')):
        runner.write_text(invalid, encoding='utf-8')
        report = logic.run(runner, GROUP, 'main', tmp_path, protect=True)
        assert report.error and not report.filename
    runner.write_text(protected, encoding='utf-8')
    bot, uploads = delivery_bot()
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir=None)
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        event = group_event('.build feature/demo protect')
        asyncio.run(plugin.handle(bot, event, Message('feature/demo protect')))
        check_zip(uploads[0], 'Ybbubble-1217-001-protect.exe', b'MZfeature/demo')
        report = send.await_args.args[-1]
        assert report.uploaded and report.branch == 'feature/demo' and report.target == 'windows-protected'
        assert '基础保护（未加壳）' in report.plain() and '基础保护（未加壳）' in report.html()


def test_registered_source_and_version_allowlist():
    parse = logic.parse_registered_request
    dev = 'feature/demo'
    assert parse('1.0.0', dev) == ('1.0.0', '', True)
    assert parse('1.0.0 protect', dev) == ('1.0.0', '', True)
    assert parse(dev, dev) == (dev, '', True)
    assert parse(dev + ' protect', dev) == (dev, '', True)
    assert parse(dev + ' none', dev) == (dev, '', False)
    assert parse('  feature/demo\t1.0.1  ', dev) == (dev, '1.0.1', True)
    assert parse(dev + ' 1.0.1 protect', dev) == (dev, '1.0.1', True)
    assert parse(dev + ' 1.0.1 none', dev) == (dev, '1.0.1', False)
    for arg in (
        'main', 'feature/other 1.0.1', '1.0.0 1.0.1', 'v1.0.1',
        '1.0.0 none', '1.0.0 protect none',
        'feature/demo protect 1.0.1', 'feature/demo none 1.0.1',
        'feature/demo 1.0.1 protect extra', 'feature/demo 1.0.1 none extra',
        'feature/demo protect none', 'feature/demo none protect',
        'feature/demo\n1.0.1', 'feature/demo 1.0.1\n', 'feature/demo 1.2.3 4.5.6',
        'feature/demo --version=1.0.1', 'feature/demo 1.0.1;foo', '',
    ):
        assert parse(arg, dev) is None, arg
    for bad in ('1.2', '00.1.0', '1.2.3.4', '1.0.1-beta', '1.0.1+abc', '１.０.１',
                '1.2.' + '9'*61, 'v1.0.1'):
        assert parse(f'{dev} {bad}', dev) is None, bad
        assert parse(f'{dev} {bad} none', dev) is None, bad
        assert parse(bad, dev) is None, bad


REGISTERED_RUNNER = '''
import hashlib, json, sys
from pathlib import Path
group, source, out, *args = sys.argv[1:]
assert args[-1:] == ['protect']
assert group == '123456789'
assert len(args) in (1, 2)
dev = source == 'feature/demo'
assert dev or len(args) == 1
version = (args[0] if len(args) == 2 else '0.2.3') if dev else source
binary = b'MZ' + source.encode() + version.encode()
Path(out, 'artifact.exe').write_bytes(binary)
record = dict(
    source=('branch/' if dev else 'tag/') + source, commit='f'*40, version=version,
    target='windows-protected-' + ('real' if dev else 'prod'), registration='verified',
    channel='dev' if dev else 'stable', artifact_sha256=hashlib.sha256(binary).hexdigest(),
    filename='Ybbubble-1217-001-protect.exe')
Path(out, 'result.json').write_text(json.dumps(record), encoding='utf-8')
'''


def test_registered_commands_send_zip_containing_only_verified_exe(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(REGISTERED_RUNNER, encoding='utf-8')
    dev = 'feature/demo'
    with (patch.object(plugin, '_DEV_BRANCH', dev), patch.object(plugin, '_GROUP', GROUP),
          patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=SimpleNamespace(
              cache_dir=tmp_path, container_cache_dir='/shared')),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        for command, version, channel, expected in (
            ('1.0.3', '1.0.3', 'stable', 'Ybbubble-Stable-1.0.3-x64'),
            ('feature/demo 1.0.3', '1.0.3', 'dev', 'Ybbubble-Dev-1.0.3-x64'),
            ('feature/demo', '0.2.3', 'dev', 'Ybbubble-Dev-0.2.3-x64'),
            ('feature/demo 1.0.2 protect', '1.0.2', 'dev', 'Ybbubble-Dev-1.0.2-x64'),
            ('1.0.0 protect', '1.0.0', 'stable', 'Ybbubble-Stable-1.0.0-x64'),
        ):
            event = group_event('.build ' + command)
            bot, uploads = delivery_bot(tmp_path)
            asyncio.run(plugin.handle(bot, event, Message(command)))
            report = send.await_args.args[-1]
            assert report.uploaded and not report.error
            assert len(uploads) == 1 and uploads[0][0]['file'].startswith('/shared/')
            check_zip(uploads[0], expected + '.exe', b'MZ' + command.split()[0].encode() + version.encode())
            assert report.filename == expected + '.zip'
            assert report.size == len(uploads[0][1]) and not list(tmp_path.glob('*.zip'))
            assert report.filename in report.plain() and report.filename in report.html()
            assert version in report.plain() and channel in report.html()
        assert send.await_count == 5
        with patch.object(logic, 'run') as run:
            for arg in ['feature/demo 01.2.3', '1.0.0 1.1.1', 'other 1.0.1', 'feature/demo protect extra',
                    '1.0.0 none', 'feature/demo none extra', 'feature/demo 1.0.1 none protect']:
                bot = AsyncMock()
                asyncio.run(plugin.handle(bot, group_event('.build ' + arg), Message(arg)))
                assert '用法' in str(bot.send.await_args.args[1])
            run.assert_not_called()


def test_fail_closed_on_wrong_registered_product(tmp_path):
    runner = tmp_path / 'runner.py'
    for field, value in [('version', '0.2.3'), ('channel', 'stable'), ('source', 'tag/1.0.1'),
                         ('registration', ''), ('target', 'windows-real'), ('artifact_sha256', '0'*64),
                         ('filename', '../dev-1.0.1.exe')]:
        runner.write_text(REGISTERED_RUNNER.replace('json.dumps(record)',
                          f'json.dumps(dict(record, {field}={value!r}))'), encoding='utf-8')
        report = logic.run(runner, GROUP, 'feature/demo', tmp_path,
                           dev_branch='feature/demo', dev_version='1.0.1')
        assert report.error and not report.filename, field


def test_missing_or_mismatched_group_file_never_claims_delivery(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir=None)
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin.asyncio, 'sleep', new_callable=AsyncMock),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        for receipt, outcome in [(None, 'empty'), ({}, 'empty'), ({'file_id': '/new'}, 'old'),
                                 ({'file_id': '/new'}, 'error'), ({'file_id': '/new'}, 'delayed')]:
            bot = AsyncMock()
            queries = []
            files = []

            async def api(action, **params):
                if action == 'upload_group_file':
                    size = Path(params['file']).stat().st_size
                    files.append(dict(file_id='/new', file_name=params['name'], file_size=size))
                    return receipt
                if action == 'get_group_root_files':
                    queries.append(action)
                    if outcome == 'error':
                        raise TimeoutError('private diagnostic')
                    if outcome == 'delayed' and len(queries) == 2:
                        return {'files': files}
                    return {'files': [dict(files[0], file_id='/old'), dict(files[0], file_size=1),
                                      dict(files[0], file_name='different.zip')]}

            bot.call_api.side_effect = api
            asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
            report = send.await_args.args[-1]
            assert len(files) == 1 and len(queries) <= 3
            if outcome == 'delayed':
                assert report.uploaded and len(queries) == 2
            else:
                assert not report.uploaded and '群文件未确认' in report.plain()
                assert '已回传' not in report.html() and 'private diagnostic' not in report.plain()


def test_zip_failure_never_falls_back_to_an_exe(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir='/shared')
    bot = AsyncMock()
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch('zipfile.ZipFile.write', side_effect=OSError('private diagnostic')),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
    report = send.await_args.args[-1]
    assert not report.uploaded and '已回传' not in report.plain()
    assert [c.args[0] for c in bot.call_api.await_args_list] == ['set_msg_emoji_like']
    assert not list(tmp_path.glob('*.zip')) and not list(tmp_path.glob('*.exe'))


def test_upload_network_timeout_is_unconfirmed_and_not_replayed(tmp_path):
    from nonebot.adapters.onebot.v11.exception import NetworkError

    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir='/shared')
    bot = AsyncMock()
    bot.call_api.side_effect = [None, NetworkError('WebSocket call api upload_group_file timeout')]
    with (patch.object(plugin, '_GROUP', GROUP), patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
    report = send.await_args.args[-1]
    assert '群文件未确认' in report.plain() and '已回传' not in report.html()
    assert 'Ybbubble-1217-001.zip' in report.detail and 'WebSocket' not in report.detail
    assert [c.args[0] for c in bot.call_api.await_args_list] == ['set_msg_emoji_like', 'upload_group_file']
    assert not list(tmp_path.glob('*.zip'))


UNPROTECTED_RUNNER = '''
import json, sys
from pathlib import Path
group, source, out, *args = sys.argv[1:]
assert args[-1:] == ['none'], args
assert group == '123456789'
assert source == 'feature/demo'
assert len(args) in (1, 2)
version = args[0] if len(args) == 2 else '0.2.3'
binary = b'MZ' + source.encode() + version.encode()
Path(out, 'artifact.exe').write_bytes(binary)
record = dict(
    source='branch/feature/demo', commit='e'*40, version=version,
    target='windows-real', channel='dev', filename='Ybbubble-1217-001.exe',
)
Path(out, 'result.json').write_text(json.dumps(record), encoding='utf-8')
'''


def test_registered_unprotected_none_build_and_report(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(UNPROTECTED_RUNNER, encoding='utf-8')
    out = tmp_path / 'out1'
    out.mkdir()
    report = logic.run(
        runner, GROUP, 'feature/demo', out,
        dev_branch='feature/demo', dev_version='1.0.5', dev_protect=False,
    )
    assert not report.error
    assert report.target == 'windows-real' and report.channel == 'dev'
    assert report.version == '1.0.5'
    assert report.filename == 'Ybbubble-Dev-1.0.5-x64-unprotected.exe'
    assert 'windows-real · 未保护（测试）' in report.plain()
    assert 'windows-real · 未保护（测试）' in report.html()
    assert report.filename in report.plain() and report.filename in report.html()

    out2 = tmp_path / 'out2'
    out2.mkdir()
    report = logic.run(
        runner, GROUP, 'feature/demo', out2,
        dev_branch='feature/demo', dev_protect=False,
    )
    assert not report.error and report.version == '0.2.3'
    assert report.filename == 'Ybbubble-Dev-0.2.3-x64-unprotected.exe'

    # 默认 dev_protect=True 仍按保护构建要求 argv 含 protect，不匹配 none runner。
    out3 = tmp_path / 'out3'
    out3.mkdir()
    protected = logic.run(
        runner, GROUP, 'feature/demo', out3,
        dev_branch='feature/demo', dev_version='1.0.5',
    )
    assert protected.error and not protected.filename

    # tag 形态永远不允许 none。
    with pytest.raises(ValueError):
        logic.run(
            runner, GROUP, '1.0.0', tmp_path,
            dev_branch='feature/demo', dev_protect=False,
        )


def test_registered_unprotected_none_allows_missing_channel_version_fallback(tmp_path):
    code = UNPROTECTED_RUNNER.replace(
        "    target='windows-real', channel='dev', filename='Ybbubble-1217-001.exe',\n",
        "    target='windows-real', filename='Ybbubble-1217-001.exe',\n",
    ).replace(
        "    source='branch/feature/demo', commit='e'*40, version=version,\n",
        "    source='branch/feature/demo', commit='e'*40,\n",
    )
    runner = tmp_path / 'runner.py'
    runner.write_text(code, encoding='utf-8')
    out = tmp_path / 'out'
    out.mkdir()
    report = logic.run(
        runner, GROUP, 'feature/demo', out,
        dev_branch='feature/demo', dev_version='1.0.7', dev_protect=False,
    )
    assert not report.error
    assert report.version == '1.0.7'
    assert report.filename == 'Ybbubble-Dev-1.0.7-x64-unprotected.exe'


def test_registered_unprotected_none_fail_closed(tmp_path):
    cases = [
        ('missing_commit', "commit='e'*40, ", ""),
        ('short_commit', "commit='e'*40", "commit='e'*39"),
        ('bad_commit_chars', "commit='e'*40", "commit='g'*40"),
        ('wrong_target', "target='windows-real'", "target='windows-protected-real'"),
        ('wrong_source', "source='branch/feature/demo'", "source='tag/1.0.0'"),
        ('wrong_channel', "channel='dev'", "channel='stable'"),
        ('version_mismatch', "version=version", "version='1.0.6'"),
        ('invalid_version', "version=version", "version='v1'"),
        ('protect_filename', "filename='Ybbubble-1217-001.exe'",
         "filename='Ybbubble-1217-001-protect.exe'"),
        ('bad_filename', "filename='Ybbubble-1217-001.exe'",
         "filename='../Ybbubble-1217-001.exe'"),
        ('bad_magic', "binary = b'MZ' +", "binary = b'PK' +"),
        ('nonzero_exit', "Path(out, 'result.json').write_text(json.dumps(record), encoding='utf-8')",
         "Path(out, 'result.json').write_text(json.dumps(record), encoding='utf-8')\nsys.exit(1)"),
        ('missing_artifact', "Path(out, 'artifact.exe').write_bytes(binary)", "pass"),
    ]
    for index, (label, old, new) in enumerate(cases):
        assert old in UNPROTECTED_RUNNER, label
        runner = tmp_path / f'runner-{label}.py'
        runner.write_text(UNPROTECTED_RUNNER.replace(old, new), encoding='utf-8')
        out = tmp_path / f'out-{index}'
        out.mkdir()
        report = logic.run(
            runner, GROUP, 'feature/demo', out,
            dev_branch='feature/demo', dev_version='1.0.5', dev_protect=False,
        )
        assert report.error and not report.filename, label

    # 产物为 symlink 时拒绝。
    symlink_code = UNPROTECTED_RUNNER.replace(
        "Path(out, 'artifact.exe').write_bytes(binary)",
        "import os\n"
        "outside = Path(out).parent / 'outside.exe'\n"
        "outside.write_bytes(binary)\n"
        "os.symlink(outside, Path(out, 'artifact.exe'))",
    )
    runner = tmp_path / 'runner-symlink.py'
    runner.write_text(symlink_code, encoding='utf-8')
    out = tmp_path / 'out-symlink'
    out.mkdir()
    report = logic.run(
        runner, GROUP, 'feature/demo', out,
        dev_branch='feature/demo', dev_version='1.0.5', dev_protect=False,
    )
    assert report.error and not report.filename


def test_registered_unprotected_error_message_truncation(tmp_path):
    long_error = 'E' * 300
    runner = tmp_path / 'runner.py'
    runner.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "group, source, out, *args = sys.argv[1:]\n"
        f"Path(out, 'result.json').write_text(json.dumps({{'error': {long_error!r}}}), encoding='utf-8')\n"
        "sys.exit(1)\n",
        encoding='utf-8',
    )
    out = tmp_path / 'out'
    out.mkdir()
    report = logic.run(
        runner, GROUP, 'feature/demo', out,
        dev_branch='feature/demo', dev_protect=False,
    )
    assert report.error == 'E' * 240 and not report.filename


def test_plugin_registered_passes_protect_intent_to_run():
    dev = 'feature/demo'
    with (patch.object(plugin, '_DEV_BRANCH', dev), patch.object(plugin, '_GROUP', GROUP),
          patch.object(plugin, 'acknowledge', new_callable=AsyncMock),
          patch.object(plugin, 'send_report', new_callable=AsyncMock)):
        for command, expected_version, expected_protect in (
            ('feature/demo', '', True),
            ('feature/demo 1.1.5', '1.1.5', True),
            ('feature/demo protect', '', True),
            ('feature/demo 1.1.5 protect', '1.1.5', True),
            ('feature/demo none', '', False),
            ('feature/demo 1.1.5 none', '1.1.5', False),
            ('1.1.5', '', True),
            ('1.1.5 protect', '', True),
        ):
            with patch.object(
                logic, 'run', return_value=logic.Report('x', '', '', '', error='stop'),
            ) as run:
                bot = AsyncMock()
                event = group_event('.build ' + command)
                asyncio.run(plugin.handle(bot, event, Message(command)))
                run.assert_called_once()
                args, kwargs = run.call_args
                assert args == (plugin._RUNNER, GROUP, command.split()[0], run.call_args.args[3])
                assert kwargs == {
                    'dev_branch': dev,
                    'dev_version': expected_version,
                    'dev_protect': expected_protect,
                }


def test_handle_unprotected_none_upload_and_card(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(UNPROTECTED_RUNNER, encoding='utf-8')
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir='/shared')
    with (patch.object(plugin, '_DEV_BRANCH', 'feature/demo'),
          patch.object(plugin, '_GROUP', GROUP), patch.object(plugin, '_RUNNER', runner),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin, 'send_report', new_callable=AsyncMock) as send):
        bot, uploads = delivery_bot(tmp_path)
        event = group_event('.build feature/demo 1.0.5 none')
        asyncio.run(plugin.handle(bot, event, Message('feature/demo 1.0.5 none')))
        report = send.await_args.args[-1]
        assert report.uploaded and not report.error
        assert report.target == 'windows-real'
        assert report.filename == 'Ybbubble-Dev-1.0.5-x64-unprotected.zip'
        check_zip(uploads[0], 'Ybbubble-Dev-1.0.5-x64-unprotected.exe',
                  b'MZfeature/demo1.0.5')
        assert 'windows-real · 未保护（测试）' in report.plain()
        assert 'windows-real · 未保护（测试）' in report.html()
        assert report.filename in report.plain() and report.filename in report.html()


def test_plugin_registered_usage_mentions_none_and_rejects_tag_none():
    dev = 'feature/demo'
    with (patch.object(plugin, '_DEV_BRANCH', dev), patch.object(plugin, '_GROUP', GROUP),
          patch.object(plugin, 'acknowledge', new_callable=AsyncMock),
          patch.object(plugin, 'send_report', new_callable=AsyncMock)):
        assert '[none]' in plugin._usage_text()
        assert 'protect' in plugin._usage_text()
        bot = AsyncMock()
        asyncio.run(plugin.handle(
            bot, group_event('.build 1.1.5 none'), Message('1.1.5 none'),
        ))
        notice = str(bot.send.await_args.args[1])
        assert '用法' in notice and '[none]' in notice
        bot.reset_mock()
        asyncio.run(plugin.handle(
            bot, group_event('.build feature/demo none extra'),
            Message('feature/demo none extra'),
        ))
        assert '用法' in str(bot.send.await_args.args[1])
