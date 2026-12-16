"""Example 16 (04): Custom Forensic Columns in Multi-Table Mode.

This example demonstrates:
1. Multi-table relationships (ONE_ONE, ONE_MANY, MANY_MANY) with custom primary keys
   (``id_agents``, ``id_profiles``, ``id_tasks``, ``id_tags``) and automatic FK resolution.
2. Per-table custom forensic status columns (``status_agent``, ``status_profile``, ``status_task``, ``status_tag``)
   and 1:1 audit user column synonyms (``created_by``, ``updated_by``, ``deleted_by``).
3. Seamless coexistence of legacy ``ForensicModel`` tables (``id``, ``status``) with
   new custom-column tables in the same ``WPostgreSQL`` instance.
4. Ghost audit log (``_forensic_audit_log``) and SQLite backup using each table's resolved PK.
"""

import os
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field
from wpostgresql import ForensicModel, WPostgreSQL

DB_CONFIG = {
    "dbname": os.getenv("DB_NAME", "wpostgresql"),
    "user": os.getenv("DB_USER", "<your_username>"),
    "password": os.getenv("DB_PASSWORD", "<your_password>"),
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
}


# Legacy model already in production (keeps standard id + status)
class LegacyDepartment(ForensicModel):
    """Legacy department model using standard ForensicModel columns."""

    id: Optional[int] = None
    name: str


# New models using custom PKs, custom integer status columns, and audit synonyms
class Agent(BaseModel):
    """Agent model with custom PK, custom status, and 1:1 audit synonyms."""

    id_agents: Optional[int] = Field(default=None, description="primary")
    department_id: int = Field(foreign_key=LegacyDepartment)  # -> legacydepartment(id)
    user_id: int  # Business FK, never overwritten by forensic audit
    name: str
    status_agent: int = 1
    created_by: Optional[int] = 1
    updated_by: Optional[int] = None
    deleted_by: Optional[int] = None


class AgentProfile(BaseModel):
    """ONE_ONE profile linked to Agent(id_agents)."""

    id_profiles: Optional[int] = Field(default=None, description="primary")
    agent_id: int = Field(
        foreign_key=Agent,
        foreign_type="ONE_ONE",  # Generates: REFERENCES agent(id_agents) UNIQUE
    )
    region: str
    status_profile: int = 1


class AgentTask(BaseModel):
    """ONE_MANY task linked to Agent(id_agents)."""

    id_tasks: Optional[int] = Field(default=None, description="primary")
    agent_id: int = Field(
        foreign_key=Agent,
        foreign_type="ONE_MANY",  # Generates: REFERENCES agent(id_agents)
    )
    title: str
    task_state: str = "PENDING"  # Business text status (ignored by forensic soft delete)
    status_task: int = 1


class Tag(BaseModel):
    """Tag catalog with custom PK and status."""

    id_tags: Optional[int] = Field(default=None, description="primary")
    label: str
    status_tag: int = 1


class TaskTag(BaseModel):
    """MANY_MANY junction table linking AgentTask(id_tasks) and Tag(id_tags)."""

    id_task_tags: Optional[int] = Field(default=None, description="primary")
    task_id: int = Field(foreign_key=AgentTask, foreign_type="MANY_MANY")
    tag_id: int = Field(foreign_key=Tag, foreign_type="MANY_MANY")


def main() -> None:
    """Run multi-table custom forensic column example."""
    print("--- Multi-Table Custom Forensic Columns + Legacy Coexistence ---")
    db = WPostgreSQL(
        [TaskTag, AgentTask, AgentProfile, Tag, Agent, LegacyDepartment],
        DB_CONFIG,
        forensic=True,
        auto_detect_forensic_columns=True,
    )

    # 1. Insert legacy department + new custom-column entities
    dept = db[LegacyDepartment].insert(LegacyDepartment(name="Security"), user_id=1)
    agent = db.insert(
        Agent(department_id=dept.id, user_id=888, name="Agent-01"),
        user_id=101,
    )
    profile = db[AgentProfile].insert(
        AgentProfile(agent_id=agent.id_agents, region="EU-WEST"),
        user_id=101,
    )
    task = db.agenttask.insert(
        AgentTask(agent_id=agent.id_agents, title="Inspect logs", task_state="RUNNING"),
        user_id=202,
    )
    tag = db[Tag].insert(Tag(label="CRITICAL"), user_id=202)
    db[TaskTag].insert(TaskTag(task_id=task.id_tasks, tag_id=tag.id_tags), user_id=202)

    print(
        f"Created Dept#{dept.id} -> Agent#{agent.id_agents} "
        f"(Profile#{profile.id_profiles}, Task#{task.id_tasks})"
    )

    # 2. Soft delete task using status_task=99 while keeping task_state="RUNNING"
    db[AgentTask].delete(task.id_tasks, user_id=303)
    print(
        f"Active tasks: {db[AgentTask].count()} | "
        f"Total tasks (incl. deleted): {db[AgentTask].count(include_deleted=True)}"
    )

    # 3. Inspect ghost audit log for the soft-deleted task
    audit_rows = db[AgentTask].get_ghost_audit_log(record_id=task.id_tasks)
    print(f"Ghost audit entries for Task#{task.id_tasks}: {[r['action_type'] for r in audit_rows]}")

    # 4. SQLite backup using resolved primary key column
    backup_path = Path("custom_forensic_agents_backup.db")
    backed_up = db[Agent].backup_to_sqlite(backup_path)
    print(f"Backed up {backed_up} Agent record(s) to {backup_path}")


if __name__ == "__main__":
    main()
