// 控制面集成测试连接隔离的 MySQL 和 Redis，验证账号、定价和结算能否一起工作。
// 先看两个测试类共用的 guard 如何隔离环境，再看禁用时的缓存清理和调价后的重试流水。
package local.aigw;

import static org.junit.jupiter.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;
import java.util.concurrent.*;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.function.Executable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.annotation.Transactional;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
abstract class ControlFixture {
  @org.springframework.test.context.DynamicPropertySource
  static void guard(org.springframework.test.context.DynamicPropertyRegistry registry) {
    String url = System.getenv("GW_JDBC_URL"), prefix = System.getenv("GW_REDIS_PREFIX");
    if (url == null
        || !url.split("\\?", 2)[0].matches(
            "jdbc:mysql://127[.]0[.]0[.]1:3307/ai_gateway_platform_test(?:_[0-9a-f]{12})?")
        || prefix == null
        || !prefix.startsWith("aigw:test:"))
      throw new IllegalStateException("Use an isolated MySQL test database and Redis test namespace");
  }

  @Autowired Secrets secrets;
  @Autowired Data d;
  @Autowired Access a;
  @Autowired Keys keys;
  @Autowired Channels channels;
  @Autowired Flyway flyway;
  @Autowired Users users;
  @Autowired Pricing pricing;
  @Autowired Wallet wallet;
  @Autowired org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder passwords;
  MockHttpServletRequest internal;
  MockHttpServletRequest admin;

  @BeforeEach
  void init() {
    assertEquals(
        System.getenv("GW_DB_NAME"), d.db.queryForObject("select database()", String.class));
    assertTrue(a.prefix.startsWith("aigw:test:"));
    internal = new MockHttpServletRequest();
    internal.addHeader("X-Internal-Token", System.getenv("GW_INTERNAL_TOKEN"));
    admin = new MockHttpServletRequest();
    var u = d.one("select id,username from users where username=?", System.getenv("GW_ADMIN_NAME"));
    admin.addHeader(
        "Authorization",
        "Bearer " + secrets.session(Data.num(u, "id"), u.get("username").toString(), "ADMIN"));
  }

  ObjectNode newUser(String name) {
    return d.json
        .createObjectNode()
        .put("username", name)
        .put("password", UUID.randomUUID().toString())
        .put("role", "USER");
  }

  static void expectFault(int status, String code, Executable action) {
    var fault = assertThrows(Fault.class, action);
    assertEquals(status, fault.status);
    assertEquals(code, fault.getMessage());
  }

  MockHttpServletRequest session(Map<String, Object> user) {
    var request = new MockHttpServletRequest();
    request.addHeader(
        "Authorization",
        "Bearer "
            + secrets.session(
                Data.num(user, "id"), (String) user.get("username"), (String) user.get("role")));
    return request;
  }

  Map<?, ?> createKey(MockHttpServletRequest request) {
    return (Map<?, ?>) keys.create(request, d.json.createObjectNode().put("name", "billing-test"));
  }

  ObjectNode newPrice(String model) {
    return d.json.createObjectNode().put("model", model).put("display_name", "示范模型")
        .put("input_price_micros", 4_000_000).put("output_price_micros", 12_000_000)
        .put("official_input_micros", 4_000_000).put("official_output_micros", 12_000_000)
        .put("discount_bps", 5000).put("promo_badge", "半价").put("description", "演练");
  }

  void addChannel(String model, boolean enabled) {
    d.db.update("insert into channels(name,type,base_url,model,enabled) values(?,?,?,?,?)",
        UUID.randomUUID().toString(), "mock", "http://127.0.0.1:1/v1", model, enabled);
  }

  ObjectNode report(long keyId, String model) {
    return d.json.createObjectNode().put("request_id", UUID.randomUUID().toString())
        .put("api_key_id", keyId).put("model", model).put("prompt_tokens", 2)
        .put("completion_tokens", 1).put("total_tokens", 3).put("status", "SUCCESS");
  }

  void checkTotals(long keyId, long tokens, long spent, int count) {
    var key = d.one("select used_tokens,spent_micros from api_keys where id=?", keyId);
    assertEquals(tokens, Data.num(key, "used_tokens"));
    assertEquals(spent, Data.num(key, "spent_micros"));
    assertEquals(count, d.db.queryForObject(
        "select count(*) from quota_ledgers where api_key_id=?", Integer.class, keyId));
  }
}

class ControlTest extends ControlFixture {
  private static final Set<String> USER_COLUMNS =
      Set.of("id", "username", "role", "enabled", "tier", "discount_bps", "balance_micros", "created_at");

