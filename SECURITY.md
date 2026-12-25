# Security Policy — `mast-llm-router`

## Supported Versions

Security fixes are applied directly to the default branch of `m4stanuj/mast-llm-router`.

| Version / Branch | Supported |
| --- | --- |
| Default branch (`main`) | Yes |
| Older snapshots | No |

## Scope & Operational Safety

- Provider keys (OpenAI, Gemini, NVIDIA NIM, OpenRouter, etc.) must stay in environment variables or local secret stores, never in tracked source or logs.
- Report routing bypasses, SSRF, or cache/key leakage privately.

## Reporting a Vulnerability

Please **do not** open a public GitHub Issue for sensitive security vulnerabilities, exposed credentials, or exploit paths.

Instead, report privately to:

- **Email:** `m4stanuj@gmail.com`
- **Subject:** `[SECURITY] m4stanuj/mast-llm-router - <short summary>`

Include steps to reproduce, affected files/commit, and potential impact. You will receive an acknowledgement as soon as possible.
