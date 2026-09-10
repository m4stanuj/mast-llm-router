# ⚡ mast-llm-router

> **Task-Aware Free-Tier & Local LLM Router with Sub-12ms Embedded Caching**  
> Never pay for redundant agent tool-calls again. Seamless 429 rate-limit failover across Groq, Gemini Flash, DeepSeek, and local Ollama. Zero Redis. Zero Docker.

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

---

## 💥 The Problem
Building autonomous multi-agent swarms (CrewAI, LangGraph, AutoGen) drains your wallet and hits API rate limits in minutes:
1. **Redundant Agent Loops:** Agents repeatedly call tools or evaluate similar steps, incurring \$0.03+ per turn on paid models.
2. **Brittle Cloud APIs:** Free tiers on Groq or Cerebras return `HTTP 429 (Too Many Requests)` mid-agent execution, crashing the whole workflow.
3. **Heavy Alternatives:** Existing gateways (like LiteLLM proxy) require running Redis, Docker containers, and complex microservices.

---

## 🚀 The Solution: `mast-llm-router`
`mast-llm-router` is a zero-infra drop-in OpenAI-compatible proxy (`http://localhost:8000/v1`) designed specifically for solo builders and indie hackers:

* ⚡ **Sub-12ms Embedded Cache:** Zero-Redis architecture using SQLite WAL-mode + in-memory L1 cache. Duplicate prompts return in `< 1ms` at **\$0.00 cost**.
* 🔄 **Zero-Downtime Waterfall Failover:**
  1. **Tier 1:** Groq (Llama 3.3 70B — ultra fast, free quota)
  2. **Tier 2:** Google Gemini 1.5/2.0 Flash (massive context, generous free RPM)
  3. **Tier 3:** DeepSeek (cheap reasoning fallback)
  4. **Tier 4:** Ollama (localhost offline fail-safe)
* 🛡️ **Instant 429 Bypass:** When a provider is rate-limited, the router dynamically routes the turn to the next available model with zero dropped tokens.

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
pip install fastapi uvicorn httpx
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

## 👤 Author & License
Developed by **Anuj ([@m4stanuj](https://github.com/m4stanuj))**  
Licensed under the **MIT License**.
