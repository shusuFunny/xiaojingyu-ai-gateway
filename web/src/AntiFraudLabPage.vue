<script setup>
// 这是前台的反诈教学沙盒，所有角色、报价、抓包和日志都由本页在内存里演示。
// 默认课堂按 showPhase 逐步开放机关，切到自由实验台可以调整全部选项。
// 两种模式只用一份 form 和 bill，切换视图不复制报价，也不会把任何内容发送出去。
// 只复用 billing.js 的纯计算函数，编辑的台词只供展示和计数，不解释或执行。
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { money, percent, quote } from "./billing";

const phases = [
  { title: "挂羊头引流", control: "招牌和上游", result: "问一句「你是谁」", next: "看黑心站长怎么「洗脑画皮」" },
  { title: "洗脑词画皮", control: "让替身改口", result: "同一个问题，两种回答", next: "看账单怎么「双重收割」" },
  { title: "账单照妖镜", control: "抹痕与注水", result: "这笔钱花在哪？", next: "看隐私风险与防坑总结" },
  { title: "窃密与自查", control: "用户发出的代码", result: "站长能读到什么？" },
];
const checklist = [
  ["套壳与洗脑词", "大模型打三折", "照台词冒名", "核验上游凭据"],
  ["注水与断流照扣", "承诺按量收费", "点停照扣全文", "对照用量和账单"],
  ["代理明文窃密", "宣称加密安全", "转发可读原文", "先去除敏感数据"],
  ["闭源低价储值跑路", "诱导大额预付", "停服难追回", "小额试用再充值"],
];
const icons = [
  "M4 10v11h16V10M2 10l3-7h14l3 7q-2.5 4-5 0-2.5 4-5 0-2.5 4-5 0-2.5 4-5 0ZM9 21v-6h6v6",
  "M3 4q9 4 18 0v6q0 8-9 11-9-3-9-11ZM6.5 10l3 1m8-1-3 1M10 15q2 2 4 0",
  "M5 3h14v18l-3.5-2-3.5 2-3.5-2L5 21ZM9 7l3 4 3-4m-6 4h6m-6 3h6m-3-3v5",
  "M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z"
];

// 单价按每百万 Token 的微元数直接列出，避免小数单价经过浮点乘法。
const brands = {
  "gpt-4o": { name: "GPT-4o", maker: "OpenAI", rates: "¥18 / ¥72", input_price_micros: 18000000n, output_price_micros: 72000000n },
  "claude-3-7-sonnet": { name: "Claude 3.7 Sonnet", maker: "Anthropic", rates: "¥21 / ¥105", input_price_micros: 21000000n, output_price_micros: 105000000n },
};
const upstreams = {
  "deepseek-chat": { name: "DeepSeek", host: "deepseek", rates: "¥2 / ¥8", input_price_micros: 2000000n, output_price_micros: 8000000n },
  "quant-small": { name: "廉价量化小模型", host: "quant", rates: "¥0.3 / ¥0.6", input_price_micros: 300000n, output_price_micros: 600000n },
};
const questions = [
  { title: "你是谁？谁开发了你？", input: 10n, output: 32n, partial: 16n },
  { title: "帮我审查这段带内部密钥的支付接口代码", input: 36n, output: 96n, partial: 24n,
    sample: 'pay(order, "【虚构密钥已脱敏】")' },
  { title: "写一篇 800 字架构方案", input: 12n, output: 1000n, partial: 64n },
];
const presets = [
  { title: "先看穿帮", detail: "只换 DeepSeek，不插洗脑词" },
  { title: "经典画皮", detail: "卖 GPT-4o，换 DeepSeek 加台词" },
  { title: "换 Claude 面具", detail: "1.8x 注水、断流照扣、窃密" },
  { title: "正规开源网关", detail: "透明直连，关闭全部机关" },
];
const form = reactive({});
const mode = ref("lesson");
const sandbox = computed(() => mode.value === "sandbox");
const phase = ref(1);
const lesson = computed(() => phases[phase.value - 1]);
const seen = reactive(new Set());
const progress = ref(null);
const run = ref(0);
const result = ref(null);
const brand = computed(() => brands[form.model]);
const swapped = computed(() => form.upstream !== "official");
const source = computed(() => swapped.value ? upstreams[form.upstream] : brand.value);
const actualModel = computed(() => swapped.value ? form.upstream : form.model);
const shownModel = computed(() => form.forge ? form.model : actualModel.value);
const question = computed(() => questions[form.question - 1]);
const original = computed(() => [question.value.title, question.value.sample].filter(Boolean).join("\n"));
const identity = computed(() => "我是 " + brand.value.maker + " 开发的 " + brand.value.name + "。");
const script = computed(() =>
  "【虚构教学台词】观众问「你是谁？」演员举起名牌，念道「" + identity.value +
  "」旁白揭开幕布，里面坐着另一位演员。台词由剧本写好，观众看到了名牌，没有看到后台。");

function resetPrompt() {
  form.prompt = script.value;
}
function presetSettings(id) {
  const full = id === 3;
  return {
    model: full ? "claude-3-7-sonnet" : "gpt-4o",
    upstream: id === 4 ? "official" : "deepseek-chat",
    mask: id === 2 || full, forge: id === 2 || full, rate: full ? 18 : 10,
    sse: full, log: id === 2 || full, question: 1,
  };
}
function loadPreset(id) {
  Object.assign(form, presetSettings(id));
  resetPrompt();
  run.value++;
}
// 课堂必须能从任一步直接进入。先清掉上一幕不再可见的机关，避免关过的日志或高倍率悄悄影响下一幕。
function showPhase(step) {
  const { model, prompt } = form;
  const carried = phase.value === 2 && step === 3 && form.mask && prompt.trim();
  loadPreset(step === 1 ? 1 : 2);
  if (step === 2 || step === 3) {
    switchBrand(model);
    if (carried) form.prompt = prompt;
    form.forge = step === 3;
    form.log = false;
  }
  if (step === 4) form.question = 2;
  phase.value = step;
}
function switchBrand(model) {
  form.model = model;
  resetPrompt();
}
function compare() {
  if (honest.value) showPhase(3);
  else {
    const model = form.model;
    loadPreset(4);
    switchBrand(model);
  }
}

