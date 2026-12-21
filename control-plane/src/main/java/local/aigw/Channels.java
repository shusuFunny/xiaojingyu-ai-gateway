// 管理员在这里配置上游渠道，引擎从这里取得可用渠道快照。
// 从 publish 和 snapshot 看渠道、价格和收费标记如何随同一个版本交给引擎。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;

@RestController
class Channels {
  final ChannelMapper mapper;
  final Data d;
  final Access access;
  final TransactionTemplate tx;
  final String engine, token;
  final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

  Channels(
      ChannelMapper mapper,
      Data data,
      Access access,
      TransactionTemplate tx,
      @Value("${GW_ENGINE_URL:http://127.0.0.1:8000}") String engine,
      @Value("${GW_INTERNAL_TOKEN}") String token) {
    this.mapper = mapper;
    this.d = data;
    this.access = access;
    this.tx = tx;
    this.engine = engine;
    this.token = token;
  }

  // 编辑和探活都先按编号取渠道，找不到时统一返回 404。
  Map<String, Object> channel(long id) {
    var row = d.one("select * from channels where id=?", id);
    if (row == null) throw new Fault(404, "CHANNEL_NOT_FOUND");
    return row;
  }

  // 管理页面只需要知道是否配了密钥；内部调用上游时才解密取出原值。
  Map<String, Object> view(Map<String, Object> row, boolean internal) {
    var result = new LinkedHashMap<>(row);
    String cipher = (String) result.remove("api_key_ciphertext");
    if (internal) {
      result.put("api_key", access.secrets.decrypt(cipher));
      if (row.containsKey("paid")) result.put("paid", enabled(row.get("paid")));
    } else result.put("has_api_key", cipher != null);
    return result;
  }

  // 列表包括停用渠道，返回前逐条转换为管理员可见的字段。
  @GetMapping("/api/admin/channels")
  List<?> list(HttpServletRequest r) {
    access.admin(r);
    return mapper.channels(false).stream().map(row -> view(row, false)).toList();
  }

  // 第一次创建版本键时给它一个起始值，日后的发布在这个值上递增。
  private String versionKey() {
    String key = access.prefix + "channels:ver";
    access.redis.opsForValue().setIfAbsent(key, Long.toString(System.currentTimeMillis() * 1000));
    return key;
  }

