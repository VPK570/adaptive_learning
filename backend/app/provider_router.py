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

logger = logging.getLogger(__name__)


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

    def report_429(self, key: str):
        current = self._backoffs.get(key, 10.0)
        self._cooldowns[key] = time.monotonic() + current
        self._backoffs[key] = min(current * 2, 300.0)
        logger.info("Key %s in cooldown for %.0fs (all keys: %d)", key[:12] + "...", current, len(self.keys))

    def report_success(self, key: str):
        self._backoffs.pop(key, None)
        self._cooldowns.pop(key, None)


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
                raise ValueError(f"[{context}] All keys in cooldown, no key available")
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
                    except json.JSONDecodeError:
                        body_preview = response.text[:500]
                        logger.error("[%s] 200 OK but non-JSON response: %s", context, body_preview)
                        raise
                body = response.text[:200]
                if response.status_code == 429:
                    if key:
                        keyring.report_429(key)
                        logger.warning("[%s] 429 on key %s — rotating (attempt %d/3)", context, key[:12] + "...", attempt + 1)
                    last_error = ValueError(f"429: {body}")
                    await asyncio.sleep(1)
                    continue
                logger.error("[%s] attempt %d HTTP %d: %s", context, attempt + 1, response.status_code, body)
                if 400 <= response.status_code < 500:
                    raise ValueError(f"{context} HTTP {response.status_code}: {body}")
                raise httpx.HTTPStatusError(f"HTTP {response.status_code}", request=response.request, response=response)
            except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as e:
                last_error = e
                if attempt < 2:
                    wait = 2 ** attempt
                    logger.info("[%s] retrying in %ds (attempt %d/3)", context, wait, attempt + 1)
                    await asyncio.sleep(wait)
                    continue
                raise ValueError(f"[{context}] failed after 3 retries: {e}")
            except ValueError:
                raise
        raise ValueError(f"[{context}] failed after 3 retries: {last_error}")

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
        key = keyring.get_key()
        if key is None and not allow_empty_key:
            raise ValueError(f"[{context}] All keys in cooldown, no key available")
        async with self._client.stream(
            "POST",
            f"{base_url}{path}",
            headers=headers_fn(key),
            json=json_body,
            timeout=timeout,
        ) as response:
            if response.status_code == 429:
                if key:
                    keyring.report_429(key)
                    logger.warning("[%s] 429 on key %s — streaming failed", context, key[:12] + "...")
                raise ValueError("429 rate limited")
            if not response.is_success:
                body = await response.aread()
                logger.error("[%s] HTTP %d: %s", context, response.status_code, body.decode()[:300])
                raise ValueError(f"{context} failed: {body.decode()[:200]}")
            if key:
                keyring.report_success(key)
            async for chunk in response.aiter_bytes():
                yield chunk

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
        content = data.get("choices", [{}])[0].get("message", {}).get("content")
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

    def _provider_label(self, keyring) -> str:
        if keyring is self._self_hosted_keys:
            return "self_hosted"
        if keyring is self._or_keys:
            return "openrouter"
        return "gemini"

    async def _log_call(
        self,
        *,
        purpose: str | None,
        log: dict | None,
        messages: list[dict[str, Any]],
        provider: str,
        model: str | None,
        temperature: float | None,
        max_tokens: int | None,
        started: float,
        data: dict | None,
        text: str | None,
        error: str | None,
    ) -> None:
        """Write the llm_call row, or hand the stats to the caller when it asked to defer."""
        from app.learning_data import record_llm_call, usage_from

        fields = {
            "purpose": purpose,
            "provider": provider,
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "prompt_messages": messages,
            "response_text": text,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": error,
            **usage_from(data),
        }
        if log is not None:
            log.update(fields)
            if log.get("defer"):
                return
        await record_llm_call(**fields)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        disable_thinking: bool = True,
        images: list[dict] | None = None,
        session_id: str | None = None,
        purpose: str | None = None,
        log: dict | None = None,
    ) -> str:
        """`purpose` labels the llm_call row; pass `log={"defer": True}` to get the call stats back
        in that dict instead of having the row written here."""
        base_url, headers_fn, keyring, resolved = self._resolve_chat_provider(model, has_images=bool(images))
        if images:
            messages = [dict(m) for m in messages]
            if messages and messages[-1].get("role") == "user":
                messages[-1]["content"] = self._build_content(messages[-1]["content"], images)
        request_body: dict[str, Any] = {
            "model": resolved,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            request_body["max_tokens"] = max_tokens
        allow_empty = keyring is self._self_hosted_keys
        provider = self._provider_label(keyring)
        started = time.monotonic()
        data: dict | None = None
        text: str | None = None
        error: str | None = None
        try:
            try:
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
                    provider = "gemini"
                    data = await self._api_post(
                        self._gemini_base, "/chat/completions",
                        self._gemini_headers, self._gemini_keys,
                        request_body, timeout=120, context="chat_fallback",
                    )
                else:
                    raise
            content = self._extract_chat_content(data)
            text = re.sub(r"<thought>.*?</thought>", "", content, flags=re.DOTALL).strip() if content else ""
            return text
        except Exception as e:
            error = str(e)[:1000]
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=messages, provider=provider,
                model=request_body["model"], temperature=temperature, max_tokens=max_tokens,
                started=started, data=data, text=text, error=error,
            )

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
        allow_empty = keyring is self._self_hosted_keys
        buffer = ""
        decoder = codecs.getincrementaldecoder("utf-8")()
        started = time.monotonic()
        parts: list[str] = []
        usage_data: dict | None = None
        error: str | None = None
        try:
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
                    if not line or not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str == "[DONE]":
                        return
                    try:
                        data = json.loads(data_str)
                        if data.get("usage"):
                            usage_data = data
                        choice = (data.get("choices") or [{}])[0]
                        delta = choice.get("delta", {})
                        extra = delta.get("extra_content", {})
                        if extra.get("google", {}).get("thought"):
                            yield {"type": "thinking", "content": delta.get("content", "")}
                        elif "content" in delta and delta["content"]:
                            content = delta["content"]
                            if "</thought>" in content:
                                content = content.split("</thought>", 1)[-1]
                            if content:
                                parts.append(content)
                                yield {"type": "content", "content": content}
                    except json.JSONDecodeError:
                        continue
        except GeneratorExit:
            error = "cancelled"
            raise
        except Exception as e:
            error = str(e)[:1000]
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=messages, provider=self._provider_label(keyring),
                model=resolved, temperature=temperature, max_tokens=max_tokens,
                started=started, data=usage_data, text="".join(parts), error=error,
            )

    async def chat_with_schema(
        self,
        messages: list[dict[str, str]],
        response_schema: dict[str, Any],
        model: str | None = None,
        max_tokens: int | None = None,
        purpose: str | None = None,
        log: dict | None = None,
    ) -> dict[str, Any]:
        base_url, headers_fn, keyring, resolved = self._resolve_chat_provider(model)
        # The inner call fills `state` as it goes, so a failed call still logs what it got.
        state: dict[str, Any] = {
            "provider": self._provider_label(keyring), "model": resolved,
            "messages": messages, "data": None, "text": None,
        }
        started = time.monotonic()
        error: str | None = None
        try:
            return await self._chat_with_schema_inner(
                messages, response_schema, base_url, headers_fn, keyring, resolved, max_tokens, state,
            )
        except Exception as e:
            error = str(e)[:1000]
            raise
        finally:
            await self._log_call(
                purpose=purpose, log=log, messages=state["messages"], provider=state["provider"],
                model=state["model"], temperature=0.2, max_tokens=max_tokens,
                started=started, data=state["data"], text=state["text"], error=error,
            )

    async def _chat_with_schema_inner(
        self, messages, response_schema, base_url, headers_fn, keyring, resolved, max_tokens, state: dict,
    ) -> dict[str, Any]:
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
        state["messages"] = messages
        allow_empty = keyring is self._self_hosted_keys
        max_attempts = 2
        for attempt in range(max_attempts):
            try:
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
                    state["model"] = self._gemini_model
                    state["provider"] = "gemini"
                    data = await self._api_post(
                        self._gemini_base, "/chat/completions",
                        self._gemini_headers, self._gemini_keys,
                        body, timeout=60, context="chat_with_schema_fallback",
                    )
                    break
                raise
        state["data"] = data
        raw_content = self._extract_chat_content(data).strip()
        state["text"] = raw_content
        if not raw_content:
            raise ValueError("chat_with_schema: LLM returned empty response")
        content = re.sub(r"<thought>.*?</thought>", "", raw_content, flags=re.DOTALL).strip()
        if content.startswith("```"):
            first_nl = content.find("\n")
            content = content[first_nl + 1:] if first_nl != -1 else content[3:]
            if content.endswith("```"):
                content = content[:-3]
            content = content.strip()
        return json.loads(content)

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
            if self._embedding_provider == "self_hosted" and self._self_hosted_fallback and self._or_keys.keys:
                logger.warning("Self-hosted %s failed (%s) — falling back to OpenRouter", context, e)
                return await self._api_post(
                    self._or_base, "/embeddings",
                    self._or_headers, self._or_keys,
                    {"model": self._embedding_model, "input": inputs},
                    timeout=timeout, context=f"{context}_fallback",
                )
            raise

    async def embed_text(self, text: str) -> list[float]:
        data = await self._embed_post([text], timeout=30, context="embed_text")
        if "data" not in data:
            raise ValueError(f"Missing 'data' key: {str(data)[:200]}")
        return data["data"][0]["embedding"]

    async def embed_text_batch(self, texts: list[str]) -> list[list[float]]:
        data = await self._embed_post(texts, timeout=60, context="embed_text_batch")
        if "data" not in data:
            raise ValueError(f"Missing 'data' key: {str(data)[:200]}")
        return [item["embedding"] for item in data["data"]]

    async def embed_images(
        self,
        items: list[dict[str, Any]],
        max_batch_size: int = 5,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        if not items:
            return {"embeddings": [], "skipped": 0, "failed_batches": 0}
        all_embeddings: list[list[float]] = []
        skipped = 0
        failed_batches = 0
        for i in range(0, len(items), max_batch_size):
            batch = items[i:i + max_batch_size]
            batch_num = i // max_batch_size + 1
            try:
                embeds = await self._embed_image_batch(batch)
                all_embeddings.extend(embeds)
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
        if "data" not in data:
            raise ValueError(f"No 'data' in response: {str(data)[:200]}")
        return [item["embedding"] for item in data["data"]]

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
