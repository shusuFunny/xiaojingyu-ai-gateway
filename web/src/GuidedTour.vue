<script setup>
// 前后台共用这套聚光灯，顶栏按钮和欢迎卡都通过 start 打开当前页导览。
// 先看 choose 如何选中目标并滚动，再看 position 如何避开滚动容器和底部解说卡。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { businessDialogOpen, guideEvents, tours, visited, wrapDialogTab } from "./tourSteps";
import whale from "./assets/whale-avatar.jpg";

const route = useRoute();
const steps = computed(() => tours[route.name]);
const trigger = ref(), modal = ref(), card = ref(), ring = ref(), forward = ref();
const read = ref(false), index = ref(0), active = ref(false);
const current = computed(() => steps.value?.[index.value]);
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
let target, frame, observer, dialogs;
const dialogBusy = () => businessDialogOpen() || document.querySelector(".welcome-dialog[open]");
const clamp = (n, low, high) => Math.max(low, Math.min(high, n));

function close(restore = true) {
  if (!active.value) return;
  active.value = false;
  cancelAnimationFrame(frame);
  frame = 0;
  target = null;
  observer?.disconnect();
  dialogs?.disconnect();
  window.removeEventListener("resize", schedule);
  window.removeEventListener("scroll", schedule, true);
  window.removeEventListener("blur", leave);
  document.removeEventListener("visibilitychange", leave);
  modal.value?.close();
  if (restore) trigger.value?.focus();
}
function leave() { close(false); }
watch(() => route.fullPath, () => {
  leave();
  read.value = !!steps.value && visited(route.name);
}, { immediate: true, flush: "sync" });
onMounted(() => guideEvents.addEventListener("tour", start));
onBeforeUnmount(() => {
  guideEvents.removeEventListener("tour", start);
  leave();
});

// 页面可以滚动，折线下方的模块同样有效。只有没渲染或没有显示尺寸时才换目标。
function find(step) {
  for (const selector of [step[0], step[3]]) {
    if (!selector) continue;
    const el = document.querySelector(selector);
    if (el?.offsetWidth && el.offsetHeight && getComputedStyle(el).visibility === "visible") return el;
  }
}

async function choose(i, direction = 1) {
  if (!active.value || i < 0) return;
  let el;
  while (steps.value[i] && !(el = find(steps.value[i]))) i += direction;
  if (!el) return close();
  target = el;
  index.value = i;
  await nextTick();
  if (!active.value || target !== el) return;
  forward.value.focus({ preventScroll: true });
  // 长表格从首行讲起。两次快切不能让上一段滚动在后台继续推进。
  const height = modal.value.clientHeight - card.value.offsetHeight - 36;
  const tall = el.offsetHeight > height;
  el.scrollIntoView({ block: tall ? "start" : "center", inline: "nearest", behavior: "instant" });
  if (!el.closest("aside") || innerWidth <= 760) {
    const y = el.getBoundingClientRect().top;
    window.scrollBy({ top: y - Math.max(14, (height - el.offsetHeight) / 2), behavior: "instant" });
  }
  observer.disconnect();
  observer.observe(el);
  observer.observe(card.value);
  position();
}

