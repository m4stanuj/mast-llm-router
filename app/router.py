import os
import math
import time
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urlsplit
import httpx

class ProviderUnavailableError(Exception):
    """No provider returned a usable completion."""


class ProviderConfig:
    def __init__(self, name: str, base_url: str, api_key_env: Optional[str], default_model: str, priority: int):
        self.name = name
        self.base_url = base_url
        self.api_key_env = api_key_env
        self.default_model = os.getenv(f"{name.upper()}_MODEL", "").strip() or default_model
        self.priority = priority
        self.rate_limited_until = 0.0

    @property
    def api_key(self) -> str:
        return os.getenv(self.api_key_env, "").strip() if self.api_key_env else ""

    @property
    def configured(self) -> bool:
        return self.api_key_env is None or bool(self.api_key)

    @property
    def retry_in_seconds(self) -> int:
        return max(0, math.ceil(self.rate_limited_until - time.monotonic()))

    @property
    def is_available(self) -> bool:
        return self.retry_in_seconds == 0

    def mark_rate_limited(self, cooldown_seconds: int = 60):
        self.rate_limited_until = time.monotonic() + cooldown_seconds


def _ollama_base_url() -> str:
    host = os.getenv("OLLAMA_HOST", "").strip() or "http://localhost:11434"
    if "://" not in host:
        host = f"http://{host}"
    try:
        parsed = urlsplit(host)
        port = parsed.port
    except ValueError:
        raise ValueError("OLLAMA_HOST must be an HTTP(S) address with a valid port.") from None
    if (
        parsed.scheme not in {"http", "https"} or not parsed.hostname
        or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment or parsed.path.rstrip("/") not in {"", "/v1"}
        or port == 0
    ):
        raise ValueError("OLLAMA_HOST must be an HTTP(S) host, optionally ending in /v1.")
    return f"{parsed.scheme}://{parsed.netloc}/v1"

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
                base_url=_ollama_base_url(),
                api_key_env=None,
                default_model="llama3.2",
                priority=4
            )
        ]

    def get_candidate_providers(self) -> List[ProviderConfig]:
        available = [p for p in self.providers if p.configured and p.is_available]
        available.sort(key=lambda x: x.priority)
        return available

    async def execute_with_fallback(self, payload: Dict[str, Any], client: httpx.AsyncClient) -> Tuple[Dict[str, Any], str, float]:
        model = payload.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            raise ValueError("Model must be a non-empty string.")
        provider_name, separator, upstream_model = (model or "").partition("/")
        qualified = separator and any(p.name == provider_name for p in self.providers)
        if qualified and not upstream_model.strip():
            raise ValueError("A provider-qualified model must include a model name.")

        for provider in self.get_candidate_providers():
            if qualified and provider.name != provider_name:
                continue

            headers = {
                "Authorization": f"Bearer {provider.api_key}" if provider.api_key else "Bearer ollama",
                "Content-Type": "application/json"
            }

            req_payload = payload.copy()
            if qualified:
                req_payload["model"] = upstream_model
            elif model in {"default", "auto", None}:
                req_payload["model"] = provider.default_model

            start_t = time.perf_counter()
            try:
                response = await client.post(
                    f"{provider.base_url}/chat/completions",
                    headers=headers,
                    json=req_payload,
                    timeout=15.0
                )
            except httpx.RequestError:
                provider.mark_rate_limited(cooldown_seconds=30)
                continue

            if response.status_code in (429, 503):
                provider.mark_rate_limited(cooldown_seconds=60)
            if response.status_code != 200:
                continue

            try:
                data = response.json()
            except ValueError:
                continue
            choices = data.get("choices") if isinstance(data, dict) else None
            if not isinstance(choices, list) or not choices or not all(
                isinstance(choice, dict) and isinstance(choice.get("message"), dict)
                for choice in choices
            ):
                continue

            latency = (time.perf_counter() - start_t) * 1000
            data["_router_metadata"] = {
                "provider": provider.name,
                "model": req_payload["model"],
                "latency_ms": round(latency, 2),
                "cached": False
            }
            return data, provider.name, latency

        raise ProviderUnavailableError
