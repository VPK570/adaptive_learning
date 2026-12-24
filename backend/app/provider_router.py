"""Multi-provider LLM router with per-provider multi-key rotation.

Routes:
  - Chat completions (chat, stream, chat_with_schema) → Google Gemini
  - Embeddings (text, image) → OpenRouter

Each provider accepts multiple API keys. On 429, the key is put in cooldown
and the next key is tried automatically.
"""

import asyncio
import codecs
import json
import logging
import re
import time
from typing import Any, AsyncGenerator, Callable

import httpx

from app.config import settings
from app.llm_json import safe_json_parse

logger = logging.getLogger(__name__)


class ProviderTransientError(ValueError):
    """A provider call failed for a reason that may clear up on its own: 429s,
    5xx, timeouts, dropped connections, or every key cooling down.

    Subclasses ValueError so existing ``except ValueError`` handlers still apply;
    background tasks use it to decide whether a retry is worthwhile.
    """


class ProviderRetriesExhaustedError(ProviderTransientError):
    """The provider kept answering 5xx through every in-layer retry.

    Still transient for interactive callers, but background tasks do not re-run on
    it: the provider layer already retried with backoff, and stacking task-level
    retries on top would hit a failing provider up to 9 times per call.
    """


def _no_key_error(keyring: "KeyRing", context: str) -> ValueError:
    if keyring.keys:  # keys exist but all are cooling down after 429s
        return ProviderTransientError(f"[{context}] All keys in cooldown, no key available")
    return ValueError(f"[{context}] No API key configured")


# How long a key the provider refuses (revoked, invalid, out of credit) is left out of rotation.
REJECTED_KEY_COOLDOWN = 600.0
# vLLM priority per call purpose, lower first. A student is waiting for the first two before anything
# appears, then for the answer and its checks. Everything else (quizzes, papers, ingestion) comes after.
CALL_PRIORITY = {"pictures": 0, "planner": 0, "gatekeeper": 0, "tutor": 1, "verifier": 1}
BACKGROUND_PRIORITY = 2
# Inputs per embeddings request; providers cap both the count and the total tokens.
EMBED_BATCH_SIZE = 128


def _key_rejected(status: int, body: str) -> bool:
    """The provider refused this key, not this request. Gemini answers 400 for an invalid key."""
    if status in (401, 402, 403):
        return True
    text = body.lower()
    return status == 400 and ("api_key_invalid" in text or "api key not valid" in text)


def _strip_thoughts(text: str) -> str:
    return re.sub(r"<(thought|think)>.*?(?:</\1>|\Z)", "", text, flags=re.DOTALL).strip()


class _ThoughtFilter:
    """Drops ``<thought>``/``<think>`` sections from streamed text, also when a tag or the section
    is split over several deltas. Reasoning can contain the full answer, so it must not be shown."""

    _OPEN = re.compile(r"<(?:thought|think)>")
    _CLOSE = re.compile(r"</(?:thought|think)>")
    _TAGS = ("<thought>", "<think>", "</thought>", "</think>")

    def __init__(self):
        self._held = ""       # possible start of a tag, waiting for the next delta
        self._inside = False

    def feed(self, text: str) -> str:
        buf, self._held = self._held + text, ""
        out = ""
        while True:
            close = self._CLOSE.search(buf)
            if self._inside:
                if close is None:
                    self._held = self._partial_tag(buf)
                    return out
                buf, self._inside = buf[close.end():], False
                continue
            start = self._OPEN.search(buf)
            if close is not None and (start is None or close.start() < start.start()):
                # Closes a section whose opening arrived in a delta flagged as thinking.
                out, buf = "", buf[close.end():]
                continue
            if start is None:
                self._held = self._partial_tag(buf)
                return out + buf[:len(buf) - len(self._held)]
            out, buf, self._inside = out + buf[:start.start()], buf[start.end():], True

    def flush(self) -> str:
        held, self._held = self._held, ""
        return "" if self._inside else held

    @classmethod
    def _partial_tag(cls, buf: str) -> str:
        i = buf.rfind("<")
        return buf[i:] if i != -1 and any(t.startswith(buf[i:]) for t in cls._TAGS) else ""


