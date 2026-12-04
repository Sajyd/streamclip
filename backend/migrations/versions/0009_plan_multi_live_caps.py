"""Re-assert Pro=2 / Agency=5 concurrent lives (idempotent).

Prod still showed "1 live à la fois" / Business when 0007–0008 had not
landed. Re-apply caps and Agency copy so pricing and entitlements match.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04 09:20:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPDATES = {
    "pro": {
        "name": "Pro",
        "description": "Pour les streamers quotidiens — jusqu’à 2 lives à la fois.",
        "streams": 2,
    },
    "business": {
        "name": "Agency",
        "description": "Pour les studios et agences — jusqu’à 5 lives à la fois.",
        "streams": 5,
    },
}


def upgrade() -> None:
    connection = op.get_bind()
    for code, values in UPDATES.items():
        connection.execute(
            sa.text(
                "UPDATE plans SET name = :name, description = :description,"
                " max_concurrent_streams = :streams WHERE code = :code"
            ),
            {
                "name": values["name"],
                "description": values["description"],
                "streams": values["streams"],
                "code": code,
            },
        )


def downgrade() -> None:
    # Caps stay; earlier revisions own the downgrade path for names/streams.
    pass
