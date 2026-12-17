"""Main repository class for PostgreSQL operations."""

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Union

from pydantic import BaseModel

from wpostgresql.core.connection import (
    AsyncTransaction,
    Transaction,
    get_async_connection,
    get_connection,
    get_transaction,
)
from wpostgresql.core.metadata import (
    ForensicColumnConfig,
    quote_identifier,
    resolve_id_column,
    resolve_model_columns,
    validate_identifier,
)
from wpostgresql.core.sync import TableSync, sort_models_by_dependencies
from wpostgresql.exceptions import OperationError, TransactionError

logger = logging.getLogger(__name__)


class ForensicModel(BaseModel):
    """Base Pydantic model with forensic audit fields for WPostgreSQL.

    Inheriting from this model automatically enables forensic mode in WPostgreSQL.
    """

    create_by: Optional[int] = 1
    create_in: Optional[datetime] = None
    update_by: Optional[int] = None
    update_in: Optional[datetime] = None
    delete_by: Optional[int] = None
    delete_in: Optional[datetime] = None
    status: int = 1


# pylint: disable=too-many-public-methods
class WPostgreSQL:
    """PostgreSQL repository using Pydantic models.

    Provides a simple and type-safe interface for CRUD operations on PostgreSQL tables,
    with automatic table creation, schema synchronization, and single/multi-table management.

    Single-table example:
        db = WPostgreSQL(User, db_config)
        db.insert(User(id=1, name="John", email="john@example.com"))

    Multi-table example:
        db = WPostgreSQL([User, Product, Order], db_config)
        db[User].insert(User(id=1, name="John", email="john@example.com"))
        db.product.get_all()
    """

    def __init__(
        self,
        target: Optional[
            Union[
                type[BaseModel],
                list[type[BaseModel]],
                tuple[type[BaseModel], ...],
                dict,
            ]
        ] = None,
        db_config: Optional[dict] = None,
        pool_config: Optional[dict] = None,
        forensic: Optional[bool] = None,
        models: Optional[
            Union[list[type[BaseModel]], tuple[type[BaseModel], ...]]
        ] = None,
        model: Optional[type[BaseModel]] = None,
        auto_detect_forensic_columns: bool = False,
        forensic_mapping: Optional[dict] = None,
        _pk_resolver: Optional[Callable[[type], str]] = None,
    ):
        """Initialize WPostgreSQL repository or multitabla database manager.

        Args:
            target: Single Pydantic model class, list of model classes, or db_config dict.
            db_config: PostgreSQL connection configuration dictionary.
            pool_config: Optional connection pool configuration dictionary.
            forensic: Optional boolean to explicitly enable or disable forensic audit columns.
            models: Optional list of Pydantic model classes for multi-table mode.
            model: Optional single Pydantic model class for single-table mode.
            auto_detect_forensic_columns: Auto-detect custom id_* / int status_* / audit synonyms.
            forensic_mapping: Optional explicit column mapping dictionary.
        """
        from wpostgresql.core.connection import DEFAULT_POOL_CONFIG

        resolved_db_config = db_config
        resolved_models: Optional[list[type[BaseModel]]] = (
            list(models) if models is not None else None
        )
        resolved_model: Optional[type[BaseModel]] = model

        if isinstance(target, dict) and resolved_db_config is None:
            resolved_db_config = target
        elif isinstance(target, (list, tuple)):
            resolved_models = list(target)
        elif isinstance(target, type) and issubclass(target, BaseModel):
            resolved_model = target

        if resolved_db_config is None:
            raise ValueError(
                "db_config dictionary must be provided to initialize WPostgreSQL."
            )

        env_auto = os.getenv("WPOSTGRESQL_AUTO_DETECT_FORENSIC")
        if env_auto is not None and env_auto.strip().lower() in {"0", "false", "no"}:
            auto_detect_forensic_columns = False

        self.db_config = resolved_db_config
        self.pool_config = pool_config or DEFAULT_POOL_CONFIG
        self.forensic_setting = forensic
        self.auto_detect_forensic_columns = auto_detect_forensic_columns
        self.forensic_mapping = forensic_mapping or {}
        self.id_column = "id"
        self.status_column = "status"
        self.create_by_column = "create_by"
        self.update_by_column = "update_by"
        self.delete_by_column = "delete_by"

        self._repositories: dict[Union[type[BaseModel], str], "WPostgreSQL"] = {}
        self._repositories_by_name: dict[str, "WPostgreSQL"] = {}

        if resolved_models is not None:
            self.is_multi_table = True
            self.model = None
            self.table_name = None
            self.forensic = False
            self._sync = None
            sorted_models = sort_models_by_dependencies(resolved_models)
            for m in sorted_models:
                self.register_model(m)
        elif resolved_model is not None:
            self.is_multi_table = False
            self.model = resolved_model
            self.table_name = getattr(
                resolved_model,
                "__view_name__",
                getattr(resolved_model, "__tablename__", resolved_model.__name__.lower()),
            )

            if forensic is None:
                self.forensic = (
                    issubclass(resolved_model, ForensicModel)
                    if isinstance(resolved_model, type)
                    and issubclass(resolved_model, BaseModel)
                    else False
                )
            else:
                self.forensic = forensic

            self._column_config: ForensicColumnConfig = resolve_model_columns(
                resolved_model,
                table_name=self.table_name,
                forensic=self.forensic,
                forensic_mapping=self.forensic_mapping,
                auto_detect=self.auto_detect_forensic_columns,
            )
            for warn_msg in self._column_config.warnings:
                logger.warning(warn_msg)

            pk_resolver = _pk_resolver or (
                lambda fk_model: resolve_id_column(
                    fk_model,
                    forensic_mapping=self._resolve_model_mapping(fk_model),
                    auto_detect=self.auto_detect_forensic_columns,
                )[0]
            )

            self._sync = TableSync(
                resolved_model,
                self.db_config,
                self.pool_config,
                forensic=self.forensic,
                column_config=self._column_config,
                auto_detect_forensic_columns=self.auto_detect_forensic_columns,
                forensic_mapping=self._resolve_model_mapping(resolved_model),
                pk_resolver=pk_resolver,
            )
            self._sync.create_if_not_exists()
            self._sync.sync_with_model()

            self.id_column = self._column_config.id_column
            self.status_column = self._column_config.status_column
            self.create_by_column = self._column_config.create_by_column
            self.update_by_column = self._column_config.update_by_column
            self.delete_by_column = self._column_config.delete_by_column
            self._register_repository_references(resolved_model, self)
        else:
            self.is_multi_table = True
            self.model = None
            self.table_name = None
            self.forensic = False
            self._sync = None

    def _resolve_model_mapping(self, model: type) -> dict[str, str]:
        """Extract model-specific forensic mapping dictionary if configured."""
        if model in self.forensic_mapping and isinstance(self.forensic_mapping[model], dict):
            return self.forensic_mapping[model]
        tbl = getattr(model, "__view_name__", getattr(model, "__tablename__", model.__name__.lower()))
        if tbl in self.forensic_mapping and isinstance(self.forensic_mapping[tbl], dict):
            return self.forensic_mapping[tbl]
        if all(isinstance(v, str) for v in self.forensic_mapping.values()):
            return self.forensic_mapping
        return {}

    def _resolve_fk_pk(self, fk_model: type) -> str:
        """Resolve primary key column for a referenced model across multi-table registries."""
        if fk_model in self._repositories:
            return self._repositories[fk_model].id_column
        return resolve_id_column(
            fk_model,
            forensic_mapping=self._resolve_model_mapping(fk_model),
            auto_detect=self.auto_detect_forensic_columns,
        )[0]

    def register_model(
        self,
        model: type[BaseModel],
        forensic: Optional[bool] = None,
        auto_detect_forensic_columns: Optional[bool] = None,
        forensic_mapping: Optional[dict] = None,
    ) -> "WPostgreSQL":
        """Register a model and create/sync its table in multi-table mode.

        Args:
            model: Pydantic BaseModel class defining the table schema.
            forensic: Optional boolean to override forensic audit setting for this table.
            auto_detect_forensic_columns: Optional override for variant auto-detection.
            forensic_mapping: Optional explicit column mapping for this table.

        Returns:
            WPostgreSQL: The single-table repository instance for the registered model.
        """
        use_forensic = forensic if forensic is not None else self.forensic_setting
        use_auto = (
            auto_detect_forensic_columns
            if auto_detect_forensic_columns is not None
            else self.auto_detect_forensic_columns
        )
        use_mapping = forensic_mapping if forensic_mapping is not None else self.forensic_mapping
        repo = WPostgreSQL(
            model=model,
            db_config=self.db_config,
            pool_config=self.pool_config,
            forensic=use_forensic,
            auto_detect_forensic_columns=use_auto,
            forensic_mapping=use_mapping,
            _pk_resolver=self._resolve_fk_pk,
        )
        self._register_repository_references(model, repo)
        return repo

    def register_models(
        self,
        *models: Union[
            type[BaseModel], list[type[BaseModel]], tuple[type[BaseModel], ...]
        ],
    ) -> list["WPostgreSQL"]:
        """Register multiple models at once.

        Args:
            *models: Pydantic model classes or lists of model classes.

        Returns:
            list[WPostgreSQL]: Registered repository instances.
        """
        flattened = []
        for item in models:
            if isinstance(item, (list, tuple)):
                flattened.extend(item)
            elif isinstance(item, type) and issubclass(item, BaseModel):
                flattened.append(item)

        sorted_models = sort_models_by_dependencies(flattened)
        registered = []
        for m in sorted_models:
            registered.append(self.register_model(m))
        return registered

    def _register_repository_references(
        self, model: type[BaseModel], repo: "WPostgreSQL"
    ) -> None:
        table_name = getattr(
            model,
            "__view_name__",
            getattr(model, "__tablename__", model.__name__.lower()),
        )
        model_name = model.__name__.lower()

        self._repositories[model] = repo
        self._repositories[model_name] = repo
        self._repositories[table_name] = repo
        self._repositories_by_name[model_name] = repo
        self._repositories_by_name[table_name] = repo

    def __getitem__(self, item: Union[type[BaseModel], str]) -> "WPostgreSQL":
        """Access table repository using Pydantic model class or table/model name.

        Example:
            db[User].insert(...)
            db["user"].get_all()
        """
        if isinstance(item, type) and issubclass(item, BaseModel):
            if item in self._repositories:
                return self._repositories[item]
        elif isinstance(item, str):
            item_lower = item.lower()
            if item_lower in self._repositories:
                return self._repositories[item_lower]

        if not self.is_multi_table and self.model:
            if item == self.model or (
                isinstance(item, str)
                and item.lower() in (self.table_name, self.model.__name__.lower())
            ):
                return self

        raise KeyError(
            f"Model or table '{item}' is not registered in WPostgreSQL multitabla registry."
        )

    def __getattr__(self, name: str) -> Any:
        """Access table repository as a direct attribute.

        Example:
            db.user.insert(...)
            db.product.get_all()
        """
        if name.startswith("_"):
            raise AttributeError(
                f"'{type(self).__name__}' object has no attribute '{name}'"
            )

        repositories = getattr(self, "_repositories_by_name", {})
        name_lower = name.lower()
        if name_lower in repositories:
            return repositories[name_lower]

        try:
            return object.__getattribute__(self, name)
        except AttributeError:
            raise AttributeError(
                f"'{type(self).__name__}' object has no attribute '{name}'"
            )

    def table(self, item: Union[type[BaseModel], str]) -> "WPostgreSQL":
        """Get repository for a specific model or table name."""
        return self[item]

    def get_repository(self, item: Union[type[BaseModel], str]) -> "WPostgreSQL":
        """Get repository for a specific model or table name."""
        return self[item]

    def _default_value(self, field: str) -> Any:
        """Get default value for a field when database value is NULL.

        Args:
            field: The name of the field.

        Returns:
            Any: A safe default value based on the field type.
        """
        field_info = self.model.model_fields.get(field)
        if not field_info:
            return None
        field_type = field_info.annotation
        if field_type is str:
            return ""
        if field_type is int:
            return 0
        if field_type is bool:
            return False
        return None

    def _map_row_to_model(self, colnames: list[str], row: tuple) -> BaseModel:
        """Map database row values to a Pydantic model instance."""
        row_dict = dict(zip(colnames, row))
        kwargs = {}
        for key in self.model.model_fields.keys():
            if key in row_dict and row_dict[key] is not None:
                kwargs[key] = row_dict[key]
            else:
                kwargs[key] = self._default_value(key)
        instance = self.model(**kwargs)
        if self.id_column in row_dict and self.id_column not in self.model.model_fields:
            object.__setattr__(instance, self.id_column, row_dict[self.id_column])
            try:
                instance.__dict__[self.id_column] = row_dict[self.id_column]
            except Exception:
                pass
        return instance

    def _record_ghost_audit(
        self,
        cursor: Any,
        action_type: str,
        record_id: Optional[Any],
        data_before: Optional[Any],
        data_after: Optional[Any],
        user_id: Optional[int],
    ) -> None:
        """Record ghost table audit log entry in _forensic_audit_log if forensic mode is active."""
        if not getattr(self, "forensic", False):
            return

        import json

        before_str = (
            json.dumps(data_before, default=str) if data_before is not None else None
        )
        after_str = (
            json.dumps(data_after, default=str) if data_after is not None else None
        )
        uid = user_id if user_id is not None else 1
        now = datetime.now(timezone.utc)

        query = (
            "INSERT INTO _forensic_audit_log "
            "(table_name, action_type, record_id, data_before, data_after, create_by, create_in, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)"
        )
        cursor.execute(
            query,
            (
                self.table_name,
                action_type,
                str(record_id) if record_id is not None else None,
                before_str,
                after_str,
                uid,
                now,
            ),
        )

    async def _record_ghost_audit_async(
        self,
        cursor: Any,
        action_type: str,
        record_id: Optional[Any],
        data_before: Optional[Any],
        data_after: Optional[Any],
        user_id: Optional[int],
    ) -> None:
        """Record ghost table audit log entry asynchronously if forensic mode is active."""
        if not getattr(self, "forensic", False):
            return

        import json

        before_str = (
            json.dumps(data_before, default=str) if data_before is not None else None
        )
        after_str = (
            json.dumps(data_after, default=str) if data_after is not None else None
        )
        uid = user_id if user_id is not None else 1
        now = datetime.now(timezone.utc)

        query = (
            "INSERT INTO _forensic_audit_log "
            "(table_name, action_type, record_id, data_before, data_after, create_by, create_in, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)"
        )
        await cursor.execute(
            query,
            (
                self.table_name,
                action_type,
                str(record_id) if record_id is not None else None,
                before_str,
                after_str,
                uid,
                now,
            ),
        )

    def get_ghost_audit_log(
        self, table_name: Optional[str] = None, record_id: Optional[Any] = None
    ) -> list[dict]:
        """Fetch recorded entries from the global forensic audit log ghost table (_forensic_audit_log).

        Args:
            table_name: Optional filter by table name. Defaults to self.table_name if single-table mode.
            record_id: Optional filter by record ID.

        Returns:
            list[dict]: List of audit log records.
        """
        target_table = table_name or getattr(self, "table_name", None)
        conditions = []
        values = []

        if target_table:
            conditions.append("table_name = %s")
            values.append(target_table)
        if record_id is not None:
            conditions.append("record_id = %s")
            values.append(str(record_id))

        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query = (
            f"SELECT id, table_name, action_type, record_id, data_before, data_after, "
            f"create_by, create_in, status FROM _forensic_audit_log{where_clause} ORDER BY id ASC"
        )
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, tuple(values))
            rows = cursor.fetchall()

        return [
            {
                "id": r[0],
                "table_name": r[1],
                "action_type": r[2],
                "record_id": r[3],
                "data_before": r[4],
                "data_after": r[5],
                "create_by": r[6],
                "create_in": r[7],
                "status": r[8],
            }
            for r in rows
        ]

    def insert(self, data: BaseModel, user_id: Optional[int] = None) -> BaseModel:
        """Insert a new record into the database."""
        if getattr(self.model, "__view_query__", None):
            raise OperationError("Database Views are read-only and do not support insert operations.")

        if getattr(self, "is_multi_table", False):
            model_cls = type(data)
            if model_cls in self._repositories:
                return self._repositories[model_cls].insert(data, user_id=user_id)
            raise KeyError(
                f"No registered repository found for model type '{model_cls.__name__}'."
            )

        data_dict = {k: v for k, v in data.model_dump().items() if v is not None}
        if self.forensic:
            if user_id is not None:
                data_dict[self.create_by_column] = user_id
            else:
                data_dict.setdefault(
                    self.create_by_column,
                    getattr(data, self.create_by_column, 1) or 1,
                )
            data_dict.setdefault("create_in", datetime.now(timezone.utc))
            data_dict.setdefault(
                self.status_column, getattr(data, self.status_column, 1) or 1
            )

        fields = ", ".join(quote_identifier(k) for k in data_dict.keys())
        placeholders = ", ".join(["%s"] * len(data_dict))
        values = tuple(data_dict.values())

        query = (
            f"INSERT INTO {quote_identifier(self.table_name)} ({fields}) "
            f"VALUES ({placeholders}) RETURNING {quote_identifier(self.id_column)}"
        )
        inserted_id = None
        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, values)
                row = cursor.fetchone()
                if row:
                    inserted_id = row[0]
                rec_id = data_dict.get(self.id_column, inserted_id)
                if self.forensic:
                    self._record_ghost_audit(
                        cursor=cursor,
                        action_type="INSERT",
                        record_id=rec_id,
                        data_before=None,
                        data_after=data_dict,
                        user_id=user_id,
                    )
            conn.commit()

        if inserted_id is not None:
            object.__setattr__(data, self.id_column, inserted_id)
            try:
                data.__dict__[self.id_column] = inserted_id
            except Exception:
                pass
        return data

    def get(self, record_id: Any, include_deleted: bool = False) -> Optional[BaseModel]:
        """Get a single record by primary key id.

        Args:
            record_id: Primary key ID value.
            include_deleted: If True, includes soft-deleted records in forensic mode.

        Returns:
            Optional[BaseModel]: Matching model instance if found, None otherwise.
        """
        results = self.get_by_field(
            include_deleted=include_deleted, **{self.id_column: record_id}
        )
        return results[0] if results else None

    def get_all(self, include_deleted: bool = False) -> list[BaseModel]:
        """Get all records from the table.

        Args:
            include_deleted: If True, includes soft-deleted records (status=99) in forensic mode.

        Returns:
            List[BaseModel]: A list of model instances populated from the database.
        """
        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )
        query = f"SELECT * FROM {quote_identifier(self.table_name)}{where_clause}"
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query)
            rows = cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    def get_by_field(self, include_deleted: bool = False, **filters) -> list[BaseModel]:
        """Get records filtered by specified fields.

        Args:
            include_deleted: If True, includes soft-deleted records in forensic mode.
            **filters: Keyword arguments mapping column names to filter values.

        Returns:
            List[BaseModel]: A list of matching model instances.
        """
        conditions = []
        values = []

        if self.forensic and not include_deleted and self.status_column not in filters:
            conditions.append(f"{quote_identifier(self.status_column)} != %s")
            values.append(99)

        for key, val in filters.items():
            conditions.append(f"{quote_identifier(key)} = %s")
            values.append(val)

        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query = f"SELECT * FROM {quote_identifier(self.table_name)}{where_clause}"

        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, tuple(values))
            rows = cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    def filter(self, include_deleted: bool = False, **filters) -> list[BaseModel]:
        """Alias for get_by_field to filter records by field values."""
        return self.get_by_field(include_deleted=include_deleted, **filters)

    def update(
        self, record_id: int, data: BaseModel, user_id: Optional[int] = None
    ) -> None:
        """Update a record in the database."""
        if getattr(self.model, "__view_query__", None):
            raise OperationError("Database Views are read-only and do not support update operations.")
        old_records = self.get_by_field(
            include_deleted=True, **{self.id_column: record_id}
        )
        old_data = old_records[0].model_dump() if old_records else None

        data_dict = data.model_dump()
        if self.forensic:
            data_dict[self.update_by_column] = user_id if user_id is not None else 1
            data_dict["update_in"] = datetime.now(timezone.utc)

        fields = ", ".join(f"{quote_identifier(key)} = %s" for key in data_dict)
        values = tuple(data_dict.values()) + (record_id,)
        query = (
            f"UPDATE {quote_identifier(self.table_name)} SET {fields} "
            f"WHERE {quote_identifier(self.id_column)} = %s"
        )

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, values)
                if self.forensic:
                    self._record_ghost_audit(
                        cursor=cursor,
                        action_type="UPDATE",
                        record_id=record_id,
                        data_before=old_data,
                        data_after=data_dict,
                        user_id=user_id,
                    )
            conn.commit()

    def delete(
        self, record_id: int, user_id: Optional[int] = None, hard: bool = False
    ) -> None:
        """Delete a record from the database by its ID."""
        if getattr(self.model, "__view_query__", None):
            raise OperationError("Database Views are read-only and do not support delete operations.")
        old_records = self.get_by_field(
            include_deleted=True, **{self.id_column: record_id}
        )
        old_data = old_records[0].model_dump() if old_records else None

        if self.forensic and not hard:
            action_type = "SOFT_DELETE"
            query = (
                f"UPDATE {quote_identifier(self.table_name)} SET {quote_identifier(self.status_column)} = 99, "
                f"{quote_identifier(self.delete_by_column)} = %s, delete_in = %s "
                f"WHERE {quote_identifier(self.id_column)} = %s"
            )
            now = datetime.now(timezone.utc)
            uid = user_id if user_id is not None else 1
            values = (uid, now, record_id)
            new_data = dict(old_data) if old_data else {}
            new_data.update(
                {self.status_column: 99, self.delete_by_column: uid, "delete_in": now}
            )
        else:
            action_type = "HARD_DELETE"
            query = f"DELETE FROM {quote_identifier(self.table_name)} WHERE {quote_identifier(self.id_column)} = %s"
            values = (record_id,)
            new_data = None

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, values)
                if self.forensic:
                    self._record_ghost_audit(
                        cursor=cursor,
                        action_type=action_type,
                        record_id=record_id,
                        data_before=old_data,
                        data_after=new_data,
                        user_id=user_id,
                    )
            conn.commit()

    def get_paginated(
        self,
        limit: int = 10,
        offset: int = 0,
        order_by: Optional[str] = None,
        order_desc: bool = False,
        include_deleted: bool = False,
    ) -> list[BaseModel]:
        """Get records with pagination and optional ordering.

        Args:
            limit: Maximum number of records to return.
            offset: Number of records to skip.
            order_by: Optional column name for sorting.
            order_desc: Whether to sort in descending order.
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            List[BaseModel]: A page of model instances.
        """
        validate_identifier(self.table_name)
        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )

        if order_by:
            q_order = quote_identifier(order_by)
            order_clause = f" ORDER BY {q_order} {'DESC' if order_desc else 'ASC'}"
        else:
            order_clause = ""

        query = f"SELECT * FROM {quote_identifier(self.table_name)}{where_clause}{order_clause} LIMIT %s OFFSET %s"

        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query, (limit, offset))
            rows = cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    def get_page(
        self, page: int = 1, per_page: int = 10, include_deleted: bool = False
    ) -> list[BaseModel]:
        """Get records by page number.

        Args:
            page: The page number (starting from 1).
            per_page: Number of records per page.
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            List[BaseModel]: A list of model instances for the requested page.
        """
        page = max(page, 1)
        per_page = max(per_page, 1)
        offset = (page - 1) * per_page
        return self.get_paginated(
            limit=per_page, offset=offset, include_deleted=include_deleted
        )

    def count(self, include_deleted: bool = False) -> int:
        """Get total number of records in the table.

        Args:
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            int: The total count of records.
        """
        validate_identifier(self.table_name)
        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )
        query = f"SELECT COUNT(*) FROM {quote_identifier(self.table_name)}{where_clause}"
        with get_connection(self.db_config) as conn, conn.cursor() as cursor:
            cursor.execute(query)
            result = cursor.fetchone()
        return result[0] if result else 0

    def aggregate(
        self, field: str, operation: str, group_by: Optional[str] = None, include_deleted: bool = False
    ) -> Any:
        """Execute aggregation (COUNT, SUM, AVG, MIN, MAX) over repository table.

        Args:
            field: Column name to aggregate or '*'.
            operation: Aggregation function (COUNT, SUM, AVG, MIN, MAX).
            group_by: Optional column name for GROUP BY clause.
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            Single aggregation result or list of dicts if group_by is specified.
        """
        validate_identifier(self.table_name)
        op_upper = operation.upper()
        if op_upper not in {"COUNT", "SUM", "AVG", "MIN", "MAX"}:
            raise ValueError(f"Invalid aggregation operation: {operation}")

        q_field = "*" if field == "*" else quote_identifier(field)

        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )

        if group_by:
            q_group = quote_identifier(group_by)
            query = (
                f"SELECT {q_group}, {op_upper}({q_field}) as result "
                f"FROM {quote_identifier(self.table_name)}{where_clause} GROUP BY {q_group}"
            )
            with get_connection(self.db_config) as conn, conn.cursor() as cursor:
                cursor.execute(query)
                rows = cursor.fetchall()
            return [{"group": r[0], "result": r[1]} for r in rows]
        else:
            query = f"SELECT {op_upper}({q_field}) as result FROM {quote_identifier(self.table_name)}{where_clause}"
            with get_connection(self.db_config) as conn, conn.cursor() as cursor:
                cursor.execute(query)
                row = cursor.fetchone()
            return row[0] if row else None

    def sum(self, field: str, group_by: Optional[str] = None) -> Any:
        """Calculate SUM of specified column."""
        return self.aggregate(field, "SUM", group_by=group_by)

    def avg(self, field: str, group_by: Optional[str] = None) -> Any:
        """Calculate AVG of specified column."""
        return self.aggregate(field, "AVG", group_by=group_by)

    def min(self, field: str, group_by: Optional[str] = None) -> Any:
        """Calculate MIN of specified column."""
        return self.aggregate(field, "MIN", group_by=group_by)

    def max(self, field: str, group_by: Optional[str] = None) -> Any:
        """Calculate MAX of specified column."""
        return self.aggregate(field, "MAX", group_by=group_by)

    def insert_many(
        self, data_list: list[BaseModel], user_id: Optional[int] = None
    ) -> None:
        """Insert multiple records in a single transaction.

        Args:
            data_list: A list of model instances to insert.
            user_id: Optional user ID performing insertion in forensic mode.
        """
        if not data_list:
            return

        data_dicts = []
        for data in data_list:
            d = {k: v for k, v in data.model_dump().items() if v is not None}
            if self.forensic:
                d.setdefault(
                    self.create_by_column,
                    (
                        user_id
                        if user_id is not None
                        else getattr(data, self.create_by_column, 1) or 1
                    ),
                )
                d.setdefault("create_in", datetime.now(timezone.utc))
                d.setdefault(
                    self.status_column, getattr(data, self.status_column, 1) or 1
                )
            data_dicts.append(d)

        fields = ", ".join(quote_identifier(k) for k in data_dicts[0].keys())
        placeholders = ", ".join(["%s"] * len(data_dicts[0]))

        query = f"INSERT INTO {quote_identifier(self.table_name)} ({fields}) VALUES ({placeholders})"

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                for data_dict in data_dicts:
                    values = tuple(data_dict.values())
                    cursor.execute(query, values)
            conn.commit()

    def update_many(
        self, updates: list[tuple[BaseModel, int]], user_id: Optional[int] = None
    ) -> int:
        """Update multiple records efficiently.

        Args:
            updates: A list of tuples containing (new_data_model, record_id).
            user_id: Optional user ID performing updates in forensic mode.

        Returns:
            int: The total number of records updated.
        """
        if not updates:
            return 0

        validate_identifier(self.table_name)
        total_updated = 0

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                for data, record_id in updates:
                    data_dict = data.model_dump()
                    if self.forensic:
                        data_dict[self.update_by_column] = user_id if user_id is not None else 1
                        data_dict["update_in"] = datetime.now(timezone.utc)
                    fields = ", ".join(f"{quote_identifier(key)} = %s" for key in data_dict)
                    values = tuple(data_dict.values()) + (record_id,)
                    query = (
                        f"UPDATE {quote_identifier(self.table_name)} SET {fields} "
                        f"WHERE {quote_identifier(self.id_column)} = %s"
                    )
                    cursor.execute(query, values)
                    total_updated += cursor.rowcount
            conn.commit()

        return total_updated

    def delete_many(
        self, record_ids: list[int], user_id: Optional[int] = None, hard: bool = False
    ) -> int:
        """Delete multiple records by their IDs.

        Args:
            record_ids: A list of IDs to remove.
            user_id: Optional user ID performing deletion in forensic mode.
            hard: If True, performs physical DELETE FROM queries instead of soft-delete.

        Returns:
            int: The number of records deleted.
        """
        if not record_ids:
            return 0

        validate_identifier(self.table_name)

        with get_connection(self.db_config) as conn:
            with conn.cursor() as cursor:
                for record_id in record_ids:
                    if self.forensic and not hard:
                        query = (
                            f"UPDATE {quote_identifier(self.table_name)} SET {quote_identifier(self.status_column)} = 99, "
                            f"{quote_identifier(self.delete_by_column)} = %s, delete_in = %s "
                            f"WHERE {quote_identifier(self.id_column)} = %s"
                        )
                        values = (
                            user_id if user_id is not None else 1,
                            datetime.now(timezone.utc),
                            record_id,
                        )
                    else:
                        query = f"DELETE FROM {quote_identifier(self.table_name)} WHERE {quote_identifier(self.id_column)} = %s"
                        values = (record_id,)
                    cursor.execute(query, values)
            conn.commit()

        return len(record_ids)

    def execute_transaction(self, operations: list[tuple[str, tuple]]) -> list[Any]:
        """Execute multiple SQL operations in a single transaction.

        Args:
            operations: A list of (sql_query, values_tuple) to execute.

        Returns:
            List[Any]: Results of the operations that returned data.

        Raises:
            TransactionError: If the transaction fails and is rolled back.
        """
        results = []
        try:
            with get_transaction(self.db_config) as txn:
                for query, values in operations:
                    result = txn.execute(query, values)
                    if result is not None:
                        results.append(result)
                txn.commit()
                logger.info("Transaction completed with %d operations", len(operations))
        except Exception as e:
            logger.error("Transaction failed: %s", e)
            raise TransactionError(f"Transaction failed: {e}") from e
        return results

    def with_transaction(self, func: Callable[[Transaction], Any]) -> Any:
        """Execute a custom function within a transaction block.

        Args:
            func: A callable that accepts a Transaction instance.

        Returns:
            Any: The return value of the provided function.

        Raises:
            TransactionError: If the function raises an exception.
        """
        try:
            with get_transaction(self.db_config) as txn:
                result = func(txn)
                txn.commit()
                logger.info("Transaction completed successfully")
                return result
        except Exception as e:
            logger.error("Transaction failed: %s", e)
            raise TransactionError(f"Transaction failed: {e}") from e

    async def insert_async(
        self, data: BaseModel, user_id: Optional[int] = None
    ) -> None:
        """Asynchronously insert a new record into the database.

        Args:
            data: Model instance containing data to insert.
            user_id: Optional user ID for forensic tracking.
        """
        if getattr(self, "is_multi_table", False):
            model_cls = type(data)
            if model_cls in self._repositories:
                return await self._repositories[model_cls].insert_async(
                    data, user_id=user_id
                )
            raise KeyError(
                f"No registered repository found for model type '{model_cls.__name__}'."
            )

        data_dict = {k: v for k, v in data.model_dump().items() if v is not None}
        if self.forensic:
            data_dict.setdefault(
                self.create_by_column,
                user_id if user_id is not None else getattr(data, self.create_by_column, 1) or 1,
            )
            data_dict.setdefault("create_in", datetime.now(timezone.utc))
            data_dict.setdefault(
                self.status_column, getattr(data, self.status_column, 1) or 1
            )

        fields = ", ".join(quote_identifier(k) for k in data_dict.keys())
        placeholders = ", ".join(["%s"] * len(data_dict))
        values = tuple(data_dict.values())

        query = f"INSERT INTO {quote_identifier(self.table_name)} ({fields}) VALUES ({placeholders})"
        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                await cursor.execute(query, values)
            await conn.commit()

    async def get_all_async(self, include_deleted: bool = False) -> list[BaseModel]:
        """Asynchronously retrieve all records from the table.

        Args:
            include_deleted: If True, includes soft-deleted records in forensic mode.

        Returns:
            List[BaseModel]: List of model instances.
        """
        where_clause = (
            f" WHERE {self.status_column} != 99" if (self.forensic and not include_deleted) else ""
        )
        query = f"SELECT * FROM {self.table_name}{where_clause}"
        conn = await get_async_connection(self.db_config)
        async with conn, conn.cursor() as cursor:
            await cursor.execute(query)
            rows = await cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    async def get_by_field_async(
        self, include_deleted: bool = False, **filters
    ) -> list[BaseModel]:
        """Asynchronously get records filtered by specified fields.

        Args:
            include_deleted: If True, includes soft-deleted records in forensic mode.
            **filters: Field names and values to filter by.

        Returns:
            List[BaseModel]: List of matching model instances.
        """
        conditions = []
        values = []

        if self.forensic and not include_deleted and self.status_column not in filters:
            conditions.append(f"{quote_identifier(self.status_column)} != %s")
            values.append(99)

        for key, val in filters.items():
            conditions.append(f"{quote_identifier(key)} = %s")
            values.append(val)

        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query = f"SELECT * FROM {quote_identifier(self.table_name)}{where_clause}"

        conn = await get_async_connection(self.db_config)
        async with conn, conn.cursor() as cursor:
            await cursor.execute(query, tuple(values))
            rows = await cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    async def update_async(
        self, record_id: int, data: BaseModel, user_id: Optional[int] = None
    ) -> None:
        """Asynchronously update a record in the database.

        Args:
            record_id: ID of the record to update.
            data: Model instance with new data.
            user_id: Optional user ID performing update for forensic tracking.
        """
        data_dict = data.model_dump()
        if self.forensic:
            data_dict[self.update_by_column] = user_id if user_id is not None else 1
            data_dict["update_in"] = datetime.now(timezone.utc)

        fields = ", ".join(f"{quote_identifier(key)} = %s" for key in data_dict)
        values = tuple(data_dict.values()) + (record_id,)
        query = (
            f"UPDATE {quote_identifier(self.table_name)} SET {fields} "
            f"WHERE {quote_identifier(self.id_column)} = %s"
        )

        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                await cursor.execute(query, values)
            await conn.commit()

    async def delete_async(
        self, record_id: int, user_id: Optional[int] = None, hard: bool = False
    ) -> None:
        """Asynchronously delete a record from the database.

        Args:
            record_id: ID of the record to delete.
            user_id: Optional user ID for forensic tracking.
            hard: If True, performs physical DELETE FROM queries instead of soft-delete.
        """
        if self.forensic and not hard:
            query = (
                f"UPDATE {quote_identifier(self.table_name)} SET {quote_identifier(self.status_column)} = 99, "
                f"{quote_identifier(self.delete_by_column)} = %s, delete_in = %s "
                f"WHERE {quote_identifier(self.id_column)} = %s"
            )
            values = (
                user_id if user_id is not None else 1,
                datetime.now(timezone.utc),
                record_id,
            )
        else:
            query = f"DELETE FROM {quote_identifier(self.table_name)} WHERE {quote_identifier(self.id_column)} = %s"
            values = (record_id,)

        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                await cursor.execute(query, values)
            await conn.commit()

    async def get_paginated_async(
        self,
        limit: int = 10,
        offset: int = 0,
        order_by: Optional[str] = None,
        order_desc: bool = False,
        include_deleted: bool = False,
    ) -> list[BaseModel]:
        """Asynchronously get records with pagination and sorting.

        Args:
            limit: Max records.
            offset: Skip records.
            order_by: Column to sort.
            order_desc: Descending order if True.
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            List[BaseModel]: A page of results.
        """
        validate_identifier(self.table_name)
        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )

        if order_by:
            q_order = quote_identifier(order_by)
            order_clause = f" ORDER BY {q_order} {'DESC' if order_desc else 'ASC'}"
        else:
            order_clause = ""

        query = f"SELECT * FROM {quote_identifier(self.table_name)}{where_clause}{order_clause} LIMIT %s OFFSET %s"

        conn = await get_async_connection(self.db_config)
        async with conn, conn.cursor() as cursor:
            await cursor.execute(query, (limit, offset))
            rows = await cursor.fetchall()
            colnames = (
                [desc[0] for desc in cursor.description] if cursor.description else []
            )

        return [self._map_row_to_model(colnames, row) for row in rows]

    async def get_page_async(
        self, page: int = 1, per_page: int = 10, include_deleted: bool = False
    ) -> list[BaseModel]:
        """Asynchronously get records by page number.

        Args:
            page: Page number (1-based).
            per_page: Records per page.
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            List[BaseModel]: Page of results.
        """
        page = max(page, 1)
        per_page = max(per_page, 1)
        offset = (page - 1) * per_page
        return await self.get_paginated_async(
            limit=per_page, offset=offset, include_deleted=include_deleted
        )

    async def count_async(self, include_deleted: bool = False) -> int:
        """Asynchronously count total records in the table.

        Args:
            include_deleted: Whether to include soft-deleted records in forensic mode.

        Returns:
            int: Total record count.
        """
        validate_identifier(self.table_name)
        where_clause = (
            f" WHERE {quote_identifier(self.status_column)} != 99"
            if (self.forensic and not include_deleted)
            else ""
        )
        query = f"SELECT COUNT(*) FROM {quote_identifier(self.table_name)}{where_clause}"
        conn = await get_async_connection(self.db_config)
        async with conn, conn.cursor() as cursor:
            await cursor.execute(query)
            result = await cursor.fetchone()
        return result[0] if result else 0

    async def insert_many_async(
        self, data_list: list[BaseModel], user_id: Optional[int] = None
    ) -> None:
        """Asynchronously insert multiple records in one transaction.

        Args:
            data_list: List of models to insert.
            user_id: Optional user ID for forensic tracking.
        """
        if not data_list:
            return

        data_dicts = []
        for data in data_list:
            d = {k: v for k, v in data.model_dump().items() if v is not None}
            if self.forensic:
                d.setdefault(
                    self.create_by_column,
                    (
                        user_id
                        if user_id is not None
                        else getattr(data, self.create_by_column, 1) or 1
                    ),
                )
                d.setdefault("create_in", datetime.now(timezone.utc))
                d.setdefault(
                    self.status_column, getattr(data, self.status_column, 1) or 1
                )
            data_dicts.append(d)

        fields = ", ".join(quote_identifier(k) for k in data_dicts[0].keys())
        placeholders = ", ".join(["%s"] * len(data_dicts[0]))

        query = f"INSERT INTO {quote_identifier(self.table_name)} ({fields}) VALUES ({placeholders})"

        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                for data_dict in data_dicts:
                    values = tuple(data_dict.values())
                    await cursor.execute(query, values)
            await conn.commit()

    async def update_many_async(
        self, updates: list[tuple[BaseModel, int]], user_id: Optional[int] = None
    ) -> int:
        """Asynchronously update multiple records.

        Args:
            updates: List of (model, id) tuples.
            user_id: Optional user ID for forensic tracking.

        Returns:
            int: Number of records updated.
        """
        if not updates:
            return 0

        validate_identifier(self.table_name)
        total_updated = 0

        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                for data, record_id in updates:
                    data_dict = data.model_dump()
                    if self.forensic:
                        data_dict[self.update_by_column] = user_id if user_id is not None else 1
                        data_dict["update_in"] = datetime.now(timezone.utc)
                    fields = ", ".join(f"{quote_identifier(key)} = %s" for key in data_dict)
                    values = tuple(data_dict.values()) + (record_id,)
                    query = (
                        f"UPDATE {quote_identifier(self.table_name)} SET {fields} "
                        f"WHERE {quote_identifier(self.id_column)} = %s"
                    )
                    await cursor.execute(query, values)
                    total_updated += cursor.rowcount
            await conn.commit()

        return total_updated

    async def delete_many_async(
        self, record_ids: list[int], user_id: Optional[int] = None, hard: bool = False
    ) -> int:
        """Asynchronously delete multiple records by ID.

        Args:
            record_ids: List of IDs to delete.
            user_id: Optional user ID for forensic tracking.
            hard: If True, performs physical DELETE FROM queries.

        Returns:
            int: Number of IDs deleted.
        """
        if not record_ids:
            return 0

        validate_identifier(self.table_name)

        conn = await get_async_connection(self.db_config)
        async with conn:
            async with conn.cursor() as cursor:
                for record_id in record_ids:
                    if self.forensic and not hard:
                        query = (
                            f"UPDATE {quote_identifier(self.table_name)} SET {quote_identifier(self.status_column)} = 99, "
                            f"{quote_identifier(self.delete_by_column)} = %s, delete_in = %s "
                            f"WHERE {quote_identifier(self.id_column)} = %s"
                        )
                        values = (
                            user_id if user_id is not None else 1,
                            datetime.now(timezone.utc),
                            record_id,
                        )
                    else:
                        query = f"DELETE FROM {quote_identifier(self.table_name)} WHERE {quote_identifier(self.id_column)} = %s"
                        values = (record_id,)
                    await cursor.execute(query, values)
            conn.commit()

        return len(record_ids)

    async def execute_transaction_async(
        self, operations: list[tuple[str, tuple]]
    ) -> list[Any]:
        """Asynchronously execute multiple SQL operations in one transaction.

        Args:
            operations: List of (query, values).

        Returns:
            List[Any]: Results of queries.
        """
        results = []
        try:
            conn = await get_async_connection(self.db_config)
            async with conn:
                async with conn.cursor() as cursor:
                    for query, values in operations:
                        await cursor.execute(query, values)
                        if cursor.description:
                            result = await cursor.fetchall()
                            results.append(result)
                await conn.commit()
                logger.info(
                    "Async transaction completed with %d operations", len(operations)
                )
        except Exception as e:
            logger.error("Async transaction failed: %s", e)
            raise TransactionError(f"Async transaction failed: {e}") from e
        return results

    async def with_transaction_async(
        self, func: Callable[[AsyncTransaction], Any]
    ) -> Any:
        """Asynchronously execute a custom function in a transaction.

        Args:
            func: Async function accepting AsyncTransaction.

        Returns:
            Any: Function result.
        """
        try:
            conn = await get_async_connection(self.db_config)
            async with conn:
                txn = AsyncTransaction(self.db_config)
                txn.conn = conn
                result = await func(txn)
                await txn.commit()
                logger.info("Async transaction completed successfully")
                return result
        except Exception as e:
            logger.error("Async transaction failed: %s", e)
            raise TransactionError(f"Async transaction failed: {e}") from e

    def backup_to_sqlite(
        self, sqlite_path: Union[str, Path], update: bool = False
    ) -> int:
        """Backup table records to an SQLite database using wsqlite."""
        from wpostgresql.core.backup import backup_to_sqlite as _backup_to_sqlite

        return _backup_to_sqlite(self, sqlite_path, update=update)

    async def backup_to_sqlite_async(
        self, sqlite_path: Union[str, Path], update: bool = False
    ) -> int:
        """Asynchronously backup table records to an SQLite database using wsqlite."""
        from wpostgresql.core.backup import (
            backup_to_sqlite_async as _backup_to_sqlite_async,
        )

        return await _backup_to_sqlite_async(self, sqlite_path, update=update)

    def restore_from_sqlite(
        self, sqlite_path: Union[str, Path], clear_existing: bool = False
    ) -> int:
        """Restore records from an SQLite database back into PostgreSQL table."""
        from wpostgresql.core.backup import restore_from_sqlite as _restore_from_sqlite

        return _restore_from_sqlite(self, sqlite_path, clear_existing=clear_existing)

    async def restore_from_sqlite_async(
        self, sqlite_path: Union[str, Path], clear_existing: bool = False
    ) -> int:
        """Asynchronously restore records from an SQLite database back into PostgreSQL table."""
        from wpostgresql.core.backup import (
            restore_from_sqlite_async as _restore_from_sqlite_async,
        )

        return await _restore_from_sqlite_async(self, sqlite_path, clear_existing=clear_existing)
