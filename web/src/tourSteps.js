// 导览表用路由名匹配，切换页面后只显示对应步骤。每步依次给出目标、标题和操作提示。
// 列表没有通配项，登录、无权限、未知页（包括后台未知页）不会出现入口。
const manage = (selector, title, text) => [
  ["aside nav", "管理导航", "从这里切换管理栏目。点运行总览看全站状态，点调用记录查单次请求。"],
  [selector, title, text],
];

export const tours = {
  chat: [
    [".controls", "选好凭据与模型", "选 Key 和模型，勾选流式输出就能边生成边看。选好后，下方显示额度和每分钟请求上限。"],
    [".welcome", "试着问一句", "点场景卡只会填题。发送后可看总耗时、用量和流式首字延迟，完整的模拟回复会标明零费用。", ".transcript"],
    [".tuning", "调节回答风格", "点预设填入角色提示词，再拖动 Temperature 滑块。值越低，回答通常越稳定。"],
    [".sdk", "带走接入代码", "问题和参数会同步进示例。选 curl、Python 或 JavaScript，复制到服务端后替换密钥。"],
  ],
  kb: [
    [".kb-nav", "选择知识库", "公共库供大家查阅，个人库由你管理。看绿色细条就知道有多少文档已可检索。"],
    [".kb-card", "确认文档就绪", "选库后检查索引状态、切片数和版本。有编辑权限时，可拖入 MD、TXT 或 PDF 文件。"],
    [".kb-rag", "从答案追到原文", "点 [1] 核对引用，无依据时会拒答。切到召回调试，对照关键词、向量、融合与重排得分。"],
  ],
  agent: [
    [".agent-threads", "找回历史会话", "新建对话或接着上次聊。助手会按权限联动知识库、成本分析或网关排障专家。"],
    [".agent-options", "限定协作范围", "选择计费用的 Key 和模型，再勾选允许检索的知识库。"],
    [".agent-runs", "查看工具调用", "试着提问，展开思考与工具调用轨迹，逐步核对耗时与命中依据。"],
  ],
  "my-keys": [
    [".key-summary", "核对可用额度", "先看启用的 Key 数和总额度占比，再确认当前凭据可访问的模型。"],
    [".credential-grid > .panel", "管理密钥", "签发后立即保存，明文只展示一次。点流水核账，也能调整限额或吊销。"],
    [".sdk", "30 秒快速接入", "切换 Python、curl 或 Node.js。复制示例到服务端，替换占位符后再运行。"],
  ],
  "admin-overview": [
    [".metrics", "查看全站指标", "先看启用渠道和可用 Key，再对照今日请求量与用量。"],
    [".graph", "定位用量变化", "从柱图找出消耗高峰，对照终态占比，区分正常调用、限流和异常。"],
    [".recent", "追查最近请求", "按请求编号和模型定位调用，点查看全部进入调用记录。"],
  ],
  "admin-logs": [
    [".daily", "按天核账", "汇总使用 UTC 日期。按模型和 Key 编号对照请求数、用量与平均首字时间。"],
    [".log-filters", "缩小排查范围", "选一种终态，再按请求编号、模型、渠道或错误码搜索最近的调用。"],
    [".audit-log .table-scroll", "核对六列明细", "找到目标请求，对照首字和总耗时，再核对输入、输出与总用量。"],
  ],
  "admin-channels": manage(".content .panel", "管理模型渠道", "查看渠道状态与模型映射，确认请求会转给哪个上游。"),
  "admin-kb": manage(".kb-nav", "维护公共知识库", "选择知识库核对文档索引，内容更新后检查新版本是否就绪。"),
  "admin-agent": manage(".agent-options", "配置管理助手", "选好 Key、模型与检索范围，再请专家查全站成本或排查网关。"),
  "admin-keys": manage(".content .panel", "检查全站凭据", "核对凭据归属、额度与限流配置，确认哪些 Key 仍在使用。"),
  "admin-users": manage(".content .panel", "管理用户权限", "查看账号、角色和启用状态。需要新账号时点创建用户。"),
};

// 即使存储属性本身被浏览器禁用，同一会话中的跨页返回仍能记住已读。
const seen = new Set();
export function visited(name, mark = false) {
  const key = "xjy_tour_console_seen:" + name;
  if (mark) seen.add(key);
  try {
    if (mark) localStorage.setItem(key, "1");
    if (localStorage.getItem(key) === "1") seen.add(key);
  } catch { /* 仅保留本次页面内存 */ }
  return seen.has(key);
}
