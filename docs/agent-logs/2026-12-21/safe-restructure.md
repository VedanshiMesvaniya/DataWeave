# Task Log: DataWeave Safe Restructure Plan (Steps 0–8)

Date: 2026-12-21  
Branch: `feat/modify` (branched from `main` at `cdc3a50`, tagged `pre-restructure-cdc3a50`)

## 1. What Was Done
Executed Steps 0 through 8 of `DataWeave Safe Restructure Plan.md` as separate atomic commits on `feat/modify`:
- **Step 0 (`aad8e20`)**: Created `tests/conftest.py` cache cleanup, marked live E2E test with `@pytest.mark.live` (default excluded via `pyproject.toml`), updated `test_provider_fallback.py` to match `config/providers.yaml`, isolated `TestSQLiteQueryPath` and `test_no_fallback_raises_runtime_error` from `.env`, handled structured text MIME fallback in `s01_file_detection.py`, added `.github/workflows/tests.yml`, saved `tests/snapshots/openapi_routes.json` and `tests/snapshots/sql_10_questions.json`, and added `tests/test_restructure_safety_net.py`.
- **Step 1 (`3cc9e66`)**: Moved `sql_dialects.py`, `db_client.py`, `sql_column_registry.py`, and `value_resolver.py` into `src/sql/` (`dialects/`, `executor.py`, `safety/columns.py`, `grounding/values.py`) with `sys.modules` pointers.
- **Step 2 (`bd05212`)**: Split `s12b_sql_retrieval.py` into `src/sql/schema.py`, `src/sql/safety/guard.py`, `src/sql/grounding/glossary.py` (using `CONFIG_DIR`), `src/sql/generation.py`, and `src/sql/retriever.py`, preserving all private/public exports via `sys.modules` pointer.
- **Step 3 (`8b7b8e0`)**: Moved `sql_drift_validator.py` -> `src/sql/safety/drift.py` (with `main()` entrypoint and `parents[3]` repo root) and `schema_ingestion.py` -> `src/sql/schema_sync.py`; updated `.github/workflows/sql-drift-check.yml` to run `python -m src.sql.safety.drift` and updated the pointer to invoke `drift.main()` when run as `__main__`.
- **Step 4 (`c6c92f4`)**: Moved RAG stages `s01`–`s11`, `metadata_store.py`, `ingestion_registry.py`, `ingestion.py`, `folder_ingestion.py`, and `s12_s13_s14_retrieval.py` into `src/rag/` and `src/rag/stages/` with `sys.modules` pointers.
- **Step 5 (`a5c1ac1`)**: Split `src/api/ui.py` into `src/api/ui/` (`__init__.py`, `common.py`, `chats.py`, `messages.py`, `documents.py`, `settings.py`), preserving exact OpenAPI route order, descriptions, and schemas.
- **Step 6 (`27b80b5`)**: Organized `scripts/` into `scripts/sql/` and `scripts/smoke/` (updating parent depth / `sys.path`) and `tests/` into `tests/core/`, `tests/rag/`, `tests/sql/`, and `tests/integration/`.
- **Step 7 (`a6ba5d8`)**: Switched all imports across `src/`, `tests/`, and `scripts/` to the new `src.sql.*` and `src.rag.*` paths and removed all compatibility pointers and the empty `src/stages/` directory.
- **Step 8 (`6359e07`)**: Updated `README.md` and `docs/ARCHITECTURE.md` to match the restructured layout and verified that all documented backend/test/script paths exist and the FastAPI app + SPA + CLI run and link properly.

## 2. Why
To reorganize the flat `src/core/`, `src/stages/`, `src/pipeline/`, `scripts/`, and `tests/` layout into domain-aligned packages (`src/sql/`, `src/rag/`, `src/api/ui/`) without breaking behavior, prompts, SQL execution, OpenAPI schemas, or runtime startup.

