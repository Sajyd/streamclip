"""Creator like / dislike on a highlight, read by later analysis.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-10 18:40:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "highlight_candidates",
        sa.Column(
            "reaction",
            sa.Enum(
                "like",
                "dislike",
                name="reaction",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("highlight_candidates", "reaction")
