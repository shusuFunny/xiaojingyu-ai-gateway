-- 控制面独占知识库和文档元数据，引擎切片由 Alembic 管理。
-- 生效版本与待建版本分列，下载和查询可以继续使用已生效的索引。
ALTER TABLE channels ADD COLUMN capability VARCHAR(32) NOT NULL DEFAULT 'chat';

CREATE TABLE kb_collections (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(64) NOT NULL,
  description VARCHAR(500) NOT NULL DEFAULT '',
  visibility VARCHAR(16) NOT NULL,
  owner_user_id BIGINT NOT NULL,
  scope_owner_id BIGINT GENERATED ALWAYS AS (CASE WHEN visibility = 'PUBLIC' THEN 0 ELSE owner_user_id END) STORED,
  chunk_size INT NOT NULL DEFAULT 500,
  chunk_overlap INT NOT NULL DEFAULT 80,
  embedding_profile VARCHAR(128),
  embedding_dim INT,
  deleting BOOLEAN NOT NULL DEFAULT FALSE,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  UNIQUE KEY uk_kb_col_scope_name (scope_owner_id, name),
  FOREIGN KEY (owner_user_id) REFERENCES users(id)
);

CREATE TABLE kb_documents (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  collection_id BIGINT NOT NULL,
  uploader_user_id BIGINT NOT NULL,
  filename VARCHAR(255) NOT NULL,
  mime_type VARCHAR(128) NOT NULL,
  file_size BIGINT NOT NULL,
  sha256 CHAR(64) NOT NULL,
  storage_path VARCHAR(512) NOT NULL,
  status VARCHAR(16) NOT NULL,
  active_index_version INT NOT NULL DEFAULT 0,
  latest_index_version INT NOT NULL DEFAULT 1,
  chunk_count INT NOT NULL DEFAULT 0,
  embedding_profile VARCHAR(128),
  embedding_dim INT,
  error_code VARCHAR(64),
  error_message VARCHAR(500),
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  UNIQUE KEY uk_kb_doc_col_sha256 (collection_id, sha256),
  FOREIGN KEY (collection_id) REFERENCES kb_collections(id),
  FOREIGN KEY (uploader_user_id) REFERENCES users(id)
);
