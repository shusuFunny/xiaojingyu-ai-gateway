// 本机控制面集成测试验证迁移、管理权限和计费幂等。
// 启动前检查数据库与 Redis 命名空间，账号口令每次生成，避免复用固定的测试凭据。
package local.aigw;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import java.util.concurrent.*;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.*;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpServletRequest;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class ControlTest {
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

  private JsonNode newUser(String name) {
    return d.json
        .createObjectNode()
        .put("username", name)
        .put("password", UUID.randomUUID().toString())
        .put("role", "USER");
  }

  private MockHttpServletRequest session(Map<String, Object> user) {
    var request = new MockHttpServletRequest();
    request.addHeader(
        "Authorization",
        "Bearer "
            + secrets.session(
                Data.num(user, "id"), (String) user.get("username"), (String) user.get("role")));
    return request;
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
            assertEquals(Set.of("id", "username", "role", "enabled", "created_at"), row.keySet());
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
    assertTrue(
        list.stream()
            .allMatch(
                r -> r.keySet().equals(Set.of("id", "username", "role", "enabled", "created_at"))));
    var user =
        session(
            list.stream().filter(r -> name.equals(r.get("username"))).findFirst().orElseThrow());
    assertEquals(403, assertThrows(Fault.class, () -> users.list(user)).status);
    String deniedName = "deny-" + UUID.randomUUID();
    var denied =
        ((com.fasterxml.jackson.databind.node.ObjectNode) newUser(deniedName)).put("role", "ADMIN");
    assertEquals(403, assertThrows(Fault.class, () -> users.create(user, denied)).status);
    assertNull(d.one("select id from users where username=?", deniedName));
    assertEquals(
        400,
        assertThrows(
                Fault.class, () -> users.create(admin, denied.deepCopy().put("password", "short")))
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
        () -> Gateway.ensureDemo(d.db, passwords, name, "different-password"));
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
  void concurrentSettlementAndRetry() throws Exception {
    var k =
        (Map<?, ?>)
            keys.create(admin, d.json.valueToTree(Map.of("name", "quota-test", "quota_tokens", 1)));
    long id = ((Number) k.get("id")).longValue();
    String hash = Secrets.hash((String) k.get("key"));
    keys.verify(internal, d.json.valueToTree(Map.of("key_hash", hash)));
    assertTrue(a.redis.hasKey(a.prefix + "key:v1:" + hash));
    var b =
        d.json
            .createObjectNode()
            .put("request_id", UUID.randomUUID().toString())
            .put("api_key_id", id)
            .put("model", "test")
            .put("prompt_tokens", 2)
            .put("completion_tokens", 1)
            .put("total_tokens", 3)
            .put("status", "SUCCESS");
    var other = b.deepCopy().put("request_id", UUID.randomUUID().toString());
    var pool = Executors.newFixedThreadPool(2);
    try {
      var first = pool.submit(() -> keys.usage(internal, b));
      var second = pool.submit(() -> keys.usage(internal, other));
      first.get();
      second.get();
    } finally {
      pool.shutdownNow();
    }
    assertEquals(true, ((Map<?, ?>) keys.usage(internal, b)).get("deduplicated"));
    assertEquals(
        409,
        assertThrows(Fault.class, () -> keys.usage(internal, b.deepCopy().put("model", "other")))
            .status);
    assertFalse(a.redis.hasKey(a.prefix + "key:v1:" + hash));
    assertEquals(
        6L, d.db.queryForObject("select used_tokens from api_keys where id=?", Long.class, id));
    assertEquals(
        2,
        d.db.queryForObject(
            "select count(*) from quota_ledgers where api_key_id=?", Integer.class, id));
  }
}
