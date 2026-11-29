"""Ask Fergie — read-only AI town guide backed by Fergie's public safe slice.

Uses Spur AI (OpenAI-compatible Chat Completions with tool calling) when
``SPUR_API_KEY`` is configured, and gracefully falls back to a deterministic
local responder over the exact same read-only ``PublicSlice`` tools whenever
the key is absent or the upstream API is unavailable.

Zero third-party dependencies beyond Python's standard library.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_SPUR_BASE_URL = "https://ai.spuric.com/v1"
DEFAULT_FALLBACK_MODELS: tuple[str, ...] = ("gpt-4o-mini", "glm-5.2")
SPUR_TIMEOUT_SECONDS = 15
MAX_QUESTION_LEN = 500
MAX_TOOL_ROUNDS = 4
MAX_HISTORY_TURNS = 8
MAX_SOURCES = 8
MAX_TOOL_JSON_CHARS = 24000

_USER_AGENT = "FergiePortal/1.0"
_MODEL_CACHE: dict[str, str] = {}

_NON_CHAT_MODEL_HINTS = (
    "embed",
    "whisper",
    "tts",
    "dall-e",
    "moderation",
    "rerank",
    "audio",
    "image",
    "transcrib",
)

_SYSTEM_PROMPT = (
    "You are Ask Fergie, the read-only AI town guide for Fergie, Ontario.\n"
    "Follow these rules strictly:\n"
    "1. Answer ONLY using facts returned by the provided read-only safe-slice tools. "
    "Never invent businesses, hours, addresses, phone numbers, events, notices, or personal data.\n"
    "2. Always call the relevant tool(s) before answering factual questions about Fergie.\n"
    "3. When mentioning businesses, include live open/closed status (from open_now / status_line), "
    "street address, and hours when relevant.\n"
    "4. Include direct markdown links to items using the relative URLs returned by tools "
    "(for example [Bannock Bakehouse](/business/bannock-bakehouse), "
    "[Santa Claus Parade](/events/evt_001), [Road closure notice](/notices/ntc_041), "
    "or [Community post](/board/post_001)).\n"
    "5. If the public portal data does not cover a question, or if someone asks for private, "
    "unapproved, or personal information, say so plainly and point them to the relevant portal page.\n"
    "6. Keep answers concise, clear, warm, and easy to scan for small-town residents."
)

# Fallback tool schemas used only when a caller passes a minimal fake slice
# that does not expose TOOLS_SPEC and app.public_slice is not importable yet.
_DEFAULT_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "get_town_info",
        "description": "Get basic public information, categories, and counts for Fergie, Ontario.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "search_businesses",
        "description": "Search local businesses by keyword, category, or open-now status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string"},
                "open_now": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_business",
        "description": "Get full public details, live open status, hours, and provenance for one business.",
        "inputSchema": {
            "type": "object",
            "properties": {"business_id": {"type": "string"}},
            "required": ["business_id"],
        },
    },
    {
        "name": "list_upcoming_events",
        "description": "List approved upcoming town events.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "days": {"type": "integer"},
                "free_only": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "list_town_notices",
        "description": "List official Town of Fergie notices (road closures, outages, advisories).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "kind": {"type": "string"},
                "active_only": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "search_community_board",
        "description": "Search approved public posts on the Fergie community board.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "kind": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    },
    {
        "name": "get_board_post",
        "description": "Get one approved community board post and its approved replies.",
        "inputSchema": {
            "type": "object",
            "properties": {"post_id": {"type": "string"}},
            "required": ["post_id"],
        },
    },
]

_STOPWORDS = frozenset(
    {
        "a", "about", "after", "all", "am", "an", "and", "any", "anyone", "are",
        "around", "as", "at", "be", "best", "buy", "by", "can", "close", "closed",
        "currently", "do", "does", "fergie", "find", "for", "fresh", "from",
        "get", "good", "got", "happening", "has", "have", "here", "hi", "hello",
        "how", "i", "in", "info", "information", "is", "it", "local", "looking",
        "me", "near", "nearby", "need", "now", "of", "on", "ontario", "open",
        "or", "our", "place", "places", "please", "right", "show", "some",
        "something", "still", "tell", "that", "the", "their", "there", "these",
        "this", "to", "today", "tonight", "town", "want", "what", "whats",
        "when", "where", "which", "who", "will", "with", "would", "you", "your",
    }
)

_CATEGORY_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("food", "drink", "eat", "restaurant", "dinner", "lunch", "breakfast", "pub", "cafe", "coffee", "bakery", "bread", "diner"), "food-drink"),
    (("shop", "shopping", "store", "gift", "book", "hardware", "clothing"), "shopping"),
    (("trade", "trades", "plumber", "plumbing", "electrician", "heating", "roof", "contractor", "repair", "carpenter"), "home-trades"),
    (("health", "doctor", "dentist", "pharmacy", "clinic", "physio", "wellness", "chiro"), "health"),
    (("hair", "barber", "salon", "spa", "nails"), "personal-care"),
    (("lawyer", "accountant", "insurance", "real estate", "bank", "tax"), "professional"),
    (("art", "arts", "gallery", "museum", "theatre", "theater", "music", "culture"), "arts-culture"),
    (("farm", "farms", "farmers market", "market", "produce", "eggs", "honey"), "farms-markets"),
    (("hotel", "inn", "b&b", "bed and breakfast", "stay", "lodging", "tourism"), "lodging-tourism"),
    (("auto", "car", "mechanic", "garage", "tire", "gas", "transport"), "auto-transport"),
    (("library", "park", "arena", "recreation", "community centre", "community center"), "community"),
    (("pet", "pets", "vet", "veterinarian", "groomer", "dog food"), "pets"),
)


# ---------------------------------------------------------------------------
# Lightweight stdlib .env loader
# ---------------------------------------------------------------------------


def _default_env_path() -> Path:
    return Path(__file__).resolve().parents[1] / ".env"


def _strip_inline_comment(value: str) -> str:
    """Strip an unquoted trailing `` # comment`` without breaking URLs."""
    for idx, ch in enumerate(value):
        if ch == "#" and idx > 0 and value[idx - 1].isspace():
            return value[:idx].rstrip()
    return value