## 3. Process Followed
Followed `AGENTS.md` and `gravitas` invariants: read docs and source files before moving, established Step 0 snapshots and test isolation first, applied one move step per commit on `feat/modify`, verified `pytest -q`, drift validation, and `from src.main import app` after each step, and verified live FastAPI endpoints + SPA static serving + CLI.

## 4. Files Inspected
- `DataWeave Safe Restructure Plan.md`, `CLAUDE.md`, `README.md`, `docs/ARCHITECTURE.md`, `docs/DEPLOY.md`, `pyproject.toml`, `.github/workflows/sql-drift-check.yml`
- `src/main.py`, `src/core/config.py`, `src/core/sql_dialects.py`, `src/core/db_client.py`, `src/core/sql_column_registry.py`, `src/core/value_resolver.py`, `src/core/sql_drift_validator.py`, `src/core/ingestion_registry.py`, `src/core/metadata_store.py`, `src/core/query_cache.py`
- `src/stages/s01_file_detection.py`, `src/stages/s10_embeddings.py`, `src/stages/s11_vector_store.py`, `src/stages/s12_s13_s14_retrieval.py`, `src/stages/s12b_sql_retrieval.py`
- `src/pipeline/ingestion.py`, `src/pipeline/folder_ingestion.py`, `src/pipeline/schema_ingestion.py`, `src/api/ui.py`
- `scripts/*`, `tests/*`

## 5. Files Created or Modified
- Created `src/sql/` package tree (`dialects/`, `safety/`, `grounding/`, `executor.py`, `schema.py`, `schema_sync.py`, `generation.py`, `retriever.py`)
- Created `src/rag/` package tree (`stages/s01..s11`, `metadata_store.py`, `ingestion_registry.py`, `ingestion.py`, `folder_ingestion.py`, `retrieval.py`)
- Replaced `src/api/ui.py` with `src/api/ui/` (`__init__.py`, `common.py`, `chats.py`, `messages.py`, `documents.py`, `settings.py`)
- Reorganized `scripts/` into `scripts/sql/` and `scripts/smoke/` and `tests/` into `tests/core/`, `tests/rag/`, `tests/sql/`, `tests/integration/`
- Added `.github/workflows/tests.yml`, `tests/conftest.py`, `tests/snapshots/openapi_routes.json`, `tests/snapshots/sql_10_questions.json`, `tests/integration/test_restructure_safety_net.py`
- Updated `pyproject.toml`, `.gitignore`, `.github/workflows/sql-drift-check.yml`, `README.md`, `docs/ARCHITECTURE.md`
- Removed all temporary `sys.modules` pointer modules and `src/stages/`

## 6. Commands Executed
- `.\.venv\Scripts\python.exe -m pytest -q` (run before restructure and after every step 0–8)
- `.\.venv\Scripts\python.exe -m src.core.sql_drift_validator` (Steps 0–3) and `.\.venv\Scripts\python.exe -m src.sql.safety.drift` (Steps 3–8)
- Temporary broken-glossary exit-code verification on both drift entrypoints (Step 3)
- `.\.venv\Scripts\python.exe -c "from src.main import app; print('app ok')"` (Steps 0–8)
- `.\.venv\Scripts\python.exe` script path/import checks across all 7 scripts under `scripts/` (Step 6)
- FastAPI `TestClient(app)` endpoint + SPA + path-traversal probe and `.\.venv\Scripts\python.exe -m src.cli --help` (Step 8)
- `git checkout -B feat/modify main`, `git tag -f pre-restructure-cdc3a50 main`, per-step `git add` & `git commit`

## 7. Virtual Environment Used
`D:\Projects_On_Run\DataWeave\.venv\Scripts\python.exe`

