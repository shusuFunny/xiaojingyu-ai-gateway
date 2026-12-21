// 钱包在这里接收用量扣费、开户赠额、兑换和管理员调账，并对用户展示自己的明细。
// 先看 lockUser 和 post 如何统一入账，再看 redeem 与 adjust 如何防重复、清缓存。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.math.BigDecimal;
import java.security.SecureRandom;
import java.sql.Timestamp;
import java.time.*;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.*;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;

@RestController
class Wallet {
  static final long MAX_AMOUNT = 100_000_000_000L;
  private static final SecureRandom RANDOM = new SecureRandom();
  private static final String ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  private final Data d;
  private final Access access;
  private final Keys keys;
  private final TransactionTemplate tx;

  Wallet(Data d, Access access, Keys keys, TransactionTemplate tx) {
    this.d = d;
    this.access = access;
    this.keys = keys;
    this.tx = tx;
  }

  // 调用方持有 Keys 的锁和数据库事务。先锁用户，停用也不阻断已在途的用量结算。
  static long lockUser(Data d, long owner) {
    var user = d.one("select balance_micros from users where id=? for update", owner);
    if (user == null) throw new Fault(404, "USER_NOT_FOUND");
    return num(user, "balance_micros");
  }

  // 只接受刚锁定或刚开户的余额。正向入账才增加累计充值，扣费和调减都不能冲抵它。
  static long post(Data d, long owner, long before, long delta, String kind,
      String refType, String refId, String note) {
    long after = Math.addExact(before, delta);
    d.db.update("update users set balance_micros=?,"
        + "total_recharged_micros=total_recharged_micros+? where id=?",
        after, Math.max(0L, delta), owner);
    d.db.update("""
        insert into wallet_transactions
          (user_id,kind,delta_micros,balance_after_micros,ref_type,ref_id,note)
        values(?,?,?,?,?,?,?)
        """, owner, kind, delta, after, refType, refId, note);
    return after;
  }

  private static Map<String, Object> transactionView(Map<String, Object> row) {
    var result = new LinkedHashMap<>(row);
    for (String field : List.of("delta_micros", "balance_after_micros"))
      result.put(field, browserMicros(num(row, field)));
    return result;
  }

  private Map<String, Object> transaction(String type, String ref) {
    return transactionView(d.one(
        "select * from wallet_transactions where ref_type=? and ref_id=?", type, ref));
  }

  @GetMapping("/api/wallet")
  Map<String, Object> summary(HttpServletRequest request) {
    // 同一快照里取余额、累计消费和明细。旧 Key 上 V3 的累计金额不属于钱包。
    return tx.execute(status -> {
      var user = access.account(request);
      long owner = num(user, "id");
      long credited = d.db.queryForObject(
          "select total_recharged_micros from users where id=?", Long.class, owner);
      BigDecimal spent = d.db.queryForObject("""
          select coalesce(-sum(delta_micros),0) from wallet_transactions
          where user_id=? and kind='USAGE_DEBIT'
          """, BigDecimal.class, owner);
      var codes = d.db.queryForList("""
          select c.id,c.code,c.name,c.amount_micros,c.max_uses,c.used_count,c.expires_at,
            exists(select 1 from redemption_claims r where r.code_id=c.id and r.user_id=?) as claimed
          from redemption_codes c where c.is_public_demo=1 and c.enabled=1
            and (c.expires_at is null or c.expires_at>utc_timestamp(6)) order by c.id desc
          """, owner).stream().map(Wallet::codeView).toList();
      var recent = d.db.queryForList(
          "select * from wallet_transactions where user_id=? order by id desc limit 100", owner)
          .stream().map(Wallet::transactionView).toList();
      // SUM 可能超出单行 BIGINT 的范围，先保留精确整数再决定是否向浏览器传文本。
      var total = spent.toBigIntegerExact();
      return Map.of("user_id", owner, "username", user.get("username"), "tier", user.get("tier"),
          "discount_bps", user.get("discount_bps"),
          "balance_micros", browserMicros(num(user, "balance_micros")),
          "total_recharged_micros", browserMicros(credited),
          "total_spent_micros", total.bitLength() > 53 ? total.toString() : total.longValueExact(),
          "public_codes", codes, "transactions", recent);
    });
  }

  // 不论输错还是兑换成功均计一次，计数与首次设置过期时间在 Redis 中原子执行。
  private static final DefaultRedisScript<Long> ATTEMPTS = new DefaultRedisScript<>("""
      local n=redis.call('INCR',KEYS[1])
      if n==1 then redis.call('EXPIRE',KEYS[1],60) end
      return n
      """, Long.class);

