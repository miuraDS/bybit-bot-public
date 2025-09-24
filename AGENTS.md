# Repository Guidelines

## Project Structure & Module Organization
- Source code lives in `src/bybit_bot/`. The primary entry point is `runner.py`; API wrappers sit under `clients/`, and trading strategy modules under `strategy/`.
- Configuration and container assets are stored in `config/`, `docker/`, and `.devcontainer/`.
- Runtime data (Parquet logs, snapshot backups) resides in `data/`, while textual logs accumulate in `logs/`. Keep these directories out of git commits.
- Research notebooks remain in `notebooks/`; treat them as reference unless updating experiments.

## Build, Test, and Development Commands
- Install dependencies: `pip install -r requirements.txt`.
- Local execution: set `PYTHONPATH=src` then run `python -m bybit_bot.runner` from the repo root.
- Docker workflow: `docker compose -f docker/docker-compose.yml up --build` builds and runs the bot with volume mounts for `data/` and `logs/`.
- Quick syntax check before pushing: `python -m compileall src/bybit_bot`.

## Coding Style & Naming Conventions
- Follow PEP 8 with 4-space indentation. Use snake_case for functions/variables and PascalCase for classes.
- Shared data models belong in `bybit_bot.models`; API concerns in `bybit_bot.clients`; strategy logic in `bybit_bot.strategy`. Avoid cross-layer imports.
- Format code with `black src` and organize imports via `isort src` prior to committing.

## Testing Guidelines
- Tests should live under `tests/` mirroring the `src/bybit_bot` layout. Use `pytest` and name files `test_<module>.py`.
- Add regression coverage for new behaviors. Run `pytest -q` locally and document results in PRs.

## Commit & Pull Request Guidelines
- Write concise, present-tense commit messages (e.g., `Add Bybit client wallet helper`). Group related changes per commit.
- Pull requests must summarize changes, list verification steps (`pytest`, manual run, etc.), and link issues (`Closes #123`). Include screenshots or logs when behavior changes are user-visible.
- Keep PR scope focused—separate refactors from feature work unless tightly coupled.

## Security & Configuration Tips
- Never commit `.env`; keep secrets in `config/env/.env` and load them via environment variables or `docker-compose`.
- Treat files in `data/` and `logs/` as sensitive trading artifacts. Do not upload them to reviews or external trackers.
