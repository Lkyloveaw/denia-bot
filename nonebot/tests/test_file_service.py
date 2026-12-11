import io
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import file_service
from file_service import FileStore


def store_for(tmp_path, **kwargs):
    return FileStore(tmp_path, **kwargs)


def test_text_round_trip_uses_server_names(tmp_path):
    store = store_for(tmp_path)
    record = store.save('说明.md', '# 标题\n正文'.encode('utf-8'))

    assert file_service._ID_RE.fullmatch(record['id'])
    assert record['name'] == '说明.md'
    assert record['kind'] == 'markdown'
    assert record['size'] == len('# 标题\n正文'.encode('utf-8'))
    assert record['download_url'] == f"/api/files/{record['id']}"
    assert record['previewable'] is True

    directory = tmp_path / 'data' / 'files'
    assert (directory / f"{record['id']}.md").is_file()
    assert (directory / f"{record['id']}.json").is_file()
    # 原始文件名只出现在 sidecar，存储名完全由服务器生成。
    sidecar = json.loads((directory / f"{record['id']}.json").read_text(encoding='utf-8'))
    assert sidecar['name'] == '说明.md'
    assert file_service._ID_RE.fullmatch(sidecar['id'])

    assert store.read_text(record['id']) == ('# 标题\n正文', False)
    assert store.preview(record['id'])[1:] == ('# 标题\n正文', False)
    listed = store.list()
    assert [item['id'] for item in listed] == [record['id']]
    assert str(tmp_path) not in json.dumps(listed, ensure_ascii=False)


@pytest.mark.parametrize(
    ('name', 'kind', 'stored_extension'),
    [
        ('notes.txt', 'text', '.txt'),
        ('readme.markdown', 'markdown', '.md'),
        ('page.htm', 'html', '.html'),
        ('data.csv', 'csv', '.csv'),
    ],
)
def test_supported_text_formats(tmp_path, name, kind, stored_extension):
    store = store_for(tmp_path)
    record = store.save(name, b'plain content')
    assert record['kind'] == kind
    assert (tmp_path / 'data' / 'files' / f"{record['id']}{stored_extension}").is_file()
    assert store.read_text(record['id'])[0] == 'plain content'


@pytest.mark.parametrize(
    'name',
    ['../evil.md', '..\\evil.md', '/etc/passwd', 'C:\\temp\\x.md', 'folder/notes.md'],
)
def test_path_like_names_are_rejected(tmp_path, name):
    store = store_for(tmp_path)
    with pytest.raises(file_service.FileError):
        store.save(name, b'x')
    assert not (tmp_path / 'data' / 'files').exists()
    with pytest.raises(file_service.FileNotFound):
        store.get(name)
    with pytest.raises(file_service.FileNotFound):
        store.stored_path(name)


@pytest.mark.parametrize('name', ['run.exe', 'script.py', 'payload.js', 'install.bat'])
def test_executable_and_script_extensions_are_rejected(tmp_path, name):
    store = store_for(tmp_path)
    with pytest.raises(file_service.FileError) as excinfo:
        store.save(name, b'MZ')
    assert excinfo.value.status == 400
    assert '可执行' in str(excinfo.value)
    assert not (tmp_path / 'data' / 'files').exists()


@pytest.mark.parametrize('name', ['page.svg', 'archive.zip', 'noextension'])
def test_unsupported_extensions_are_rejected(tmp_path, name):
    store = store_for(tmp_path)
    with pytest.raises(file_service.UnsupportedFile) as excinfo:
        store.save(name, b'x')
    assert excinfo.value.status == 415
    assert '不支持' in str(excinfo.value)


def test_oversize_upload_is_rejected(tmp_path):
    store = store_for(tmp_path, max_bytes=8)
    with pytest.raises(file_service.FileTooLarge) as excinfo:
        store.save('a.txt', b'x' * 9)
    assert excinfo.value.status == 413
    assert not (tmp_path / 'data' / 'files').exists()


def test_utf16_text_with_bom_is_decoded(tmp_path):
    store = store_for(tmp_path)
    record = store.save('utf16.txt', '中文内容'.encode('utf-16'))
    assert store.read_text(record['id']) == ('中文内容', False)


def test_binary_text_is_rejected(tmp_path):
    store = store_for(tmp_path)
    with pytest.raises(file_service.UnsupportedFile):
        store.save('a.txt', b'\x00\x01\x02binary')
    with pytest.raises(file_service.UnsupportedFile):
        store.save('a.csv', b'\xff\xfe\x00\x00')


def test_fake_office_file_is_rejected(tmp_path):
    store = store_for(tmp_path)
    with pytest.raises(file_service.UnsupportedFile):
        store.save('fake.docx', b'not a zip')
    assert not (tmp_path / 'data' / 'files').exists()


