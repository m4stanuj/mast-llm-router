# Contributing to mast-llm-router

Thanks for your interest in contributing! ⚡

## Getting Started
1. Fork the repository
2. Clone your fork: `git clone https://github.com/YOUR_USERNAME/mast-llm-router.git`
3. Create a feature branch: `git checkout -b feat/my-feature`
4. Install dependencies: `pip install -r requirements.txt`
5. Run tests: `python tests/test_router.py`
6. Commit with conventional commits: `git commit -m "feat: add new feature"`
7. Push and create a Pull Request

## Development Setup
```bash
pip install -r requirements.txt
python run.py                     # Start dev server
python tests/test_router.py       # Run test suite
```

## Code Standards
- **Minimal dependencies** — FastAPI, uvicorn, httpx only
- Type hints on all function signatures
- Docstrings for classes and public methods
- All new features must include tests

## Adding a New Provider
1. Add a `ProviderConfig` entry in `app/router.py`
2. Set the correct `base_url`, `api_key_env`, and `default_model`
3. Test with `python tests/test_router.py`

## Commit Convention
We follow [Conventional Commits](https://www.conventionalcommits.org/):
- `feat:` — New feature
- `fix:` — Bug fix
- `docs:` — Documentation only
- `chore:` — Maintenance tasks
