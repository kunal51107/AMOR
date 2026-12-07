"""Initialize AMOR ownership while retaining legacy research rows."""

import sqlalchemy as sa
from alembic import op

revision = "20261207_byok"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    legacy = inspector.has_table("research_runs") and "user_id" not in {
        column["name"] for column in inspector.get_columns("research_runs")
    }
    if not inspector.has_table("users"):
        op.create_table("users", sa.Column("id", sa.String(36), primary_key=True),
                        sa.Column("email", sa.String(254), unique=True, nullable=False),
                        sa.Column("password_hash", sa.String(), nullable=False),
                        sa.Column("created_at", sa.DateTime(), nullable=False))
    if not inspector.has_table("auth_sessions"):
        op.create_table("auth_sessions", sa.Column("digest", sa.String(64), primary_key=True),
                        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
                        sa.Column("expires_at", sa.DateTime(), nullable=False))
        op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
        op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])
    if not inspector.has_table("provider_credentials"):
        op.create_table("provider_credentials",
                        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
                        sa.Column("kind", sa.String(8), primary_key=True),
                        sa.Column("id", sa.String(36), unique=True, nullable=False),
                        sa.Column("provider", sa.String(), nullable=False), sa.Column("model", sa.String()),
                        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
                        sa.Column("nonce", sa.LargeBinary(12), nullable=False), sa.Column("version", sa.Integer(), nullable=False),
                        sa.Column("status", sa.String(), nullable=False), sa.Column("tested_at", sa.DateTime(), nullable=False))
    if not inspector.has_table("research_runs"):
        op.create_table("research_runs", sa.Column("id", sa.String(36), primary_key=True),
                        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE")),
                        sa.Column("query", sa.String(), nullable=False), sa.Column("provider", sa.String(), nullable=False),
                        sa.Column("request", sa.JSON(), nullable=False), sa.Column("status", sa.String(12), nullable=False),
                        sa.Column("created_at", sa.DateTime(), nullable=False), sa.Column("updated_at", sa.DateTime(), nullable=False),
                        sa.Column("plan", sa.JSON()), sa.Column("usage", sa.JSON()), sa.Column("warnings", sa.JSON(), nullable=False),
                        sa.Column("stop_reason", sa.String()))
        for field in ("user_id", "status", "created_at"):
            op.create_index(f"ix_research_runs_{field}", "research_runs", [field])
    for name, identifier, positioned in (("evidence", sa.String(), True), ("claims", sa.String(), True),
                                         ("reflections", sa.Integer(), False), ("reports", None, False)):
        table = f"research_{name}"
        if inspector.has_table(table):
            continue
        fields = [sa.Column("run_id", sa.String(36), sa.ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True)]
        if identifier is not None:
            fields.append(sa.Column("id", identifier, primary_key=True))
        if positioned:
            fields.append(sa.Column("position", sa.Integer(), nullable=False))
        op.create_table(table, *fields, sa.Column("payload", sa.JSON(), nullable=False))
    if not inspector.has_table("research_events"):
        op.create_table("research_events", sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
                        sa.Column("run_id", sa.String(36), sa.ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False),
                        sa.Column("name", sa.String(), nullable=False), sa.Column("timestamp", sa.DateTime(), nullable=False),
                        sa.Column("payload", sa.JSON(), nullable=False))
        op.create_index("ix_research_events_run_id", "research_events", ["run_id"])
    if legacy:
        if bind.dialect.name == "sqlite":
            op.execute("ALTER TABLE research_runs ADD COLUMN user_id VARCHAR(36) REFERENCES users(id) ON DELETE CASCADE")
        else:
            op.add_column("research_runs", sa.Column("user_id", sa.String(36), nullable=True))
            op.create_foreign_key("fk_research_runs_user_id", "research_runs", "users", ["user_id"], ["id"], ondelete="CASCADE")
        op.create_index("ix_research_runs_user_id", "research_runs", ["user_id"])


def downgrade():
    raise RuntimeError("Use a database backup to roll back this ownership migration.")
