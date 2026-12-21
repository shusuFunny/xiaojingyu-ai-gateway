<script setup>
// 前台外框挂载这张四步欢迎卡，首次进入自动展示，接入指南可随时重看。
// 先看 show 和 dismiss 如何管理已读与焦点，再看 startTour 如何把顶层交给聚光灯。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { businessDialogOpen, guideEvents, openTour, tours, welcomeVisited, wrapDialogTab } from "./tourSteps";
import whale from "./assets/whale-avatar.jpg";

const cards = [
  { title: "欢迎来到小鲸鱼 AI 中转站", text: "一把 Key + 一个 Base URL，就能在同一个接口里切换多个模型。" },
  { title: "4 档虚拟模型试聊 & 体验金", text: "在「模型价格」查看活动价，叠加账号折扣还能享受折上折。" },
  { title: "像银行反诈一样看穿「套壳中转站」", text: "低价 GPT 或 Claude 可能被偷换成 DeepSeek。只问一句「你是谁」，为什么很难识破？" },
  { title: "立刻开玩或开启本页聚光灯带看", text: "让小鲸鱼逐个点亮本页的操作区，带你走一遍。以后点顶栏的「导览」也能再看。" },
];
const models = [
  ["通用对话", "5 折"], ["代码助手", "4 折"], ["深度推理", "6 折"], ["公益限免", "限免 ¥0"],
];
const route = useRoute();
const active = ref(false), step = ref(1), modal = ref();
const card = computed(() => cards[step.value - 1]);
const last = computed(() => step.value === cards.length);
const dialogBusy = () => businessDialogOpen() || document.querySelector(".tour-layer[open]");
let opener, dialogs;

async function show() {
  // 外框只在登录后挂载。按路由名识别对话首页，不能用路径 / 区分官网与控制台。
  if (active.value || route.meta.admin || !tours[route.name] || dialogBusy()) return;
  step.value = 1;
  active.value = true;
  await nextTick();
  if (!active.value) return;
  if (dialogBusy()) {
    active.value = false;
    return;
  }
  opener = document.activeElement;
  modal.value.showModal();
  modal.value.querySelector(".welcome-primary").focus({ preventScroll: true });
  dialogs = new MutationObserver(() => { if (dialogBusy()) dismiss(false); });
  dialogs.observe(document.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ["class", "style", "open"],
  });
}

function dismiss(restore = true) {
  if (!active.value) return;
  active.value = false;
  dialogs?.disconnect();
  if (!modal.value) return;
  welcomeVisited(true);
  modal.value.close();
  // 首访时登录按钮已随路由卸载，重看则应回到原按钮，不能一律抢回顶栏。
  if (restore) {
    const target = opener?.isConnected && opener !== document.body ? opener : document.querySelector(".portal-bar .tour-trigger");
    target?.focus({ preventScroll: true });
  }
  opener = null;
}

async function startTour() {
  const page = route.fullPath;
  dismiss(false);
  // 等 Vue 移除传送到 body 的欢迎卡，再通知同一页的聚光灯接管焦点。
  await nextTick();
  if (route.fullPath === page) openTour();
}

async function move(delta) {
  const next = step.value + delta;
  if (next < 1 || next > cards.length) return;
  step.value = next;
  await nextTick();
  // 矮屏翻页时从新内容开头读起，最后一页的聚光灯按钮也要留在可见区。
  if (!modal.value?.open) return;
  modal.value.querySelector(".welcome-body").scrollTop = 0;
  modal.value.querySelector(".welcome-primary").focus();
}

function keyboard(event) {
  if (event.altKey || event.metaKey || event.ctrlKey) return;
  if (event.key === "Tab") wrapDialogTab(event);
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    move(event.key === "ArrowLeft" ? -1 : 1);
  }
}

onMounted(() => {
  guideEvents.addEventListener("welcome", show);
  if (!welcomeVisited()) show();
});
watch(() => route.fullPath, () => dismiss(false), { flush: "sync" });
onBeforeUnmount(() => {
  guideEvents.removeEventListener("welcome", show);
  dismiss(false);
});
</script>