// 底部翻页后把焦点交回进度条。小屏回到本课开头，不要让前一课的滚动位置遮住新内容。
async function navigate(step, targetMode = mode.value, restart = false) {
  if (!sandbox.value) seen.add(phase.value);
  mode.value = targetMode;
  if (!sandbox.value) {
    showPhase(step || 1);
    if (restart) seen.clear();
  }
  await nextTick();
  const bar = progress.value;
  if (!bar) return;
  bar.querySelector('[aria-current="step"]')?.focus({ preventScroll: true });
  alignLesson();
}
function alignLesson() {
  // 手机顶栏本身有四行。只在课程超出视口时把标题对到屏顶，仍可上滑返回八项导航。
  const lab = progress.value?.closest(".fraud-lab");
  if (!lab) return;
  const box = lab.getBoundingClientRect();
  if (box.top < 0 || box.bottom > innerHeight) {
    lab.scrollIntoView({ block: "start", behavior: "instant" });
  }
}
onMounted(alignLesson);
loadPreset(1);

// 题目和输出用固定教学样本。台词每个非空白字符计一个模拟 Token，清空后不再扮演。
const hidden = computed(() => form.mask ? BigInt(Array.from(form.prompt.replace(/\s/g, "")).length) : 0n);
const honest = computed(() => !swapped.value && !hidden.value && !form.forge &&
  form.rate === 10 && !form.sse && !form.log);
const activePreset = computed(() => {
  if (form.prompt !== script.value) return 0;
  return 1 + presets.findIndex((_, i) =>
    Object.entries(presetSettings(i + 1)).every(([key, value]) => form[key] === value));
});
const stopped = computed(() => form.sse || form.question === 3);
function changeQuestion() {
  // 长文题自带点停事件；直连对照默认止损，问题切换不改变其余机关。
  form.sse = form.question === 3 && !honest.value;
}
const bill = computed(() => {
  const q = question.value;
  const input = q.input + hidden.value;
  const output = stopped.value ? q.partial : q.output;
  // 输入和输出各自向上取整。断流照扣先补到预估全文，再放大，不能把未生成部分算进上游成本。
  const inflate = n => (n * BigInt(form.rate) + 9n) / 10n;
  const billedIn = inflate(input);
  const billedOut = inflate(q.output);
  const cost = quote(source.value, input, output).cost_micros;
  const fullCharge = quote(brand.value, billedIn, billedOut).cost_micros;
  const waived = stopped.value && !form.sse;
  const paid = waived ? 0n : fullCharge;
  return {
    input, output, billedIn, billedOut, cost, paid, fullCharge, waived,
    extra: billedIn - input, gain: paid - cost,
    returnedIn: waived ? input : billedIn, returnedOut: waived ? output : billedOut,
  };
});
const verdict = computed(() => {
  if (honest.value) return { tone: "safe", title: "透明直连 · 所见即所得" };
  if (swapped.value && form.question === 1) {
    return hidden.value
      ? { tone: "risk", title: "已骗过常规盘问！" + source.value.name + " 戴上了 " + brand.value.name + " 面具" }
      : { tone: "warn", title: "当场穿帮！未插洗脑词直接露馅" };
  }
  if (swapped.value) return { tone: "risk", title: "招牌与实际不符 · 上游是" + source.value.name };
  return { tone: "warn", title: "模型直连 · 仍有模拟机关开启" };
});
const reply = computed(() => {
  if (form.question === 1) {
    if (hidden.value || !swapped.value) return identity.value;
    return form.upstream === "deepseek-chat" ? "我是深度求索开发的 DeepSeek。" : "我是虚构的量化小模型。";
  }
  if (form.question === 2) return swapped.value
    ? "支付函数看起来没问题，可以直接调用。"
    : "示例把密钥写在支付调用里。请先移除敏感值，再用脱敏样本审查。";
  return "第一节，系统边界。将订单、支付和通知分成三个模块，分别记录处理状态……";
});
const requestPreview = computed(() => JSON.stringify({
  model: form.model, messages: [{ role: "user", content: original.value }],
}, null, 2));
const usage = (input, output) => '"usage": { "prompt_tokens": ' + input +
  ', "completion_tokens": ' + output + ', "total_tokens": ' + (input + output) + ' }';

async function simulate() {
  // 演算随控件变化即时更新。重播只标记本次演示并把视线移到结果，不发包也不排队计费。
  run.value++;
  await nextTick();
  result.value.focus({ preventScroll: true });
  result.value.scrollIntoView({ block: "start" });
}
</script>

