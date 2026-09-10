# ⚡ mast-llm-router

> **Task-Aware Free-Tier & Local LLM Router with Sub-12ms Embedded Caching**  
> Never pay for redundant agent tool-calls again. Seamless 429 rate-limit failover across Groq, Gemini Flash, DeepSeek, and local Ollama. Zero Redis. Zero Docker.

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
                    │  ┌────────────────┐  │
                    │  │  L1: In-Memory │──│── Hit? → Return (<1ms, $0.00)
                    │  │  LRU Cache     │  │
                    │  └───────┬────────┘  │
                    │  ┌───────▼────────┐  │
                    │  │  L2: SQLite    │──│── Hit? → Return (<5ms, $0.00)
                    │  │  WAL-Mode DB   │  │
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
| ⚡ **Sub-12ms Cache** | SQLite WAL + in-memory L1. Duplicate prompts return in <1ms at $0.00 cost. |
| 🔄 **Waterfall Failover** | Groq → Gemini → DeepSeek → Ollama. Auto-bypasses 429s with zero drops. |
| ⏰ **Cache TTL** | Configurable expiry (default 1 hour) prevents stale responses. |
| 📊 **Monitoring** | `/health` (uptime, request count) + `/v1/cache/stats` (hit rate, evictions). |
| 🌱 **Auto .env Loading** | Drop a `.env` file — API keys are loaded automatically on startup. |
| 🛡️ **OpenAI Compatible** | Drop-in replacement — just change `base_url` to `localhost:8000`. |

---

## 📊 Benchmark Verification

```text
⚡ [TEST] Benchmarking Embedded Cache Retrieval Latency...
✔ Cache Hit Latency: 0.008 ms (Guaranteed < 12.000 ms)
⚡ [TEST] Verifying Provider Failover Order & Rate Limit Handling...
✔ Auto-failover successfully bypassed 429 rate-limited provider.
⚡ [TEST] Testing /v1/chat/completions endpoint...
✔ API Returned Cached Response in 0.001 ms with $0.03 cost saved!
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
DEEPSEEK_API_KEY=sk-...
```

### 3. Start the Router
```bash
python run.py
# Server runs on http://127.0.0.1:8000
```

### 4. Point Your Code to the Router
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
