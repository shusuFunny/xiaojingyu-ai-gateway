// 这里管理知识库、原始文件和文档的建索引版本，所有用户接口都先查控制面权限。
// 写入时锁定库行以协调上传、重建和删库，索引和清理通过内部 HTTP 交给引擎。
package local.aigw;

import static local.aigw.Data.*;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.servlet.http.HttpServletRequest;
import java.io.*;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

@RestController
@RequestMapping("/api/kb")
class Knowledge {
  private static final long MAX_FILE = 10L * 1024 * 1024;
  final Data data;
  final Access access;
  final TransactionTemplate tx;
  final KnowledgeEngine engine;
  private final Path storage;

  Knowledge(Data data, Access access, TransactionTemplate tx, KnowledgeEngine engine,
      @Value("${GW_KB_STORAGE_DIR:kb_files}") String storage) {
    this.data = data;
    this.access = access;
    this.tx = tx;
    this.engine = engine;
    this.storage = Path.of(storage).toAbsolutePath().normalize();
  }

  Map<String, Object> collection(long id, boolean lock) {
    var row = data.one("select * from kb_collections where id=?" + (lock ? " for update" : ""), id);
    if (row == null) throw new Fault(404, "COLLECTION_NOT_FOUND");
    return row;
  }

  Map<String, Object> document(long id, boolean lock) {
    var row = data.one("select * from kb_documents where id=?" + (lock ? " for update" : ""), id);
    if (row == null) throw new Fault(404, "DOCUMENT_NOT_FOUND");
    return row;
  }

  boolean admin(Map<String, Object> user) {
    return "ADMIN".equals(user.get("role"));
  }

  void permit(Map<String, Object> user, Map<String, Object> library, boolean write) {
    boolean publicLibrary = "PUBLIC".equals(library.get("visibility"));
    if (!admin(user) && (publicLibrary ? write : num(user, "id") != num(library, "owner_user_id")))
      throw new Fault(403, "FORBIDDEN");
  }

  private void writable(Map<String, Object> library) {
    if (enabled(library.get("deleting"))) throw new Fault(409, "COLLECTION_DELETING");
  }

  static List<Map<String, Object>> publicDocuments(List<Map<String, Object>> rows) {
    return rows.stream().map(Knowledge::publicDocument).toList();
  }

  static Map<String, Object> publicDocument(Map<String, Object> row) {
    var view = new LinkedHashMap<>(row);
    view.remove("storage_path");
    return view;
  }

  Path filePath(String relative) {
    Path path = storage.resolve(relative).normalize();
    if (!path.startsWith(storage) || path.equals(storage))
      throw new Fault(500, "INVALID_STORAGE_PATH");
    return path;
  }

  @GetMapping("/collections")
  Object list(HttpServletRequest req, @RequestParam(defaultValue = "accessible") String scope) {
    var user = access.account(req);
    if (!Set.of("mine", "accessible", "all").contains(scope)) throw new Fault(400, "INVALID_SCOPE");
    String where;
    Object[] args;
    if ("all".equals(scope) && admin(user)) {
      where = "1=1";
      args = new Object[0];
    } else {
      where = "c.owner_user_id=?" + ("mine".equals(scope) ? "" : " OR c.visibility='PUBLIC'");
      args = new Object[]{num(user, "id")};
    }
    var rows = data.db.queryForList("""
        select c.*,
           (select count(*) from kb_documents d where d.collection_id=c.id) as doc_count,
           (select count(*) from kb_documents d where d.collection_id=c.id and d.active_index_version>0)
             as ready_count,
           (select coalesce(sum(d.chunk_count),0) from kb_documents d
              where d.collection_id=c.id and d.active_index_version>0) as total_chunks
          from kb_collections c where (%s) order by c.id desc
        """.formatted(where), args);
    String profile = null;
    if (rows.stream().anyMatch(row -> row.get("embedding_profile") != null)) {
      try {
        profile = engine.profile().name();
      } catch (Fault ignored) {
        // 引擎未就绪时仍可管理归档文件与查看文档状态。
      }
    }
    for (var row : rows) {
      row.remove("scope_owner_id");
      row.put("reindex_recommended", profile != null && row.get("embedding_profile") != null
          && !profile.equals(row.get("embedding_profile")));
    }
    return rows;
  }

