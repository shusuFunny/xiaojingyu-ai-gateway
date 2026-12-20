<script setup>
// 左栏只管科普和阅读节奏。父组件统一决定页面是否可动，包括隐藏、减动效和登录退场。
import { computed, ref, watch } from "vue";
import { slides } from "./scienceSlides";

const props = defineProps({ moving: Boolean });
const index = ref(0), paused = ref(false), hover = ref(false), focused = ref(false);
const outgoing = ref(null), dir = ref("next");
const issue = n => String(n + 1).padStart(2, "0");
// 只用进度条这一个时钟。暂停时浏览器保留已走的时间，恢复后走完剩余部分才翻页。
// 换期时 key 使新条从零开始，卸载或减动效时动画销毁，不另开一只会跑偏的计时器。
const running = computed(() => props.moving && !paused.value && !hover.value && !focused.value);
// 减动效或切到后台时也要撤掉过渡类，恢复后才不会把上一期再闪一遍。
watch(() => props.moving, active => {
  if (!active) outgoing.value = null;
});
function select(next) {
  const step = next - index.value;
  if (!step) return;
  const wrap = slides.length - 1;
  dir.value = step === -wrap || (step > 0 && step !== wrap) ? "next" : "prev";
  outgoing.value = props.moving ? index.value : null;
  index.value = next;
}
function turn(delta) {
  select((index.value + delta + slides.length) % slides.length);
}

// 字号、宽高和中心一起跟随画布缩放。文字是 DOM 真字，SVG 只画底色、外描边和小尖角。
const unit = n => `calc(${n} * var(--pixel))`;
function place({ box: [x, y, w, h], ink = "#fff", angle = 0 }) {
  return {
    left: unit(x - w / 2), top: unit(y - h / 2), width: unit(w), height: unit(h),
    color: ink, rotate: angle + "deg",
  };
}
function outline({ box: [, , w, h], radius: r = 18, tail = [] }) {
  const [base, tip, reach] = tail;
  const top = reach < 0 ? `H${base-19} L${tip} ${reach} L${base+18} 0` : "";
  const bottom = reach > 0 ? `H${base+19} L${tip} ${h+reach} L${base-18} ${h}` : "";
  return `M${r} 0 ${top} H${w-r} Q${w} 0 ${w} ${r} V${h-r} Q${w} ${h} ${w-r} ${h}
    ${bottom} H${r} Q0 ${h} 0 ${h-r} V${r} Q0 0 ${r} 0 Z`;
}
const sheets = slides.map(slide => ({
  ...slide,
  tags: slide.tags.map(tag => ({
    ...tag, path: outline(tag), stroke: tag.tail ? 4 : 3,
    edge: tag.fill === "#fff" ? "#155794" : "#193653",
    parts: tag.text.split(tag.accent),
  })),
}));
</script>

<template>
  <section class="poster-board" aria-label="AI 网关防坑公益大屏" aria-roledescription="轮播"
           @mouseenter="hover = true" @mouseleave="hover = false" @focusin="focused = true"
           @focusout="focused = $event.currentTarget.contains($event.relatedTarget)">
    <div class="bulletin">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 21h20ZM12 9v5m0 3v.3"/></svg>
      <b>AI 网关防坑公益大屏</b><i aria-hidden="true"></i>
      <span>第 {{ issue(index) }} / 04 期</span>
      <div :key="index" class="poster-progress" aria-hidden="true"
           :style="{ animationPlayState: running ? 'running' : 'paused' }" @animationend.self="turn(1)"></div>
    </div>
    <!-- 四张纸叠在同一网格，最高的一期决定窗口高度。只有当前期参与读屏和交互。 -->
    <div class="poster-window" :class="'poster-' + dir">
      <div v-for="(slide, i) in sheets" :key="slide.image" class="poster-sheet"
           :class="{ 'is-current': index === i, 'is-leaving': outgoing === i,
                     'is-entering': index === i && outgoing !== null }"
           :aria-hidden="index !== i" :inert="index !== i">
        <div class="poster-title">
          <span>{{ slide.topic }}</span>
          <h2>{{ slide.title }}</h2>
        </div>
        <div class="poster-art" :style="{ '--pixel': 100 / slide.width + 'cqw' }">
          <img :src="slide.image" :fetchpriority="i === index ? 'auto' : 'low'" alt="" draggable="false">
          <div v-for="(tag, n) in slide.tags" :key="tag.text" class="poster-tag" :style="{ ...place(tag), '--order': n }">
            <svg :viewBox="'0 0 ' + tag.box[2] + ' ' + tag.box[3]" aria-hidden="true">
              <path :d="tag.path" class="halo" :stroke-width="tag.stroke + 7" transform="translate(0 2)"/>
              <path :d="tag.path" :fill="tag.edge" :stroke="tag.edge" :stroke-width="tag.stroke"
                    :transform="tag.tail ? 'translate(0 4)' : 'translate(0 2.7)'"/>
              <path :d="tag.path" :stroke-width="tag.stroke" :stroke="tag.edge" :fill="tag.fill"/>
            </svg>
            <span :style="{ fontSize: unit(tag.size) }">{{ tag.parts[0] }}<em v-if="tag.accent">{{ tag.accent }}</em>{{ tag.parts[1] }}</span>
          </div>
          <div v-if="slide.plate" class="poster-plate" :style="{ ...place(slide.plate), gap: unit(slide.plate.gap) }">
            <span v-for="[text, size] in slide.plate.lines" :key="text" :style="{ fontSize: unit(size) }">{{ text }}</span>
          </div>
        </div>
        <ol class="poster-points">
          <li v-for="([heading, detail], n) in slide.points" :key="n" :style="{ '--order': n }">
            <i aria-hidden="true">{{ issue(n) }}</i><div><strong>{{ heading }}</strong><p>{{ detail }}</p></div>
          </li>
        </ol>
      </div>
    </div>
    <nav class="poster-nav" aria-label="切换科普期数">
      <button aria-label="上一期" title="上一期" @click="turn(-1)"><svg viewBox="0 0 24 24"><path d="m15 5-7 7 7 7"/></svg></button>
      <button v-for="(item, i) in slides" :key="item.key" :aria-current="index === i ? 'true' : undefined"
              @click="select(i)">{{ issue(i) }} {{ item.key }}</button>
      <button aria-label="下一期" title="下一期" @click="turn(1)"><svg viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg></button>
      <button class="poster-pause" :aria-pressed="paused" @click="paused = !paused">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="paused ? 'M6 4v16l13-8z' : 'M8 5v14m8-14v14'"/></svg>
        {{ paused ? "继续轮播" : "暂停轮播" }}
      </button>
    </nav>
  </section>
</template>
