-- 停止新流量后至少等 5 秒，待日志队列和补偿任务收敛，再用同一份快照核对引擎与控制面的账。
-- 前五项查用量与费用，后两项查钱包与兑换，七个结果集都应为空。
-- 只比对当时保存的用量和微元，不套用今天的模型价、用户折扣或兑换码面额。
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION WITH CONSISTENT SNAPSHOT;

-- 1. 未使用的 Key 也要核对，不能被内连接漏掉。
SELECT k.id, k.used_tokens, COALESCE(SUM(q.total_tokens), 0) AS ledger_tokens,
       k.spent_micros, COALESCE(SUM(q.cost_micros), 0) AS ledger_micros
FROM api_keys k LEFT JOIN quota_ledgers q ON k.id=q.api_key_id
GROUP BY k.id, k.used_tokens, k.spent_micros
HAVING k.used_tokens <> ledger_tokens OR k.spent_micros <> ledger_micros;

-- 2. 引擎请求号即幂等键，重试不能多写一笔。
SELECT request_id,COUNT(*) AS charges FROM quota_ledgers
GROUP BY request_id HAVING COUNT(*) > 1;

-- 3. 先从流水找缺失或不符的日志，再反查漏记。免费成功也必须有流水。
SELECT 'ledger_mismatch' AS issue, q.request_id, q.api_key_id, l.status, q.total_tokens
FROM quota_ledgers q LEFT JOIN request_logs l ON l.id = q.request_id
WHERE l.id IS NULL OR l.status <> 'SUCCESS' OR q.status <> 'SUCCESS' OR q.total_tokens <= 0
   OR NOT (l.api_key_id <=> q.api_key_id) OR l.model <> q.model
   OR l.prompt_tokens <> q.prompt_tokens OR l.completion_tokens <> q.completion_tokens
   OR l.total_tokens <> q.total_tokens
   OR l.official_cost_micros <> q.official_cost_micros OR l.cost_micros <> q.cost_micros
   OR l.saved_micros <> q.saved_micros OR l.effective_discount_bps <> q.effective_discount_bps
UNION ALL
-- CLIENT_ABORTED 等失败和零用量即便没有流水，也必须核对日志自身的三项金额和默认折扣。
SELECT IF(l.status = 'SUCCESS' AND l.total_tokens > 0, 'missing_ledger', 'invalid_free_log'),
       l.id, l.api_key_id, l.status, l.total_tokens
FROM request_logs l LEFT JOIN quota_ledgers q ON l.id = q.request_id
WHERE q.id IS NULL AND (
    (l.status = 'SUCCESS' AND l.total_tokens > 0)
    OR (l.status = 'INSUFFICIENT_BALANCE'
        AND (l.prompt_tokens <> 0 OR l.completion_tokens <> 0 OR l.total_tokens <> 0))
    OR l.official_cost_micros <> 0 OR l.cost_micros <> 0 OR l.saved_micros <> 0
    OR l.effective_discount_bps <> 10000
);

-- 4. 尚未收到结算确认的日志需要单独追查。
SELECT l.id, l.api_key_id, l.created_at FROM request_logs l WHERE l.error_code = 'SETTLEMENT_PENDING';

-- 5. 日汇总按原请求的 UTC 日期归属。没有 Key 的日志不进日表，反向连接还要找出多余的日行。
WITH expected AS (
    SELECT DATE(l.created_at) AS stat_date, l.api_key_id, l.model,
           COUNT(*) AS request_count, SUM(l.status <> 'SUCCESS') AS error_count,
           SUM(l.prompt_tokens) AS prompt_tokens, SUM(l.completion_tokens) AS completion_tokens,
           SUM(l.total_tokens) AS total_tokens, SUM(l.cost_micros) AS cost_micros,
           SUM(l.saved_micros) AS saved_micros
    FROM request_logs l
    WHERE l.api_key_id IS NOT NULL
    GROUP BY DATE(l.created_at), l.api_key_id, l.model
)
SELECT IF(d.stat_date IS NULL, 'missing_daily', 'daily_mismatch') AS issue,
       e.stat_date, e.api_key_id, e.model
FROM expected e LEFT JOIN cost_daily_summary d
  ON d.stat_date = e.stat_date AND d.api_key_id = e.api_key_id AND d.model = e.model
