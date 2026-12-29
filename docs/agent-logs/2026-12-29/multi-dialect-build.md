# Multi-Dialect Build Activity Log

Date: 2026-12-29
Branch: `feat/modify`
Base tag: `pre-multidialect-ed67ca1` (`ed67ca1`)
Virtual environment: `D:\Projects_On_Run\DataWeave\.venv\Scripts\python.exe` (Python 3.12.10)

## 1. What Was Done
Executed the approved implementation plan for `DataWeave Multi-Dialect Build Plan.md` across atomic commits (Steps 0–14):

| Step | Commit | Summary |
| --- | --- | --- |
| 0 | `b39586e` | Tagged `pre-multidialect-ed67ca1`, pinned `sqlglot>=30,<31` in `pyproject.toml`, `requirements.txt`, and `.github/workflows/sql-drift-check.yml`. |
| 1 | `7e13f0c` | Added `src/sql/safety/rewrite.py` (`LIMIT` / negative `LIMIT` / `FETCH` clamping), `fetchmany` cap in `executor.py`, full-AST structural & system-schema blocking in `guard.py`, SQLGlot DDL parser in `columns.py`, and `tests/sql/test_safety_gaps.py`. |
| 2 | `6a87459` | Added `src/sql/context.py` (`DatabaseContext`, `DatabasePolicy`, `DEFAULT_DB_ID`), keyed schema/column/value/result/chat retrieval caches by `db_id`, added `tests/sql/test_db_context_isolation.py`. |
| 3 | `54ee40b` | Parameterized `src/sql/grounding/glossary.py` by `(db_id, knowledge_dir)`, split `_OUTPUT_READABILITY_RULES` into `HEAD`/`ERP`/`TAIL` (byte-exact for `default`), verified `sql_10_questions.json` unchanged, added `tests/sql/test_knowledge_separation.py`. |
| 4 | `3b1323a` | Split dialect profiles into `src/sql/dialects/{base,sqlite,mysql,postgres,mssql,oracle}.py`, enforced explicit function rules validation, kept `postgres`/`mssql`/`oracle` at `enabled=False`, switched `values.py` quoting to SQLGlot `exp.to_identifier()`. |
| 5 | `8cccc45` | Probed SQLGlot 30.12 AST shapes, added canonical allowlists for `postgres`/`mssql`/`oracle`, implemented strict allowlist mode in `guard.py` (blocks unapproved functions, `exp.Dot` callables, cross-DB `Table.catalog`, `@` DB links, `NEXTVAL`/`CURRVAL`), logged refusals, added 70 tests in `tests/sql/test_strict_guard.py`. |
| 6 | `07c1a7f` | Installed `sqlalchemy[asyncio]>=2.0` (`2.1.10`) + `greenlet 3.5.6`, added core deps and optional extras in `pyproject.toml`, added `src/sql/engine_factory.py` (`URL.create`, SQLite URI `mode=ro` `async_creator` `#`-safe, `exec_driver_sql` with `no_parameters=True`, `mappings().fetchmany()`, pool disposal, secret scrubbing, non-retryable error classification), `src/sql/introspection.py`, `ColumnRegistry.from_snapshot()`, and `tests/sql/test_engine_factory.py`. |
| 7 | `f91eb6f` | Added `db_secret_key`/`db_admin_token` to `config.py`, `src/sql/secrets.py` (Fernet), `src/sql/registry.py` (`data/connections.json` locked, `^[a-z0-9_-]{1,64}$`, reserved `default`, SQLite containment in `data/databases/`), `src/api/security.py` (`X-Admin-Token`, fail closed `503`/`403`), `src/api/databases.py` (6 routes), updated `tests/core/test_data_dir_hygiene.py`, intentionally updated `tests/snapshots/openapi_routes.json`, added `tests/sql/test_databases_api.py`. |
| 8 | `36936b5` | Added optional `db_id` to `QueryRequest`, `ChatCreate`, and `SendMessage`; persisted `db_id` on chats (legacy chats default to `default`); required `X-Admin-Token` for non-default `db_id` and returned `404` for unknown `db_id`; surfaced scrubbed DB errors for saved DBs; intentionally updated `openapi_routes.json`; added `tests/sql/test_multidialect_e2e.py`. |
| 9 | `118055c` | Added disabled PostgreSQL live-test scaffold (`tests/sql/test_live_postgres.py`). |
| 10 | `4187858` | Added disabled SQL Server live-test scaffold (`tests/sql/test_live_mssql.py`). |
| 11 | `77a4fe7` | Added disabled Oracle live-test scaffold (`tests/sql/test_live_oracle.py`) and `workflow_dispatch` CI service jobs in `.github/workflows/tests.yml`. |
| 12 | `2d1e0e1` | Added `src/sql/table_select.py` (Qdrant table ranking with keyword fallback, FK expansion, whole-table packing, omitted-table logging when schema > 30,000 chars), wired into `SQLRetriever._get_schema()`, added `tests/sql/test_table_select.py`. |
| 13 | `b4693ab` | Added `DataWeave_UI/src/pages/Databases.jsx`, `/databases` route, Tools button in `LeftPanel.jsx`, compact DB picker in `Chat.jsx`, wired `db_id` + `X-Admin-Token` through `api.js` and `store.js`, rebuilt production bundle into `frontend/`. |
| 14 | (this commit) | Updated `.env.example`, `README.md`, `docs/ARCHITECTURE.md` (including "Adding a New SQL Engine" guide), `docs/DEPLOY.md`, and this activity log. |

