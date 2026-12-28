# Contributing

Contributions are welcome! Please keep changes focused, typed, and zero-dependency for runtime modules.

## Local Setup

```bash
python -m pip install -e ".[dev]"
pytest -v
bandit -q -r src
python benchmarks/chaos_sweep.py
```

## Guidelines

1. Keep every Python module under `350` LOC (target) with explicit type hints.
2. Add offline `pytest` coverage for every new runtime guarantee or CLI command.
3. Never commit API keys, `.db`/`.db-wal` files, or `.jsonl` runtime logs.
4. Keep documentation, `README.md` benchmark tables, and `CHANGELOG.md` synchronized with real measured output.
5. License: all contributions are licensed under Apache-2.0.
