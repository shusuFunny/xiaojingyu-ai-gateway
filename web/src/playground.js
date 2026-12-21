// 对话页和接入指南共用这里的请求格式与示例地址，代码示例只使用密钥占位符。
// 从 chatBody 看怎样只复制角色与正文，防止把界面上的计时或用量标签发给上游。
export function chatBody({model, system="", history=[], prompt, temperature, maxTokens, stream=false}) {
  const messages = history.filter(m=>m.content).map(({role,content})=>({role,content}));
  if (system.trim()) messages.unshift({role:"system",content:system.trim()});
  messages.push({role:"user", content:prompt.trim()});
  return {
    model, messages, stream,
    temperature:Number.isFinite(temperature) ? Math.max(0, Math.min(2,temperature)) : 0.7,
    max_tokens:Number.isFinite(maxTokens) ? Math.max(128,Math.min(4096,Math.round(maxTokens))) : 1024,
  };
}

// 示例自动跟随当前站点，两个接口始终从同源根路径进入，MCP 也不经过 /v1。
const origin = globalThis.location?.origin ?? "";
export const baseUrl = origin + "/v1";
export const mcpUrl = origin + "/mcp";
export const placeholder = "sk-aigw-YOUR_API_KEY";
// JSON 处理换行和双引号。外层 shell 的单引号还要先结束引号、转义、再重新打开。
function shellString(value) {
  return "'" + value.replaceAll("'", "'\\''") + "'";
}
export function snippet(body, language, endpoint = baseUrl) {
  const str = JSON.stringify;
  const payload = str(body, null, 2);
  if (language === "curl") {
    return [
      "curl " + shellString(endpoint + "/chat/completions"),
      "  -H 'Authorization: Bearer " + placeholder + "'",
      "  -H 'Content-Type: application/json'",
      "  --data " + shellString(payload)
    ].join(" \\\n");
  }
  // SDK 的 messages 只含字符串，Python 的布尔值单独写为 True / False。
  if (language === "Python") {
    return [
      "from openai import OpenAI", "",
      "client = OpenAI(",
      "    base_url=" + str(endpoint) + ",",
      "    api_key=" + str(placeholder) + ",",
      ")",
      "result = client.chat.completions.create(",
      "    model=" + str(body.model) + ",",
      "    messages=" + str(body.messages,null,2).replaceAll("\n","\n    ") + ",",
      "    temperature=" + body.temperature + ",",
      "    max_tokens=" + body.max_tokens + ",",
      "    stream=" + (body.stream ? "True" : "False") + ",",
      ")", "",
      body.stream ? "for part in result:\n    if part.choices:\n        print(part.choices[0].delta.content or '', end='')" : "print(result.choices[0].message.content)"
    ].join("\n");
  }
  return [
    'import OpenAI from "openai";', "",
    "const client = new OpenAI({",
    "  baseURL: " + str(endpoint) + ",",
    "  apiKey: " + str(placeholder) + ",",
    "});",
    "const result = await client.chat.completions.create(" + payload + ");","",
    body.stream ? 'for await (const part of result) {\n  process.stdout.write(part.choices[0]?.delta?.content ?? "");\n}' : "console.log(result.choices[0].message.content);"
  ].join("\n");
}

// 始终从已转义的最终代码切片，原样保留空白、换行和 shell 的单引号转义。
// 只输出固定样式名和纯文本。占位符即使在引号里也独立保留在同一个文本节点内。
export function tokenize(code) {
  const result = [];
  const parts = /"(?:\\.|[^"\\])*"|https?:\/\/[^\s'"]+|[\w-]+(?:\.\d+)?|\s+|[^\s\w-]/gu;
  for (const match of code.matchAll(parts)) {
    const text = match[0];
    const type = text.startsWith('"') ? (text.startsWith('"http') ? "value" : "string")
      : /^(curl|import|from|const|await|for|in|if|or|new|print|OpenAI|--data|-H)$/.test(text) ? "keyword"
      : /^(?:true|false|True|False|\d+(?:\.\d+)?)$|^https?:/.test(text) ? "value" : "plain";
    let start = 0;
    for (const key of text.matchAll(/(?<![\w-])sk-aigw-YOUR_API_KEY(?![\w-])/g)) {
      if (key.index > start) result.push({type, text:text.slice(start,key.index)});
      result.push({type:"key", text:placeholder});
      start = key.index + placeholder.length;
    }
    if (start < text.length) result.push({type, text:text.slice(start)});
  }
  return result;
}
