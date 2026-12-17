"""Table synchronization with Pydantic models."""

import logging
from typing import Callable, Optional

from wpostgresql.core.connection import get_async_connection, get_connection
from wpostgresql.core.metadata import (
    ForensicColumnConfig,
    quote_identifier,
    resolve_model_columns,
    split_schema_table,
)
from wpostgresql.types.sql_types import get_field_foreign_key, get_sql_type

logger = logging.getLogger(__name__)


FORENSIC_COLUMNS = {
    "create_by": "INTEGER DEFAULT 1",
    "create_in": "TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP",
    "update_by": "INTEGER DEFAULT NULL",
    "update_in": "TIMESTAMP WITH TIME ZONE DEFAULT NULL",
    "delete_by": "INTEGER DEFAULT NULL",
    "delete_in": "TIMESTAMP WITH TIME ZONE DEFAULT NULL",
    "status": "INTEGER DEFAULT 1",
}


def _resolved_forensic_columns(column_config: ForensicColumnConfig) -> dict[str, str]:
    """Return FORENSIC_COLUMNS mapped to the resolved column names."""
    col_map = column_config.forensic_column_map
    return {
        col_map.get(k, k): sql_def for k, sql_def in FORENSIC_COLUMNS.items()
    }


def _apply_physical_table_guard(
    existing_columns: set[str],
    column_config: ForensicColumnConfig,
    forensic: bool,
    has_explicit_id: bool,
    has_explicit_status: bool,
    table_name: str,
) -> None:
    """Protect existing physical tables from silent PK or status column switching."""
    if not existing_columns:
        return
    if (
        not has_explicit_id
        and column_config.id_column != "id"
        and "id" in existing_columns
    ):
        logger.warning(
            "Table '%s' already has physical column 'id'; keeping 'id' instead of '%s' "
            "for backward compatibility. Pass forensic_mapping={'id': '%s'} to override.",
            table_name,
            column_config.id_column,
            column_config.id_column,
        )
        column_config.id_column = "id"

    if (
        forensic
        and not has_explicit_status
        and column_config.status_column != "status"
        and "status" in existing_columns
    ):
        logger.warning(
            "Table '%s' already has physical column 'status'; keeping 'status' instead of '%s' "
            "for backward compatibility. Pass forensic_mapping={'status': '%s'} to override.",
            table_name,
            column_config.status_column,
            column_config.status_column,
        )
        column_config.status_column = "status"


def _build_create_field_defs(
    model: type,
    forensic: bool,
    column_config: ForensicColumnConfig,
    pk_resolver: Optional[Callable[[type], str]] = None,
) -> list[str]:
    """Build SQL column definitions for CREATE TABLE IF NOT EXISTS."""
    field_defs = []
    if (
        column_config.id_column == "id"
        and "id" not in model.model_fields
    ):
        field_defs.append("id SERIAL PRIMARY KEY")

    for field, typ in model.model_fields.items():
        sql_type = get_sql_type(typ, pk_resolver=pk_resolver)
        if field == column_config.id_column:
            if sql_type.startswith("INTEGER") and get_field_foreign_key(typ) is None:
                sql_type = sql_type.replace("INTEGER", "SERIAL", 1)
            if "PRIMARY KEY" not in sql_type:
                sql_type = f"{sql_type} PRIMARY KEY".strip()
        field_defs.append(f"{quote_identifier(field)} {sql_type}")

    if forensic:
        present_fields = set(model.model_fields.keys())
        if column_config.id_column == "id":
            present_fields.add("id")
        for f_name, f_sql in _resolved_forensic_columns(column_config).items():
            if f_name not in present_fields:
                field_defs.append(f"{quote_identifier(f_name)} {f_sql}")

    return field_defs


def _build_sync_expected_types(
    model: type,
    forensic: bool,
    column_config: ForensicColumnConfig,
    pk_resolver: Optional[Callable[[type], str]] = None,
) -> dict[str, str]:
    """Return expected column name -> SQL type mapping for ALTER TABLE sync."""
    expected: dict[str, str] = {}
    if column_config.id_column == "id" and "id" not in model.model_fields:
        expected["id"] = "SERIAL PRIMARY KEY"

    for field, typ in model.model_fields.items():
        expected[field] = f"{get_sql_type(typ, pk_resolver=pk_resolver)} DEFAULT NULL"

    if forensic:
        for f_name, f_sql in _resolved_forensic_columns(column_config).items():
            if f_name not in expected:
                expected[f_name] = f_sql

    return expected