  // 对同一把 Key 验证新建、收窄和再次编辑，避免只拦新建而放过修改。
  @Test
  @Transactional
  void userKeyLimitsAndModelScope() {
    var owner = users.create(admin, newUser("limits-" + UUID.randomUUID()));
    var user = session(owner);
    var body = d.json.createObjectNode().put("name", "limits")
        .put("rpm_limit", 60).put("quota_tokens", 1_000_000);
    body.putArray("allowed_models").add("mock-chat").add("mock-free");
    expectFault(403, "FORBIDDEN",
        () -> keys.create(user, body.deepCopy().put("user_id", Data.num(owner, "id"))));
    var issued = d.json.valueToTree(keys.create(user, body));
    long id = issued.get("id").asLong();
    assertEquals(Keys.USER_MAX_RPM, issued.get("rpm_limit").asInt());
    assertEquals(Keys.USER_MAX_QUOTA_TOKENS, issued.get("quota_tokens").asLong());
    for (int n : new int[] {61, Integer.MAX_VALUE}) {
      var bad = body.deepCopy().put("rpm_limit", n);
      expectFault(400, "RPM_LIMIT_EXCEEDED", () -> keys.create(user, bad));
      expectFault(400, "RPM_LIMIT_EXCEEDED", () -> keys.patch(user, id, bad));
    }
    for (long n : new long[] {1_000_001L, Long.MAX_VALUE}) {
      var bad = body.deepCopy().put("quota_tokens", n);
      expectFault(400, "QUOTA_LIMIT_EXCEEDED", () -> keys.create(user, bad));
      expectFault(400, "QUOTA_LIMIT_EXCEEDED", () -> keys.patch(user, id, bad));
    }
    for (var bad : List.of(body.deepCopy().put("rpm_limit", 1L + Integer.MAX_VALUE),
        body.deepCopy().put("quota_tokens", "10"), body.deepCopy().put("quota_tokens", -1))) {
      expectFault(400, "INVALID_NUMBER", () -> keys.create(user, bad));
      expectFault(400, "INVALID_NUMBER", () -> keys.patch(user, id, bad));
    }
    var narrow = body.deepCopy().put("enabled", false).put("name", "narrow");
    narrow.putArray("allowed_models").add("mock-chat");
    var reduced = d.json.valueToTree(keys.patch(user, id, narrow));
    assertFalse(reduced.get("enabled").asBoolean());
    assertEquals("narrow", reduced.get("name").asText());
    var empty = body.deepCopy();
    empty.putArray("allowed_models");
    for (var bad : List.of(empty, body.deepCopy().putNull("allowed_models"), body))
      expectFault(403, "MODEL_SCOPE_FORBIDDEN", () -> keys.patch(user, id, bad));
    var restored = d.json.valueToTree(keys.patch(user, id, d.json.createObjectNode().put("enabled", true)));
    assertTrue(restored.get("enabled").asBoolean());
    assertEquals(narrow.get("allowed_models"), restored.get("allowed_models"));
  }

  // 压测 Key 由管理员代签。持有人改名不丢授权，但不能复用旧授权修改上限。
  @Test
  @Transactional
  void delegatedKeyKeepsOnlyOriginalHighLimits() {
    var owner = users.create(admin, newUser("delegated-" + UUID.randomUUID()));
    var user = session(owner);
    var body = d.json.createObjectNode().put("user_id", Data.num(owner, "id")).put("name", "bench")
        .put("rpm_limit", 100_000).put("quota_tokens", 50_000_000);
    body.putArray("allowed_models").add("mock-chat");
    long id = d.json.valueToTree(keys.create(admin, body)).get("id").asLong();
    var change = d.json.createObjectNode().put("name", "renamed");
    var saved = d.json.valueToTree(keys.patch(user, id, change));
    assertEquals("renamed", saved.get("name").asText());
    assertEquals(100_000, saved.get("rpm_limit").asInt());
    assertEquals(50_000_000, saved.get("quota_tokens").asLong());
    keys.patch(user, id, change.put("rpm_limit", 100_000).put("quota_tokens", 50_000_000));
    for (int n : new int[] {99_999, 100_001})
      expectFault(400, "RPM_LIMIT_EXCEEDED", () -> keys.patch(user, id, change.deepCopy().put("rpm_limit", n)));
    expectFault(400, "QUOTA_LIMIT_EXCEEDED",
        () -> keys.patch(user, id, change.deepCopy().put("quota_tokens", 50_000_001)));
    change.putArray("allowed_models").add("mock-chat").add("mock-free");
    expectFault(403, "MODEL_SCOPE_FORBIDDEN", () -> keys.patch(user, id, change));
    var expanded = d.json.valueToTree(keys.patch(admin, id,
        change.put("rpm_limit", Integer.MAX_VALUE).put("quota_tokens", Long.MAX_VALUE)));
    assertEquals(Long.MAX_VALUE, expanded.get("quota_tokens").asLong());
    assertEquals(Integer.MAX_VALUE, expanded.get("rpm_limit").asInt());
    assertEquals(change.get("allowed_models"), expanded.get("allowed_models"));
    keys.patch(user, id, d.json.createObjectNode().put("rpm_limit", 60).put("quota_tokens", 0));
    var unrestricted = d.json.valueToTree(keys.patch(admin, id, change.putNull("allowed_models")));
    assertTrue(unrestricted.get("allowed_models").isEmpty());
  }

