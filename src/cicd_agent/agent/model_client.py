"""
AI model client — provider-agnostic wrapper for Anthropic, OpenAI and Azure OpenAI.

The client is intentionally thin: it sends a prompt, receives a JSON response, and
returns it. All policy decisions happen in deterministic code — not here.
"""

from __future__ import annotations

import json
from typing import Any

from cicd_agent.config import settings


class ModelClient:
    """Send investigation prompts to the configured model provider."""

    def __init__(self) -> None:
        cfg = settings.model
        self._provider = cfg.provider
        self._model_name = cfg.name
        self._cfg = cfg

        if self._provider == "anthropic":
            self._client = self._build_anthropic()
        elif self._provider == "openai":
            self._client = self._build_openai()
        elif self._provider == "azure":
            self._client = self._build_azure()
        else:
            raise RuntimeError(
                f"MODEL_PROVIDER '{self._provider}' is not supported. "
                "Set it to 'anthropic', 'openai', or 'azure'."
            )

    def _build_anthropic(self) -> Any:
        import anthropic
        if not self._cfg.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        return anthropic.Anthropic(api_key=self._cfg.anthropic_api_key)

    def _build_openai(self) -> Any:
        import openai
        if not self._cfg.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        return openai.OpenAI(api_key=self._cfg.openai_api_key)

    def _build_azure(self) -> Any:
        import openai
        if not self._cfg.azure_openai_api_key:
            raise RuntimeError("AZURE_OPENAI_API_KEY is not set")
        return openai.AzureOpenAI(
            api_key=self._cfg.azure_openai_api_key,
            azure_endpoint=self._cfg.azure_openai_endpoint or "",
            api_version="2024-02-01",
        )

    async def investigate(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """
        Send an investigation prompt to the model and return parsed JSON.

        The model is instructed to respond with a JSON object only.
        If parsing fails, an error dict is returned rather than raising.
        """
        raw = await self._call(system_prompt, user_prompt)
        try:
            # Strip markdown code fences if the model wrapped its response
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                lines = cleaned.split("\n")
                cleaned = "\n".join(lines[1:-1])
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            return {
                "error": f"Model returned non-JSON response: {exc}",
                "raw_response": raw[:500],
            }

    async def _call(self, system_prompt: str, user_prompt: str) -> str:
        if self._provider == "anthropic":
            return await self._call_anthropic(system_prompt, user_prompt)
        return await self._call_openai_compat(system_prompt, user_prompt)

    async def _call_anthropic(self, system_prompt: str, user_prompt: str) -> str:
        import anthropic
        # Anthropic SDK is sync; run in thread pool for async compatibility
        import anyio

        def _sync() -> str:
            message = self._client.messages.create(
                model=self._model_name,
                max_tokens=1024,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
            return message.content[0].text

        return await anyio.to_thread.run_sync(_sync)

    async def _call_openai_compat(self, system_prompt: str, user_prompt: str) -> str:
        import anyio

        model_name = (
            self._cfg.azure_openai_deployment
            if self._provider == "azure"
            else self._model_name
        )

        def _sync() -> str:
            response = self._client.chat.completions.create(
                model=model_name or self._model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                max_tokens=1024,
            )
            return response.choices[0].message.content or ""

        return await anyio.to_thread.run_sync(_sync)
