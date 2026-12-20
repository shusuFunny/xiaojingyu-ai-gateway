// 助手页面用这个解析器逐帧读取文本和命名事件。
// 网络分块可能切断换行或中文，浏览器先解码字节，再按 SSE 的空行分帧。
export async function readAgentEvents(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let completed = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const lines = buffer.slice(0, boundary.index).split(/\r?\n/);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const name = lines.find((line) => line.startsWith("event:"))?.slice(6).trim() || "delta";
        const data = lines.filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
        if (!data) continue;
        if (data === "[DONE]") {
          completed = true;
          return;
        }
        const payload = JSON.parse(data);
        if (name === "error") throw new Error(payload.error.code);
        onEvent(name, payload);
      }
    }
    throw new Error("STREAM_INTERRUPTED");
  } finally {
    if (!completed) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
