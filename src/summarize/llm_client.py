"""Unified async LLM client supporting Gemini and OpenAI-compatible APIs."""

import asyncio
import json
import logging
from typing import Any, Dict, Optional

import httpx

from src.config import settings

logger = logging.getLogger(__name__)


class MissingAPIKeyError(RuntimeError):
    """Raised when LLM_API_KEY is not configured."""


class LLMClient:
    """Async JSON-mode LLM client with retries and provider abstraction."""

    def __init__(
        self,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        self.provider = (provider or settings.llm_provider).lower().strip()
        self.api_key = api_key or settings.llm_api_key
        self.model = model or settings.llm_model
        self.base_url = base_url or settings.llm_base_url

    def _resolve_openai_url(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/") + "/chat/completions"
        if self.provider == "groq":
            return "https://api.groq.com/openai/v1/chat/completions"
        if self.provider == "openrouter":
            return "https://openrouter.ai/api/v1/chat/completions"
        return "https://api.openai.com/v1/chat/completions"

    async def generate_json(
        self, system_prompt: str, user_prompt: str, temperature: float = 0.1
    ) -> Dict[str, Any]:
        """Call the configured LLM provider and return parsed JSON."""
        if not self.api_key or self.api_key == "your_api_key_here":
            raise MissingAPIKeyError(
                "LLM_API_KEY is not set. Add it to your .env file or environment."
            )

        last_err: Optional[Exception] = None
        for attempt in range(4):
            try:
                if self.provider == "gemini":
                    raw = await self._call_gemini(system_prompt, user_prompt, temperature)
                else:
                    raw = await self._call_openai_compat(
                        system_prompt, user_prompt, temperature
                    )
                return self._parse_json_response(raw)
            except (httpx.HTTPStatusError, httpx.RequestError, ValueError) as exc:
                last_err = exc
                wait = 2 ** attempt
                logger.warning(
                    "LLM call failed (attempt %d/4): %s. Retrying in %ds...",
                    attempt + 1,
                    exc,
                    wait,
                )
                await asyncio.sleep(wait)

        raise RuntimeError(f"LLM call failed after 4 attempts: {last_err}")

    async def _call_gemini(
        self, system_prompt: str, user_prompt: str, temperature: float
    ) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            raise ValueError(f"Empty Gemini response: {data}")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)

    async def _call_openai_compat(
        self, system_prompt: str, user_prompt: str, temperature: float
    ) -> str:
        url = self._resolve_openai_url()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"]

    @staticmethod
    def _parse_json_response(raw: str) -> Dict[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            # Strip markdown code fences if a provider includes them
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return json.loads(text)