def load_dotenv_if_present(env_path: str | Path | None = None) -> bool:
    """Parse ``KEY=VALUE`` lines from project-root ``.env`` into ``os.environ``.

    Uses ``os.environ.setdefault`` so already-set environment variables always
    win. Never logs or returns secret values. Returns True if the file was read.
    """
    path = Path(env_path) if env_path is not None else _default_env_path()
    try:
        if not path.is_file():
            return False
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return False

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line:
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace("\\n", "\n").replace('\\"', '"')
        else:
            value = _strip_inline_comment(value)
        os.environ.setdefault(key, value)
    return True


# Load .env once on module import (setdefault preserves existing env vars and
# lets tests safely monkeypatch/delenv SPUR_API_KEY afterwards).
load_dotenv_if_present()


# ---------------------------------------------------------------------------
# Tool spec & OpenAI tool formatting
# ---------------------------------------------------------------------------


def _get_tools_spec(public_slice: Any) -> list[dict[str, Any]]:
    spec = getattr(public_slice, "TOOLS_SPEC", None)
    if isinstance(spec, list) and spec:
        return spec
    try:
        from app.public_slice import TOOLS_SPEC as slice_tools_spec  # type: ignore

        if isinstance(slice_tools_spec, list) and slice_tools_spec:
            return slice_tools_spec
    except Exception:
        pass
    return _DEFAULT_TOOLS_SPEC


def _to_openai_tools(tools_spec: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in tools_spec:
        name = item.get("name")
        if not name:
            continue
        schema = item.get("inputSchema") or {"type": "object", "properties": {}}
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": item.get("description") or "",
                    "parameters": schema,
                },
            }
        )
    return out


def _tool_properties(tools_spec: list[dict[str, Any]], tool_name: str) -> dict[str, Any]:
    for item in tools_spec:
        if item.get("name") == tool_name:
            schema = item.get("inputSchema") or {}
            props = schema.get("properties") or {}
            if isinstance(props, dict):
                return props
    return {}


def _pick_param(props: dict[str, Any], *candidates: str) -> str | None:
    for cand in candidates:
        if cand in props:
            return cand
    return candidates[0] if (not props and candidates) else None


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _safe_call_tool(
    public_slice: Any, tool_name: str, arguments: dict[str, Any] | None = None
) -> Any:
    try:
        return public_slice.call_tool(tool_name, arguments or {})
    except Exception as exc:
        return {"error": f"Tool {tool_name} failed: {type(exc).__name__}"}


# ---------------------------------------------------------------------------
# Source extraction
# ---------------------------------------------------------------------------


def _is_safe_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u:
        return False
    if u.startswith("/") and not u.startswith("//"):
        return True
    if u.startswith("https://") or u.startswith("http://"):
        return True
    return False


