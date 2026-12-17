"""Column metadata and variant resolution for WPostgreSQL."""

import re
from dataclasses import dataclass, field
from typing import Annotated, Any, Optional, Union, get_args, get_origin

from wpostgresql.exceptions import SQLInjectionError
from wpostgresql.types.sql_types import get_field_foreign_key

POSTGRES_RESERVED_KEYWORDS = frozenset({
    "all", "analyse", "analyze", "and", "any", "array", "as", "asc",
    "asymmetric", "authorization", "binary", "both", "case", "cast", "check",
    "collate", "collation", "column", "concurrently", "constraint", "create",
    "cross", "current_catalog", "current_date", "current_role",
    "current_schema", "current_time", "current_timestamp", "current_user",
    "default", "deferrable", "desc", "distinct", "do", "else", "end",
    "except", "false", "fetch", "for", "foreign", "freeze", "from", "full",
    "grant", "group", "having", "ilike", "in", "initially", "inner",
    "intersect", "into", "is", "isnull", "join", "lateral", "leading",
    "left", "like", "limit", "localtime", "localtimestamp", "natural", "not",
    "notnull", "null", "offset", "on", "only", "or", "order", "outer",
    "overlaps", "placing", "primary", "references", "returning", "right",
    "select", "session_user", "similar", "some", "symmetric", "table",
    "tablesample", "then", "to", "trailing", "true", "union", "unique",
    "user", "using", "variadic", "verbose", "when", "where", "window", "with",
})


_IDENT_PART_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def validate_identifier(identifier: str) -> None:
    """Validate SQL identifier (or schema.identifier) to prevent SQL injection.

    Args:
        identifier: Table, schema.table, or column name to validate.

    Raises:
        SQLInjectionError: If identifier contains invalid characters.
    """
    parts = identifier.split(".")
    if len(parts) > 2 or not all(_IDENT_PART_RE.match(p) for p in parts):
        raise SQLInjectionError(f"Invalid identifier: {identifier}")


def quote_identifier(identifier: str) -> str:
    """Validate and quote SQL identifier parts if they are PostgreSQL reserved keywords."""
    validate_identifier(identifier)
    quoted_parts = [
        f'"{part}"' if part.lower() in POSTGRES_RESERVED_KEYWORDS else part
        for part in identifier.split(".")
    ]
    return ".".join(quoted_parts)


def split_schema_table(identifier: str) -> tuple[Optional[str], str]:
    """Split a possibly schema-qualified table name into (schema, table)."""
    if "." in identifier:
        schema, table = identifier.split(".", 1)
        return schema, table
    return None, identifier


def _unwrap_type(annotation: Any) -> Any:
    """Unwrap Annotated and Optional/Union[T, None] type annotations."""
    current = annotation
    for _ in range(4):
        origin = get_origin(current)
        if origin is Annotated:
            args = get_args(current)
            if args:
                current = args[0]
                continue
        if origin is Union:
            non_none = [a for a in get_args(current) if a is not type(None)]
            if len(non_none) == 1:
                current = non_none[0]
                continue
        break
    return current


def is_strict_int_type(annotation: Any) -> bool:
    """Return True if annotation resolves strictly to int (excluding bool)."""
    return _unwrap_type(annotation) is int


def is_primary_field(field_info: Any) -> bool:
    """Check if a Pydantic FieldInfo is explicitly marked as primary key."""
    if getattr(field_info, "primary_key", False):
        return True
    description = (getattr(field_info, "description", None) or "").lower()
    if "primary" in description:
        return True
    extra = getattr(field_info, "json_schema_extra", None)
    return isinstance(extra, dict) and bool(extra.get("forensic_id"))


def _is_forensic_status_marker(field_info: Any) -> bool:
    """Check if a Pydantic FieldInfo has json_schema_extra={'forensic_status': True}."""
    extra = getattr(field_info, "json_schema_extra", None)
    return isinstance(extra, dict) and bool(extra.get("forensic_status"))


@dataclass
class ForensicColumnConfig:
    """Resolved column names for primary key and forensic audit fields."""

    id_column: str = "id"
    status_column: str = "status"
    create_by_column: str = "create_by"
    update_by_column: str = "update_by"
    delete_by_column: str = "delete_by"
    warnings: list[str] = field(default_factory=list)

    @property
    def forensic_column_map(self) -> dict[str, str]:
        """Return mapping from canonical forensic column names to resolved names."""
        return {
            "create_by": self.create_by_column,
            "update_by": self.update_by_column,
            "delete_by": self.delete_by_column,
            "status": self.status_column,
        }


