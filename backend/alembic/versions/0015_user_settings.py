from alembic import op
import sqlalchemy as sa

revision = "0015_user_settings"
down_revision = "0014_reader_highlights"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("display_name", sa.String(120), nullable=True))
    op.add_column(
        "users",
        sa.Column("preferences_json", sa.Text(), nullable=False, server_default="{}"),
    )


def downgrade():
    raise RuntimeError("User settings must be preserved; use forward repair")