## 8. Implementation Approach & Rationale
- Used `sys.modules[__name__] = <new_module>` pointers during Steps 1–6 so every step kept all imports, private symbols, class-level caches, and monkeypatch targets singular and working until Step 7 removed them atomically.
- Preserved `drift.main()` invocation in `sql_drift_validator.py` when run as `__main__`, and used `Path(__file__).resolve().parents[3]` in `src/sql/safety/drift.py` so the lightweight `sql-drift-check.yml` CI job (which only installs `sqlglot`) does not fail importing `pydantic_settings`.
- Preserved exact FastAPI router registration order and endpoint docstrings in `src/api/ui/` so `app.openapi()` matched the Step 0 snapshot byte-for-byte.

## 9. Supporting Evidence
- `tests/integration/test_restructure_safety_net.py`: exact equality on `app.openapi()` routes/paths/schemas, non-empty glossary/relationships loaders, and exact equality on system/user prompts, SQL status, and formatted output for 10 SQL questions.
- Broken-glossary test returned `new_exit: 1 old_exit: 1` for `src.sql.safety.drift` and `src.core.sql_drift_validator`.
- `TestClient(app)` returned HTTP 200 on `/`, `/api/health`, `/api/overview`, `/api/chats`, `/api/documents`, `/api/providers`, `/api/providers/usage`, `/api/pipeline/metrics`, `/api/settings`, `/openapi.json`, and `POST`/`DELETE /api/chats`.

## 10. Tests Executed & Results
- Baseline on `main` (`cdc3a50`): `8 failed, 240 passed, 3 skipped` (due to `.env` `DB_ENGINE=mysql`, `.env` API keys in `test_no_fallback_raises_runtime_error`, Windows libmagic CSV MIME, outdated provider test, and offline E2E live test).
- After Step 0 and after every step through Step 8: `250 passed, 3 skipped, 1 deselected` (`-m 'not live'`).
- Drift check (`.\.venv\Scripts\python.exe -m src.sql.safety.drift`): `OK: Zero drift detected in glossary and relationships!`.

## 11. Git Operations & Commit Hashes
- Tag at starting commit: `pre-restructure-cdc3a50` -> `cdc3a50`
- Branch: `feat/modify`
- Commits:
  - `6fcf1b8`: `chore: ignore local agent skills, lockfile, and AGENTS.md`
  - `aad8e20`: `test: establish Step 0 safety net and fix baseline test isolation`
  - `3cc9e66`: `refactor(sql): move dialects, executor, column registry, and value resolver into src/sql`
  - `bd05212`: `refactor(sql): split s12b_sql_retrieval into schema, guard, glossary, generation, and retriever`
  - `8b7b8e0`: `refactor(sql): move drift validator and schema sync into src/sql`
  - `c6c92f4`: `refactor(rag): move ingestion, registry, retrieval, and stages s01-s11 into src/rag`
  - `a5c1ac1`: `refactor(api): split ui.py into topic modules under src/api/ui`
  - `27b80b5`: `refactor: organize scripts and tests into topic subfolders`
  - `a6ba5d8`: `refactor: switch all imports to new package paths and remove pointers`
  - `6359e07`: `docs: update README and ARCHITECTURE paths to match restructured layout`

## 12. Remaining Issues / Limitations
- **Live external services & uvicorn port binding**: Inside the offline sandbox, `test_full_pipeline_e2e_indepth` (`@pytest.mark.live`), live MySQL (`MYSQL_TEST_HOST` not set, 3 skipped in `test_sql_dialects.py`), and external Qdrant/LLM/voice transcription calls were not executed against live APIs. Binding a local uvicorn socket inside the Windows sandbox also stalled, so live HTTP verification was performed via FastAPI `TestClient(app)` with `qdrant_url=""`.
- **Pre-existing repo items noted in plan**: `render.yaml` / `docs/DEPLOY.md` reference a `Dockerfile` that does not exist on `main`, and `requirements.txt` remains minimal (use `pip install -e .`). Left untouched per plan rules.
- **Untracked plan file**: `DataWeave Safe Restructure Plan.md` remains untracked in the workspace root.
- **Branch merge**: Changes are committed on `feat/modify`; `main` has not been merged yet per plan ("Merge into `main` only after all steps pass and the manual test is done").
