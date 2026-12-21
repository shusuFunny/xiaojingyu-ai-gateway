-- 控制面在这里给用户加会员折扣，给每把 Key 加累计消费，并建立模型价目表。
-- 结算时把当次金额和折扣存进流水，管理员以后改价也不会改变旧账。
ALTER TABLE users
  ADD COLUMN tier VARCHAR(24) NOT NULL DEFAULT 'STANDARD',
  ADD COLUMN discount_bps INT NOT NULL DEFAULT 10000;

ALTER TABLE api_keys
  ADD COLUMN spent_micros BIGINT NOT NULL DEFAULT 0;

-- 历史流水保留原用量，金额从零开始，不用今天的价格追收。
ALTER TABLE quota_ledgers
  ADD COLUMN official_cost_micros BIGINT NOT NULL DEFAULT 0,
  ADD COLUMN cost_micros BIGINT NOT NULL DEFAULT 0,
  ADD COLUMN saved_micros BIGINT NOT NULL DEFAULT 0,
  ADD COLUMN effective_discount_bps INT NOT NULL DEFAULT 10000;

-- 单价按每百万 Token 的微元数保存，本站基价尚未乘入活动折扣。
CREATE TABLE model_prices (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  model VARCHAR(100) NOT NULL UNIQUE,
  display_name VARCHAR(80) NOT NULL,
  provider_tag VARCHAR(32) NOT NULL DEFAULT 'Custom',
  capability VARCHAR(32) NOT NULL DEFAULT 'chat',
  input_price_micros BIGINT NOT NULL DEFAULT 0,
  output_price_micros BIGINT NOT NULL DEFAULT 0,
  official_input_micros BIGINT NOT NULL DEFAULT 0,
  official_output_micros BIGINT NOT NULL DEFAULT 0,
  discount_bps INT NOT NULL DEFAULT 10000,
  promo_badge VARCHAR(48) NOT NULL DEFAULT '',
  is_mock BOOLEAN NOT NULL DEFAULT FALSE,
  description VARCHAR(240) NOT NULL DEFAULT '',
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
);
