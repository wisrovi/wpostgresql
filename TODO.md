# TODO — Production-Grade Plan for Custom `id`, `status`, and Forensic Audit Column Resolution

This document defines a **zero-breaking-change** engineering plan to support custom column variants for `id` (e.g., `id_agents`), `status` (e.g., `status_agent`), and 1:1 forensic audit user synonyms (`created_by`, `updated_by`, `deleted_by`) in `wpostgresql`, designed for safe rollout across existing production databases.

---

## 1. Non-Negotiable Invariants (Safety Guarantees)

1. **100% Backward Compatibility by Default**:
   - Models with standard `id` and `status` (or inheriting `ForensicModel`) must generate byte-for-byte identical DDL and DML SQL.
2. **Existing Physical Table Lock-In (No Silent Cutover)**:
   - If a table **already exists** in PostgreSQL (`information_schema.columns`) with physical `id` and/or `status` columns, `wpostgresql` must **never** silently switch to `id_agents` or `status_agent` on upgrade. It must keep using the existing physical columns and log an actionable warning unless explicitly overridden via `forensic_mapping`.
3. **Strict Type & Semantic Guards**:
   - **Never** auto-map `status_*` / `*_status` if the unwrapped Python type is not `int` (explicitly excluding `bool`, since `issubclass(bool, int)` is `True` in Python). Example: `invoice_status: str = "PAID"` stays a business column.
   - **Never** auto-map `user`, `user_id`, or `id_user` to `create_by` / `update_by` / `delete_by` (prevents overwriting business foreign keys and avoids PostgreSQL's reserved `USER` keyword).
   - **Never** guess when multiple `id_*` / `*_id` candidates exist without a primary-key marker (prevents picking a foreign key like `id_company` instead of `id_agents`).
4. **Fail-Fast Identifier Validation**:
   - Every resolved column name (`id_column`, `status_column`, and `forensic_column_map` values) must pass `validate_identifier()` during initialization before any SQL is constructed.

---

## 2. Deterministic Resolution Precedence

All column resolution must live in a single pure-function module (`src/wpostgresql/core/metadata.py` or `sync.py`) shared by `TableSync`, `AsyncTableSync`, `WPostgreSQL`, `sql_types.py`, and `backup.py`:

| Target | Precedence Order (Highest → Lowest) |
| :--- | :--- |
| **Primary Key (`id_column`)** | 1. Explicit `forensic_mapping["id"]` or model `__id_column__`<br>2. Exact field `"id"` in `model.model_fields`<br>3. Single field with `primary_key=True` or `"primary"` in `Field(description=...)` or `json_schema_extra={"forensic_id": True}`<br>4. *(Only if `auto_detect_forensic_columns=True`)* Single non-FK field matching `id_<table_name>`, `<table_name>_id`, `id_*`, or `*_id`<br>5. Fallback: `"id"` |
| **Soft-Delete Status (`status_column`)** | 1. Explicit `forensic_mapping["status"]` or model `__status_column__` (validated as `int`)<br>2. Exact field `"status"` in `model.model_fields` (validated as `int` when in forensic mode)<br>3. Single field with `json_schema_extra={"forensic_status": True}` (validated as `int`)<br>4. *(Only if `auto_detect_forensic_columns=True`)* Single `int`/`Optional[int]` (non-`bool`) field matching `status_<table_name>`, `<table_name>_status`, `status_*`, or `*_status`<br>5. Fallback: `"status"` |
| **Audit Actor Columns (`create_by`, `update_by`, `delete_by`)** | 1. Explicit `forensic_mapping` keys or model `__forensic_columns__`<br>2. Exact names (`create_by`, `update_by`, `delete_by`)<br>3. *(Only if `auto_detect_forensic_columns=True`)* Exact 1:1 `int`/`Optional[int]` synonyms: `created_by`, `updated_by`, `deleted_by`<br>4. Fallback: standard `FORENSIC_COLUMNS` names |

> **Unwrapping types**: Support `Optional[T]`, `Union[T, None]`, and `Annotated[T, ...]` when checking whether a field's base type is `int` (and not `bool`).

---

## 3. Phase 1: Core Implementation & Opt-In Rollout (`v1.6.0`)

### Step 1.1 — Centralized Metadata & Column Resolver
- [ ] Implement `resolve_model_columns(model, table_name, forensic, forensic_mapping=None, auto_detect=False) -> ForensicColumnConfig` returning:
  - `id_column: str`
  - `status_column: str`
  - `create_by_column: str`, `update_by_column: str`, `delete_by_column: str`
  - `warnings: list[str]` (structured messages for ambiguous candidates, non-int status fields, or skipped auto-detection).
- [ ] Validate all resolved column names with `validate_identifier()`.
- [ ] Raise `ValueError` immediately if an explicit `forensic_mapping` / `__id_column__` / `__status_column__` points to a non-existent field or a non-`int` status field.

### Step 1.2 — Schema Synchronization & Physical Table Guard (`sync.py`)
- [ ] Update `TableSync.__init__` and `AsyncTableSync.__init__` to accept `column_config` (or `auto_detect_forensic_columns` + `forensic_mapping`).
- [ ] **Physical Table Guard** in `sync_with_model` & `sync_with_model_async`:
  - Query `information_schema.columns` for `self.table_name`.
  - If the table already exists and `"id"` is in `existing_columns` while `column_config.id_column != "id"` (and no explicit `forensic_mapping["id"]` was given), lock `id_column = "id"` and log a clear warning.
  - Apply the same guard for `"status"` in forensic mode.
- [ ] Update `create_if_not_exists` / `create_if_not_exists_async`:
  - Only synthesize `id SERIAL PRIMARY KEY` when `id_column == "id"` and `"id" not in model.model_fields`.
  - Only add `FORENSIC_COLUMNS["status"]` when `status_column not in model.model_fields`.
  - Only add `create_by` / `update_by` / `delete_by` when their resolved column names are not in `model.model_fields`.
- [ ] Update `sync_with_model` / `sync_with_model_async` with the same non-duplication logic.

### Step 1.3 — Repository CRUD & Multi-Table Propagation (`repository.py`)
- [ ] Add `auto_detect_forensic_columns: bool = False` and `forensic_mapping: Optional[dict[str, str]] = None` to `WPostgreSQL.__init__` and `register_model`.
- [ ] Propagate these settings from multi-table `WPostgreSQL` to every registered single-table repository.
- [ ] Replace all hardcoded `"id"` references (sync & async):
  - `_map_row_to_model`
  - `insert` (`RETURNING {self.id_column}`, `object.__setattr__(data, self.id_column, inserted_id)`)
  - `get` (`get_by_field(..., **{self.id_column: record_id})`)
  - `update`, `update_async`, `update_many`, `update_many_async` (`WHERE {self.id_column} = %s`)
  - `delete`, `delete_async`, `delete_many`, `delete_many_async` (`WHERE {self.id_column} = %s`)
- [ ] Replace all hardcoded `"status"`, `"create_by"`, `"update_by"`, `"delete_by"` references (sync & async):
  - `insert`, `insert_many`, `insert_async`, `insert_many_async`
  - `get_all`, `get_all_async`
  - `get_by_field`, `get_by_field_async` (also skip `!= 99` filter when `self.status_column in filters`)
  - `get_paginated`, `get_paginated_async`
  - `count`, `count_async`
  - `aggregate`
  - `delete`, `delete_async`, `delete_many`, `delete_many_async`
- [ ] Keep `_forensic_audit_log` ghost table (`id`, `status`, `create_by`) untouched; pass the resolved `record_id` value.

### Step 1.4 — Cross-Model Foreign Keys & SQLite Backup (`sql_types.py`, `backup.py`)
- [ ] Update `resolve_foreign_key_sql` and `get_sql_type` in `src/wpostgresql/types/sql_types.py`:
  - Accept an optional `pk_resolver: Optional[Callable[[type], str]] = None` (or `id_column` lookup from registered models) so `foreign_key=Agent` generates `REFERENCES agents(id_agents)` instead of `REFERENCES agents(id)`.
- [ ] Update `backup_to_sqlite`, `backup_to_sqlite_async`, `restore_from_sqlite`, and `restore_from_sqlite_async` in `src/wpostgresql/core/backup.py`:
  - Replace `rec.id` / `r.id` with `getattr(rec, getattr(repo, "id_column", "id"), None)`.

### Step 1.5 — Verification, Tests & Non-Breaking Examples
- [ ] **Unit tests** (`test/unit/test_forensic.py`, `test/unit/test_sync_indexes.py`, `test/unit/test_restrictions.py`):
  - `id_agents` with `primary_key=True` / `description="primary"` / `auto_detect=True` does not synthesize `id`.
  - Multiple `id_*` / `*_id` fields without PK marker trigger warning and safe fallback to `"id"`.
  - `status_agent: int = 1` is used for soft delete (`SET status_agent = 99`) and filtering (`status_agent != 99`).
  - `status_label: str = "PAID"` and `is_status: bool` are ignored for forensic soft delete; integer `status` is preserved.
  - `user_id: int` (business FK) is never overwritten by `create_by` / `update_by` / `delete_by`.
  - `created_by` / `updated_by` / `deleted_by` (`int`) map 1:1 when `auto_detect=True`.
  - Existing-table guard: physical table with `id` / `status` keeps legacy columns when `auto_detect=True`.
  - Foreign key to `Agent(id_agents=...)` generates `REFERENCES agent(id_agents)`.
- [ ] **Integration tests** (`test/integration/`):
  - Full PostgreSQL CRUD + soft delete + restore + SQLite backup in Docker (`./run_tests_docker.sh` and `./run_coverage.sh`).
- [ ] **Examples**:
  - Keep all existing `examples/` files untouched.
  - Add `examples/16_forensic_fields/03_custom_forensic_columns.py` and update `examples/16_forensic_fields/README.md` and root `README.md` (in English).

---

## 4. Phase 2: Migration Audit & Observability (`v1.7.0`)

- [ ] Add `wpostgresql check-models` CLI command in `src/wpostgresql/cli/main.py`:
  - Scans registered Pydantic models and compares them against live `information_schema.columns`.
  - Outputs a compatibility report:
    - Models ready for `auto_detect_forensic_columns=True`.
    - Models with ambiguous `id_*` fields (requiring `primary_key=True`).
    - Existing physical tables that still have legacy `id` / `status` columns (with optional SQL migration hints).
- [ ] Support optional env-var kill switch `WPOSTGRESQL_AUTO_DETECT_FORENSIC` (`0`/`1`) for zero-code rollback in production deployments.

---

## 5. Phase 3: Safe Default Flip (`v2.0.0` — Major Release)

- [ ] Flip `auto_detect_forensic_columns` default from `False` to `True` for **newly created tables**.
- [ ] Keep the **Existing Physical Table Lock-In** guard active so upgraded production tables with legacy `id` / `status` columns never break.
- [ ] Publish migration guide in `CHANGELOG.md` and `ROADMAP.md`.

---

## 6. Zero-Incident Release & Regression Policy

To ensure **zero production incidents** across existing deployments:

1. **Opt-In Only Across All `1.x` Releases**: `auto_detect_forensic_columns` remains `False` by default throughout `1.x`. Running `pip install --upgrade wpostgresql` must never alter existing table schemas or query targets without explicit opt-in.
2. **Golden Regression Suite**: Maintain a dedicated backward-compatibility test suite covering every legacy pattern (models with `id` + `id_*`, `ForensicModel`, `invoice_status: str`, `user_id` business FKs, multi-table, views, and SQLite backup/restore) asserting identical SQL and behavior under default settings.
3. **Canary / Pre-Release Gate**: Ship `1.6.0rc1` first for internal and opt-in validation before promoting to stable PyPI release.
4. **Dry-Run Before Cutover**: Require `wpostgresql check-models` (Phase 2) to report zero ambiguity warnings before any project enables `auto_detect_forensic_columns=True` in production.

---

## 7. Definition of Done (Per Phase)

- [ ] All unit & integration tests pass inside Docker (`./run_tests_docker.sh`).
- [ ] Code coverage does not regress (`./run_coverage.sh`).
- [ ] `ruff` / `pylint` / `pre-commit` pass cleanly on all modified files.
- [ ] `README.md` and `CHANGELOG.md` are updated in English.
