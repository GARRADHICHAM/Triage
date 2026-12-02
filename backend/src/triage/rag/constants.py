"""Lightweight constants shared by the database schema and the embedders."""

from typing import Final

# Must match the vector column size in the migrations. Changing it requires a migration
# and a full re-index.
EMBEDDING_DIMENSIONS: Final = 768