  @PostMapping("/collections")
  Object create(HttpServletRequest req, @RequestBody JsonNode body) {
    var user = access.account(req);
    String name = field(body, "name", null, 64);
    String visibility = field(body, "visibility", null, 16);
    require(name, visibility);
    if (!Set.of("PUBLIC", "PRIVATE").contains(visibility)) throw new Fault(400, "INVALID_VISIBILITY");
    if ("PUBLIC".equals(visibility) && !admin(user)) throw new Fault(403, "FORBIDDEN");
    int size = size(body, 500);
    int overlap = overlap(body, 80, size);
    try {
      return collection(data.insert("""
          insert into kb_collections(name, description, visibility, owner_user_id, chunk_size, chunk_overlap)
          values (?,?,?,?,?,?)
          """, name.strip(), description(body, ""), visibility, num(user, "id"), size, overlap), false);
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "COLLECTION_NAME_EXISTS");
    }
  }

  @PatchMapping("/collections/{id}")
  Object edit(HttpServletRequest req, @PathVariable long id, @RequestBody JsonNode body) {
    var user = access.account(req);
    try {
      return tx.execute(status -> {
        var old = collection(id, true);
        permit(user, old, true);
        writable(old);
        int size = size(body, num(old, "chunk_size"));
        int overlap = overlap(body, num(old, "chunk_overlap"), size);
        data.db.update("update kb_collections set name=?,description=?,chunk_size=?,chunk_overlap=? where id=?",
            field(body, "name", (String) old.get("name"), 64).strip(),
            description(body, (String) old.get("description")), size, overlap, id);
        return collection(id, false);
      });
    } catch (DuplicateKeyException e) {
      throw new Fault(409, "COLLECTION_NAME_EXISTS");
    }
  }

  private int size(JsonNode body, long fallback) {
    return (int) number(body, "chunk_size", fallback, 100, 2000);
  }

  private int overlap(JsonNode body, long fallback, int size) {
    int overlap = (int) number(body, "chunk_overlap", fallback, 0, 400);
    if (overlap >= size) throw new Fault(400, "INVALID_CHUNK_OVERLAP");
    return overlap;
  }

  private String description(JsonNode body, String fallback) {
    if (!body.has("description")) return fallback;
    if (!body.get("description").isTextual() || body.get("description").asText().length() > 500)
      throw new Fault(400, "INVALID_DESCRIPTION");
    return body.get("description").asText().strip();
  }

  @GetMapping("/collections/{id}/documents")
  Object documents(HttpServletRequest req, @PathVariable long id) {
    permit(access.account(req), collection(id, false), false);
    return publicDocuments(data.db.queryForList(
        "select * from kb_documents where collection_id=? order by id desc", id));
  }

  @PostMapping("/collections/{id}/documents")
  @ResponseStatus(org.springframework.http.HttpStatus.ACCEPTED)
  Object upload(HttpServletRequest req, @PathVariable long id, @RequestParam("file") MultipartFile file) {
    var user = access.account(req);
    permit(user, collection(id, false), true);
    if (file.isEmpty()) throw new Fault(400, "EMPTY_FILE");
    if (file.getSize() > MAX_FILE) throw new Fault(413, "FILE_TOO_LARGE");
    String name = Objects.toString(file.getOriginalFilename(), "").replaceAll("\\p{Cntrl}", "").strip();
    int dot = name.lastIndexOf('.');
    String extension = dot < 0 ? "" : name.substring(dot).toLowerCase(Locale.ROOT);
    String type = switch (extension) {
      case ".md" -> "text/markdown";
      case ".txt" -> "text/plain";
      case ".pdf" -> "application/pdf";
      default -> throw new Fault(400, "UNSUPPORTED_FILE_TYPE");
    };
    if (name.length() > 255) throw new Fault(400, "INVALID_FILENAME");

    var current = engine.profile();
    String relative = id + "/" + UUID.randomUUID() + extension;
    var path = filePath(relative);
    long documentId;
    try {
      documentId = tx.execute(status -> {
        var library = collection(id, true);
        writable(library);
        var locked = library.get("embedding_profile");
        if (locked != null && (!locked.equals(current.name()) || num(library, "embedding_dim") != current.dim()))
          throw new Fault(409, "EMBEDDING_MISMATCH");
        if (locked == null) setProfile(id, current);
        // 哈希与实际归档使用同一次文件读取，重复内容由数据库唯一键裁决。
        String hash;
        try (var stream = new DigestInputStream(file.getInputStream(), MessageDigest.getInstance("SHA-256"))) {
          Files.createDirectories(path.getParent());
          Files.copy(stream, path);
          hash = HexFormat.of().formatHex(stream.getMessageDigest().digest());
        } catch (IOException e) {
          throw new Fault(500, "KB_STORAGE_UNAVAILABLE");
        } catch (NoSuchAlgorithmException e) {
          throw new IllegalStateException(e);
        }
        return data.insert("""
            insert into kb_documents(collection_id,uploader_user_id,filename,mime_type,file_size,sha256,storage_path,status)
            values(?,?,?,?,?,?,?,'PENDING')
            """, id, num(user, "id"), name, type, file.getSize(), hash, relative);
      });
    } catch (RuntimeException e) {
      removeFile(path);
      if (e instanceof DuplicateKeyException) throw new Fault(409, "DOCUMENT_ALREADY_EXISTS");
      throw e;
    }
    trigger(documentId, 1);
    return publicDocument(document(documentId, false));
  }

  private void setProfile(long library, KnowledgeEngine.Profile profile) {
    data.db.update("update kb_collections set embedding_profile=?,embedding_dim=? where id=?",
        profile.name(), profile.dim(), library);
  }

  private void trigger(long id, long version) {
    if (engine.index(id, version)) return;
    // 只有仍待领取的同版本可以标记触发失败，避免覆盖响应丢失但已开始执行的任务。
    data.db.update("""
        update kb_documents set status=if(active_index_version>0,'READY','FAILED'),
          error_code='INDEX_TRIGGER_FAILED' where id=? and latest_index_version=? and status='PENDING'
        """, id, version);
  }

  @PostMapping("/documents/{id}/reindex")
  @ResponseStatus(org.springframework.http.HttpStatus.ACCEPTED)
  Object rebuild(HttpServletRequest req, @PathVariable long id) {
    var user = access.account(req);
    long collectionId = num(document(id, false), "collection_id");
    long version = tx.execute(status -> {
      var library = collection(collectionId, true);
      permit(user, library, true);
      writable(library);
      var row = document(id, true);
      if ("DELETING".equals(row.get("status"))) throw new Fault(409, "DOCUMENT_DELETING");
      return nextVersion(row);
    });
    trigger(id, version);
    return publicDocument(document(id, false));
  }

  private long nextVersion(Map<String, Object> row) {
    long version = num(row, "latest_index_version") + 1;
    data.db.update("""
        update kb_documents set latest_index_version=?,status='PENDING',error_code=null,error_message=null
          where id=?
        """, version, num(row, "id"));
    return version;
  }

  @PostMapping("/collections/{id}/reindex")
  @ResponseStatus(org.springframework.http.HttpStatus.ACCEPTED)
  Object rebuildLibrary(HttpServletRequest req, @PathVariable long id) {
    var user = access.account(req);
    permit(user, collection(id, false), true);
    var profile = engine.profile();
    var jobs = tx.execute(status -> {
      var library = collection(id, true);
      writable(library);
      setProfile(id, profile);
      var result = new LinkedHashMap<Long, Long>();
      for (var row : data.db.queryForList(
          "select * from kb_documents where collection_id=? and status<>'DELETING' for update", id)) {
        result.put(num(row, "id"), nextVersion(row));
      }
      return result;
    });
    jobs.forEach(this::trigger);
    return Map.of("accepted", jobs.size());
  }

  @DeleteMapping("/documents/{id}")
  Object delete(HttpServletRequest req, @PathVariable long id) {
    var user = access.account(req);
    long libraryId = num(document(id, false), "collection_id");
    var row = tx.execute(status -> {
      permit(user, collection(libraryId, true), true);
      var current = document(id, true);
      tombstone(id);
      return current;
    });
    engine.purge("/documents/" + id, Map.of());
    tx.executeWithoutResult(status -> {
      removeFile(filePath((String) row.get("storage_path")));
      data.db.update("delete from kb_documents where id=?", id);
    });
    return Map.of("deleted", true);
  }

  @DeleteMapping("/collections/{id}")
  Object deleteLibrary(HttpServletRequest req, @PathVariable long id) {
    var user = access.account(req);
    var rows = tx.execute(status -> {
      permit(user, collection(id, true), true);
      // 先落墓碑并拒绝新上传，再释放事务锁调用引擎，允许在途任务向控制面回调。
      data.db.update("update kb_collections set deleting=true where id=?", id);
      var documents = data.db.queryForList("select * from kb_documents where collection_id=? for update", id);
      for (var row : documents) tombstone(num(row, "id"));
      return documents;
    });
    engine.purge("/collections/" + id,
        Map.of("document_ids", rows.stream().map(row -> num(row, "id")).toList()));
    tx.executeWithoutResult(status -> {
      for (var row : rows) removeFile(filePath((String) row.get("storage_path")));
      data.db.update("delete from kb_documents where collection_id=?", id);
      data.db.update("delete from kb_collections where id=?", id);
    });
    return Map.of("deleted", true);
  }

  private void tombstone(long id) {
    data.db.update("update kb_documents set status='DELETING',active_index_version=0 where id=?", id);
  }

  private void removeFile(Path path) {
    try {
      Files.deleteIfExists(path);
    } catch (IOException e) {
      throw new Fault(500, "KB_STORAGE_UNAVAILABLE");
    }
  }
}
