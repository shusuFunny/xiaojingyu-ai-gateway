// 这是 Java 控制面的启动入口，Spring 在这里装配密码校验器和本地初始账号。
// 先读 bootstrap 看何时建账号，再读 ensureDemo 看重启时怎样保留已有凭据。
package local.aigw;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.sql.init.dependency.DependsOnDatabaseInitialization;
import org.springframework.context.annotation.Bean;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

@SpringBootApplication
public class Gateway {
  public static void main(String[] args) {
    SpringApplication.run(Gateway.class, args);
  }

  // 创建账号和验证登录共用 BCrypt；库里保存的是可用来比对密码的哈希。
  @Bean
  BCryptPasswordEncoder passwords() {
    return new BCryptPasswordEncoder();
  }

  // 等数据库初始化和迁移完成再补账号，首次启动时 users 表才可用。
  @Bean
  @DependsOnDatabaseInitialization
  InitializingBean bootstrap(JdbcTemplate db, BCryptPasswordEncoder encoder) {
    return () -> {
      String name = System.getenv("GW_ADMIN_NAME"), password = System.getenv("GW_ADMIN_PASSWORD");
      if (name != null
          && password != null
          && db.queryForObject("select count(*) from users where username=?", Integer.class, name)
              == 0) {
        db.update(
            "insert into users(username,password_hash,role) values(?,?,'ADMIN')",
            name,
            encoder.encode(password));
      }
      String demo = System.getenv("GW_DEMO_NAME"), secret = System.getenv("GW_DEMO_PASSWORD");
      if (demo != null && secret != null) ensureDemo(db, encoder, demo, secret);
    };
  }

  // 同名 demo 只有在角色、启用状态和密码都符合约定时才能沿用；冲突会使启动报错。
  static void ensureDemo(
      JdbcTemplate db, BCryptPasswordEncoder encoder, String name, String password) {
    String lookup = "select role,enabled,password_hash from users where username=?";
    var rows = db.queryForList(lookup, name);
    if (rows.isEmpty()) {
      try {
        db.update(
            "insert into users(username,password_hash,role) values(?,?,'USER')",
            name,
            encoder.encode(password));
        return;
      // 并发创建遇到重名时重读已提交记录，再执行同一组校验。
      } catch (DuplicateKeyException concurrentInsert) {
        rows = db.queryForList(lookup, name);
      }
    }
    if (rows.size() == 1) {
      var account = rows.get(0);
      if ("USER".equals(account.get("role"))
          && Data.enabled(account.get("enabled"))
          && encoder.matches(password, (String) account.get("password_hash"))) return;
    }
    throw new IllegalStateException(
        "Local demo account conflicts with saved credentials, role or enabled state. Existing"
            + " account preserved.");
  }
}
