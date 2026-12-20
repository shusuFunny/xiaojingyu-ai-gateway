// 此控制器向引擎提供原文件、授权快照和版本回调。
// 引擎只持服务令牌，文档何时可见及当前账号权限都由此处查库裁决。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

@RestController
@RequestMapping("/internal/kb")
class KnowledgeInternal implements ApplicationRunner {
  private final Knowledge kb;

  KnowledgeInternal(Knowledge kb) {
    this.kb = kb;
  }

  @GetMapping("/documents/{id}/content")
  ResponseEntity<StreamingResponseBody> content(HttpServletRequest req, @PathVariable long id) {
    kb.access.internal(req);
    var document = kb.document(id, false);
    if ("DELETING".equals(document.get("status"))) throw new Fault(409, "DOCUMENT_DELETING");
    var path = kb.filePath((String) document.get("storage_path"));
    if (!Files.isRegularFile(path)) throw new Fault(404, "DOCUMENT_FILE_NOT_FOUND");
    return ResponseEntity.ok()
        .contentType(MediaType.parseMediaType((String) document.get("mime_type")))
        .contentLength(num(document, "file_size"))
        .header("X-Document-Filename", URLEncoder.encode((String) document.get("filename"), StandardCharsets.UTF_8))
        .header("X-Document-Sha256", (String) document.get("sha256"))
        .body(out -> Files.copy(path, out));
  }

  @PostMapping("/documents/{id}/status")
  Object status(HttpServletRequest req, @PathVariable long id, @RequestBody JsonNode body) {
    kb.access.internal(req);
    long version = number(body, "index_version", 0, 1, Integer.MAX_VALUE);
    String request = field(body, "status", null, 16);
    require(request);
    if (version == 0 || !Set.of("INDEXING", "FAILED", "READY").contains(request))
      throw new Fault(400, "INVALID_INDEX_STATUS");

    return kb.tx.execute(transaction -> {
      var lookup = kb.data.one("select collection_id from kb_documents where id=?", id);
      var rejected = Map.of("applied", false, "cleanup_required", true);
      if (lookup == null) return rejected;
      long collection = num(lookup, "collection_id");
      // 与上传、重建、删除统一按「先库后文档」拿锁，避免互相等待。
      var library = kb.data.one("select * from kb_collections where id=? for update", collection);
      var doc = kb.data.one("select * from kb_documents where id=? for update", id);
      if (library == null || doc == null || enabled(library.get("deleting"))
          || "DELETING".equals(doc.get("status")))
        return rejected;

      // READY 的响应可能丢失且下一版本已排队。只要这版仍生效，就不能让引擎清除它。
      if ("READY".equals(request) && num(doc, "active_index_version") == version)
        return Map.of("applied", true);
      if (num(doc, "latest_index_version") != version) return rejected;

      String current = (String) doc.get("status");
      if ("INDEXING".equals(request)) {
        if (!"PENDING".equals(current)) return Map.of("applied", false, "cleanup_required", false);
        kb.data.db.update("update kb_documents set status='INDEXING' where id=?", id);
        var claim = Knowledge.publicDocument(doc);
        claim.put("applied", true);
        for (var key : List.of("chunk_size", "chunk_overlap", "embedding_profile", "embedding_dim"))
          claim.put(key, library.get(key));
        return claim;
      }
      if (!"INDEXING".equals(current)) return rejected;
      if ("FAILED".equals(request)) {
        kb.data.db.update("""
            update kb_documents set status=if(active_index_version>0,'READY','FAILED'),
              error_code=?, error_message=? where id=?
            """, field(body, "error_code", "INDEX_FAILED", 64), field(body, "error_message", null, 500), id);
        return Map.of("applied", true);
      }
      String profile = field(body, "embedding_profile", null, 128);
      long dim = number(body, "embedding_dim", 0, 1, Integer.MAX_VALUE);
      long count = number(body, "chunk_count", 0, 1, Integer.MAX_VALUE);
      if (count == 0 || !Objects.equals(profile, library.get("embedding_profile"))
          || dim != num(library, "embedding_dim")) return rejected;
      kb.data.db.update("""
          update kb_documents set active_index_version=?,status='READY',chunk_count=?,embedding_profile=?,
            embedding_dim=?,error_code=null,error_message=null where id=?
          """, version, count, profile, dim, id);
      return Map.of("applied", true);
    });
  }

  @PostMapping("/authorize")
  Object authorize(HttpServletRequest req, @RequestBody JsonNode body) {
    kb.access.internal(req);
    String type = field(body, "auth_type", null, 16);
    require(type);
    var requested = body.path("collection_ids");
    if (!requested.isMissingNode() && !requested.isArray()) throw new Fault(400, "INVALID_COLLECTION_IDS");
    var ids = new LinkedHashSet<Long>();
    for (var item : requested) {
      if (!item.isIntegralNumber() || !item.canConvertToLong() || item.asLong() <= 0)
        throw new Fault(400, "INVALID_COLLECTION_IDS");
      ids.add(item.asLong());
    }
    return kb.tx.execute(transaction -> {
      long userId;
      if ("api_key".equals(type)) {
        // 废止和停用必须即时生效，这里绕过普通网关的短期 Redis Key 缓存。
        String hash = field(body, "key_hash", null, 64);
        var key = kb.data.one("select user_id from api_keys where key_hash=? and enabled=1 and revoked_at is null", hash);
        if (key == null) throw new Fault(401, "INVALID_API_KEY");
        userId = num(key, "user_id");
      } else if ("jwt".equals(type)) {
        userId = number(body, "user_id", 0, 1, Long.MAX_VALUE);
      } else {
        throw new Fault(400, "INVALID_AUTH_TYPE");
      }
      var user = new LinkedHashMap<>(kb.data.account(userId));
      if ("api_key".equals(type)) user.put("role", "USER");

      List<Map<String, Object>> libraries;
      if (ids.isEmpty()) {
        libraries = kb.data.db.queryForList("""
            select * from kb_collections where not deleting and (visibility='PUBLIC' or owner_user_id=?)
            order by id
            """, userId);
      } else {
        libraries = ids.stream().map(id -> kb.collection(id, false)).toList();
        for (var library : libraries) kb.permit(user, library, false);
      }

      var active = new ArrayList<Map<String, Object>>();
      var available = new ArrayList<Map<String, Object>>();
      for (var library : libraries) {
        if (enabled(library.get("deleting"))) continue;
        var view = new LinkedHashMap<>(library);
        view.keySet().retainAll(Set.of("id", "name", "visibility", "embedding_profile", "embedding_dim"));
        available.add(view);
        active.addAll(kb.data.db.queryForList("""
            select id,collection_id,filename,active_index_version,active_index_version as index_version,
              embedding_profile,embedding_dim
            from kb_documents where collection_id=? and active_index_version>0 and status<>'DELETING'
            """, num(library, "id")));
      }
      return Map.of("collections", available, "ready_documents", active, "user_id", userId);
    });
  }

  @PostMapping("/recover")
  Object recoverEngine(HttpServletRequest req) {
    kb.access.internal(req);
    return Map.of("recovered", recover());
  }

  // 两端任一进程重启都使上次待办状态收敛，已生效版本仍供检索。
  private int recover() {
    return kb.data.db.update("""
        update kb_documents set status=if(active_index_version>0,'READY','FAILED'),
          error_code=if(active_index_version>0,'REINDEX_INTERRUPTED','INTERRUPTED_ON_RESTART')
        where status in ('PENDING','INDEXING')
        """);
  }

  @Override
  public void run(ApplicationArguments args) {
    recover();
  }
}
