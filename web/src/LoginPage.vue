<script setup>
// 进页就能登录，左右两栏共用可见性和减动效开关。看 refresh 管资源，connect 管唯一一次跳转。
// SiteTools 只负责切换主题。全息光丝和图标都不参与交互，虚抖开关见 desk.css。
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter, useRoute } from "vue-router";
import SiteTools from "./SiteTools.vue";
import GatewayPosterBoard from "./GatewayPosterBoard.vue";
import { startMotion } from "./deskMotion";
import idle from "./assets/whale-desk-idle.jpg";
import tap from "./assets/whale-desk-tap.jpg";
import loop from "./assets/whale-desk-loop.mp4";
import "./desk.css";
import { identify, request, setToken } from "./session";
import { destination } from "./router";

// 按定稿的 330 × 86 画布摆放光丝与光点，底端向发射环收拢。随卡宽一起缩放，避免细线伸到桌宠上。
const threads = [
  [-150,27,.4], [-132,16,.68], [-117,26,.74], [-98,18,.56], [-85,28,.92],
  [-61,4,.63], [-47,16,.7], [-24,9,.57], [-13,25,.76], [4,13,.79],
  [22,8,.5], [31,15,.57], [47,20,.6], [57,5,.69], [82,13,.53],
  [91,19,.95], [108,16,.71], [128,27,.85], [139,23,.55], [149,12,.55],
];
const motes = [
  [55,46], [73,62], [86,55], [89,51], [107,68], [117,53], [135,64], [156,51], [172,59],
  [192,69], [198,55], [220,61], [235,49], [246,68], [260,56], [278,45], [289,63],
];

const router = useRouter(), route = useRoute();
const creds = ref({ username: "", password: "" }), busy = ref(false), notice = ref("");
const wide = matchMedia("(min-width: 1024px)");
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
const deep = route.query.redirect && route.query.redirect !== "/";
const scene = ref("ready");
const ready = computed(() => scene.value === "ready");
const moving = ref(!document.hidden && !reduce.matches);
const desktop = ref(wide.matches);
const animateDesk = computed(() => desktop.value && moving.value);
const deskImage = ref(null), tapImage = ref(null), video = ref(null), canvas = ref(null);
const failed = ref(false), playing = ref(false), drawing = ref(false);
const entry = ref(!deep && animateDesk.value ? "waiting" : "done");
let opening, tapTimer, diveTimer, endTimer, nextRoute;
let disposed = false, navigated = false;

function settle() {
  clearTimeout(opening);
  entry.value = "done";
}
function reveal() {
  // 图片解码晚于用户输入或超时就不再补播。
  if (disposed || entry.value !== "waiting") return;
  clearTimeout(opening);
  entry.value = "opening";
  opening = setTimeout(settle, 480);
}
function refresh() {
  desktop.value = wide.matches;
  moving.value = !document.hidden && !reduce.matches;
  if (!animateDesk.value) settle();
  if (!moving.value && !ready.value) finish();
}
function mediaError(player) {
  if (player === video.value && ready.value && animateDesk.value) {
    playing.value = false;
    failed.value = true;
  }
}
// 窄屏和减动效连 video 元素都不创建。暂停引起的 AbortError 不代表解码失败。
watch([video, ready], ([player, active]) => {
  if (!player || !active) {
    player?.pause();
    playing.value = false;
    return;
  }
  player.play().catch(error => {
    if (error.name !== "AbortError") mediaError(player);
  });
}, { flush: "post" });
watch(canvas, (el, _, cleanup) => {
  if (!el) return;
  let stop;
  cleanup(() => { stop?.(); drawing.value = false; });
  const image = deskImage.value;
  image.decode().then(() => {
    if (disposed || canvas.value !== el || !ready.value) return;
    stop = startMotion(el, image);
    drawing.value = !!stop;
  }).catch(() => { /* 极端情况下保留底层静帧 */ });
}, { flush: "post" });

function stopTimers() {
  clearTimeout(tapTimer);
  clearTimeout(diveTimer);
  clearTimeout(endTimer);
}
function finish() {
  if (disposed || navigated || !nextRoute) return;
  navigated = true;
  stopTimers();
  router.replace(nextRoute);
}
function connect(account) {
  nextRoute = destination(route.query.redirect, account);
  if (!moving.value) return finish();
  // 卡片和光锥在视频淡回静帧的 160 毫秒内同步收束，再点屏。提前跳过时取消整条时间线，避免迟到的回调重复导航。
  scene.value = "return";
  tapTimer = setTimeout(() => { scene.value = "tap"; }, 160);
  diveTimer = setTimeout(() => { scene.value = "dive"; }, 900);
  endTimer = setTimeout(finish, 1460);
}
function keydown(event) {
  settle();
  if (event.key === "Escape" && !event.isComposing) finish();
}
onMounted(() => {
  if (entry.value === "waiting") opening = setTimeout(reveal, 350);
  deskImage.value.decode().then(reveal, reveal);
  tapImage.value.decode().catch(() => {});
  document.addEventListener("visibilitychange", refresh);
  wide.addEventListener("change", refresh);
  reduce.addEventListener("change", refresh);
  window.addEventListener("keydown", keydown);
});
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(opening);
  stopTimers();
  document.removeEventListener("visibilitychange", refresh);
  wide.removeEventListener("change", refresh);
  reduce.removeEventListener("change", refresh);
  window.removeEventListener("keydown", keydown);
});