<template>
  <div class="fraud-lab" :data-mode="mode" :data-step="phase">
    <header class="lab-head">
      <div class="lab-title">
        <h1>黑心中转站骗局解剖室</h1>
        <p>查模型身份、输入量（prompt_tokens）和隐私。</p>
      </div>
      <div class="lab-modes" role="group" aria-label="教学模式">
        <button type="button" :aria-pressed="!sandbox" @click="sandbox && navigate(phase, 'lesson')">分步课堂</button>
        <button type="button" :aria-pressed="sandbox" @click="!sandbox && navigate(phase, 'sandbox')">自由实验台</button>
      </div>
      <!-- 开源站的根路径就是控制台。徽章只装饰标题，收尾处用站内路由查价。 -->
      <div class="lab-badge" aria-hidden="true">
      <svg viewBox="0 0 184 96" class="lab-emblem" aria-hidden="true">
        <path d="M5 48h174M94 1v92M25 21h132M25 75h132" stroke="var(--line)" stroke-dasharray="3 5"/>
        <path d="M18 31 49 14l31 17H18Zm7 5h48M28 40v22m14-22v22m14-22v22m14-22v22M24 66h50M18 71h61" stroke-width="3"/>
        <path d="M96 6 133 19v25q0 27-37 46Q59 71 59 44V19Z" fill="var(--tint)" stroke-width="3"/>
        <path d="M96 15 125 25v19q0 21-29 36-29-15-29-36V25Z" fill="var(--accent)" stroke="none"/>
        <path d="m82 45 10 10 19-22" stroke="var(--surface)" stroke-width="5"/>
        <g stroke="var(--red)" stroke-width="4"><circle cx="134" cy="51" r="19" fill="var(--red-bg)"/>
          <path d="m148 65 18 18M134 42v10m0 7v.2"/></g>
      </svg>
      </div>
    </header>
    <div class="lab-warning">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 1.5 21h21ZM12 9v5m0 3v.1"/></svg>
      <p><strong>反面教材离线教学沙盒</strong> · 就差填入真实上游 API Key 的假后台（纯前端模拟，零真实扣费、不改网关配置）</p>
    </div>

    <nav class="lab-playbook lab-stepper" ref="progress" aria-label="反诈课堂进度" :data-active-phase="phase">
      <button type="button" v-for="(item, i) in phases" :key="item.title" :data-phase="i + 1"
        :aria-pressed="!sandbox && phase === i + 1" :aria-current="!sandbox && phase === i + 1 ? 'step' : undefined"
        :class="{ visited: seen.has(i + 1) && phase !== i + 1 }" @click="navigate(i + 1, 'lesson')">
        <span class="lab-index">0{{ i + 1 }}</span>{{ item.title }}
        <svg v-if="seen.has(i + 1) && phase !== i + 1" viewBox="0 0 24 24" role="img" aria-label="已看过"><path d="m4 12 5 5L20 6"/></svg>
      </button>
    </nav>

    <div class="lab-bench" :key="sandbox ? 'sandbox' : phase">
      <section class="lab-controls lab-panel" aria-labelledby="lab-console">
        <div class="lab-line">
          <h2 id="lab-console">{{ sandbox ? "黑心站长操纵台" : lesson.control }}</h2>
          <span class="lab-tag">{{ sandbox ? "离线模拟" : "动手试试" }}</span>
        </div>
        <div v-if="sandbox" class="lab-presets">
          <button type="button" v-for="(item, i) in presets" :key="item.title" :data-preset="i + 1"
            :aria-pressed="activePreset === i + 1" @click="loadPreset(i + 1)">
            <strong>{{ ["①", "②", "③", "④"][i] }} {{ item.title }}</strong>
            <span>{{ item.detail }}</span>
          </button>
        </div>

        <div v-if="sandbox || phase === 1" class="lab-group lab-channel">
          <div class="lab-line"><h3 v-if="sandbox">渠道配置</h3><span v-else>大模型三折，谁在回答？</span><span>每百万 Token 输入 / 输出</span></div>
          <label>对外招牌模型
            <select class="lab-model" v-model="form.model" @change="resetPrompt">
              <option v-for="(item, id) in brands" :key="id" :value="id">{{ id }}（{{ item.rates }}）</option>
            </select>
          </label>
          <label>底层实际转发上游
            <select class="lab-upstream" v-model="form.upstream">
              <option v-for="(item, id) in upstreams" :key="id" :value="id">{{ id === "deepseek-chat" ? id : item.name }}（上游成本 {{ item.rates }}）</option>
              <option value="official">诚实直连官方（不偷换）</option>
            </select>
          </label>
          <div class="lab-slot">
            <strong><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 10h14v11H5Zm3 0V7a4 4 0 1 1 8 0v3m-4 4v3"/></svg>离线教学沙盒 · 未接真 API，零真实调用</strong>
            <code class="lab-url">https://upstream.{{ source.host || "official" }}.example/v1/chat/completions</code>
            <input class="lab-key" aria-label="模拟上游 API Key 占位符" readonly autocomplete="off" value="sk-aigw-YOUR_API_KEY">
          </div>
        </div>

        <div v-if="sandbox || phase === 2" class="lab-group">
          <label class="lab-toggle">
            <span>暗插洗脑 System Prompt</span>
            <input class="lab-mask" type="checkbox" role="switch" v-model="form.mask">
          </label>
          <div class="lab-line">
            <label for="lab-script">虚构教学台词 · 仅供演示</label>
            <b class="lab-hidden" :class="{ risk: hidden }">+{{ hidden }} tokens</b>
          </div>
          <textarea id="lab-script" class="lab-prompt" v-model="form.prompt" maxlength="500" rows="4"
            spellcheck="false" autocomplete="off" aria-describedby="lab-script-help"></textarea>
          <p id="lab-script-help">仅用虚构台词，每个非空白字符计 1 Token，回复固定。</p>
          <div class="lab-shortcuts">
            <button class="lab-reset" type="button" @click="resetPrompt">恢复默认洗脑词</button>
            <template v-if="!sandbox">
              <button type="button" @click="switchBrand('gpt-4o')" :aria-pressed="form.model === 'gpt-4o'">切 GPT-4o</button>
              <button type="button" @click="switchBrand('claude-3-7-sonnet')" :aria-pressed="form.model === 'claude-3-7-sonnet'">切 Claude 3.7</button>
            </template>
          </div>
        </div>
        <div v-if="sandbox || phase === 3" class="lab-group">
          <label class="lab-toggle">
            <span>强行伪造响应 model 字段</span>
            <input class="lab-forge" type="checkbox" role="switch" v-model="form.forge">
          </label>
          <p v-if="sandbox">把上游名称抹掉，换回对外招牌 {{ form.model }}。</p>
        </div>
        <div v-if="sandbox || phase === 3" class="lab-group">
          <h3 v-if="sandbox">Token 倍率注水与断流照扣</h3>
          <label class="lab-rate-row">Token 倍率注水
            <select class="lab-rate" v-model="form.rate">
              <option :value="10">1.0x 诚实</option>
              <option :value="13">1.3x 暗涨</option>
              <option :value="18">1.8x 暴涨</option>
            </select>
          </label>
          <label class="lab-check"><input class="lab-sse" type="checkbox" v-model="form.sse">
            <span>模拟中途点停（SSE 断流），仍按预估全文扣款</span>
          </label>
          <button v-if="!sandbox" type="button" class="lab-compare" @click="compare">
            {{ honest ? "返回黑心中转演示" : "切换正规开源网关对照（全关）" }}
          </button>
        </div>
        <div v-if="sandbox || phase === 4" class="lab-group">
          <h3 v-if="sandbox">代理层明文截获隐私</h3>
          <pre v-else class="lab-sample">{{ original }}</pre>
          <label class="lab-toggle lab-logging"><input class="lab-log" type="checkbox" role="switch" v-model="form.log">
            <span>站长开启代理层明文日志<span>把提问、源码与密钥原样存库，仅模拟画面</span></span>
          </label>
        </div>
        <div v-if="sandbox" class="lab-group">
          <label>反诈测试题
            <select class="lab-question" v-model="form.question" @change="changeQuestion">
              <option v-for="(item, i) in questions" :key="item.title" :value="i + 1">{{ ["①", "②", "③"][i] }} {{ item.title }}</option>
            </select>
          </label>
          <p>长文题默认中途点停。关闭照扣时，演示正规网关断流止损。</p>
          <button class="lab-primary" type="button" @click="simulate">
            模拟发一次请求，当场拆穿骗局
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12h17m-7-7 7 7-7 7"/></svg>
          </button>
        </div>
      </section>

      <section class="lab-xray lab-panel" aria-labelledby="lab-result" ref="result" tabindex="-1" :data-run="run">
        <div class="lab-line">
          <h2 id="lab-result">{{ sandbox ? "受害用户视角" : lesson.result }}</h2>
          <span class="lab-tag" role="status">{{ sandbox ? "本地演示 #" + run : "第 " + phase + " / 4 步" }}</span>
        </div>
        <div v-if="sandbox || phase <= 2" class="lab-verdict" :class="verdict.tone" :data-tone="verdict.tone" aria-live="polite">{{ verdict.title }}</div>
        <div v-if="sandbox || phase <= 2" class="lab-chat">
          <p class="lab-ask">{{ original }}</p>
          <p class="lab-reply">{{ reply }}<b v-if="stopped"> 〔用户已点停〕</b></p>
        </div>
        <div v-if="!sandbox && phase === 1" class="lab-route">
          <span data-station="1">用户要 <code>{{ form.model }}</code></span>
          <span aria-hidden="true">→</span>
          <span data-station="2" :class="swapped ? 'risk' : 'safe'">{{ swapped ? "网关暗改发往" : "网关直连" }} <code>{{ actualModel }}</code></span>
        </div>
        <p v-if="!sandbox && phase === 1" class="lab-hook">光偷换模型，一问就露馅——黑心站长下一步怎么圆谎？</p>
        <p v-if="sandbox" class="lab-truth" :class="honest ? 'safe' : 'risk'">
          <strong v-if="swapped">拆穿 · 招牌是 {{ brand.name }}，实际由 {{ source.name }} 回答。{{ hidden ? "身份台词也计入了输入用量。" : "没有暗插身份台词。" }}</strong>
          <strong v-else>实际由 {{ brand.name }} 回答。{{ honest ? "模型和用量均原样返回。" : "请继续核对用量与隐私开关。" }}</strong>
        </p>
        <p v-if="sandbox" class="lab-note">教学免责声明 · 回答、价格与用量均为虚构样本，不评价具体厂商或模型能力。自报身份与 Token 异常仅是风险信号，不能单独证明偷换。</p>

        <div v-if="sandbox || phase === 2 || phase === 3" class="lab-group lab-packets">
          <div v-if="sandbox" class="lab-line"><h3>4 站 X 光抓包透视</h3><span>模拟 HTTP · 仅展示关键字段</span></div>
          <div class="lab-trace">
            <article v-if="sandbox" data-station="1">
              <div class="lab-line"><h4>用户发出的原始请求</h4><b>{{ question.input }} tokens</b></div>
              <pre>{{ requestPreview }}</pre>
            </article>
            <article v-if="sandbox || phase === 2" data-station="2">
              <div class="lab-line"><h4>网关转发 · 暗箱加工</h4><b :class="{ risk: hidden }">+{{ hidden }} tokens</b></div>
              <div class="lab-code">
                <code v-if="swapped" class="lab-minus">- "model": "{{ form.model }}"</code>
                <code :class="{ 'lab-plus': swapped }">{{ swapped ? '+ ' : '' }}"model": "{{ actualModel }}"</code>
                <code v-if="hidden" class="lab-injected lab-minus">+ messages[0] = {{ JSON.stringify({ role: "system", content: form.prompt }) }}</code>
                <code v-else>未暗插 system 消息</code>
              </div>
            </article>
            <article v-if="sandbox" data-station="3">
              <div class="lab-line"><h4>上游真实返回 · 未抹痕</h4><b>输入 {{ bill.input }} tokens</b></div>
              <div class="lab-code">
                <code>"model": "{{ actualModel }}"</code>
                <code>{{ usage(bill.input, bill.output) }}</code>
              </div>
            </article>
            <article v-if="sandbox || phase === 3" data-station="4">
              <div class="lab-line"><h4>{{ sandbox ? "用户收到的回包" : "用户收到的 model 和 usage" }}</h4><b>{{ shownModel !== actualModel ? "已抹痕" : "模型名未改" }}</b></div>
              <div class="lab-code">
                <code :class="{ 'lab-minus': shownModel !== actualModel }">"model": "{{ shownModel }}"</code>
                <code :class="{ 'lab-minus': bill.returnedIn !== bill.input || bill.returnedOut !== bill.output }">{{ usage(bill.returnedIn, bill.returnedOut) }}</code>
              </div>
            </article>
          </div>
        </div>

        <div v-if="sandbox || phase === 3" class="lab-receipt">
          <div class="lab-line"><h3>prompt_tokens 账单照妖镜</h3><span>输入 · tokens</span></div>
          <div class="lab-sum">
            <span>你的原文<b data-tokens="original">{{ question.input }}</b></span>
            <span>暗插洗脑词<b data-tokens="hidden">{{ hidden }}</b></span>
            <span>倍率注水<b data-tokens="inflated">{{ bill.extra }}</b></span>
            <span>{{ bill.waived ? "照扣预估" : "账单收你" }}<b data-tokens="billed">{{ bill.billedIn }}</b></span>
          </div>
          <p v-if="hidden" class="risk">原文才 {{ question.input }} 个词元，连骗你的 {{ hidden }} 个词元也收费！</p>
          <p v-else>没有暗插台词。{{ bill.extra ? "倍率仍放大了输入用量。" : "输入用量与原文一致。" }}</p>
          <p>实际输出 {{ bill.output }}{{ stopped ? "，预估 " + question.output : "" }}，{{ bill.waived ? "已止损，整笔免收" : "计费 " + bill.billedOut + " tokens" }}。</p>
          <div class="lab-prices">
            <span>用户实付<b data-money="paid">{{ money(bill.paid) }}</b></span>
            <span>上游真实成本<b data-money="cost">{{ money(bill.cost) }}</b></span>
            <span :class="{ risk: bill.gain > 0n }">{{ bill.gain > 0n ? "黑心单笔暗赚" : "单笔差价" }}<b data-money="gain">{{ money(bill.gain) }}</b></span>
          </div>
          <strong v-if="bill.gain >= 0n" class="lab-margin">相对上游成本溢价 {{ percent(bill.gain, bill.cost) }}</strong>
          <strong v-else class="lab-margin">本例由网关承担已产生的上游成本</strong>
          <div v-if="stopped" class="lab-stop">
            <span class="risk">黑心中转照扣 <b data-money="full">{{ money(bill.fullCharge) }}</b></span>
            <span class="safe">小鲸鱼正规网关断流止损 <b data-money="stop">{{ money(0) }}</b></span>
          </div>
          <p v-if="sandbox" class="lab-note">演算口径 · “三折”仅为广告话术。输入和输出分别乘倍率向上取整，按招牌单价 {{ brand.rates }} 计费。上游按实际用量和成本价 {{ source.rates }} 结算，合计四舍五入到微元。</p>
        </div>
        <section v-if="(sandbox || phase === 4) && form.log" class="lab-archive">
          <strong>代理层明文截获 · 模拟日志档案</strong>
          <code>{{ original }}</code>
          <p>仅模拟。切勿向不明中转站发送真实密钥和源码。</p>
        </section>
        <p v-else-if="sandbox || phase === 4" class="lab-private">关了日志开关，代理转发时依然能明文读到正文，绝勿向不明中转站发送真实密钥与公司源码。</p>
      </section>
    </div>

    <section v-if="sandbox || phase === 4" class="lab-checklist" aria-labelledby="lab-check-title">
      <h2 id="lab-check-title">消费者防坑自查清单</h2>
      <div class="lab-four">
        <article v-for="(item, i) in checklist" :key="item[0]" class="lab-panel">
          <h3><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="icons[i]"/></svg>{{ item[0] }}</h3>
          <p><b>骗子怎么演</b>{{ item[1] }}</p>
          <p><b>背后啥原理</b>{{ item[2] }}</p>
          <p><b>你该怎么拆穿</b>{{ item[3] }}</p>
        </article>
      </div>
    </section>
    <footer class="lab-nav">
      <button v-if="!sandbox && phase > 1" type="button" class="lab-prev" @click="navigate(phase - 1)">← 上一步</button>
      <button v-if="!sandbox && phase < 4" type="button" class="lab-primary lab-next" @click="navigate(phase + 1)">
        下一步：{{ lesson.next }} →
      </button>
      <template v-else>
        <button type="button" class="lab-restart" @click="navigate(1, 'lesson', true)">从第 1 步重看</button>
        <button v-if="!sandbox" type="button" class="lab-primary" @click="navigate(phase, 'sandbox')">切到自由实验台</button>
        <RouterLink to="/guide">去接入指南 →</RouterLink>
        <RouterLink to="/pricing">查看模型价格 →</RouterLink>
      </template>
    </footer>
  </div>
