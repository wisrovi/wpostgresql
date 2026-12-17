"""Unit tests for custom id, status, and forensic audit column resolution.

This module validates:
1. Backward compatibility when auto_detect_forensic_columns=False (default).
2. Automatic and explicit resolution of custom primary keys (e.g., id_agents).
3. Strict integer validation for custom forensic status columns (excluding str and bool).
4. Protection of business user_id foreign keys and 1:1 audit actor synonyms.
5. Physical table lock-in guard in TableSync when legacy id/status already exist.
6. End-to-end SQL generation in WPostgreSQL CRUD and multi-table FK references.
"""

from typing import Annotated, Optional
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, Field

from wpostgresql import WPostgreSQL
from wpostgresql.core.metadata import (
    is_strict_int_type,
    resolve_id_column,
    resolve_model_columns,
)
from wpostgresql.core.sync import TableSync
from wpostgresql.types.sql_types import resolve_foreign_key_sql


class LegacyAgent(BaseModel):
    """Model with custom id_agents but no primary marker (tests default compatibility)."""

    id_agents: Optional[int] = None
    name: str
    status_agent: int = 1


class MarkedAgent(BaseModel):
    """Model explicitly declaring primary key and forensic status column."""

    __status_column__ = "status_agent"

    id_agents: Optional[int] = Field(default=None, description="primary")
    id_company: int
    name: str
    status_agent: int = 1


class AutoAgent(BaseModel):
    """Model relying on auto_detect_forensic_columns=True with business fields."""

    id_agents: Optional[int] = None
    name: str
    status_agent: int = 1
    agent_state: str = "IDLE"
    is_status: bool = True
    user_id: int
    created_by: Optional[int] = 1
    updated_by: Optional[int] = None
    deleted_by: Optional[int] = None


class AmbiguousModel(BaseModel):
    """Model with multiple non-FK id_* columns and no primary marker."""

    id_agents: Optional[int] = None
    id_external: int
    name: str


class NonIntStatusModel(BaseModel):
    """Model with non-integer status_* fields that must not be used for soft delete."""

    id_items: Optional[int] = None
    status_label: str = "PAID"
    status_active: bool = True


class ChildTask(BaseModel):
    """Child model referencing AutoAgent."""

    id_tasks: Optional[int] = Field(default=None, description="primary")
    agent_id: int = Field(foreign_key=AutoAgent)
    title: str


@pytest.fixture
def mock_db_config():
    """Return a mock PostgreSQL configuration dictionary."""
    return {
        "dbname": "test_db",
        "user": "<your_username>",
        "password": "<your_password>",
        "host": "localhost",
        "port": 5432,
    }


def test_is_strict_int_type_excludes_bool_and_str():
    """Validate that is_strict_int_type accepts int/Optional[int]/Annotated[int] and rejects bool/str."""
    assert is_strict_int_type(int) is True
    assert is_strict_int_type(Optional[int]) is True
    assert is_strict_int_type(Annotated[int, "meta"]) is True
    assert is_strict_int_type(bool) is False
    assert is_strict_int_type(Optional[bool]) is False
    assert is_strict_int_type(str) is False


def test_default_backward_compatibility_keeps_id_and_status():
    """Validate that with auto_detect=False, LegacyAgent keeps 'id' and 'status' with a warning."""
    cfg = resolve_model_columns(LegacyAgent, forensic=True, auto_detect=False)
    assert cfg.id_column == "id"
    assert cfg.status_column == "status"
    assert len(cfg.warnings) >= 1


def test_explicit_primary_and_status_column_resolution():
    """Validate that description='primary' and __status_column__ work even with auto_detect=False."""
    cfg = resolve_model_columns(MarkedAgent, forensic=True, auto_detect=False)
    assert cfg.id_column == "id_agents"
    assert cfg.status_column == "status_agent"


def test_auto_detect_resolves_variants_and_preserves_business_fields():
    """Validate auto_detect=True resolves id_agents, status_agent, and 1:1 audit synonyms."""
    cfg = resolve_model_columns(AutoAgent, forensic=True, auto_detect=True)
    assert cfg.id_column == "id_agents"
    assert cfg.status_column == "status_agent"
    assert cfg.create_by_column == "created_by"
    assert cfg.update_by_column == "updated_by"
    assert cfg.delete_by_column == "deleted_by"


def test_ambiguous_id_candidates_fall_back_safely_to_id():
    """Validate that multiple non-FK id_* fields without primary marker fall back to 'id'."""
    col, warnings = resolve_id_column(AmbiguousModel, auto_detect=True)
    assert col == "id"
    assert any("Ambiguous" in w for w in warnings)


def test_non_int_status_variants_are_skipped():
    """Validate that str and bool status_* fields are skipped and integer 'status' is retained."""
    cfg = resolve_model_columns(NonIntStatusModel, forensic=True, auto_detect=True)
    assert cfg.id_column == "id_items"
    assert cfg.status_column == "status"
    assert any("non-integer" in w for w in cfg.warnings)


def test_explicit_mapping_validation_errors():
    """Validate that invalid forensic_mapping raises ValueError immediately."""
    with pytest.raises(ValueError, match="does not exist"):
        resolve_model_columns(
            LegacyAgent, forensic=True, forensic_mapping={"id": "missing_col"}
        )

    with pytest.raises(ValueError, match="must be of type int"):
        resolve_model_columns(
            NonIntStatusModel, forensic=True, forensic_mapping={"status": "status_label"}
        )