def get_model_dependencies(model: type) -> set[str]:
    """Extract table name dependencies from foreign key fields and __depends_on__ in a model."""
    deps = set()
    # Check explicit view dependencies from @view(depends_on=[...])
    view_deps = getattr(model, "__depends_on__", None)
    if view_deps:
        for dep in view_deps:
            if isinstance(dep, str):
                deps.add(dep.lower())
            elif hasattr(dep, "__view_name__"):
                deps.add(dep.__view_name__.lower())
            elif hasattr(dep, "__tablename__"):
                deps.add(dep.__tablename__.lower())
            elif hasattr(dep, "__name__"):
                deps.add(dep.__name__.lower())

    for field_info in model.model_fields.values():
        fk = get_field_foreign_key(field_info)
        if fk is not None:
            if isinstance(fk, str):
                deps.add(fk.split(".")[0].lower())
            elif hasattr(fk, "__tablename__"):
                deps.add(fk.__tablename__.lower())
            elif hasattr(fk, "__name__"):
                deps.add(fk.__name__.lower())
    return deps


def sort_models_by_dependencies(models: list[type]) -> list[type]:
    """Sort models topologically so parent tables are created before child tables."""
    model_map = {
        getattr(m, "__view_name__", getattr(m, "__tablename__", m.__name__.lower())): m
        for m in models
    }
    sorted_models = []
    visited = set()
    visiting = set()

    def visit(m):
        name = getattr(
            m, "__view_name__", getattr(m, "__tablename__", m.__name__.lower())
        )
        if name in visited:
            return
        if name in visiting:
            # Cycle detected, return to prevent infinite loop
            return
        visiting.add(name)
        deps = get_model_dependencies(m)
        for dep_name in deps:
            if dep_name in model_map and dep_name != name:
                visit(model_map[dep_name])
        visiting.remove(name)
        visited.add(name)
        sorted_models.append(m)

    for m in models:
        visit(m)

    return sorted_models


