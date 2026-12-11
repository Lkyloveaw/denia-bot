import csv
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import document_service
from document_service import DocumentService


def make_service(tmp_path):
    return DocumentService(tmp_path)


def test_text_and_markdown_generation(tmp_path):
    service = make_service(tmp_path)
    text = service.generate('测试标题', 'txt', '第一行\n第二行')
    markdown = service.generate('测试标题', 'md', '正文')

    assert document_service._ID_RE.fullmatch(text['id'])
    assert text['name'] == '测试标题.txt'
    assert text['kind'] == 'text'
    assert text['download_url'] == f"/api/documents/{text['id']}"
    assert text['created_at']
    assert text['size'] > 0
    assert text['size'] == len(service.get(text['id'])[1])
    assert '测试标题' in service.get(text['id'])[1].decode('utf-8')
    assert markdown['kind'] == 'markdown'
    assert service.get(markdown['id'])[1].startswith('# 测试标题'.encode('utf-8'))


def test_generated_files_stay_under_exports(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('根目录', 'txt', '内容')
    exports = tmp_path / 'data' / 'exports'
    files = sorted(path.name for path in exports.iterdir())
    assert files == sorted([f"{record['id']}.txt", f"{record['id']}.json"])
    assert all(path.is_file() for path in exports.iterdir())
    assert not (tmp_path / 'root.txt').exists()
    assert str(tmp_path) not in json.dumps(service.list(), ensure_ascii=False)


def test_csv_generation_escapes_rows_and_formulas(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('数据', 'csv', '名字,值\n"艾,米",=1+1\n负数,-1')
    payload = service.get(record['id'])[1]
    rows = list(csv.reader(io.StringIO(payload.decode('utf-8-sig'))))
    assert rows[0] == ['名字', '值']
    assert rows[1] == ['艾,米', "'=1+1"]
    assert rows[2] == ['负数', "'-1"]


def test_html_is_escaped_and_contains_no_scripts(tmp_path):
    service = make_service(tmp_path)
    title = '<script>alert("title")</script>'
    content = '</pre><img src=x onerror=alert(1)><script>alert(2)</script>'
    record = service.generate(title, 'html', content)
    payload = service.get(record['id'])[1].decode('utf-8')

    assert '<script' not in payload
    assert '<img' not in payload
    assert '&lt;script&gt;' in payload
    assert '&lt;img' in payload
    assert 'onerror=alert(1)' in payload  # 文本保留，但已整体转义
    assert '&lt;/pre&gt;' in payload


def test_invalid_title_format_and_content_are_rejected(tmp_path):
    service = make_service(tmp_path)
    with pytest.raises(document_service.DocumentError):
        service.generate('', 'txt', 'x')
    with pytest.raises(document_service.DocumentError):
        service.generate('x' * 81, 'txt', 'x')
    with pytest.raises(document_service.DocumentUnsupported):
        service.generate('x', 'pdf', 'x')
    with pytest.raises(document_service.DocumentError):
        service.generate('x', 'txt', '   ')


def test_content_and_row_limits(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    monkeypatch.setattr(document_service, 'MAX_CONTENT_CHARS', 10)
    with pytest.raises(document_service.DocumentTooLarge):
        service.generate('x', 'txt', 'x' * 11)

    monkeypatch.setattr(document_service, 'MAX_CONTENT_CHARS', 200_000)
    monkeypatch.setattr(document_service, 'MAX_ROWS', 2)
    with pytest.raises(document_service.DocumentTooLarge):
        service.generate('x', 'csv', 'a\nb\nc')


def test_title_cannot_escape_the_export_directory(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('../../逃逸', 'md', '正文')
    assert '/' not in record['name']
    assert '\\' not in record['name']
    assert not (tmp_path / '逃逸.md').exists()
    assert not (tmp_path / 'data' / '逃逸.md').exists()
    assert (tmp_path / 'data' / 'exports' / f"{record['id']}.md").is_file()


def test_delete_removes_document_and_metadata(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('删除我', 'txt', 'x')
    service.delete(record['id'])
    assert service.list() == []
    with pytest.raises(document_service.DocumentNotFound):
        service.get(record['id'])
    with pytest.raises(document_service.DocumentNotFound):
        service.delete(record['id'])


def test_prune_only_removes_expired_exports(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('旧文档', 'md', 'old')
    exports = tmp_path / 'data' / 'exports'
    meta_path = exports / f"{record['id']}.json"
    meta = json.loads(meta_path.read_text(encoding='utf-8'))
    meta['created_ts'] = time.time() - 8 * 24 * 3600
    meta['created_at'] = '2020-01-01T00:00:00+00:00'
    meta_path.write_text(json.dumps(meta), encoding='utf-8')

    unrelated = exports / 'keep.txt'
    unrelated.write_text('keep', encoding='utf-8')
    outside = tmp_path / 'outside.md'
    outside.write_text('outside', encoding='utf-8')

    assert service.prune() == 1
    assert not (exports / f"{record['id']}.md").exists()
    assert not meta_path.exists()
    assert unrelated.exists()
    assert outside.exists()


def test_prune_uses_file_mtime(tmp_path):
    service = make_service(tmp_path)
    record = service.generate('旧文件', 'md', 'old')
    data_path = tmp_path / 'data' / 'exports' / f"{record['id']}.md"
    old = time.time() - 8 * 24 * 3600
    os.utime(data_path, (old, old))
    assert service.prune() == 1
    assert not data_path.exists()


def test_docx_generation_round_trip(tmp_path):
    docx = pytest.importorskip('docx', reason='python-docx 未安装，跳过 DOCX 生成往返')
    service = make_service(tmp_path)
    record = service.generate('周报', 'docx', '第一段\n第二段')
    payload = service.get(record['id'])[1]
    document = docx.Document(io.BytesIO(payload))
    texts = '\n'.join(paragraph.text for paragraph in document.paragraphs)
    assert '周报' in texts
    assert '第一段' in texts and '第二段' in texts
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert not any('vbaproject.bin' in name.lower() for name in archive.namelist())


def test_pptx_generation_round_trip(tmp_path):
    pptx = pytest.importorskip('pptx', reason='python-pptx 未安装，跳过 PPTX 生成往返')
    service = make_service(tmp_path)
    record = service.generate('演示', 'pptx', '第一页\n内容甲\n\n第二页\n内容乙')
    payload = service.get(record['id'])[1]
    presentation = pptx.Presentation(io.BytesIO(payload))
    texts = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            if getattr(shape, 'has_text_frame', False):
                texts.append(shape.text_frame.text)
    joined = '\n'.join(texts)
    assert '演示' in joined
    assert '内容甲' in joined and '内容乙' in joined
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert not any('vbaproject.bin' in name.lower() for name in archive.namelist())


def test_xlsx_generation_round_trip_keeps_formulas_as_text(tmp_path):
    openpyxl = pytest.importorskip('openpyxl', reason='openpyxl 未安装，跳过 XLSX 生成往返')
    service = make_service(tmp_path)
    record = service.generate('表格', 'xlsx', '名称,数量\n苹果,3\n公式,=1+1')
    payload = service.get(record['id'])[1]
    workbook = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        values = [cell.value for row in workbook.active.iter_rows() for cell in row]
        assert '苹果' in values
        formula_cell = next(
            cell for row in workbook.active.iter_rows() for cell in row
            if cell.value == '=1+1'
        )
        assert formula_cell.data_type != 'f'
    finally:
        workbook.close()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert not any('vbaproject.bin' in name.lower() for name in archive.namelist())


@pytest.mark.parametrize(
    ('format_code', 'module_name', 'reason_part'),
    [
        ('docx', '_docx', 'python-docx'),
        ('pptx', '_pptx', 'python-pptx'),
        ('xlsx', '_openpyxl', 'openpyxl'),
    ],
)
def test_missing_office_dependency_has_clear_reason(
    tmp_path, monkeypatch, format_code, module_name, reason_part
):
    monkeypatch.setattr(document_service, module_name, None)
    service = make_service(tmp_path)
    with pytest.raises(document_service.DocumentDependencyUnavailable) as excinfo:
        service.generate('x', format_code, 'x')
    assert reason_part in str(excinfo.value)
    entry = next(
        item for item in document_service.format_availability()
        if item['format'] == format_code
    )
    assert entry['available'] is False
    assert reason_part in entry['reason']


def test_all_formats_are_listed(tmp_path):
    formats = document_service.format_availability()
    assert [item['format'] for item in formats] == ['txt', 'md', 'html', 'csv', 'docx', 'pptx', 'xlsx']
    assert all('reason' in item for item in formats)
