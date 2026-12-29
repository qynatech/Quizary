"""add form collaborators

Revision ID: l7m8n9o0p1q2
Revises: k6l7m8n9o0p1
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "l7m8n9o0p1q2"
down_revision: Union[str, Sequence[str], None] = "k6l7m8n9o0p1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "form_collaborators",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["form_id"], ["forms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("form_id", "user_id", name="uq_form_collaborators_form_user"),
    )
    op.create_index("idx_form_collaborators_user", "form_collaborators", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_form_collaborators_user", table_name="form_collaborators")
    op.drop_table("form_collaborators")