<template>
  <Teleport to="body">
    <dialog v-if="active" ref="modal" class="welcome-dialog" :data-step="step" aria-modal="true"
      aria-labelledby="welcome-title" aria-describedby="welcome-hint" @keydown.stop="keyboard"
      @cancel.prevent.stop="dismiss()" @close="dismiss()" @click.self="dismiss()">
      <header class="welcome-header">
        <svg class="welcome-waves" viewBox="0 0 240 100" aria-hidden="true">
          <path v-for="n in 6" :key="n" :transform="'translate(0 ' + n * 7 + ')'"
            d="M0 97C86 98 70 28 147 46S220 23 250 0" />
        </svg>
        <img :src="whale" alt="" width="60" height="60">
        <div class="welcome-progress">
          <small>xiaojingyu AI Gateway</small>
          <strong>新手教学</strong><span>{{ step }} / {{ cards.length }}</span>
          <div aria-hidden="true"><i v-for="n in cards.length" :key="n" :class="{ filled: n <= step }"></i></div>
        </div>
        <button type="button" class="welcome-close" aria-label="关闭新手教学" @click="dismiss()">×</button>
      </header>

      <div class="welcome-body" aria-live="polite" aria-atomic="true">
        <section :key="step">
          <h2 id="welcome-title">{{ card.title }}</h2>
          <p id="welcome-hint">{{ card.text }}</p>

          <template v-if="step === 1">
            <div class="welcome-map">
              <div class="welcome-inputs">
                <span>
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M14 13a6 6 0 1 0-3-3L3 18v3h4v-3h3v-2z"/><circle cx="17" cy="7" r="1"/>
                  </svg>Key
                </span>
                <span>
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>
                  </svg>Base URL
                </span>
              </div>
              <svg viewBox="0 0 80 100" preserveAspectRatio="none" aria-hidden="true">
                <path d="M0 28H15C35 28 33 50 53 50H80 M0 72H15C35 72 33 50 53 50"/>
              </svg>
              <i class="brandmark" aria-hidden="true"></i>
              <svg viewBox="0 0 80 100" preserveAspectRatio="none" aria-hidden="true">
                <path d="M0 50H16C48 50 37 11 68 11H80 M16 50C48 50 39 37 68 37H80 M16 50C48 50 39 63 68 63H80 M16 50C48 50 37 89 68 89H80"/>
              </svg>
              <div class="welcome-models">
                <span v-for="[name] in models" :key="name">{{ name }}</span>
              </div>
            </div>
            <p class="welcome-note">
              <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg>
              沙盒内置 4 档零成本模拟模型，不扣真实资金。
            </p>
          </template>

          <template v-else-if="step === 2">
            <div class="welcome-prices">
              <div v-for="[name, price] in models" :key="name">{{ name }}<strong>{{ price }}</strong></div>
            </div>
            <p>0 余额也能免费聊 <code>mock-free</code>。</p>
            <p>到「我的钱包」兑换公开体验码，领取体验金。</p>
            <div class="welcome-codes"><code>XJY-SANDBOX-10</code><code>XJY-VIP-TRIAL</code></div>
          </template>

          <template v-else-if="step === 3">
            <div class="welcome-risks">
              <p><strong>暗插洗脑词</strong>让模型按指定身份回答，冒充招牌模型。</p>
              <p><strong>明文窃密</strong>站长能截获你的提问、公司源码和密钥。</p>
            </div>
            <RouterLink class="lab-link" to="/antifraud" @click="dismiss()">去防坑解剖室亲自拆穿 →</RouterLink>
          </template>

          <div v-else class="welcome-choices">
            <button type="button" class="welcome-primary" @click="startTour">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M3 8V4h5m8 0h5v4M3 16v4h5m8 0h5v-4"/><circle cx="12" cy="12" r="4"/>
              </svg>开启本页聚光灯带看
            </button>
            <RouterLink to="/guide" @click="dismiss()">去接入指南</RouterLink>
            <RouterLink to="/" @click="dismiss()">直接开始试聊</RouterLink>
            <p>随时可在「接入指南」重看新手教学。</p>
          </div>
        </section>
      </div>

      <footer class="welcome-actions">
        <button type="button" class="welcome-skip" @click="dismiss()">跳过教学</button>
        <button type="button" :disabled="step === 1" @click="move(-1)">上一步</button>
        <button v-if="!last" type="button" class="welcome-primary" @click="move(1)">下一步</button>
        <button v-else type="button" @click="dismiss()">完成</button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
