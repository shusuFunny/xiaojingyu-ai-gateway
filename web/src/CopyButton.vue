<script>
// 多个按钮共用最后一次操作的编号，防止提示重叠或迟到的拒绝回调改掉新选区。
import { ref } from "vue";
const latest = ref(0);
</script>
<script setup>
// 顶栏、消息和代码框复用同一复制动作。只读取当前按钮所属区域的文本。
// 非安全 HTTP 或权限被拒时为用户选中原文，保留可用的手工复制路径。
import { onBeforeUnmount } from "vue";
const props = defineProps({ selector:String, target:Object, label:{type:String,default:"复制"} });
const notice = ref(""), active = ref(0);
let timeout;
async function copy(event) {
  // 终端工具栏与代码区分开，优先使用 Vue 传入的那一个原文节点。
  const node = props.target ?? (props.selector && event.currentTarget.parentElement.querySelector(props.selector));
  if (!node) return;
  const turn = ++latest.value;
  const text = node.textContent;
  let info = "已复制";
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    if (turn !== latest.value || !node.isConnected || node.textContent !== text) return;
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    info = "已选中，请按 Ctrl+C 或使用系统复制";
  }
  if (turn !== latest.value || !node.isConnected) return;
  active.value = turn;
  clearTimeout(timeout);
  notice.value = info;
  timeout = setTimeout(() => notice.value = "", 3500);
}
onBeforeUnmount(() => clearTimeout(timeout));
</script>
<template>
  <button type="button" class="copy-action" :aria-label="label" @click="copy">
    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="13" height="13" rx="3"/><path d="M16 5V4a2 2 0 0 0-2-2H5a3 3 0 0 0-3 3v9a2 2 0 0 0 2 2h1"/></svg>
    <slot>复制</slot>
  </button>
  <Teleport to="body"><div v-if="notice && active === latest" class="copy-note" role="status">{{ notice }}</div></Teleport>
</template>