class KeyRing:
    """Round-robin key pool with per-key cooldown on 429."""

    def __init__(self, keys: list[str]):
        if not keys:
            logger.warning("KeyRing initialized with empty key list")
        self.keys = list(keys)
        self._index = 0
        self._cooldowns: dict[str, float] = {}
        self._backoffs: dict[str, float] = {}

    def get_key(self) -> str | None:
        if not self.keys:
            return None
        now = time.monotonic()
        for _ in range(len(self.keys)):
            key = self.keys[self._index]
            self._index = (self._index + 1) % len(self.keys)
            if key not in self._cooldowns or now >= self._cooldowns[key]:
                return key
        return min(self.keys, key=lambda k: self._cooldowns.get(k, now))

    def has_ready_key(self) -> bool:
        now = time.monotonic()
        return any(now >= self._cooldowns.get(k, now) for k in self.keys)

    def label(self, key: str | None) -> str:
        """Names a key in logs without revealing any of it."""
        return f"#{self.keys.index(key) + 1}/{len(self.keys)}" if key in self.keys else "none"

    def report_rejected(self, key: str):
        self._cooldowns[key] = time.monotonic() + REJECTED_KEY_COOLDOWN
        logger.error("Key %s rejected by the provider; skipping it for %.0fs", self.label(key), REJECTED_KEY_COOLDOWN)

    def report_429(self, key: str):
        if time.monotonic() < self._cooldowns.get(key, 0.0):
            return  # requests already in flight when the limit hit: one event, one backoff step
        current = self._backoffs.get(key, 10.0)
        self._cooldowns[key] = time.monotonic() + current
        self._backoffs[key] = min(current * 2, 300.0)
        logger.info("Key %s in cooldown for %.0fs (all keys: %d)", self.label(key), current, len(self.keys))

    def report_success(self, key: str):
        self._backoffs.pop(key, None)
        self._cooldowns.pop(key, None)


# Strong refs to llm_call writes scheduled from a cancelled stream (asyncio keeps only weak refs).
_pending_logs: set[asyncio.Task] = set()


