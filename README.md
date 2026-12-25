# ⚡ mast-llm-router

> **Zero-Infra OpenAI-Compatible Waterfall Gateway with L1/L2 Embedded Caching**  
> Eliminate redundant API calls and survive provider `HTTP 429` rate limits automatically. Two-tier embedded cache (In-Memory LRU + SQLite WAL) with 5-provider failover (`Groq -> Gemini -> NVIDIA NIM -> DeepSeek -> OpenRouter`). Zero Redis. Zero Docker.

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![CI](https://github.com/m4stanuj/mast-llm-router/actions/workflows/ci.yml/badge.svg)](https://github.com/m4stanuj/mast-llm-router/actions)

<div align="center">
  <img src="assets/router-waterfall-demo.gif" alt="MAST LLM Router L1/L2 Cache & Waterfall Failover Flow" width="95%" />
</div>

---

## 💥 The Problem
Building autonomous multi-agent loops drains budgets and triggers free-tier rate limits quickly:
1. **Redundant Agent Loops:** Identical tool calls and repeated prompts hit upstream providers unnecessarily.
2. **Brittle Cloud APIs:** Rate-limit responses (`HTTP 429`) mid-execution break naive single-provider clients.
3. **Heavy Infrastructure Overhead:** Running Redis + Docker sidecars just for prompt caching adds operational weight for local workflows.

---

## 🚀 The Solution: `mast-llm-router`
`mast-llm-router` is a drop-in OpenAI-compatible FastAPI proxy (`http://127.0.0.1:8000/v1`) built for local developer setups and lightweight agent swarms.

---

## 🏗️ Architecture

<div align="center">
  <img src="assets/router-architecture.svg" alt="MAST LLM Router Architecture" width="95%" />
</div>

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
                    │  ┌────────────────┐  │
                    │  │  L1: In-Memory │──│── Hit? → Return (<1ms)
                    │  │  LRU Cache     │  │
                    │  └───────┬────────┘  │
                    │  ┌───────▼────────┐  │
                    │  │  L2: SQLite    │──│── Hit? → Return & Promote to L1
                    │  │  WAL-Mode DB   │  │
                    │  └───────┬────────┘  │
                    │          │ Miss       │
                    │  ┌───────▼────────┐  │
                    │  │  Waterfall     │  │
                    │  │  Failover      │  │
                    │  └───────┬────────┘  │
                    └──────────┼───────────┘
      ┌───────────┬────────────┼────────────┬────────────┐
      ▼           ▼            ▼            ▼            ▼
  ┌───────┐  ┌─────────┐  ┌──────────┐ ┌──────────┐ ┌───────────┐
  │ Groq  │  │ Gemini  │  │NVIDIA NIM│ │ DeepSeek │ │OpenRouter │
  │ (P1)  │  │  (P2)   │  │   (P3)   │ │   (P4)   │ │   (P5)    │
  └───────┘  └─────────┘  └──────────┘ └──────────┘ └───────────┘
```

---

## ✨ Features

| Feature | Description |
|:---|:---|
| ⚡ **Two-Tier Cache** | Normalized SHA-256 lookup across In-Memory L1 LRU and persistent SQLite WAL (L2). |
| 🔄 **5-Provider Waterfall** | `Groq -> Gemini -> NVIDIA NIM -> DeepSeek -> OpenRouter` with 60s 429 cooldown tracking. |
| ⏰ **TTL Expiration** | Configurable expiry (default 1 hour) evicts stale entries automatically. |
| 📊 **Monitoring** | `/health` (uptime, request count, provider status), `/v1/models`, and `/v1/cache/stats`. |
| 🌱 **Auto `.env` Loading** | Reads `GROQ_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`. |
| 🛡️ **OpenAI Compatible** | Drop-in replacement — point `base_url` to `http://127.0.0.1:8000/v1`. |

---

## 📊 Sample Test Verification Output

```text
pytest tests/test_router.py -v
✔ Embedded L1/L2 cache latency & TTL expiry verified
✔ Priority-ordered 429 cooldown failover verified (Groq -> Gemini -> NVIDIA NIM -> DeepSeek -> OpenRouter)
✔ /v1/chat/completions, /health, /v1/models & /v1/cache/stats verified locally
```

---

## 🛠️ Quickstart

### 1. Installation
```bash
git clone https://github.com/m4stanuj/mast-llm-router.git
cd mast-llm-router
pip install -r requirements.txt
```

### 2. Configure Environment (Optional)
Create a `.env` file:
```env
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...
NVIDIA_API_KEY=nvapi-...
DEEPSEEK_API_KEY=sk-...
OPENROUTER_API_KEY=sk-or-...
```

### 3. Run the Offline Quickstart Demo

Try prompt compression, `/v1/chat/completions`, L1/L2 cache hits, and `/v1/cache/stats` without any API keys:

```bash
python demos/quickstart_demo.py
```

### 4. Start the Router
```bash
python run.py
# Server runs on http://127.0.0.1:8000
```

### 5. Point Your Code to the Router
In any OpenAI-compatible SDK (Python, TypeScript, LangChain, Cursor):
```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="anything"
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
| `/v1/chat/completions` | POST | OpenAI-compatible chat completion with auto-routing |
| `/v1/models` | GET | List available models across all providers |
| `/v1/cache/stats` | GET | Cache hit rate, evictions, L1 size, TTL config |
| `/health` | GET | Service health, uptime, request count, provider status |

---

## 🤝 Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines.

---

## 👤 Author & License
Developed by **Anuj ([@m4stanuj](https://github.com/m4stanuj))**  
Licensed under the **MIT License**.

### Deployment security

For trusted single-tenant deployments, set `MAST_ROUTER_API_KEY` to a strong random secret and pass `Authorization: Bearer <token>` to `/v1/` endpoints (or use it as the OpenAI-compatible client's API key). Without this setting, the API retains local-development behavior and must stay on loopback. Keep `/health` private or restrict it at the reverse proxy because it exposes operational metadata. Do not expose the router directly to the internet; use TLS, network restrictions and rate limits. The response cache is shared and does not provide tenant isolation. Do not use it across mutually untrusted users.
