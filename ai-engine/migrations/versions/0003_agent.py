# 第三版在引擎侧添加助手线程、执行轨迹及两张 LangGraph 恢复表。
# 表只保存控制面的账号与 Key 编号，建表顺序不依赖 Flyway。
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME, MEDIUMBLOB, MEDIUMTEXT

revision = "0003_agent"
down_revision = "0002_rag"


def upgrade():
    op.create_table(
        "agent_threads",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.BigInteger, nullable=False),
        sa.Column("scope_level", sa.String(16), nullable=False),
        sa.Column("title", sa.String(128), nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
        sa.Index("idx_agent_threads_owner_updated", "owner_user_id", "updated_at"),
    )
    op.create_table(
        "agent_checkpoints",
        sa.Column("thread_id", sa.String(36), primary_key=True),
        sa.Column("checkpoint_ns", sa.String(64), primary_key=True, server_default=""),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("parent_checkpoint_id", sa.String(64)),
        sa.Column("checkpoint_type", sa.String(32), nullable=False),
        sa.Column("checkpoint_blob", MEDIUMBLOB, nullable=False),
        sa.Column("metadata_json", MEDIUMTEXT, nullable=False),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
    )
    op.create_table(
        "agent_checkpoint_writes",
        sa.Column("thread_id", sa.String(36), primary_key=True),
        sa.Column("checkpoint_ns", sa.String(64), primary_key=True, server_default=""),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("task_id", sa.String(64), primary_key=True),
        sa.Column("task_path", sa.String(255, collation="utf8mb4_bin"), nullable=False,
                  server_default=""),
        sa.Column("idx", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("channel", sa.String(128), nullable=False),
        sa.Column("value_type", sa.String(32), nullable=False),
        sa.Column("value_blob", MEDIUMBLOB, nullable=False),
        # 任务路径用二进制排序，重启后按 LangGraph 约定恢复待处理记录。
        sa.Index("idx_agent_writes_order", "thread_id", "checkpoint_ns", "checkpoint_id",
                 "task_path", "task_id", "idx"),
        mysql_charset="utf8mb4",
    )
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("thread_id", sa.String(36), nullable=False),
        sa.Column("owner_user_id", sa.BigInteger, nullable=False),
        sa.Column("api_key_id", sa.BigInteger),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("user_message", sa.Text, nullable=False),
        sa.Column("final_answer", MEDIUMTEXT),
        sa.Column("steps_json", MEDIUMTEXT, nullable=False),
        sa.Column("total_tokens", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("latency_ms", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", DATETIME(fsp=6), nullable=False),
        sa.Index("idx_agent_runs_thread_created", "thread_id", "created_at"),
        sa.Index("idx_agent_runs_owner", "owner_user_id", "created_at"),
    )


def downgrade():
    for table in ("agent_runs", "agent_checkpoint_writes", "agent_checkpoints", "agent_threads"):
        op.drop_table(table)
