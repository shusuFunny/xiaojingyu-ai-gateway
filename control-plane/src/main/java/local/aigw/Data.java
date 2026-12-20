// 控制面的接口共用这里的查库和入参校验方法。
// 从 account 看账号如何核实，再看 field 和 number 如何区分省略字段与填错值。
package local.aigw;

import com.fasterxml.jackson.databind.*;
import java.sql.Statement;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.stereotype.Component;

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

  // 只取启用账号的公开身份字段，已停用会话也会在这里失效。
  Map<String, Object> account(long id) {
    var u = one("select id,username,role from users where id=? and enabled=1", id);
    if (u == null) throw new Fault(401, "INVALID_SESSION");
    return u;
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
    if (!b.has("enabled")) return old == null || enabled(old.get("enabled"));
    if (!b.get("enabled").isBoolean()) throw new Fault(400, "INVALID_ENABLED");
    return b.get("enabled").asBoolean();
  }

  static boolean enabled(Object o) {
    return Boolean.TRUE.equals(o) || o instanceof Number n && n.intValue() == 1;
  }

  static void require(Object... values) {
    for (Object o : values) if (o == null) throw new Fault(400, "MISSING_FIELD");
  }
}