def _resolve_table_name(model: type, table_name: Optional[str] = None) -> str:
    if table_name:
        return table_name
    return getattr(
        model,
        "__view_name__",
        getattr(model, "__tablename__", model.__name__.lower()),
    )


def resolve_id_column(
    model: type,
    table_name: Optional[str] = None,
    forensic_mapping: Optional[dict[str, str]] = None,
    auto_detect: bool = False,
) -> tuple[str, list[str]]:
    """Resolve the primary key column name for a Pydantic model.

    Precedence:
    1. Explicit ``forensic_mapping["id"]`` or ``model.__id_column__``.
    2. Exact field ``"id"``.
    3. Single field marked with ``primary_key=True``, ``"primary"`` in description,
       or ``json_schema_extra={"forensic_id": True}``.
    4. (Only when ``auto_detect=True``) Single non-FK field matching
       ``id_<table_name>``, ``<table_name>_id``, ``id_*``, or ``*_id``.
    5. Fallback: ``"id"``.
    """
    warnings: list[str] = []
    tbl = _resolve_table_name(model, table_name).lower()
    model_fields = getattr(model, "model_fields", {})
    mapping = forensic_mapping or {}

    explicit = mapping.get("id") or getattr(model, "__id_column__", None)
    if explicit:
        validate_identifier(explicit)
        if explicit not in model_fields:
            raise ValueError(
                f"Configured id column '{explicit}' does not exist on model '{model.__name__}'."
            )
        return explicit, warnings

    if "id" in model_fields:
        return "id", warnings

    primary_candidates = [
        name for name, info in model_fields.items() if is_primary_field(info)
    ]
    if len(primary_candidates) == 1:
        col = primary_candidates[0]
        validate_identifier(col)
        return col, warnings
    if len(primary_candidates) > 1:
        warnings.append(
            f"Model '{model.__name__}' defines multiple primary-key markers "
            f"{primary_candidates}; falling back to 'id'."
        )
        return "id", warnings

    non_fk_id_candidates = [
        name
        for name, info in model_fields.items()
        if get_field_foreign_key(info) is None
        and is_strict_int_type(info.annotation)
        and (name.lower().startswith("id_") or name.lower().endswith("_id"))
    ]

    if auto_detect and non_fk_id_candidates:
        tbl_variants = {tbl, f"{tbl}s", tbl.rstrip("s")}
        preferred_names = {f"id_{t}" for t in tbl_variants} | {
            f"{t}_id" for t in tbl_variants
        }
        preferred = [
            name for name in non_fk_id_candidates if name.lower() in preferred_names
        ]
        if len(preferred) == 1:
            validate_identifier(preferred[0])
            return preferred[0], warnings
        if len(non_fk_id_candidates) == 1:
            validate_identifier(non_fk_id_candidates[0])
            return non_fk_id_candidates[0], warnings
        # Prefer id_<entity> over <other>_id (such as user_id) when unambiguous
        id_prefix_only = [
            name
            for name in non_fk_id_candidates
            if name.lower().startswith("id_") and name.lower() != "id_user"
        ]
        if len(id_prefix_only) == 1:
            validate_identifier(id_prefix_only[0])
            return id_prefix_only[0], warnings
        warnings.append(
            f"Ambiguous id column candidates {non_fk_id_candidates} on '{model.__name__}'; "
            "mark the primary key with Field(description='primary') or forensic_mapping. "
            "Falling back to 'id'."
        )
    elif not auto_detect and non_fk_id_candidates and not getattr(model, "__view_query__", None):
        warnings.append(
            f"Model '{model.__name__}' defines {non_fk_id_candidates} without 'id' or a "
            "primary key marker; synthesizing 'id' for backward compatibility. "
            "Use Field(description='primary') or auto_detect_forensic_columns=True to reuse it."
        )

    return "id", warnings