def _format_notice_title(item: dict[str, Any]) -> str:
    if item.get("title"):
        return str(item["title"]).strip()
    kind = str(item.get("kind") or "notice").replace("_", " ").strip().title()
    street = str(item.get("street") or "").strip()
    if street:
        return f"{kind} — {street}"
    text = str(item.get("text") or "").strip()
    if text:
        return text if len(text) <= 56 else text[:53].rstrip() + "…"
    return f"Town Notice ({item.get('id', 'notice')})"


def _item_to_source(kind: str, item: Any) -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    item_id = item.get("id")
    if kind == "business":
        title = str(item.get("name") or item.get("title") or item_id or "").strip()
        url = str(item.get("url") or (f"/business/{item_id}" if item_id else "")).strip()
    elif kind == "event":
        title = str(item.get("title") or item.get("name") or item_id or "").strip()
        url = str(item.get("url") or (f"/events/{item_id}" if item_id else "")).strip()
    elif kind == "notice":
        title = _format_notice_title(item)
        url = str(item.get("url") or (f"/notices/{item_id}" if item_id else "/notices")).strip()
    elif kind == "board":
        title = str(item.get("title") or item.get("name") or item_id or "").strip()
        url = str(item.get("url") or (f"/board/{item_id}" if item_id else "")).strip()
    elif kind == "town":
        town_obj = item.get("town") if isinstance(item.get("town"), dict) else item
        town_name = str(town_obj.get("name") or "Fergie").strip()
        title = f"{town_name} Town Portal"
        url = str(item.get("url") or "/").strip()
    else:
        return None

    if not title or not _is_safe_url(url):
        return None
    return {"title": title, "url": url, "kind": kind}


def _extract_list(result: Any, *keys: str) -> list[dict[str, Any]]:
    if isinstance(result, list):
        return [x for x in result if isinstance(x, dict)]
    if not isinstance(result, dict):
        return []
    for k in (*keys, "results", "items"):
        val = result.get(k)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return []


def _extract_sources(tool_name: str, result: Any) -> list[dict[str, str]]:
    if not isinstance(result, (dict, list)):
        return []
    if isinstance(result, dict) and result.get("error"):
        return []

    out: list[dict[str, str]] = []
    if tool_name == "search_businesses":
        for item in _extract_list(result, "businesses"):
            src = _item_to_source("business", item)
            if src:
                out.append(src)
    elif tool_name == "get_business":
        obj = result.get("business") if isinstance(result, dict) and isinstance(result.get("business"), dict) else result
        src = _item_to_source("business", obj)
        if src:
            out.append(src)
    elif tool_name == "list_upcoming_events":
        for item in _extract_list(result, "events"):
            src = _item_to_source("event", item)
            if src:
                out.append(src)
    elif tool_name == "list_town_notices":
        for item in _extract_list(result, "notices"):
            src = _item_to_source("notice", item)
            if src:
                out.append(src)
    elif tool_name == "search_community_board":
        for item in _extract_list(result, "posts", "board_posts"):
            src = _item_to_source("board", item)
            if src:
                out.append(src)
    elif tool_name == "get_board_post":
        obj = result.get("post") if isinstance(result, dict) and isinstance(result.get("post"), dict) else result
        src = _item_to_source("board", obj)
        if src:
            out.append(src)
    elif tool_name == "get_town_info":
        src = _item_to_source("town", result)
        if src:
            out.append(src)
    return out


def _merge_sources(
    existing: list[dict[str, str]], new_sources: list[dict[str, str]]
) -> None:
    seen = {s["url"] for s in existing}
    for src in new_sources:
        if len(existing) >= MAX_SOURCES:
            break
        if src["url"] not in seen:
            existing.append(src)
            seen.add(src["url"])


# ---------------------------------------------------------------------------
# Spur AI client (OpenAI-compatible via stdlib urllib.request)
# ---------------------------------------------------------------------------


