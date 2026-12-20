# 此迁移为 AI 引擎建立切片表，并给文档生效版本查询加索引。
# 表里保留控制面编号，升级与降级都不访问控制面表。
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME, MEDIUMTEXT

revision = "0002_rag"
down_revision = "0001_engine"


def upgrade():
    op.create_table(
        "kb_chunks",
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
    )
    op.create_index(
        "idx_kb_chunks_doc_ver", "kb_chunks",
        ["document_id", "index_version", "chunk_index"],
    )
    op.create_index(
        "idx_kb_chunks_col_doc_ver", "kb_chunks",
        ["collection_id", "document_id", "index_version"],
    )


def downgrade():
    op.drop_table("kb_chunks")
