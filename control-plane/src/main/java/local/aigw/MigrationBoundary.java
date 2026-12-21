// Java 控制面与 Python 引擎共用数据库，各自维护自己的迁移历史。
// Spring 启动时调用 migrateControlTables，先核对引擎表和版本再让 Flyway 接手。
package local.aigw;

import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.flywaydb.core.Flyway;
import org.springframework.boot.autoconfigure.flyway.FlywayMigrationStrategy;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
class MigrationBoundary {
  private static final Set<String> ENGINE_V1 =
      Set.of("alembic_version", "request_logs", "cost_daily_summary");
  private static final Set<String> ENGINE_V2 =
      Set.of("alembic_version", "request_logs", "cost_daily_summary", "kb_chunks");
  private static final Set<String> ENGINE_V3 =
      Set.of("alembic_version", "request_logs", "cost_daily_summary", "kb_chunks",
          "agent_threads", "agent_runs", "agent_checkpoints", "agent_checkpoint_writes");

  // 计费迁移只加列，和上一版共用表集。仍要求只有一个对应的 Alembic 版本。
  static boolean acceptsEngine(Set<String> tables, List<String> versions) {
    if (versions.size() != 1) return false;
    return switch (versions.get(0)) {
      case "0001_engine" -> tables.equals(ENGINE_V1);
      case "0002_rag" -> tables.equals(ENGINE_V2);
      case "0003_agent", "0004_billing_cost" -> tables.equals(ENGINE_V3);
      default -> false;
    };
  }

  @Bean
  FlywayMigrationStrategy migrateControlTables() {
    return flyway -> {
      var db = new JdbcTemplate(flyway.getConfiguration().getDataSource());
      String schema = db.queryForObject("select database()", String.class);
      if (schema == null || !schema.matches("ai_gateway_platform(?:_test(?:_[0-9a-f]{12})?)?")) {
        throw new IllegalStateException("Unexpected gateway schema");
      }
      // 空库可照常迁移，已有 Flyway 历史则由 Flyway 自己判断进度。
      var tables =
          new HashSet<>(
              db.queryForList(
                  "select table_name from information_schema.tables where table_schema=?",
                  String.class,
                  schema));
      // 若只有引擎先建表，必须认出完整表集和 Alembic 版本才承认这段历史；其他表组合会中止启动。
      if (!tables.contains("flyway_schema_history") && !tables.isEmpty()) {
        if (!tables.contains("alembic_version")
            || !acceptsEngine(tables,
                db.queryForList("select version_num from alembic_version", String.class))) {
          throw new IllegalStateException("Refusing to baseline an unrecognized schema");
        }
        // 从版本零建立控制面历史，才能继续执行建控制面表的第一版迁移。
        Flyway.configure()
            .configuration(flyway.getConfiguration())
            .baselineVersion("0")
            .load()
            .baseline();
      }
      flyway.migrate();
    };
  }
}
