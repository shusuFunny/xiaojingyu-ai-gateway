<script setup>
// 这是 Vue 挂载后的根组件，各页面由路由填进同一个出口。
// 看 expired 如何处理会话失效，把当前位置带回登录页。
import { onMounted, onBeforeUnmount } from "vue";
import { useRouter } from "vue-router";
const router = useRouter();
function expired() {
  if (router.currentRoute.value.name !== "login")
    router.replace({
      name: "login",
      query: { redirect: router.currentRoute.value.fullPath },
    });
}
// 随根组件挂载和卸载配对注册监听，避免重复处理同一个失效事件。
onMounted(() => window.addEventListener("gateway-session-expired", expired));
onBeforeUnmount(() =>
  window.removeEventListener("gateway-session-expired", expired),
);
</script>
<template><RouterView /></template>
