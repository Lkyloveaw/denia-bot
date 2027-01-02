"""Fixed local build runner and its QQ report. No chat-supplied paths or shell commands."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from card_document import document, text


def valid_branch(value: str) -> bool:
    if not re.fullmatch(r'\w[\w./-]{0,127}', value):
        return False
    if value == 'HEAD' or value.startswith('refs/') or '..' in value or value.endswith('.'):
        return False
    return all(part and not part.startswith('.') and not part.endswith('.lock')
               for part in value.split('/'))


def parse_request(value: str) -> tuple[str, bool] | None:
    """Only the optional literal protect may follow a single branch."""
    match = re.fullmatch(r'[ \t]*([^\s]+)(?:[ \t]+(protect))?[ \t]*', value)
    if not match or not valid_branch(match[1]):
        return None
    return match[1], match[2] is not None


def valid_version(value: str) -> bool:
    return len(value) <= 64 and bool(re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value))


def valid_registered_build(source: str, version: str, dev_branch: str) -> bool:
    if not valid_branch(dev_branch) or valid_version(dev_branch):
        return False
    if source == dev_branch:
        return not version or valid_version(version)
    return valid_version(source) and not version


def parse_registered_request(value: str, dev_branch: str) -> tuple[str, str, bool] | None:
    """Return (source, optional dev-only version, protect intent), never a shell fragment."""
    match = re.fullmatch(r'[ \t]*(\S+(?:[ \t]+\S+)*)[ \t]*', value)
    if not match:
        return None
    tokens = re.split(r'[ \t]+', match[1])
    if not 1 <= len(tokens) <= 3:
        return None
    source = tokens[0]
    version = ''
    protect = True
    if len(tokens) == 2:
        if tokens[1] in ('protect', 'none'):
            protect = tokens[1] == 'protect'
        else:
            version = tokens[1]
    elif len(tokens) == 3:
        version, mode = tokens[1], tokens[2]
        if mode not in ('protect', 'none'):
            return None
        protect = mode == 'protect'
    if not valid_registered_build(source, version, dev_branch):
        return None
    if not protect and source != dev_branch:
        return None
    return source, version, protect


def registered_product(data: dict[str, str], source: str, dev: bool, override: str) -> bool:
    version = data.get('version', '')
    expected = override if dev else source
    return (data.get('registration') == 'verified'
            and data.get('channel') == ('dev' if dev else 'stable')
            and data.get('target') == ('windows-protected-real' if dev else 'windows-protected-prod')
            and data.get('source') == ('branch/' if dev else 'tag/') + source
            and valid_version(version) and (not expected or version == expected))


def unprotected_product(data: dict[str, str], dev_branch: str, override: str) -> bool:
    """Validate the less strict unprotected dev build report (no registration/digest required)."""
    version = data.get('version', '') or override
    channel = data.get('channel', '')
    return (data.get('target') == 'windows-real'
            and data.get('source') == 'branch/' + dev_branch
            and (not channel or channel == 'dev')
            and valid_version(version) and (not override or version == override))


def now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


@dataclass
class Report:
    branch: str
    started: str
    finished: str
    total: str
    commit: str = ''
    subject: str = ''
    target: str = ''
    error: str = ''
    filename: str = ''
    size: int = 0
    uploaded: bool | None = None  # None: no confirmed group listing; False: packaging/upload failed.
    version: str = ''
    channel: str = ''

    @property
    def status(self):
        if self.error:
            return '构建失败'
        if self.uploaded is None:
            return '构建成功 · 群文件未确认'
        return '构建成功 · 已回传' if self.uploaded else '构建成功 · 回传失败'

    def rows(self):
        if self.target == 'windows-protected':
            target = 'windows-protected · 基础保护（未加壳）'
        elif self.target == 'windows-real':
            target = 'windows-real · 未保护（测试）'
        else:
            target = self.target
        source = 'origin/' + self.branch
        if self.channel:
            source = ('branch/' if self.channel == 'dev' else 'tag/') + self.branch
            source += f' · {self.channel} {self.version or "—"}'
        return [('来源', source), ('提交', self.commit or '—'),
                ('摘要', self.subject or '—'), ('目标', target or '—'),
                ('开始', self.started), ('结束', self.finished), ('耗时', self.total)]

    @property
    def detail(self):
        if self.error:
            return self.error
        if self.uploaded is None:
            return f'{self.filename} · 请先检查群文件，避免重复构建。'
        if not self.uploaded:
            return 'ZIP 打包或回传失败，请管理员检查机器人日志。'
        return f'{self.filename} · {self.size / 1048576:.2f} MiB'

    def plain(self):
        return '\n'.join([self.status, *(f'{k}：{v}' for k, v in self.rows()), self.detail])

    def html(self):
        color = '#a13c30' if self.error else ('#206452' if self.uploaded else '#925811')
        rows = ''.join(f'<tr><th>{k}</th><td>{text(v)}</td></tr>' for k, v in self.rows())
        return document([
            f'<header><div class="muted">REMOTE BUILD</div><h1>{self.status}</h1></header>',
            f'<section class="panel"><table>{rows}</table></section>',
            f'<footer class="text">{text(self.detail)}</footer>',
        ], css=f'h1, footer{{color:{color}}}' + '''
            th{width:108px;vertical-align:top}td{font-size:21px}
            tr+tr>*{border-top:1px solid #ede8de}tr:nth-child(2) td{font:20px monospace}
            footer{font-size:20px;padding:4px 10px}''')


def allowed_group(runner: Path) -> int | None:
    """Read the single group pinned by the trusted local runner; never default to all."""
    if not runner.is_absolute() or runner.suffix != '.py' or not runner.is_file():
        return None
    try:
        result = subprocess.run([sys.executable, '-I', str(runner), '--allowed-group'],
                                cwd=runner.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    value = result.stdout.strip()
    return int(value) if re.fullmatch(rb'[1-9][0-9]{4,19}', value) else None


def run(runner: Path, group_id: int, branch: str, output: Path, *, protect: bool = False,
        dev_branch: str = '', dev_version: str = '', dev_protect: bool = True) -> Report:
    """The trusted runner writes result.json and, only on success, artifact.exe."""
    if not valid_branch(branch) or not runner.is_absolute() or runner.suffix != '.py':
        raise ValueError('invalid build request')
    if dev_branch:
        if not valid_registered_build(branch, dev_version, dev_branch):
            raise ValueError('invalid registered build request')
        if not dev_protect and branch != dev_branch:
            raise ValueError('invalid registered build request')
    elif dev_version:
        raise ValueError('version overrides require a registered runner')
    started = now()
    tick = time.monotonic()
    error = '执行器未返回有效结果，请检查本机构建日志。'
    argv = [sys.executable, '-I', str(runner), str(group_id), branch, str(output)]
    if dev_version:
        argv.append(dev_version)
    if dev_branch:
        argv.append('protect' if dev_protect else 'none')
    elif protect:
        argv.append('protect')
    protected = bool(dev_protect) if dev_branch else bool(protect)
    suffix = '-protect' if protected else ''
    data = {}
    try:
        proc = subprocess.run(argv,
                              cwd=runner.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=7200)
        meta = output / 'result.json'
        if meta.stat().st_size > 16384:
            raise ValueError('oversized report')
        raw = json.loads(meta.read_text(encoding='utf-8'))
        if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
            raise ValueError('bad report')
        data = raw
        artifact = output / 'artifact.exe'
        if data.get('error'):
            error = data['error'][:240]
        else:
            commit_ok = bool(re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', data.get('commit', '')))
            if dev_branch:
                if dev_protect:
                    product_ok = commit_ok and registered_product(
                        data, branch, branch == dev_branch, dev_version)
                else:
                    product_ok = commit_ok and unprotected_product(
                        data, dev_branch, dev_version)
            else:
                product_ok = (commit_ok
                              and (data.get('target') == 'windows-protected') == protect)
            if (proc.returncode == 0
                    and product_ok
                    and re.fullmatch(r'Ybbubble-[0-9]{4}-[0-9]{3,}' + re.escape(suffix) + r'\.exe',
                                     data.get('filename', ''))
                    and not artifact.is_symlink() and artifact.is_file()):
                with artifact.open('rb') as stream:
                    if stream.read(2) == b'MZ':
                        if dev_branch and dev_protect:
                            stream.seek(0)
                            if hashlib.file_digest(stream, 'sha256').hexdigest() != data.get('artifact_sha256'):
                                raise ValueError('registered artifact changed')
                        error = ''
    except subprocess.TimeoutExpired:
        error = '构建超时，请检查执行器。'
    except (OSError, ValueError):
        pass
    finished = now()
    elapsed = int(time.monotonic() - tick)
    report = Report(branch, data.get('start time', started), data.get('end time', finished),
                    data.get('total time', f'{elapsed}s'), data.get('commit', ''),
                    data.get('subject', '')[:240], data.get('target', ''), error)
    if dev_branch:
        report.channel = 'dev' if branch == dev_branch else 'stable'
        if dev_protect:
            report.version = data.get('version', dev_version if branch == dev_branch else branch)
        else:
            report.version = data.get('version') or dev_version or ''
    if not error:
        report.size = artifact.stat().st_size
        # Keep validating the runner's internal sequence name; publish only the verified channel/version.
        if report.channel:
            suffix_name = '-unprotected' if dev_branch and not dev_protect else ''
            report.filename = (f'Ybbubble-{report.channel.capitalize()}-{report.version}-x64'
                               f'{suffix_name}.exe')
        else:
            report.filename = data['filename']
    return report
