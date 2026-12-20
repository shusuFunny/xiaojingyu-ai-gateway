// 前台在这里管理自己的 API Key，引擎也通过这里验证 Key 和登记用量。
// 沿 verify 看请求能用哪把 Key，再读 usage 看同一次调用如何只扣一次额度。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.time.Duration;
import java.util.*;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;

@RestController
class Keys {
  final Data d;
  final Access access;
  final TransactionTemplate tx;

  Keys(Data d, Access access, TransactionTemplate tx) {
    this.d = d;
    this.access = access;
    this.tx = tx;
  }

  private String cache(Map<String, Object> key) {
    return access.prefix + "key:v1:" + key.get("key_hash");
  }

  private Map<String, Object> byId(long id) {
    return d.one("select * from api_keys where id=?", id);
  }

  // 按编号处理 Key 前先核对归属，管理员可以管理其他用户的 Key。
  private Map<String, Object> owned(HttpServletRequest r, long id) {
    var u = access.account(r);
    var k = byId(id);
    if (k == null) throw new Fault(404, "KEY_NOT_FOUND");
    if (!"ADMIN".equals(u.get("role")) && num(k, "user_id") != num(u, "id"))
      throw new Fault(403, "FORBIDDEN");
    return k;
  }

  // 返回列表时移除密钥哈希，并把模型名单还原成前端可直接使用的数组。
  private Map<String, Object> view(Map<String, Object> k) {
    var out = new LinkedHashMap<>(k);
    out.remove("key_hash");
    out.put("allowed_models", d.decode(out.remove("allowed_models_json")));
    out.put("enabled", enabled(k.get("enabled")));
    return out;
  }

  private String models(JsonNode b, String fallback) {
    if (!b.has("allowed_models")) return fallback;
    var list = b.get("allowed_models");
    if (list.isNull()) return "[]";
    if (!list.isArray()) throw new Fault(400, "INVALID_MODELS");
    for (var v : list)
      if (!v.isTextual() || v.asText().isBlank() || v.asText().length() > 100)
        throw new Fault(400, "INVALID_MODEL");
    return d.encode(list);
  }

  // 前台传 scope=mine 时管理员也只看自己的记录；普通用户的查询始终按本人编号过滤。
  @GetMapping("/api/keys")
  Object list(HttpServletRequest r, @RequestParam(name = "scope", required = false) String scope) {
    var u = access.account(r);
    var keys =
        "ADMIN".equals(u.get("role")) && !"mine".equals(scope)
            ? d.db.queryForList("select * from api_keys order by id desc")
            : d.db.queryForList(
                "select * from api_keys where user_id=? order by id desc", u.get("id"));
    return keys.stream().map(this::view).toList();
  }

  // 明文 Key 只在签发响应里出现一次，库里保留识别前缀和用于验证的哈希。
  @PostMapping("/api/keys")
  Object create(HttpServletRequest r, @RequestBody JsonNode b) {
    var u = access.account(r);
    long owner = number(b, "user_id", num(u, "id"), 1, Long.MAX_VALUE);
    if (owner != num(u, "id") && !"ADMIN".equals(u.get("role"))) throw new Fault(403, "FORBIDDEN");
    d.account(owner);
    String name = field(b, "name", null, 64);
    require(name);
    String secret = access.secrets.token();
    long id =
        d.insert(
            "insert into"
                + " api_keys(user_id,name,key_prefix,key_hash,allowed_models_json,rpm_limit,quota_tokens,enabled)"
                + " values(?,?,?,?,?,?,?,?)",
            owner,
            name,
            secret.substring(0, 16),
            Secrets.hash(secret),
            models(b, "[]"),
            number(b, "rpm_limit", 60, 1, Integer.MAX_VALUE),
            number(b, "quota_tokens", 100000, 0, Long.MAX_VALUE),
            flag(b, null));
    var result = view(byId(id));
    result.put("key", secret);
    return result;
  }

  // 变更模型、限额或开关后清除缓存，让下一次验证重新读取配置。
  @PatchMapping("/api/keys/{id}")
  synchronized Object patch(HttpServletRequest r, @PathVariable long id, @RequestBody JsonNode b) {
    var old = owned(r, id);
    if (old.get("revoked_at") != null) throw new Fault(409, "KEY_REVOKED");
    d.db.update(
        "update api_keys set name=?,allowed_models_json=?,rpm_limit=?,quota_tokens=?,enabled=?"
            + " where id=?",
        field(b, "name", (String) old.get("name"), 64),
        models(b, old.get("allowed_models_json").toString()),
        number(b, "rpm_limit", num(old, "rpm_limit"), 1, Integer.MAX_VALUE),
        number(b, "quota_tokens", num(old, "quota_tokens"), 0, Long.MAX_VALUE),
        flag(b, old),
        id);
    access.redis.delete(cache(old));
    return view(byId(id));
  }

  // 吊销保留记录、流水和首次吊销时间，同时停用 Key 并清除验证缓存。
  @DeleteMapping("/api/keys/{id}")
  synchronized Object revoke(HttpServletRequest r, @PathVariable long id) {
    var old = owned(r, id);
    d.db.update(
        "update api_keys set enabled=0,revoked_at=coalesce(revoked_at,utc_timestamp(6)) where id=?",
        id);
    access.redis.delete(cache(old));
    return Map.of("revoked", true);
  }

