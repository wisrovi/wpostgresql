# wpostgresql

<p align="center">
    <a href="https://pypi.org/project/wpostgresql/">
        <img src="https://img.shields.io/pypi/v/wpostgresql.svg" alt="PyPI version">
    </a>
    <a href="https://pypi.org/project/wpostgresql/">
        <img src="https://img.shields.io/pypi/pyversions/wpostgresql.svg" alt="Python versions">
    </a>
    <a href="https://github.com/wisrovi/wpostgresql/blob/main/LICENSE">
        <img src="https://img.shields.io/pypi/l/wpostgresql.svg" alt="License">
    </a>
    <a href="https://github.com/wisrovi/wpostgresql/actions">
        <img src="https://github.com/wisrovi/wpostgresql/actions/workflows/test.yml/badge.svg" alt="Tests">
    </a>
    <a href="https://pylint.org/">
        <img src="https://img.shields.io/badge/pylint-9.5%2B-green" alt="Pylint">
    </a>
    <a href="https://bandit.readthedocs.io/">
        <img src="https://img.shields.io/badge/bandit-passing-green" alt="Bandit">
    </a>
    <a href="https://pepy.tech/projects/wpostgresql">
        <img src="https://static.pepy.tech/personalized-badge/wpostgresql?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads" alt="PyPI Downloads">
    </a>
    <a href="https://github.com/wisrovi/wpostgresql/blob/main/LTS_POLICY.md">
        <img src="https://img.shields.io/badge/version-1.6.3-green" alt="Current Version">
    </a>
</p>

**wpostgresql** is an enterprise-grade, type-safe PostgreSQL ORM and forensic automation engine that leverages Pydantic models for schema definition, multi-table management, and automatic audit trail tracking (`_forensic_audit_log`). It goes far beyond basic database CRUD by providing built-in change data capture (CDC), soft-deletion tracking, and full async/await support.

## Key Features

- **Enterprise Forensic Audit Engine (Advanced Forensic Mode)** — Automatic `_forensic_audit_log` (Ghost Table) snapshots, soft-delete (`99`), and opt-in reuse of custom primary keys (`id_agents`), integer status fields (`status_agent`), and audit synonyms (`created_by`, `updated_by`, `deleted_by`) without duplicating `id`/`status` or overwriting business `user_id` FKs
- **Multi-Table Management** — Manage multiple database tables seamlessly from a single `WPostgreSQL([User, Product, Order])` instance with `db[User]` indexing, `db.product` attribute access, and auto-routing
- **Pydantic Integration** — Define database schemas using Pydantic v2 models with automatic type validation
- **Auto Table Synchronization** — Tables are created and updated automatically based on model changes
- **Type-Safe Operations** — Full type hints with Pydantic validation for data integrity
- **Async/Await Support** — Complete async API for high-performance applications
- **Connection Pooling** — Built-in connection pooling for both sync and async operations
- **Transaction Management** — Robust transaction support with automatic rollback
- **Bulk Operations** — Efficient bulk insert, update, and delete operations
- **Database Views** — Define PostgreSQL Views declaratively with `@view(name=..., depends_on=..., query=...)` with read-only ORM querying
- **Bidirectional SQLite Backup & Restore** — Export PostgreSQL tables to SQLite files (`backup_to_sqlite`) and restore SQLite backups back into PostgreSQL (`restore_from_sqlite`) using `wsqlite`

## Technical Stack

| Component | Technology |
|-----------|------------|
| Language | Python 3.9+ |
| Database | PostgreSQL 13+ |
| ORM Core | psycopg 3.x, psycopg_pool |
| SQLite Backup | wsqlite |
| Validation | Pydantic 2.x |
| Logging | Loguru |
| CLI | Click |
| Testing | pytest, pytest-cov |
| Linting | ruff, pylint |
| Type Checking | mypy |
| Security | bandit, detect-secrets |
| Containerization | Docker, Docker Compose |
| Documentation | Sphinx, Read the Docs |

## Installation & Setup

### Prerequisites

- Python 3.9 or higher
- PostgreSQL 13 or higher
- Docker (optional, for containerized setup)

### Using pip

