"""Use a disposable runner and real OneBot message objects, never a live bot or CI."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.event_helpers import group_event, private_event
from nonebot.adapters.onebot.v11 import Message
from plugins import remote_build as plugin
import remote_build_logic as logic


RUNNER = '''
import json, sys, zipfile
from pathlib import Path
branch, directory = sys.argv[1:]
out = Path(directory)
with zipfile.ZipFile(out / 'artifact.zip', 'x') as z:
    z.writestr('sample.txt', branch)
(out / 'result.json').write_text(json.dumps({
    'commit': 'a'*40, 'target': 'desktop', 'subject': '<b>test</b>', 'total time': '75s (1m 15s)',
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
    report = logic.run(runner, 'feature/demo', tmp_path)
    assert not report.error and report.size and 'aaaaaaaaaaaa' in report.filename
    assert '&lt;b&gt;test&lt;/b&gt;' in report.html() and '<b>test</b>' not in report.html()
    assert '75s (1m 15s)' in report.plain()
    (tmp_path / 'artifact.zip').unlink()
    failed = logic.run(runner, 'failed', tmp_path)
    assert failed.error and not failed.filename
    runner.write_text('pass', encoding='utf-8')
    empty = tmp_path / 'empty'
    empty.mkdir()
    assert logic.run(runner, 'missing', empty).error


def test_unauthorized_invalid_and_busy_do_not_start():
    bot = AsyncMock()
    driver = SimpleNamespace(config=SimpleNamespace(superusers={'123456'}))
    with (patch.object(plugin, 'get_driver', return_value=driver),
          patch.object(plugin, 'get_private', return_value=__file__),
          patch.object(logic, 'run') as run):
        asyncio.run(plugin.handle(bot, private_event('.build main', user='789012'), Message('main')))
        bot.send.assert_not_awaited()
        asyncio.run(plugin.handle(bot, group_event('.build a b'), Message('a b')))
        assert '用法' in bot.send.await_args.args[1]
        with patch.object(plugin._slot, 'locked', return_value=True):
            asyncio.run(plugin.handle(bot, private_event('.build main'), Message('main')))
        assert '稍后' in bot.send.await_args.args[1]
        run.assert_not_called()


def test_handle_upload_and_fallback(tmp_path):
    runner = tmp_path / 'runner.py'
    runner.write_text(RUNNER, encoding='utf-8')
    driver = SimpleNamespace(config=SimpleNamespace(superusers={'123456'}))
    config = SimpleNamespace(cache_dir=tmp_path, container_cache_dir=None)
    with (patch.object(plugin, 'get_driver', return_value=driver),
          patch.object(plugin, 'get_private', return_value=str(runner)),
          patch('media_parser.core.config.PluginConfig', return_value=config),
          patch.object(plugin.render_client, 'render_card', side_effect=RuntimeError)):
        for event, action in [(private_event('.build main'), 'upload_private_file'),
                              (group_event('.build main'), 'upload_group_file')]:
            bot = AsyncMock()
            asyncio.run(plugin.handle(bot, event, Message('main')))
            call = bot.call_api.await_args
            assert call.args == (action,) and call.kwargs['name'].endswith('.zip')
            assert (call.kwargs.get('group_id') or call.kwargs.get('user_id')) == getattr(event, 'group_id', event.user_id)
            assert not Path(call.kwargs['file']).exists()
            assert '已回传' in str(bot.send.await_args.args[1])
        bot = AsyncMock()
        bot.call_api.side_effect = RuntimeError('private diagnostic')
        config.container_cache_dir = '/shared'
        asyncio.run(plugin.handle(bot, group_event('.build main'), Message('main')))
        assert bot.call_api.await_args.kwargs['file'].startswith('/shared/')
        assert not list(tmp_path.glob('*.zip'))
        assert '回传失败' in str(bot.send.await_args.args[1])
        bot.reset_mock()
        asyncio.run(plugin.handle(bot, private_event('.build failed'), Message('failed')))
        bot.call_api.assert_not_awaited()
        assert '构建失败' in str(bot.send.await_args.args[1])
