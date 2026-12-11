"""Search service tests: local provider, fake provider, citations and degradation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import search_service


def _row(index: int, **changes) -> dict:
    row = {
        "id": f"kb-{index:016x}",
        "title": f"条目 {index}",
        "heading_path": f"演示来源 > 条目 {index}",
        "snippet": f"第 {index} 条资料的摘要",
        "score": float(index),
        "source_label": "演示来源",
        "source_url": f"https://example.com/{index}",
        "fetched_at": 1700000000 + index,
        "updated_at": 1700000000 + index,
        "category": "演示分类",
        "media": {"available": False, "reason": "本地知识源未包含图片或视频元数据"},
    }
    row.update(changes)
    return row


class FakeProvider:
    name = "fake-index"

    def __init__(self, rows=(), *, reason="", error=None, lookup=None):
        self.rows = list(rows)
        self.reason = reason
        self.error = error
        self.lookup_rows = dict(lookup or {})
        self.queries = []

    def describe(self):
        return {
            "backend": self.name,
            "available": not self.reason,
            "reason": self.reason,
            "sources": [] if self.reason else ["演示来源"],
        }

    def search(self, query, limit):
        self.queries.append((query, limit))
        if self.reason:
            raise search_service.SearchUnavailable(self.reason)
        if self.error:
            raise self.error
        return self.rows

    def lookup(self, source_id):
        if self.reason:
            raise search_service.SearchUnavailable(self.reason)
        return self.lookup_rows.get(source_id)


def service(provider=None) -> search_service.SearchService:
    return search_service.SearchService(provider or FakeProvider())


def test_results_are_ordered_by_score_and_keep_citation_fields():
    provider = FakeProvider([_row(1), _row(9), _row(5)])
    data = service(provider).search("生日", limit=2)
    assert data["available"] is True
    assert data["query"] == "生日"
    assert data["count"] == 2
    assert [row["score"] for row in data["results"]] == [9.0, 5.0]
    result = data["results"][0]
    assert result["title"] == "条目 9"
    assert result["heading_path"] == "演示来源 > 条目 9"
    assert result["snippet"] == "第 9 条资料的摘要"
    assert result["source_label"] == "演示来源"
    assert result["source_url"] == "https://example.com/9"
    assert result["source_path"] == "kb://kb-0000000000000009"
    assert result["fetched_at"] == 1700000009
    assert result["updated_at"] == 1700000009
    assert result["score"] == 9.0
    assert result["provenance_href"].startswith("/api/search/source?id=kb-")
    assert "\\" not in result["source_path"]


def test_empty_source_is_reported_not_fabricated():
    data = service(FakeProvider([])).search("不存在的词")
    assert data["available"] is True
    assert data["count"] == 0
    assert data["results"] == []
    assert data["warnings"] == []


def test_unavailable_source_returns_reason_and_no_results():
    data = service(FakeProvider(reason="本地知识目录不存在")).search("生日")
    assert data["available"] is False
    assert data["degraded"] is True
    assert "本地知识目录不存在" in data["reason"]
    assert data["count"] == 0
    assert data["results"] == []


def test_provider_crash_degrades_without_leaking_internals():
    provider = FakeProvider(error=RuntimeError("secret C:/private/index.sqlite3"))
    data = service(provider).search("生日")
    assert data["available"] is False
    assert data["results"] == []
    assert "搜索服务暂时不可用" == data["reason"]
    assert "secret" not in json.dumps(data, ensure_ascii=False)
    assert "private" not in json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize("query", ["", "   ", "\x00\u202e", "\n\t"])
def test_empty_or_control_only_query_is_rejected(query):
    with pytest.raises(search_service.SearchValidationError, match="查询不能为空"):
        service().search(query)


def test_query_length_is_capped():
    provider = FakeProvider([])
    assert service(provider).search("长" * 200)["count"] == 0
    with pytest.raises(search_service.SearchValidationError, match="查询过长"):
        service(provider).search("长" * 201)
    with pytest.raises(search_service.SearchValidationError, match="查询必须为字符串"):
        service(provider).search(123)


@pytest.mark.parametrize("limit", [0, -1, 21, "abc", 1.5, True, None])
def test_result_limit_is_strict(limit):
    with pytest.raises(search_service.SearchValidationError):
        service().search("生日", limit=limit)


def test_results_are_capped_at_twenty():
    rows = [_row(index) for index in range(1, 31)]
    data = service(FakeProvider(rows)).search("条目", limit=20)
    assert data["count"] == 20
    assert [row["score"] for row in data["results"]] == [float(i) for i in range(30, 10, -1)]
    assert len({row["id"] for row in data["results"]}) == 20


def test_snippets_and_urls_are_sanitized():
    provider = FakeProvider([
        _row(
            1,
            snippet="\x00<script>alert(1)</script>\u202e" + "长" * 400,
            source_url="javascript:alert(1)",
            media={"available": True, "kind": "image", "url": "javascript:alert(1)"},
        ),
        _row(2, source_url="https://user:pass@example.com/x", media={"available": True}),
    ])
    data = service(provider).search("条目", limit=2)
    first, second = data["results"]
    assert "\x00" not in first["snippet"]
    assert "\u202e" not in first["snippet"]
    assert "<script>" not in first["snippet"]
    assert len(first["snippet"]) <= search_service.SNIPPET_CHARS + 2
    assert first["source_url"] is None
    assert first["media"]["available"] is False
    assert "元数据无效" in first["media"]["reason"]
    assert second["source_url"] is None
    assert second["media"]["available"] is False


def test_warnings_report_missing_original_links_and_media():
    data = service(FakeProvider([_row(1, source_url=None)])).search("条目")
    assert data["degraded"] is True
    assert any("未记录原始链接" in item for item in data["warnings"])
    assert any("图片或视频" in item for item in data["warnings"])


def test_source_lookup_returns_provenance_and_unknown_is_none():
    source = {
        "id": "kb-0000000000000007",
        "title": "达妮娅",
        "heading_path": "设定 > 角色 > 达妮娅",
        "content": "达妮娅的生日记录。",
        "truncated": False,
        "source_label": "达妮娅",
        "source_url": "https://example.com/char",
        "fetched_at": 1700000007,
        "updated_at": 1700000007,
        "category": "角色",
        "media": {"available": False, "reason": "本地知识源未包含图片或视频元数据"},
        "provenance": {
            "backend": "local-knowledge",
            "local_source": "达妮娅",
            "original_url": "https://example.com/char",
            "fetched_at": 1700000007,
            "updated_at": 1700000007,
            "note": "本地 Markdown 知识库",
        },
    }
    provider = FakeProvider(lookup={"kb-0000000000000007": source})
    found = service(provider).lookup("kb-0000000000000007")
    assert found is not None
    assert found["id"] == "kb-0000000000000007"
    assert found["title"] == "达妮娅"
    assert found["source_url"] == "https://example.com/char"
    assert found["provenance"]["local_source"] == "达妮娅"
    assert found["provenance"]["original_url"] == "https://example.com/char"
    assert found["provenance"]["fetched_at"] == 1700000007
    assert found["source_path"] == "kb://kb-0000000000000007"
    assert service(provider).lookup("kb-00000000000000ff") is None


@pytest.mark.parametrize("source_id", ["", "../etc/passwd", "kb://x", "kb-1;rm", "x" * 65])
def test_invalid_source_ids_are_rejected(source_id):
    with pytest.raises(search_service.SearchValidationError, match="来源 id 无效"):
        service().lookup(source_id)


def test_local_provider_reads_provenance_and_media(tmp_path):
    (tmp_path / "角色.md").write_text(
        "# 测试知识\n\n"
        "## 正文\n\n"
        "### 达妮娅\n\n"
        "> **来源**: [官网角色页](https://example.com/char)\n"
        "> **分类**: 角色设定\n\n"
        "达妮娅的生日是测试数据。\n\n"
        "![立绘](https://example.com/char.png)\n",
        encoding="utf-8",
    )
    (tmp_path / "视频.md").write_text(
        "# 视频资料\n\n"
        "### 演示视频\n\n"
        "视频来源：https://www.bilibili.com/video/BV123456\n",
        encoding="utf-8",
    )
    provider = search_service.KnowledgeProvider(tmp_path)
    data = search_service.SearchService(provider).search("生日", limit=5)
    assert data["available"] is True
    assert data["source_count"] == 2
    assert data["count"] == 1
    result = data["results"][0]
    assert result["title"] == "达妮娅"
    assert result["heading_path"] == "测试知识 > 正文 > 达妮娅"
    assert result["source_label"] == "角色"
    assert result["source_url"] == "https://example.com/char"
    assert result["category"] == "角色设定"
    assert result["media"]["available"] is True
    assert result["media"]["kind"] == "image"
    assert result["media"]["url"] == "https://example.com/char.png"
    assert result["fetched_at"] == result["updated_at"]
    dumped = json.dumps(data, ensure_ascii=False)
    assert str(tmp_path) not in dumped
    assert "角色.md" not in dumped
    assert "视频.md" not in dumped

    detail = search_service.SearchService(provider).lookup(result["id"])
    assert detail is not None
    assert detail["title"] == "达妮娅"
    assert detail["source_label"] == "角色"
    assert detail["heading_path"] == "测试知识 > 正文 > 达妮娅"
    assert detail["provenance"]["original_url"] == "https://example.com/char"
    assert detail["provenance"]["local_source"] == "角色"
    assert detail["content"].startswith("达妮娅的生日是测试数据。")
    assert detail["media"]["kind"] == "image"

    video = search_service.SearchService(provider).search("视频", limit=5)["results"][0]
    assert video["media"]["available"] is True
    assert video["media"]["kind"] == "video"
    assert video["media"]["url"].startswith("https://www.bilibili.com/video/")


def test_local_provider_missing_or_empty_directory_is_unavailable(tmp_path):
    for root in (tmp_path / "missing", tmp_path / "empty"):
        if root.name == "empty":
            root.mkdir()
        provider = search_service.KnowledgeProvider(root)
        data = search_service.SearchService(provider).search("生日")
        assert data["available"] is False
        assert data["results"] == []
        assert "本地知识目录" in data["reason"]


def test_local_provider_skips_table_of_contents(tmp_path):
    (tmp_path / "目录.md").write_text(
        "# 目录\n\n## 目录\n\n- 角色（1）\n- 武器（2）\n- 声骸（3）\n- 敌人（4）\n",
        encoding="utf-8",
    )
    data = search_service.SearchService(search_service.KnowledgeProvider(tmp_path)).search("武器")
    assert data["available"] is True
    assert data["count"] == 0


def test_missing_media_metadata_is_explicit(tmp_path):
    (tmp_path / "纯文本.md").write_text(
        "# 纯文本\n\n### 条目\n\n一段没有图片或视频链接的资料。\n",
        encoding="utf-8",
    )
    result = search_service.SearchService(
        search_service.KnowledgeProvider(tmp_path)
    ).search("资料")["results"][0]
    assert result["media"] == {
        "available": False,
        "reason": "本地知识源未包含图片或视频元数据",
    }


def test_private_hidden_and_escaping_paths_are_not_indexed(tmp_path):
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "公开.md").write_text(
        "# 公开\n\n### 公开条目\n\n这是公开可见的资料，所有人都能检索到。\n",
        encoding="utf-8",
    )
    private = root / "本地私有"
    private.mkdir()
    (private / "秘密.md").write_text(
        "# 私有\n\n### 秘密条目\n\n这是绝密私有资料，只允许本机使用。\n",
        encoding="utf-8",
    )
    hidden_dir = root / ".私密"
    hidden_dir.mkdir()
    (hidden_dir / "隐藏.md").write_text(
        "# 隐藏\n\n### 隐藏条目\n\n这是隐藏目录里的资料，不应被索引。\n",
        encoding="utf-8",
    )
    (root / ".隐藏.md").write_text(
        "# 隐藏文件\n\n### 隐藏文件条目\n\n这是隐藏文件里的资料，不应被索引。\n",
        encoding="utf-8",
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "越界.md").write_text(
        "# 越界\n\n### 越界条目\n\n这是知识根目录之外的越界链接资料。\n",
        encoding="utf-8",
    )
    link = root / "越界链接"
    linked = False
    try:
        link.symlink_to(outside, target_is_directory=True)
        linked = link.is_dir()
    except (OSError, NotImplementedError):
        pass
    if not linked and os.name == "nt":
        # Junctions do not require the symlink privilege on Windows.
        created = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True,
        )
        linked = created.returncode == 0 and link.is_dir()

    provider = search_service.KnowledgeProvider(root)
    service = search_service.SearchService(provider)

    public = service.search("公开可见", limit=10)
    assert public["available"] is True
    assert public["count"] == 1
    assert [row["source_label"] for row in public["results"]] == ["公开"]
    assert provider.describe()["sources"] == ["公开"]

    for query in ("绝密私有", "隐藏目录", "隐藏文件"):
        data = service.search(query, limit=10)
        assert data["available"] is True
        assert data["count"] == 0
        assert data["results"] == []
    if linked:
        assert service.search("越界链接", limit=10)["count"] == 0

    # The exact id the private path would have under the public root must not resolve.
    private_chunks = search_service._parse_file(private / "秘密.md", "本地私有/秘密.md")
    assert private_chunks
    assert service.lookup(private_chunks[0].id) is None
    if linked:
        outside_chunks = search_service._parse_file(outside / "越界.md", "越界链接/越界.md")
        assert outside_chunks
        assert service.lookup(outside_chunks[0].id) is None
