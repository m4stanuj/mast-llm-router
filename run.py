import os
import uvicorn

def load_dotenv(path: str = ".env"):
    """Lightweight .env loader — zero external dependencies."""
    env_path = os.path.join(os.path.dirname(__file__), path)
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            eq = line.find("=")
            if eq > 0:
                key = line[:eq].strip()
                val = line[eq + 1:].strip()
                if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                    val = val[1:-1]
                os.environ.setdefault(key, val)

if __name__ == "__main__":
    load_dotenv()
    print("""
⚡ mast-llm-router v0.1.0
Free-tier and local LLM router with optional in-memory caching
Waterfall Chain: Groq -> Gemini -> DeepSeek -> Ollama
Endpoints:
  POST /v1/chat/completions   (OpenAI-compatible)
  GET  /v1/models             (Configured model IDs)
  GET  /v1/providers          (Configuration and cooldown status)
  GET  /v1/cache/stats         (Cache monitoring)
  GET  /health                (Process liveness)
Serving on: http://127.0.0.1:8000
----------------------------------------------------------------------
    """)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
