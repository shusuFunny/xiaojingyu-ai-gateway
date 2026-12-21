// 这些边界用例不启动服务，直接核对计费公式、公开接口的异常处理和迁移判断。
// 金额预期用手算得出，避免测试和业务代码共用一套舍入算法。
package local.aigw;

import static org.junit.jupiter.api.Assertions.*;

import jakarta.servlet.http.HttpServletRequest;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

class PricingTest {
  private Map<String, Object> rates(long input, long output, long officialIn, long officialOut,
      long bps) {
    return Map.of("input_price_micros", input, "output_price_micros", output,
        "official_input_micros", officialIn, "official_output_micros", officialOut,
        "discount_bps", bps);
  }

  @Test
  void roundsCombinedTokensThenCombinedDiscountThenCost() {
    // 两段各四分之一微元，合并为半微元先入到 1，再打五折仍入到 1。
    var half = rates(250_000, 250_000, 0, 0, 5000);
    assertEquals(new Pricing.Charge(1, 1, 0, 5000), Pricing.calculate(half, 10000, 1, 1));
    assertEquals(new Pricing.Charge(0, 0, 0, 5000), Pricing.calculate(half, 10000, 1, 0));
    // 3333 × 0.5 的半个基点也应进位。
    var stacked = rates(10_000, 0, 20_000, 0, 3333);
    assertEquals(new Pricing.Charge(20_000, 1667, 18_333, 1667),
        Pricing.calculate(stacked, 5000, 1_000_000, 0));
  }

  @Test
  void fallbackIsPerDirectionAndSavingsCannotBeNegative() {
    var price = rates(4_000_000, 12_000_000, 1_000_000, 0, 10000);
    assertEquals(new Pricing.Charge(13, 16, 0, 10000), Pricing.calculate(price, 10000, 1, 1));
    var other = rates(4_000_000, 12_000_000, 0, 15_000_000, 5000);
    assertEquals(new Pricing.Charge(23, 8, 15, 4000), Pricing.calculate(other, 8000, 2, 1));
    assertEquals(new Pricing.Charge(0, 0, 0, 8000), Pricing.calculate(null, 8000, 2, 1));
  }

  @Test
  void intermediateProductCanExceedLong() {
    var max = rates(10_000_000_000L, 0, 0, 0, 5000);
    assertEquals(new Pricing.Charge(21_474_836_470_000L, 10_737_418_235_000L, 10_737_418_235_000L, 5000),
        Pricing.calculate(max, 10000, Integer.MAX_VALUE, 0));
  }

  @Test
  void onlyInvalidSessionCanBecomeGuest() {
    var request = new MockHttpServletRequest();
    request.addHeader("Authorization", "Bearer session");
    for (var failure : List.of(new Fault(503, "REDIS_UNAVAILABLE"), new Fault(401, "OTHER"),
        new Fault(500, "INVALID_SESSION"), new IllegalStateException("database unavailable"))) {
      var access = new Access(null, null, null, null, "") {
        @Override
        Map<String, Object> account(HttpServletRequest ignored) {
          throw failure;
        }
      };
      var pricing = new Pricing(null, access, null);
      assertSame(failure, assertThrows(RuntimeException.class, () -> pricing.catalog(request)));
    }
  }

  @Test
  void billingAndAgentVersionsRequireTheSameCompleteTableSet() {
    var tables = new HashSet<>(Set.of("alembic_version", "request_logs", "cost_daily_summary",
        "kb_chunks", "agent_threads", "agent_runs", "agent_checkpoints", "agent_checkpoint_writes"));
    var billing = List.of("0004_billing_cost");
    assertTrue(MigrationBoundary.acceptsEngine(tables, List.of("0003_agent")));
    assertTrue(MigrationBoundary.acceptsEngine(tables, billing));
    assertFalse(MigrationBoundary.acceptsEngine(tables, List.of()));
    assertFalse(MigrationBoundary.acceptsEngine(tables, List.of("0002_rag")));
    assertFalse(MigrationBoundary.acceptsEngine(tables, List.of("0003_agent", "0004_billing_cost")));
    tables.add("other");
    assertFalse(MigrationBoundary.acceptsEngine(tables, billing));
    tables.remove("other");
    tables.remove("agent_checkpoint_writes");
    assertFalse(MigrationBoundary.acceptsEngine(tables, billing));
  }
}
