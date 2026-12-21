# 这一版给每次调用留下费用快照，并把输入、输出用量和费用加到每日账单里。
# 升级时只从旧请求还原用量，历史费用保持为零，不会套用今天的模型价格。
from alembic import op
import sqlalchemy as sa

revision = "0004_billing_cost"
down_revision = "0003_agent"


def upgrade():
    op.add_column(
        "request_logs",
        sa.Column("official_cost_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "request_logs",
        sa.Column("cost_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "request_logs",
        sa.Column("saved_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "request_logs",
        sa.Column("effective_discount_bps", sa.Integer, nullable=False, server_default=sa.text("10000")),
    )
    op.add_column(
        "cost_daily_summary",
        sa.Column("prompt_tokens", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "cost_daily_summary",
        sa.Column("completion_tokens", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "cost_daily_summary",
        sa.Column("cost_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "cost_daily_summary",
        sa.Column("saved_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )

    # 日账已有的请求数等不能再加一次。若个别日账缺行，顺带从同一组明细补齐。
    op.execute("""
        INSERT INTO cost_daily_summary
            (stat_date, api_key_id, model, request_count, error_count, total_tokens,
             ttft_sum_ms, ttft_count, prompt_tokens, completion_tokens)
        SELECT stat_date, api_key_id, model, requests, errors, tokens, ttft_sum, samples,
               prompt_sum, completion_sum
        FROM (
            SELECT DATE(created_at) AS stat_date, api_key_id, model, COUNT(*) AS requests,
                   SUM(status <> 'SUCCESS') AS errors, SUM(total_tokens) AS tokens,
                   COALESCE(SUM(ttft_ms), 0) AS ttft_sum, COUNT(ttft_ms) AS samples,
                   SUM(prompt_tokens) AS prompt_sum, SUM(completion_tokens) AS completion_sum
            FROM request_logs
            WHERE api_key_id IS NOT NULL
            GROUP BY DATE(created_at), api_key_id, model
        ) AS history
        ON DUPLICATE KEY UPDATE
            prompt_tokens = history.prompt_sum, completion_tokens = history.completion_sum
    """)


def downgrade():
    for name in ("prompt_tokens", "completion_tokens", "cost_micros", "saved_micros"):
        op.drop_column("cost_daily_summary", name)
    for name in ("official_cost_micros", "cost_micros", "saved_micros", "effective_discount_bps"):
        op.drop_column("request_logs", name)
