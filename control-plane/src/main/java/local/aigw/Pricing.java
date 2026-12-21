// 价格广场和管理后台从这里读取模型单价，管理员也在这里维护活动折扣。
// 从 quote 看首次结算如何取价，再看 save 如何让引擎同步更新收费标记。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.math.BigInteger;
import java.util.*;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.web.bind.annotation.*;

@RestController
class Pricing {
  private static final long FULL = 10_000;
  private static final long MAX_PRICE = 10_000_000_000L;
  private final Data d;
  private final Access access;
  private final Channels channels;

  Pricing(Data d, Access access, Channels channels) {
    this.d = d;
    this.access = access;
    this.channels = channels;
  }

  // 这四项一起落库和回传。重试只按原流水还原，调价和删除都不能影响旧账。
  record Charge(long official, long cost, long saved, long discount) {
    static final Charge ZERO = new Charge(0, 0, 0, FULL);

    static Charge fromLedger(Map<String, Object> row) {
      return new Charge(
          num(row, "official_cost_micros"),
          num(row, "cost_micros"),
          num(row, "saved_micros"),
          num(row, "effective_discount_bps"));
    }

    Map<String, Object> report(boolean duplicate, boolean charged) {
      return Map.of(
          "deduplicated", duplicate,
          "charged", charged,
          "official_cost_micros", official,
          "cost_micros", cost,
          "saved_micros", saved,
          "effective_discount_bps", discount);
    }
  }

  // 乘积可能超过 long，先用大整数完成乘加。每一段只在除法时四舍五入一次。
  private static BigInteger product(long a, long b) {
    return BigInteger.valueOf(a).multiply(BigInteger.valueOf(b));
  }

  private static long rounded(BigInteger value, long divisor) {
    return value.add(BigInteger.valueOf(divisor / 2)).divide(BigInteger.valueOf(divisor))
        .longValueExact();
  }

  private static long discounted(long amount, long bps) {
    return rounded(product(amount, bps), FULL);
  }

  private static long amount(long prompt, long completion, long input, long output) {
    return rounded(product(prompt, input).add(product(completion, output)), 1_000_000);
  }

  static Charge calculate(Map<String, Object> price, long userBps, long prompt, long completion) {
    if (price == null) return new Charge(0, 0, 0, userBps);
    long input = num(price, "input_price_micros"), output = num(price, "output_price_micros");
    long officialIn = num(price, "official_input_micros");
    long officialOut = num(price, "official_output_micros");
    long official = amount(prompt, completion,
        officialIn > 0 ? officialIn : input, officialOut > 0 ? officialOut : output);
    // 整笔先按折前基价计费，再乘一次合并折扣。不能拿页面上已舍入的折后单价结算。
    long base = amount(prompt, completion, input, output);
    long discount = discounted(num(price, "discount_bps"), userBps);
    long cost = discounted(base, discount);
    return new Charge(official, cost, Math.max(0, official - cost), discount);
  }

  Charge quote(long owner, String model, long prompt, long completion) {
    // 在途请求仍要结算，不能因事后禁用账号而拒绝记账。模型名和引擎选路一样区分大小写。
    long userBps = d.db.queryForObject("select discount_bps from users where id=?", Long.class, owner);
    var price = d.one("select * from model_prices where model=cast(? as binary) and enabled=1", model);
    return calculate(price, userBps, prompt, completion);
  }

  // 同一模型可能有多条渠道，只要一条启用就在线，不能把价目复制成多行。
  private static final String WITH_ONLINE =
      "select p.*, exists(select 1 from channels c where c.enabled=1"
          + " and c.model=cast(p.model as binary)) as online from model_prices p";
  private static final String ORDER = " order by online desc,p.is_mock desc,p.id asc";

  private Map<String, Object> view(Map<String, Object> row) {
    var out = new LinkedHashMap<>(row);
    for (String name : List.of("enabled", "is_mock", "online"))
      out.put(name, enabled(row.get(name)));
    return out;
  }

  private Map<String, Object> offer(Map<String, Object> row, long userBps) {
    var out = view(row);
    long discount = discounted(num(row, "discount_bps"), userBps);
    out.put("effective_discount_bps", discount);
    out.put("effective_input_micros", discounted(num(row, "input_price_micros"), discount));
    out.put("effective_output_micros", discounted(num(row, "output_price_micros"), discount));
    return out;
  }

  private Map<String, Object> visitor(HttpServletRequest request) {
    if (request.getHeader("Authorization") == null) return null;
    try {
      return access.account(request);
    } catch (Fault e) {
      // 只把失效会话当成游客，基础设施故障必须让调用方知道。
      if (e.status == 401 && "INVALID_SESSION".equals(e.getMessage())) return null;
      throw e;
    }
  }

