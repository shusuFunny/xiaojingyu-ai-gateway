// 这里给助手引擎提供只读的成本授权和渠道清单。
// 两条接口先核实服务凭证和当前用户，再用固定字段返回数据，渠道密钥始终留在既有快照接口。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;

@RestController
class AgentInternal {
  private final Access access;
  private final Data data;
  private final Keys keys;

  AgentInternal(Access access, Data data, Keys keys) {
    this.access = access;
    this.data = data;
    this.keys = keys;
  }

  @PostMapping("/internal/billing/summary")
  @Transactional(readOnly = true)
  Map<String, Object> billing(HttpServletRequest request, @RequestBody JsonNode body) {
    access.internal(request);
    String auth = authType(body);
    long boundKey = 0;
    long userId;
    String role;
    if ("api_key".equals(auth)) {
      String hash = field(body, "key_hash", null, 64);
      require(hash);
      var verified = keys.verifiedBearer(hash);
      boundKey = num(verified, "id");
      userId = num(verified, "user_id");
      role = "USER";
    } else {
      var account = jwtAccount(body);
      userId = num(account, "id");
      role = (String) account.get("role");
    }
    long days = number(body, "days", 7, 1, 90);
    long target = number(body, "target_api_key_id", 0, 1, Long.MAX_VALUE);
    if (boundKey != 0 && target != 0 && target != boundKey) throw new Fault(403, "FORBIDDEN");

    var where = new StringBuilder(" where 1=1");
    var args = new ArrayList<Object>();
    // 外发 Key 的最小范围是它自己，即使账号名下还有其他 Key。
    if (boundKey != 0) add(where, args, " and k.id=?", boundKey);
    else if (!"ADMIN".equals(role)) add(where, args, " and k.user_id=?", userId);
    if (target != 0 && boundKey == 0) add(where, args, " and k.id=?", target);
    var owned = data.db.queryForList("""
        select k.id as api_key_id, k.user_id, k.name, u.username as owner_username,
               k.enabled, k.revoked_at, k.quota_tokens, k.used_tokens,
               greatest(k.quota_tokens-k.used_tokens, 0) as remaining_tokens,
               case when k.quota_tokens=0 then 1 else k.used_tokens/k.quota_tokens end as usage_ratio
        from api_keys k join users u on u.id=k.user_id
        """ + where + " order by k.used_tokens desc,k.id", args.toArray());
    if (target != 0 && owned.isEmpty())
      throw "ADMIN".equals(role) ? new Fault(404, "KEY_NOT_FOUND") : new Fault(403, "FORBIDDEN");

    // 账本查询用完全相同的 Key 范围，日期按 UTC 的自然日从今天向前数。
    args.add(days - 1);
    var ledger = data.one("""
        select count(*) as request_count, coalesce(sum(l.prompt_tokens),0) as prompt_tokens,
               coalesce(sum(l.completion_tokens),0) as completion_tokens,
               coalesce(sum(l.total_tokens),0) as total_tokens
        from quota_ledgers l join api_keys k on k.id=l.api_key_id
        """ + where + " and l.created_at >= date_sub(utc_date(), interval ? day)"
            + " and l.created_at < date_add(utc_date(), interval 1 day)", args.toArray());
    return Map.of("effective_role", role, "user_id", userId, "days", days,
        "authorized_key_ids", owned.stream().map(row -> num(row, "api_key_id")).toList(),
        "keys", owned, "ledger_summary", ledger);
  }

  @PostMapping("/internal/ops/channels")
  List<Map<String, Object>> channels(HttpServletRequest request, @RequestBody JsonNode body) {
    access.internal(request);
    if ("api_key".equals(authType(body))) {
      // 传入已知凭据时先检查它是否仍有效；无论归属角色，Key 一律没有排障权限。
      if (body.has("key_hash")) keys.verifiedBearer(field(body, "key_hash", null, 64));
      else if (body.has("user_id")) jwtAccount(body);
      throw new Fault(403, "FORBIDDEN");
    }
    if (!"ADMIN".equals(jwtAccount(body).get("role"))) throw new Fault(403, "FORBIDDEN");
    long channel = number(body, "channel_id", 0, 1, Long.MAX_VALUE);
    String model = field(body, "model", null, 100);
    var where = new StringBuilder(" where 1=1");
    var args = new ArrayList<Object>();
    if (channel != 0) add(where, args, " and id=?", channel);
    if (model != null) add(where, args, " and model=?", model);
    return data.db.queryForList("""
        select id,name,type,capability,model,upstream_model,weight,enabled,
               api_key_ciphertext is not null as has_api_key from channels
        """ + where + " order by enabled desc,id", args.toArray());
  }

  private Map<String, Object> jwtAccount(JsonNode body) {
    long userId = number(body, "user_id", 0, 1, Long.MAX_VALUE);
    if (userId == 0) throw new Fault(400, "MISSING_FIELD");
    return data.account(userId);
  }

  private static String authType(JsonNode body) {
    String auth = field(body, "auth_type", "", 16);
    if (!"jwt".equals(auth) && !"api_key".equals(auth)) throw new Fault(400, "INVALID_AUTH_TYPE");
    return auth;
  }

  private static void add(StringBuilder where, List<Object> args, String sql, Object value) {
    where.append(sql);
    args.add(value);
  }
}
