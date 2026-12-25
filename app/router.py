from __future__ import annotations

import os
import time
from typing import Any

import httpx


class ProviderConfig:
    def __init__(
        self,
        name: str,
        base_url: str,
        api_key_env: str,
        default_model: str,
        priority: int,
    ):
        self.name = name
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.default_model = default_model
        self.priority = priority
        self.rate_limited_until = 0.0

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "")

    @property
    def is_available(self) -> bool:
        return time.time() >= self.rate_limited_until

    def mark_rate_limited(self, cooldown_seconds: int = 60) -> None:
        self.rate_limited_until = time.time() + cooldown_seconds


class LLMRouter:
    """
    Cloud-First Waterfall Failover Engine for High-Throughput APIs.
    Priority: Groq -> Gemini -> NVIDIA NIM -> DeepSeek -> OpenRouter
    """

    def __init__(self):
        self.providers: list[ProviderConfig] = [
            ProviderConfig(
                name="groq",
                base_url="https://api.groq.com/openai/v1",
                api_key_env="GROQ_API_KEY",
                default_model="llama-3.3-70b-versatile",
                priority=1,
            ),
            ProviderConfig(
                name="gemini",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_env="GEMINI_API_KEY",
                default_model="gemini-2.5-flash",
                priority=2,
            ),
            ProviderConfig(
                name="nvidia",
                base_url="https://integrate.api.nvidia.com/v1",
                api_key_env="NVIDIA_API_KEY",
                default_model="nvidia/llama-3.3-70b-instruct",
                priority=3,
            ),
            ProviderConfig(
                name="deepseek",
                base_url="https://api.deepseek.com/v1",
                api_key_env="DEEPSEEK_API_KEY",
                default_model="deepseek-chat",
                priority=4,
            ),
            ProviderConfig(
                name="openrouter",
                base_url="https://openrouter.ai/api/v1",
                api_key_env="OPENROUTER_API_KEY",
                default_model="google/gemini-2.5-flash",
                priority=5,
            ),
        ]

    def get_candidate_providers(self) -> list[ProviderConfig]:
        available = [p for p in self.providers if p.is_available]
        available.sort(key=lambda x: x.priority)
        return available

    async def execute_with_fallback(
        self, payload: dict[str, Any], client: httpx.AsyncClient
    ) -> tuple[dict[str, Any], str, float]:
        candidates = self.get_candidate_providers()
        if not candidates:
            self.providers.sort(key=lambda p: p.rate_limited_until)
            candidates = [self.providers[0]]

        last_error: str | None = None

        for provider in candidates:
            if not provider.api_key:
                continue

            headers = {
                "Authorization": f"Bearer {provider.api_key}",
                "Content-Type": "application/json",
            }

            req_payload = payload.copy()
            requested_model = req_payload.get("model")
            if requested_model in ["default", "auto", None]:
                req_payload["model"] = provider.default_model
            elif isinstance(requested_model, str) and requested_model.startswith(f"{provider.name}/"):
                req_payload["model"] = requested_model[len(provider.name) + 1 :]

            start_t = time.perf_counter()
            try:
                response = await client.post(
                    f"{provider.base_url}/chat/completions",
                    headers=headers,
                    json=req_payload,
                    timeout=15.0,
                )

                if response.status_code in [429, 503]:
                    provider.mark_rate_limited(cooldown_seconds=60)
                    last_error = f"{provider.name} rate limited (HTTP {response.status_code})"
                    continue

                if response.status_code == 200:
                    latency = (time.perf_counter() - start_t) * 1000
                    data = response.json()
                    data["_router_metadata"] = {
                        "provider": provider.name,
                        "model": req_payload["model"],
                        "latency_ms": round(latency, 2),
                        "cached": False,
                    }
                    return data, provider.name, latency
                last_error = f"{provider.name} error: {response.text[:120]}"
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                provider.mark_rate_limited(cooldown_seconds=30)
                last_error = f"{provider.name} exception: {exc}"
                continue

        mock_response = {
            "id": f"chatcmpl-sim-{int(time.time())}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "cloud-routing-dryrun",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "No live provider keys active in env (set GROQ_API_KEY, GEMINI_API_KEY, or NVIDIA_API_KEY).",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            "_router_metadata": {
                "provider": "simulation-fallback",
                "last_error": last_error,
                "cached": False,
            },
        }
        return mock_response, "simulation-fallback", 1.0
