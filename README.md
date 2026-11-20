# ⚡ mast-llm-router

> **Task-aware free-tier and local LLM router with optional in-memory caching**
>
> Failover across Groq, Gemini Flash, DeepSeek, and local Ollama. Zero Redis. Zero Docker.

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![CI](https://github.com/m4stanuj/mast-llm-router/actions/workflows/ci.yml/badge.svg)](https://github.com/m4stanuj/mast-llm-router/actions)

---

## 💥 The Problem
Building autonomous multi-agent swarms (CrewAI, LangGraph, AutoGen) drains your wallet and hits API rate limits in minutes:
1. **Redundant Agent Loops:** Agents repeatedly call tools or evaluate similar steps, incurring \$0.03+ per turn on paid models.
2. **Brittle Cloud APIs:** Free tiers on Groq or Cerebras return `HTTP 429 (Too Many Requests)` mid-agent execution, crashing the whole workflow.
3. **Heavy Alternatives:** Existing gateways (like LiteLLM proxy) require running Redis, Docker containers, and complex microservices.

---

## 🚀 The Solution: `mast-llm-router`
`mast-llm-router` is a zero-infra drop-in OpenAI-compatible proxy (`http://localhost:8000/v1`) designed specifically for solo builders and indie hackers.

---

## 🏗️ Architecture

```
                    ┌──────────────────────┐
                    │  Your App / Agent    │
                    │  (OpenAI SDK)        │
                    └──────────┬───────────┘
                               │ POST /v1/chat/completions
                    ┌──────────▼───────────┐
                    │   mast-llm-router    │
                    │   FastAPI Gateway    │
                    ├──────────────────────┤
                    │  │ Bearer auth    │  │
                    │  ┌───────▼────────┐  │
                    │  │ In-memory      │──│── Hit → Return cached completion
                    │  │ cache (opt-in) │  │
                    │  └───────┬────────┘  │
                    │          │ Miss       │
                    │  ┌───────▼────────┐  │
                    │  │  Waterfall     │  │
                    │  │  Failover      │  │
                    │  └───────┬────────┘  │
                    └──────────┼───────────┘
          ┌────────────┬───────┼───────┬────────────┐
          ▼            ▼       ▼       ▼            ▼
    ┌──────────┐ ┌──────────┐ ┌────────┐ ┌──────────┐
    │  Groq    │ │  Gemini  │ │DeepSeek│ │  Ollama  │
    │  (P1)    │ │  Flash   │ │  (P3)  │ │ (Local)  │
    │  Free    │ │  (P2)    │ │  Cheap │ │ Offline  │
    └──────────┘ └──────────┘ └────────┘ └──────────┘
```

---

## ✨ Features

| Feature | Description |
|:---|:---|
| ⚡ **Opt-In Cache** | Keeps exact-match completions in process memory with a one-hour lookup expiry. |
| 🔄 **Waterfall Failover** | Groq → Gemini → DeepSeek → Ollama. Returns HTTP 503 if no provider completes the request. |
| 📊 **Monitoring** | Public `/health` for liveness and authenticated `/v1/cache/stats` for cache metrics. |
| 🌱 **Auto .env Loading** | Drop a `.env` file — API keys are loaded automatically on startup. |
| 🛡️ **OpenAI-Compatible Chat** | Non-streaming API at `http://127.0.0.1:8000/v1` with a router bearer token. |

---

## 📊 Local Verification

```bash
python tests/test_router.py
```

The tests use HTTP fixtures for all provider requests.

---

## 🛠️ Quickstart

### 1. Installation
```bash
git clone https://github.com/m4stanuj/mast-llm-router.git
cd mast-llm-router
pip install -r requirements.txt
```

### 2. Configure Environment

Generate a router token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
Set it in `.env` as `ROUTER_API_KEY` and supply credentials for any cloud providers you use. Local Ollama can run at `http://localhost:11434`.

```env
ROUTER_API_KEY=<generated-router-token>
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...
DEEPSEEK_API_KEY=sk-...
```

Every `/v1` endpoint requires `Authorization: Bearer <router-token>`. Missing or incorrect credentials return HTTP 401 when a router token is configured. If the server starts without a token, these endpoints return HTTP 503.

Caching is off by default. Set `ROUTER_CACHE_ENABLED=true` only if all holders of the shared router token can reuse identical requests. The cache keys on the full JSON request, including messages, tools, and generation options. Completions remain in memory and clear at restart. This release leaves any legacy `cache.db` and related SQLite files from previous releases on disk for the operator to manage.

### 3. Start the Router

The provider fallback chain has a 25-second request deadline. Set `ROUTER_TIMEOUT_SECONDS` to change it. A request that exhausts this deadline receives HTTP 504.
```bash
python run.py
# Server runs on http://127.0.0.1:8000
```

### 4. Point Your Code to the Router

Set `ROUTER_API_KEY` in your client application's environment to the same token. Use it as the API key in an OpenAI-compatible SDK.

```python
import os

from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key=os.environ["ROUTER_API_KEY"],
)

response = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Analyze this code snippet..."}]
)
print(response.choices[0].message.content)
```

---

## 📡 API Reference

| Endpoint | Method | Description |
|:---|:---|:---|
| `/v1/chat/completions` | POST | Authenticated, non-streaming chat completion with auto-routing |
| `/v1/models` | GET | Authenticated list of configured model identifiers |
| `/v1/providers` | GET | Authenticated configuration and cooldown status without upstream probes |
| `/v1/cache/stats` | GET | Cache hit rate, evictions, L1 size, TTL config |
| `/health` | GET | Public process liveness |

Use `auto` for provider fallback, or pass a listed `provider/model` to stay on that provider. Use `GROQ_MODEL`, `GEMINI_MODEL`, `DEEPSEEK_MODEL`, and `OLLAMA_MODEL` to set defaults that are available to your account or installed locally. Set `OLLAMA_HOST` when your Ollama server uses a different address. The default is `http://localhost:11434/v1`.

---

## 🤝 Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

---

## 👤 Author & License
Developed by **Anuj ([@m4stanuj](https://github.com/m4stanuj))**  
Licensed under the **MIT License**.
