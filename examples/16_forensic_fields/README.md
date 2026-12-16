# Example 16: Advanced Forensic Mode, Audit Fields & Soft Delete

This example directory demonstrates **Advanced Forensic Mode** in `wpostgresql` (superseding the legacy fixed-column forensic approach while remaining 100% backward-compatible with `ForensicModel`) to track user actions, timestamps, and soft deletes across single-table and multi-table schemas.

## Key Features
- **Custom Primary Key & Status Reuse**: Automatically or explicitly reuse domain columns such as `id_agents` and `status_agent: int` (`auto_detect_forensic_columns=True`, `description="primary"`, `__id_column__`, `__status_column__`) without creating duplicate `id` or `status` columns.
- **Type & Business FK Safety**: Non-integer status fields (e.g., `agent_state: str`) and business foreign keys (e.g., `user_id: int`) are never overwritten by forensic metadata.
- **1:1 Audit User Synonyms**: Supports `created_by`, `updated_by`, and `deleted_by` alongside standard `create_by`, `update_by`, and `delete_by`.
- **Multi-Table FK Resolution**: Foreign keys referencing models with custom PKs automatically resolve to the target PK (e.g., `REFERENCES agent(id_agents)`).
- **Backward-Compatible Soft Delete (`99`)**: `db.delete(record_id)` sets the resolved status column to `99` and filters out deleted records by default (`include_deleted=True` restores visibility).

## Relevant Technologies & Key Libraries
- **Python 3.9+**: High-performance type hints and datetime timezone support.
- **Pydantic v2**: Data validation and type-safe schema definitions.
- **psycopg 3**: Modern PostgreSQL database driver for Python.
- **wpostgresql**: Type-safe PostgreSQL ORM with automatic schema synchronization.

## How to Run Examples
Make sure a PostgreSQL database server is running on localhost:5432 and execute:

```bash
python 01_standard_vs_forensic.py
python 02_forensic_crud.py
python 03_custom_forensic_columns.py
python 04_custom_forensic_multitable.py
```