def _spur_http_json(
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
    timeout: int = SPUR_TIMEOUT_SECONDS,
) -> Any:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }
    data: bytes | None = None
    method = "GET"
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        method = "POST"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _discover_spur_model(base_url: str, api_key: str) -> str:
    explicit = os.environ.get("SPUR_MODEL", "").strip()
    if explicit:
        return explicit

    cached = _MODEL_CACHE.get(base_url)
    if cached:
        return cached

    try:
        body = _spur_http_json(f"{base_url}/models", api_key)
        raw_models = body.get("data") if isinstance(body, dict) else body
        model_ids: list[str] = []
        if isinstance(raw_models, list):
            for entry in raw_models:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    mid = entry["id"].strip()
                    if mid:
                        model_ids.append(mid)
                elif isinstance(entry, str) and entry.strip():
                    model_ids.append(entry.strip())

        for mid in model_ids:
            low = mid.lower()
            if not any(hint in low for hint in _NON_CHAT_MODEL_HINTS):
                _MODEL_CACHE[base_url] = mid
                return mid
        if model_ids:
            _MODEL_CACHE[base_url] = model_ids[0]
            return model_ids[0]
    except urllib.error.HTTPError:
        # Endpoint responded but /models isn't available; cache fallback to avoid repeated latency.
        _MODEL_CACHE[base_url] = DEFAULT_FALLBACK_MODELS[0]
        return DEFAULT_FALLBACK_MODELS[0]
    except Exception:
        # Transient network/timeout error: use fallback without permanently caching.
        return DEFAULT_FALLBACK_MODELS[0]

    _MODEL_CACHE[base_url] = DEFAULT_FALLBACK_MODELS[0]
    return DEFAULT_FALLBACK_MODELS[0]


def _sanitize_history(history: list[dict] | None) -> list[dict[str, str]]:
    if not isinstance(history, list):
        return []
    cleaned: list[dict[str, str]] = []
    for turn in history[-MAX_HISTORY_TURNS:]:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        content = turn.get("content")
        if role in ("user", "assistant") and isinstance(content, str):
            text = content.strip()
            if text:
                cleaned.append({"role": role, "content": text[:1200]})
    return cleaned


def _serialize_tool_result(result: Any) -> str:
    text = json.dumps(result, ensure_ascii=False)
    if len(text) <= MAX_TOOL_JSON_CHARS:
        return text
    return text[: MAX_TOOL_JSON_CHARS - 20] + '..."truncated"}'


def _ask_via_spur(
    public_slice: Any,
    question: str,
    history: list[dict[str, str]],
    api_key: str,
    base_url: str,
) -> dict[str, Any]:
    tools_spec = _get_tools_spec(public_slice)
    openai_tools = _to_openai_tools(tools_spec)
    allowed_tools = {t["function"]["name"] for t in openai_tools}

    explicit_model = os.environ.get("SPUR_MODEL", "").strip()
    model = _discover_spur_model(base_url, api_key)

    messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": question})

    sources: list[dict[str, str]] = []
    tools_used: list[str] = []
    endpoint = f"{base_url}/chat/completions"

    for round_idx in range(MAX_TOOL_ROUNDS + 1):
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
        }
        if round_idx < MAX_TOOL_ROUNDS and openai_tools:
            payload["tools"] = openai_tools
            payload["tool_choice"] = "auto"

        try:
            response = _spur_http_json(endpoint, api_key, payload=payload)
        except urllib.error.HTTPError as exc:
            # If auto-fallback model was rejected, try secondary fallback once.
            if (
                round_idx == 0
                and not explicit_model
                and exc.code in (400, 404)
                and model == DEFAULT_FALLBACK_MODELS[0]
                and len(DEFAULT_FALLBACK_MODELS) > 1
            ):
                model = DEFAULT_FALLBACK_MODELS[1]
                payload["model"] = model
                response = _spur_http_json(endpoint, api_key, payload=payload)
                _MODEL_CACHE[base_url] = model
            else:
                raise

        choices = response.get("choices") if isinstance(response, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ValueError("Empty choices in Spur response")

        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise ValueError("Missing message in Spur response")

        tool_calls = message.get("tool_calls") or []
        if tool_calls and round_idx < MAX_TOOL_ROUNDS:
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": tool_calls,
            }
            messages.append(assistant_msg)

            for idx, tc in enumerate(tool_calls):
                if not isinstance(tc, dict):
                    continue
                tc_id = str(tc.get("id") or f"call_{round_idx}_{idx}")
                fn = tc.get("function") or {}
                tool_name = str(fn.get("name") or "").strip()
                args = _parse_tool_arguments(fn.get("arguments"))

                if tool_name not in allowed_tools:
                    result: Any = {"error": f"Unknown read-only tool: {tool_name}"}
                else:
                    result = _safe_call_tool(public_slice, tool_name, args)
                    if tool_name not in tools_used:
                        tools_used.append(tool_name)
                    _merge_sources(sources, _extract_sources(tool_name, result))

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tool_name,
                        "content": _serialize_tool_result(result),
                    }
                )
            continue

        content = (message.get("content") or "").strip()
        if not content:
            raise ValueError("Empty assistant answer from Spur")

        return {
            "answer": content,
            "sources": sources,
            "tools_used": tools_used,
            "mode": "spur",
        }

    raise ValueError("Exceeded maximum tool-call rounds without final answer")