  @Test
  void createAndListUsers() throws Exception {
    var name = "portal-" + UUID.randomUUID();
    var body = newUser(name);
    var pool = Executors.newFixedThreadPool(2);
    var ready = new CyclicBarrier(2);
    Callable<String> create =
        () -> {
          ready.await(5, TimeUnit.SECONDS);
          try {
            var row = users.create(admin, body);
            assertEquals(USER_COLUMNS, row.keySet());
            assertEquals("STANDARD", row.get("tier"));
            assertEquals(10000, Data.num(row, "discount_bps"));
            return "created";
          } catch (Fault e) {
            assertEquals(409, e.status);
            return e.getMessage();
          }
        };
    try {
      var first = pool.submit(create);
      var second = pool.submit(create);
      assertEquals(Set.of("created", "USERNAME_EXISTS"), Set.of(first.get(), second.get()));
    } finally {
      pool.shutdownNow();
    }
    var list = users.list(admin);
    assertTrue(list.stream().allMatch(r -> r.keySet().equals(USER_COLUMNS)));
    var user =
        session(
            list.stream().filter(r -> name.equals(r.get("username"))).findFirst().orElseThrow());
    assertEquals(403, assertThrows(Fault.class, () -> users.list(user)).status);
    String deniedName = "deny-" + UUID.randomUUID();
    var denied = newUser(deniedName).put("role", "ADMIN");
    assertEquals(403, assertThrows(Fault.class, () -> users.create(user, denied)).status);
    assertNull(d.one("select id from users where username=?", deniedName));
    assertEquals(
        400,
        assertThrows(
                Fault.class, () -> users.create(admin, denied.deepCopy().put("password", UUID.randomUUID().toString().substring(0, 5))))
            .status);
    assertEquals(
        400,
        assertThrows(Fault.class, () -> users.create(admin, denied.deepCopy().put("role", "other")))
            .status);
    assertEquals(
        400,
        assertThrows(
                Fault.class, () -> users.create(admin, denied.deepCopy().put("enabled", "yes")))
            .status);
  }

  @Test
  @Transactional
  void tierLimitsAndProtectedUsers() {
    var body = newUser("tier-" + UUID.randomUUID()).put("tier", "VIP").put("discount_bps", 1000);
    var member = users.create(admin, body);
    long id = Data.num(member, "id");
    var user = session(member);
    assertEquals("VIP", a.me(user).get("tier"));
    assertEquals(1000, Data.num(a.me(user), "discount_bps"));
    var updated = users.patch(admin, id, d.json.createObjectNode().put("tier", "ENTERPRISE"));
    assertEquals(USER_COLUMNS, updated.keySet());
    assertEquals("ENTERPRISE", a.me(user).get("tier"));
    assertEquals(1000, Data.num(updated, "discount_bps"));
    for (var bad : List.of(
        d.json.createObjectNode().put("tier", "FREE"),
        d.json.createObjectNode().put("discount_bps", 999),
        d.json.createObjectNode().put("discount_bps", 10001),
        d.json.createObjectNode().put("discount_bps", "9000"),
        d.json.createObjectNode().put("enabled", 1))) {
      assertEquals(400, assertThrows(Fault.class, () -> users.patch(admin, id, bad)).status);
      var invalid = newUser("bad-" + UUID.randomUUID());
      invalid.setAll(bad);
      assertEquals(400, assertThrows(Fault.class, () -> users.create(admin, invalid)).status);
    }
    var off = d.json.createObjectNode().put("enabled", false);
    expectFault(403, "FORBIDDEN", () -> users.patch(user, id, off));
    expectFault(404, "USER_NOT_FOUND", () -> users.patch(admin, -1, off));
    long ownId = Data.num(a.me(admin), "id");
    expectFault(400, "CANNOT_DISABLE_SELF", () -> users.patch(admin, ownId, off));
    // 隔离环境通常不注入演示账号。缺少时只在本条测试的回滚事务里补一条。
    String configured = System.getenv("GW_DEMO_NAME");
    String name = configured == null || configured.isBlank() ? "demo" : configured;
    var demo = d.one("select id from users where username=?", name);
    long demoId = Data.num(demo == null ? users.create(admin, newUser(name)) : demo, "id");
    expectFault(400, "CANNOT_DISABLE_DEMO_USER", () -> users.patch(admin, demoId, off));
    assertNotNull(d.account(demoId));
    assertNotNull(d.account(ownId));
  }