WHERE d.stat_date IS NULL OR d.request_count <> e.request_count OR d.error_count <> e.error_count
   OR d.prompt_tokens <> e.prompt_tokens OR d.completion_tokens <> e.completion_tokens
   OR d.total_tokens <> e.total_tokens OR d.cost_micros <> e.cost_micros OR d.saved_micros <> e.saved_micros
UNION ALL
SELECT 'extra_daily', d.stat_date, d.api_key_id, d.model
FROM cost_daily_summary d LEFT JOIN expected e
  ON d.stat_date = e.stat_date AND d.api_key_id = e.api_key_id AND d.model = e.model
WHERE e.stat_date IS NULL;

-- 6. 没有流水的账户也要核对。负调账会减少余额，但不能冲减累计入账。
SELECT u.id, u.balance_micros, COALESCE(SUM(w.delta_micros), 0) AS ledger_balance,
       u.total_recharged_micros,
       COALESCE(SUM(CASE WHEN w.delta_micros > 0 THEN w.delta_micros ELSE 0 END), 0) AS ledger_recharged
FROM users u LEFT JOIN wallet_transactions w ON w.user_id = u.id
GROUP BY u.id, u.balance_micros, u.total_recharged_micros
HAVING u.balance_micros <> ledger_balance OR u.total_recharged_micros <> ledger_recharged;

-- 7. 切点丢失时单独报错，避免与 NULL 比较让漏标的正费流水全部逃过检查。
SELECT 'missing_cutover' AS issue, '1' AS reference_id
WHERE NOT EXISTS (SELECT 1 FROM wallet_cutover WHERE id = 1)
UNION ALL
SELECT 'missing_wallet_flag', q.request_id
FROM quota_ledgers q
WHERE q.id > (SELECT legacy_max_ledger_id FROM wallet_cutover WHERE id = 1)
  AND q.cost_micros > 0 AND q.billed_wallet <> TRUE
UNION ALL
-- 请求号和钱包引用各自唯一。先按请求找扣款，再从扣款反查，不能把历史或免费流水当成已扣款。
SELECT 'usage_mismatch', q.request_id
FROM quota_ledgers q LEFT JOIN api_keys k ON k.id = q.api_key_id
LEFT JOIN wallet_transactions w ON w.ref_type = 'USAGE' AND w.ref_id = q.request_id
WHERE q.billed_wallet = TRUE AND (
    q.cost_micros <= 0 OR k.id IS NULL OR w.id IS NULL OR w.kind <> 'USAGE_DEBIT'
    OR w.user_id <> k.user_id OR w.delta_micros <> -q.cost_micros
)
UNION ALL
SELECT 'orphan_usage', w.ref_id
FROM wallet_transactions w LEFT JOIN quota_ledgers q
  ON q.request_id = w.ref_id AND q.billed_wallet = TRUE
WHERE w.ref_type = 'USAGE' AND q.id IS NULL
UNION ALL
-- 从目录起查才能发现没有凭证但计数非零的码。只报编号，不在排障输出里泄露兑换码。
SELECT 'code_count_mismatch', CAST(c.id AS CHAR)
FROM redemption_codes c LEFT JOIN redemption_claims r ON r.code_id = c.id
GROUP BY c.id, c.used_count
HAVING c.used_count <> COUNT(r.id)
UNION ALL
-- 钱包引用的是核销凭证号。把编号转为文本，避免 MySQL 把带后缀的错误引用也转成同一个数字。
SELECT 'redemption_mismatch', CAST(r.id AS CHAR)
FROM redemption_claims r LEFT JOIN redemption_codes c ON c.id = r.code_id
LEFT JOIN wallet_transactions w ON w.ref_type = 'REDEMPTION' AND w.ref_id = CAST(r.id AS CHAR)
WHERE c.id IS NULL OR w.id IS NULL OR w.kind <> 'REDEEM'
   OR w.user_id <> r.user_id OR w.delta_micros <> r.amount_micros
UNION ALL
SELECT 'orphan_redemption', w.ref_id
FROM wallet_transactions w LEFT JOIN redemption_claims r ON w.ref_id = CAST(r.id AS CHAR)
WHERE w.ref_type = 'REDEMPTION' AND r.id IS NULL;

COMMIT;
