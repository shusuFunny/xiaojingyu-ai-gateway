// 控制面的接口共用这里的查库和入参校验方法。
// 从 account 看登录身份与余额如何读取，再看文件末尾怎样让浏览器无损接收大额数字。
package local.aigw;

import com.fasterxml.jackson.databind.*;
import java.sql.Statement;
import java.util.*;
import org.springframework.core.MethodParameter;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.server.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyAdvice;

@Component
class Data {
  final JdbcTemplate db;
  final ObjectMapper json;

  Data(JdbcTemplate db, ObjectMapper json) {
    this.db = db;
    this.json = json;
  }

  // 查不到记录时返回空值，调用处按业务选择对应的错误码。
  Map<String, Object> one(String query, Object... args) {
    var rows = db.queryForList(query, args);
    return rows.isEmpty() ? null : rows.get(0);
  }

  static final String USER_COLUMNS =
      "id,username,role,enabled,tier,discount_bps,balance_micros,created_at";

  // 控制面查身份、验 Key 和写缓存始终使用原始整数，避免给引擎传入字符串。
  Map<String, Object> account(long id) {
    var u = one("select " + USER_COLUMNS + " from users where id=? and enabled=1", id);
    if (u == null) throw new Fault(401, "INVALID_SESSION");
    return u;
  }

  static Object browserMicros(long amount) {
    // 不能用 Math.abs，最小的负数取绝对值仍会溢出。
    if (amount < -9_007_199_254_740_991L || amount > 9_007_199_254_740_991L)
      return Long.toString(amount);
    return amount;
  }

  static Map<String, Object> browserUser(Map<String, Object> row) {
    var out = new LinkedHashMap<>(row);
    out.put("enabled", enabled(row.get("enabled")));
    out.put("balance_micros", browserMicros(num(row, "balance_micros")));
    return out;
  }

  // 参数独立绑定到预编译语句，并取回数据库生成的主键供接口回查。
  long insert(String sql, Object... args) {
    var keys = new GeneratedKeyHolder();
    db.update(
        conn -> {
          var ps = conn.prepareStatement(sql, Statement.RETURN_GENERATED_KEYS);
          for (int i = 0; i < args.length; i++) ps.setObject(i + 1, args[i]);
          return ps;
        },
        keys);
    return keys.getKey().longValue();
  }

  String encode(Object obj) {
    try {
      return json.writeValueAsString(obj);
    } catch (Exception e) {
      throw new IllegalArgumentException(e);
    }
  }

  JsonNode decode(Object obj) {
    try {
      return json.readTree(obj.toString());
    } catch (Exception e) {
      throw new IllegalStateException(e);
    }
  }

  static long num(Map<String, Object> row, String field) {
    return ((Number) row.get(field)).longValue();
  }

  // 缺字段可用旧值；显式传入空白、错误类型或超长文本会得到 400。
  static String field(JsonNode b, String key, String fallback, int max) {
    if (!b.has(key)) return fallback;
    var v = b.get(key);
    if (!v.isTextual() || v.asText().isBlank() || v.asText().length() > max)
      throw new Fault(400, "INVALID_" + key.toUpperCase(Locale.ROOT));
    return v.asText();
  }

  // 数值必须是可表示的整数，再按具体字段的取值范围检查。
  static long number(JsonNode b, String key, long fallback, long min, long max) {
    if (!b.has(key)) return fallback;
    var v = b.get(key);
    if (!v.isIntegralNumber() || !v.canConvertToLong() || v.asLong() < min || v.asLong() > max)
      throw new Fault(400, "INVALID_NUMBER");
    return v.asLong();
  }

  // 新建默认启用，编辑时未传开关则沿用旧状态。
  static boolean flag(JsonNode b, Map<String, Object> old) {
    return flag(b, "enabled", old == null || enabled(old.get("enabled")));
  }

  // 模拟标记和启停开关只接受 JSON 布尔值，避免把字符串 "false" 当成真。
  static boolean flag(JsonNode b, String key, boolean fallback) {
    if (!b.has(key)) return fallback;
    if (!b.get(key).isBoolean()) throw new Fault(400, "INVALID_" + key.toUpperCase(Locale.ROOT));
    return b.get(key).asBoolean();
  }

  static boolean enabled(Object o) {
    return Boolean.TRUE.equals(o) || o instanceof Number n && n.intValue() == 1;
  }

  static void require(Object... values) {
    for (Object o : values) if (o == null) throw new Fault(400, "MISSING_FIELD");
  }
}

// /me 直接返回内部账号对象，只在 HTTP 写出前复制公开视图，避免改变共享的查询结果。
@RestControllerAdvice(assignableTypes = Access.class)
class AccountResponse implements ResponseBodyAdvice<Map<String, Object>> {
  @Override
  public boolean supports(MethodParameter method, Class<? extends HttpMessageConverter<?>> type) {
    return method.getMethod() != null && method.getMethod().getName().equals("me");
  }

  @Override
  public Map<String, Object> beforeBodyWrite(Map<String, Object> body, MethodParameter method,
      MediaType media, Class<? extends HttpMessageConverter<?>> type, ServerHttpRequest request,
      ServerHttpResponse response) {
    return Data.browserUser(body);
  }
}