  @Test
  @Transactional
  void disablingOwnerEvictsEveryKeyImmediately() {
    var owner = users.create(admin, newUser("cache-" + UUID.randomUUID()));
    var user = session(owner);
    long id = Data.num(owner, "id");
    var hashes = List.of(Secrets.hash((String) createKey(user).get("key")),
        Secrets.hash((String) createKey(user).get("key")));
    for (String hash : hashes) {
      keys.verify(internal, d.json.createObjectNode().put("key_hash", hash));
      assertTrue(a.redis.hasKey(a.prefix + "key:v1:" + hash));
    }
    users.patch(admin, id, d.json.createObjectNode().put("enabled", false));
    expectFault(401, "INVALID_SESSION", () -> a.me(user));
    for (String hash : hashes) {
      assertFalse(a.redis.hasKey(a.prefix + "key:v1:" + hash));
      expectFault(401, "INVALID_SESSION",
          () -> keys.verify(internal, d.json.createObjectNode().put("key_hash", hash)));
    }
    expectFault(401, "INVALID_SESSION",
        () -> keys.verify(internal, d.json.createObjectNode().put("user_id", id)));
    users.patch(admin, id, d.json.createObjectNode().put("enabled", true));
    assertEquals(id, Data.num(a.me(user), "id"));
  }

  @Test
  void cacheFailureRollsBackWhileHoldingVerifierLock() {
    var owner = users.create(admin, newUser("rollback-" + UUID.randomUUID()));
    long id = Data.num(owner, "id");
    try {
      String hash = Secrets.hash((String) createKey(session(owner)).get("key"));
      // 在删除动作内部核对持锁者和未提交的禁用状态，不靠线程休眠猜测竞态。
      class BrokenRedis extends StringRedisTemplate {
        Keys verifier;

        @Override
        public Long delete(Collection<String> names) {
          assertTrue(Thread.holdsLock(verifier));
          assertEquals(List.of(a.prefix + "key:v1:" + hash), names);
          assertFalse(Data.enabled(d.one("select enabled from users where id=?", id).get("enabled")));
          throw new Fault(503, "REDIS_UNAVAILABLE");
        }
      }
      var redis = new BrokenRedis();
      var local = new Access(d, secrets, redis, passwords, a.prefix);
      redis.verifier = new Keys(d, local, keys.tx, pricing);
      var guarded = new Users(d, local, passwords, redis.verifier, keys.tx, "demo");
      expectFault(503, "REDIS_UNAVAILABLE",
          () -> guarded.patch(admin, id, d.json.createObjectNode().put("enabled", false)));
      assertNotNull(d.account(id));
    } finally {
      d.db.update("delete from api_keys where user_id=?", id);
      d.db.update("delete from users where id=?", id);
    }
  }

  @Test
  void keysAreScopedByOwner() {
    var a = users.create(admin, newUser("user-a-" + UUID.randomUUID()));
    var b = users.create(admin, newUser("user-b-" + UUID.randomUUID()));
    var key =
        (Map<?, ?>) keys.create(session(a), d.json.createObjectNode().put("name", "owner-scope"));
    long id = ((Number) key.get("id")).longValue();
    assertTrue(
        ((List<?>) keys.list(admin, "all"))
            .stream().anyMatch(k -> ((Map<?, ?>) k).get("id").equals(id)));
    for (String scope : Arrays.asList(null, "all", "mine"))
      assertTrue(((List<?>) keys.list(session(b), scope)).isEmpty());
    assertTrue(
        ((List<?>) keys.list(admin, "mine"))
            .stream().noneMatch(k -> ((Map<?, ?>) k).get("id").equals(id)));
    assertEquals(403, assertThrows(Fault.class, () -> keys.ledger(session(b), id)).status);
    assertEquals(
        403,
        assertThrows(
                Fault.class,
                () ->
                    keys.verify(
                        internal,
                        d.json
                            .createObjectNode()
                            .put("user_id", Data.num(b, "id"))
                            .put("api_key_id", id)))
            .status);
  }

