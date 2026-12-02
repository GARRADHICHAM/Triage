"""Tables managed outside Alembic, which autogenerate must never touch."""

from typing import Final

# Created and migrated by langgraph-checkpoint-postgres (`AsyncPostgresSaver.setup()`).
LANGGRAPH_TABLES: Final = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


def include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Alembic ``include_name`` hook: ignore externally managed tables."""
    return not (type_ == "table" and name in LANGGRAPH_TABLES)
