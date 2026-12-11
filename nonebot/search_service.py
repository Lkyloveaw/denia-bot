"""Read-only, source-cited search over the local knowledge base.

Backend: the checked-in Markdown files under ``knowledge/``.  The module never
calls the network, never writes to the source, and never invents a result: when
the directory is missing or unreadable the response is ``available: false``
with a reason.

Only public knowledge is indexed: names starting with ``.`` and the gitignored
``knowledge/本地私有/`` directory are skipped, and symlinks/Windows junctions
are never followed (so a link cannot pull in a private or outside-root file).
Nothing outside the root is ever read or listed as a source.

Every result carries a safe source id (not a filesystem path), the original URL
when the source records one, the local file's update time, and a score.  Image
and video provenance is returned only when the Markdown source actually has
such metadata; otherwise the media field is explicitly unavailable.

The provider is injectable so panel/API tests can use a fake index without
touching the real knowledge files.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import stat
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KNOWLEDGE_DIR = ROOT / "knowledge"
BACKEND = "local-knowledge"

MAX_QUERY_CHARS = 200
MAX_RESULTS = 20
DEFAULT_RESULTS = 10
SNIPPET_CHARS = 220
DETAIL_CHARS = 6000
CHUNK_CHARS = 1400
CHUNK_OVERLAP = 120
MIN_CHUNK_CHARS = 12
MAX_TERMS = 48

SOURCE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})")
_SOURCE_RE = re.compile(r"^[ \t]*>[ \t]*\*\*来源\*\*[ \t]*[:：][ \t]*(.+?)[ \t]*$")
_CATEGORY_RE = re.compile(r"^[ \t]*>[ \t]*\*\*分类\*\*[ \t]*[:：][ \t]*(.+?)[ \t]*$")
_MD_LINK_RE = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)")
_BARE_URL_RE = re.compile(r"https?://[^\s)<>\"']+")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*(https?://[^)\s]+)\s*\)")
_TAG_RE = re.compile(r"</?[A-Za-z][^<>\n]{0,120}>")
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_WORD = re.compile(r"[a-z0-9][a-z0-9_.+-]{1,30}")
_VIDEO_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
    "v.qq.com",
    "douyin.com",
    "ixigua.com",
)
_TOC_TITLES = {"目录", "目錄", "contents"}
# Gitignored local-only knowledge. Never indexed, never listed as a source.
PRIVATE_DIR_NAMES = frozenset({"本地私有"})
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_link(path: Path) -> bool:
    """Symlinks, Windows junctions/mount points, and other reparse points."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    try:
        attributes = os.stat(path, follow_symlinks=False).st_file_attributes
    except (AttributeError, OSError):
        return False
    return bool(attributes & _REPARSE_POINT)


class SearchValidationError(ValueError):
    """The caller supplied a query/limit/id that is not acceptable."""


class SearchUnavailable(RuntimeError):
    """The configured read-only source cannot currently be searched."""


# ---------------------------------------------------------------------------
# validation / sanitising
# ---------------------------------------------------------------------------


def _strip_controls(value: str) -> str:
    out: list[str] = []
    for char in value:
        if char in "\n\r\t":
            out.append(" ")
        elif unicodedata.category(char).startswith("C"):
            continue
        else:
            out.append(char)
    return "".join(out)


def _clean(value: Any, limit: int) -> str:
    """Turn any value into bounded single-line plain text (no HTML)."""
    if not isinstance(value, str):
        return ""
    text = _strip_controls(unicodedata.normalize("NFC", value))
    text = " ".join(text.split())
    return text[:limit]


def _clean_detail(value: str, limit: int = DETAIL_CHARS) -> tuple[str, bool]:
    """Bounded multi-line plain text for the provenance detail view."""
    text = _strip_controls_keeping_newlines(unicodedata.normalize("NFC", value))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit], len(text) > limit


def _strip_controls_keeping_newlines(value: str) -> str:
    out: list[str] = []
    for char in value:
        if char == "\n":
            out.append("\n")
        elif char in "\r\t":
            out.append(" ")
        elif unicodedata.category(char).startswith("C"):
            continue
        else:
            out.append(char)
    return "".join(out)


