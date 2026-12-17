# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.6.3] - 2026-12-17

### Fixed
- **Reserved Keywords & Schema-Qualified Tables in `QueryBuilder` and `backup.py`**:
  - `QueryBuilder` now uses centralized `validate_identifier()` and `quote_identifier()` to support `schema.table` (e.g., `public.user`) and quote reserved keywords without changing SQL for standard identifiers.
  - `export_to_sql_script` and `export_to_sql_script_async` now quote reserved table/column names in generated DDL/DML scripts.
  - `backup_to_sqlite` and `restore_from_sqlite` normalize schema-qualified table names (`public.user` -> `public__user`) while keeping standard table names unchanged for full backward compatibility.

---

## [1.6.2] - 2026-12-17

### Fixed
- **PostgreSQL Reserved Keyword Quoting & Schema-Qualified Tables (`public.user`)**:
  - Added `POSTGRES_RESERVED_KEYWORDS` (matching `pg_get_keywords()` `R`/`T` categories) and `quote_identifier()` in `metadata.py`, automatically quoting reserved table and column names (e.g., `"user"`, `"order"`, `"group"`).
  - Added `split_schema_table()` so schema-qualified names like `public.user` validate cleanly, quote per segment (`public."user"`), and introspect `information_schema` / `pg_indexes` accurately (`table_schema` + `table_name`).
  - Updated `resolve_foreign_key_sql` to support `"schema.table.col"` and quote reserved FK targets.

---

## [1.6.1] - 2026-12-16

### Changed
- **PyPI README Compatibility**: Replaced Mermaid diagram with PyPI-friendly ASCII workflow diagram, updated version badges/metrics, and clarified Advanced Forensic Mode quickstart in `README.md`.

---

## [1.6.0] - 2026-12-16

### Added
- **Advanced Forensic Mode (`auto_detect_forensic_columns` & `forensic_mapping`)**: Opt-in support for reusing custom primary key variants (e.g., `id_agents`), integer soft-delete status variants (`status_agent: int`), and 1:1 audit actor synonyms (`created_by`, `updated_by`, `deleted_by`) without creating duplicate `id` or `status` columns.
- **Explicit Model Column Metadata**: Support for `__id_column__`, `__status_column__`, `__forensic_columns__`, `description="primary"`, and `json_schema_extra={"forensic_id": True | "forensic_status": True}`.
- **Physical Table Lock-In Guard**: Existing PostgreSQL tables with physical `id` or `status` columns stay locked to those columns for zero-downtime backward compatibility.
- **Multi-Table Foreign Key PK Resolution**: Foreign keys targeting models with custom primary keys automatically resolve to the referenced model's PK column.
- **Kill Switch**: Environment variable `WPOSTGRESQL_AUTO_DETECT_FORENSIC=0` to disable variant auto-detection without code changes.
- **Examples & Tests**: Added `examples/16_forensic_fields/03_custom_forensic_columns.py`, `examples/16_forensic_fields/04_custom_forensic_multitable.py`, unit tests, and integration tests.

---

## [1.5.0] - 2026-09-30

### Added
- **Database Views (`@view`)**: Declarative definition of PostgreSQL views using the `@view(name=..., depends_on=..., query=...)` decorator with read-only ORM querying.
- **Topological View Dependency Resolution**: `depends_on=[...]` ensures parent tables are initialized before views are created.
- **Bidirectional SQLite Backup & Restore**: New `restore_from_sqlite` and `restore_from_sqlite_async` functions to restore SQLite backups back to PostgreSQL.
- **Declarative Foreign Key Relationships**: `ForeignType` enum (`ONE_ONE`, `ONE_MANY`, `MANY_MANY`) exported at top-level package.
- **Automatic Primary Key Synthesis**: Auto-generation of `id SERIAL PRIMARY KEY` when omitted in Pydantic models.
- **New Repository Query Methods**: Added `get()`, `filter()`, `get_ghost_audit_log()`, `aggregate()`, `sum()`, `avg()`, `min()`, `max()`.

---

## [1.0.0 (LTS)] - 2026-03-31

### Added
- **Full Type Hinting**: Comprehensive static typing for both core and test modules.
- **Loguru Integration**: Structured and readable logging for the test suite.
- **Enhanced Documentation**: Google Style Docstrings applied project-wide for better IDE support.
- **Security Hardening**: Bandit audit passed with 0 high-severity findings; enforced SQL identifier validation.

### Changed
- **Code Quality Refactor**: Deep cleanup reaching a **Pylint score of 9.67/10** on core and **9.92/10** on tests.
- **Improved Test Suite**: Modularized `QueryBuilder` tests and resolved class redefinition conflicts.
- **Refined Repository logic**: Optimization of pagination and null-handling logic.
- **Badge metrics**: Added PyPI downloads and versioning badges to README and index.html.

### Fixed
- Unspecified encoding in file operations (enforced UTF-8).
- Unused imports, variables, and arguments across the repository.
- Non-lazy logging formatting for better performance.

---

## [0.3.0] - 2026-03-25

### Added
- **Asynchronous API**: Support for `async/await` in all repository operations.
- **Connection Pooling**: Built-in pooling for both synchronous and asynchronous connections.
- **Advanced Pagination**: Support for `LIMIT/OFFSET` and page-number based data retrieval.
- **Bulk Operations**: Efficient `insert_many`, `update_many`, and `delete_many` methods.
- **CLI Interface**: New command-line tool for basic database operations (init, count, list).

### Changed
- Migrated core ORM logic to `psycopg 3.x`.
- Improved table synchronization engine for dynamic Pydantic models.

### Fixed
- Handling of primary keys and unique constraints in table creation.
- Connection leak in transaction context managers.

---

## [0.2.0] - 2026-03-10

### Added
- **Table Synchronization**: Basic auto-creation of tables from Pydantic models.
- **Transaction Support**: Synchronous transaction context managers.
- **Basic CRUD**: Implementation of `insert`, `get_all`, `update`, and `delete`.

---

## [0.1.0] - 2026-02-28

### Added
- **Core Library**: Initial release with Pydantic-to-SQL mapping.
- **Connection Manager**: Basic PostgreSQL connection handling.