  @PostMapping("/api/wallet/redeem")
  Map<String, Object> redeem(HttpServletRequest request, @RequestBody JsonNode body) {
    synchronized (keys) {
      long owner = num(access.account(request), "id");
      Long attempts = access.redis.execute(ATTEMPTS, List.of(access.prefix + "redeem:" + owner));
      if (attempts == null) throw new Fault(503, "REDIS_UNAVAILABLE");
      if (attempts > 20) throw new Fault(429, "REDEEM_RATE_LIMITED");
      String code = field(body, "code", null, 48);
      require(code);
      return tx.execute(status -> {
        long before = lockUser(d, owner);
        // 先用唯一索引找编号，不在二级索引上加锁。核销、编辑、删除都从主键拿行锁，
        // 避免删除持主键等码值、核销持码值等主键。锁定后再次核对，防止并发改码。
        var found = d.one("select id,code from redemption_codes where code=?", code);
        if (found == null) throw new Fault(404, "CODE_NOT_FOUND");
        var row = lockedCode(num(found, "id"));
        if (!found.get("code").equals(row.get("code"))) throw new Fault(404, "CODE_NOT_FOUND");
        if (!enabled(row.get("enabled"))) throw new Fault(400, "CODE_DISABLED");
        var expiry = expiryOf(row);
        if (expiry != null && !expiry.isAfter(LocalDateTime.now(ZoneOffset.UTC)))
          throw new Fault(400, "CODE_EXPIRED");
        long id = num(row, "id");
        // 先检查本人凭证。最后一位领取者再次提交，也应看到“已领取”。
        if (d.one("select id from redemption_claims where code_id=? and user_id=? for update",
            id, owner) != null) throw new Fault(409, "CODE_ALREADY_CLAIMED");
        if (num(row, "used_count") >= num(row, "max_uses")) throw new Fault(409, "CODE_EXHAUSTED");
        long amount = num(row, "amount_micros");
        long claim = d.insert(
            "insert into redemption_claims(code_id,user_id,amount_micros) values(?,?,?)",
            id, owner, amount);
        d.db.update("update redemption_codes set used_count=used_count+1 where id=?", id);
        String ref = Long.toString(claim);
        long after = post(d, owner, before, amount, "REDEEM", "REDEMPTION", ref, (String) row.get("name"));
        keys.clearUserCache(owner);
        return Map.of("redeemed", true, "amount_micros", amount, "balance_micros", browserMicros(after),
            "transaction", transaction("REDEMPTION", ref));
      });
    }
  }

  @PostMapping("/api/admin/users/{id}/wallet")
  Map<String, Object> adjust(HttpServletRequest request, @PathVariable long id,
      @RequestBody JsonNode body) {
    synchronized (keys) {
      access.admin(request);
      long delta = number(body, "delta_micros", 0, -MAX_AMOUNT, MAX_AMOUNT);
      if (delta == 0) throw new Fault(400, "INVALID_DELTA_MICROS");
      String note = field(body, "note", null, 200);
      require(note);
      String ref = field(body, "request_id", UUID.randomUUID().toString(), 64);
      return tx.execute(status -> {
        long before = lockUser(d, id);
        // 幂等号在所有用户间唯一，核对目标、来源和内容后才允许返回旧流水。
        var old = d.one("""
            select * from wallet_transactions where ref_type='ADMIN' and ref_id=? for update
            """, ref);
        if (old != null) {
          if (!"ADMIN_ADJUST".equals(old.get("kind")) || num(old, "user_id") != id
              || num(old, "delta_micros") != delta || !note.equals(old.get("note")))
            throw new Fault(409, "IDEMPOTENCY_CONFLICT");
          return Map.of("deduplicated", true, "balance_micros", browserMicros(before),
              "transaction", transactionView(old));
        }
        // 只限制主动调减。欠费时小额正向充值即使还没补到零也应入账。
        if (delta < 0 && before < -delta) throw new Fault(400, "INSUFFICIENT_BALANCE");
        long after = post(d, id, before, delta, "ADMIN_ADJUST", "ADMIN", ref, note);
        keys.clearUserCache(id);
        return Map.of("deduplicated", false, "balance_micros", browserMicros(after),
            "transaction", transaction("ADMIN", ref));
      });
    }
  }

  // DATETIME 没有时区，统一按 UTC 存取，不随控制面机器的本地时区移动。
  private static LocalDateTime expiryOf(Map<String, Object> row) {
    Object value = row.get("expires_at");
    return value instanceof Timestamp stamp ? stamp.toLocalDateTime() : (LocalDateTime) value;
  }

  private static LocalDateTime expiry(JsonNode body, Map<String, Object> old) {
    if (!body.has("expires_at")) return expiryOf(old);
    if (body.get("expires_at").isNull()) return null;
    try {
      var time = OffsetDateTime.parse(field(body, "expires_at", null, 40));
      if (!time.getOffset().equals(ZoneOffset.UTC) || time.getYear() < 1000 || time.getYear() > 9999)
        throw new Fault(400, "INVALID_EXPIRES_AT");
      return time.toLocalDateTime().truncatedTo(ChronoUnit.MICROS);
    } catch (DateTimeParseException e) {
      throw new Fault(400, "INVALID_EXPIRES_AT");
    }
  }

