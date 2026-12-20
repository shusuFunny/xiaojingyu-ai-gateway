// 管理员在后台查看和创建账号时，请求会到这个控制器。
// 从 list 和 create 可以看到权限在哪里核对、哪些账号字段能返回给浏览器。
package local.aigw;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/admin/users")
class Users {
  // 列表和创建结果都只选这五列，密码哈希留在库内。
  private static final String PUBLIC_COLUMNS = "id, username, role, enabled, created_at";
  private final Data data;
  private final Access access;
  private final BCryptPasswordEncoder passwords;

  Users(Data data, Access access, BCryptPasswordEncoder passwords) {
    this.data = data;
    this.access = access;
    this.passwords = passwords;
  }

  @GetMapping
  List<Map<String, Object>> list(HttpServletRequest request) {
    access.admin(request);
    return data.db.queryForList("select " + PUBLIC_COLUMNS + " from users order by id desc");
  }

  // 先核实管理员身份，再验证角色和密码；长度下限按字符码点、BCrypt 上限按 UTF-8 字节计算。
  @PostMapping
  Map<String, Object> create(HttpServletRequest request, @RequestBody JsonNode body) {
    access.admin(request);
    String username = Data.field(body, "username", null, 64);
    String password = Data.field(body, "password", null, 128);
    String role = Data.field(body, "role", null, 16);
    Data.require(username, password, role);
    if (!role.equals("USER") && !role.equals("ADMIN")) throw new Fault(400, "INVALID_ROLE");
    if (password.codePointCount(0, password.length()) < 8
        || password.getBytes(StandardCharsets.UTF_8).length > 72)
      throw new Fault(400, "INVALID_PASSWORD");
    boolean enabled = Data.flag(body, null);
    long id;
    try {
      id =
          data.insert(
              "insert into users(username,password_hash,role,enabled) values(?,?,?,?)",
              username,
              passwords.encode(password),
              role,
              enabled);
    // 数据库唯一索引裁决并发重名，请求方可用 409 和错误码提示更换用户名。
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "USERNAME_EXISTS");
    }
    return data.one("select " + PUBLIC_COLUMNS + " from users where id=?", id);
  }
}
