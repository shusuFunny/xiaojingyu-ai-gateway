"""Engine-owned request history and daily totals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = "0001_engine"
down_revision = None


def upgrade():
    op.create_table(
        "request_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("api_key_id", sa.BigInteger),
        sa.Column("api_key_prefix_snapshot", sa.String(24)),
        sa.Column("channel_id", sa.BigInteger),
        sa.Column("channel_name_snapshot", sa.String(64)),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("upstream_model", sa.String(100)),
        sa.Column("stream", sa.Boolean, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("ttft_ms", sa.Integer),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("prompt_tokens", sa.Integer, nullable=False),
        sa.Column("completion_tokens", sa.Integer, nullable=False),
        sa.Column("total_tokens", sa.Integer, nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.String(500)),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
    )
    op.create_table(
        "cost_daily_summary",
        sa.Column("stat_date", sa.Date, primary_key=True),
        sa.Column("api_key_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("model", sa.String(100), primary_key=True),
        *(
            sa.Column(n, sa.BigInteger, nullable=False)
            for n in [
                "request_count",
                "error_count",
                "total_tokens",
                "ttft_sum_ms",
                "ttft_count",
            ]
        ),
    )


def downgrade():
    op.drop_table("cost_daily_summary")
    op.drop_table("request_logs")