  @Test
  void demoSeedPreservesExistingAccount() {
    String name = "seed-" + UUID.randomUUID(), password = UUID.randomUUID().toString();
    Gateway.ensureDemo(d.db, passwords, name, password);
    var before = d.one("select * from users where username=?", name);
    Gateway.ensureDemo(d.db, passwords, name, password);
    assertThrows(
        IllegalStateException.class,
        () -> Gateway.ensureDemo(d.db, passwords, name, UUID.randomUUID().toString()));
    assertEquals(before, d.one("select * from users where username=?", name));
    d.db.update("update users set role='ADMIN' where username=?", name);
    assertThrows(
        IllegalStateException.class, () -> Gateway.ensureDemo(d.db, passwords, name, password));
    assertEquals("ADMIN", d.one("select role from users where username=?", name).get("role"));
    d.db.update("update users set role='USER', enabled=0 where username=?", name);
    assertThrows(
        IllegalStateException.class, () -> Gateway.ensureDemo(d.db, passwords, name, password));
    assertFalse(
        Data.enabled(d.one("select enabled from users where username=?", name).get("enabled")));
  }

  @Test
  void migrationsRepeat() {
    assertEquals(0, flyway.migrate().migrationsExecuted);
    assertTrue(flyway.validateWithResult().validationSuccessful);
    assertEquals("4", flyway.info().current().getVersion().getVersion());
    assertNotNull(d.one("select legacy_max_ledger_id from wallet_cutover where id=1"));
  }

  @Test
  @Transactional
  void pricingHttpContract() throws Exception {
    // 走实际的请求映射和 JSON 转换，防止前后台的对象与数组在改动时被套错层。
    var mvc = MockMvcBuilders.standaloneSetup(pricing).setControllerAdvice(new Responses()).build();
    String auth = admin.getHeader("Authorization");
    String path = "/api/admin/pricing";
    mvc.perform(get("/api/pricing")).andExpect(status().isOk())
        .andExpect(jsonPath("$.authenticated").value(false))
        .andExpect(jsonPath("$.items").isArray());
    mvc.perform(get("/api/pricing").header("Authorization", "Bearer expired"))
        .andExpect(status().isOk()).andExpect(jsonPath("$.authenticated").value(false));
    mvc.perform(get("/api/pricing").header("Authorization", auth))
        .andExpect(status().isOk()).andExpect(jsonPath("$.authenticated").value(true));
    mvc.perform(get(path).header("Authorization", auth))
        .andExpect(status().isOk()).andExpect(jsonPath("$").isArray());
    var created = mvc.perform(post(path).header("Authorization", auth).contentType("application/json")
            .content(d.encode(newPrice(UUID.randomUUID().toString()))))
        .andExpect(status().isOk()).andExpect(jsonPath("$.id").isNumber())
        .andReturn().getResponse();
    String item = path + "/" + d.json.readTree(created.getContentAsByteArray()).get("id").asLong();
    mvc.perform(patch(item).header("Authorization", auth).contentType("application/json")
            .content(d.encode(Map.of("enabled", false))))
        .andExpect(status().isOk()).andExpect(jsonPath("$.enabled").value(false));
    mvc.perform(delete(item).header("Authorization", auth))
        .andExpect(status().isOk()).andExpect(jsonPath("$.deleted").value(true));
  }

