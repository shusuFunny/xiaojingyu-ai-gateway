// 这些测试把钱包接口与真实的隔离 MySQL、Redis 放在一起，检查余额、流水和缓存能否对上。
// 从并发抢兑和跨零扣费开始看，再看模拟删缓存失败时，所有未提交的变动如何一起回滚。
package local.aigw;

import static local.aigw.Data.num;
import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.*;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronizationManager;

class WalletTest extends ControlFixture {
  private record Member(long id, MockHttpServletRequest request) {}
  private record Key(long id, String hash) {}

  private final List<Long> owners = new ArrayList<>();
  private final List<Long> codeIds = new ArrayList<>();
  private final List<String> cacheKeys = new ArrayList<>();

  private Member member(long initial) {
    var user = users.create(admin, newUser("wallet-" + UUID.randomUUID())
        .put("initial_balance_micros", initial));
    long id = num(user, "id");
    owners.add(id);
    cacheKeys.add(a.prefix + "redeem:" + id);
    assertEquals(initial, num(user, "balance_micros"));
    return new Member(id, session(user));
  }

  private Key key(Member owner) {
    var row = createKey(owner.request());
    String hash = Secrets.hash((String) row.get("key"));
    cacheKeys.add(a.prefix + "key:v1:" + hash);
    return new Key(((Number) row.get("id")).longValue(), hash);
  }

  private void warm(Key key, long balance) {
    JsonNode result = d.decode(d.encode(keys.verify(internal,
        d.json.createObjectNode().put("key_hash", key.hash()))));
    JsonNode cached = d.decode(a.redis.opsForValue().get(a.prefix + "key:v1:" + key.hash()));
    assertEquals(result, cached);
    assertTrue(cached.get("balance_micros").isIntegralNumber());
    assertEquals(balance, cached.get("balance_micros").longValue());
  }

  private void evicted(Key... entries) {
    for (var key : entries) assertFalse(a.redis.hasKey(a.prefix + "key:v1:" + key.hash()));
  }

  private ObjectNode offer(int maxUses) {
    return d.json.createObjectNode().put("code", "QA-" + UUID.randomUUID())
        .put("name", "测试体验").put("amount_micros", 37).put("max_uses", maxUses);
  }

  private long issue(ObjectNode body) {
    var row = wallet.create(admin, body).get("items").get(0);
    long id = num(row, "id");
    codeIds.add(id);
    return id;
  }

  private ObjectNode adjustment(long delta) {
    return d.json.createObjectNode().put("delta_micros", delta).put("note", "测试调账")
        .put("request_id", UUID.randomUUID().toString());
  }

  private int count(String query, Object... args) {
    return d.db.queryForObject(query, Integer.class, args);
  }

  private void totals(Member owner, long balance, long credited, long spent, int entries) {
    var summary = wallet.summary(owner.request());
    assertEquals(balance, num(summary, "balance_micros"));
    assertEquals(credited, num(summary, "total_recharged_micros"));
    assertEquals(spent, num(summary, "total_spent_micros"));
    var transactions = (List<?>) summary.get("transactions");
    assertEquals(entries, transactions.size());
    if (entries > 0)
      assertEquals(balance, ((Map<?, ?>) transactions.get(0)).get("balance_after_micros"));
  }

  // 并发和回滚验证必须真实提交各自的事务。仅清理本例创建的账号、码和缓存。
  @AfterEach
  void cleanup() {
    if (!cacheKeys.isEmpty()) a.redis.delete(cacheKeys);
    if (TransactionSynchronizationManager.isActualTransactionActive()) return;
    for (long id : owners) {
      d.db.update("delete from wallet_transactions where user_id=?", id);
      d.db.update("delete from redemption_claims where user_id=?", id);
      d.db.update("delete from quota_ledgers where api_key_id in (select id from api_keys where user_id=?)", id);
      d.db.update("delete from api_keys where user_id=?", id);
      d.db.update("delete from users where id=?", id);
    }
    for (long id : codeIds) d.db.update("delete from redemption_codes where id=?", id);
  }

