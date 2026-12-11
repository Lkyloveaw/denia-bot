"""Sandboxed read-only access to uploaded files.

Every uploaded file lives under ``<nonebot>/data/files/``.  The server owns the
storage name (``<timestamp>-<random hex>.<ext>``) and the original display name
only exists in a sibling JSON sidecar; no client-supplied path is ever joined
to the store directory.  Only a small extension allowlist is accepted, symlinks
are rejected on read, and text/office content is parsed in memory.

Office readers are optional imports so the panel keeps working when a
dependency is missing; ``format_availability()`` tells the UI the exact reason.
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import time
import zipfile
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

try:  # optional: DOCX
    import docx as _docx
except Exception:  # 可选依赖缺失或加载失败时降级
    _docx = None
try:  # optional: PPTX
    import pptx as _pptx
except Exception:  # 可选依赖缺失或加载失败时降级
    _pptx = None
try:  # optional: XLSX
    import openpyxl as _openpyxl
except Exception:  # 可选依赖缺失或加载失败时降级
    _openpyxl = None

DEFAULT_ROOT = Path(__file__).resolve().parent
STORE_DIR = Path('data') / 'files'
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_EXTRACT_CHARS = 200_000
MAX_TABLE_ROWS = 500
MAX_COLUMNS = 100
MAX_SHEETS = 20
RETENTION_DAYS = 30

_ID_RE = re.compile(r'^[0-9]{10,16}-[a-f0-9]{12}$')
_META_RE = re.compile(r'^([0-9]{10,16}-[a-f0-9]{12})\.json$')

EXTENSION_KIND = {
    '.txt': 'text',
    '.md': 'markdown',
    '.markdown': 'markdown',
    '.html': 'html',
    '.htm': 'html',
    '.csv': 'csv',
    '.docx': 'docx',
    '.pptx': 'pptx',
    '.xlsx': 'xlsx',
}
KIND_EXTENSION = {
    'text': '.txt',
    'markdown': '.md',
    'html': '.html',
    'csv': '.csv',
    'docx': '.docx',
    'pptx': '.pptx',
    'xlsx': '.xlsx',
}
TEXT_KINDS = frozenset({'text', 'markdown', 'html', 'csv'})
BLOCKED_EXTENSIONS = frozenset({
    '.apk', '.app', '.bat', '.bin', '.cmd', '.com', '.dll', '.exe', '.hta',
    '.jar', '.js', '.jse', '.lnk', '.msi', '.pl', '.ps1', '.py', '.pyc',
    '.pyo', '.pyw', '.rb', '.scr', '.sh', '.so', '.vbe', '.vbs', '.wsf', '.wsh',
})
OFFICE_REQUIRED_PART = {
    'docx': 'word/document.xml',
    'pptx': 'ppt/presentation.xml',
    'xlsx': 'xl/workbook.xml',
}
MIME_BY_KIND = {
    'text': 'text/plain',
    'markdown': 'text/markdown',
    'html': 'text/plain',  # uploaded HTML is always treated as text
    'csv': 'text/csv',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}


class FileError(Exception):
    """Base error carrying the HTTP status the panel should return."""

    status = 400


class FileNotFound(FileError):
    status = 404


class UnsupportedFile(FileError):
    status = 415


class FileTooLarge(FileError):
    status = 413


class DependencyUnavailable(FileError):
    status = 503


def size_label(value):
    if value >= 1024 * 1024:
        return f'{value / (1024 * 1024):.0f} MB'
    if value >= 1024:
        return f'{value / 1024:.0f} KB'
    return f'{value} 字节'


def format_availability():
    """Return the readable formats plus a clear reason for unavailable ones."""
    formats = [
        ('text', '纯文本'),
        ('markdown', 'Markdown'),
        ('html', 'HTML（按纯文本读取）'),
        ('csv', 'CSV'),
        ('docx', 'Word DOCX'),
        ('pptx', 'PowerPoint PPTX'),
        ('xlsx', 'Excel XLSX'),
    ]
    result = []
    for kind, label in formats:
        available = True
        reason = None
        if kind == 'docx' and _docx is None:
            available = False
            reason = '未安装 python-docx，无法读取 DOCX 文件'
        elif kind == 'pptx' and _pptx is None:
            available = False
            reason = '未安装 python-pptx，无法读取 PPTX 文件'
        elif kind == 'xlsx' and _openpyxl is None:
            available = False
            reason = '未安装 openpyxl，无法读取 XLSX 文件'
        else:
            available = True
        result.append({'format': kind, 'label': label, 'available': available, 'reason': reason})
    return result


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.isoformat(timespec='seconds')


def _decode_text(content):
    """Decode user text strictly enough to reject binaries and bad encodings."""
    encodings = []
    if content.startswith((b'\xff\xfe', b'\xfe\xff')):
        encodings.append('utf-16')
    else:
        if b'\x00' in content:
            raise UnsupportedFile('文件包含二进制内容，无法按文本读取')
    encodings.extend(('utf-8-sig', 'gb18030'))
    for encoding in encodings:
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        if '\x00' in text:
            continue
        control = sum(1 for char in text if ord(char) < 32 and char not in '\n\r\t')
        if text and control / len(text) > 0.02:
            continue
        return text
    raise UnsupportedFile('无法识别文本编码，请使用 UTF-8 或 GB18030')


def _check_office(extension, content):
    """Reject non-zip, macro-enabled and suspiciously large office containers."""
    kind = EXTENSION_KIND[extension]
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise UnsupportedFile(f'文件不是有效的 {kind.upper()} 文档')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
            names = {info.filename.lower() for info in infos}
            if OFFICE_REQUIRED_PART[kind] not in names:
                raise UnsupportedFile(f'文件不是有效的 {kind.upper()} 文档')
            if any(name.endswith('vbaproject.bin') for name in names):
                raise UnsupportedFile('不允许包含宏的文档')
            if any(info.flag_bits & 0x1 for info in infos):
                raise UnsupportedFile('不支持加密的文档')
            if sum(max(0, info.file_size) for info in infos) > MAX_UNCOMPRESSED_BYTES:
                raise UnsupportedFile('文档解压后体积超过限制')
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise UnsupportedFile(f'文件不是有效的 {kind.upper()} 文档') from exc


def _display_name(raw):
    if not isinstance(raw, str):
        raise FileError('请提供文件名')
    name = raw.strip()
    if not name:
        raise FileError('请提供文件名')
    if '/' in name or '\\' in name:
        raise FileError('文件名不能包含路径')
    if any(ord(char) < 32 or char == '\x7f' for char in name):
        raise FileError('文件名包含无效字符')
    if len(name) > 120:
        raise FileError('文件名过长（最多 120 个字符）')
    extension = Path(name).suffix.lower()
    if extension in BLOCKED_EXTENSIONS:
        raise FileError('不支持可执行文件或脚本文件')
    if extension not in EXTENSION_KIND:
        raise UnsupportedFile(
            '不支持的文件类型，仅支持：' + '、'.join(sorted(EXTENSION_KIND))
        )
    if name.endswith(('.', ' ')):
        raise FileError('文件名不能以点或空格结尾')
    return name, extension


def _inside(base, path):
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def _is_link(path):
    """Reject symlinks and (on newer Python/Windows) directory junctions."""
    try:
        if os.path.islink(path):
            return True
        checker = getattr(path, 'is_junction', None)
        return bool(checker()) if checker else False
    except OSError:
        return False


def _clean_text(value):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(value))


def _truncate(value):
    if len(value) <= MAX_EXTRACT_CHARS:
        return value, False
    return value[:MAX_EXTRACT_CHARS], True


class FileStore:
    """Server-named file store rooted inside a single managed directory."""

    def __init__(self, root=DEFAULT_ROOT, *, max_bytes=MAX_FILE_BYTES, retention_days=RETENTION_DAYS):
        self.directory = Path(root) / STORE_DIR
        self.max_bytes = int(max_bytes)
        self.retention_days = int(retention_days)

    # -- storage helpers ---------------------------------------------------
    def _meta_path(self, file_id):
        return self.directory / f'{file_id}.json'

    def _data_path(self, file_id, kind):
        return self.directory / f'{file_id}{KIND_EXTENSION[kind]}'

    def _validate_id(self, file_id):
        if not isinstance(file_id, str) or not _ID_RE.fullmatch(file_id):
            raise FileNotFound('文件不存在')
        return file_id

    def _read_meta(self, file_id):
        path = self._meta_path(file_id)
        if _is_link(path) or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get('id') != file_id:
            return None
        kind = data.get('kind')
        if kind not in KIND_EXTENSION:
            return None
        name = data.get('name')
        size = data.get('size')
        created_at = data.get('created_at')
        if not isinstance(name, str) or not isinstance(size, int) or not isinstance(created_at, str):
            return None
        return data

    def _record(self, meta):
        return {
            'id': meta['id'],
            'name': meta['name'],
            'kind': meta['kind'],
            'size': meta['size'],
            'created_at': meta['created_at'],
            'download_url': f"/api/files/{meta['id']}",
            'previewable': True,
        }

    def _managed_path(self, file_id, kind):
        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise FileNotFound('文件不存在')
        path = self._data_path(file_id, kind)
        if _is_link(path) or not path.is_file():
            raise FileNotFound('文件不存在')
        if not _inside(self.directory, path):
            raise FileNotFound('文件不存在')
        return path

    def _write_bytes(self, path, content):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise

    def _write_meta(self, file_id, meta):
        path = self._meta_path(file_id)
        temp = path.with_name(f'.{path.name}.{secrets.token_hex(4)}.tmp')
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(meta, handle, ensure_ascii=False)
            os.replace(temp, path)
        except OSError:
            temp.unlink(missing_ok=True)
            raise

    # -- public API --------------------------------------------------------
    def save(self, name, content):
        """Validate and store one upload, returning public metadata."""
        if not isinstance(content, (bytes, bytearray, memoryview)):
            raise FileError('上传内容无效')
        content = bytes(content)
        if not content:
            raise FileError('文件内容为空')
        if len(content) > self.max_bytes:
            raise FileTooLarge(f'文件大小须在 {size_label(self.max_bytes)} 以内')
        display_name, extension = _display_name(name)
        kind = EXTENSION_KIND[extension]
        if kind in TEXT_KINDS:
            _decode_text(content)
        else:
            _check_office(extension, content)

        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise FileError('文件存储目录无效')
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            raise FileError('文件存储目录不可用') from exc
        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise FileError('文件存储目录无效')
        file_id = None
        for _ in range(10):
            candidate = f'{int(time.time())}-{secrets.token_hex(6)}'
            if (self._meta_path(candidate).exists() or
                    any((self.directory / f'{candidate}{ext}').exists() for ext in KIND_EXTENSION.values())):
                continue
            file_id = candidate
            break
        if file_id is None:
            raise FileError('文件保存失败，请重试')

        meta = {
            'id': file_id,
            'name': display_name,
            'kind': kind,
            'size': len(content),
            'created_at': _iso(_now()),
            'created_ts': time.time(),
        }
        path = self._data_path(file_id, kind)
        try:
            self._write_bytes(path, content)
            self._write_meta(file_id, meta)
        except OSError as exc:
            path.unlink(missing_ok=True)
            self._meta_path(file_id).unlink(missing_ok=True)
            raise FileError('文件保存失败，请检查存储空间') from exc
        return self._record(meta)

    def list(self):
        """Return managed files, newest first, pruning expired ones first."""
        records = []
        if _is_link(self.directory) or _is_link(self.directory.parent):
            return records
        self.prune()
        try:
            entries = list(self.directory.iterdir())
        except OSError:
            return records
        for entry in entries:
            if _is_link(entry):
                continue
            match = _META_RE.fullmatch(entry.name)
            if not match:
                continue
            file_id = match.group(1)
            meta = self._read_meta(file_id)
            if not meta:
                continue
            try:
                path = self._managed_path(file_id, meta['kind'])
            except FileNotFound:
                continue
            if path.stat().st_size != meta['size']:
                continue
            records.append(self._record(meta))
        records.sort(key=lambda item: item['created_at'], reverse=True)
        return records[:200]

    def get(self, file_id):
        """Return ``(metadata, bytes)`` for one managed file."""
        file_id = self._validate_id(file_id)
        meta = self._read_meta(file_id)
        if not meta:
            raise FileNotFound('文件不存在')
        path = self._managed_path(file_id, meta['kind'])
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise FileNotFound('文件不存在') from exc
        return self._record(meta), content

    def stored_path(self, file_id):
        """Return the validated path for server-side sending (never exposed)."""
        file_id = self._validate_id(file_id)
        meta = self._read_meta(file_id)
        if not meta:
            raise FileNotFound('文件不存在')
        return self._managed_path(file_id, meta['kind'])

    def _extract(self, record, content):
        kind = record['kind']
        if kind in TEXT_KINDS:
            return _truncate(_decode_text(content))
        if kind == 'docx':
            if _docx is None:
                raise DependencyUnavailable('未安装 python-docx，无法读取 DOCX 文件')
            return _truncate(self._read_docx(content))
        if kind == 'pptx':
            if _pptx is None:
                raise DependencyUnavailable('未安装 python-pptx，无法读取 PPTX 文件')
            return _truncate(self._read_pptx(content))
        if kind == 'xlsx':
            if _openpyxl is None:
                raise DependencyUnavailable('未安装 openpyxl，无法读取 XLSX 文件')
            return _truncate(self._read_xlsx(content))
        raise UnsupportedFile('该格式不支持文本读取')

    def read_text(self, file_id):
        """Extract readable text from a managed file; returns ``(text, truncated)``."""
        record, content = self.get(file_id)
        return self._extract(record, content)

    def preview(self, file_id):
        """Return ``(metadata, text, truncated)`` with a single file read."""
        record, content = self.get(file_id)
        text, truncated = self._extract(record, content)
        return record, text, truncated

    def _read_docx(self, content):
        try:
            document = _docx.Document(io.BytesIO(content))
            parts = [_clean_text(paragraph.text) for paragraph in document.paragraphs if paragraph.text]
            for table in document.tables:
                for row in table.rows[:MAX_TABLE_ROWS]:
                    cells = [_clean_text(cell.text) for cell in row.cells[:MAX_COLUMNS]]
                    if any(cells):
                        parts.append('\t'.join(cells))
            return '\n'.join(parts)
        except Exception as exc:
            raise FileError('DOCX 文件内容无法解析') from exc

    def _read_pptx(self, content):
        try:
            presentation = _pptx.Presentation(io.BytesIO(content))
            parts = []
            for index, slide in enumerate(presentation.slides, 1):
                parts.append(f'--- 幻灯片 {index} ---')
                for shape in slide.shapes:
                    if getattr(shape, 'has_text_frame', False) and shape.text_frame.text:
                        parts.append(_clean_text(shape.text_frame.text))
                    elif getattr(shape, 'has_table', False):
                        for row in islice(shape.table.rows, MAX_TABLE_ROWS):
                            cells = [_clean_text(cell.text) for cell in islice(row.cells, MAX_COLUMNS)]
                            if any(cells):
                                parts.append('\t'.join(cells))
            return '\n'.join(parts)
        except Exception as exc:
            raise FileError('PPTX 文件内容无法解析') from exc

    def _read_xlsx(self, content):
        workbook = None
        try:
            workbook = _openpyxl.load_workbook(
                io.BytesIO(content), read_only=True, data_only=True, keep_links=False
            )
            parts = []
            cells_seen = 0
            for sheet in workbook.worksheets[:MAX_SHEETS]:
                parts.append(f'--- 工作表 {_clean_text(sheet.title)} ---')
                for row in sheet.iter_rows(values_only=True):
                    if cells_seen >= MAX_TABLE_ROWS:
                        parts.append('（工作表内容过长，已截断）')
                        break
                    cells = ['' if value is None else _clean_text(value) for value in row[:MAX_COLUMNS]]
                    if len(row) > MAX_COLUMNS:
                        cells.append('…')
                    if any(cells):
                        parts.append('\t'.join(cells))
                    cells_seen += 1
                if cells_seen >= MAX_TABLE_ROWS:
                    break
            return '\n'.join(parts)
        except FileError:
            raise
        except Exception as exc:
            raise FileError('XLSX 文件内容无法解析') from exc
        finally:
            if workbook is not None:
                try:
                    workbook.close()
                except Exception:
                    pass

    def delete(self, file_id):
        """Delete one managed file; unknown ids raise :class:`FileNotFound`."""
        file_id = self._validate_id(file_id)
        meta = self._read_meta(file_id)
        if not meta:
            raise FileNotFound('文件不存在')
        path = self._managed_path(file_id, meta['kind'])
        try:
            path.unlink()
        except OSError as exc:
            raise FileError('文件删除失败') from exc
        self._meta_path(file_id).unlink(missing_ok=True)

    def prune(self, *, now=None):
        """Remove files older than the retention window, only inside the store."""
        if _is_link(self.directory) or _is_link(self.directory.parent):
            return 0
        cutoff = (now or _now()) - timedelta(days=self.retention_days)
        removed = 0
        try:
            entries = list(self.directory.iterdir())
        except OSError:
            return 0
        for entry in entries:
            if _is_link(entry):
                continue
            match = _META_RE.fullmatch(entry.name)
            if not match:
                continue
            file_id = match.group(1)
            meta = self._read_meta(file_id)
            if not meta:
                continue
            created = meta.get('created_ts')
            if not isinstance(created, (int, float)):
                try:
                    created = datetime.fromisoformat(meta['created_at']).timestamp()
                except (ValueError, TypeError):
                    continue
            candidate = self._data_path(file_id, meta['kind'])
            try:
                if not _is_link(candidate) and candidate.is_file():
                    created = min(created, candidate.stat().st_mtime)
            except OSError:
                pass
            if created > cutoff.timestamp():
                continue
            try:
                path = self._managed_path(file_id, meta['kind'])
            except FileNotFound:
                self._meta_path(file_id).unlink(missing_ok=True)
                continue
            try:
                path.unlink()
                self._meta_path(file_id).unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
        return removed
