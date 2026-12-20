// 浏览器登录和查询当前身份，都从这里进入控制面。
// 读 login 看密码如何换成登录凭证，再读 account 和 admin 看后续请求如何核实身份。
package local.aigw;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.web.bind.annotation.*;

@RestController
class Access {
  final Data data;
  final Secrets secrets;
  final StringRedisTemplate redis;
  final String prefix;
  final BCryptPasswordEncoder passwords;

  Access(
      Data data,
      Secrets secrets,
      StringRedisTemplate redis,
      BCryptPasswordEncoder passwords,
      @Value("${GW_REDIS_PREFIX:aigw:}") String prefix) {
    this.data = data;
    this.secrets = secrets;
    this.redis = redis;
    this.passwords = passwords;
    this.prefix = prefix;
  }

  // 凭证提供用户编号，再查库确认账号仍启用，权限以当前数据库记录为准。
  Map<String, Object> account(HttpServletRequest req) {
    return data.account(secrets.user(req.getHeader("Authorization")));
  }

  // 管理接口共用这道角色检查，普通用户在读取管理数据之前就会收到 403。
  void admin(HttpServletRequest req) {
    if (!"ADMIN".equals(account(req).get("role"))) throw new Fault(403, "FORBIDDEN");
  }

  // 引擎调用内部接口时使用单独的服务凭证。
  void internal(HttpServletRequest req) {
    secrets.internal(req.getHeader("X-Internal-Token"));
  }

  // 探活会实际查询数据库并向 Redis 发出 PING，两边都可用才报告正常。
  @GetMapping("/healthz")
  Map<String, Object> health() {
    data.db.queryForObject("select 1", Integer.class);
    if (!"PONG"
        .equals(
            redis.execute(
                (org.springframework.data.redis.core.RedisCallback<String>) c -> c.ping())))
      throw new Fault(503, "REDIS_UNAVAILABLE");
    return Map.of("ok", true);
  }

  // 一次 Lua 调用同时统计来源 IP、该 IP 下的账号尝试次数，并给首次计数设置一分钟有效期。
  private static final DefaultRedisScript<Long> LOGIN =
      new DefaultRedisScript<>(
          """
          local a=redis.call('INCR',KEYS[1]); if a==1 then redis.call('EXPIRE',KEYS[1],60) end
          local b=redis.call('INCR',KEYS[2]); if b==1 then redis.call('EXPIRE',KEYS[2],60) end
          if a>60 or b>10 then return 0 end return 1
          """,
          Long.class);

  // 先占用登录尝试次数，再用 BCrypt 比对已启用账号的密码；通过后才签发会话。
  @PostMapping("/api/auth/login")
  Map<String, Object> login(HttpServletRequest req, @RequestBody JsonNode b) {
    String name = Data.field(b, "username", null, 64),
        password = Data.field(b, "password", null, 128);
    Data.require(name, password);
    String ip = req.getRemoteAddr();
    if (!Long.valueOf(1)
        .equals(
            redis.execute(
                LOGIN,
                List.of(
                    prefix + "login:ip:" + ip,
                    prefix + "login:acct:" + ip + ":" + Secrets.hash(name)))))
      throw new Fault(429, "LOGIN_RATE_LIMITED");
    var row = data.one("select * from users where username=? and enabled=1", name);
    if (row == null || !passwords.matches(password, (String) row.get("password_hash")))
      throw new Fault(401, "INVALID_CREDENTIALS");
    return Map.of(
        "access_token",
        secrets.session(Data.num(row, "id"), name, (String) row.get("role")),
        "token_type",
        "Bearer");
  }

  // 前端刷新页面时从这里重新取得身份，决定能展示哪个入口。
  @GetMapping("/api/auth/me")
  Map<String, Object> me(HttpServletRequest req) {
    return account(req);
  }
}