def test_macro_enabled_docx_is_rejected(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('word/document.xml', '<w:document/>')
        archive.writestr('word/vbaProject.bin', 'macro payload')
    store = store_for(tmp_path)
    with pytest.raises(file_service.UnsupportedFile) as excinfo:
        store.save('report.docx', buffer.getvalue())
    assert '宏' in str(excinfo.value)
    assert not (tmp_path / 'data' / 'files').exists()


def test_junction_store_directory_is_rejected(tmp_path):
    if os.name != 'nt':
        pytest.skip('仅 Windows 支持目录 junction')
    target = tmp_path / 'outside'
    target.mkdir()
    link = tmp_path / 'data' / 'files'
    link.parent.mkdir()
    result = subprocess.run(
        ['cmd', '/c', 'mklink', '/J', str(link), str(target)], capture_output=True
    )
    if result.returncode != 0 or not link.exists():
        pytest.skip('当前环境不允许创建目录 junction')
    if not getattr(link, 'is_junction', lambda: False)():
        pytest.skip('当前 Python 不支持 junction 检测')
    store = FileStore(tmp_path)
    with pytest.raises(file_service.FileError):
        store.save('a.txt', b'x')
    assert not (target / 'a.txt').exists()


def test_symlink_is_not_followed(tmp_path):
    store = store_for(tmp_path)
    directory = tmp_path / 'data' / 'files'
    directory.mkdir(parents=True)
    outside = tmp_path / 'outside.txt'
    outside.write_text('secret', encoding='utf-8')
    file_id = '1700000000-abcdefabcdef'
    link = directory / f'{file_id}.txt'
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip('当前系统不允许创建符号链接，跳过 symlink 拒绝测试')
    (directory / f'{file_id}.json').write_text(json.dumps({
        'id': file_id,
        'name': 'outside.txt',
        'kind': 'text',
        'size': len('secret'),
        'created_at': '2026-01-01T00:00:00+00:00',
    }), encoding='utf-8')
    with pytest.raises(file_service.FileNotFound):
        store.get(file_id)
    assert store.list() == []


def test_docx_round_trip_reads_paragraphs_and_tables(tmp_path):
    docx = pytest.importorskip('docx', reason='python-docx 未安装，跳过 DOCX 读取往返')
    document = docx.Document()
    document.add_paragraph('DOCX 标记内容')
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = '表格甲'
    table.cell(0, 1).text = '表格乙'
    buffer = io.BytesIO()
    document.save(buffer)

    store = store_for(tmp_path)
    record = store.save('报告.docx', buffer.getvalue())
    text, truncated = store.read_text(record['id'])
    assert 'DOCX 标记内容' in text
    assert '表格甲' in text and '表格乙' in text
    assert truncated is False


def test_pptx_round_trip_reads_slides(tmp_path):
    pptx = pytest.importorskip('pptx', reason='python-pptx 未安装，跳过 PPTX 读取往返')
    presentation = pptx.Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    slide.shapes.title.text = 'PPTX 标记标题'
    slide.placeholders[1].text = 'PPTX 标记正文'
    buffer = io.BytesIO()
    presentation.save(buffer)

    store = store_for(tmp_path)
    record = store.save('演示.pptx', buffer.getvalue())
    text, _truncated = store.read_text(record['id'])
    assert 'PPTX 标记标题' in text
    assert 'PPTX 标记正文' in text


def test_xlsx_round_trip_reads_cells(tmp_path):
    openpyxl = pytest.importorskip('openpyxl', reason='openpyxl 未安装，跳过 XLSX 读取往返')
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet['A1'] = 'XLSX 标记'
    sheet['B2'] = 42
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()

    store = store_for(tmp_path)
    record = store.save('表格.xlsx', buffer.getvalue())
    text, _truncated = store.read_text(record['id'])
    assert 'XLSX 标记' in text
    assert '42' in text


def test_missing_office_dependency_has_clear_reason(tmp_path, monkeypatch):
    store = store_for(tmp_path)
    record = store.save('a.docx', _minimal_docx())
    monkeypatch.setattr(file_service, '_docx', None)
    with pytest.raises(file_service.DependencyUnavailable) as excinfo:
        store.read_text(record['id'])
    assert 'python-docx' in str(excinfo.value)
    entry = next(item for item in file_service.format_availability() if item['format'] == 'docx')
    assert entry['available'] is False
    assert 'python-docx' in entry['reason']


def test_delete_removes_file_and_metadata(tmp_path):
    store = store_for(tmp_path)
    record = store.save('a.txt', b'hello')
    store.delete(record['id'])
    assert store.list() == []
    with pytest.raises(file_service.FileNotFound):
        store.get(record['id'])
    with pytest.raises(file_service.FileNotFound):
        store.delete(record['id'])


def test_prune_only_removes_expired_managed_files(tmp_path):
    store = store_for(tmp_path, retention_days=7)
    record = store.save('old.md', b'old')
    directory = tmp_path / 'data' / 'files'
    meta_path = directory / f"{record['id']}.json"
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta['created_ts'] = time.time() - 8 * 24 * 3600
    meta['created_at'] = '2020-01-01T00:00:00+00:00'
    meta_path.write_text(json.dumps(meta), encoding='utf-8')

    unrelated = directory / 'keep.txt'
    unrelated.write_text('keep', encoding='utf-8')
    outside = tmp_path / 'outside.md'
    outside.write_text('outside', encoding='utf-8')

    assert store.prune() == 1
    assert not (directory / f"{record['id']}.md").exists()
    assert not meta_path.exists()
    assert unrelated.exists()
    assert outside.exists()


def test_html_is_read_back_as_text(tmp_path):
    store = store_for(tmp_path)
    payload = b'<script>alert(1)</script><p>hello</p>'
    record = store.save('page.html', payload)
    text, _truncated = store.read_text(record['id'])
    assert text == payload.decode('utf-8')
    assert record['kind'] == 'html'


def test_empty_upload_is_rejected(tmp_path):
    store = store_for(tmp_path)
    with pytest.raises(file_service.FileError):
        store.save('a.txt', b'')


def _minimal_docx():
    docx = pytest.importorskip('docx', reason='python-docx 未安装，无法构造 DOCX 测试样本')
    document = docx.Document()
    document.add_paragraph('sample')
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
