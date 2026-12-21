# 这里描述 Alembic 管理的引擎表，包括计费日志、知识库切片和助手线程。
# logs 保存控制面结算时的原价、实付、节省和折扣，daily 供按天查用量和账单。
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME, MEDIUMBLOB, MEDIUMTEXT

metadata = sa.MetaData()
logs = sa.Table(
    "request_logs",
    metadata,
    # 每条明细用请求号做主键；保存当时的 Key 前缀和渠道名，日后改名仍能追溯。
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("api_key_id", sa.BigInteger),
    sa.Column("api_key_prefix_snapshot", sa.String(24)),
    sa.Column("channel_id", sa.BigInteger),
    sa.Column("channel_name_snapshot", sa.String(64)),
    sa.Column("model", sa.String(100), nullable=False),
    sa.Column("upstream_model", sa.String(100)),
    sa.Column("stream", sa.Boolean, nullable=False),
    sa.Column("status", sa.String(32), nullable=False),
    # 首字耗时允许留空，总耗时和输入、输出、总用量另行记录。
    sa.Column("ttft_ms", sa.Integer),
    sa.Column("latency_ms", sa.Integer, nullable=False),
    sa.Column("prompt_tokens", sa.Integer, nullable=False),
    sa.Column("completion_tokens", sa.Integer, nullable=False),
    sa.Column("total_tokens", sa.Integer, nullable=False),
    # 没有计费的请求也要有确定的快照，10000 表示按原价，不能误读为限时免费。
    sa.Column("official_cost_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column("cost_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column("saved_micros", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    sa.Column("effective_discount_bps", sa.Integer, nullable=False, server_default=sa.text("10000")),
    sa.Column("error_code", sa.String(64)),
    sa.Column("error_message", sa.String(500)),
    sa.Column("created_at", DATETIME(fsp=6), nullable=False),
)
daily = sa.Table(
    "cost_daily_summary",
    metadata,
    # 同一天、同一把 Key、同一模型共用一行汇总；首字耗时用总和及有效次数保留平均值所需的数据。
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
    *(
        sa.Column(n, sa.BigInteger, nullable=False, server_default=sa.text("0"))
        for n in ("prompt_tokens", "completion_tokens", "cost_micros", "saved_micros")
    ),
)

chunks = sa.Table(
    "kb_chunks",
    metadata,
    sa.Column("id", sa.BigInteger, primary_key=True),
    sa.Column("collection_id", sa.BigInteger, nullable=False),
    sa.Column("document_id", sa.BigInteger, nullable=False),
    sa.Column("index_version", sa.Integer, nullable=False),
    sa.Column("chunk_index", sa.Integer, nullable=False),
    sa.Column("source_title", sa.String(255), nullable=False),
    sa.Column("section_path", sa.String(255)),
    sa.Column("page_no", sa.Integer),
    sa.Column("content", MEDIUMTEXT, nullable=False),
    sa.Column("token_count", sa.Integer, nullable=False),
    sa.Column("created_at", DATETIME(fsp=6), nullable=False),
    # 跨后端只保留编号，Flyway 与 Alembic 因而均能先迁移空库。
    sa.Index("idx_kb_chunks_doc_ver", "document_id", "index_version", "chunk_index"),
    sa.Index("idx_kb_chunks_col_doc_ver", "collection_id", "document_id", "index_version"),
)

agent_threads = sa.Table(
    "agent_threads", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("owner_user_id", sa.BigInteger, nullable=False),
    sa.Column("scope_level", sa.String(16), nullable=False),
    sa.Column("title", sa.String(128), nullable=False),
    sa.Column("created_at", DATETIME(fsp=6), nullable=False),
    sa.Column("updated_at", DATETIME(fsp=6), nullable=False),
    sa.Index("idx_agent_threads_owner_updated", "owner_user_id", "updated_at"),
)

agent_checkpoints = sa.Table(
    "agent_checkpoints", metadata,
    sa.Column("thread_id", sa.String(36), primary_key=True),
    sa.Column("checkpoint_ns", sa.String(64), primary_key=True, server_default=""),
    sa.Column("checkpoint_id", sa.String(64), primary_key=True),
    sa.Column("parent_checkpoint_id", sa.String(64)),
    sa.Column("checkpoint_type", sa.String(32), nullable=False),
    sa.Column("checkpoint_blob", MEDIUMBLOB, nullable=False),
    sa.Column("metadata_json", MEDIUMTEXT, nullable=False),
    sa.Column("created_at", DATETIME(fsp=6), nullable=False),
)

agent_checkpoint_writes = sa.Table(
    "agent_checkpoint_writes", metadata,
    sa.Column("thread_id", sa.String(36), primary_key=True),
    sa.Column("checkpoint_ns", sa.String(64), primary_key=True, server_default=""),
    sa.Column("checkpoint_id", sa.String(64), primary_key=True),
    sa.Column("task_id", sa.String(64), primary_key=True),
    sa.Column("task_path", sa.String(255, collation="utf8mb4_bin"), nullable=False, server_default=""),
    sa.Column("idx", sa.Integer, primary_key=True, autoincrement=False),
    sa.Column("channel", sa.String(128), nullable=False),
    sa.Column("value_type", sa.String(32), nullable=False),
    sa.Column("value_blob", MEDIUMBLOB, nullable=False),
    # 路径按字面排序，避免默认的不区分大小写排序改变待恢复写入的先后。
    sa.Index("idx_agent_writes_order", "thread_id", "checkpoint_ns", "checkpoint_id",
             "task_path", "task_id", "idx"),
    mysql_charset="utf8mb4",
)

agent_runs = sa.Table(
    "agent_runs", metadata,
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