def validate_query(value: Any) -> str:
    if not isinstance(value, str):
        raise SearchValidationError("查询必须为字符串")
    text = _clean(value, MAX_QUERY_CHARS + 1)
    if not text:
        raise SearchValidationError("查询不能为空")
    if len(text) > MAX_QUERY_CHARS:
        raise SearchValidationError(f"查询过长（最多 {MAX_QUERY_CHARS} 字）")
    return text


def validate_limit(value: Any = DEFAULT_RESULTS) -> int:
    if isinstance(value, bool):
        raise SearchValidationError("结果数量须为整数")
    if isinstance(value, float) and not value.is_integer():
        raise SearchValidationError("结果数量须为整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise SearchValidationError("结果数量须为整数") from None
    if number < 1 or number > MAX_RESULTS:
        raise SearchValidationError(f"结果数量须在 1 到 {MAX_RESULTS} 之间")
    return number


def validate_source_id(value: Any) -> str:
    if not isinstance(value, str):
        raise SearchValidationError("来源 id 无效")
    source_id = value.strip()
    if not source_id or not SOURCE_ID_RE.fullmatch(source_id):
        raise SearchValidationError("来源 id 无效")
    return source_id


def query_terms(query: str) -> list[str]:
    """Small, deterministic term set: CJK bigrams + latin words."""
    folded = query.casefold()
    terms: list[str] = []
    for run in _CJK.findall(folded):
        if len(run) <= 2:
            terms.append(run)
        else:
            terms.extend(run[index : index + 2] for index in range(len(run) - 1))
    terms.extend(_WORD.findall(folded))
    seen: set[str] = set()
    ordered: list[str] = []
    for term in terms:
        if term and term not in seen:
            seen.add(term)
            ordered.append(term)
        if len(ordered) >= MAX_TERMS:
            break
    return ordered


def _safe_url(value: Any) -> str | None:
    """Only absolute http(s) URLs without embedded credentials."""
    if not isinstance(value, str):
        return None
    raw = value.strip().rstrip(".,;:!?，。；：！？、")
    if not raw or len(raw) > 500:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    if parts.username or parts.password:
        return None
    return raw


def _plain(value: Any, limit: int) -> str:
    """Bounded plain text with tag-like markup removed (never HTML-escaped into display)."""
    return _clean(_TAG_RE.sub(" ", value) if isinstance(value, str) else value, limit)


def _timestamp(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return round(number, 3)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _clean_id(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    candidate = value.strip()
    if not candidate or not SOURCE_ID_RE.fullmatch(candidate):
        return ""
    return candidate


# ---------------------------------------------------------------------------
# local markdown provider
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KnowledgeChunk:
    id: str
    title: str
    heading_path: str
    body: str
    search_text: str
    file_stem: str
    source_url: str | None
    category: str
    updated_at: float
    media: dict


def knowledge_dir() -> Path:
    raw = (os.environ.get("KB_SEARCH_DIR") or "").strip()
    if not raw:
        return DEFAULT_KNOWLEDGE_DIR
    try:
        return Path(raw).expanduser().resolve()
    except OSError:
        return DEFAULT_KNOWLEDGE_DIR


def _source_url_from_line(line: str) -> str | None:
    match = _MD_LINK_RE.search(line)
    if match:
        url = _safe_url(match.group(1))
        if url:
            return url
    match = _BARE_URL_RE.search(line)
    if match:
        return _safe_url(match.group(0))
    return None


def _is_listish(body: str) -> bool:
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) < 4:
        return False
    bullets = sum(1 for line in lines if line.startswith(("- ", "* ", "+ ")))
    return bullets >= len(lines) * 0.8


def _split_body(body: str) -> list[str]:
    if len(body) <= CHUNK_CHARS:
        return [body]
    pieces: list[str] = []
    buffer = ""
    for paragraph in re.split(r"\n{2,}", body):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > CHUNK_CHARS:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            step = CHUNK_CHARS - CHUNK_OVERLAP
            for start in range(0, len(paragraph), step):
                piece = paragraph[start : start + CHUNK_CHARS].strip()
                if piece:
                    pieces.append(piece)
            continue
        if buffer and len(buffer) + len(paragraph) + 2 > CHUNK_CHARS:
            pieces.append(buffer)
            buffer = paragraph
        else:
            buffer = f"{buffer}\n\n{paragraph}" if buffer else paragraph
    if buffer:
        pieces.append(buffer)
    if len(pieces) > 1 and len(pieces[-1]) < MIN_CHUNK_CHARS:
        tail = pieces.pop()
        pieces[-1] = f"{pieces[-1]}\n\n{tail}"
    return pieces


def _parse_file(path: Path, source_key: str | None = None) -> list[KnowledgeChunk]:
    text = path.read_text(encoding="utf-8")
    updated_at = path.stat().st_mtime
    file_stem = path.stem
    identity = source_key or path.name
    chunks: list[KnowledgeChunk] = []
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    state = {"title": file_stem, "path": file_stem, "url": None, "category": ""}
    in_fence = False

    def flush() -> None:
        body_raw = "\n".join(buffer).strip()
        buffer.clear()
        if not body_raw:
            return
        source_url = state["url"]
        category = state["category"]
        kept: list[str] = []
        for line in body_raw.splitlines():
            source_match = _SOURCE_RE.match(line)
            category_match = _CATEGORY_RE.match(line)
            if source_match:
                source_url = _source_url_from_line(line) or source_url
                continue
            if category_match:
                category = _clean(category_match.group(1), 60)
                continue
            kept.append(line)
        body = "\n".join(kept).strip()
        if len(body) < MIN_CHUNK_CHARS:
            return
        if state["path"].split(" > ")[-1].casefold() in _TOC_TITLES and _is_listish(body):
            return
        media = _media_for(body, updated_at)
        for ordinal, piece in enumerate(_split_body(body), 1):
            digest = hashlib.sha1(
                f"{identity}\0{state['path']}\0{ordinal}".encode("utf-8")
            ).hexdigest()[:16]
            chunks.append(
                KnowledgeChunk(
                    id=f"kb-{digest}",
                    title=_clean(state["title"], 120) or file_stem,
                    heading_path=state["path"],
                    body=piece,
                    search_text=piece.casefold(),
                    file_stem=file_stem,
                    source_url=source_url,
                    category=category,
                    updated_at=updated_at,
                    media=media,
                )
            )

    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            buffer.append(line)
            continue
        if in_fence:
            buffer.append(line)
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            title = _clean(heading.group(2), 120)
            if not title:
                continue
            if level == 1:
                stack = [(1, title)]
            else:
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
            state = {
                "title": title,
                "path": " > ".join(name for _, name in stack),
                "url": None,
                "category": "",
            }
            continue
        buffer.append(line)
    flush()
    return chunks


class KnowledgeProvider:
    """Search the local ``knowledge/*.md`` directory; never touches the net."""

    name = BACKEND

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root is not None else None
        self._lock = threading.Lock()
        self._chunks: list[KnowledgeChunk] | None = None
        self._by_id: dict[str, KnowledgeChunk] = {}

    @property
    def root(self) -> Path:
        # Resolve the default lazily so env/test overrides apply before the
        # first search without rebuilding the module-level service.
        return self._root if self._root is not None else knowledge_dir()

    def _files(self) -> list[Path]:
        """Public Markdown only: no private dirs, dot entries, or escaping symlinks."""
        try:
            root = self.root.resolve()
        except OSError:
            return []
        if not root.is_dir():
            return []
        files: list[Path] = []
        try:
            for current, dirs, names in os.walk(root, followlinks=False):
                current_path = Path(current)
                dirs[:] = sorted(
                    name
                    for name in dirs
                    if not name.startswith(".")
                    and name not in PRIVATE_DIR_NAMES
                    and not _is_link(current_path / name)
                )
                for name in sorted(names):
                    if name.startswith("."):
                        continue
                    path = current_path / name
                    if path.suffix.casefold() != ".md" or not path.is_file():
                        continue
                    if _is_link(path):
                        continue
                    files.append(path)
        except OSError:
            return []
        files.sort(key=lambda path: path.relative_to(root).as_posix())
        return files

    def describe(self) -> dict:
        files = self._files()
        if not files:
            return {
                "backend": BACKEND,
                "available": False,
                "reason": "本地知识目录不存在或没有 Markdown 文件",
                "sources": [],
            }
        return {
            "backend": BACKEND,
            "available": True,
            "reason": "",
            "sources": [path.stem for path in files],
        }

    def _ensure(self) -> list[KnowledgeChunk]:
        if self._chunks is not None:
            return self._chunks
        with self._lock:
            if self._chunks is not None:
                return self._chunks
            files = self._files()
            if not files:
                raise SearchUnavailable("本地知识目录不存在或没有 Markdown 文件")
            chunks: list[KnowledgeChunk] = []
            parsed = 0
            try:
                root = self.root.resolve()
            except OSError:
                root = None
            for path in files:
                try:
                    source_key = (
                        path.relative_to(root).as_posix() if root is not None else path.name
                    )
                    chunks.extend(_parse_file(path, source_key))
                    parsed += 1
                except (OSError, UnicodeError, ValueError):
                    log.warning("知识文件读取失败：%s", path.name)
                    continue
            if not parsed:
                raise SearchUnavailable("本地知识目录没有可检索的文本")
            self._by_id = {chunk.id: chunk for chunk in chunks}
            self._chunks = chunks
            return chunks

    def search(self, query: str, limit: int) -> list[dict]:
        chunks = self._ensure()
        terms = query_terms(query)
        if not terms:
            return []
        scored: list[tuple[float, KnowledgeChunk, list[str]]] = []
        for chunk in chunks:
            score = 0.0
            title = chunk.title.casefold()
            path = chunk.heading_path.casefold()
            for term in terms:
                count = chunk.search_text.count(term)
                if count:
                    weight = 2.2 if len(term) > 1 else 0.8
                    score += weight * (1.0 + math.log(count))
                if term in title:
                    score += 4.0
                elif term in path:
                    score += 1.2
            if score <= 0:
                continue
            score /= 1.0 + len(chunk.body) / 5000.0
            scored.append((score, chunk, terms))
        scored.sort(key=lambda item: (-item[0], item[1].updated_at, item[1].id))
        unique: list[tuple[float, KnowledgeChunk, list[str]]] = []
        seen: set[tuple[str, str]] = set()
        for item in scored:
            key = (item[1].title, item[1].body)
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
            if len(unique) >= limit:
                break
        return [_search_hit(chunk, score, terms) for score, chunk, terms in unique]

    def lookup(self, source_id: str) -> dict | None:
        self._ensure()
        chunk = self._by_id.get(source_id)
        if chunk is None:
            return None
        content, truncated = _clean_detail(chunk.body)
        updated = round(chunk.updated_at, 3)
        note = "本地 Markdown 知识库；抓取时间取自文件更新时间"
        if not chunk.source_url:
            note += "；来源未记录原始链接"
        return {
            "id": chunk.id,
            "title": chunk.title,
            "heading_path": chunk.heading_path,
            "content": content,
            "truncated": truncated,
            "source_id": chunk.id,
            "source_label": _clean(chunk.file_stem, 80),
            "source_url": chunk.source_url,
            "source_path": f"kb://{chunk.id}",
            "fetched_at": updated,
            "updated_at": updated,
            "category": chunk.category,
            "media": dict(chunk.media),
            "provenance": {
                "backend": BACKEND,
                "local_source": _clean(chunk.file_stem, 80),
                "original_url": chunk.source_url,
                "fetched_at": updated,
                "updated_at": updated,
                "note": note,
            },
        }


def _snippet(body: str, terms: list[str]) -> str:
    text = _clean(body, len(body) + 1)
    if not text:
        return ""
    folded = text.casefold()
    found = [position for position in (folded.find(term) for term in terms) if position >= 0]
    start = max(0, min(found) - SNIPPET_CHARS // 4) if found else 0
    end = min(len(text), start + SNIPPET_CHARS)
    piece = text[start:end]
    if start > 0:
        piece = "…" + piece
    if end < len(text):
        piece = piece + "…"
    return piece[: SNIPPET_CHARS + 2]


def _is_video(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").casefold()
    except ValueError:
        return False
    return any(host == candidate or host.endswith("." + candidate) for candidate in _VIDEO_HOSTS)


def _media_for(body: str, updated_at: float) -> dict:
    for match in _IMAGE_RE.finditer(body):
        url = _safe_url(match.group(1))
        if url:
            return {
                "available": True,
                "kind": "image",
                "url": url,
                "fetched_at": round(updated_at, 3),
                "updated_at": round(updated_at, 3),
            }
    for match in _BARE_URL_RE.finditer(body):
        url = _safe_url(match.group(0))
        if url and _is_video(url):
            return {
                "available": True,
                "kind": "video",
                "url": url,
                "fetched_at": round(updated_at, 3),
                "updated_at": round(updated_at, 3),
            }
    return {"available": False, "reason": "本地知识源未包含图片或视频元数据"}


def _public_media(value: Any) -> dict:
    if not isinstance(value, dict):
        return {"available": False, "reason": "来源未提供图片或视频元数据"}
    if value.get("available") is not True:
        return {
            "available": False,
            "reason": _clean(value.get("reason"), 120) or "来源未提供图片或视频元数据",
        }
    kind = value.get("kind")
    url = _safe_url(value.get("url"))
    if kind not in {"image", "video"} or not url:
        return {"available": False, "reason": "来源图片或视频元数据无效"}
    return {
        "available": True,
        "kind": kind,
        "url": url,
        "fetched_at": _timestamp(value.get("fetched_at")),
        "updated_at": _timestamp(value.get("updated_at")),
    }


def _search_hit(chunk: KnowledgeChunk, score: float, terms: list[str]) -> dict:
    updated = round(chunk.updated_at, 3)
    return {
        "id": chunk.id,
        "title": chunk.title,
        "heading_path": chunk.heading_path,
        "snippet": _snippet(chunk.body, terms),
        "score": round(score, 4),
        "source_id": chunk.id,
        "source_label": chunk.file_stem,
        "source_url": chunk.source_url,
        "source_path": f"kb://{chunk.id}",
        "fetched_at": updated,
        "updated_at": updated,
        "category": chunk.category,
        "media": dict(chunk.media),
        "provenance_href": f"/api/search/source?id={chunk.id}",
    }


# ---------------------------------------------------------------------------
# service facade
# ---------------------------------------------------------------------------


class SearchProvider(Protocol):
    name: str

    def describe(self) -> dict: ...

    def search(self, query: str, limit: int) -> list[dict]: ...

    def lookup(self, source_id: str) -> dict | None: ...


def _public_result(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    source_id = _clean_id(value.get("id") or value.get("source_id"))
    if not source_id:
        return None
    return {
        "id": source_id,
        "title": _plain(value.get("title"), 120) or "未命名来源",
        "heading_path": _plain(value.get("heading_path"), 300),
        "snippet": _plain(value.get("snippet"), SNIPPET_CHARS),
        "score": round(_number(value.get("score")) or 0.0, 4),
        "source_id": source_id,
        "source_label": _plain(value.get("source_label"), 80) or "本地知识库",
        "source_url": _safe_url(value.get("source_url")),
        # Never trust a provider-supplied filesystem path: expose a safe id link.
        "source_path": f"kb://{source_id}",
        "fetched_at": _timestamp(value.get("fetched_at")),
        "updated_at": _timestamp(value.get("updated_at")),
        "category": _plain(value.get("category"), 60),
        "media": _public_media(value.get("media")),
        "provenance_href": f"/api/search/source?id={source_id}",
    }


def _public_source(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    source_id = _clean_id(value.get("id") or value.get("source_id"))
    if not source_id:
        return None
    provenance = value.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    content_raw = value.get("content")
    content, truncated = _clean_detail(
        _TAG_RE.sub(" ", content_raw) if isinstance(content_raw, str) else ""
    )
    updated = _timestamp(value.get("updated_at"))
    return {
        "id": source_id,
        "title": _plain(value.get("title"), 120) or "未命名来源",
        "heading_path": _plain(value.get("heading_path"), 300),
        "content": content,
        "truncated": bool(value.get("truncated")) or truncated,
        "source_id": source_id,
        "source_label": _plain(value.get("source_label"), 80) or "本地知识库",
        "source_url": _safe_url(value.get("source_url")),
        "source_path": f"kb://{source_id}",
        "fetched_at": _timestamp(value.get("fetched_at")),
        "updated_at": updated,
        "category": _clean(value.get("category"), 60),
        "media": _public_media(value.get("media")),
        "provenance": {
            "backend": _clean(provenance.get("backend"), 40) or BACKEND,
            "local_source": _clean(provenance.get("local_source"), 80)
            or _clean(value.get("source_label"), 80),
            "original_url": _safe_url(provenance.get("original_url"))
            or _safe_url(value.get("source_url")),
            "fetched_at": _timestamp(provenance.get("fetched_at"))
            if provenance.get("fetched_at") is not None
            else _timestamp(value.get("fetched_at")),
            "updated_at": _timestamp(provenance.get("updated_at"))
            if provenance.get("updated_at") is not None
            else updated,
            "note": _clean(provenance.get("note"), 240),
        },
    }


def _unavailable(query: str, reason: str, info: dict, started: float) -> dict:
    return {
        "available": False,
        "degraded": True,
        "reason": _clean(reason, 160) or "搜索源暂时不可用",
        "query": query,
        "backend": info.get("backend", BACKEND),
        "source_count": info.get("source_count", 0),
        "count": 0,
        "results": [],
        "took_ms": round((time.monotonic() - started) * 1000, 1),
        "generated_at": round(time.time(), 3),
    }


class SearchService:
    def __init__(self, provider: SearchProvider | None = None) -> None:
        self.provider = provider if provider is not None else KnowledgeProvider()

    def _describe(self) -> dict:
        try:
            info = self.provider.describe()
        except Exception:  # noqa: BLE001 - availability must never crash the API
            info = {}
        if not isinstance(info, dict):
            info = {}
        sources = info.get("sources")
        return {
            "backend": _clean(info.get("backend"), 40)
            or _clean(getattr(self.provider, "name", BACKEND), 40)
            or BACKEND,
            "available": bool(info.get("available")),
            "reason": _clean(info.get("reason"), 160),
            "source_count": len(sources) if isinstance(sources, list) else 0,
        }

    def search(self, query: Any, limit: Any = DEFAULT_RESULTS) -> dict:
        query = validate_query(query)
        limit = validate_limit(limit)
        started = time.monotonic()
        info = self._describe()
        try:
            raw = self.provider.search(query, limit)
        except SearchUnavailable as exc:
            return _unavailable(query, str(exc) or "搜索源暂时不可用", info, started)
        except Exception:  # noqa: BLE001 - degrade instead of fabricating
            log.exception("搜索服务异常")
            return _unavailable(query, "搜索服务暂时不可用", info, started)
        results: list[dict] = []
        for item in raw if isinstance(raw, list) else []:
            public = _public_result(item)
            if public is not None:
                results.append(public)
        results.sort(key=lambda row: (-row["score"], row["id"]))
        results = results[:limit]
        warnings: list[str] = []
        if results and not any(row["source_url"] for row in results):
            warnings.append("结果来自本地知识库，未记录原始链接")
        if results and all(not row["media"]["available"] for row in results):
            warnings.append("本地知识源未包含图片或视频溯源信息")
        return {
            "available": True,
            "degraded": bool(warnings),
            "warnings": warnings,
            "query": query,
            "backend": info["backend"],
            "source_count": info["source_count"],
            "count": len(results),
            "results": results,
            "took_ms": round((time.monotonic() - started) * 1000, 1),
            "generated_at": round(time.time(), 3),
        }

    def lookup(self, source_id: Any) -> dict | None:
        source_id = validate_source_id(source_id)
        try:
            raw = self.provider.lookup(source_id)
        except SearchUnavailable as exc:
            raise SearchUnavailable(str(exc) or "搜索来源暂时不可用") from exc
        except Exception as exc:  # noqa: BLE001 - never leak internals
            log.exception("来源查询异常")
            raise SearchUnavailable("来源信息暂时不可用") from exc
        return _public_source(raw)


SERVICE = SearchService()


def get_service() -> SearchService:
    """Resolve the module-level service per call so tests can replace it."""
    return SERVICE
