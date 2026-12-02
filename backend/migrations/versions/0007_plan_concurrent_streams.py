"""Raise concurrent live caps: Pro=2, Business=5; keep Free at 3 clips/live.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02 18:40:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# How many lives may run at once. Other tiers stay at the schema default (1).
CONCURRENT_STREAMS = {
    "pro": 2,
    "business": 5,
}


def upgrade() -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "UPDATE plans SET max_clips_per_session = 3"
            " WHERE code = 'free' AND (max_clips_per_session IS DISTINCT FROM 3)"
        )
    )
    for code, streams in CONCURRENT_STREAMS.items():
        connection.execute(
            sa.text(
                "UPDATE plans SET max_concurrent_streams = :streams WHERE code = :code"
            ),
            {"streams": streams, "code": code},
        )


def downgrade() -> None:
    connection = op.get_bind()
    for code in CONCURRENT_STREAMS:
        connection.execute(
            sa.text("UPDATE plans SET max_concurrent_streams = 1 WHERE code = :code"),
            {"code": code},
        )
