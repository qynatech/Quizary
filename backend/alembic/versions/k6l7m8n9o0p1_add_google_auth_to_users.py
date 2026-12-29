"""add google_id and nullable password to users

Revision ID: k6l7m8n9o0p1
Revises: j5k6l7m8n9o0
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "k6l7m8n9o0p1"
down_revision: Union[str, Sequence[str], None] = "j5k6l7m8n9o0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("google_id", sa.String(length=255), nullable=True))
    op.alter_column("users", "password", existing_type=sa.String(length=255), nullable=True)
    op.create_index("uq_users_google_id", "users", ["google_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_users_google_id", table_name="users")
    # Akun Google-only punya password NULL — isi placeholder agar kolom bisa NOT NULL lagi.
    op.execute("UPDATE users SET password = '' WHERE password IS NULL")
    op.alter_column("users", "password", existing_type=sa.String(length=255), nullable=False)
    op.drop_column("users", "google_id")