  // 用起跑屏障让请求同时到达，不依赖线程调度或休眠猜测先后。
  private static <T> List<T> race(List<Callable<T>> jobs) throws Exception {
    var pool = Executors.newFixedThreadPool(jobs.size());
    var ready = new CyclicBarrier(jobs.size());
    try {
      var futures = new ArrayList<Future<T>>();
      for (var job : jobs) futures.add(pool.submit(() -> {
        ready.await(5, TimeUnit.SECONDS);
        return job.call();
      }));
      var results = new ArrayList<T>();
      for (var task : futures) results.add(task.get(15, TimeUnit.SECONDS));
      return results;
    } finally {
      pool.shutdownNow();
      assertTrue(pool.awaitTermination(10, TimeUnit.SECONDS));
    }
  }

  @Test
  void racingClaimsCannotExceedLimitAndRepeatWinsOverExhausted() throws Exception {
    var code = offer(2);
    long id = issue(code);
    var entrants = List.of(member(0), member(0), member(0), member(0));
    var jobs = new ArrayList<Callable<String>>();
    for (var user : entrants) jobs.add(() -> {
      try {
        var result = wallet.redeem(user.request(), code);
        assertEquals(true, result.get("redeemed"));
        assertEquals(37L, result.get("amount_micros"));
        return "ok";
      } catch (Fault error) {
        assertEquals(409, error.status);
        return error.getMessage();
      }
    });
    var results = race(jobs);
    assertEquals(2, Collections.frequency(results, "ok"));
    assertEquals(2, Collections.frequency(results, "CODE_EXHAUSTED"));
    for (int i = 0; i < entrants.size(); i++) {
      var user = entrants.get(i);
      boolean won = results.get(i).equals("ok");
      totals(user, won ? 37 : 0, won ? 37 : 0, 0, won ? 1 : 0);
      expectFault(409, won ? "CODE_ALREADY_CLAIMED" : "CODE_EXHAUSTED",
          () -> wallet.redeem(user.request(), code));
    }
    assertEquals(2, count("select used_count from redemption_codes where id=?", id));
    assertEquals(2, count("""
        select count(*) from redemption_claims r join wallet_transactions t
          on t.ref_type='REDEMPTION' and t.ref_id=cast(r.id as char)
        where r.code_id=? and r.user_id=t.user_id and r.amount_micros=t.delta_micros and t.kind='REDEEM'
        """, id));
    expectFault(400, "MAX_USES_BELOW_USED",
        () -> wallet.patch(admin, id, d.json.createObjectNode().put("max_uses", 1)));
    expectFault(409, "CODE_ALREADY_USED", () -> wallet.delete(admin, id));
  }

  @org.junit.jupiter.api.RepeatedTest(12)
  void deletingDuringClaimNeverLeavesAnOrphan() throws Exception {
    var owner = member(0);
    var code = offer(1);
    long id = issue(code);
    Callable<String> claim = () -> {
      try {
        wallet.redeem(owner.request(), code);
        return "claimed";
      } catch (Fault error) {
        assertEquals(404, error.status);
        return error.getMessage();
      }
    };
    Callable<String> remove = () -> {
      try {
        wallet.delete(admin, id);
        return "deleted";
      } catch (Fault error) {
        assertEquals(409, error.status);
        return error.getMessage();
      }
    };
    // 两种提交顺序都合法。若兑换成功，码、凭证、流水必须同时保留。
    var results = race(List.of(claim, remove));
    if (results.get(0).equals("claimed")) {
      assertEquals("CODE_ALREADY_USED", results.get(1));
      assertEquals(1, count("select used_count from redemption_codes where id=?", id));
      assertEquals(1, count("select count(*) from redemption_claims where code_id=?", id));
      totals(owner, 37, 37, 0, 1);
    } else {
      assertEquals(List.of("CODE_NOT_FOUND", "deleted"), results);
      assertNull(d.one("select id from redemption_codes where id=?", id));
      assertEquals(0, count("select count(*) from redemption_claims where code_id=?", id));
      totals(owner, 0, 0, 0, 0);
    }
  }