def test_table_sync_does_not_create_duplicate_id_or_status(mock_db_config, mocker):
    """Validate CREATE TABLE uses id_agents and status_agent without adding extra id or status."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    mock_conn.__enter__.return_value = mock_conn
    mocker.patch("wpostgresql.core.sync.get_connection", return_value=mock_conn)

    sync = TableSync(
        AutoAgent,
        mock_db_config,
        forensic=True,
        auto_detect_forensic_columns=True,
    )
    sync.create_if_not_exists()

    queries = [call[0][0] for call in mock_cursor.execute.call_args_list]
    create_table_sql = next(q for q in queries if "CREATE TABLE IF NOT EXISTS autoagent" in q)
    assert "id SERIAL PRIMARY KEY" not in create_table_sql
    assert "id_agents SERIAL PRIMARY KEY" in create_table_sql
    assert " status INTEGER" not in create_table_sql
    assert "status_agent INTEGER" in create_table_sql
    assert "create_by INTEGER" not in create_table_sql
    assert "created_by INTEGER" in create_table_sql


def test_physical_table_guard_locks_legacy_columns(mock_db_config, mocker):
    """Validate sync_with_model keeps legacy 'id' and 'status' if already present in PostgreSQL."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = [("id",), ("id_agents",), ("status",), ("status_agent",)]
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    mock_conn.__enter__.return_value = mock_conn
    mocker.patch("wpostgresql.core.sync.get_connection", return_value=mock_conn)

    sync = TableSync(
        AutoAgent,
        mock_db_config,
        forensic=True,
        auto_detect_forensic_columns=True,
    )
    sync.sync_with_model()

    assert sync.column_config.id_column == "id"
    assert sync.column_config.status_column == "status"


def test_foreign_key_resolves_custom_pk_column():
    """Validate resolve_foreign_key_sql resolves ChildTask.agent_id to autoagent(id_agents)."""
    fk_sql = resolve_foreign_key_sql(
        ChildTask.model_fields["agent_id"],
        pk_resolver=lambda m: resolve_id_column(m, auto_detect=True)[0],
    )
    assert fk_sql == "REFERENCES autoagent(id_agents)"


def test_repository_crud_uses_resolved_columns_and_kill_switch(
    mock_db_config, mocker, monkeypatch
):
    """Validate WPostgreSQL CRUD SQL uses id_agents/status_agent and respects env kill switch."""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []
    mock_cursor.fetchone.return_value = (42,)
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    mock_conn.__enter__.return_value = mock_conn
    mocker.patch("wpostgresql.core.sync.get_connection", return_value=mock_conn)
    mocker.patch("wpostgresql.core.repository.get_connection", return_value=mock_conn)

    db = WPostgreSQL(
        AutoAgent,
        mock_db_config,
        forensic=True,
        auto_detect_forensic_columns=True,
    )
    inserted = db.insert(AutoAgent(name="Alpha", user_id=500), user_id=101)
    assert inserted.id_agents == 42

    db.delete(42, user_id=303)
    executed = [call[0][0] for call in mock_cursor.execute.call_args_list]
    assert any("RETURNING id_agents" in q for q in executed)
    assert any(
        "UPDATE autoagent SET status_agent = 99, deleted_by = %s, delete_in = %s WHERE id_agents = %s"
        in q
        for q in executed
    )

    monkeypatch.setenv("WPOSTGRESQL_AUTO_DETECT_FORENSIC", "0")
    db_killed = WPostgreSQL(
        LegacyAgent,
        mock_db_config,
        forensic=True,
        auto_detect_forensic_columns=True,
    )
    assert db_killed.id_column == "id"
    assert db_killed.status_column == "status"


def test_reserved_keyword_table_and_column_are_quoted(mock_db_config, mocker):
    """Validate that PostgreSQL reserved keywords like 'user' are quoted in DDL and DML."""
    from wpostgresql.core.metadata import quote_identifier

    class User(BaseModel):
        id_users: Optional[int] = Field(default=None, description="primary")
        user: str
        status_user: int = 1

    assert quote_identifier("user") == '"user"'
    assert quote_identifier("public.user") == 'public."user"'
    assert quote_identifier("id_users") == "id_users"

    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []
    mock_cursor.fetchone.return_value = (1,)
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    mock_conn.__enter__.return_value = mock_conn
    mocker.patch("wpostgresql.core.sync.get_connection", return_value=mock_conn)
    mocker.patch("wpostgresql.core.repository.get_connection", return_value=mock_conn)

    db = WPostgreSQL(User, mock_db_config, forensic=True, auto_detect_forensic_columns=True)
    db.insert(User(user="alice"), user_id=10)
    db.delete(1, user_id=20)

    executed = [call[0][0] for call in mock_cursor.execute.call_args_list]
    assert any('CREATE TABLE IF NOT EXISTS "user"' in q and '"user" TEXT' in q for q in executed)
    assert any('INSERT INTO "user" ("user"' in q for q in executed)
    assert any('UPDATE "user" SET status_user = 99' in q for q in executed)