## 2. Why
To close existing SQL safety, row-limit, and DDL column-parser bugs, isolate state/knowledge/caches by `db_id`, and enable SQLAlchemy-backed multi-dialect saved database connections without breaking existing `.env` (`default`) execution paths, prompts, or API contracts.

## 3. Verification Commands & Results
- **SQLGlot AST probe**: `.\.venv\Scripts\python.exe ...\scratch\probe_ast.py` — confirmed canonical `sql_name()` values (`AND`, `CASE`, `IF`, `TIMESTAMP_TRUNC`, `GROUP_CONCAT`, `TIME_TO_STR`, `LAST_DAY`, etc.) and `Anonymous`, `Dot`, `Table.catalog`, `@` link, and `NEXTVAL` node shapes on `sqlglot 30.12.0`.
- **OpenAPI snapshot regeneration**: verified `src.main` imported from `D:\Projects_On_Run\DataWeave\src\main.py` (catching and fixing a stale editable-install finder redirect when scripts ran from outside the repo root).
- **Frontend build**: `Set-Location DataWeave_UI; npm run build` — succeeded (`vite v8.1.2`, built in `8.77s`).
- **Final pytest suite**: `.\.venv\Scripts\python.exe -m pytest -q -m "not live"` — `359 passed, 7 skipped, 1 deselected, 1 warning in 35.57s`.
  - Note: `tests/sql/test_phase12_fixes.py` referenced in `AGENTS.md` no longer exists in this repo layout; all existing SQL tests ran in the full suite.
- **SQL drift check**: `.\.venv\Scripts\python.exe -m src.sql.safety.drift` — `OK: Zero drift detected in glossary and relationships!`.
- **App import**: `.\.venv\Scripts\python.exe -c "from src.main import app; print('app ok')"` — `app ok`.

## 4. Notable Fixes During Execution
- Renamed `test_engine_connection` helper to `probe_engine_connection` so pytest stops collecting it as a test fixture consumer.
- Scoped `_fetch_full_schema()` `last_infra_error` assignment to saved DBs (`db_id != "default"`) so `test_query_pipeline_empty_retrieval` preserves `default` behavior when `.env` MySQL is offline.
- Guarded `QdrantStore()` deletion in `DELETE /api/databases/{db_id}` behind `if settings.qdrant_url and settings.qdrant_api_key:`.
- Caught stale editable-install import during Step 7 OpenAPI snapshot generation, restored `openapi_routes.json`, and regenerated explicitly from `D:\Projects_On_Run\DataWeave\src\main.py`.

## 5. Remaining Limitations / Manual Steps
- Live external database servers (**MySQL**, **PostgreSQL**, **SQL Server** with ODBC Driver 18, **Oracle**) were not available in this environment. Per plan rule #4, `postgres`, `mssql`, and `oracle` remain `enabled = False` until their opt-in live tests pass.
- All commits are local on `feat/modify` (not pushed, per `AGENTS.md`).
- User should populate `DB_SECRET_KEY` and `DB_ADMIN_TOKEN` in local `.env` before testing `/databases` UI or non-default `db_id` queries against a live server.
- Note: `.venv` still contains a stale `__editable___globle_mind_0_1_0_finder.py` mapping `src` when Python scripts are launched from outside the repo root; always run from the repo root with `.\.venv\Scripts\python.exe -m ...`.
