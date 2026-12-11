"""Sandboxed document generation for the admin panel.

Generated files live under ``<nonebot>/data/exports/``.  The server owns the
stored filename and the export directory; the request only carries a title,
a fixed format code and text content.  Office writers are optional imports and
the UI receives a clear unavailable reason when a dependency is missing.

Security choices:

* uploaded/downloaded content never becomes a path or a template;
* HTML output is fully escaped and contains no scripts;
* office output never enables macros, external templates or formulas
  (spreadsheet strings beginning with ``=`` are written as text cells);
* CSV cells that could be interpreted as formulas by a spreadsheet are
  prefixed with an apostrophe;
* exports are pruned by retention only inside the managed directory.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from html import escape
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
    from openpyxl.styles import Font
except Exception:  # 可选依赖缺失或加载失败时降级
    _openpyxl = None
    Font = None

DEFAULT_ROOT = Path(__file__).resolve().parent
EXPORT_DIR = Path('data') / 'exports'
RETENTION_DAYS = 7
MAX_CONTENT_CHARS = 200_000
MAX_OUTPUT_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5_000
MAX_COLUMNS = 100
MAX_LINES = 2_000
MAX_SLIDES = 30

_ID_RE = re.compile(r'^[0-9]{10,16}-[a-f0-9]{12}$')
_META_RE = re.compile(r'^([0-9]{10,16}-[a-f0-9]{12})\.json$')
_BAD_FILENAME = re.compile(r'[\\/:*?"<>|\r\n\x00-\x1f\x7f]')
_XML_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')

#: API format code -> (metadata kind, extension, label)
FORMATS = {
    'txt': ('text', '.txt', '纯文本'),
    'md': ('markdown', '.md', 'Markdown'),
    'html': ('html', '.html', 'HTML'),
    'csv': ('csv', '.csv', 'CSV'),
    'docx': ('docx', '.docx', 'Word DOCX'),
    'pptx': ('pptx', '.pptx', 'PowerPoint PPTX'),
    'xlsx': ('xlsx', '.xlsx', 'Excel XLSX'),
}
ALIASES = {
    'text': 'txt',
    'plain': 'txt',
    'plaintext': 'txt',
    'markdown': 'md',
    'htm': 'html',
    'word': 'docx',
    'powerpoint': 'pptx',
    'ppt': 'pptx',
    'excel': 'xlsx',
}
KIND_MIME = {
    'text': 'text/plain',
    'markdown': 'text/markdown',
    'html': 'text/html',
    'csv': 'text/csv',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}
KIND_EXTENSION = {entry[0]: entry[1] for entry in FORMATS.values()}


class DocumentError(Exception):
    """Base error carrying the HTTP status the panel should return."""

    status = 400


class DocumentNotFound(DocumentError):
    status = 404


class DocumentUnsupported(DocumentError):
    status = 415


class DocumentTooLarge(DocumentError):
    status = 413


class DocumentDependencyUnavailable(DocumentError):
    status = 503


def format_availability():
    """Return every supported writer plus a clear reason when unavailable."""
    result = []
    for code, (kind, _extension, label) in FORMATS.items():
        available = True
        reason = None
        if kind == 'docx' and _docx is None:
            available = False
            reason = '未安装 python-docx，无法生成 DOCX 文件'
        elif kind == 'pptx' and _pptx is None:
            available = False
            reason = '未安装 python-pptx，无法生成 PPTX 文件'
        elif kind == 'xlsx' and _openpyxl is None:
            available = False
            reason = '未安装 openpyxl，无法生成 XLSX 文件'
        result.append({
            'format': code,
            'kind': kind,
            'label': label,
            'available': available,
            'reason': reason,
        })
    return result


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.isoformat(timespec='seconds')


def _clean_text(value):
    return _XML_INVALID.sub('', str(value))


def _safe_filename(title, extension):
    name = _BAD_FILENAME.sub('_', title).strip().strip('.')
    name = name[:60] or '文档'
    return f'{name}{extension}'


def _title(raw):
    if not isinstance(raw, str):
        raise DocumentError('标题必须是文本')
    title = raw.strip()
    if not title:
        raise DocumentError('标题不能为空')
    if len(title) > 80:
        raise DocumentError('标题最多 80 个字符')
    if _XML_INVALID.search(title) or any(char in '\r\n\t' for char in title):
        raise DocumentError('标题包含无效字符')
    return title


def _content(raw, *, limit=None):
    if limit is None:
        limit = MAX_CONTENT_CHARS
    if not isinstance(raw, str):
        raise DocumentError('内容必须是文本')
    if len(raw) > limit:
        raise DocumentTooLarge(f'内容超过 {limit} 个字符限制')
    content = raw.replace('\r\n', '\n').replace('\r', '\n')
    if '\x00' in content:
        raise DocumentError('内容包含无效字符')
    if not content.strip():
        raise DocumentError('内容不能为空')
    return content


def _csv_rows(content):
    rows = []
    try:
        for index, row in enumerate(csv.reader(io.StringIO(content))):
            if index >= MAX_ROWS:
                raise DocumentTooLarge(f'表格最多支持 {MAX_ROWS} 行')
            if len(row) > MAX_COLUMNS:
                raise DocumentTooLarge(f'表格最多支持 {MAX_COLUMNS} 列')
            rows.append([_clean_text(cell) for cell in row])
    except csv.Error as exc:
        raise DocumentError('CSV 内容格式无效') from exc
    if not rows:
        raise DocumentError('内容不能为空')
    return rows


def _csv_safe(cell):
    """Neutralise spreadsheet formulas when a CSV is opened in Excel."""
    if cell[:1] in ('=', '+', '-', '@'):
        return "'" + cell
    return cell


def _build_text(title, content):
    underline = '=' * min(len(title), 60)
    return f'{title}\n{underline}\n\n{content}\n'.encode('utf-8')


def _build_markdown(title, content):
    return f'# {title}\n\n{content}\n'.encode('utf-8')


def _build_html(title, content):
    safe_title = escape(title)
    safe_content = escape(content)
    document = f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
body {{ margin: 0; padding: 32px; color: #1f2328; background: #ffffff;
  font: 15px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans CJK SC", sans-serif; }}
main {{ max-width: 880px; margin: 0 auto; }}
h1 {{ font-size: 26px; line-height: 1.35; margin: 0 0 20px; }}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; margin: 0; }}
</style>
</head>
<body>
<main>
<h1>{safe_title}</h1>
<pre>{safe_content}</pre>
</main>
</body>
</html>
'''
    return document.encode('utf-8')


def _build_csv(title, content):
    rows = _csv_rows(content)
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\r\n')
    for row in rows:
        writer.writerow([_csv_safe(cell) for cell in row])
    return output.getvalue().encode('utf-8-sig')


def _build_docx(title, content):
    if _docx is None:
        raise DocumentDependencyUnavailable('未安装 python-docx，无法生成 DOCX 文件')
    lines = content.split('\n')
    if len(lines) > MAX_LINES:
        raise DocumentTooLarge(f'内容最多 {MAX_LINES} 行')
    document = _docx.Document()
    document.add_heading(_clean_text(title), level=0)
    for line in lines:
        if line.strip():
            document.add_paragraph(_clean_text(line))
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _slide_blocks(content):
    blocks = [block for block in re.split(r'(?m)^\s*---\s*$', content) if block.strip()]
    if len(blocks) <= 1:
        source = blocks[0] if blocks else content
        blocks = [block for block in re.split(r'\n\s*\n', source) if block.strip()]
    lines = []
    for block in blocks:
        current = [line for line in block.split('\n') if line.strip()]
        if not current:
            continue
        for start in range(0, len(current), 12):
            lines.append(current[start:start + 12])
    if len(lines) > MAX_SLIDES:
        raise DocumentTooLarge(f'幻灯片最多 {MAX_SLIDES} 页')
    return lines


def _build_pptx(title, content):
    if _pptx is None:
        raise DocumentDependencyUnavailable('未安装 python-pptx，无法生成 PPTX 文件')
    presentation = _pptx.Presentation()
    title_slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    title_slide.shapes.title.text = _clean_text(title)
    if len(title_slide.placeholders) > 1:
        title_slide.placeholders[1].text = '由 Denia 管理面板生成'
    for index, lines in enumerate(_slide_blocks(content), 1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = f'第 {index} 部分'
        frame = slide.placeholders[1].text_frame
        frame.clear()
        for position, line in enumerate(lines):
            paragraph = frame.paragraphs[0] if position == 0 else frame.add_paragraph()
            paragraph.text = _clean_text(line)
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


def _sheet_title(title):
    name = re.sub(r'[\\/*?:\[\]]', '_', title).strip()[:31]
    return name or '文档'


def _build_xlsx(title, content):
    if _openpyxl is None:
        raise DocumentDependencyUnavailable('未安装 openpyxl，无法生成 XLSX 文件')
    rows = _csv_rows(content)
    workbook = _openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = _sheet_title(title)
    for row_index, row in enumerate(rows, 1):
        for column_index, value in enumerate(row, 1):
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            if isinstance(value, str) and value.startswith('='):
                cell.data_type = 's'
            if row_index == 1 and Font is not None:
                cell.font = Font(bold=True)
    sheet.freeze_panes = 'A2'
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _render(format_code, title, content):
    if format_code == 'txt':
        return _build_text(title, content)
    if format_code == 'md':
        return _build_markdown(title, content)
    if format_code == 'html':
        return _build_html(title, content)
    if format_code == 'csv':
        return _build_csv(title, content)
    if format_code == 'docx':
        return _build_docx(title, content)
    if format_code == 'pptx':
        return _build_pptx(title, content)
    if format_code == 'xlsx':
        return _build_xlsx(title, content)
    raise DocumentUnsupported('不支持的文档格式')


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


class DocumentService:
    """Generate, list, download and prune exports in one managed directory."""

    def __init__(self, root=DEFAULT_ROOT, *, retention_days=RETENTION_DAYS):
        self.directory = Path(root) / EXPORT_DIR
        self.retention_days = int(retention_days)

    # -- storage helpers ---------------------------------------------------
    def _meta_path(self, document_id):
        return self.directory / f'{document_id}.json'

    def _data_path(self, document_id, kind):
        return self.directory / f'{document_id}{KIND_EXTENSION[kind]}'

    def _validate_id(self, document_id):
        if not isinstance(document_id, str) or not _ID_RE.fullmatch(document_id):
            raise DocumentNotFound('文档不存在')
        return document_id

    def _read_meta(self, document_id):
        path = self._meta_path(document_id)
        if _is_link(path) or not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get('id') != document_id:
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
            'download_url': f"/api/documents/{meta['id']}",
        }

    def _managed_path(self, document_id, kind):
        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise DocumentNotFound('文档不存在')
        path = self._data_path(document_id, kind)
        if _is_link(path) or not path.is_file():
            raise DocumentNotFound('文档不存在')
        if not _inside(self.directory, path):
            raise DocumentNotFound('文档不存在')
        return path

    def _write_bytes(self, path, content):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise

    def _write_meta(self, document_id, meta):
        path = self._meta_path(document_id)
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
    def generate(self, title, format_code, content):
        """Build one document and return its public metadata."""
        code = ALIASES.get(str(format_code).strip().lower(), str(format_code).strip().lower())
        if code not in FORMATS:
            raise DocumentUnsupported('不支持的文档格式')
        title = _title(title)
        content = _content(content)
        kind, extension, _label = FORMATS[code]
        payload = _render(code, title, content)
        if len(payload) > MAX_OUTPUT_BYTES:
            raise DocumentTooLarge(f'生成文件超过 {MAX_OUTPUT_BYTES // (1024 * 1024)} MB 限制')

        self.prune()
        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise DocumentError('导出目录无效')
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            raise DocumentError('导出目录不可用') from exc
        if _is_link(self.directory) or _is_link(self.directory.parent):
            raise DocumentError('导出目录无效')
        document_id = None
        for _ in range(10):
            candidate = f'{int(time.time())}-{secrets.token_hex(6)}'
            if (self._meta_path(candidate).exists() or
                    any((self.directory / f'{candidate}{ext}').exists()
                        for ext in KIND_EXTENSION.values())):
                continue
            document_id = candidate
            break
        if document_id is None:
            raise DocumentError('文档保存失败，请重试')

        meta = {
            'id': document_id,
            'title': title,
            'name': _safe_filename(title, extension),
            'kind': kind,
            'size': len(payload),
            'created_at': _iso(_now()),
            'created_ts': time.time(),
        }
        path = self._data_path(document_id, kind)
        try:
            self._write_bytes(path, payload)
            self._write_meta(document_id, meta)
        except OSError as exc:
            path.unlink(missing_ok=True)
            self._meta_path(document_id).unlink(missing_ok=True)
            raise DocumentError('文档保存失败，请检查存储空间') from exc
        return self._record(meta)

    def list(self):
        """Return generated documents, newest first, pruning expired ones first."""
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
            document_id = match.group(1)
            meta = self._read_meta(document_id)
            if not meta:
                continue
            try:
                path = self._managed_path(document_id, meta['kind'])
            except DocumentNotFound:
                continue
            if path.stat().st_size != meta['size']:
                continue
            records.append(self._record(meta))
        records.sort(key=lambda item: item['created_at'], reverse=True)
        return records[:100]

    def get(self, document_id):
        """Return ``(metadata, bytes)`` for one generated document."""
        document_id = self._validate_id(document_id)
        meta = self._read_meta(document_id)
        if not meta:
            raise DocumentNotFound('文档不存在')
        path = self._managed_path(document_id, meta['kind'])
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise DocumentNotFound('文档不存在') from exc
        return self._record(meta), content

    def stored_path(self, document_id):
        """Return the validated path for server-side sending (never exposed)."""
        document_id = self._validate_id(document_id)
        meta = self._read_meta(document_id)
        if not meta:
            raise DocumentNotFound('文档不存在')
        return self._managed_path(document_id, meta['kind'])

    def delete(self, document_id):
        """Delete one generated document; unknown ids raise :class:`DocumentNotFound`."""
        document_id = self._validate_id(document_id)
        meta = self._read_meta(document_id)
        if not meta:
            raise DocumentNotFound('文档不存在')
        path = self._managed_path(document_id, meta['kind'])
        try:
            path.unlink()
        except OSError as exc:
            raise DocumentError('文档删除失败') from exc
        self._meta_path(document_id).unlink(missing_ok=True)

    def prune(self, *, now=None):
        """Remove exports older than the retention window, only inside exports."""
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
            document_id = match.group(1)
            meta = self._read_meta(document_id)
            if not meta:
                continue
            created = meta.get('created_ts')
            if not isinstance(created, (int, float)):
                try:
                    created = datetime.fromisoformat(meta['created_at']).timestamp()
                except (ValueError, TypeError):
                    continue
            candidate = self._data_path(document_id, meta['kind'])
            try:
                if not _is_link(candidate) and candidate.is_file():
                    created = min(created, candidate.stat().st_mtime)
            except OSError:
                pass
            if created > cutoff.timestamp():
                continue
            try:
                path = self._managed_path(document_id, meta['kind'])
            except DocumentNotFound:
                self._meta_path(document_id).unlink(missing_ok=True)
                continue
            try:
                path.unlink()
                self._meta_path(document_id).unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
        return removed
