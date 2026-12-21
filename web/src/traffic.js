// 总览与明细使用相同的七种终态。结算待确认属于错误码，不改写响应状态。
// 这里只汇集取回的记录，按 UTC 日期合并不同 Key、模型的统计行。
export const states = {
  SUCCESS:"成功", RATE_LIMITED:"已限流", CLIENT_ABORTED:"已取消",
  INSUFFICIENT_BALANCE:"余额不足", EMPTY_STREAM:"空流", HEARTBEAT_ONLY:"仅心跳", UPSTREAM_ERROR:"上游异常",
};
export const tone = status => status === "SUCCESS" ? "success" :
  ["RATE_LIMITED", "INSUFFICIENT_BALANCE"].includes(status) ? "warning" : "danger";

export function aggregate(rows) {
  const days = new Map();
  for (const row of rows) {
    const day = row.stat_date;
    if (!days.has(day)) days.set(day,{day,cost_micros:0n,saved_micros:0n,request_count:0,error_count:0,total_tokens:0,ttft_sum_ms:0,ttft_count:0});
    const totals = days.get(day);
    // 金额可能超过普通数字的安全范围，跨 Key 合计时保留每一微元。
    totals.cost_micros += BigInt(row.cost_micros ?? 0);
    totals.saved_micros += BigInt(row.saved_micros ?? 0);
    for (const key of ["request_count","error_count","total_tokens","ttft_sum_ms","ttft_count"])
      totals[key] += Number(row[key] ?? 0);
  }
  return [...days.values()].sort((a,b)=>a.day.localeCompare(b.day));
}