  @GetMapping("/api/pricing")
  Map<String, Object> catalog(HttpServletRequest request) {
    var user = visitor(request);
    long userBps = user == null ? FULL : num(user, "discount_bps");
    var items = d.db.queryForList(WITH_ONLINE + " where p.enabled=1" + ORDER)
        .stream().map(row -> offer(row, userBps)).toList();
    return Map.of(
        "authenticated", user != null,
        "user_tier", user == null ? "STANDARD" : user.get("tier"),
        "user_discount_bps", userBps,
        "items", items);
  }

  @GetMapping("/api/admin/pricing")
  List<Map<String, Object>> list(HttpServletRequest request) {
    access.admin(request);
    return d.db.queryForList(WITH_ONLINE + ORDER).stream().map(this::view).toList();
  }

  @PostMapping("/api/admin/pricing")
  Map<String, Object> create(HttpServletRequest request, @RequestBody JsonNode body) {
    access.admin(request);
    return save(null, body);
  }

  @PatchMapping("/api/admin/pricing/{id}")
  Map<String, Object> patch(HttpServletRequest request, @PathVariable long id,
      @RequestBody JsonNode body) {
    access.admin(request);
    return save(id, body);
  }

  @DeleteMapping("/api/admin/pricing/{id}")
  Map<String, Boolean> delete(HttpServletRequest request, @PathVariable long id) {
    access.admin(request);
    return channels.publish(status -> {
      if (d.db.update("delete from model_prices where id=?", id) == 0)
        throw new Fault(404, "PRICE_NOT_FOUND");
      return Map.of("deleted", true);
    });
  }

  private static long price(JsonNode body, Map<String, Object> old, String name) {
    return number(body, name, old.isEmpty() ? 0 : num(old, name), 0, MAX_PRICE);
  }

  // 只有标签和说明允许用空字符串清空，省略仍然保留原值。
  private static String optionalText(JsonNode body, Map<String, Object> old, String name, int max) {
    if (!body.has(name)) return (String) old.getOrDefault(name, "");
    var value = body.get(name);
    if (!value.isTextual() || value.asText().length() > max)
      throw new Fault(400, "INVALID_" + name.toUpperCase(Locale.ROOT));
    return value.asText();
  }

  private Map<String, Object> save(Long id, JsonNode body) {
    if (!body.isObject()) throw new Fault(400, "INVALID_PRICE");
    try {
      // 价格会改变渠道的收费状态，发布时必须和渠道快照互斥。
      return channels.publish(status -> {
        // 局部更新先锁行再补齐未传字段，避免两个管理员改不同字段时互相覆盖。
        var old = id == null ? Map.<String, Object>of()
            : d.one("select * from model_prices where id=? for update", id);
        if (old == null) throw new Fault(404, "PRICE_NOT_FOUND");
        String model = field(body, "model", (String) old.get("model"), 100);
        String display = field(body, "display_name", (String) old.get("display_name"), 80);
        require(model, display);
        String provider = field(body, "provider_tag", (String) old.getOrDefault("provider_tag", "Custom"), 32);
        String capability = field(body, "capability", (String) old.getOrDefault("capability", "chat"), 32);
        if (!Set.of("chat", "embedding", "rerank").contains(capability))
          throw new Fault(400, "INVALID_CAPABILITY");
        var args = new ArrayList<Object>(List.of(
            model, display, provider, capability,
            price(body, old, "input_price_micros"), price(body, old, "output_price_micros"),
            price(body, old, "official_input_micros"), price(body, old, "official_output_micros"),
            number(body, "discount_bps", id == null ? FULL : num(old, "discount_bps"), 0, FULL),
            optionalText(body, old, "promo_badge", 48),
            flag(body, "is_mock", enabled(old.get("is_mock"))),
            optionalText(body, old, "description", 240),
            flag(body, id == null ? null : old)));
        long saved;
        if (id == null) {
          saved = d.insert(
              "insert into model_prices(model,display_name,provider_tag,capability,"
                  + "input_price_micros,output_price_micros,official_input_micros,official_output_micros,"
                  + "discount_bps,promo_badge,is_mock,description,enabled) values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
              args.toArray());
        } else {
          args.add(id);
          d.db.update(
              "update model_prices set model=?,display_name=?,provider_tag=?,capability=?,"
                  + "input_price_micros=?,output_price_micros=?,official_input_micros=?,official_output_micros=?,"
                  + "discount_bps=?,promo_badge=?,is_mock=?,description=?,enabled=? where id=?",
              args.toArray());
          saved = id;
        }
        return view(d.one(WITH_ONLINE + " where p.id=?", saved));
      });
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "MODEL_PRICE_EXISTS");
    }
  }
}