  @Test
  @Transactional
  void pricingCatalogAndAdminRights() {
    var member = users.create(admin,
        newUser("price-" + UUID.randomUUID()).put("tier", "VIP").put("discount_bps", 8000));
    var user = session(member);
    String prefix = UUID.randomUUID().toString();
    String offline = prefix + "-off", real = prefix + "-real", mock = prefix + "-mock";
    var row = pricing.create(admin, newPrice(offline));
    long id = Data.num(row, "id");
    assertEquals(false, row.get("online"));
    assertEquals("Custom", row.get("provider_tag"));
    addChannel(offline, false);
    addChannel(real, true);
    addChannel(mock, true);
    addChannel(mock, true);
    pricing.create(admin, newPrice(real));
    pricing.create(admin, newPrice(mock).put("is_mock", true));
    pricing.create(admin, newPrice(prefix + "-second").put("is_mock", true));
    addChannel(prefix + "-second", true);
    var disabled = pricing.create(admin, newPrice(prefix + "-hidden").put("enabled", false));
    assertTrue(pricing.list(admin).stream()
        .anyMatch(p -> p.get("id").equals(disabled.get("id")) && Boolean.FALSE.equals(p.get("enabled"))));

    // 只比较本例的几行，库里已有的其他定价不会影响排序、隐藏和渠道去重断言。
    JsonNode guest = d.json.valueToTree(pricing.catalog(new MockHttpServletRequest()));
    assertEquals(4, guest.size());
    assertFalse(guest.get("authenticated").asBoolean());
    assertEquals("STANDARD", guest.get("user_tier").asText());
    assertEquals(10000, guest.get("user_discount_bps").asInt());
    var visible = new ArrayList<String>();
    for (var offer : guest.get("items")) {
      String model = offer.get("model").asText();
      if (!model.startsWith(prefix)) continue;
      visible.add(model);
      assertEquals(!offline.equals(model), offer.get("online").asBoolean());
      assertEquals(5000, offer.get("effective_discount_bps").asLong());
      assertEquals(2_000_000, offer.get("effective_input_micros").asLong());
      assertEquals(6_000_000, offer.get("effective_output_micros").asLong());
    }
    assertEquals(List.of(mock, prefix + "-second", real, offline), visible);
    var invalid = new MockHttpServletRequest();
    invalid.addHeader("Authorization", "Bearer expired");
    assertEquals(guest, d.json.valueToTree(pricing.catalog(invalid)));
    JsonNode personal = d.json.valueToTree(pricing.catalog(user));
    assertTrue(personal.get("authenticated").asBoolean());
    assertEquals("VIP", personal.get("user_tier").asText());
    assertEquals(8000, personal.get("user_discount_bps").asInt());
    for (var offer : personal.get("items")) {
      if (!offer.get("model").asText().startsWith(prefix)) continue;
      assertEquals(4000, offer.get("effective_discount_bps").asLong());
      assertEquals(1_600_000, offer.get("effective_input_micros").asLong());
      assertEquals(4_800_000, offer.get("effective_output_micros").asLong());
    }

    expectFault(403, "FORBIDDEN", () -> pricing.list(user));
    expectFault(403, "FORBIDDEN", () -> pricing.create(user, newPrice(real)));
    expectFault(403, "FORBIDDEN", () -> pricing.patch(user, id, newPrice(real)));
    expectFault(403, "FORBIDDEN", () -> pricing.delete(user, id));
    var update = d.json.createObjectNode().put("capability", "rerank").put("promo_badge", "")
        .put("description", "").put("input_price_micros", 10_000_000_000L);
    var edited = pricing.patch(admin, id, update);
    assertEquals(offline, edited.get("model"));
    assertEquals("rerank", edited.get("capability"));
    assertEquals("", edited.get("promo_badge"));
    assertEquals("", edited.get("description"));
    assertEquals(10_000_000_000L, Data.num(edited, "input_price_micros"));
    assertEquals(12_000_000L, Data.num(edited, "output_price_micros"));
    expectFault(409, "MODEL_PRICE_EXISTS", () -> pricing.create(admin, newPrice(real)));
    expectFault(409, "MODEL_PRICE_EXISTS", () -> pricing.patch(admin, id, newPrice(real)));
    assertEquals(Map.of("deleted", true), pricing.delete(admin, id));
    expectFault(404, "PRICE_NOT_FOUND", () -> pricing.patch(admin, id, update));
    expectFault(404, "PRICE_NOT_FOUND", () -> pricing.delete(admin, id));
  }

