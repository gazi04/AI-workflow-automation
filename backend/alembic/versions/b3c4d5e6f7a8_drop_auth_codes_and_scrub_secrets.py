"""drop auth_codes and remove webhook secrets from workflow_runs

The Google callback now sets the login cookies itself, so nothing stores tokens in
plaintext any more. Webhook calls authenticated with ?secret= used to save it.

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-30 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, Sequence[str], None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index(op.f("ix_auth_codes_code"), table_name="auth_codes")
    op.drop_table("auth_codes")
    # jsonb_exists() is the `?` operator, which drivers can mistake for a parameter.
    op.execute(
        "UPDATE workflow_runs SET trigger_data = trigger_data #- '{query,secret}' "
        "WHERE jsonb_exists(trigger_data -> 'query', 'secret')"
    )


def downgrade() -> None:
    # The removed secrets are gone for good, on purpose.
    op.create_table(
        "auth_codes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=255), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_auth_codes_code"), "auth_codes", ["code"], unique=True)
