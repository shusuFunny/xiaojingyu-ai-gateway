// 登录接口和渠道接口共用这里的签名、加解密与随机密钥生成方法。
// 渠道密钥要交还给上游，因此用 encrypt 保存；浏览器会话则由 session 签发、user 验证。
package local.aigw;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.time.Instant;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
class Secrets {
  private final byte[] aes, jwt, internal;
  private final ObjectMapper json;
  private final SecureRandom random = new SecureRandom();
  private static final Base64.Encoder URL = Base64.getUrlEncoder().withoutPadding();

  Secrets(
      ObjectMapper json,
      @Value("${GW_AES_KEY}") String encryption,
      @Value("${GW_JWT_KEY}") String signing,
      @Value("${GW_INTERNAL_TOKEN}") String token) {
    this.json = json;
    aes = Base64.getDecoder().decode(encryption);
    jwt = Base64.getDecoder().decode(signing);
    internal = bytes(token);
    if (aes.length != 32 || jwt.length < 32 || internal.length < 32)
      throw new IllegalArgumentException("Invalid gateway secret length");
  }

  private static byte[] bytes(String s) {
    return s.getBytes(StandardCharsets.UTF_8);
  }

  // 为用户新签发的 Key 使用随机字节，固定前缀方便引擎识别凭据类型。
  String token() {
    byte[] b = new byte[32];
    random.nextBytes(b);
    return String.join("-", "sk", "aigw", URL.encodeToString(b));
  }

  // AES-256-GCM 每次加密都生成新的 12 字节随机数，避免同一密钥重复使用相同的 nonce。
  String encrypt(String value) {
    if (value == null || value.isEmpty()) return null;
    try {
      byte[] iv = new byte[12];
      random.nextBytes(iv);
      var c = Cipher.getInstance("AES/GCM/NoPadding");
      c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(aes, "AES"), new GCMParameterSpec(128, iv));
      return URL.encodeToString(iv) + "." + URL.encodeToString(c.doFinal(bytes(value)));
    } catch (GeneralSecurityException ex) {
      throw new IllegalStateException("Encryption unavailable", ex);
    }
  }

  // 按密文中附带的随机数解密，并验证认证标签；数据损坏时停止使用该渠道密钥。
  String decrypt(String value) {
    if (value == null) return null;
    try {
      var parts = value.split("\\.");
      var c = Cipher.getInstance("AES/GCM/NoPadding");
      c.init(
          Cipher.DECRYPT_MODE,
          new SecretKeySpec(aes, "AES"),
          new GCMParameterSpec(128, Base64.getUrlDecoder().decode(parts[0])));
      return new String(c.doFinal(Base64.getUrlDecoder().decode(parts[1])), StandardCharsets.UTF_8);
    } catch (Exception ex) {
      throw new Fault(503, "CHANNEL_SECRET_UNAVAILABLE");
    }
  }

  // 哈希用作等值查询标识，例如查找用户提交的 API Key。
  static String hash(String value) {
    try {
      return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes(value)));
    } catch (GeneralSecurityException ex) {
      throw new IllegalStateException(ex);
    }
  }

  // 用单独的会话密钥对 JWT 头部和载荷计算 HMAC-SHA256，接收方可核实内容是否被改过。
  private byte[] sign(String data) throws GeneralSecurityException {
    var mac = Mac.getInstance("HmacSHA256");
    mac.init(new SecretKeySpec(jwt, "HmacSHA256"));
    return mac.doFinal(bytes(data));
  }

  // 登录成功后发放一小时有效的凭证，用户编号写在 sub 中。
  String session(long id, String name, String role) {
    try {
      String data =
          URL.encodeToString(bytes("{\"alg\":\"HS256\",\"typ\":\"JWT\"}"))
              + "."
              + URL.encodeToString(
                  json.writeValueAsBytes(
                      Map.of(
                          "sub",
                          Long.toString(id),
                          "username",
                          name,
                          "role",
                          role,
                          "exp",
                          Instant.now().getEpochSecond() + 3600)));
      return data + "." + URL.encodeToString(sign(data));
    } catch (Exception e) {
      throw new IllegalStateException(e);
    }
  }

  // 先验证签名、算法和到期时间，再取出用户编号，供调用方查询账号现状。
  long user(String bearer) {
    try {
      if (bearer == null || !bearer.startsWith("Bearer ")) throw new IllegalArgumentException();
      String[] p = bearer.substring(7).split("\\.", -1);
      if (p.length != 3
          || !MessageDigest.isEqual(sign(p[0] + "." + p[1]), Base64.getUrlDecoder().decode(p[2])))
        throw new IllegalArgumentException();
      if (!json.readTree(Base64.getUrlDecoder().decode(p[0])).path("alg").asText().equals("HS256"))
        throw new IllegalArgumentException();
      var claims = json.readTree(Base64.getUrlDecoder().decode(p[1]));
      if (claims.path("exp").asLong() <= Instant.now().getEpochSecond())
        throw new IllegalArgumentException();
      return Long.parseLong(claims.path("sub").asText());
    } catch (Exception e) {
      throw new Fault(401, "INVALID_SESSION");
    }
  }

  // 服务之间使用单独的令牌，比较通过后才允许处理内部请求。
  void internal(String header) {
    if (header == null || !MessageDigest.isEqual(internal, bytes(header)))
      throw new Fault(401, "INVALID_INTERNAL_TOKEN");
  }
}
