"""Fixed local build runner and its QQ report. No chat-supplied paths or shell commands."""
from __future__ import annotations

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
    uploaded: bool = False

    @property
    def status(self):
        if self.error:
            return '构建失败'
        return '构建成功 · 已回传' if self.uploaded else '构建成功 · 回传失败'

    def rows(self):
        target = 'windows-protected · 基础保护（未加壳）' if self.target == 'windows-protected' else self.target
        return [('来源', 'origin/' + self.branch), ('提交', self.commit or '—'),
                ('摘要', self.subject or '—'), ('目标', target or '—'),
                ('开始', self.started), ('结束', self.finished), ('耗时', self.total)]

    @property
    def detail(self):
        if self.error:
            return self.error
        if not self.uploaded:
            return '未确认文件送达，请检查协议端文件上传权限和共享目录。'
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


def run(runner: Path, group_id: int, branch: str, output: Path, *, protect: bool = False) -> Report:
    """The trusted runner writes result.json and, only on success, artifact.exe."""
    if not valid_branch(branch) or not runner.is_absolute() or runner.suffix != '.py':
        raise ValueError('invalid build request')
    started = now()
    tick = time.monotonic()
    error = '执行器未返回有效结果，请检查本机构建日志。'
    argv = [sys.executable, '-I', str(runner), str(group_id), branch, str(output)]
    suffix = '-protect' if protect else ''
    if protect:
        argv.append('protect')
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
        elif (proc.returncode == 0
              and re.fullmatch('[a-f0-9]{40}(?:[a-f0-9]{24})?', data.get('commit', ''))
              and (data.get('target') == 'windows-protected') == protect
              and re.fullmatch(r'Ybbubble-[0-9]{4}-[0-9]{3,}' + suffix + r'\.exe', data.get('filename', ''))
              and not artifact.is_symlink() and artifact.is_file()):
            with artifact.open('rb') as stream:
                if stream.read(2) == b'MZ':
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
    if not error:
        report.size = artifact.stat().st_size
        report.filename = data['filename']
    return report
