"""Search API tests with a local FastAPI app and fake provider."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import search_panel
import search_service

AUTH_COOKIE = {"admin_session": "ok"}
CSRF_HEADERS = {"Origin": "http://testserver", "X-CSRF-Token": "ok"}


def _row(index: int, **changes) -> dict:
    row = {
        "id": f"kb-{index:016x}",
        "title": f"条目 {index}",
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


SOURCE = {
    "id": "kb-0000000000000001",
    "title": "条目 1",
    "heading_path": "演示来源 > 条目 1",
    "content": "第一条资料正文。",
    "truncated": False,
    "source_label": "演示来源",
    "source_url": "https://example.com/1",
    "fetched_at": 1700000001,
    "updated_at": 1700000001,
    "category": "演示分类",
    "media": {"available": False, "reason": "本地知识源未包含图片或视频元数据"},
    "provenance": {
        "backend": "fake-index",
        "local_source": "演示来源",
        "original_url": "https://example.com/1",
        "fetched_at": 1700000001,
        "updated_at": 1700000001,
        "note": "测试来源",
    },
}


class FakeProvider:
    name = "fake-index"

    def __init__(self, *, reason="", error=None):
        self.reason = reason
        self.error = error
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
        return [_row(1), _row(9), _row(5)]

    def lookup(self, source_id):
        if self.reason:
            raise search_service.SearchUnavailable(self.reason)
        return SOURCE if source_id == SOURCE["id"] else None


def authorized(req: Request) -> None:
    if req.cookies.get("admin_session") != "ok":
        raise HTTPException(401, "请登录")


def mutate(req: Request) -> None:
    authorized(req)
    if (
        req.headers.get("x-csrf-token") != "ok"
        or req.headers.get("origin") != "http://testserver"
    ):
        raise HTTPException(403, "请求来源无效")


@pytest.fixture
def client(monkeypatch):
    service = search_service.SearchService(FakeProvider())
    monkeypatch.setattr(search_service, "SERVICE", service)
    app = FastAPI()
    search_panel.register(app, authorized=authorized, mutate=mutate)
    with TestClient(app) as test_client:
        yield test_client


def _login(client: TestClient) -> dict:
    client.cookies.update(AUTH_COOKIE)
    return dict(CSRF_HEADERS)


def test_routes_require_login(client):
    assert client.get("/api/search?q=生日").status_code == 401
    assert client.get("/api/search/source?id=kb-0000000000000001").status_code == 401
    assert client.post("/api/search", json={"query": "生日"}).status_code == 401


def test_post_requires_csrf_and_get_does_not(client):
    headers = _login(client)
    assert client.get("/api/search?q=生日").status_code == 200
    assert client.post("/api/search", json={"query": "生日"}).status_code == 403
    assert client.post(
        "/api/search",
        json={"query": "生日"},
        headers={"Origin": "http://testserver"},
    ).status_code == 403
    assert client.post("/api/search", json={"query": "生日"}, headers=headers).status_code == 200


def test_get_search_orders_and_caps_results(client):
    _login(client)
    response = client.get("/api/search?q=生日&limit=2")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["available"] is True
    assert data["backend"] == "fake-index"
    assert data["count"] == 2
    assert [row["score"] for row in data["results"]] == [9.0, 5.0]
    result = data["results"][0]
    assert result["title"] == "条目 9"
    assert result["source_url"] == "https://example.com/9"
    assert result["source_path"].startswith("kb://")
    assert result["fetched_at"] == 1700000009
    assert result["updated_at"] == 1700000009
    assert client.get("/api/search?query=生日").json()["query"] == "生日"


def test_post_search_validates_body_and_uses_limit(client):
    headers = _login(client)
    response = client.post(
        "/api/search",
        json={"query": "生日", "limit": 1},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1
    alias = client.post("/api/search", json={"q": "生日"}, headers=headers)
    assert alias.status_code == 200
    assert alias.json()["query"] == "生日"

    assert client.post(
        "/api/search", json={"query": "生日", "extra": 1}, headers=headers
    ).status_code == 400
    assert client.post(
        "/api/search", content=b"{not json", headers={**headers, "Content-Type": "application/json"}
    ).status_code == 400
    assert client.post(
        "/api/search", json=["生日"], headers=headers
    ).status_code == 400
    assert client.post(
        "/api/search", content=b"x" * (17 * 1024), headers={**headers, "Content-Type": "application/json"}
    ).status_code == 400


def test_search_validation_errors_are_chinese(client):
    _login(client)
    empty = client.get("/api/search?q=")
    assert empty.status_code == 400
    assert empty.json()["detail"] == "查询不能为空"

    too_long = client.get("/api/search", params={"q": "长" * 201})
    assert too_long.status_code == 400
    assert "查询过长" in too_long.json()["detail"]

    bad_limit = client.get("/api/search?q=x&limit=0")
    assert bad_limit.status_code == 400
    assert "1 到 20" in bad_limit.json()["detail"]

    bad_number = client.get("/api/search?q=x&limit=abc")
    assert bad_number.status_code == 400
    assert bad_number.json()["detail"] == "结果数量须为整数"


def test_unavailable_search_returns_degraded_json(client, monkeypatch):
    service = search_service.SearchService(FakeProvider(reason="本地知识目录不存在"))
    monkeypatch.setattr(search_service, "SERVICE", service)
    _login(client)
    response = client.get("/api/search?q=生日")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["degraded"] is True
    assert "本地知识目录不存在" in data["reason"]
    assert data["count"] == 0
    assert data["results"] == []


def test_provider_crash_returns_degraded_json_without_internals(client, monkeypatch):
    service = search_service.SearchService(
        FakeProvider(error=RuntimeError("C:/private/secret-index.sqlite3"))
    )
    monkeypatch.setattr(search_service, "SERVICE", service)
    _login(client)
    response = client.get("/api/search?q=生日")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["reason"] == "搜索服务暂时不可用"
    body = json.dumps(data, ensure_ascii=False)
    assert "private" not in body
    assert "secret" not in body


def test_source_lookup_and_errors(client):
    _login(client)
    response = client.get("/api/search/source?id=kb-0000000000000001")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["available"] is True
    assert data["source"]["title"] == "条目 1"
    assert data["source"]["provenance"]["local_source"] == "演示来源"
    assert data["source"]["provenance"]["original_url"] == "https://example.com/1"
    assert data["source"]["source_path"] == "kb://kb-0000000000000001"
    assert client.get(
        "/api/search/source?source_id=kb-0000000000000001"
    ).json()["source"]["id"] == "kb-0000000000000001"

    missing = client.get("/api/search/source?id=kb-00000000000000ff")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "来源不存在"

    for bad_id in ("", "../etc/passwd", "kb://x", "kb-1;rm"):
        invalid = client.get("/api/search/source", params={"id": bad_id})
        assert invalid.status_code == 400
        assert invalid.json()["detail"] == "来源 id 无效"


def test_source_unavailable_returns_503(client, monkeypatch):
    service = search_service.SearchService(FakeProvider(reason="本地知识目录不存在"))
    monkeypatch.setattr(search_service, "SERVICE", service)
    _login(client)
    response = client.get("/api/search/source?id=kb-0000000000000001")
    assert response.status_code == 503
    assert "本地知识目录不存在" in response.json()["detail"]
