// 价格广场、对话页和钱包共用这里的金额格式与试算方法，最终费用以服务端流水为准。
// 从 quote 看三次取整的顺序，从 signedPriceMicros 看调账表单怎样把带正负号的元换成微元。
const integer = value => BigInt(String(value ?? 0));
const million = 1_000_000n;
const bps = 10_000n;
const halfUp = (value, scale) => (value + scale / 2n) / scale;

// 汇总可能是十进制字符串。拆分整数与余数，避免大额账单经过 Number 丢失末位。
export function money(micros) {
  const value = integer(micros);
  const abs = value < 0n ? -value : value;
  return (value < 0n ? "-¥" : "¥") + abs / million + "." + String(abs % million).padStart(6, "0");
}

// 顶栏只显示到分。用绝对值四舍五入后再还原符号，欠费不足半分也要保留负号。
export function balanceLabel(micros) {
  const value = integer(micros);
  const cents = halfUp(value < 0n ? -value : value, 10_000n);
  return (value < 0n ? "-¥" : "¥") + cents / 100n + "." + String(cents % 100n).padStart(2, "0");
}

export function signedPriceMicros(text) {
  const parts = /^([+-]?)(\d+)(?:\.(\d{1,6}))?$/.exec(String(text).trim());
  if (!parts) throw new Error("请填写金额，最多保留六位小数。");
  const [, sign, whole, fraction = ""] = parts;
  // 直接拼十进制位，避免浮点乘法吞掉最后一微元。初始余额可以为零，调账另行判零。
  const micros = BigInt(whole + fraction.padEnd(6, "0"));
  if (micros > 100_000_000_000n) throw new Error("金额的绝对值不能超过 100,000 元。");
  return Number(sign === "-" ? -micros : micros);
}

export function priceMicros(yuan) {
  const text = String(yuan).trim();
  if (!/^\d+(\.\d{1,6})?$/.test(text))
    throw new Error("单价请填写非负金额，最多保留六位小数。");
  const [whole, fraction = ""] = text.split(".");
  const micros = BigInt(whole + fraction.padEnd(6, "0"));
  if (micros > 10_000_000_000n) throw new Error("单价不能超过 10,000 元。");
  // 只有这里已按接口上限校验过的单价才转为 JSON 整数。
  return Number(micros);
}

function decimal(value, digits) {
  const str = String(value).padStart(digits + 1, "0");
  const fraction = str.slice(-digits).replace(/0+$/, "");
  return str.slice(0, -digits) + (fraction ? "." + fraction : "");
}

export function discount(value = 10000) {
  const rate = integer(value);
  if (rate === bps) return "原价";
  if (rate === 0n) return "限时免费";
  return decimal(rate, 3) + " 折";
}

// 柱图和节省占比都只在最后一步换成百分数字符串。分母为零时没有可展示的比例。
export function percent(part, total) {
  const denominator = integer(total);
  return (denominator ? decimal(halfUp(integer(part) * bps, denominator), 2) : "0") + "%";
}

export function quote(price, inputTokens, outputTokens, userBps = 10000) {
  const input = integer(inputTokens);
  const output = integer(outputTokens);
  // 零用量没有折扣，未定价的有效调用只保留账号折扣，与控制面的流水口径一致。
  if (input + output === 0n || !price || price.enabled === false) {
    return {
      official_cost_micros: 0n, base_cost_micros: 0n, cost_micros: 0n, saved_micros: 0n,
      effective_discount_bps: input + output === 0n ? bps : integer(userBps),
    };
  }
  const inPrice = integer(price.input_price_micros);
  const outPrice = integer(price.output_price_micros);
  const officialIn = integer(price.official_input_micros);
  const officialOut = integer(price.official_output_micros);
  // 输入和输出合计后才四舍五入。官方价为零的那一项单独回退到本站基价。
  const official = halfUp(input * (officialIn > 0n ? officialIn : inPrice)
    + output * (officialOut > 0n ? officialOut : outPrice), million);
  const base = halfUp(input * inPrice + output * outPrice, million);
  // 有效单价已经包含两层折扣，只用于展示。试算从基价出发，先取整合并折扣再算实付。
  const rate = halfUp(integer(price.discount_bps ?? 10000) * integer(userBps), bps);
  const cost = halfUp(base * rate, bps);
  return {
    official_cost_micros: official,
    base_cost_micros: base,
    effective_discount_bps: rate,
    cost_micros: cost,
    saved_micros: official > cost ? official - cost : 0n,
  };
}
