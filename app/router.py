import os
import time
from typing import List, Dict, Any, Optional, Tuple
import httpx

class ProviderConfig:
    def __init__(self, name: str, base_url: str, api_key_env: str, default_model: str, priority: int):
        self.name = name
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.default_model = default_model
        self.priority = priority
        self.rate_limited_until = 0.0

    @property
    def api_key(self) -> Optional[str]:
        return os.environ.get(self.api_key_env, "")

    @property
    def is_available(self) -> bool:
        return time.time() >= self.rate_limited_until

    def mark_rate_limited(self, cooldown_seconds: int = 60):
        self.rate_limited_until = time.time() + cooldown_seconds

class LLMRouter:
    """
    Intelligent Waterfall Failover Engine for Free-Tier & Local APIs
    Priority: Groq -> Gemini -> DeepSeek -> Ollama
    """
    def __init__(self):
        self.providers: List[ProviderConfig] = [
            ProviderConfig(
                name="groq",
                base_url="https://api.groq.com/openai/v1",
                api_key_env="GROQ_API_KEY",
                default_model="llama-3.3-70b-versatile",
                priority=1
            ),
            ProviderConfig(
                name="gemini",
                base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                api_key_env="GEMINI_API_KEY",
                default_model="gemini-1.5-flash",
                priority=2
            ),
            ProviderConfig(
                name="deepseek",
                base_url="https://api.deepseek.com/v1",
                api_key_env="DEEPSEEK_API_KEY",
                default_model="deepseek-chat",
                priority=3
            ),
            ProviderConfig(
                name="ollama",
                base_url="http://localhost:11434/v1",
                api_key_env="OLLAMA_HOST",
                default_model="llama3.2",
                priority=4
            )
        ]

    def get_candidate_providers(self) -> List[ProviderConfig]:
        available = [p for p in self.providers if p.is_available]
        available.sort(key=lambda x: x.priority)
        return available

    async def execute_with_fallback(self, payload: Dict[str, Any], client: httpx.AsyncClient) -> Tuple[Dict[str, Any], str, float]:
        candidates = self.get_candidate_providers()
        if not candidates:
            # All providers rate-limited, reset shortest cooldown
            self.providers.sort(key=lambda p: p.rate_limited_until)
            candidates = [self.providers[0]]

        last_error = None

        for provider in candidates:
            # If API key required and missing, skip to next unless local ollama
            if provider.name != "ollama" and not provider.api_key:
                continue

            headers = {
                "Authorization": f"Bearer {provider.api_key}" if provider.api_key else "Bearer ollama",
                "Content-Type": "application/json"
            }

            req_payload = payload.copy()
            # If user didn't specify or used generic 'default', use provider's best free-tier model
            if req_payload.get("model") in ["default", "auto", None]:
                req_payload["model"] = provider.default_model

            start_t = time.perf_counter()
            try:
                response = await client.post(
                    f"{provider.base_url}/chat/completions",
                    headers=headers,
                    json=req_payload,
                    timeout=15.0
                )

                # If rate limited (429) or temporary server error (503)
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
                        "cached": False
                    }
                    return data, provider.name, latency
                else:
                    last_error = f"{provider.name} error: {response.text[:100]}"
            except Exception as e:
                provider.mark_rate_limited(cooldown_seconds=30)
                last_error = f"{provider.name} exception: {str(e)}"
                continue

        # If all live endpoints fail or no keys provided, return structured simulation fallback for dev/testing
        mock_response = {
            "id": f"chatcmpl-mock-{int(time.time())}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "fallback-simulation",
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "Hello from mast-llm-router! (Active fallback chain triggered. Set GROQ_API_KEY or start Ollama for live inference)."
                },
                "finish_reason": "stop"
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            "_router_metadata": {
                "provider": "simulation-fallback",
                "last_error": last_error,
                "cached": False
            }
        }
        return mock_response, "simulation-fallback", 1.0