```bash
pip install wpostgresql
```

### From Source

```bash
# Clone the repository
git clone https://github.com/wisrovi/wpostgresql.git
cd wpostgresql

# Create and activate virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install with development dependencies
pip install -e ".[dev]"
```

### Using Docker (Optional)

```bash
cd docker
docker-compose up -d
```

This starts:
- PostgreSQL 13.2 on port 5432
- pgAdmin4 on port 1717

## Architecture & Workflow

### File Tree

```
wpostgresql/
├── .github/
│   └── workflows/           # CI/CD pipelines
│       ├── pr-validation.yml
│       ├── test.yml
│       ├── pylint.yml
│       └── static.yml
├── src/wpostgresql/         # Core library
│   ├── __init__.py
│   ├── builders/            # SQL query builder
│   │   └── query_builder.py
│   ├── cli/                 # CLI tool
│   │   └── main.py
│   ├── core/                # ORM core
│   │   ├── connection.py    # Connection pooling
│   │   ├── repository.py   # WPostgreSQL class
│   │   └── sync.py         # Table sync
│   ├── exceptions/          # Custom exceptions
│   │   └── __init__.py
│   └── types/               # SQL type mapping
│       └── sql_types.py
├── docs/                    # Sphinx documentation
│   ├── getting_started/
│   ├── api_reference/
│   └── tutorials/
├── examples/                # Usage examples
│   ├── 01_crud/
│   ├── 02_new_columns/
│   ├── 03_restrictions/
│   ├── 04_pagination/
│   ├── 05_transactions/
│   ├── 06_bulk_operations/
│   ├── 07_connection_pooling/
│   ├── 08_logging/
│   ├── 09_async/
│   ├── 10_aggregations/
│   ├── 11_timestamps/
│   ├── 12_raw_sql/
│   ├── 13_soft_delete/
│   ├── 14_relationships/
│   ├── 15_backups/
│   ├── 16_forensic_fields/    # Advanced Forensic Mode (single & multi-table)
│   ├── 17_multi_table/
│   ├── 18_ghost_table_audit/
│   ├── 19_forensic_multi_table_backup/
│   └── 20_database_views/
├── test/                    # Unit and integration tests
│   └── ...
├── docker/                  # Docker configuration
│   ├── docker-compose.yaml
│   └── Dockerfile.postgress
├── pyproject.toml           # Project configuration
└── README.md
```

### System Workflow

```text
[Pydantic Model]
       │
       ▼
[WPostgreSQL(Model, db_config, forensic=..., auto_detect_forensic_columns=...)]
       │
       ├──► Resolve PK & Forensic Columns (id / id_*, status / int status_*, audit synonyms)
       │
       ├──► TableSync / AsyncTableSync
       │       ├── Table missing  ──► CREATE TABLE IF NOT EXISTS (...)
       │       └── Table exists   ──► Inspect information_schema.columns
       │                              ├── Protect existing physical id/status columns
       │                              └── ALTER TABLE ADD COLUMN (only new fields)
       │
       ▼
[Type-Safe CRUD & Multi-Table Routing]
  insert() / get() / get_all() / update() / delete() / backup_to_sqlite()
       │
       ├──► Connection Pool (psycopg_pool) ──► PostgreSQL 13+
       └──► Ghost Table (_forensic_audit_log) when forensic=True
```

## Configuration

### Database Connection Configuration

Create a configuration dictionary:

```python
DB_CONFIG = {
    "dbname": "your_database",
    "user": "<your_username>",
    "password": "<your_password>",
    "host": "localhost",
    "port": 5432,
}
```

### Environment Variables (Recommended)

For production, use environment variables to avoid exposing credentials:

```python
import os

DB_CONFIG = {
    "dbname": os.getenv("DB_NAME", "mydb"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD"),
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5432)),
}
```

### Connection Pool Configuration

```python
POOL_CONFIG = {
    "min_size": 2,
    "max_size": 20,
    "timeout": 30,
}
```

## Usage

### Basic Sync Usage

