-- 在无新流量时等待至少 5 秒，待日志队列和补偿任务收敛后执行。
-- 以下四个结果集均应为空。一次请求的账本号对应引擎日志主键，不是 Agent 运行号。
START TRANSACTION WITH CONSISTENT SNAPSHOT;

-- 每把 Key 的累计用量必须与全部流水相符，未用过的 Key 按零计算。
SELECT k.id, k.used_tokens, COALESCE(SUM(q.total_tokens),0) AS ledger_tokens
FROM api_keys k LEFT JOIN quota_ledgers q ON k.id=q.api_key_id
GROUP BY k.id,k.used_tokens HAVING k.used_tokens <> ledger_tokens;

SELECT request_id,COUNT(*) AS charges FROM quota_ledgers
GROUP BY request_id HAVING COUNT(*) > 1;

-- 双向核对漏记、错扣、幽灵扣费以及断流产生流水的情况。
SELECT q.request_id, q.api_key_id, l.status, q.total_tokens
FROM quota_ledgers q LEFT JOIN request_logs l ON l.id = q.request_id
WHERE l.id IS NULL OR l.status = 'CLIENT_ABORTED' OR l.status <> 'SUCCESS'
 OR NOT (l.api_key_id <=> q.api_key_id) OR l.total_tokens <> q.total_tokens OR q.total_tokens <= 0
UNION ALL
SELECT l.id,l.api_key_id,l.status,l.total_tokens
FROM request_logs l LEFT JOIN quota_ledgers q ON l.id = q.request_id
WHERE l.status='SUCCESS' AND l.total_tokens>0 AND q.id IS NULL;

SELECT id,api_key_id,created_at FROM request_logs WHERE error_code = 'SETTLEMENT_PENDING';
COMMIT;