  @Test
  void duplicateClaimAndConcurrentAdjustmentsAreIdempotent() throws Exception {
    var owner = member(10);
    var first = key(owner);
    var second = key(owner);
    warm(first, 10);
    warm(second, 10);
    var code = offer(3);
    long id = issue(code);
    Callable<String> claim = () -> {
      try {
        wallet.redeem(owner.request(), code);
        return "ok";
      } catch (Fault error) {
        assertEquals(409, error.status);
        return error.getMessage();
      }
    };
    var results = race(List.of(claim, claim));
    assertEquals(Set.of("ok", "CODE_ALREADY_CLAIMED"), new HashSet<>(results));
    assertEquals(1, count("select used_count from redemption_codes where id=?", id));
    evicted(first, second);
    warm(first, 47);
    warm(second, 47);
    var body = adjustment(-47);
    Callable<Map<String, Object>> debit = () -> wallet.adjust(admin, owner.id(), body);
    var both = race(List.of(debit, debit));
    assertNotEquals(both.get(0).get("deduplicated"), both.get(1).get("deduplicated"));
    assertEquals(both.get(0).get("transaction"), both.get(1).get("transaction"));
    assertEquals(0L, both.get(0).get("balance_micros"));
    evicted(first, second);
    totals(owner, 0, 47, 0, 3);
    expectFault(400, "INSUFFICIENT_BALANCE", () -> wallet.adjust(admin, owner.id(), adjustment(-1)));
    expectFault(409, "IDEMPOTENCY_CONFLICT",
        () -> wallet.adjust(admin, owner.id(), body.deepCopy().put("note", "另一笔")));
    expectFault(409, "IDEMPOTENCY_CONFLICT",
        () -> wallet.adjust(admin, owner.id(), body.deepCopy().put("delta_micros", 1)));
    var other = member(0);
    expectFault(409, "IDEMPOTENCY_CONFLICT", () -> wallet.adjust(admin, other.id(), body));
    totals(other, 0, 0, 0, 0);
    totals(owner, 0, 47, 0, 3);
  }

  @Test
  void admittedUsageCanOverdrawAcrossKeysAndLostAckCannotDebitAgain() throws Exception {
    var owner = member(1);
    var first = key(owner);
    var second = key(owner);
    var idle = key(owner);
    warm(first, 1);
    warm(second, 1);
    warm(idle, 1);
    var model = UUID.randomUUID().toString();
    long price = num(pricing.create(admin, newPrice(model).put("discount_bps", 2000)), "id");
    var one = report(first.id(), model);
    var two = report(second.id(), model);
    try {
      Callable<Map<String, Object>> reportOne = () -> keys.usage(internal, one);
      Callable<Map<String, Object>> reportTwo = () -> keys.usage(internal, two);
      var results = race(List.of(reportOne, reportTwo, reportOne));
      assertNotEquals(results.get(0).get("deduplicated"), results.get(2).get("deduplicated"));
      assertEquals(false, results.get(1).get("deduplicated"));
      for (var result : results) assertEquals(4L, result.get("cost_micros"));
    } finally {
      pricing.delete(admin, price);
    }
    evicted(first, second, idle);
    warm(idle, -7);
    assertEquals(new Pricing.Charge(20, 4, 16, 2000).report(true, false), keys.usage(internal, one));
    totals(owner, -7, 1, 8, 3);
    checkTotals(first.id(), 3, 4, 1);
    checkTotals(second.id(), 3, 4, 1);
    assertEquals(2, count("""
        select count(*) from quota_ledgers l join wallet_transactions t
          on t.ref_type='USAGE' and t.ref_id=l.request_id
        where t.user_id=? and t.kind='USAGE_DEBIT' and t.delta_micros=-l.cost_micros
          and l.billed_wallet=1 and t.note=?
        """, owner.id(), model));
    wallet.adjust(admin, owner.id(), adjustment(3));
    totals(owner, -4, 4, 8, 4);
    evicted(idle);
    warm(first, -4);
    wallet.adjust(admin, owner.id(), adjustment(5));
    evicted(first);
    totals(owner, 1, 9, 8, 5);
  }

