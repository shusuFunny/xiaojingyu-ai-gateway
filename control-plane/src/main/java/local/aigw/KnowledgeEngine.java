// 此客户端把知识库控制面连到引擎，负责查询当前向量配置、触发建索引与清理。
// 触发重试沿用同一文档和版本，服务间请求不转发用户凭证。
package local.aigw;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
class KnowledgeEngine {
  private final Data data;
  private final String url;
  private final String token;
  private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();

  record Profile(String name, int dim) {}

  KnowledgeEngine(Data data, @Value("${GW_ENGINE_URL:http://127.0.0.1:8000}") String url,
      @Value("${GW_INTERNAL_TOKEN}") String token) {
    this.data = data;
    this.url = url;
    this.token = token;
  }

  private JsonNode call(String path, Object body, int timeout, String error) {
    var request = HttpRequest.newBuilder(URI.create(url + "/internal/rag" + path))
        .timeout(Duration.ofSeconds(timeout)).header("X-Internal-Token", token);
    if (body == null) request.GET();
    else request.header("Content-Type", "application/json")
        .POST(HttpRequest.BodyPublishers.ofString(data.encode(body)));
    try {
      var response = http.send(request.build(), HttpResponse.BodyHandlers.ofString());
      if (response.statusCode() >= 200 && response.statusCode() < 300)
        return data.decode(response.body());
      if (response.statusCode() == 409 && !error.equals("RAG_PURGE_FAILED"))
        throw new Fault(409, data.decode(response.body()).path("error").path("code").asText(error));
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    } catch (IOException ignored) {
    }
    throw new Fault(502, error);
  }

  Profile profile() {
    var value = call("/embedding/active", null, 12, "EMBEDDING_BACKEND_UNAVAILABLE");
    return new Profile(value.path("embedding_profile").asText(), value.path("embedding_dim").asInt());
  }

  boolean index(long document, long version) {
    var body = Map.of("document_id", document, "index_version", version);
    for (int attempt = 0; attempt < 2; attempt++) {
      try {
        call("/index", body, 3, "INDEX_TRIGGER_FAILED");
        return true;
      } catch (Fault e) {
        if (Thread.currentThread().isInterrupted()) break;
      }
    }
    return false;
  }

  void purge(String target, Object payload) {
    call(target + "/purge", payload, 75, "RAG_PURGE_FAILED");
  }
}
