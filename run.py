import uvicorn

if __name__ == "__main__":
    print("""
⚡ mast-llm-router v0.1.0
Task-Aware Free-Tier & Local LLM Router with Sub-12ms Embedded Caching
Waterfall Chain: Groq -> Gemini -> DeepSeek -> Ollama
Serving on: http://127.0.0.1:8000
----------------------------------------------------------------------
    """)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
