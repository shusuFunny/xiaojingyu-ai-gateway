// 管理员在这里创建账号、发放初始余额、调整会员折扣和启停账号。
// 从 create 看开户和入账如何一起提交，再看 patch 如何保护演示账号和清理缓存。
package local.aigw;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/users")
class Users {
  private final Data data;
  private final Access access;
  private final BCryptPasswordEncoder passwords;
  private final Keys keys;
  private final TransactionTemplate tx;
  private final String demoName;

  Users(Data data, Access access, BCryptPasswordEncoder passwords, Keys keys,
      TransactionTemplate tx, @Value("${GW_DEMO_NAME:demo}") String demoName) {
    this.data = data;
    this.access = access;
    this.passwords = passwords;
    this.keys = keys;
    this.tx = tx;
    this.demoName = demoName.isBlank() ? "demo" : demoName;
  }

  private static String tier(JsonNode body, String fallback) {
    String value = Data.field(body, "tier", fallback, 24);
    if (!Set.of("STANDARD", "VIP", "ENTERPRISE").contains(value))
      throw new Fault(400, "INVALID_TIER");
    return value;
  }

  private static long discount(JsonNode body, long fallback) {
    // 用户折扣最低一折，限时免费只在模型活动里设置。
    return Data.number(body, "discount_bps", fallback, 1000, 10000);
  }

  private Map<String, Object> user(long id) {
    return Data.browserUser(data.one("select " + Data.USER_COLUMNS + " from users where id=?", id));
  }

  @GetMapping
  List<Map<String, Object>> list(HttpServletRequest request) {
    access.admin(request);
    return data.db.queryForList("select " + Data.USER_COLUMNS + " from users order by id desc")
        .stream().map(Data::browserUser).toList();
  }

  // 先核实管理员身份，再验证角色和密码；长度下限按字符码点、BCrypt 上限按 UTF-8 字节计算。
  @PostMapping
  Map<String, Object> create(HttpServletRequest request, @RequestBody JsonNode body) {
    access.admin(request);
    String username = Data.field(body, "username", null, 64);
    String password = Data.field(body, "password", null, 128);
    String role = Data.field(body, "role", null, 16);
    Data.require(username, password, role);
    if (!role.equals("USER") && !role.equals("ADMIN")) throw new Fault(400, "INVALID_ROLE");
    if (password.codePointCount(0, password.length()) < 8
        || password.getBytes(StandardCharsets.UTF_8).length > 72)
      throw new Fault(400, "INVALID_PASSWORD");
    boolean enabled = Data.flag(body, null);
    if (!enabled && demoName.equalsIgnoreCase(username))
      throw new Fault(400, "CANNOT_DISABLE_DEMO_USER");
    String tier = tier(body, "STANDARD");
    long discount = discount(body, 10000);
    long initial = Data.number(body, "initial_balance_micros", 0, 0, Wallet.MAX_AMOUNT);
    String encoded = passwords.encode(password);
    synchronized (keys) {
      return tx.execute(status -> {
        long id;
        try {
          id = data.insert(
              "insert into users(username,password_hash,role,enabled,tier,discount_bps)"
                  + " values(?,?,?,?,?,?)", username, encoded, role, enabled, tier, discount);
        } catch (DuplicateKeyException e) {
          throw new Fault(409, "USERNAME_EXISTS");
        }
        // 新插入的账号已由本事务独占，不会有旧 Key 缓存。发款失败时开户也要一起回滚。
        if (initial > 0)
          Wallet.post(data, id, 0, initial, "ADMIN_GRANT", "ADMIN", "init-user-" + id, "开户赠额");
        return user(id);
      });
    }
  }

  @PatchMapping("/{id}")
  Map<String, Object> patch(HttpServletRequest request, @PathVariable long id,
      @RequestBody JsonNode body) {
    // 必须锁住写验证缓存的那个 Keys 实例，直到事务提交，避免旧验证结果在删除后又写回来。
    synchronized (keys) {
      access.admin(request);
      if (!body.isObject()) throw new Fault(400, "INVALID_USER");
      return tx.execute(status -> {
        // 用和启动时相同的数据库用户名比较规则识别演示账号。
        var old = data.one(
            "select tier,discount_bps,enabled,username=? as demo_user from users where id=? for update",
            demoName, id);
        if (old == null) throw new Fault(404, "USER_NOT_FOUND");
        boolean enabled = Data.flag(body, old);
        if (!enabled) {
          if (Data.num(access.account(request), "id") == id)
            throw new Fault(400, "CANNOT_DISABLE_SELF");
          if (Data.enabled(old.get("demo_user")))
            throw new Fault(400, "CANNOT_DISABLE_DEMO_USER");
        }
        data.db.update(
            "update users set tier=?,discount_bps=?,enabled=? where id=?",
            tier(body, (String) old.get("tier")),
            discount(body, Data.num(old, "discount_bps")),
            enabled,
            id);
        // 提交前批量删除。若 Redis 出错，数据库也回滚，避免禁用成功却仍能用缓存调用。
        if (!enabled) keys.clearUserCache(id);
        return user(id);
      });
    }
  }
}
