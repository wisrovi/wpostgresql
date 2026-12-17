"""Integration tests for custom id, status, and multi-table forensic column resolution."""

import os
import sys
from pathlib import Path
from typing import Optional

import psycopg
import pytest
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from conftest import DB_CONFIG, cleanup_table

from wpostgresql import ForensicModel, WPostgreSQL


class IntLegacyDept(ForensicModel):
    """Legacy department model using standard id and status."""

    id: Optional[int] = None
    name: str


class IntAgent(BaseModel):
    """Agent model using id_agents, status_agent, and 1:1 audit synonyms."""

    id_agents: Optional[int] = Field(default=None, description="primary")
    department_id: int = Field(foreign_key=IntLegacyDept)
    user_id: int
    name: str
    status_agent: int = 1
    agent_state: str = "IDLE"
    created_by: Optional[int] = 1
    updated_by: Optional[int] = None
    deleted_by: Optional[int] = None


class IntAgentTask(BaseModel):
    """Task model referencing IntAgent(id_agents)."""

    id_tasks: Optional[int] = Field(default=None, description="primary")
    agent_id: int = Field(foreign_key=IntAgent)
    title: str
    status_task: int = 1


@pytest.fixture(autouse=True)
def setup_teardown():
    """Clean up integration test tables before and after each test."""
    for tbl in ("intagenttask", "intagent", "intlegacydept"):
        cleanup_table(tbl)
    yield
    for tbl in ("intagenttask", "intagent", "intlegacydept"):
        cleanup_table(tbl)


def test_custom_forensic_multitable_end_to_end(tmp_path: Path):
    """Verify PostgreSQL DDL, CRUD, soft delete, ghost log, FKs, and SQLite backup."""
    db = WPostgreSQL(
        [IntAgentTask, IntAgent, IntLegacyDept],
        DB_CONFIG,
        forensic=True,
        auto_detect_forensic_columns=True,
    )

    with psycopg.connect(**DB_CONFIG) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'intagent'"
        )
        cols = {r[0] for r in cur.fetchall()}

    assert "id_agents" in cols
    assert "id" not in cols
    assert "status_agent" in cols
    assert "status" not in cols
    assert "created_by" in cols
    assert "create_by" not in cols

    dept = db[IntLegacyDept].insert(IntLegacyDept(name="Ops"), user_id=1)
    agent = db[IntAgent].insert(
        IntAgent(department_id=dept.id, user_id=777, name="Alpha"),
        user_id=101,
    )
    task = db[IntAgentTask].insert(
        IntAgentTask(agent_id=agent.id_agents, title="Audit"),
        user_id=101,
    )

    assert agent.id_agents is not None
    assert task.id_tasks is not None

    db[IntAgentTask].delete(task.id_tasks, user_id=303)
    assert db[IntAgentTask].count() == 0
    assert db[IntAgentTask].count(include_deleted=True) == 1

    backup_db = tmp_path / "int_agent_backup.db"
    assert db[IntAgent].backup_to_sqlite(backup_db) == 1
    assert backup_db.exists()


def test_reserved_keyword_user_table_and_column_in_forensic_mode():
    """Verify real PostgreSQL handles reserved keyword 'user' as table and column in forensic mode."""

    class User(BaseModel):
        id_users: Optional[int] = Field(default=None, description="primary")
        user: str
        status_user: int = 1

    cleanup_table('"user"')
    try:
        db = WPostgreSQL(
            User,
            DB_CONFIG,
            forensic=True,
            auto_detect_forensic_columns=True,
        )
        created = db.insert(User(user="william"), user_id=10)
        assert created.id_users is not None

        rows = db.get_by_field(user="william")
        assert len(rows) == 1
        assert rows[0].user == "william"

        db.update(created.id_users, User(id_users=created.id_users, user="william2"), user_id=20)
        assert db.get(created.id_users).user == "william2"

        db.delete(created.id_users, user_id=30)
        assert db.count() == 0
        assert db.count(include_deleted=True) == 1
    finally:
        cleanup_table('"user"')


def test_schema_qualified_public_user_in_forensic_mode():
    """Verify real PostgreSQL handles __tablename__='public.user' in forensic mode."""

    class PublicUser(BaseModel):
        __tablename__ = "public.user"
        id_users: Optional[int] = Field(default=None, description="primary")
        user: str
        status_user: int = 1

    cleanup_table('public."user"')
    try:
        db = WPostgreSQL(
            PublicUser,
            DB_CONFIG,
            forensic=True,
            auto_detect_forensic_columns=True,
        )
        created = db.insert(PublicUser(user="schema_user"), user_id=10)
        assert created.id_users is not None

        # Re-initializing on existing public.user table must sync cleanly without error
        db_reinit = WPostgreSQL(
            PublicUser,
            DB_CONFIG,
            forensic=True,
            auto_detect_forensic_columns=True,
        )
        assert db_reinit.count() == 1

        db_reinit.delete(created.id_users, user_id=20)
        assert db_reinit.count() == 0
        assert db_reinit.count(include_deleted=True) == 1

        # Also validate index & schema introspection methods on schema-qualified reserved table
        db_reinit._sync.create_index(["user"])
        cols = db_reinit._sync.get_columns()
        assert "user" in cols
        indexes = db_reinit._sync.get_indexes()
        assert any("idx_public_user_user" in idx["name"] for idx in indexes)
    finally:
        cleanup_table('public."user"')


def test_other_reserved_keywords_order_and_group():
    """Verify real PostgreSQL handles other reserved keywords like 'order' and 'group'."""

    class Order(BaseModel):
        id_orders: Optional[int] = Field(default=None, description="primary")
        group: str
        select: int = 1
        status_order: int = 1

    cleanup_table('"order"')
    try:
        db = WPostgreSQL(
            Order,
            DB_CONFIG,
            forensic=True,
            auto_detect_forensic_columns=True,
        )
        created = db.insert(Order(group="vip", select=7), user_id=1)
        assert created.id_orders is not None
        assert db.get_by_field(group="vip")[0].select == 7
        db.delete(created.id_orders, user_id=2)
        assert db.count() == 0
        assert db.count(include_deleted=True) == 1
    finally:
        cleanup_table('"order"')
