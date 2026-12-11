# Security Policy

## Threat Model & Design Guarantees

Cassette is a local-only, single-process Python system designed around verifiable storage and minimal trust surfaces:

- **Every read is verified:** Every object stored on the external cartridge is addressed by its BLAKE3 digest and verified on read. Corrupted or truncated extents fail explicitly with typed errors rather than silently degrading output.
- **Crash-safe durable commits:** Every training update follows a fixed commit order (`write → readback hash → F_FULLFSYNC → root → atomic pointer → F_FULLFSYNC`).
- **No telemetry or outbound background traffic:** Cassette contacts model registries only when explicitly invoked by a CLI command (`models`, `connect`, `select-model`, `go`, `qualify`, `headers`).
- **Localhost-only serving:** `cassette serve` binds to `127.0.0.1` by default for local Ollama client requests.
- **Masked credentials:** Source tokens are never printed to stdout/stderr or recorded in operation logs.

## Supported Versions

| Version | Supported |
|---|---|
| `0.1.x` | Yes |

## Reporting a Vulnerability

If you discover a security issue—such as a digest-verification bypass, path traversal outside a cartridge root, credential leakage, or template-sandbox escape in Jinja2 chat template evaluation—please report it privately rather than opening a public issue:

1. Use **GitHub Security Advisories** (`Security` → `Report a vulnerability`) on [recluse-studio/cassette](https://github.com/recluse-studio/cassette/security/advisories/new).
2. Include a minimal reproduction, affected commit SHA, macOS version, and the exact error or unexpected behavior observed.

We aim to acknowledge reports within 72 hours and publish a fix with attribution once verified.