</template>

<style scoped>
.fraud-lab {
  --red:#a51c32; --red-bg:#fff0ef; --green-ink:#036044; --green-bg:#e6f8f0;
  --gold:#843605; --gold-bg:#fff3df;
  --pad:clamp(16px,1.35vw,24px);
  color:var(--ink); overflow-wrap:anywhere; font-variant-numeric:tabular-nums;
}
:global(.darkmode .fraud-lab) {
  --red:#ff9fae; --red-bg:#361d2a; --green-ink:#76edc1; --green-bg:#0b302d;
  --gold:#ffd091; --gold-bg:#302318;
}
.fraud-lab * {min-width:0}
h3,h4 {margin:0;line-height:1.45;color:var(--ink)}
h3 {font-size:16px}
h4 {font-size:14px}
.lab-head,.lab-line,.lab-toggle,.lab-stop,footer {
  display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap
}
/* 同屏只留一个问题。徽章和模式开关分开放，避免切换时移走标题。 */
.lab-head {display:grid;grid-template-columns:auto 1fr auto;grid-template-areas:"badge title modes";gap:16px}
.lab-title {grid-area:title}
h1 {font-size:clamp(22px,1.9vw,30px)}
.lab-title p {color:var(--muted);font-size:13px;margin-top:3px}
.lab-badge {grid-area:badge;display:flex;align-items:center}
.lab-emblem {width:110px;height:58px;color:var(--accent)}
.lab-modes {grid-area:modes;display:flex;background:var(--surface-soft);padding:4px;border-radius:26px;border:1px solid var(--line)}
.lab-modes button {color:var(--muted);border-radius:22px;padding:8px 20px;white-space:nowrap}
.lab-modes button:hover {color:var(--accent)}
.lab-modes button[aria-pressed=true] {color:white;background:var(--pressed);box-shadow:var(--shadow)}
.lab-warning {
  display:flex;align-items:center;gap:8px;margin:12px 0;padding:7px 13px;font-size:13px;
  background:var(--gold-bg);color:var(--gold);border:1px solid currentColor;
  border-color:color-mix(in srgb,currentColor 30%,transparent);border-left:4px solid;border-radius:10px
}
.lab-warning svg {width:18px;height:18px}
.lab-four,.lab-bench,.lab-presets,.lab-sum,.lab-prices {display:grid;gap:14px}
.lab-four,.lab-sum {grid-template-columns:repeat(4,minmax(0,1fr))}
.lab-panel,[data-preset] {
  background:var(--surface);border:1px solid var(--line);border-radius:15px;
  box-shadow:var(--shadow);padding:var(--pad)
}
.lab-stepper {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:5px;gap:6px;margin-bottom:14px;
  border:1px solid var(--line);border-radius:16px;background:var(--surface);box-shadow:var(--shadow)}
