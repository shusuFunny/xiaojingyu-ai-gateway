<script setup>
// 管理员在这页查看账号列表，也可以创建新账号。
// 先看 load 如何取公开字段，再看 create 如何处理重名和密码不合规。
import { ref, onMounted } from "vue";
import { request } from "./session";
const users = ref([]),
  dialog = ref(false),
  busy = ref(false),
  notice = ref(""),
  formError = ref(""),
  form = ref({});
async function load() {
  try {
    users.value = await request("/api/admin/users");
  } catch (e) {
    notice.value = e.message;
  }
}
// 每次打开表单都从启用的普通账号开始，避免沿用上一次填写的角色。
function open() {
  form.value = { username: "", password: "", role: "USER", enabled: true };
  formError.value = "";
  dialog.value = true;
}
// 创建成功后重新读取服务端列表；输入有误时把错误留在弹窗供修改。
async function create() {
  busy.value = true;
  try {
    await request("/api/admin/users", "POST", form.value);
    dialog.value = false;
    await load();
  } catch (e) {
    formError.value =
      {
        USERNAME_EXISTS: "用户名已存在",
        INVALID_PASSWORD: "请使用至少 8 个字符、最多 72 个 UTF-8 字节的密码。",
      }[e.message] || e.message;
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <div>
    <div class="heading">
      <div>
        <h1>用户管理</h1>
        <p>创建账号，查看角色与启用状态。</p>
      </div>
      <el-button type="primary" @click="open">＋ 创建用户</el-button>
    </div>
    <p v-if="notice" role="alert" class="error">{{ notice }}</p>
    <div class="panel">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>用户名</th>
              <th>角色</th>
              <th>状态</th>
              <th>创建时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id">
              <td data-label="用户名">
                <b>{{ u.username }}</b>
              </td>
              <td data-label="角色">{{ u.role === "ADMIN" ? "管理员" : "普通用户" }}</td>
              <td data-label="状态">
                <el-tag :type="u.enabled ? 'success' : 'info'">{{
                  u.enabled ? "启用" : "停用"
                }}</el-tag>
              </td>
              <td data-label="创建时间">{{ String(u.created_at).replace("T", " ").slice(0, 19) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <el-dialog
      v-model="dialog"
      title="创建用户"
      width="min(440px,92vw)"
      @closed="form = {}"
    >
      <form class="modalform" @submit.prevent="create">
        <label
          >用户名<input
            v-model="form.username"
            maxlength="64"
            autocomplete="off"
            required
        /></label>
        <label
          >初始密码<input
            v-model="form.password"
            type="password"
            minlength="8"
            autocomplete="new-password"
            required
        /></label>
        <label
          >角色<select v-model="form.role">
            <option value="USER">普通用户</option>
            <option value="ADMIN">管理员</option>
          </select></label
        >
        <label class="check"
          ><input type="checkbox" v-model="form.enabled" />启用</label
        >
        <div v-if="formError" role="alert" class="error">{{ formError }}</div>
        <el-button type="primary" native-type="submit" :loading="busy"
          >创建</el-button
        >
      </form></el-dialog
    >
  </div>
</template>
