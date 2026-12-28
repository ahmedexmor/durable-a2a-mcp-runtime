# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.2.x` | Yes |
| `0.1.x` | Security fixes only |

## Reporting a Vulnerability

Do not open public issues for suspected security vulnerabilities.

Send a concise report to `ahmedkof2@gmail.com` with:

1. Affected module and version (`durable-a2a-mcp-runtime`)
2. Minimal reproduction steps
3. Expected vs. actual security boundary behavior

## Design Boundaries

- Core runtime uses Python standard library only (`sqlite3`, `json`, `hashlib`, `threading`).
- Static analysis (`bandit -q -r src`) runs in CI on every push and pull request.
- The hash-chained JSONL audit trail provides tamper *detection* (`verify_chain()`), not hardware immutability against an attacker who rewrites the entire file from genesis.