  private static Map<String, Object> codeView(Map<String, Object> row) {
    var out = new LinkedHashMap<>(row);
    for (String key : List.of("is_public_demo", "enabled", "claimed"))
      if (row.containsKey(key)) out.put(key, enabled(row.get(key)));
    var expiry = expiryOf(row);
    out.put("expires_at", expiry == null ? null : expiry.toInstant(ZoneOffset.UTC).toString());
    return out;
  }

  @GetMapping("/api/admin/redemptions")
  List<Map<String, Object>> list(HttpServletRequest request) {
    access.admin(request);
    return d.db.queryForList("select * from redemption_codes order by id desc")
        .stream().map(Wallet::codeView).toList();
  }

  String randomCode() {
    var code = new StringBuilder("XJY");
    for (int i = 0; i < 12; i++) {
      if (i % 4 == 0) code.append('-');
      code.append(ALPHABET.charAt(RANDOM.nextInt(ALPHABET.length())));
    }
    return code.toString();
  }

  private Map<String, Object> lockedCode(long id) {
    var row = d.one("select * from redemption_codes where id=? for update", id);
    if (row == null) throw new Fault(404, "CODE_NOT_FOUND");
    return row;
  }

  // 只允许改运营配置。已领次数和创建者由服务端决定，历史凭证保留领取当时的面额。
  private Map<String, Object> saveCode(JsonNode body, Map<String, Object> old,
      String code, Long creator) {
    boolean creating = old.isEmpty();
    String name = field(body, "name", (String) old.get("name"), 80);
    require(name);
    long amount = number(body, "amount_micros", creating ? 0 : num(old, "amount_micros"), 1, MAX_AMOUNT);
    if (amount == 0) throw new Fault(400, "MISSING_FIELD");
    long limit = number(body, "max_uses", creating ? 1 : num(old, "max_uses"), 0, 100_000);
    if (!creating && limit < num(old, "used_count")) throw new Fault(400, "MAX_USES_BELOW_USED");
    if (limit == 0) throw new Fault(400, "INVALID_NUMBER");
    boolean demo = flag(body, "is_public_demo", enabled(old.get("is_public_demo")));
    boolean active = flag(body, creating ? null : old);
    var expires = expiry(body, old);
    long id;
    if (creating) {
      id = d.insert("""
          insert into redemption_codes(code,name,amount_micros,max_uses,is_public_demo,
            expires_at,enabled,created_by) values(?,?,?,?,?,?,?,?)
          """, code, name, amount, limit, demo, expires, active, creator);
    } else {
      id = num(old, "id");
      d.db.update("""
          update redemption_codes set code=?,name=?,amount_micros=?,max_uses=?,is_public_demo=?,
            expires_at=?,enabled=? where id=?
          """, code, name, amount, limit, demo, expires, active, id);
    }
    return codeView(d.one("select * from redemption_codes where id=?", id));
  }

  @PostMapping("/api/admin/redemptions")
  Map<String, List<Map<String, Object>>> create(HttpServletRequest request, @RequestBody JsonNode body) {
    access.admin(request);
    long creator = num(access.account(request), "id");
    String custom = field(body, "code", null, 48);
    long count = number(body, "count", 1, 1, 20);
    if (custom != null && count != 1) throw new Fault(400, "INVALID_COUNT");
    try {
      synchronized (keys) {
        // 让唯一索引裁决重码。异常穿出整个批次事务后再转成 409，不能保留前半批。
        return tx.execute(status -> {
          var items = new ArrayList<Map<String, Object>>();
          for (int i = 0; i < count; i++)
            items.add(saveCode(body, Map.of(), custom == null ? randomCode() : custom, creator));
          return Map.of("items", items);
        });
      }
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "CODE_EXISTS");
    }
  }

  @PatchMapping("/api/admin/redemptions/{id}")
  Map<String, Object> patch(HttpServletRequest request, @PathVariable long id,
      @RequestBody JsonNode body) {
    access.admin(request);
    if (!body.isObject()) throw new Fault(400, "INVALID_CODE");
    try {
      synchronized (keys) {
        return tx.execute(status -> {
          var old = lockedCode(id);
          String code = field(body, "code", (String) old.get("code"), 48);
          return saveCode(body, old, code, null);
        });
      }
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "CODE_EXISTS");
    }
  }

  @DeleteMapping("/api/admin/redemptions/{id}")
  Map<String, Boolean> delete(HttpServletRequest request, @PathVariable long id) {
    access.admin(request);
    synchronized (keys) {
      return tx.execute(status -> {
        // 与核销锁同一行，检查次数和删除之间不能再插入一笔领取。
        if (num(lockedCode(id), "used_count") != 0) throw new Fault(409, "CODE_ALREADY_USED");
        d.db.update("delete from redemption_codes where id=?", id);
        return Map.of("deleted", true);
      });
    }
  }
}