class ProviderRouter:
    def __init__(self):
        self._llm_provider = settings.LLM_PROVIDER
        self._embedding_provider = settings.EMBEDDING_PROVIDER

        gemini_keys = list(settings.GEMINI_API_KEYS)
        if not gemini_keys and settings.GEMINI_API_KEY:
            gemini_keys = [settings.GEMINI_API_KEY]
        self._gemini_keys = KeyRing(gemini_keys)
        self._gemini_base = settings.GEMINI_BASE_URL
        self._gemini_model = settings.GEMINI_MODEL
        self._gemini_vision_model = settings.GEMINI_VISION_MODEL

        or_keys = list(settings.OPENROUTER_API_KEYS)
        if not or_keys and settings.OPENROUTER_API_KEY:
            or_keys = [settings.OPENROUTER_API_KEY]
        self._or_keys = KeyRing(or_keys)
        self._or_base = settings.OPENROUTER_BASE_URL
        self._embedding_model = settings.EMBEDDING_MODEL

        sh_keys = list(settings.SELF_HOSTED_API_KEYS)
        if not sh_keys and settings.SELF_HOSTED_API_KEY:
            sh_keys = [settings.SELF_HOSTED_API_KEY]
        self._self_hosted_keys = KeyRing(sh_keys)
        self._self_hosted_base = settings.SELF_HOSTED_BASE_URL
        self._self_hosted_embed_base = settings.SELF_HOSTED_EMBED_URL or settings.SELF_HOSTED_BASE_URL
        self._self_hosted_chat_model = settings.SELF_HOSTED_CHAT_MODEL
        self._self_hosted_vision_model = settings.SELF_HOSTED_VISION_MODEL or settings.SELF_HOSTED_CHAT_MODEL
        self._self_hosted_embed_model = settings.SELF_HOSTED_EMBED_MODEL
        self._self_hosted_multimodal_embed = settings.SELF_HOSTED_MULTIMODAL_EMBED
        self._self_hosted_fallback = settings.SELF_HOSTED_FALLBACK

        self._client = httpx.AsyncClient(
            timeout=120,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )
        # Bound in-flight LLM requests from this process. Past the GPU's sweet spot, every
        # extra concurrent sequence slows all the others; queueing here keeps p95 sane.
        self._llm_slots = asyncio.Semaphore(max(1, settings.LLM_MAX_CONCURRENCY))

    async def aclose(self):
        await self._client.aclose()

    # ── Key management ──

    def _or_headers(self, key: str | None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://adaptive-learning.local",
            "X-Title": "Adaptive Learning RAG Pipeline",
        }

    def _gemini_headers(self, key: str | None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    def _self_hosted_headers(self, key: str | None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def _api_post(
        self,
        base_url: str,
        path: str,
        headers_fn,
        keyring: KeyRing,
        json_body: dict,
        timeout: int = 30,
        context: str = "",
        allow_empty_key: bool = False,
    ) -> dict:
        last_error: Exception | None = None
        for attempt in range(3):
            key = keyring.get_key()
            if key is None and not allow_empty_key:
                raise _no_key_error(keyring, context)
            try:
                response = await self._client.post(
                    f"{base_url}{path}",
                    headers=headers_fn(key),
                    json=json_body,
                    timeout=timeout,
                )
                if response.is_success:
                    if key:
                        keyring.report_success(key)
                    try:
                        return response.json()
                    except ValueError:
                        body_preview = response.text[:500]
                        logger.error("[%s] 200 OK but non-JSON response: %s", context, body_preview)
                        raise
                body = response.text[:200]
                if response.status_code == 429:
                    if key:
                        keyring.report_429(key)
                        logger.warning("[%s] 429 on key %s — rotating (attempt %d/3)", context, keyring.label(key), attempt + 1)
                    last_error = ValueError(f"429: {body}")
                    if attempt < 2 and not keyring.has_ready_key():
                        await asyncio.sleep(1)
                    continue
                if key and len(keyring.keys) > 1 and attempt < 2 and _key_rejected(response.status_code, body):
                    keyring.report_rejected(key)
                    if keyring.has_ready_key():
                        continue
                logger.error("[%s] attempt %d HTTP %d: %s", context, attempt + 1, response.status_code, body)
                if 400 <= response.status_code < 500:
                    raise ValueError(f"{context} HTTP {response.status_code}: {body}")
                raise httpx.HTTPStatusError(f"HTTP {response.status_code}", request=response.request, response=response)
            except (httpx.TransportError, httpx.HTTPStatusError) as e:  # timeouts, refused or dropped connections, 5xx
                last_error = e
                if attempt < 2:
                    wait = 2 ** attempt
                    logger.info("[%s] retrying in %ds (attempt %d/3)", context, wait, attempt + 1)
                    await asyncio.sleep(wait)
                    continue
                # A server that answered 5xx three times is failing, not briefly unreachable.
                error_cls = ProviderRetriesExhaustedError if isinstance(e, httpx.HTTPStatusError) else ProviderTransientError
                raise error_cls(f"[{context}] failed after 3 retries: {e}") from e
            except ValueError:
                raise
        raise ProviderTransientError(f"[{context}] failed after 3 retries: {last_error}")

    async def _api_post_stream(
        self,
        base_url: str,
        path: str,
        headers_fn,
        keyring: KeyRing,
        json_body: dict,
        timeout: int = 120,
        context: str = "",
        allow_empty_key: bool = False,
    ) -> AsyncGenerator[bytes, None]:
        """Response bytes. Until the first byte arrives a failure is retried, on another key after
        a 429 or a rejected key; after that it is raised, since part of the answer is already out."""
        last_error: Exception = ProviderTransientError(f"[{context}] stream failed")
        for attempt in range(3):
            key = keyring.get_key()
            if key is None and not allow_empty_key:
                raise _no_key_error(keyring, context)
            started = False
            try:
                async with self._client.stream(
                    "POST",
                    f"{base_url}{path}",
                    headers=headers_fn(key),
                    json=json_body,
                    timeout=httpx.Timeout(timeout, connect=10),
                ) as response:
                    if response.is_success:
                        if key:
                            keyring.report_success(key)
                        async for chunk in response.aiter_bytes():
                            started = True
                            yield chunk
                        return
                    status = response.status_code
                    body = (await response.aread()).decode("utf-8", errors="replace")[:300]
            except httpx.TransportError as e:
                error = ProviderTransientError(f"[{context}] {e.__class__.__name__}: {e}")
                # A read timeout already used up the whole wait: don't make the student sit through more.
                if started or attempt == 2 or isinstance(e, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
                    raise error from e
                last_error = error
                await asyncio.sleep(2 ** attempt)
                continue
            logger.error("[%s] attempt %d HTTP %d on key %s: %s", context, attempt + 1, status, keyring.label(key), body)
            if status == 429:
                last_error = ProviderTransientError("429 rate limited")
                if key:
                    keyring.report_429(key)
            elif status >= 500:
                last_error = ProviderTransientError(f"{context} failed: {body[:200]}")
            elif key and len(keyring.keys) > 1 and _key_rejected(status, body):
                keyring.report_rejected(key)
                last_error = ValueError(f"{context} failed: {body[:200]}")
                if not keyring.has_ready_key():
                    raise last_error
            else:
                raise ValueError(f"{context} failed: {body[:200]}")
            if attempt < 2 and (status >= 500 or not keyring.has_ready_key()):
                await asyncio.sleep(2 ** attempt)
        raise last_error

    # ── Chat completions → Gemini ──

    @staticmethod
    def _build_content(text: str, images: list[dict] | None = None) -> str | list[dict]:
        if not images:
            return text
        parts: list[dict] = [{"type": "text", "text": text}]
        for img in images:
            parts.append({"type": "image_url", "image_url": {"url": f"data:{img['mime']};base64,{img['b64']}"}})
        return parts

    @staticmethod
    def _extract_chat_content(data: dict) -> str:
        choice = (data.get("choices") or [{}])[0] or {}
        content = (choice.get("message") or {}).get("content")
        if content is None:
            logger.info("chat: no content in response — keys=%s", list(data.keys()))
            return ""
        return content if isinstance(content, str) else str(content)

    def _resolve_chat_provider(self, model: str | None, has_images: bool = False) -> tuple:
        if self._llm_provider == "self_hosted":
            resolved = (
                self._self_hosted_vision_model if has_images else self._self_hosted_chat_model
            ) or model or self._gemini_model
            return self._self_hosted_base, self._self_hosted_headers, self._self_hosted_keys, resolved
        if self._llm_provider == "openrouter":
            resolved = model or self._gemini_model
            return self._or_base, self._or_headers, self._or_keys, resolved
        if model and "/" in model:
            return self._or_base, self._or_headers, self._or_keys, model
        resolved = self._gemini_vision_model if has_images else (model or self._gemini_model)
        return self._gemini_base, self._gemini_headers, self._gemini_keys, resolved

    def _resolve_embed_provider(self) -> tuple:
        if self._embedding_provider == "self_hosted":
            return (
                self._self_hosted_embed_base,
                self._self_hosted_headers,
                self._self_hosted_keys,
                self._self_hosted_embed_model or self._embedding_model,
                True,
            )
        return self._or_base, self._or_headers, self._or_keys, self._embedding_model, False

    def _prioritise(self, request_body: dict, keyring: KeyRing, purpose: str | None) -> None:
        if settings.LLM_PRIORITY_ENABLED and keyring is self._self_hosted_keys:
            request_body["priority"] = CALL_PRIORITY.get(purpose or "", BACKGROUND_PRIORITY)

    def _provider_label(self, keyring) -> str:
        if keyring is self._self_hosted_keys:
            return "self_hosted"
        if keyring is self._or_keys:
            return "openrouter"
        return "gemini"

    async def _log_call(self, *, purpose: str | None, log: dict | None, messages, provider: str,
                        model: str | None, temperature: float | None, max_tokens: int | None,
                        started: float, data: dict | None, text: str | None, error: str | None,
                        background: bool = False) -> None:
        """Write the llm_call row (#98). Its id goes into `log["llm_call_id"]` when the caller
        passed a dict, so it can annotate the row later (retrieval, citations, verification)."""
        from app.llm_calls import record_llm_call, usage_from

        fields = {
            "purpose": purpose, "provider": provider, "model": model, "temperature": temperature,
            "max_tokens": max_tokens, "prompt_messages": messages, "response_text": text,
            "latency_ms": int((time.monotonic() - started) * 1000), "error": error, **usage_from(data),
        }
        if background:
            # A cancelled stream must not wait on the DB; keep a strong ref until it's written.
            task = asyncio.ensure_future(record_llm_call(**fields))
            _pending_logs.add(task)
            task.add_done_callback(_pending_logs.discard)
            return
        call_id = await record_llm_call(**fields)
        if log is not None:
            log["llm_call_id"] = call_id

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        disable_thinking: bool = True,
        images: list[dict] | None = None,
        session_id: str | None = None,
        seed: int | None = None,
        response_format: dict[str, Any] | None = None,
        purpose: str | None = None,
        log: dict | None = None,
    ) -> str:
        """`purpose` labels the llm_call row this call writes (see app.llm_calls)."""
        started = time.monotonic()
        state: dict[str, Any] = {"messages": messages, "provider": None, "model": model, "data": None}
        text: str | None = None
        error: str | None = None
        cancelled = False
        try:
            text = await self._chat_inner(messages, model, temperature, max_tokens, images, seed,
                                          response_format, state, purpose)
            return text
        except asyncio.CancelledError:  # caller's timeout, or the student stopped the answer
            error, cancelled = "cancelled", True
            raise
        except Exception as e:
            error = str(e)[:1000] or e.__class__.__name__
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=state["messages"], provider=state["provider"],
                model=state["model"], temperature=temperature, max_tokens=max_tokens, started=started,
                data=state["data"], text=text, error=error, background=cancelled,
            )

    async def _chat_inner(self, messages, model, temperature, max_tokens, images, seed, response_format,
                          state: dict, purpose: str | None = None) -> str:
        base_url, headers_fn, keyring, resolved = self._resolve_chat_provider(model, has_images=bool(images))
        state.update(provider=self._provider_label(keyring), model=resolved)
        if images:
            messages = [dict(m) for m in messages]
            if messages and messages[-1].get("role") == "user":
                messages[-1]["content"] = self._build_content(messages[-1]["content"], images)
            state["messages"] = messages
        request_body: dict[str, Any] = {
            "model": resolved,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            request_body["max_tokens"] = max_tokens
        # Fixed seed + temperature 0 make output reproducible where the provider
        # honours them (vLLM, Gemini's OpenAI endpoint); others ignore the field.
        if seed is not None:
            request_body["seed"] = seed
        if response_format is not None:
            request_body["response_format"] = response_format
        self._prioritise(request_body, keyring, purpose)
        allow_empty = keyring is self._self_hosted_keys
        try:
            async with self._llm_slots:
                data = await self._api_post(
                    base_url, "/chat/completions",
                    headers_fn, keyring,
                    request_body, timeout=120, context="chat",
                    allow_empty_key=allow_empty,
                )
        except Exception as sh_err:
            if self._llm_provider == "self_hosted" and self._self_hosted_fallback and self._gemini_keys.keys:
                logger.warning("Self-hosted chat failed (%s) — falling back to Gemini", sh_err)
                fb_model = self._gemini_vision_model if images else self._gemini_model
                request_body["model"] = fb_model
                request_body.pop("priority", None)
                state.update(provider="gemini", model=fb_model)
                data = await self._api_post(
                    self._gemini_base, "/chat/completions",
                    self._gemini_headers, self._gemini_keys,
                    request_body, timeout=120, context="chat_fallback",
                )
            else:
                raise
        state["data"] = data
        content = self._extract_chat_content(data)
        if not content:
            return ""
        return _strip_thoughts(content)

    async def stream(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        images: list[dict] | None = None,
        session_id: str | None = None,
        purpose: str | None = None,
        log: dict | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Streams content deltas. The llm_call row is written when the stream ends; its id is put
        in `log["llm_call_id"]` before the caller's `async for` finishes."""
        base_url, headers_fn, keyring, resolved = self._resolve_chat_provider(model, has_images=bool(images))
        if images:
            messages = [dict(m) for m in messages]
            if messages and messages[-1].get("role") == "user":
                messages[-1]["content"] = self._build_content(messages[-1]["content"], images)
        request_body: dict[str, Any] = {
            "model": resolved,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
        }
        if max_tokens is not None:
            request_body["max_tokens"] = max_tokens
        self._prioritise(request_body, keyring, purpose)
        allow_empty = keyring is self._self_hosted_keys
        started = time.monotonic()
        stats: dict[str, Any] = {"parts": [], "usage": None}
        error: str | None = None
        cancelled = False
        yielded = False
        try:
            try:
                async with self._llm_slots:
                    async for item in self._stream_inner(base_url, headers_fn, keyring, request_body, allow_empty,
                                                         stats):
                        yielded = True
                        yield item
            except Exception as sh_err:
                if (yielded or self._llm_provider != "self_hosted" or not self._self_hosted_fallback
                        or not self._gemini_keys.keys):
                    raise
                logger.warning("Self-hosted stream failed (%s) — falling back to Gemini", sh_err)
                keyring, resolved = self._gemini_keys, self._gemini_vision_model if images else self._gemini_model
                request_body["model"] = resolved
                request_body.pop("priority", None)
                async for item in self._stream_inner(self._gemini_base, self._gemini_headers, keyring,
                                                     request_body, False, stats):
                    yield item
        except (GeneratorExit, asyncio.CancelledError):
            error, cancelled = "cancelled", True
            raise
        except Exception as e:
            error = str(e)[:1000] or e.__class__.__name__
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=messages, provider=self._provider_label(keyring),
                model=resolved, temperature=temperature, max_tokens=max_tokens, started=started,
                data=stats["usage"], text="".join(stats["parts"]), error=error, background=cancelled,
            )

    async def _stream_inner(self, base_url, headers_fn, keyring, request_body, allow_empty, stats: dict):
        buffer = ""
        decoder = codecs.getincrementaldecoder("utf-8")()
        thoughts = _ThoughtFilter()
        async for raw in self._api_post_stream(
            base_url, "/chat/completions",
            headers_fn, keyring,
            request_body, timeout=120, context="stream",
            allow_empty_key=allow_empty,
        ):
            try:
                decoded = decoder.decode(raw, final=False)
            except UnicodeDecodeError:
                decoded = raw.decode("utf-8", errors="replace")
                decoder = codecs.getincrementaldecoder("utf-8")()
            buffer += decoded
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    tail = thoughts.flush()
                    if tail:
                        stats["parts"].append(tail)
                        yield {"type": "content", "content": tail}
                    return
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("error"):
                    # Sent inside a 200 stream when generation breaks off: what came before is not
                    # a complete answer.
                    raise ProviderTransientError(f"provider error in stream: {str(data['error'])[:200]}")
                if data.get("usage"):
                    stats["usage"] = data
                choice = (data.get("choices") or [{}])[0] or {}
                delta = choice.get("delta") or {}
                content = delta.get("content") or ""
                google = (delta.get("extra_content") or {}).get("google") or {}
                if google.get("thought"):
                    yield {"type": "thinking", "content": content}
                    continue
                content = thoughts.feed(content)
                if content:
                    stats["parts"].append(content)
                    yield {"type": "content", "content": content}
        tail = thoughts.flush()  # the stream ended without [DONE]
        if tail:
            stats["parts"].append(tail)
            yield {"type": "content", "content": tail}

    async def chat_with_schema(
        self,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
        model: str | None = None,
        max_tokens: int | None = None,
        purpose: str | None = None,
        log: dict | None = None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        state: dict[str, Any] = {"messages": messages, "provider": None, "model": model, "data": None,
                                 "text": None}
        error: str | None = None
        cancelled = False
        try:
            return await self._chat_with_schema_inner(messages, response_schema, model, max_tokens, state, purpose)
        except asyncio.CancelledError:
            error, cancelled = "cancelled", True
            raise
        except Exception as e:
            error = str(e)[:1000] or e.__class__.__name__
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=state["messages"], provider=state["provider"],
                model=state["model"], temperature=0.2, max_tokens=max_tokens, started=started,
                data=state["data"], text=state["text"], error=error, background=cancelled,
            )

    async def _chat_with_schema_inner(self, messages, response_schema, model, max_tokens,
                                      state: dict, purpose: str | None = None) -> dict[str, Any]:
        base_url, headers_fn, keyring, resolved = self._resolve_chat_provider(model)
        state.update(provider=self._provider_label(keyring), model=resolved)
        schema_json = json.dumps(response_schema, indent=2)
        schema_instruction = f"\n\nReturn ONLY valid JSON matching this schema (no markdown, no explanation):\n{schema_json}"
        if messages and messages[0].get("role") == "system":
            messages = [
                {"role": "system", "content": messages[0]["content"] + schema_instruction},
                *messages[1:],
            ]
        else:
            messages = [
                {"role": "system", "content": f"Return valid JSON matching this schema:\n{schema_json}"},
                *messages,
            ]
        body = {
            "model": resolved,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        self._prioritise(body, keyring, purpose)
        state["messages"] = messages
        allow_empty = keyring is self._self_hosted_keys
        max_attempts = 2
        for attempt in range(max_attempts):
            try:
                async with self._llm_slots:
                    data = await self._api_post(
                        base_url, "/chat/completions",
                        headers_fn, keyring,
                        body,
                        timeout=60,
                        context="chat_with_schema",
                        allow_empty_key=allow_empty,
                    )
                break
            except ValueError as e:
                if attempt < max_attempts - 1:
                    logger.warning("[chat_with_schema] attempt %d failed — retrying: %s", attempt + 1, e)
                    await asyncio.sleep(1)
                    continue
                if self._llm_provider == "self_hosted" and self._self_hosted_fallback and self._gemini_keys.keys:
                    logger.warning("Self-hosted chat_with_schema failed (%s) — falling back to Gemini", e)
                    body["model"] = self._gemini_model
                    body.pop("priority", None)
                    state.update(provider="gemini", model=self._gemini_model)
                    data = await self._api_post(
                        self._gemini_base, "/chat/completions",
                        self._gemini_headers, self._gemini_keys,
                        body, timeout=60, context="chat_with_schema_fallback",
                    )
                    break
                raise
        state["data"] = data
        content = self._extract_chat_content(data).strip()
        state["text"] = content
        if not content:
            raise ValueError("chat_with_schema: LLM returned empty response")
        result = safe_json_parse(_strip_thoughts(content))
        if result is None:
            raise ValueError("chat_with_schema: LLM returned unparseable JSON")
        if response_schema.get("type") == "object" and not isinstance(result, dict):
            raise ValueError(f"chat_with_schema: expected a JSON object, got {type(result).__name__}")
        return result

    # ── Embeddings ──

    async def _embed_post(self, inputs: list[Any], timeout: int, context: str) -> dict:
        base_url, headers_fn, keyring, model, allow_empty = self._resolve_embed_provider()
        try:
            return await self._api_post(
                base_url, "/embeddings",
                headers_fn, keyring,
                {"model": model, "input": inputs},
                timeout=timeout, context=context,
                allow_empty_key=allow_empty,
            )
        except Exception as e:
            if (self._embedding_provider == "self_hosted" and self._self_hosted_fallback and self._or_keys.keys
                    and self._same_embedding_model()):
                logger.warning("Self-hosted %s failed (%s) — falling back to OpenRouter", context, e)
                return await self._api_post(
                    self._or_base, "/embeddings",
                    self._or_headers, self._or_keys,
                    {"model": self._embedding_model, "input": inputs},
                    timeout=timeout, context=f"{context}_fallback",
                )
            raise

    def _same_embedding_model(self) -> bool:
        """Vectors of different models are not comparable: falling back to another model would
        search (or fill) the index with meaningless vectors, which is worse than failing."""
        def name(model: str) -> str:
            return (model or "").rsplit("/", 1)[-1].lower()
        return name(self._self_hosted_embed_model or self._embedding_model) == name(self._embedding_model)

    @staticmethod
    def _embedding_rows(data: Any, expected: int) -> list[list[float]]:
        """Vectors in input order, exactly one per input."""
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ValueError(f"No 'data' in response: {str(data)[:200]}")
        if len(rows) != expected:
            raise ValueError(f"expected {expected} embeddings, got {len(rows)}")
        if all(isinstance(r.get("index"), int) for r in rows):
            rows = sorted(rows, key=lambda r: r["index"])  # OpenAI-style responses may be unordered
        return [r["embedding"] for r in rows]

    async def embed_text(self, text: str) -> list[float]:
        data = await self._embed_post([text], timeout=30, context="embed_text")
        return self._embedding_rows(data, 1)[0]

    async def embed_text_batch(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), EMBED_BATCH_SIZE):
            part = texts[i:i + EMBED_BATCH_SIZE]
            data = await self._embed_post(part, timeout=60, context="embed_text_batch")
            vectors += self._embedding_rows(data, len(part))
        return vectors

    async def embed_images(
        self,
        items: list[dict[str, Any]],
        max_batch_size: int = 5,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        """Embed images in batches. ``embeddings`` is always the same length as ``items`` and
        positionally aligned with it: an item whose batch failed gets ``None`` rather than being
        dropped, so callers can never attach one image's vector to another image."""
        if not items:
            return {"embeddings": [], "skipped": 0, "failed_batches": 0}
        all_embeddings: list[list[float] | None] = [None] * len(items)
        skipped = 0
        failed_batches = 0
        for i in range(0, len(items), max_batch_size):
            batch = items[i:i + max_batch_size]
            batch_num = i // max_batch_size + 1
            try:
                embeds = await self._embed_image_batch(batch)
                if len(embeds) != len(batch):
                    raise ValueError(f"expected {len(batch)} embeddings, got {len(embeds)}")
                all_embeddings[i:i + len(batch)] = embeds
            except Exception as e:
                failed_batches += 1
                skipped += len(batch)
                if failed_batches == 1:
                    logger.error("  [embed_images] Batch %d failed (skipping %d images): %s", batch_num, len(batch), str(e)[:100])
            if on_progress:
                on_progress(i + len(batch), len(items))
        return {"embeddings": all_embeddings, "skipped": skipped, "failed_batches": failed_batches}

    async def _embed_image_batch(self, items: list[dict[str, Any]]) -> list[list[float]]:
        if self._embedding_provider == "self_hosted" and not self._self_hosted_multimodal_embed:
            text_inputs = [item.get("text", "") or "image" for item in items]
            data = await self._embed_post(text_inputs, timeout=180, context="embed_image_batch_text")
        else:
            inputs: list[dict[str, Any]] = []
            for item in items:
                text = item.get("text", "")
                b64_str = item["image_b64"]
                mime = item.get("mime_type", "image/png")
                content: list[dict[str, Any]] = []
                if text:
                    content.append({"type": "text", "text": text})
                content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_str}"}})
                inputs.append({"content": content})
            try:
                data = await self._embed_post(inputs, timeout=180, context="embed_image_batch")
            except ValueError as e:
                msg = str(e)
                if "26214400" in msg or "payload" in msg.lower():
                    total_kb = sum(len(i["image_b64"]) // 1024 for i in items)
                    raise ValueError(f"Batch too large ({total_kb}KB): {msg[:100]}")
                raise
        return self._embedding_rows(data, len(items))

    async def rerank(self, query: str, documents: list[str], top_n: int) -> list[dict[str, Any]]:
        if not settings.RERANK_URL:
            raise ValueError("RERANK_URL is not configured")
        response = await self._client.post(
            f"{settings.RERANK_URL}/v1/rerank",
            json={
                "model": settings.RERANK_MODEL,
                "query": query,
                "documents": documents,
                "top_n": top_n,
            },
            timeout=settings.RERANK_TIMEOUT,
        )
        response.raise_for_status()
        return response.json().get("results", [])

    # ── Health ──

    async def _check_endpoint(self, url: str, headers: dict[str, str], label: str) -> bool:
        try:
            response = await self._client.get(url, headers=headers, timeout=10)
            return response.is_success
        except Exception as e:
            logger.error("[health_check] %s connectivity error: %s", label, e)
            return False

    async def health_status(self) -> dict[str, bool]:
        if self._llm_provider == "self_hosted":
            llm_ok = await self._check_endpoint(
                f"{self._self_hosted_base}/models",
                self._self_hosted_headers(self._self_hosted_keys.get_key()),
                "self_hosted_llm",
            )
        elif self._llm_provider == "openrouter":
            llm_ok = await self._check_endpoint(
                f"{self._or_base}/models",
                self._or_headers(self._or_keys.get_key() or ""),
                "openrouter_llm",
            )
        else:
            llm_ok = await self._check_endpoint(
                f"{self._gemini_base}/models",
                self._gemini_headers(self._gemini_keys.get_key() or ""),
                "gemini",
            )

        if self._embedding_provider == "self_hosted":
            embed_ok = await self._check_endpoint(
                f"{self._self_hosted_embed_base}/models",
                self._self_hosted_headers(self._self_hosted_keys.get_key()),
                "self_hosted_embed",
            )
        else:
            embed_ok = await self._check_endpoint(
                f"{self._or_base}/models",
                self._or_headers(self._or_keys.get_key() or ""),
                "openrouter_embed",
            )
        return {"llm": llm_ok, "embeddings": embed_ok}

    async def health_check(self) -> bool:
        status = await self.health_status()
        return status["llm"] and status["embeddings"]


_router_singleton: ProviderRouter | None = None


def get_router() -> ProviderRouter:
    global _router_singleton
    if _router_singleton is None:
        _router_singleton = ProviderRouter()
    return _router_singleton


router = get_router()