  @Test
  @Transactional
  void priceInputBoundaries() {
    var price = newPrice(UUID.randomUUID().toString());
    for (var bad : List.of(
        price.deepCopy().put("model", " "),
        price.deepCopy().put("model", "a".repeat(101)),
        price.deepCopy().put("display_name", "名".repeat(81)),
        price.deepCopy().put("provider_tag", "p".repeat(33)),
        price.deepCopy().put("capability", "other"),
        price.deepCopy().put("input_price_micros", -1),
        price.deepCopy().put("output_price_micros", 10_000_000_001L),
        price.deepCopy().put("official_input_micros", 1.5),
        price.deepCopy().put("official_output_micros", "500"),
        price.deepCopy().put("discount_bps", -1),
        price.deepCopy().put("discount_bps", 10001),
        price.deepCopy().put("promo_badge", "折".repeat(49)),
        price.deepCopy().put("description", "a".repeat(241)),
        price.deepCopy().put("is_mock", "false"),
        price.deepCopy().putNull("enabled"))) {
      assertEquals(400, assertThrows(Fault.class, () -> pricing.create(admin, bad)).status);
    }
    var row = pricing.create(admin, price.put("capability", "embedding").put("discount_bps", 0));
    assertEquals("embedding", row.get("capability"));
    assertEquals(0, Data.num(row, "discount_bps"));
    expectFault(400, "INVALID_NUMBER", () -> pricing.patch(admin, Data.num(row, "id"),
        d.json.createObjectNode().put("input_price_micros", Long.MAX_VALUE)));
  }

  @Test
  void aesAndBoundary() {
    var first = secrets.encrypt("unit-secret");
    assertNotEquals(first, secrets.encrypt("unit-secret"));
    assertEquals("unit-secret", secrets.decrypt(first));
    assertEquals(
        401,
        assertThrows(Fault.class, () -> channels.snapshot(new MockHttpServletRequest())).status);
    assertEquals(401, assertThrows(Fault.class, () -> secrets.user("Bearer invalid")).status);
  }

  @Test
  @Transactional
  void settlementUsesOriginalSnapshotBeforeAnyPriceLookup() {
    var owner = users.create(admin, newUser("bill-" + UUID.randomUUID()).put("discount_bps", 8000));
    var user = session(owner);
    long id = ((Number) createKey(user).get("id")).longValue();
    long other = ((Number) createKey(user).get("id")).longValue();
    String model = UUID.randomUUID().toString();
    long priceId = Data.num(pricing.create(admin, newPrice(model)), "id");
    var body = report(id, model);
    var first = keys.usage(internal, body);
    assertEquals(Map.of("deduplicated", false, "charged", true, "official_cost_micros", 20L,
        "cost_micros", 8L, "saved_micros", 12L, "effective_discount_bps", 4000L), first);
    var ledger = d.one("select * from quota_ledgers where request_id=?", body.get("request_id").asText());
    assertEquals(new Pricing.Charge(20, 8, 12, 4000), Pricing.Charge.fromLedger(ledger));

    // 模拟响应丢失后先调模型价和个人折扣，再带同一请求号重试。
    pricing.patch(admin, priceId, d.json.createObjectNode().put("discount_bps", 10000));
    users.patch(admin, Data.num(owner, "id"), d.json.createObjectNode().put("discount_bps", 7000));
    var replay = new HashMap<>(first);
    replay.put("deduplicated", true);
    replay.put("charged", false);
    assertEquals(replay, keys.usage(internal, body));
    checkTotals(id, 3, 8, 1);
    assertEquals(new Pricing.Charge(20, 14, 6, 7000).report(false, true),
        keys.usage(internal, report(id, model)));
    pricing.delete(admin, priceId);
    var neverQuote = new Pricing(d, a, channels) {
      @Override
      Charge quote(long ownerId, String name, long prompt, long completion) {
        throw new AssertionError("已有流水或无效用量不应再查价");
      }
    };
    var retry = new Keys(d, a, keys.tx, neverQuote);
    assertEquals(replay, retry.usage(internal, body));
    assertEquals(Pricing.Charge.ZERO.report(false, false),
        retry.usage(internal, report(id, model).put("status", "CLIENT_ABORTED")));
    for (var conflict : List.of(
        body.deepCopy().put("api_key_id", other),
        body.deepCopy().put("model", "other"),
        body.deepCopy().put("prompt_tokens", 1),
        body.deepCopy().put("completion_tokens", 2),
        body.deepCopy().put("total_tokens", 0),
        body.deepCopy().put("status", "CLIENT_ABORTED"))) {
      expectFault(409, "IDEMPOTENCY_CONFLICT", () -> retry.usage(internal, conflict));
    }
    checkTotals(id, 6, 22, 2);
    checkTotals(other, 0, 0, 0);
  }