def resolve_status_column(
    model: type,
    table_name: Optional[str] = None,
    forensic: bool = False,
    forensic_mapping: Optional[dict[str, str]] = None,
    auto_detect: bool = False,
) -> tuple[str, list[str]]:
    """Resolve the forensic soft-delete status column name for a Pydantic model."""
    warnings: list[str] = []
    tbl = _resolve_table_name(model, table_name).lower()
    model_fields = getattr(model, "model_fields", {})
    mapping = forensic_mapping or {}

    explicit = mapping.get("status") or getattr(model, "__status_column__", None)
    if explicit:
        validate_identifier(explicit)
        if explicit not in model_fields:
            raise ValueError(
                f"Configured status column '{explicit}' does not exist on model '{model.__name__}'."
            )
        if not is_strict_int_type(model_fields[explicit].annotation):
            raise ValueError(
                f"Configured forensic status column '{explicit}' on '{model.__name__}' "
                "must be of type int (or Optional[int])."
            )
        return explicit, warnings

    if "status" in model_fields:
        return "status", warnings

    marked = [
        name
        for name, info in model_fields.items()
        if _is_forensic_status_marker(info)
    ]
    if len(marked) == 1:
        col = marked[0]
        if not is_strict_int_type(model_fields[col].annotation):
            raise ValueError(
                f"Marked forensic status column '{col}' on '{model.__name__}' "
                "must be of type int (or Optional[int])."
            )
        validate_identifier(col)
        return col, warnings

    if auto_detect and forensic:
        status_candidates = [
            name
            for name in model_fields
            if name.lower().startswith("status_") or name.lower().endswith("_status")
        ]
        int_candidates = [
            name
            for name in status_candidates
            if is_strict_int_type(model_fields[name].annotation)
        ]
        non_int_candidates = [
            name for name in status_candidates if name not in int_candidates
        ]
        if non_int_candidates:
            warnings.append(
                f"Skipped non-integer status field(s) {non_int_candidates} on '{model.__name__}' "
                "for forensic soft-delete; keeping integer forensic status column."
            )

        if int_candidates:
            preferred = [
                name
                for name in int_candidates
                if name.lower() in {f"status_{tbl}", f"{tbl}_status"}
            ]
            if len(preferred) == 1:
                validate_identifier(preferred[0])
                return preferred[0], warnings
            if len(int_candidates) == 1:
                validate_identifier(int_candidates[0])
                return int_candidates[0], warnings
            warnings.append(
                f"Ambiguous integer status candidates {int_candidates} on '{model.__name__}'; "
                "falling back to 'status'."
            )

    return "status", warnings


def _resolve_audit_actor_column(
    model: type,
    canonical: str,
    synonym: str,
    forensic: bool,
    mapping: dict[str, str],
    auto_detect: bool,
) -> str:
    model_fields = getattr(model, "model_fields", {})
    model_forensic = getattr(model, "__forensic_columns__", None) or {}
    explicit = mapping.get(canonical) or model_forensic.get(canonical)
    if explicit:
        validate_identifier(explicit)
        if explicit not in model_fields:
            raise ValueError(
                f"Configured '{canonical}' column '{explicit}' does not exist on '{model.__name__}'."
            )
        if not is_strict_int_type(model_fields[explicit].annotation):
            raise ValueError(
                f"Configured '{canonical}' column '{explicit}' on '{model.__name__}' "
                "must be of type int (or Optional[int])."
            )
        return explicit

    if canonical in model_fields:
        return canonical

    if (
        auto_detect
        and forensic
        and synonym in model_fields
        and is_strict_int_type(model_fields[synonym].annotation)
    ):
        validate_identifier(synonym)
        return synonym

    return canonical


def resolve_model_columns(
    model: type,
    table_name: Optional[str] = None,
    forensic: bool = False,
    forensic_mapping: Optional[dict[str, str]] = None,
    auto_detect: bool = False,
) -> ForensicColumnConfig:
    """Resolve primary key and forensic audit column names for a model."""
    mapping = forensic_mapping or {}
    if model in mapping and isinstance(mapping[model], dict):
        mapping = mapping[model]
    elif table_name and table_name in mapping and isinstance(mapping[table_name], dict):
        mapping = mapping[table_name]

    id_col, id_warnings = resolve_id_column(
        model, table_name=table_name, forensic_mapping=mapping, auto_detect=auto_detect
    )
    status_col, status_warnings = resolve_status_column(
        model,
        table_name=table_name,
        forensic=forensic,
        forensic_mapping=mapping,
        auto_detect=auto_detect,
    )
    create_by_col = _resolve_audit_actor_column(
        model, "create_by", "created_by", forensic, mapping, auto_detect
    )
    update_by_col = _resolve_audit_actor_column(
        model, "update_by", "updated_by", forensic, mapping, auto_detect
    )
    delete_by_col = _resolve_audit_actor_column(
        model, "delete_by", "deleted_by", forensic, mapping, auto_detect
    )

    return ForensicColumnConfig(
        id_column=id_col,
        status_column=status_col,
        create_by_column=create_by_col,
        update_by_column=update_by_col,
        delete_by_column=delete_by_col,
        warnings=id_warnings + status_warnings,
    )