// 演示密码在部署时随机生成。网页只填用户名，切换账号时清掉原来的密码。
const passwordInput = ref(null);
function useDemo() {
  creds.value = { username: "demo", password: "" };
  passwordInput.value?.focus();
  notice.value = "";
}
async function login() {
  if (busy.value || disposed || navigated) return;
  busy.value = true;
  notice.value = "";
  try {
    const { access_token } = await request(
      "/api/auth/login",
      "POST",
      creds.value,
    );
    // 收到令牌后清空表单密码，再用服务端返回的身份决定落点。
    if (disposed) return;
    setToken(access_token);
    creds.value.password = "";
    const account = await identify();
    if (!account) throw new Error("登录已失效，请重试。");
    if (!disposed) connect(account);
  } catch (error) {
    notice.value =
      error.message === "INVALID_CREDENTIALS"
        ? "用户名或密码不正确。"
        : error.message;
  } finally {
    if (!nextRoute) busy.value = false;
  }
}
</script>

<template>
  <main class="desk" :class="['cam-' + scene, { motion: moving }]"
        :data-entry="entry" :data-entered="entry === 'done' ? '1' : '0'"
        @pointerdown.capture="settle" @click.capture="settle">
    <header class="desk-head" :inert="!ready">
      <div class="identity"><i class="brandmark"></i>xiaojingyu AI Gateway</div>
      <SiteTools />
    </header>
    <GatewayPosterBoard :moving="moving && ready" :inert="!ready" />
    <section class="desk-stage" aria-labelledby="signin-title">
      <div class="desk-plane" aria-hidden="true">
        <img class="desk-idle" ref="deskImage" :src="idle" alt="" draggable="false">
        <video v-if="animateDesk && !failed" ref="video" :src="loop" muted loop playsinline preload="auto"
               :class="{ live: playing && ready }" @playing="playing = true" @error="mediaError($event.target)"></video>
        <canvas v-if="animateDesk && failed" ref="canvas" width="928" height="720" :class="{ live: drawing && ready }"></canvas>
        <img class="desk-tap" ref="tapImage" :src="tap" alt="" draggable="false">
        <div class="steam">
          <svg viewBox="0 0 80 100" fill="none">
            <path d="M24 98C2 70 52 66 24 27"/><path d="M40 98C74 65 8 52 41 4"/><path d="M59 98C33 79 76 65 56 39"/>
          </svg>
        </div>
        <div class="pulse" v-if="scene === 'tap' || scene === 'dive'"><i></i><i></i><em></em></div>
      </div>
      <!-- 光束只装饰屏幕。角标放在卡内，别用加宽外框的方式挤占左边桌宠的位置。 -->
      <div class="projection" :aria-busy="busy">
        <div class="projection-light" aria-hidden="true">
          <i class="beam-cone"></i>
          <i class="beam-source"></i>
          <svg class="beam-fibers" viewBox="0 0 330 86" aria-hidden="true">
            <defs>
              <linearGradient id="thread-shine" x1="0" y1="0" x2="0" y2="1">
                <stop stop-color="#23d9ff" stop-opacity="0" />
                <stop offset=".53" stop-color="#42cafa" stop-opacity=".68" />
                <stop offset="1" stop-color="#e5ffff" />
              </linearGradient>
            </defs>
            <path v-for="[x,y,alpha] in threads" :key="x" :opacity="alpha"
                  :d="`M${165 + x * .34} 77 L${165 + x} ${y}`" />
            <circle v-for="([x,y],i) in motes" :key="'dot'+x" :cx="x" :cy="y" :r="i % 3 === 1 ? 1.25 : .8" />
            <path class="arc" d="M57 75Q0 81 127 84M273 75Q330 81 203 84" />
          </svg>
        </div>
        <!-- 外层只负责登录成功后的收束，内层只负责空闲虚抖，避免按钮失焦时两个动画抢同一属性。 -->
        <div class="projection-fold">
          <div class="signin" :inert="!ready">
            <i v-for="n in 4" :key="n" class="projection-corner" aria-hidden="true"></i>
            <div class="eyebrow">
              GATEWAY CONSOLE
              <span class="projection-status"><i aria-hidden="true">●</i> 全息投影</span>
            </div>
            <h1 id="signin-title">登录模型网关</h1>
            <form @submit.prevent="login">
              <!-- 图标不接收点击，也不增加读屏名称，点标签仍聚焦原来的输入框。 -->
              <label>用户名
                <input v-model="creds.username" placeholder="输入用户名" autocomplete="username" required>
                <svg aria-hidden="true" viewBox="0 0 24 24">
                  <circle cx="12" cy="8" r="4"/><path d="M4.7 21a7.3 6.4 0 0 1 14.6 0"/>
                </svg>
              </label>
              <label>密码
                <input ref="passwordInput" v-model="creds.password" placeholder="输入密码" type="password" autocomplete="current-password" required>
                <svg aria-hidden="true" viewBox="0 0 24 24">
                  <rect x="5" y="10.2" width="14" height="11.3" rx="2.5"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 5v2.4"/>
                </svg>
              </label>
              <div v-if="notice" role="alert" class="error">{{ notice }}</div>
              <el-button native-type="submit" type="primary" :loading="busy">登录</el-button>
              <button type="button" class="try-demo" :disabled="busy" @click="useDemo">填入演示用户名</button>
            </form>
            <div class="sandbox-note"><strong>公开沙盒说明</strong>
              <p>演示密码由部署者提供。共用数据对访客可见，请勿输入隐私或真实密钥。</p>
            </div>
            <i class="hud-edge" aria-hidden="true"></i>
            <i v-for="n in 2" :key="'scan'+n" class="holo-flaw" aria-hidden="true"></i>
          </div>
        </div>
      </div>
    </section>
    <button v-if="!ready" class="flash" type="button" aria-label="跳过进场" @click="finish">
      <span>✦ 正在接入 xiaojingyu AI Gateway · 欢迎回来</span>
    </button>
  </main>
</template>
