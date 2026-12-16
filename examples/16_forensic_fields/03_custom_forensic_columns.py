"""Example 16 (03): Custom Forensic Columns in Single-Table Mode.

This example demonstrates:
1. Reusing custom primary key variants (e.g., ``id_agents``) without synthesizing a duplicate ``id`` column.
2. Reusing custom integer status variants (e.g., ``status_agent``) for forensic soft delete (99).
3. Keeping non-integer business status fields (e.g., ``agent_state: str``) and business foreign keys
   (e.g., ``user_id: int``) untouched by forensic audit metadata.
4. Both automatic detection (``auto_detect_forensic_columns=True``) and explicit model declaration.
"""

import os
from typing import Optional

from pydantic import BaseModel, Field
from wpostgresql import WPostgreSQL

DB_CONFIG = {
    "dbname": os.getenv("DB_NAME", "wpostgresql"),
    "user": os.getenv("DB_USER", "<your_username>"),
    "password": os.getenv("DB_PASSWORD", "<your_password>"),
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
}


# 1. Automatic detection of custom id_* and integer status_* columns
class AutoDetectedAgent(BaseModel):
    """Agent model using automatic variant resolution."""

    id_agents: Optional[int] = None
    name: str
    status_agent: int = 1  # Reused as forensic soft-delete column (1=active, 99=deleted)
    agent_state: str = "IDLE"  # Ignored by forensic mode (str != int)
    user_id: int  # Business FK; NOT overwritten by create_by/update_by/delete_by


# 2. Explicit declaration (works even with auto_detect_forensic_columns=False)
class ExplicitAgent(BaseModel):
    """Agent model explicitly declaring its PK and forensic status column."""

    __status_column__ = "status_agent"

    id_agents: Optional[int] = Field(default=None, description="primary")
    id_company: int  # Ambiguous id_* column safely ignored because id_agents is primary
    name: str
    status_agent: int = 1


def run_auto_detected_demo() -> None:
    """Demonstrate auto_detect_forensic_columns=True on a single table."""
    print("--- 1. Auto-Detected Custom Forensic Columns ---")
    db = WPostgreSQL(
        AutoDetectedAgent,
        DB_CONFIG,
        forensic=True,
        auto_detect_forensic_columns=True,
    )

    agent = db.insert(
        AutoDetectedAgent(name="Alpha", agent_state="RUNNING", user_id=500),
        user_id=101,
    )
    print(f"Inserted Agent: id_agents={agent.id_agents}, status_agent={agent.status_agent}")

    db.update(
        agent.id_agents,
        AutoDetectedAgent(
            id_agents=agent.id_agents,
            name="Alpha v2",
            agent_state="PAUSED",
            user_id=500,
        ),
        user_id=202,
    )

    # Soft delete sets status_agent=99 and delete_by=303; user_id=500 remains intact
    db.delete(agent.id_agents, user_id=303)
    print(f"Active agents after soft delete: {db.count()}")

    all_records = db.get_all(include_deleted=True)
    print(
        f"Soft-deleted record: id_agents={all_records[0].id_agents}, "
        f"status_agent={all_records[0].status_agent}, "
        f"agent_state={all_records[0].agent_state}, "
        f"user_id={all_records[0].user_id}"
    )


def run_explicit_demo() -> None:
    """Demonstrate explicit PK and __status_column__ declaration."""
    print("\n--- 2. Explicit Custom Forensic Columns ---")
    db = WPostgreSQL(ExplicitAgent, DB_CONFIG, forensic=True)

    created = db.insert(ExplicitAgent(id_company=10, name="Beta"), user_id=42)
    db.update(
        created.id_agents,
        ExplicitAgent(id_agents=created.id_agents, id_company=10, name="Beta v2"),
        user_id=43,
    )
    fetched = db.get(created.id_agents)
    print(f"Fetched ExplicitAgent: id_agents={fetched.id_agents}, name={fetched.name}")


def main() -> None:
    """Run single-table custom forensic column examples."""
    run_auto_detected_demo()
    run_explicit_demo()


if __name__ == "__main__":
    main()