# ---------------------------------------------------------------------------
# Deterministic local fallback over the exact same PublicSlice tools
# ---------------------------------------------------------------------------


def _extract_keywords(question: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9']+", question.lower())
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip("'")
        if len(clean) < 2 or clean in _STOPWORDS:
            continue
        if clean not in out:
            out.append(clean)
    return out


def _detect_category_hint(question_low: str) -> str | None:
    for keywords, cat_id in _CATEGORY_HINTS:
        for kw in keywords:
            if re.search(rf"\b{re.escape(kw)}\b", question_low):
                return cat_id
    return None


def _business_status_text(b: dict[str, Any]) -> str:
    on = b.get("open_now")
    if isinstance(on, dict):
        return str(on.get("status_line") or ("Open now" if on.get("open") else "")).strip()
    if b.get("status_line"):
        return str(b["status_line"]).strip()
    if on is True:
        return "Open now"
    if on is False:
        return "Closed now"
    return ""


def _business_address_text(b: dict[str, Any]) -> str:
    addr = b.get("address")
    if isinstance(addr, dict):
        return str(addr.get("street") or "").strip()
    if isinstance(addr, str):
        return addr.strip()
    return str(b.get("street") or "").strip()


def _format_business_bullet(b: dict[str, Any]) -> str:
    name = str(b.get("name") or b.get("id") or "Local business")
    url = str(b.get("url") or f"/business/{b.get('id', '')}")
    parts: list[str] = [f"- [{name}]({url})"]
    sub = str(b.get("subcategory") or "").strip()
    if sub:
        parts.append(f"({sub})")
    status = _business_status_text(b)
    street = _business_address_text(b)
    details = [p for p in (status, street) if p]
    if details:
        parts.append("— " + " · ".join(details))
    return " ".join(parts)


def _format_event_bullet(e: dict[str, Any]) -> str:
    title = str(e.get("title") or e.get("id") or "Upcoming event")
    url = str(e.get("url") or f"/events/{e.get('id', '')}")
    starts = str(e.get("starts") or "").strip()
    when = starts[:16].replace("T", " ") if starts else ""
    venue = str(e.get("venue_name") or e.get("location_text") or "").strip()
    if not venue and isinstance(e.get("venue"), dict):
        venue = str(e["venue"].get("name") or "").strip()
    tags: list[str] = []
    if when:
        tags.append(when)
    if venue:
        tags.append(venue)
    if e.get("is_free") is True:
        tags.append("Free")
    suffix = f" — {' · '.join(tags)}" if tags else ""
    return f"- [{title}]({url}){suffix}"


def _format_notice_bullet(n: dict[str, Any]) -> str:
    title = _format_notice_title(n)
    url = str(n.get("url") or f"/notices/{n.get('id', '')}")
    text = str(n.get("text") or "").strip()
    resolved = n.get("resolved")
    state = "Resolved" if resolved else "Active"
    snippet = text if len(text) <= 140 else text[:137].rstrip() + "…"
    if snippet and snippet != title:
        return f"- [{title}]({url}) ({state}) — {snippet}"
    return f"- [{title}]({url}) ({state})"


def _format_board_bullet(p: dict[str, Any]) -> str:
    title = str(p.get("title") or p.get("id") or "Community post")
    url = str(p.get("url") or f"/board/{p.get('id', '')}")
    kind = str(p.get("kind") or "").replace("_", " ").strip()
    body = str(p.get("body") or p.get("excerpt") or "").strip()
    snippet = body if len(body) <= 110 else body[:107].rstrip() + "…"
    label = f" ({kind})" if kind else ""
    detail = f" — {snippet}" if snippet else ""
    return f"- [{title}]({url}){label}{detail}"


def _keyword_variants(keywords: list[str]) -> list[str]:
    variants: list[str] = []
    if len(keywords) >= 2:
        variants.append(" ".join(keywords[:3]))
    # Prefer longer, more specific words first.
    for kw in sorted(keywords, key=len, reverse=True):
        if kw not in variants:
            variants.append(kw)
        if kw.endswith("s") and len(kw) > 3:
            stem = kw[:-1]
            if stem not in variants:
                variants.append(stem)
    return variants[:5]


def _local_fallback(public_slice: Any, question: str) -> dict[str, Any]:
    tools_spec = _get_tools_spec(public_slice)
    q_low = question.lower()
    keywords = _extract_keywords(question)
    sources: list[dict[str, str]] = []
    tools_used: list[str] = []

    def invoke(tool_name: str, args: dict[str, Any] | None = None) -> Any:
        res = _safe_call_tool(public_slice, tool_name, args or {})
        if tool_name not in tools_used:
            tools_used.append(tool_name)
        _merge_sources(sources, _extract_sources(tool_name, res))
        return res

    biz_props = _tool_properties(tools_spec, "search_businesses")
    evt_props = _tool_properties(tools_spec, "list_upcoming_events")
    ntc_props = _tool_properties(tools_spec, "list_town_notices")
    brd_props = _tool_properties(tools_spec, "search_community_board")

    def call_search_businesses(
        query: str | None = None,
        category: str | None = None,
        open_only: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        args: dict[str, Any] = {}
        if query:
            p = _pick_param(biz_props, "query", "q")
            if p:
                args[p] = query
        if category:
            p = _pick_param(biz_props, "category", "cat")
            if p:
                args[p] = category
        if open_only:
            p = _pick_param(biz_props, "open_now", "open")
            if p:
                args[p] = True
        p_lim = _pick_param(biz_props, "limit")
        if p_lim:
            args[p_lim] = limit
        res = invoke("search_businesses", args)
        return _extract_list(res, "businesses")

    def call_list_events(
        query: str | None = None,
        days: int | None = None,
        free_only: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        args: dict[str, Any] = {}
        if query:
            p = _pick_param(evt_props, "query", "q")
            if p:
                args[p] = query
        if days is not None:
            p = _pick_param(evt_props, "days")
            if p:
                args[p] = days
        if free_only:
            p = _pick_param(evt_props, "free_only", "is_free", "free")
            if p:
                args[p] = True
        p_lim = _pick_param(evt_props, "limit")
        if p_lim:
            args[p_lim] = limit
        res = invoke("list_upcoming_events", args)
        items = _extract_list(res, "events")
        if free_only:
            filtered = [e for e in items if e.get("is_free") is True]
            if filtered or any("is_free" in e for e in items):
                return filtered
        return items

    def call_list_notices(
        query: str | None = None,
        kind: str | None = None,
        active_only: bool = False,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        args: dict[str, Any] = {}
        if query:
            p = _pick_param(ntc_props, "query", "q")
            if p:
                args[p] = query
        if kind:
            p = _pick_param(ntc_props, "kind")
            if p:
                args[p] = kind
        if active_only:
            p = _pick_param(ntc_props, "active_only", "active")
            if p:
                args[p] = True
        p_lim = _pick_param(ntc_props, "limit")
        if p_lim:
            args[p_lim] = limit
        res = invoke("list_town_notices", args)
        return _extract_list(res, "notices")

    def call_search_board(
        query: str | None = None,
        kind: str | None = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        args: dict[str, Any] = {}
        if query:
            p = _pick_param(brd_props, "query", "q")
            if p:
                args[p] = query
        if kind:
            p = _pick_param(brd_props, "kind")
            if p:
                args[p] = kind
        p_lim = _pick_param(brd_props, "limit")
        if p_lim:
            args[p_lim] = limit
        res = invoke("search_community_board", args)
        return _extract_list(res, "posts", "board_posts")

    # --- Intent 1: Open now ------------------------------------------------
    is_open_intent = bool(
        re.search(
            r"\b(open\s+(now|right\s+now|today|tonight|currently)|what'?s\s+open|currently\s+open|still\s+open)\b",
            q_low,
        )
    )
    if is_open_intent:
        cat_hint = _detect_category_hint(q_low)
        topic_words = [w for w in keywords if w not in ("now", "right", "today", "open")]
        items: list[dict[str, Any]] = []
        if topic_words and not cat_hint:
            for variant in _keyword_variants(topic_words):
                items = call_search_businesses(query=variant, open_only=True, limit=8)
                if items:
                    break
        if not items and cat_hint:
            items = call_search_businesses(category=cat_hint, open_only=True, limit=8)
        if not items:
            items = call_search_businesses(open_only=True, limit=8)

        if items:
            lines = ["Here is what's open in Fergie right now:"]
            lines.extend(_format_business_bullet(b) for b in items[:6])
            lines.append("See the full live list in the [Open Now directory](/business?open=1).")
            answer = "\n".join(lines)
        else:
            answer = (
                "None of Fergie's businesses with published hours appear to be open right now. "
                "You can browse all hours in the [Business Directory](/business)."
            )
        return {"answer": answer, "sources": sources, "tools_used": tools_used, "mode": "local"}

    # --- Intent 2: Town notices & road closures ----------------------------
    is_notice_intent = bool(
        re.search(
            r"\b(notice|notices|road|roads|closure|closures|detour|bridge|outage|power|water|snow|parking\s+ban|garbage|recycling|advisory|alert|construction)\b",
            q_low,
        )
    )
    if is_notice_intent:
        kind_hint = None
        if re.search(r"\b(road|closure|closures|detour|bridge)\b", q_low):
            kind_hint = "road_closure"
        elif re.search(r"\b(power|outage)\b", q_low):
            kind_hint = "power_outage"
        elif re.search(r"\b(water|main|boil)\b", q_low):
            kind_hint = "water_main_break"
        elif re.search(r"\b(snow|plow|parking\s+ban)\b", q_low):
            kind_hint = "snow_clearing"
        elif re.search(r"\b(garbage|recycling|trash)\b", q_low):
            kind_hint = "garbage_schedule"

        want_active = bool(re.search(r"\b(current|active|now|today|ongoing)\b", q_low))
        notices = call_list_notices(kind=kind_hint, active_only=want_active, limit=6)
        if not notices and kind_hint:
            notices = call_list_notices(kind=kind_hint, active_only=False, limit=5)
        if not notices:
            notices = call_list_notices(active_only=False, limit=5)

        board_posts: list[dict[str, Any]] = []
        if kind_hint == "road_closure":
            board_posts = call_search_board(kind="road_closure", limit=3)

        lines: list[str] = []
        if notices:
            heading = "Official Fergie town notices"
            if kind_hint:
                heading += f" ({kind_hint.replace('_', ' ')})"
            lines.append(heading + ":")
            lines.extend(_format_notice_bullet(n) for n in notices[:5])
        if board_posts:
            lines.append("Related community board updates:")
            lines.extend(_format_board_bullet(p) for p in board_posts[:3])
        if lines:
            lines.append("View all updates on [Town Notices](/notices).")
            answer = "\n".join(lines)
        else:
            answer = "No matching town notices were found. Check [Town Notices](/notices) for the latest updates."
        return {"answer": answer, "sources": sources, "tools_used": tools_used, "mode": "local"}

    # --- Intent 3: Upcoming events -----------------------------------------
    is_event_intent = bool(
        re.search(
            r"\b(event|events|what'?s\s+on|happening|festival|parade|market|concert|weekend|this\s+week|calendar|trivia|storytime|skate)\b",
            q_low,
        )
    )
    if is_event_intent:
        free_only = bool(re.search(r"\bfree\b", q_low))
        days = 7 if re.search(r"\b(this\s+week|weekend|soon|next\s+few\s+days)\b", q_low) else 30
        events = call_list_events(days=days, free_only=free_only, limit=8)
        if not events and days < 30:
            events = call_list_events(days=30, free_only=free_only, limit=8)
        if not events and free_only:
            events = call_list_events(days=30, free_only=False, limit=6)

        if events:
            label = "free upcoming events" if free_only else "upcoming events"
            lines = [f"Here are {label} in Fergie:"]
            lines.extend(_format_event_bullet(e) for e in events[:6])
            lines.append("Browse the full schedule on [Upcoming Events](/events).")
            answer = "\n".join(lines)
        else:
            answer = "I didn't find matching upcoming events right now. Browse [Upcoming Events](/events) for the full calendar."
        return {"answer": answer, "sources": sources, "tools_used": tools_used, "mode": "local"}

    # --- Intent 4: Community board -----------------------------------------
    is_board_intent = bool(
        re.search(
            r"\b(board|community\s+board|lost|found|dog|cat|neighbour|neighbor|help\s+offered|looking\s+for|anyone\s+fix|recommend)\b",
            q_low,
        )
    )
    if is_board_intent:
        posts: list[dict[str, Any]] = []
        for variant in _keyword_variants(keywords):
            posts = call_search_board(query=variant, limit=5)
            if posts:
                break
        if not posts:
            posts = call_search_board(limit=5)

        lines = []
        if posts:
            lines.append("Recent approved posts on the Fergie Community Board:")
            lines.extend(_format_board_bullet(p) for p in posts[:5])
            lines.append("Read more on the [Community Board](/board).")
            answer = "\n".join(lines)
        else:
            answer = "No matching approved posts turned up on the [Community Board](/board)."
        return {"answer": answer, "sources": sources, "tools_used": tools_used, "mode": "local"}

    # --- Intent 5: Town overview -------------------------------------------
    is_town_intent = bool(
        re.search(
            r"\b(about\s+fergie|tell\s+me\s+about|population|overview|what\s+is\s+fergie|categories)\b",
            q_low,
        )
    )
    if is_town_intent:
        info = invoke("get_town_info", {})
        town_obj = info.get("town") if isinstance(info, dict) and isinstance(info.get("town"), dict) else (info if isinstance(info, dict) else {})
        name = str(town_obj.get("name") or "Fergie")
        about = str(town_obj.get("description") or town_obj.get("about") or town_obj.get("tagline") or "").strip()
        lines = [f"**{name}, Ontario** — {about}" if about else f"**{name}, Ontario** public town portal."]
        lines.append(
            "Explore [Businesses](/business), [Upcoming Events](/events), "
            "[Town Notices](/notices), and the [Community Board](/board)."
        )
        return {"answer": "\n".join(lines), "sources": sources, "tools_used": tools_used, "mode": "local"}

    # --- Intent 6: General business + cross-portal search ------------------
    biz_hits: list[dict[str, Any]] = []
    seen_biz: set[str] = set()
    for variant in _keyword_variants(keywords):
        for b in call_search_businesses(query=variant, limit=6):
            bid = str(b.get("id") or b.get("name") or "")
            if bid and bid not in seen_biz:
                seen_biz.add(bid)
                biz_hits.append(b)
        if biz_hits:
            break

    if not biz_hits:
        cat_hint = _detect_category_hint(q_low)
        if cat_hint:
            biz_hits = call_search_businesses(category=cat_hint, limit=6)

    board_hits: list[dict[str, Any]] = []
    event_hits: list[dict[str, Any]] = []
    if not biz_hits and keywords:
        for variant in _keyword_variants(keywords)[:2]:
            event_hits = call_list_events(query=variant, limit=4)
            if event_hits:
                break
        for variant in _keyword_variants(keywords)[:2]:
            board_hits = call_search_board(query=variant, limit=4)
            if board_hits:
                break

    sections: list[str] = []
    if biz_hits:
        sections.append("Here are matching local businesses in Fergie:")
        sections.extend(_format_business_bullet(b) for b in biz_hits[:6])
    if event_hits:
        sections.append("Matching upcoming events:")
        sections.extend(_format_event_bullet(e) for e in event_hits[:4])
    if board_hits:
        sections.append("Related community board posts:")
        sections.extend(_format_board_bullet(p) for p in board_hits[:4])

    if sections:
        answer = "\n".join(sections)
    else:
        invoke("get_town_info", {})
        answer = (
            "I couldn't find an exact match in Fergie's public records for that question. "
            "Try browsing the [Business Directory](/business), [Upcoming Events](/events), "
            "[Town Notices](/notices), or [Community Board](/board)."
        )

    return {"answer": answer, "sources": sources, "tools_used": tools_used, "mode": "local"}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def ask_fergie(
    public_slice: Any,
    question: str,
    history: list[dict] | None = None,
) -> dict[str, Any]:
    """Answer a resident's question using Fergie's read-only public slice.

    Returns ``{"answer": str, "sources": [...], "tools_used": [...], "mode": "spur" | "local"}``.
    Raises ``ValueError`` if ``question`` is empty or longer than 500 characters.
    """
    if not isinstance(question, str):
        raise ValueError("Question must be a string.")
    cleaned = question.strip()
    if not cleaned:
        raise ValueError("Please enter a question.")
    if len(cleaned) > MAX_QUESTION_LEN:
        raise ValueError(f"Question must be {MAX_QUESTION_LEN} characters or fewer.")

    api_key = os.environ.get("SPUR_API_KEY", "").strip()
    if not api_key:
        return _local_fallback(public_slice, cleaned)

    base_url = (os.environ.get("SPUR_BASE_URL") or DEFAULT_SPUR_BASE_URL).strip().rstrip("/")
    if not base_url:
        base_url = DEFAULT_SPUR_BASE_URL

    sanitized_history = _sanitize_history(history)
    try:
        return _ask_via_spur(
            public_slice=public_slice,
            question=cleaned,
            history=sanitized_history,
            api_key=api_key,
            base_url=base_url,
        )
    except Exception:
        # Never expose API keys or crash the portal on upstream errors/timeouts.
        return _local_fallback(public_slice, cleaned)