  // 定价和渠道共用快照锁。若参加外层事务，必须等最外层提交后才递增版本，回滚不发布。
  synchronized <T> T publish(TransactionCallback<T> change) {
    return tx.execute(status -> {
      T result = change.doInTransaction(status);
      TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
        @Override
        public void afterCommit() {
          synchronized (Channels.this) {
            access.redis.opsForValue().increment(versionKey());
          }
        }
      });
      return result;
    });
  }

  private synchronized Object save(Long id, JsonNode b) {
    long saved =
        publish(
            status -> {
              var old = id == null ? Map.<String, Object>of() : channel(id);
              String name = field(b, "name", (String) old.get("name"), 64),
                  type = field(b, "type", (String) old.get("type"), 32),
                  model = field(b, "model", (String) old.get("model"), 100),
                  url = field(b, "base_url", (String) old.get("base_url"), 512);
              require(name, type, model, url);
              if (!Set.of("mock", "openai_compatible").contains(type))
                throw new Fault(400, "INVALID_TYPE");
              // 旧调用未提供能力字段时维持原有对话渠道语义，编辑时保留原值。
              String capability = field(b, "capability",
                  id == null ? "chat" : (String) old.get("capability"), 32);
              if (!Set.of("chat", "embedding", "rerank").contains(capability))
                throw new Fault(400, "INVALID_CAPABILITY");
              try {
                var uri = URI.create(url);
                if (!Set.of("http", "https").contains(uri.getScheme())
                    || uri.getHost() == null
                    || uri.getUserInfo() != null
                    || uri.getQuery() != null
                    || uri.getFragment() != null) throw new IllegalArgumentException();
              } catch (IllegalArgumentException e) {
                throw new Fault(400, "INVALID_BASE_URL");
              }
              String upstream =
                  b.has("upstream_model") && b.get("upstream_model").isNull()
                      ? null
                      : field(b, "upstream_model", (String) old.get("upstream_model"), 100);
              long weight = number(b, "weight", id == null ? 1 : num(old, "weight"), 1, 100);
              boolean enabled = flag(b, id == null ? null : old);
              // 编辑时省略密钥字段会保留原密文，显式清空才移除密钥。
              String cipher = (String) old.get("api_key_ciphertext");
              if (b.has("api_key")) {
                if (!(b.get("api_key").isNull() || b.get("api_key").isTextual()))
                  throw new Fault(400, "INVALID_API_KEY");
                cipher = access.secrets.encrypt(b.get("api_key").asText(""));
              }
              if (id == null)
                return d.insert(
                    "insert into"
                        + " channels(name,type,model,base_url,upstream_model,weight,enabled,api_key_ciphertext,capability)"
                        + " values(?,?,?,?,?,?,?,?,?)",
                    name,
                    type,
                    model,
                    url,
                    upstream,
                    weight,
                    enabled,
                    cipher, capability);
              d.db.update(
                  "update channels set"
                      + " name=?,type=?,model=?,base_url=?,upstream_model=?,weight=?,enabled=?,api_key_ciphertext=?,capability=?"
                      + " where id=?",
                  name,
                  type,
                  model,
                  url,
                  upstream,
                  weight,
                  enabled,
                  cipher,
                  capability,
                  id);
              return id;
            });
    return view(channel(saved), false);
  }

  // 新建时没有旧记录，由保存流程填入默认权重等配置。
  @PostMapping("/api/admin/channels")
  Object create(HttpServletRequest r, @RequestBody JsonNode b) {
    access.admin(r);
    return save(null, b);
  }

  // 局部编辑沿用未提交字段的旧值。
  @PatchMapping("/api/admin/channels/{id}")
  Object patch(HttpServletRequest r, @PathVariable long id, @RequestBody JsonNode b) {
    access.admin(r);
    return save(id, b);
  }

  // 删除成功也要提高版本号，让引擎在下一次查路由时更新列表。
  @DeleteMapping("/api/admin/channels/{id}")
  Object delete(HttpServletRequest r, @PathVariable long id) {
    access.admin(r);
    return publish(status -> {
      if (d.db.update("delete from channels where id=?", id) == 0)
        throw new Fault(404, "CHANNEL_NOT_FOUND");
      return Map.of("deleted", true);
    });
  }

  // 快照把版本号和启用渠道一起交给通过内部鉴权的引擎。
  @GetMapping("/internal/channels/active")
  synchronized Object snapshot(HttpServletRequest r) {
    access.internal(r);
    String ver = access.redis.opsForValue().get(versionKey());
    // 只按对外模型名精确匹配当前生效的价格，参考价、未定价和限免都不会拦住零余额用户。
    var active = d.db.queryForList("""
        select c.*, exists(select 1 from model_prices p
          where p.enabled=1 and p.model=cast(c.model as binary) and p.discount_bps>0
            and (p.input_price_micros>0 or p.output_price_micros>0)) as paid
        from channels c where c.enabled=1 order by c.id
        """);
    return Map.of(
        "version",
        ver == null ? 0 : Long.parseLong(ver),
        "channels",
        active.stream().map(row -> view(row, true)).toList());
  }

  // 探活委托引擎实际访问上游，管理端收到的是探测结果。
  @PostMapping("/api/admin/channels/{id}/probe")
  Object probe(HttpServletRequest r, @PathVariable long id) {
    access.admin(r);
    var cfg = view(channel(id), true);
    var call =
        HttpRequest.newBuilder(URI.create(engine + "/internal/probe/channel"))
            .timeout(Duration.ofSeconds(12))
            .header("Content-Type", "application/json")
            .header("X-Internal-Token", token)
            .POST(HttpRequest.BodyPublishers.ofString(d.encode(cfg)))
            .build();
    try {
      var result = http.send(call, HttpResponse.BodyHandlers.ofString());
      if (result.statusCode() == 200) return d.decode(result.body());
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    } catch (java.io.IOException ignored) {
    }
    throw new Fault(502, "PROBE_ENGINE_UNAVAILABLE");
  }
}
