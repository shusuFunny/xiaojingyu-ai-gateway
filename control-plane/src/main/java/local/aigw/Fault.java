// 业务代码抛出 Fault 后，Spring 会在这里把它转换成统一的 HTTP 错误响应。
// 看 fault 如何保留状态码，以及 duplicate 如何处理未被接口单独处理的重名冲突。
package local.aigw;

import java.util.Map;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MaxUploadSizeExceededException;

class Fault extends RuntimeException {
  final int status;

  Fault(int status, String code) {
    super(code);
    this.status = status;
  }
}

@RestControllerAdvice
class Responses {
  // Multipart 在进入业务方法前检查大小，也要返回接口约定的错误体。
  @ExceptionHandler(MaxUploadSizeExceededException.class)
  ResponseEntity<?> uploadTooLarge() {
    return fault(new Fault(413, "FILE_TOO_LARGE"));
  }

  // 客户端从 error.code 区分失败原因；限流响应还会告知等待秒数。
  @ExceptionHandler(Fault.class)
  ResponseEntity<?> fault(Fault e) {
    var response = ResponseEntity.status(e.status);
    if (e.status == 429) response.header("Retry-After", "60");
    return response.body(Map.of("error", Map.of("code", e.getMessage())));
  }

  // 数据库唯一约束冲突在这里兜底为 409。
  @ExceptionHandler(DuplicateKeyException.class)
  ResponseEntity<?> duplicate() {
    return fault(new Fault(409, "ALREADY_EXISTS"));
  }
}