class TableSync:
    """Handles table synchronization between Pydantic models and PostgreSQL (sync)."""

    def __init__(
        self,
        model,
        db_config: dict,
        pool_config: Optional[dict] = None,
        forensic: bool = False,
        column_config: Optional[ForensicColumnConfig] = None,
        auto_detect_forensic_columns: bool = False,
        forensic_mapping: Optional[dict] = None,
        pk_resolver: Optional[Callable[[type], str]] = None,
    ):
        """Initialize table sync."""
        self.model = model
        self.db_config = db_config
        self.pool_config = pool_config
        self.forensic = forensic
        self.forensic_mapping = forensic_mapping or {}
        self.pk_resolver = pk_resolver
        self.table_name = getattr(
            model,
            "__view_name__",
            getattr(model, "__tablename__", model.__name__.lower()),
        )
        self.column_config = column_config or resolve_model_columns(
            model,
            table_name=self.table_name,
            forensic=forensic,
            forensic_mapping=self.forensic_mapping,
            auto_detect=auto_detect_forensic_columns,
        )

    def create_audit_table_if_not_exists(self):
        """Create global forensic audit log ghost table (_forensic_audit_log)."""
        query = (
            "CREATE TABLE IF NOT EXISTS _forensic_audit_log ("
            "id SERIAL PRIMARY KEY, "
            "table_name TEXT NOT NULL, "
            "action_type TEXT NOT NULL, "
            "record_id TEXT, "
            "data_before TEXT, "
            "data_after TEXT, "
            "create_by INTEGER DEFAULT 1, "
            "create_in TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP, "
            "status INTEGER DEFAULT 1"
            ")"
        )
        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)
            conn.commit()

    def create_if_not_exists(self):
        """Create the table or view if it doesn't exist."""
        view_query = getattr(self.model, "__view_query__", None)
        view_name = getattr(self.model, "__view_name__", self.table_name)
        if view_query:
            query = f"CREATE OR REPLACE VIEW {quote_identifier(view_name)} AS {view_query}"
            with get_connection(self.db_config) as conn:
                with conn.cursor() as cursor:
                    cursor.execute(query)
                conn.commit()
            return

        if self.forensic:
            self.create_audit_table_if_not_exists()

        field_defs = _build_create_field_defs(
            self.model,
            self.forensic,
            self.column_config,
            pk_resolver=self.pk_resolver,
        )

        fields = ", ".join(field_defs)
        query = f"CREATE TABLE IF NOT EXISTS {quote_identifier(self.table_name)} ({fields})"
        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)
            conn.commit()

    def sync_with_model(self):
        """Sync the table with the Pydantic model, adding new columns if necessary."""
        if getattr(self.model, "__view_query__", None):
            return
        schema, tbl = split_schema_table(self.table_name)
        if schema:
            query = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s"
            )
            params: tuple = (schema, tbl)
        else:
            query = (
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s"
            )
            params = (tbl,)
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, params)
            rows = cursor.fetchall()
            existing_columns = {row[0] for row in rows}

        _apply_physical_table_guard(
            existing_columns=existing_columns,
            column_config=self.column_config,
            forensic=self.forensic,
            has_explicit_id=bool(self.forensic_mapping.get("id") or getattr(self.model, "__id_column__", None)),
            has_explicit_status=bool(self.forensic_mapping.get("status") or getattr(self.model, "__status_column__", None)),
            table_name=self.table_name,
        )

        expected = _build_sync_expected_types(
            self.model,
            self.forensic,
            self.column_config,
            pk_resolver=self.pk_resolver,
        )
        new_fields = set(expected.keys()) - existing_columns

        if new_fields:
            with get_connection(self.db_config) as conn:
                with conn.cursor() as cursor:
                    for field in new_fields:
                        alter_query = (
                            f"ALTER TABLE {quote_identifier(self.table_name)} "
                            f"ADD COLUMN {quote_identifier(field)} {expected[field]}"
                        )
                        cursor.execute(alter_query)
                conn.commit()

    def table_exists(self) -> bool:
        """Check if the table exists in the database.

        Returns:
            True if the table exists, False otherwise.
        """
        schema, tbl = split_schema_table(self.table_name)
        if schema:
            query = (
                "SELECT EXISTS (SELECT FROM information_schema.tables "
                "WHERE table_schema = %s AND table_name = %s)"
            )
            params: tuple = (schema, tbl)
        else:
            query = "SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = %s)"
            params = (tbl,)
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()[0]

    def drop_table(self):
        """Drop the table from the database."""
        query = f"DROP TABLE IF EXISTS {quote_identifier(self.table_name)} CASCADE"
        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)
            conn.commit()

    def get_columns(self) -> list[str]:
        """Get list of column names in the table.

        Returns:
            List of column names.
        """
        schema, tbl = split_schema_table(self.table_name)
        if schema:
            query = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position"
            )
            params: tuple = (schema, tbl)
        else:
            query = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = %s ORDER BY ordinal_position"
            )
            params = (tbl,)
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, params)
            return [row[0] for row in cursor.fetchall()]

    def create_index(
        self, columns: list[str], index_name: Optional[str] = None, unique: bool = False
    ):
        """Create an index on the specified columns.

        Args:
            columns: List of column names to index.
            index_name: Name for the index. If None, auto-generated.
            unique: Whether to create a unique index.
        """
        if index_name is None:
            safe_tbl = self.table_name.replace(".", "_")
            index_name = f"idx_{safe_tbl}_{'_'.join(columns)}"

        columns_str = ", ".join(quote_identifier(c) for c in columns)
        unique_str = "UNIQUE " if unique else ""
        query = (
            f"CREATE {unique_str}INDEX IF NOT EXISTS {quote_identifier(index_name)} "
            f"ON {quote_identifier(self.table_name)} ({columns_str})"
        )

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)
            conn.commit()

    def drop_index(self, index_name: str):
        """Drop an index from the table.

        Args:
            index_name: Name of the index to drop.
        """
        query = f"DROP INDEX IF EXISTS {index_name}"
        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query)
            conn.commit()

    def get_indexes(self) -> list[dict]:
        """Get list of indexes on the table.

        Returns:
            List of dictionaries with index information.
        """
        schema, tbl = split_schema_table(self.table_name)
        if schema:
            query = "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s AND tablename = %s"
            params: tuple = (schema, tbl)
        else:
            query = "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = %s"
            params = (tbl,)
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, params)
            return [{"name": row[0], "definition": row[1]} for row in cursor.fetchall()]