function position() {
  frame = 0;
  if (!active.value || !card.value) return;
  if (!target.isConnected || !target.offsetWidth || !target.offsetHeight) return choose(index.value);
  const { clientWidth: width, clientHeight: height } = modal.value;
  const { offsetWidth: w, offsetHeight: h } = card.value;
  const r = target.getBoundingClientRect();
  let left = Math.max(0,r.left), right = Math.min(width,r.right);
  let top = Math.max(0,r.top), bottom = Math.min(height,r.bottom);
  // 内层列表可独立滚动，边界取内容可见窗口，不把被裁掉的部分照亮。
  for (let p = target.parentElement; p && p !== document.body; p = p.parentElement) {
    const css = getComputedStyle(p);
    if (css.overflowX === "visible" && css.overflowY === "visible") continue;
    const rect = p.getBoundingClientRect();
    const x = rect.left + p.clientLeft, y = rect.top + p.clientTop;
    if (css.overflowX !== "visible") {
      left = Math.max(left,x);
      right = Math.min(right,x+p.clientWidth);
    }
    if (css.overflowY !== "visible") {
      top = Math.max(top,y);
      bottom = Math.min(bottom,y+p.clientHeight);
    }
  }
  const mobile = width <= 760;
  const maxX = width-w-12, maxY = height-h-12;
  let x = clamp((left+right-w)/2,12,maxX), y = maxY;
  if (!mobile && (right+16 <= maxX || left >= w+28)) {
    x = right+16 <= maxX ? right+16 : left-w-16;
    y = clamp((top+bottom-h)/2,12,maxY);
  } else if (!mobile && bottom+16 <= maxY) {
    y = Math.max(12,bottom+16);
  } else if (!mobile && top >= h+28) {
    y = Math.min(maxY,top-h-16);
  } else {
    bottom = Math.min(bottom,y-12);
  }
  Object.assign(card.value.style,{left:x+"px",top:y+"px"});
  Object.assign(ring.value.style,{
    left:left+"px",top:top+"px",width:Math.max(0,right-left)+"px",height:Math.max(0,bottom-top)+"px"
  });
}

function schedule() {
  if (!active.value || frame) return;
  if (reduced.matches) position();
  else frame = requestAnimationFrame(position);
}

async function start() {
  if (!steps.value || active.value || dialogBusy()) return;
  index.value = 0;
  active.value = true;
  await nextTick();
  if (!active.value) return;
  // 让出渲染时机后再检查一次，防止同一轮打开两个顶层弹窗或误消未读蓝点。
  if (dialogBusy()) return leave();
  modal.value.showModal();
  read.value = visited(route.name, true);
  observer = new ResizeObserver(schedule);
  // 编辑、签发等业务弹窗优先，旧弹窗留在 DOM 中但不可见时无需阻止导览。
  dialogs = new MutationObserver(() => { if (dialogBusy()) leave(); });
  dialogs.observe(document.body, { subtree:true, childList:true, attributes:true, attributeFilter:["style","class","open"] });
  window.addEventListener("scroll", schedule, true);
  window.addEventListener("resize", schedule);
  window.addEventListener("blur", leave);
  document.addEventListener("visibilitychange", leave);
  choose(0);
}

function keyboard(e) {
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    const delta = e.key === "ArrowLeft" ? -1 : 1;
    choose(index.value + delta, delta);
  } else if (e.key === "Tab") {
    wrapDialogTab(e);
  }
}
</script>

<template>
  <button v-if="steps" ref="trigger" class="tour-trigger" type="button" aria-label="打开新手导览"
    :class="{ unread:!read }" @click="start">? 导览</button>
  <Teleport to="body">
    <dialog v-if="active && current" ref="modal" class="tour-layer" aria-modal="true"
      aria-labelledby="tour-title" aria-describedby="tour-tip" @keydown.stop="keyboard"
      @cancel.prevent.stop="close()" @click.self="close()">
      <div ref="ring" class="tour-ring" aria-hidden="true"></div>
      <div ref="card" class="tour-card">
        <div class="tour-caption">
          <img :src="whale" alt="" width="42" height="42">
          <strong>小鲸鱼导览</strong><span>{{ index+1 }} / {{ steps.length }}</span>
          <button type="button" aria-label="关闭导览" @click="close()">×</button>
        </div>
        <div aria-live="polite" aria-atomic="true">
          <h2 id="tour-title">{{ current[1] }}</h2>
          <p id="tour-tip">{{ current[2] }}</p>
        </div>
        <div class="tour-actions">
          <button type="button" @click="close()">跳过</button>
          <button type="button" :disabled="!index" @click="choose(index-1,-1)">上一步</button>
          <button type="button" ref="forward" @click="choose(index+1)">{{ index===steps.length-1 ? "完成导览" : "下一步" }}</button>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>
