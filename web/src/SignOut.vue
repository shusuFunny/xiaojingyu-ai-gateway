<script setup>
// 这是前台和后台共用的退出按钮，两处都通过 session 清除当前身份。
// 看 logout 先清凭证再替换当前地址，后续导航会重新经过身份检查。
import { useRouter } from "vue-router";
import { setToken } from "./session";
const router = useRouter();
// 使用 replace 替换当前历史项，退出后停在登录页。
async function logout() {
  setToken("");
  await router.replace({ name: "login" });
}
</script>
<template><button class="exit" @click="logout">退出</button></template>