  @Test
  @Transactional
  void nonBillableReportsAndFreeModels() {
    var owner = users.create(admin, newUser("free-" + UUID.randomUUID()).put("discount_bps", 8000));
    long id = ((Number) createKey(session(owner)).get("id")).longValue();
    String model = UUID.randomUUID().toString();
    long priceId = Data.num(pricing.create(admin, newPrice(model)), "id");
    var skipped = Map.of("deduplicated", false, "charged", false, "official_cost_micros", 0L,
        "cost_micros", 0L, "saved_micros", 0L, "effective_discount_bps", 10000L);
    for (String state : List.of("CLIENT_ABORTED", "UPSTREAM_ERROR", "EMPTY_STREAM",
        "HEARTBEAT_ONLY", "RATE_LIMITED", "INSUFFICIENT_BALANCE")) {
      assertEquals(skipped, keys.usage(internal, report(id, model).put("status", state)));
    }
    assertEquals(skipped, keys.usage(internal, report(id, model)
        .put("prompt_tokens", 0).put("completion_tokens", 0).put("total_tokens", 0)));
    checkTotals(id, 0, 0, 0);
    // 限免保留官方原价与全部节省额。无价和停用时只保留个人折扣，三种都要累加 Token。
    pricing.patch(admin, priceId, d.json.createObjectNode().put("discount_bps", 0));
    assertEquals(new Pricing.Charge(20, 0, 20, 0).report(false, true),
        keys.usage(internal, report(id, model)));
    pricing.patch(admin, priceId, d.json.createObjectNode().put("enabled", false));
    var free = new Pricing.Charge(0, 0, 0, 8000).report(false, true);
    assertEquals(free, keys.usage(internal, report(id, model)));
    assertEquals(free, keys.usage(internal, report(id, model + "-missing")));
    checkTotals(id, 9, 0, 3);
    assertEquals(0, d.db.queryForObject(
        "select count(*) from quota_ledgers where api_key_id=? and billed_wallet=1", Integer.class, id));
    assertEquals(0, d.db.queryForObject(
        "select count(*) from wallet_transactions where user_id=?", Integer.class, owner.get("id")));
  }

  @Test
  @Transactional
  void accumulatedMoneyCrossingJavascriptSafeLimit() {
    var user = session(users.create(admin, newUser("large-" + UUID.randomUUID())));
    long id = ((Number) createKey(user).get("id")).longValue();
    long safe = 9_007_199_254_740_991L;
    d.db.update("update api_keys set spent_micros=? where id=?", safe, id);
    JsonNode before = d.json.valueToTree(keys.list(user, "mine"));
    assertTrue(before.get(0).get("spent_micros").isIntegralNumber());
    assertEquals(safe, before.get(0).get("spent_micros").asLong());
    String model = UUID.randomUUID().toString();
    pricing.create(admin, newPrice(model));
    assertEquals(10L, keys.usage(internal, report(id, model)).get("cost_micros"));
    JsonNode after = d.json.valueToTree(keys.list(user, "mine"));
    assertEquals("9007199254741001", after.get(0).get("spent_micros").textValue());
  }

  @Test
  void concurrentSettlementAndRetry() throws Exception {
    var k =
        (Map<?, ?>)
            keys.create(admin, d.json.valueToTree(Map.of("name", "quota-test", "quota_tokens", 1)));
    long id = ((Number) k.get("id")).longValue();
    String hash = Secrets.hash((String) k.get("key"));
    keys.verify(internal, d.json.valueToTree(Map.of("key_hash", hash)));
    assertTrue(a.redis.hasKey(a.prefix + "key:v1:" + hash));
    String model = UUID.randomUUID().toString();
    long priceId = Data.num(pricing.create(admin, newPrice(model)), "id");
    var b = report(id, model);
    var other = report(id, model);
    var pool = Executors.newFixedThreadPool(3);
    long perRequest;
    try {
      var first = pool.submit(() -> keys.usage(internal, b));
      var second = pool.submit(() -> keys.usage(internal, other));
      var duplicate = pool.submit(() -> keys.usage(internal, b));
      assertNotEquals(first.get().get("deduplicated"), duplicate.get().get("deduplicated"));
      assertEquals(false, second.get().get("deduplicated"));
      perRequest = Data.num(second.get(), "cost_micros");
      assertTrue(perRequest > 0);
      assertEquals(perRequest, Data.num(first.get(), "cost_micros"));
      assertEquals(perRequest, Data.num(duplicate.get(), "cost_micros"));
    } finally {
      pool.shutdownNow();
      pricing.delete(admin, priceId);
    }
    assertEquals(true, keys.usage(internal, b).get("deduplicated"));
    assertEquals(
        409,
        assertThrows(Fault.class, () -> keys.usage(internal, b.deepCopy().put("model", "other")))
            .status);
    assertFalse(a.redis.hasKey(a.prefix + "key:v1:" + hash));
    checkTotals(id, 6, 2 * perRequest, 2);
  }
}