```python
from pydantic import BaseModel
from wpostgresql import WPostgreSQL

class User(BaseModel):
    id: int
    name: str
    email: str

DB_CONFIG = {
    "dbname": "mydb",
    "user": "postgres",
    "password": "secret",
    "host": "localhost",
    "port": 5432,
}

db = WPostgreSQL(User, DB_CONFIG)

# Insert
db.insert(User(id=1, name="John", email="john@example.com"))

# Query all
users = db.get_all()

# Query by field
john = db.get_by_field(name="John")

# Update
db.update(1, User(id=1, name="Jane", email="jane@example.com"))

# Delete
db.delete(1)
```

### Async Usage

```python
import asyncio
from pydantic import BaseModel
from wpostgresql import WPostgreSQL

class User(BaseModel):
    id: int
    name: str
    email: str

async def main():
    db = WPostgreSQL(User, DB_CONFIG)
    
    await db.insert_async(User(id=1, name="John", email="john@example.com"))
    users = await db.get_all_async()
    print(users)

asyncio.run(main())
```

### Database Views (`@view` Decorator)

Define PostgreSQL Views declaratively using Pydantic models and the `@view` decorator with topological dependency resolution:

```python
from pydantic import BaseModel
from wpostgresql import WPostgreSQL, view

@view(
    name="customer_summary",
    depends_on=["customer", "invoice"],
    query="""
        SELECT c.id AS customer_id, c.name AS customer_name, COUNT(i.id) AS total_invoices
        FROM customer c
        LEFT JOIN invoice i ON c.id = i.customer_id
        GROUP BY c.id, c.name
    """,
)
class CustomerSummary(BaseModel):
    customer_id: int
    customer_name: str
    total_invoices: int

db = WPostgreSQL([Customer, Invoice, CustomerSummary], DB_CONFIG)

# Query view as a standard read-only model
summaries = db[CustomerSummary].get_all()
```

### SQLite Backup & Restore (Bidirectional)

Export PostgreSQL table data directly into an SQLite database file using `wsqlite` or restore SQLite backups into PostgreSQL:

```python
# 1. Single Table Backup (Atomic replace or update)
db.backup_to_sqlite("backup.db")
db.backup_to_sqlite("backup.db", update=True)

# 2. Restore SQLite Backup into PostgreSQL (Sync & Async)
from wpostgresql import restore_from_sqlite, restore_from_sqlite_async

restore_from_sqlite(User, DB_CONFIG, "backup.db")
# Async: await restore_from_sqlite_async(User, DB_CONFIG, "backup.db")

# 3. Full Database Backup (All Pydantic models/tables into one SQLite file)
from wpostgresql import backup_db_to_sqlite, backup_db_to_sqlite_async

models = [User, Product, Order]
results = backup_db_to_sqlite(models, DB_CONFIG, "full_database.db")
# Async: await backup_db_to_sqlite_async(models, DB_CONFIG, "full_database.db")
```


### SQL Reconstruction Dump Script

Generate a standalone `.sql` script containing full DDL (`CREATE TABLE`) and DML (`INSERT INTO`) statements to reconstruct the entire database from scratch:

```python
from wpostgresql import export_to_sql_script, export_to_sql_script_async

# Export full database schema and data to a .sql script
sql_file = export_to_sql_script([User, Product, Order], DB_CONFIG, "reconstruct_db.sql")
# Async: await export_to_sql_script_async([User, Product, Order], DB_CONFIG, "reconstruct_db.sql")
```

### Forensic Audit & Soft Delete (Advanced Forensic Mode)

**wpostgresql** supports **Advanced Forensic Mode** (superseding the legacy fixed-column forensic model while remaining 100% backward-compatible with `ForensicModel` and existing tables). It tracks user actions (`create_by`, `create_in`, `update_by`, `update_in`, `delete_by`, `delete_in`) and soft-deletes records (`99`), while allowing you to reuse your own domain column names instead of creating duplicate `id` or `status` columns:

- **Custom Primary Key Variants**: Reuse `id_agents`, `id_tasks`, etc. via `description="primary"`, `__id_column__`, or `auto_detect_forensic_columns=True` (without synthesizing a duplicate `id` column).
- **Custom Soft-Delete Status Variants**: Reuse integer status fields such as `status_agent: int = 1` (or `__status_column__`), while keeping business text/boolean statuses (e.g., `agent_state: str`) untouched.
- **Audit User Synonyms & Business FK Safety**: Supports 1:1 integer audit synonyms (`created_by`, `updated_by`, `deleted_by`) without ever overwriting business foreign keys like `user_id`.
- **Multi-Table FK Resolution & Legacy Lock-In**: Foreign keys targeting a model with `id_agents` automatically resolve to `REFERENCES agent(id_agents)`, and existing physical tables with legacy `id`/`status` remain protected.

```python
from typing import Optional
from pydantic import BaseModel, Field
from wpostgresql import WPostgreSQL

# Advanced Forensic Mode: reuses id_agents and status_agent without duplicate columns
class Agent(BaseModel):
    id_agents: Optional[int] = Field(default=None, description="primary")
    name: str
    status_agent: int = 1        # Used for forensic soft delete (1=active, 99=deleted)
    agent_state: str = "IDLE"    # Business text status (never touched by forensic mode)
    user_id: int                 # Business FK (never overwritten by create_by/delete_by)

db = WPostgreSQL(
    Agent,
    DB_CONFIG,
    forensic=True,
    auto_detect_forensic_columns=True,
)

# Insert with user ID tracking (defaults to 1 if omitted)
agent = db.insert(Agent(name="Alpha", user_id=500), user_id=42)

# Update with user ID tracking
db.update(agent.id_agents, Agent(id_agents=agent.id_agents, name="Alpha V2", user_id=500), user_id=99)

# Soft delete (sets status_agent=99, delete_by=777, delete_in=UTC_NOW; user_id=500 stays intact)
db.delete(agent.id_agents, user_id=777)

# Standard query automatically excludes soft-deleted records (WHERE status_agent != 99)
active_agents = db.get_all()  # []

# Query including soft-deleted records
all_agents = db.get_all(include_deleted=True)  # [Agent(id_agents=1, status_agent=99, ...)]
```

> **Backward Compatibility**: Inheriting from `ForensicModel` with standard `id` and `status` continues to work identically (`01_standard_vs_forensic.py` and `02_forensic_crud.py`). See [examples/16_forensic_fields/](examples/16_forensic_fields/) for single-table and multi-table examples.

### CLI Commands

```bash
# View help
wpostgresql --help

# Sync table from model
wpostgresql sync path/to/model.py

# Check connection status
wpostgresql status
```

## Testing

Unit tests can be executed locally or inside an isolated Docker container:

```bash
# Run tests inside an isolated Docker container
./run_tests_docker.sh

# Calculate code coverage
./run_coverage.sh

# Run unit tests locally with pytest
PYTHONPATH=src pytest test/unit/
```

## Project Quality Metrics

| Metric | Status |
|--------|--------|
| Version | 1.6.3 |
| Pylint Score | > 9.5 |
| Bandit Security | Passing |
| mypy Type Check | Passing |
| Code Coverage | 70%+ |
| Docstring Coverage | > 90% |
| Python Support | 3.9 - 3.13 |

## Contributing

Contributions are welcome. Please read our [Contributing Guide](CONTRIBUTING.md) for guidelines.

## License

MIT License — see [LICENSE](LICENSE) file for details.

---

## 👤 Autor & Afiliación Oficial

* **William Steve Rodriguez Villamizar (Wisrovi)**
* **Cargo:** Principal AI Engineer & Applied AI Solutions Architect | Scientific Researcher
* 📧 **Email:** [wisrovi.rodriguez@gmail.com](mailto:wisrovi.rodriguez@gmail.com)
* 🌐 **Portal Oficial:** [wisrovi.dev](https://wisrovi.dev)
* 💼 **LinkedIn:** [wisrovi-rodriguez](https://www.linkedin.com/in/wisrovi-rodriguez/)
* 🆔 **ORCID:** [0009-0005-0710-1861](https://orcid.org/0009-0005-0710-1861)
* 📦 **PyPI:** [pypi.org/user/wisrovi/](https://pypi.org/user/wisrovi/)
* 🐙 **GitHub:** [@wisrovi](https://github.com/wisrovi)