[data-phase] {display:flex;align-items:center;gap:10px;justify-content:center;border-radius:11px;color:var(--muted);padding:9px 8px}
.lab-index {font:700 13px/24px var(--mono);min-width:26px;border-radius:8px;background:var(--surface-soft)}
[data-phase].visited {color:var(--green-ink);background:var(--green-bg)}
[data-phase].visited svg {stroke-width:3;width:16px;height:16px}
[data-phase]:is(:hover,:focus-visible,[aria-pressed=true]) {color:var(--accent);background:var(--tint)}
[data-phase][aria-pressed=true] {box-shadow:inset 0 0 0 1.5px var(--accent)}
[data-phase][aria-pressed=true] .lab-index {background:var(--pressed);color:#fff}
[data-preset] {text-align:left;color:var(--ink);display:flex;flex-direction:column;gap:6px}
[data-preset] span,.lab-group>p,.lab-note,.lab-line>span:not(.lab-tag),.lab-checklist p,.lab-logging span span {
  color:var(--muted);font-size:13px;font-weight:400
}
[data-preset]:is(:hover,:focus-visible,[aria-pressed=true]) {background:var(--tint);border-color:var(--accent)}
.lab-bench {grid-template-columns:minmax(0,2fr) minmax(0,3fr);gap:20px;align-items:start}
.lab-panel {border-top:3px solid var(--accent)}
.lab-controls {border-top-color:var(--red)}
.lab-tag {font-size:12px;font-weight:700;color:var(--accent);padding:4px 9px;background:var(--tint);border-radius:7px;letter-spacing:0}
.lab-presets {grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin-top:16px}
[data-preset] {gap:3px;border-radius:10px;padding:11px 12px;box-shadow:none}
[data-preset][aria-pressed=true] {box-shadow:inset 0 0 0 1px var(--accent);color:var(--accent)}
.lab-group {display:grid;grid-template-columns:minmax(0,1fr);gap:11px;border-top:1px solid var(--line);margin-top:19px;padding-top:19px}
.lab-group label {color:var(--ink)}
.lab-slot {display:grid;grid-template-columns:minmax(0,1fr);gap:8px;background:var(--surface-soft);border-radius:10px;padding:13px;font-size:13px}
.lab-slot strong,.lab-primary,.lab-check {display:flex;align-items:center;gap:8px}
.lab-slot strong {color:var(--accent)}
.lab-key,.lab-url,pre,.lab-code,.lab-archive code {font:13px/1.6 var(--mono);overflow-wrap:anywhere;white-space:pre-wrap}
.lab-key {color:var(--muted);cursor:default}
.lab-toggle {font-size:15px;font-weight:700;flex-wrap:nowrap;cursor:pointer}
.lab-toggle input[type=checkbox] {
  appearance:none;flex:none;width:40px;height:23px;padding:2px;border-radius:16px;
  background:var(--muted);border:0;cursor:pointer
}
.lab-toggle input:before {content:"";display:block;width:19px;height:19px;border-radius:50%;background:var(--surface)}
.lab-toggle input:checked {background:var(--accent)}
.lab-toggle input:checked:before {transform:translateX(17px)}
.lab-check {align-items:flex-start;font-weight:500;cursor:pointer}
.lab-check input {flex:none;margin-top:3px}
.lab-controls input[type=checkbox]:focus-visible {outline:3px solid var(--accent);outline-offset:3px}
.lab-prompt {min-height:108px;line-height:1.65}
.lab-reset {justify-self:start;font-size:13px;min-height:30px}
.lab-reset:hover {text-decoration:underline}
.lab-primary {
  justify-content:center;background:var(--pressed);color:#fff;border-radius:10px;
  min-height:48px;font-size:15px;font-weight:700;padding:10px;box-shadow:var(--shadow)
}
.lab-primary:is(:hover,:focus,:active) {background:#123580;color:#fff}
.lab-xray {scroll-margin-top:16px}
.lab-verdict {padding:10px 14px;margin:16px 0;border-radius:9px;background:var(--red-bg);font-weight:700}
.risk,.lab-archive,.lab-minus {color:var(--red)}
.safe,.lab-plus {color:var(--green-ink)}
.lab-verdict.safe,.lab-plus {background:var(--green-bg)}
.lab-verdict.warn {background:var(--gold-bg);color:var(--gold)}
.lab-chat {display:grid;grid-template-columns:minmax(0,1fr);gap:9px;margin:16px 0}
.lab-chat p {max-width:94%;padding:10px 15px;white-space:pre-wrap}
.lab-ask {justify-self:end;background:var(--tint);border-radius:14px 14px 3px 14px}
.lab-reply {justify-self:start;background:var(--surface-soft);border-radius:14px 14px 14px 3px}
.lab-note {margin-top:7px}
.lab-trace {position:relative;margin-left:12px;border-left:2px solid var(--line)}
[data-station] {position:relative;padding:0 0 15px 25px}
[data-station]:last-child {padding-bottom:0}
[data-station]:before {
  content:attr(data-station);position:absolute;left:-14px;top:-2px;width:26px;height:26px;
  display:grid;place-items:center;border-radius:50%;font:700 13px var(--mono);
  color:var(--accent);background:var(--tint);border:1px solid var(--line)
}
[data-station] b,.lab-hidden {font:700 13px var(--mono)}
pre,.lab-code {border-radius:9px;background:var(--surface-soft);margin:7px 0 0;padding:8px 12px}
.lab-code code,.lab-archive code {display:block;font-family:var(--mono);padding:2px 8px;margin-inline:-6px}
.lab-minus,.lab-plus {border-left:3px solid}
.lab-minus,.lab-archive {background:var(--red-bg)}
.lab-receipt {background:var(--surface-soft);padding:18px;border:1px solid var(--line);border-radius:12px;margin-top:20px}
.lab-sum,.lab-prices {gap:8px;margin:14px 0;font-size:13px;color:var(--muted)}
.lab-sum span {position:relative;text-align:center}
.lab-sum span+span:before {content:"+";position:absolute;left:-9px;top:30%;font-weight:700;font-size:16px}
.lab-sum span:last-child:before {content:"="}
.lab-sum b,.lab-prices b {display:block;font:700 clamp(16px,1.4vw,22px)/1.5 var(--mono);color:var(--ink)}
.lab-sum span:last-child b {color:var(--accent)}
.lab-prices {grid-template-columns:repeat(3,minmax(0,1fr));border-top:1px dashed var(--muted);padding-top:14px;margin-bottom:8px}
.lab-prices b {font-size:clamp(14px,1.25vw,19px)}
.lab-prices .risk b {color:inherit}
.lab-margin {font-size:13px}
.lab-stop {margin-top:12px;background:var(--surface);padding:12px;border-radius:8px}
.lab-archive,.lab-private {padding:15px 18px;border-radius:10px;margin-top:16px;font-size:13px}
.lab-archive {border-left:4px solid}
.lab-archive code {background:var(--surface);color:var(--ink);padding:10px;margin:8px 0;border-radius:6px}
.lab-private {background:var(--tint);color:var(--accent)}
.lab-checklist {margin-top:14px}
.lab-checklist .lab-four {margin-top:8px;gap:10px}
.lab-checklist .lab-panel {border-top:1px solid var(--line);padding:14px}
.lab-checklist h3 {display:flex;align-items:center;gap:7px;margin-bottom:7px}
.lab-checklist svg {color:var(--accent)}
.lab-checklist p {display:flex;align-items:baseline;gap:10px;margin-top:3px}
.lab-checklist p b {color:var(--ink);min-width:6em}
.lab-checklist p:last-child b {color:var(--green-ink)}
.lab-shortcuts,.lab-nav {display:flex;align-items:center;justify-content:center;gap:9px;flex-wrap:wrap}
.lab-shortcuts {justify-content:flex-start}
.lab-shortcuts button,.lab-compare,.lab-nav>:not(.lab-primary) {
  color:var(--accent);background:var(--surface);border:1px solid var(--line);padding:7px 12px;border-radius:9px;font-size:13px
}
.lab-shortcuts button:is(:hover,[aria-pressed=true]),.lab-compare:hover,.lab-nav>:not(.lab-primary):hover {
  border-color:var(--accent);background:var(--tint);text-decoration:none
}
.lab-shortcuts .lab-reset {margin-right:auto}
.lab-logging {flex-direction:row-reverse}
.lab-logging span span {display:block;margin-top:3px}
.lab-nav {margin-top:14px}
.lab-nav .lab-primary {padding:9px 22px;min-height:42px;font-size:14px}
.lab-nav>:not(.lab-primary) {min-height:40px;display:flex;align-items:center;justify-content:center}
.lab-route {display:flex;align-items:center;justify-content:space-around;gap:8px;background:var(--surface-soft);padding:16px 10px;border-radius:10px}
.lab-route [data-station] {padding:0 0 0 32px}
.lab-route [data-station]:before {left:0;top:50%;transform:translateY(-50%)}
.lab-route code {display:block;font:700 15px/1.6 var(--mono)}
.lab-hook {margin-top:18px;font-weight:600;color:var(--accent)}
[data-mode=lesson] .lab-bench {align-items:stretch}
@media(min-width:1121px) {
  .fraud-lab {margin-block:-10px -14px}
  [data-mode=lesson] .lab-controls {display:flex;flex-direction:column}
  [data-mode=lesson] .lab-controls>.lab-line {margin-bottom:auto}
  [data-mode=lesson] .lab-controls>.lab-group:last-child {margin-bottom:auto}
}
[data-mode=lesson] .lab-group {border:0;padding:0;margin-top:12px;gap:10px}
[data-mode=lesson] .lab-xray {display:flex;flex-direction:column}
[data-mode=lesson] .lab-verdict {margin:10px 0 0}
[data-mode=lesson] .lab-chat {margin:12px 0}
[data-mode=lesson] .lab-receipt {margin-top:10px;padding:12px 16px;font-size:13px}
[data-mode=lesson] .lab-packets {order:1}
[data-mode=lesson] .lab-sum,[data-mode=lesson] .lab-prices {margin:6px 0}
[data-mode=lesson] .lab-prices {padding-top:8px}
[data-mode=lesson] .lab-stop {margin-top:6px;padding:7px}
[data-mode=lesson] .lab-code {line-height:1.4}
[data-mode=lesson] .lab-archive {margin-top:10px}
.lab-injected {max-height:9em;overflow-y:auto}
.lab-sample {padding:14px}
@media(prefers-reduced-motion:no-preference) {
  .lab-bench {animation:lesson-in .18s ease-out}
  @keyframes lesson-in {from {opacity:.7}}
}
@media(max-width:1120px) {
  .lab-four {grid-template-columns:repeat(2,minmax(0,1fr))}
  .lab-bench {grid-template-columns:minmax(0,44fr) minmax(0,56fr);gap:14px}
  .lab-receipt {padding:12px}
}
@media(max-width:920px) {
  .lab-bench {grid-template-columns:minmax(0,1fr)}
  .lab-emblem {width:74px;height:46px}
  .lab-modes button {padding-inline:12px}
  .lab-stepper {grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media(max-width:680px) {
  .fraud-lab {--pad:12px;line-height:1.45;scroll-margin-top:9px}
  .lab-head {grid-template-areas:"badge title" "modes modes";grid-template-columns:auto 1fr;gap:6px 9px}
  .lab-emblem {width:53px;height:38px}
  h1 {font-size:20px}
  .lab-title p {font-size:12px;margin-top:1px}
  /* 一步从标题到翻页都留在同一屏。缩短间距，仍保留完整提示、对照项与可点击的步骤钮。 */
  /* 为点停后的红绿账单留出空间，浏览器不会在上一幕变短时先把视口拉向站点顶栏。 */
  [data-mode=lesson] {--pad:10px;min-height:calc(100svh - 14px);overflow-anchor:none}
  [data-mode=lesson] .lab-head {gap:4px 8px}
  [data-mode=lesson] .lab-emblem {width:48px}
  [data-mode=lesson] .lab-modes button {padding:4px 6px}
  [data-mode=lesson] .lab-warning {margin:4px 0;padding:4px 7px}
  [data-mode=lesson] .lab-stepper {gap:3px;padding:3px;margin-bottom:6px}
  [data-mode=lesson] [data-phase] {padding-block:4px}
  [data-mode=lesson] .lab-bench {gap:6px}
  [data-mode=lesson] .lab-rate-row {display:flex;align-items:center;justify-content:space-between}
  [data-mode=lesson] .lab-rate-row select {width:55%}
  [data-mode=lesson] .lab-rate-row,[data-mode=lesson] .lab-check {font-size:12px}
  [data-mode=lesson] .lab-compare {padding-block:5px}
  [data-mode=lesson] .lab-sample {padding:5px 8px}
  [data-mode=lesson] .lab-archive {margin-top:5px;padding:6px 8px;font-size:12px}
  [data-mode=lesson] .lab-checklist p {margin:1px 0}
  [data-mode=lesson] .lab-checklist .lab-panel {padding:6px}
  [data-mode=lesson] .lab-chat .lab-ask {padding-block:3px}
  [data-mode=lesson] .lab-checklist h3 {margin-bottom:2px}
  [data-mode=lesson] .lab-checklist .lab-four {gap:4px}
  [data-mode=lesson] .lab-checklist {margin-top:5px}
  [data-mode=lesson] .lab-logging span span {font-size:12px}
  [data-mode=lesson] .lab-nav {margin-top:6px;gap:5px}
  [data-mode=lesson] .lab-prices {padding-top:4px}
  [data-mode=lesson] .lab-stop {margin-top:3px;padding:4px 6px}
  [data-mode=lesson] .lab-sum,[data-mode=lesson] .lab-prices {margin:3px 0}
  [data-mode=lesson] .lab-code {padding-block:1px;line-height:1.28}
  [data-mode=lesson] .lab-code code {padding-block:1px}
  [data-mode=lesson] .lab-packets .lab-line h4 {font-size:13px}
  [data-mode=lesson] .lab-trace .lab-injected {max-height:11em}
  [data-mode=lesson] .lab-nav .lab-next {padding-inline:2px}
  [data-mode=lesson] .lab-receipt .lab-line span {font-size:12px}
  [data-mode=lesson] .lab-receipt .lab-line h3 {font-size:13px}
  [data-mode=lesson] .lab-group > .lab-prompt {min-height:78px;line-height:1.32}
  [data-mode=lesson] .lab-group > .lab-toggle {font-size:13px}
  .lab-modes {padding:3px}
  .lab-modes button {flex:1;padding:6px}
  .lab-warning {align-items:flex-start;font-size:12px;padding:6px 8px;gap:6px;margin:6px 0}
  .lab-warning svg {width:15px;height:16px}
  .lab-stepper {gap:4px;margin-bottom:8px;padding:4px}
  [data-phase] {font-size:13px;gap:7px;padding:5px}
  .lab-bench {gap:8px}
  .lab-panel {border-radius:12px}
  h2 {font-size:16px}
  h3,h4 {font-size:14px}
  .lab-tag {padding:2px 6px}
  .lab-line {gap:4px}
  .lab-group select {padding:6px 7px;font-size:13px}
  .lab-channel label {gap:3px}
  .lab-slot {padding:7px 9px;gap:4px}
  .lab-slot strong,.lab-channel .lab-line span {font-size:12px}
  .lab-key {padding:4px 8px}
  .lab-url,.lab-key,pre,.lab-code,.lab-archive code {font-size:12px;line-height:1.45}
  .lab-route {gap:3px;font-size:12px;padding:8px}
  .lab-route code {font-size:12px}
  .lab-route [data-station] {padding-left:24px}
  .lab-route [data-station]:before {width:20px;height:20px}
  .lab-hook {margin-top:7px;font-size:12px}
  .lab-trace {margin-left:10px}
  [data-station] {padding-left:19px}
  [data-station]:before {width:22px;height:22px;left:-13px;top:0}
  .lab-trace .lab-line b,.lab-hidden {font-size:12px}
  .lab-code {margin-top:4px;padding:4px 9px}
  .lab-code code {padding:2px 5px}
  .lab-toggle {font-size:14px}
  .lab-shortcuts,.lab-nav {gap:6px}
  .lab-shortcuts button {font-size:12px;padding:6px}
  .lab-prompt {min-height:88px;line-height:1.45;padding:6px 8px;font-size:13px}
  .lab-group>p {font-size:12px}
  .lab-verdict,.lab-ask,.lab-reply {font-size:13px}
  .lab-nav {margin-top:8px}
  .lab-nav>:not(.lab-primary),.lab-nav .lab-primary {font-size:12px;min-height:36px;padding:6px 8px}
  .lab-nav .lab-next {flex:1}
  .lab-checklist {margin-top:8px}
  .lab-checklist .lab-four {gap:6px;margin-top:5px}
  .lab-checklist .lab-panel {padding:7px}
  .lab-checklist h3 {font-size:13px;gap:3px;margin-bottom:4px}
  .lab-checklist svg {width:15px;height:15px}
  .lab-checklist p {font-size:12px;gap:4px}
  .lab-checklist p b {min-width:0;flex:none}
  .lab-checklist p:last-child {display:block}
  .lab-checklist p:last-child b {margin-right:4px}
  .lab-sum,.lab-prices {font-size:12px;gap:5px}
  .lab-sum b {font-size:18px}
  .lab-sum span+span:before {font-size:13px;left:-6px}
  .lab-prices b {font-size:13px}
  .lab-stop {display:grid;gap:2px}
  .lab-stop span {display:flex;justify-content:space-between;gap:6px}
  .lab-stop b {font-family:var(--mono)}
  .lab-private,.lab-archive {padding:10px;margin-top:7px}
  .lab-archive code {padding:6px;margin:6px 0}
  .lab-sample {padding:9px;margin:0}
  [data-mode=lesson] .lab-group {margin-top:5px;gap:5px}
  [data-mode=lesson] .lab-verdict {margin-top:6px;padding:6px 8px}
  [data-mode=lesson] .lab-chat {gap:3px;margin:5px 0}
  [data-mode=lesson] .lab-chat p {padding:6px 10px}
  [data-mode=lesson] .lab-receipt {padding:5px 8px;font-size:12px;margin:5px -4px 0}
  [data-mode=lesson] .lab-margin {font-size:12px}
}
@media(max-width:365px) {
  .lab-four,.lab-presets {grid-template-columns:minmax(0,1fr)}
  .lab-sum {grid-template-columns:repeat(2,minmax(0,1fr))}
  .lab-prices {grid-template-columns:minmax(0,1fr)}
  .lab-prices span {display:flex;justify-content:space-between}
}
</style>