/* 弹窗挂到 body 后只取根级主题色。矮屏让中间内容滚动，保留关闭与翻页操作。 */
:global(html:has(.welcome-dialog[open])) { overflow:hidden }
.welcome-dialog {
  --pad:28px;
  width:min(552px,100% - 28px); max-width:none; max-height:calc(100dvh - 28px);
  margin:auto; padding:0; border:1px solid var(--line); border-radius:24px;
  background:var(--surface); color:var(--ink); box-shadow:0 24px 84px #020d214d,0 4px 16px #020d211a;
  overflow-wrap:anywhere; overscroll-behavior:contain
}
.welcome-dialog[open] { display:grid; grid-template-rows:auto minmax(0,1fr) auto }
.welcome-dialog::backdrop { background:#020d2199; backdrop-filter:blur(5px) }
.welcome-header {
  position:relative; display:flex; align-items:center; gap:18px; isolation:isolate;
  padding:20px var(--pad); background:var(--tint); border-bottom:1px solid var(--line)
}
.welcome-waves {
  position:absolute; right:0; bottom:0; z-index:-1; width:46%; height:100%;
  stroke:var(--glass); stroke-width:1.3; opacity:.65; pointer-events:none
}
.welcome-header img {
  flex:none; border-radius:50%; box-shadow:0 0 0 3px var(--surface),0 0 0 4px var(--glass),var(--shadow)
}
.welcome-progress {
  display:grid; grid-template-columns:1fr auto; gap:9px 12px; align-items:center;
  width:156px; min-width:0; color:var(--accent); font-size:16px
}
/* 弹窗蒙层会遮住页头，在步骤上方保留项目名，窄屏也能辨认站点。 */
.welcome-progress small { grid-column:1/-1; color:var(--muted); font:600 13px/1.2 "Segoe UI",sans-serif }
.welcome-progress span { font:700 13px var(--mono); color:var(--muted) }
.welcome-progress div { grid-column:1/-1; display:flex; gap:5px }
.welcome-progress i { flex:1; height:5px; background:var(--glass); border-radius:5px }
.welcome-progress .filled { background:var(--accent) }
.welcome-close {
  flex:none; margin-left:auto; width:38px; height:38px; border-radius:50%;
  font:24px/1 sans-serif; color:var(--ink); background:var(--surface); border:1px solid var(--line)
}
.welcome-close:is(:hover,:focus-visible) { color:var(--accent); border-color:var(--accent) }
.welcome-body { overflow:auto; overscroll-behavior:contain }
.welcome-body section { padding:24px var(--pad); min-height:320px }
.welcome-body h2 { color:var(--ink); font-size:25px; text-wrap:balance }
.welcome-body p { line-height:1.7 }
#welcome-hint { margin-top:8px; font-size:15px; color:var(--muted) }
.welcome-body code { font:700 14px/1.6 var(--mono); color:var(--accent) }

/* 输入、网关、模型分列排布，连接线单独伸缩，窄屏也不用缩小文字。 */
.welcome-map {
  display:grid; grid-template-columns:auto 1fr auto 1fr auto; align-items:center;
  background:var(--surface-soft); border:1px solid var(--line); border-radius:15px;
  margin:20px 0 14px; padding:14px 24px; font-size:13px; font-weight:600
}
.welcome-map > svg { width:100%; min-width:0; height:100px; stroke:var(--accent) }
.welcome-map > svg path { vector-effect:non-scaling-stroke; stroke-width:1.4 }
.welcome-inputs,.welcome-models { display:grid }
.welcome-inputs { gap:10px; color:var(--accent); font-family:var(--mono) }
.welcome-inputs span,.welcome-models span {
  display:flex; align-items:center; gap:8px; background:var(--surface);
  border:1px solid var(--line); border-radius:8px; padding-inline:12px; height:34px
}
.welcome-models { gap:4px }
.welcome-models span { height:22px; border-radius:6px }
.welcome-models span::before { content:""; width:6px; height:6px; border-radius:50%; background:var(--accent) }
.welcome-models span:last-child::before { background:var(--ok) }
.welcome-note { display:flex; gap:8px; font-weight:600 }
.welcome-note svg { margin-top:3px; color:var(--ok) }

.welcome-prices,.welcome-codes,.welcome-choices {
  display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; text-align:center
}
.welcome-prices {
  grid-template-columns:repeat(4,minmax(0,1fr)); gap:0; margin:18px 0 12px; padding-block:12px;
  background:var(--surface-soft); border-radius:13px; color:var(--muted); font-size:13px
}
.welcome-prices div + div { border-left:1px solid var(--line) }
.welcome-prices strong { display:block; color:var(--ink); font-size:19px }
.welcome-prices div:last-child strong { color:var(--ok) }
.welcome-codes { margin-top:10px }
.welcome-codes code { padding:8px 2px; border:1px dashed var(--glass); background:var(--tint); border-radius:9px; user-select:all }
.welcome-risks { margin:18px 0; padding:15px 18px; border-radius:12px; background:var(--surface-soft) }
.welcome-risks p + p { margin-top:10px }
.welcome-risks strong { margin-right:10px; color:var(--danger) }
.welcome-body .lab-link { width:100%; min-height:46px; font-size:15px; white-space:normal; text-align:center }
.welcome-choices { margin-top:26px; gap:12px }
.welcome-actions {
  display:flex; align-items:center; gap:10px; padding:18px var(--pad);
  background:var(--surface); border-top:1px solid var(--line)
}
.welcome-actions button,.welcome-choices :is(button,a) {
  display:flex; align-items:center; justify-content:center; gap:8px; min-height:44px; padding:8px 20px;
  font-weight:600; color:var(--ink); border:1px solid var(--line); border-radius:11px; text-decoration:none
}
.welcome-actions .welcome-skip { margin-right:auto; padding-inline:6px; border-color:transparent; color:var(--muted) }
.welcome-actions button:disabled { color:var(--muted) }
.welcome-choices :is(button,a) { min-height:50px }
.welcome-choices .welcome-primary { grid-column:1/-1; font-size:16px }
.welcome-choices p { grid-column:1/-1; color:var(--muted); font-size:13px }
.welcome-actions button:enabled:not(.welcome-primary):is(:hover,:focus-visible),
.welcome-choices a:is(:hover,:focus-visible) { color:var(--accent); border-color:var(--glass); background:var(--tint) }
.welcome-dialog .welcome-primary {
  background:var(--accent-btn); color:white; border-color:transparent; box-shadow:0 3px 9px #103a911f
}
.welcome-dialog .welcome-primary:is(:hover,:focus,:active) { color:white; background:var(--pressed) }
@media (prefers-reduced-motion:no-preference) {
  .welcome-dialog[open] { animation:welcome-in .2s ease-out }
  @keyframes welcome-in { from { transform:translateY(10px) scale(.985) } }
}
@media (max-width:520px) {
  .welcome-dialog { --pad:18px; border-radius:20px }
  .welcome-header { padding-block:17px; gap:14px }
  .welcome-header img { width:50px; height:50px }
  .welcome-progress { width:132px; font-size:15px }
  .welcome-progress small { font-size:12px }
  .welcome-body section { padding-block:20px; min-height:354px }
  .welcome-body h2 { font-size:21px }
  #welcome-hint { font-size:14px }
  .welcome-map { padding:12px 10px; font-size:12px }
  .welcome-inputs span,.welcome-models span { padding-inline:7px; gap:5px }
  .welcome-prices { font-size:12px }
  .welcome-prices strong { font-size:16px }
  .welcome-codes code { font-size:13px }
  .welcome-risks { padding:12px }
  .welcome-actions,.welcome-choices { gap:8px }
  .welcome-actions button,.welcome-choices a { padding-inline:12px }
  .welcome-actions .welcome-skip { padding-inline:2px }
}
</style>