  @Test
  @Transactional
  void freeUsageExhaustingOnlyTokenQuotaEvictsAllCachedKeys() {
    var owner = member(100);
    var active = key(owner);
    var other = key(owner);
    keys.patch(owner.request(), active.id(), d.json.createObjectNode().put("quota_tokens", 3));
    warm(active, 100);
    warm(other, 100);
    keys.usage(internal, report(active.id(), UUID.randomUUID().toString()));
    evicted(active, other);
    checkTotals(active.id(), 3, 0, 1);
    totals(owner, 100, 100, 0, 1);
  }

  @Test
  @Transactional
  void disabledAccountAndHistoricSpendingDoNotBlockOrInflateWalletUsage() {
    var owner = member(10);
    var key = key(owner);
    String model = UUID.randomUUID().toString();
    pricing.create(admin, newPrice(model));
    d.db.update("update api_keys set spent_micros=90 where id=?", key.id());
    totals(owner, 10, 10, 0, 1);
    users.patch(admin, owner.id(), d.json.createObjectNode().put("enabled", false));
    var body = report(key.id(), model);
    assertEquals(10L, keys.usage(internal, body).get("cost_micros"));
    assertEquals(true, keys.usage(internal, body).get("deduplicated"));
    expectFault(404, "KEY_NOT_FOUND", () -> keys.usage(internal, report(Long.MAX_VALUE, model)));
    users.patch(admin, owner.id(), d.json.createObjectNode().put("enabled", true));
    checkTotals(key.id(), 3, 100, 1);
    totals(owner, 0, 10, 10, 2);
  }

  @Test
  void redisFailureRollsBackDebitClaimAndAdjustmentBeforeReleasingKeys() {
    var owner = member(10);
    var one = key(owner);
    var two = key(owner);
    warm(one, 10);
    warm(two, 10);
    var code = offer(1);
    long id = issue(code);
    String model = UUID.randomUUID().toString();
    long price = num(pricing.create(admin, newPrice(model)), "id");
    var report = report(one.id(), model);
    var adjust = adjustment(11);
    // 删除发生在事务内。先断言此刻确有新流水和新余额，再故意失败，避免把未执行误当回滚。
    class BrokenRedis extends StringRedisTemplate {
      Keys verifier;
      long expected;
      @Override
      public Long delete(Collection<String> names) {
        assertTrue(Thread.holdsLock(verifier));
        assertTrue(TransactionSynchronizationManager.isActualTransactionActive());
        assertEquals(Set.of(a.prefix + "key:v1:" + one.hash(), a.prefix + "key:v1:" + two.hash()),
            new HashSet<>(names));
        assertEquals(expected, num(d.account(owner.id()), "balance_micros"));
        assertEquals(2, count("select count(*) from wallet_transactions where user_id=?", owner.id()));
        throw new Fault(503, "REDIS_UNAVAILABLE");
      }
    }
    var broken = new BrokenRedis();
    var local = new Access(d, secrets, broken, passwords, a.prefix);
    broken.verifier = new Keys(d, local, keys.tx, pricing);
    // 尝试次数仍走真实 Redis，仅在清验证缓存这一步制造故障。
    var guarded = new Wallet(d, a, broken.verifier, keys.tx);
    try {
      broken.expected = 0;
      expectFault(503, "REDIS_UNAVAILABLE", () -> broken.verifier.usage(internal, report));
      checkTotals(one.id(), 0, 0, 0);
      totals(owner, 10, 10, 0, 1);
      broken.expected = 47;
      expectFault(503, "REDIS_UNAVAILABLE", () -> guarded.redeem(owner.request(), code));
      assertEquals(0, count("select used_count from redemption_codes where id=?", id));
      assertEquals(0, count("select count(*) from redemption_claims where code_id=?", id));
      totals(owner, 10, 10, 0, 1);
      broken.expected = 21;
      expectFault(503, "REDIS_UNAVAILABLE", () -> guarded.adjust(admin, owner.id(), adjust));
      totals(owner, 10, 10, 0, 1);
      assertEquals(false, keys.usage(internal, report).get("deduplicated"));
      evicted(one, two);
      wallet.redeem(owner.request(), code);
      assertEquals(false, wallet.adjust(admin, owner.id(), adjust).get("deduplicated"));
      totals(owner, 48, 58, 10, 4);
    } finally {
      pricing.delete(admin, price);
    }
  }

