// 聚光灯按路由名查找目标、标题和提示，前台和后台共用一张表。
// 表尾连接指南页、欢迎卡与本页导览，两个入口共用事件通道，各自记住已读。
const manage = (selector, title, text) => [
  ["aside nav", "管理导航", "从这里切换管理栏目。点运行总览看全站状态，点调用记录查单次请求。"],
  [selector, title, text],
];

export const tours = {
  chat: [
    [".controls", "选好凭据与模型", "选 Key 和模型，勾选流式输出就能边生成边看。选好后，下方显示额度和每分钟请求上限。"],
    [".welcome", "试着问一句", "点场景卡只会填题。发送后可看总耗时、用量和流式首字延迟，模拟计价只用于演示，不扣真实资金。", ".transcript"],
    [".tuning", "调节回答风格", "点预设填入角色提示词，再拖动 Temperature 滑块。值越低，回答通常越稳定。"],
    [".sdk", "带走接入代码", "问题和参数会同步进示例。选 curl、Python 或 JavaScript，复制到服务端后替换密钥。"],
  ],
  pricing: [
    [".price-intro", "了解当前折扣", "单价以每百万 Tokens 的人民币金额展示。活动折扣和账号折扣会叠加。"],
    [".price-filters", "发现可用模型", "按能力筛选，再按名称搜索。在线模型还需当前 Key 授权才能调用。"],
    [".calculator", "算一笔费用", "调整输入和输出量，比较官方原价、预计实付和节省金额。"],
  ],
  usage: [
    [".usage-kpis", "查看个人账单", "选择时间范围，仅统计你名下的 Key，包含已吊销凭据的历史记录。"],
    [".usage-chart", "比较每日消耗", "切换 Tokens 和费用，查看按 UTC 日期归集的用量。"],
    [".usage-details", "核对单次调用", "按模型和终态筛选，用请求编号核对每次调用的计价结果。"],
  ],
  wallet: [
    [".wallet-kpis", "读懂余额", "累计消费只算钱包启用后的扣费。余额不足时仍可使用限免模型。"],
    [".wallet-redeem", "领取体验金", "点公开体验码填入，再确认兑换。每个账号每码只可领一次。"],
    [".wallet-ledger", "核对每一笔", "按类型筛选，用变动和余额核对每次入账或扣费。"],
  ],
  guide: [
    [".guide-start", "开始接入", "跟着三步准备凭据和地址，在对话页验证模型。"],
    [".guide-models", "选个模型试试", "比较四档模拟模型，按用途进入对话试用。"],
    [".guide-clients", "复制配置", "选择使用的客户端，在本机把占位符换成自己的密钥。"],
  ],
  antifraud: [
    [".lab-playbook", "按 4 步拆穿黑心中转站", "每次只看一个猫腻。点进度条可以跳步，想一次试遍全部机关，切到「自由实验台」。"],
    [".lab-controls", "动手拨动这一步的机关", "课堂只显示当前的关键选项。先换一次转发上游，再试试第二步的洗脑词开关。"],
    [".lab-xray", "一屏看懂穿帮、抓包与账单", "这里跟着当前步骤显示结果。对照改口前后的回复和账单，第四步还有隐私风险和防坑自查清单。"],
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
    [".audit-log .table-scroll", "核对七列明细", "找到目标请求，对照首字和总耗时，再核对用量、费用与节省金额。"],
  ],
  "admin-pricing": manage(".content .panel", "管理模型价格", "设置折前基价和活动折扣，修改价格不影响历史账单。"),
  "admin-channels": manage(".content .panel", "管理模型渠道", "查看渠道状态与模型映射，确认请求会转给哪个上游。"),
  "admin-kb": manage(".kb-nav", "维护公共知识库", "选择知识库核对文档索引，内容更新后检查新版本是否就绪。"),
  "admin-agent": manage(".agent-options", "配置管理助手", "选好 Key、模型与检索范围，再请专家查全站成本或排查网关。"),
  "admin-keys": manage(".content .panel", "检查全站凭据", "核对凭据归属、额度与限流配置，确认哪些 Key 仍在使用。"),
  "admin-redemptions": manage(".content .panel", "管理兑换码", "可单条或批量生成。已核销的码仅可停用，保留领取凭证。"),
  "admin-users": manage(".content .panel", "管理用户权限", "创建账号或调整用户等级、折扣与启用状态。"),
};

// 只通知当前挂载的组件。重看无需清掉已读，也不会把打开请求带到下一页。
export const guideEvents = new EventTarget();
export function openWelcome() {
  guideEvents.dispatchEvent(new Event("welcome"));
}
export function openTour() {
  guideEvents.dispatchEvent(new Event("tour"));
}

// Element Plus 关闭后可能保留弹窗节点，只有可见的业务弹窗才占用焦点。
export function businessDialogOpen() {
  return [...document.querySelectorAll(".el-dialog")].some(
    el => el.getClientRects().length && getComputedStyle(el).visibility === "visible",
  );
}

// 两种原生弹窗都在首尾控件间环回，避免 Tab 走进浏览器地址栏。
export function wrapDialogTab(event) {
  const items = event.currentTarget.querySelectorAll("button:enabled, a[href]");
  const first = items[0], last = items[items.length - 1];
  if (event.target === event.currentTarget || event.target === (event.shiftKey ? first : last)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
}

// 先更新内存，浏览器即使在读取 localStorage 属性时就抛错，切页仍能记住已读。
const seen = new Set();
function remember(key, mark) {
  if (mark) seen.add(key);
  try {
    if (mark) localStorage.setItem(key, "1");
    else if (localStorage.getItem(key) === "1") seen.add(key);
  } catch { /* 仅保留本次页面内存 */ }
  return seen.has(key);
}

export function visited(name, mark = false) {
  return remember("xjy_tour_console_seen:" + name, mark);
}

export function welcomeVisited(mark = false) {
  return remember("xjy_console_welcome_seen", mark);
}
