-- 这次升级给用户加上钱包，并用流水记录每一笔余额变化。
-- 先记住升级前的最后一笔用量编号，核账时就不会把旧消费当成漏扣款。
ALTER TABLE users
  ADD COLUMN balance_micros BIGINT NOT NULL DEFAULT 0,
  ADD COLUMN total_recharged_micros BIGINT NOT NULL DEFAULT 0;

-- 标记该笔额度流水是否已联动写入钱包扣费，并固化 V4 切点流水号防止后续新正费流水漏标
ALTER TABLE quota_ledgers
  ADD COLUMN billed_wallet BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE wallet_cutover (
  id TINYINT PRIMARY KEY,
  legacy_max_ledger_id BIGINT NOT NULL DEFAULT 0,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);
INSERT INTO wallet_cutover (id, legacy_max_ledger_id)
SELECT 1, COALESCE(MAX(id), 0) FROM quota_ledgers;

-- 不可变钱包流水账本（正数入账、负数消费/调减，按 (ref_type, ref_id) 全局幂等）
CREATE TABLE wallet_transactions (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id BIGINT NOT NULL,
  kind VARCHAR(24) NOT NULL,
  delta_micros BIGINT NOT NULL,
  balance_after_micros BIGINT NOT NULL,
  ref_type VARCHAR(24) NOT NULL,
  ref_id VARCHAR(64) NOT NULL,
  note VARCHAR(200) NOT NULL DEFAULT '',
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  UNIQUE KEY uk_wallet_ref (ref_type, ref_id),
  INDEX idx_wallet_user_id (user_id, id)
);

-- 兑换码 / 体验金目录
CREATE TABLE redemption_codes (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  code VARCHAR(48) NOT NULL UNIQUE,
  name VARCHAR(80) NOT NULL,
  amount_micros BIGINT NOT NULL,
  max_uses INT NOT NULL DEFAULT 1,
  used_count INT NOT NULL DEFAULT 0,
  is_public_demo BOOLEAN NOT NULL DEFAULT FALSE,
  expires_at DATETIME(6) NULL,
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  created_by BIGINT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);

-- 用户兑换凭证（同一用户对同一兑换码最多核销一次）
CREATE TABLE redemption_claims (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  code_id BIGINT NOT NULL,
  user_id BIGINT NOT NULL,
  amount_micros BIGINT NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  UNIQUE KEY uk_claim_code_user (code_id, user_id),
  INDEX idx_claim_user (user_id, id)
);