  @Test
  void randomCollisionRollsBackTheEntireBatch() {
    String code = "QA-" + UUID.randomUUID();
    var collision = new Wallet(d, a, keys, keys.tx) {
      @Override
      String randomCode() {
        return code;
      }
    };
    var body = offer(1).put("count", 2);
    body.remove("code");
    expectFault(409, "CODE_EXISTS", () -> collision.create(admin, body));
    assertNull(d.one("select id from redemption_codes where code=?", code));
  }

  @Test
  @Transactional
  void walletAndAdminHttpContracts() throws Exception {
    var owner = member(5);
    var mvc = MockMvcBuilders.standaloneSetup(wallet, a, users)
        .setControllerAdvice(new Responses(), new AccountResponse()).build();
    String auth = admin.getHeader("Authorization");
    String user = owner.request().getHeader("Authorization");
    String path = "/api/admin/redemptions";
    String adjust = "/api/admin/users/" + owner.id() + "/wallet";
    var code = offer(2).put("expires_at", "2099-10-01T00:00:00.123456Z");
    var issued = mvc.perform(post(path).header("Authorization", auth)
            .contentType("application/json").content(d.encode(code)))
        .andExpect(status().isOk()).andExpect(jsonPath("$.items.length()").value(1))
        .andExpect(jsonPath("$.items[0].expires_at").value(code.path("expires_at").asText()))
        .andExpect(jsonPath("$.items[0].enabled").value(true))
        .andExpect(jsonPath("$.items[0].is_public_demo").value(false))
        .andReturn().getResponse();
    long id = d.json.readTree(issued.getContentAsByteArray()).path("items").get(0).path("id").asLong();
    String item = path + "/" + id;
    mvc.perform(get(path).header("Authorization", auth))
        .andExpect(status().isOk()).andExpect(jsonPath("$").isArray());
    mvc.perform(patch(item).header("Authorization", auth).contentType("application/json")
            .content("{\"expires_at\":null,\"name\":\"changed\"}"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.name").value("changed"))
        .andExpect(jsonPath("$.expires_at").value(org.hamcrest.Matchers.nullValue()));
    mvc.perform(delete(item).header("Authorization", auth))
        .andExpect(status().isOk()).andExpect(jsonPath("$.deleted").value(true));
    mvc.perform(get("/api/wallet")).andExpect(status().isUnauthorized());
    for (var attempt : List.of(get(path), post(path), patch(item), delete(item), post(adjust))) {
      mvc.perform(attempt.header("Authorization", user).contentType("application/json").content("{}"))
          .andExpect(status().isForbidden()).andExpect(jsonPath("$.error.code").value("FORBIDDEN"));
    }
    var other = offer(1);
    issue(other);
    mvc.perform(post("/api/wallet/redeem").header("Authorization", user)
            .contentType("application/json").content(d.encode(other)))
        .andExpect(status().isOk()).andExpect(jsonPath("$.redeemed").value(true))
        .andExpect(jsonPath("$.amount_micros").value(37))
        .andExpect(jsonPath("$.balance_micros").value(42))
        .andExpect(jsonPath("$.transaction.kind").value("REDEEM"))
        .andExpect(jsonPath("$.transaction.ref_type").value("REDEMPTION"));
    var entry = adjustment(10);
    mvc.perform(post(adjust).header("Authorization", auth)
            .contentType("application/json").content(d.encode(entry)))
        .andExpect(status().isOk()).andExpect(jsonPath("$.deduplicated").value(false))
        .andExpect(jsonPath("$.balance_micros").value(52))
        .andExpect(jsonPath("$.transaction.kind").value("ADMIN_ADJUST"))
        .andExpect(jsonPath("$.transaction.ref_type").value("ADMIN"))
        .andExpect(jsonPath("$.transaction.ref_id").value(entry.path("request_id").asText()));
    mvc.perform(get("/api/wallet").header("Authorization", user))
        .andExpect(status().isOk()).andExpect(jsonPath("$.balance_micros").value(52))
        .andExpect(jsonPath("$.transactions.length()").value(3))
        .andExpect(jsonPath("$.transactions[2].kind").value("ADMIN_GRANT"))
        .andExpect(jsonPath("$.transactions[2].ref_type").value("ADMIN"))
        .andExpect(jsonPath("$.transactions[2].ref_id").value("init-user-" + owner.id()));
  }

  private JsonNode publicCode(Member user, long id) {
    JsonNode summary = d.json.valueToTree(wallet.summary(user.request()));
    for (JsonNode row : summary.get("public_codes"))
      if (row.get("id").asLong() == id) return row;
    return null;
  }

  @Test
  @Transactional
  void expiryDisabledClaimedAndPublicVisibility() {
    var owner = member(0);
    var someone = member(0);
    var body = offer(1).put("expires_at", "2099-01-01T12:34:56Z");
    long id = issue(body);
    assertNull(publicCode(owner, id));
    wallet.patch(admin, id, d.json.createObjectNode().put("is_public_demo", true));
    assertFalse(publicCode(owner, id).get("claimed").asBoolean());
    wallet.redeem(owner.request(), body);
    assertTrue(publicCode(owner, id).get("claimed").asBoolean());
    assertFalse(publicCode(someone, id).get("claimed").asBoolean());
    totals(someone, 0, 0, 0, 0);
    wallet.patch(admin, id, d.json.createObjectNode().put("expires_at", "2000-01-01T00:00:00Z"));
    assertNull(publicCode(owner, id));
    expectFault(400, "CODE_EXPIRED", () -> wallet.redeem(owner.request(), body));
    wallet.patch(admin, id, d.json.createObjectNode().put("enabled", false));
    expectFault(400, "CODE_DISABLED", () -> wallet.redeem(owner.request(), body));
    wallet.patch(admin, id, d.json.createObjectNode().putNull("expires_at"));
    assertNull(publicCode(someone, id));
    expectFault(400, "CODE_DISABLED", () -> wallet.redeem(someone.request(), body));
    expectFault(409, "CODE_EXISTS", () -> wallet.create(admin, body));
    totals(owner, 37, 37, 0, 1);
  }

  @Test
  @Transactional
  void redemptionRateCountsFailuresAndIsScopedToOneAccount() {
    var user = member(0);
    var other = member(0);
    var body = offer(1);
    for (int i = 0; i < 20; i++)
      expectFault(404, "CODE_NOT_FOUND", () -> wallet.redeem(user.request(), body));
    issue(body);
    expectFault(429, "REDEEM_RATE_LIMITED", () -> wallet.redeem(user.request(), body));
    Long ttl = a.redis.getExpire(a.prefix + "redeem:" + user.id());
    assertTrue(ttl > 0 && ttl <= 60);
    wallet.redeem(other.request(), body);
    totals(user, 0, 0, 0, 0);
    totals(other, 37, 37, 0, 1);
  }

  @Test
  @Transactional
  void amountAndCodeBoundaries() {
    var owner = member(100_000_000_000L);
    for (var bad : List.of(
        offer(1).put("name", " "), offer(1).put("name", "A".repeat(81)),
        offer(1).put("code", "B".repeat(49)), offer(1).put("count", 2),
        offer(1).put("count", 0), offer(1).put("count", 21), offer(0), offer(100_001),
        offer(1).put("amount_micros", 0), offer(1).put("amount_micros", 100_000_000_001L),
        offer(1).put("amount_micros", 1.5), offer(1).put("is_public_demo", 1),
        offer(1).put("enabled", "yes"), offer(1).put("expires_at", "2028-01-01"),
        offer(1).put("expires_at", "2028-01-01T00:00:00+08:00"))) {
      assertEquals(400, assertThrows(Fault.class, () -> wallet.create(admin, bad)).status);
    }
    var batch = offer(100_000).put("amount_micros", 100_000_000_000L).put("count", 20);
    batch.remove("code");
    var items = wallet.create(admin, batch).get("items");
    assertEquals(20, items.size());
    var codes = new HashSet<String>();
    for (var item : items) {
      String code = item.get("code").toString();
      assertTrue(code.matches("XJY(-[A-Z0-9]{4}){3}"));
      assertTrue(codes.add(code));
    }
    for (var bad : List.of(adjustment(0), adjustment(100_000_000_001L), adjustment(-100_000_000_001L),
        adjustment(1).put("note", " "), adjustment(1).put("note", "x".repeat(201)),
        adjustment(1).put("request_id", ""), adjustment(1).put("request_id", "x".repeat(65))))
      assertEquals(400, assertThrows(Fault.class, () -> wallet.adjust(admin, owner.id(), bad)).status);
    for (long initial : List.of(-1L, 100_000_000_001L))
      expectFault(400, "INVALID_NUMBER", () -> users.create(admin,
          newUser("bad-" + UUID.randomUUID()).put("initial_balance_micros", initial)));
    expectFault(404, "USER_NOT_FOUND", () -> wallet.adjust(admin, -1, adjustment(1)));
    var noRef = adjustment(-100_000_000_000L);
    noRef.remove("request_id");
    wallet.adjust(admin, owner.id(), noRef);
    totals(owner, 0, 100_000_000_000L, 0, 2);
  }

  @Test
  @Transactional
  void largeAmountsAreStringsOnlyAtTheBrowserBoundary() throws Exception {
    var owner = member(0);
    var key = key(owner);
    long safe = 9_007_199_254_740_991L;
    assertEquals(-safe, Data.browserMicros(-safe));
    assertEquals(Long.toString(Long.MIN_VALUE), Data.browserMicros(Long.MIN_VALUE));
    var mvc = MockMvcBuilders.standaloneSetup(a, wallet)
        .setControllerAdvice(new Responses(), new AccountResponse()).build();
    String token = owner.request().getHeader("Authorization");
    d.db.update("update users set balance_micros=?,total_recharged_micros=? where id=?",
        safe, safe, owner.id());
    var adjusted = wallet.adjust(admin, owner.id(), adjustment(1));
    String big = "9007199254740992";
    assertEquals(big, adjusted.get("balance_micros"));
    assertEquals(big, ((Map<?, ?>) adjusted.get("transaction")).get("balance_after_micros"));
    // 内部查询、两种验证方式和 Redis 必须保留整数，浏览器拿到同值的十进制文本。
    assertEquals(safe + 1, num(a.account(owner.request()), "balance_micros"));
    warm(key, safe + 1);
    JsonNode verified = d.json.valueToTree(keys.verify(internal,
        d.json.createObjectNode().put("user_id", owner.id()).put("api_key_id", key.id())));
    assertTrue(verified.path("balance_micros").isIntegralNumber());
    assertEquals(safe + 1, verified.path("balance_micros").longValue());
    mvc.perform(get("/api/auth/me").header("Authorization", token))
        .andExpect(status().isOk()).andExpect(jsonPath("$.balance_micros").value(big));
    assertEquals(big, users.list(admin).stream().filter(u -> num(u, "id") == owner.id())
        .findFirst().orElseThrow().get("balance_micros"));
    var positive = wallet.summary(owner.request());
    assertEquals(big, positive.get("balance_micros"));
    assertEquals(big, positive.get("total_recharged_micros"));
    // 直接构造超大累计消费，验证负余额和 SUM 不会经过浮点数或截断为 long。
    d.db.update("update users set balance_micros=? where id=?", -safe - 1, owner.id());
    d.db.update("""
        insert into wallet_transactions(user_id,kind,delta_micros,balance_after_micros,ref_type,ref_id)
        values(?,'USAGE_DEBIT',?,?,'USAGE',?)
        """, owner.id(), -2 * (safe + 1), -safe - 1, UUID.randomUUID().toString());
    warm(key, -safe - 1);
    var negative = wallet.summary(owner.request());
    assertEquals("-" + big, negative.get("balance_micros"));
    assertEquals("18014398509481984", negative.get("total_spent_micros"));
    mvc.perform(get("/api/auth/me").header("Authorization", token))
        .andExpect(status().isOk()).andExpect(jsonPath("$.balance_micros").value("-" + big));
  }

  private long checkSnapshot(String model, boolean paid) {
    JsonNode snapshot = d.json.valueToTree(channels.snapshot(internal));
    int found = 0;
    for (var channel : snapshot.get("channels")) {
      if (!channel.get("model").asText().equalsIgnoreCase(model)) continue;
      assertTrue(channel.get("paid").isBoolean());
      assertEquals(paid && channel.get("model").asText().equals(model), channel.get("paid").asBoolean());
      found++;
    }
    assertEquals(2, found);
    return snapshot.get("version").asLong();
  }

  @Test
  void pricesPublishOnlyEnabledNonzeroRatesOnExactModel() {
    String model = "Bill-" + UUID.randomUUID();
    String other = model.toLowerCase(Locale.ROOT);
    try {
      addChannel(model, true);
      addChannel(other, true);
      long version = checkSnapshot(model, false);
      // 价格写入方法已经返回，但外层随后回滚。引擎不应看到任何版本变化。
      keys.tx.executeWithoutResult(status -> {
        pricing.create(admin, newPrice(model));
        status.setRollbackOnly();
      });
      assertEquals(version, checkSnapshot(model, false));
      long id = num(pricing.create(admin, newPrice(model)), "id");
      assertEquals(++version, checkSnapshot(model, true));
      pricing.patch(admin, id, d.json.createObjectNode().put("discount_bps", 0));
      assertEquals(++version, checkSnapshot(model, false));
      pricing.patch(admin, id, d.json.createObjectNode().put("discount_bps", 10000)
          .put("input_price_micros", 0).put("output_price_micros", 0));
      assertEquals(++version, checkSnapshot(model, false));
      pricing.patch(admin, id, d.json.createObjectNode().put("output_price_micros", 1));
      assertEquals(++version, checkSnapshot(model, true));
      pricing.patch(admin, id, d.json.createObjectNode().put("enabled", false));
      assertEquals(++version, checkSnapshot(model, false));
      pricing.delete(admin, id);
      assertEquals(++version, checkSnapshot(model, false));
      expectFault(404, "PRICE_NOT_FOUND", () -> pricing.delete(admin, id));
      assertEquals(version, checkSnapshot(model, false));
    } finally {
      d.db.update("delete from model_prices where model=?", model);
      d.db.update("delete from channels where model in (?,?)", model, other);
    }
  }
}
