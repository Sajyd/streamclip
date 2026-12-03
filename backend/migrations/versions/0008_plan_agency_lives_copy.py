"""Rename Business → Agency; clarify Pro/Agency multi-live copy.

Pro keeps 2 concurrent lives; Agency (business) keeps up to 5.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03 13:10:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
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

DOWNGRADES = {
    "pro": {
        "name": "Pro",
        "description": "Pour les streamers quotidiens et les émissions longues.",
    },
    "business": {
        "name": "Business",
        "description": "Pour les studios, agences et chaînes multi-émissions.",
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
    connection = op.get_bind()
    for code, values in DOWNGRADES.items():
        connection.execute(
            sa.text(
                "UPDATE plans SET name = :name, description = :description WHERE code = :code"
            ),
            {"name": values["name"], "description": values["description"], "code": code},
        )