class AsyncTableSync:
    """Handles table synchronization between Pydantic models and PostgreSQL (async)."""

    def __init__(
        self,
        model,
        db_config: dict,
        pool_config: Optional[dict] = None,
        forensic: bool = False,
        column_config: Optional[ForensicColumnConfig] = None,
        auto_detect_forensic_columns: bool = False,
        forensic_mapping: Optional[dict] = None,
        pk_resolver: Optional[Callable[[type], str]] = None,
    ):
        """Initialize async table sync.

        Args:
            model: Pydantic BaseModel class.
            db_config: PostgreSQL connection configuration.
            pool_config: Optional pool configuration dictionary.
            forensic: Whether forensic audit columns are enabled.
            column_config: Optional pre-resolved forensic/PK column configuration.
            auto_detect_forensic_columns: Whether to auto-detect id/status column variants.
            forensic_mapping: Optional explicit column mapping dictionary.
            pk_resolver: Optional callback to resolve referenced model PK columns.
        """
        self.model = model
        self.db_config = db_config
        self.pool_config = pool_config
        self.forensic = forensic
        self.forensic_mapping = forensic_mapping or {}
        self.pk_resolver = pk_resolver
        self.table_name = getattr(model, "__tablename__", model.__name__.lower())
        self.column_config = column_config or resolve_model_columns(
            model,
            table_name=self.table_name,
            forensic=forensic,
            forensic_mapping=self.forensic_mapping,
            auto_detect=auto_detect_forensic_columns,
        )

    async def _get_async_conn(self):
        """Get an async connection from the pool.

        Returns:
            Async connection wrapper.
        """
        return await get_async_connection(self.db_config)

    async def create_if_not_exists_async(self):
        """Create the table if it doesn't exist (async)."""
        field_defs = _build_create_field_defs(
            self.model,
            self.forensic,
            self.column_config,
            pk_resolver=self.pk_resolver,
        )

        fields = ", ".join(field_defs)
        query = f"CREATE TABLE IF NOT EXISTS {quote_identifier(self.table_name)} ({fields})"
        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                await cursor.execute(query)
            await conn.commit()

    async def sync_with_model_async(self):
        """Sync the table with the Pydantic model, adding new columns if necessary (async)."""
        schema, tbl = split_schema_table(self.table_name)
        if schema:
            query = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s"
            )
            params: tuple = (schema, tbl)
        else:
            query = (
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s"
            )
            params = (tbl,)
        conn = await get_async_connection(self.db_config)
        async with conn, conn.cursor() as cursor:
            await cursor.execute(query, params)
            rows = await cursor.fetchall()
            existing_columns = {row[0] for row in rows}

        _apply_physical_table_guard(
            existing_columns=existing_columns,
            column_config=self.column_config,
            forensic=self.forensic,
            has_explicit_id=bool(self.forensic_mapping.get("id") or getattr(self.model, "__id_column__", None)),
            has_explicit_status=bool(self.forensic_mapping.get("status") or getattr(self.model, "__status_column__", None)),
            table_name=self.table_name,
        )

        expected = _build_sync_expected_types(
            self.model,
            self.forensic,
            self.column_config,
            pk_resolver=self.pk_resolver,
        )
        new_fields = set(expected.keys()) - existing_columns

        if new_fields:
            conn = await get_async_connection(self.db_config)
            async with conn:
                async with conn.cursor() as cursor:
                    for field in new_fields:
                        alter_query = (
                            f"ALTER TABLE {quote_identifier(self.table_name)} "
                            f"ADD COLUMN {quote_identifier(field)} {expected[field]}"
                        )
                        await cursor.execute(alter_query)
                await conn.commit()