  // 先核实查看者是否有权管理这把 Key，再取最近的额度流水。
  @GetMapping("/api/keys/{id}/ledgers")
  Object ledger(HttpServletRequest r, @PathVariable long id) {
    owned(r, id);
    return d.db.queryForList(
        "select * from quota_ledgers where api_key_id=? order by id desc limit 500", id);
  }

  // 两条路径都核实账号启用态；JWT 指定的计费 Key 还必须由该账号持有。
  @PostMapping("/internal/keys/verify")
  synchronized Object verify(HttpServletRequest r, @RequestBody JsonNode b) {
    access.internal(r);
    Map<String, Object> k;
    if (b.has("key_hash")) {
      k = verifiedBearer(b.path("key_hash").asText());
    } else {
      long owner = number(b, "user_id", 0, 1, Long.MAX_VALUE);
      d.account(owner);
      k =
          b.has("api_key_id")
              ? d.one(
                  "select * from api_keys where user_id=? and id=? and enabled=1 and revoked_at is"
                      + " null",
                  owner,
                  b.path("api_key_id").asLong())
              : d.one(
                  "select * from api_keys where user_id=? and enabled=1 and revoked_at is null"
                      + " order by id desc limit 1",
                  owner);
      if (k == null) throw new Fault(403, "NO_ACTIVE_API_KEY");
    }
    var metadata = view(k);
    metadata.put("api_key_id", metadata.remove("id"));
    metadata
        .keySet()
        .retainAll(
            Set.of(
                "api_key_id",
                "user_id",
                "key_prefix",
                "enabled",
                "allowed_models",
                "rpm_limit",
                "quota_tokens",
                "used_tokens"));
    // 验证结果由控制面写入短期缓存，使刷新缓存和吊销能在同一进程锁内协调。
    // A single publisher fills this cache. A delayed engine response cannot repopulate a revoked
    // key.
    access.redis.opsForValue().set(cache(k), d.encode(metadata), Duration.ofSeconds(60));
    return metadata;
  }

  Map<String, Object> verifiedBearer(String hash) {
    var key = d.one("select * from api_keys where key_hash=?", hash);
    if (key == null || !enabled(key.get("enabled")) || key.get("revoked_at") != null)
      throw new Fault(401, "INVALID_API_KEY");
    d.account(num(key, "user_id"));
    return key;
  }

  // 引擎用同一个 request_id 重试结算时，已有流水决定这次是重复报告还是数据冲突。
  @PostMapping("/internal/usage/report")
  synchronized Object usage(HttpServletRequest r, @RequestBody JsonNode b) {
    access.internal(r);
    String req = field(b, "request_id", null, 64),
        model = field(b, "model", null, 100),
        state = field(b, "status", null, 32);
    require(req, model, state);
    long id = number(b, "api_key_id", -1, 1, Long.MAX_VALUE),
        p = number(b, "prompt_tokens", -1, 0, Integer.MAX_VALUE),
        c = number(b, "completion_tokens", -1, 0, Integer.MAX_VALUE),
        total = number(b, "total_tokens", -1, 0, Integer.MAX_VALUE);
    if (id <= 0 || p < 0 || c < 0 || total < 0) throw new Fault(400, "INVALID_USAGE");
    boolean duplicate =
        tx.execute(
            status -> {
              // 事务先锁 Key 行，再按请求号锁流水；并发结算在核对旧记录前要等前一笔提交。
              var key = d.one("select id from api_keys where id=? for update", id);
              if (key == null) throw new Fault(404, "KEY_NOT_FOUND");
              var existing =
                  d.one("select * from quota_ledgers where request_id=? for update", req);
              if (existing != null) {
                // 同一请求号只有用量、模型、状态和 Key 都吻合才算重试，内容不同返回 409。
                if (id != num(existing, "api_key_id")
                    || !model.equals(existing.get("model"))
                    || p != num(existing, "prompt_tokens")
                    || c != num(existing, "completion_tokens")
                    || total != num(existing, "total_tokens")
                    || !state.equals(existing.get("status")))
                  throw new Fault(409, "IDEMPOTENCY_CONFLICT");
                return true;
              }
              // 只有成功且用量大于零才写流水；增加累计用量与写流水在同一事务内完成。
              if (!"SUCCESS".equals(state) || total == 0) return false;
              d.db.update(
                  "insert into"
                      + " quota_ledgers(api_key_id,request_id,model,prompt_tokens,completion_tokens,total_tokens,status)"
                      + " values(?,?,?,?,?,?,?)",
                  id,
                  req,
                  model,
                  p,
                  c,
                  total,
                  state);
              d.db.update("update api_keys set used_tokens=used_tokens+? where id=?", total, id);
              return false;
            });
    var key = byId(id);
    if (num(key, "used_tokens") >= num(key, "quota_tokens")) access.redis.delete(cache(key));
    return Map.of(
        "deduplicated", duplicate, "charged", "SUCCESS".equals(state) && total > 0 && !duplicate);
  }
}
