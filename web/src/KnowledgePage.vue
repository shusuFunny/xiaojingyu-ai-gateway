<script setup>
// 前后台共用知识库管理页，管理员查看全站，普通用户只操作自己的个人库。
// 资料的实际归属由服务端裁决；轮询只更新当前选中的库，避免切换时看到上一库的状态。
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { request, user } from "./session";
import KnowledgeQuery from "./KnowledgeQuery.vue";

const props = defineProps({ admin: Boolean });
const libraries = ref([]), docs = ref([]), selected = ref(null), error = ref(""), busy = ref(false);
const editor = ref(null), removal = ref(null), drag = ref(false);
const fileInput = ref(null);
const active = computed(() => libraries.value.find((row) => row.id === selected.value));
const mine = computed(() => libraries.value.filter((row) => row.visibility === "PRIVATE" && row.owner_user_id === user.value?.id));
const groups = computed(() => [
  { title: "公共知识库", items: libraries.value.filter((row) => row.visibility === "PUBLIC") },
  { title: "我的个人知识库", items: mine.value },
  ...props.admin ? [{ title: "其他用户的个人知识库", items: libraries.value.filter((row) => row.visibility === "PRIVATE" && row.owner_user_id !== user.value?.id) }] : [],
]);
const canEdit = computed(() => active.value && !active.value.deleting &&
  (user.value?.role === "ADMIN" || (active.value.visibility === "PRIVATE" && active.value.owner_user_id === user.value?.id)));
const canRemove = computed(() => active.value &&
  (user.value?.role === "ADMIN" || (active.value.visibility === "PRIVATE" && active.value.owner_user_id === user.value?.id)));
// 库列表直接使用服务端统计，空库也保持空进度，不再逐库请求文档。
const readiness = item => item.doc_count > 0
  ? Math.min(100,Math.max(0,item.ready_count*100/item.doc_count)) : 0;
const labels = { PENDING: "待解析", INDEXING: "索引中", READY: "已就绪", FAILED: "失败", DELETING: "删除中" };
const errors = {
  EMBEDDING_MISMATCH: "嵌入模型已切换，请先重建整个知识库。",
  DOCUMENT_ALREADY_EXISTS: "此知识库已有同内容文档。",
  COLLECTION_NAME_EXISTS: "当前范围内已有同名知识库。",
  FILE_TOO_LARGE: "文件大小不能超过 10 MB。",
  EMPTY_FILE: "请选择非空文件。",
  UNSUPPORTED_FILE_TYPE: "请选择 Markdown、文本或 PDF 文件。",
  RAG_PURGE_FAILED: "文档或知识库已停止检索，清理尚未完成，请重试删除。",
};
const collectionUrl = (id) => "/api/kb/collections" + (id ? "/" + id : "");
const documentUrl = (id) => "/api/kb/documents/" + id;

let timer, generation = 0;
let mounted = true;
onBeforeUnmount(() => { mounted = false; clearTimeout(timer); });
async function attempt(action) {
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (e) {
    error.value = errors[e.message] || e.message;
  } finally {
    busy.value = false;
  }
}

async function loadLibraries(preferred = selected.value) {
  libraries.value = await request(collectionUrl() + "?scope=" + (props.admin ? "all" : "accessible"));
  selected.value = libraries.value.some((row) => row.id === preferred)
    ? preferred : libraries.value[0]?.id ?? null;
}

async function loadDocs() {
  const id = selected.value;
  const sequence = ++generation;
  clearTimeout(timer);
  if (!id) {
    docs.value = [];
    return;
  }
  const snapshot = await request(collectionUrl(id) + "/documents");
  if (!mounted || sequence !== generation || id !== selected.value) return;
  const hadWork = docs.value.some((doc) => doc.status === "PENDING" || doc.status === "INDEXING");
  docs.value = snapshot;
  const stillWorking = snapshot.some((doc) => ["PENDING", "INDEXING", "DELETING"].includes(doc.status));
  if (stillWorking) {
    timer = setTimeout(() => {
      loadDocs().catch((e) => { if (mounted && selected.value === id) error.value = errors[e.message] || e.message; });
    }, 1200);
  } else if (hadWork) {
    await loadLibraries(id);
  }
}
watch(selected, () => {
  docs.value = [];
  return loadDocs().catch((e) => { error.value = errors[e.message] || e.message; });
});
onMounted(() => attempt(loadLibraries));

function editLibrary(row = null) {
  error.value = "";
  editor.value = row ? { ...row } : {
    name: "", description: "", visibility: props.admin ? "PUBLIC" : "PRIVATE", chunk_size: 500, chunk_overlap: 80,
  };
}

function saveLibrary() {
  return attempt(async () => {
    const { id, name, description, visibility, chunk_size, chunk_overlap } = editor.value;
    const data = { name, description, chunk_size, chunk_overlap };
    if (!id) data.visibility = visibility;
    const saved = await request(collectionUrl(id), id ? "PATCH" : "POST", data);
    editor.value = null;
    await loadLibraries(saved.id);
  });
}

function upload(file) {
  if (!file || !canEdit.value || busy.value) return;
  const id = selected.value;
  return attempt(async () => {
    const form = new FormData();
    form.append("file", file);
    await request(collectionUrl(id) + "/documents", "POST", form);
    await loadLibraries();
    if (selected.value === id) await loadDocs();
  });
}

function chooseFile(event) {
  upload(event.target.files[0]);
  event.target.value = "";
}

function drop(event) {
  drag.value = false;
  upload(event.dataTransfer.files[0]);
}

function rebuild(path) {
  return attempt(async () => {
    await request(path + "/reindex", "POST");
    await loadDocs();
  });
}

function confirmRemoval(item) {
  error.value = "";
  removal.value = item;
}

function remove() {
  return attempt(async () => {
    const { id, document, name } = removal.value;
    const path = document ? documentUrl(id) : collectionUrl(id);
    try {
      await request(path, "DELETE");
      removal.value = null;
    } catch (e) {
      // 清理失败时仍刷新墓碑。用户可从原位置继续重试删除。
      if (e.message === "RAG_PURGE_FAILED") removal.value = null;
      else removal.value = { id, document, name };
      throw e;
    } finally {
      await loadLibraries();
      await loadDocs();
    }
  });
}
</script>

<template>
  <div class="kb-page" :class="{research:!admin}">
    <div class="heading">
      <div class="page-title"><h1>{{ admin ? "知识库管理" : "知识库" }}</h1><span>KNOWLEDGE</span></div>
      <el-button type="primary" @click="editLibrary()">新建知识库</el-button>
    </div>
    <p v-if="error && !editor && !removal" class="error" role="alert">{{ error }}</p>
    <div class="kb-layout">
      <nav class="kb-nav" aria-label="知识库列表">
        <section v-for="group in groups" :key="group.title">
          <h2 class="library-type" :class="{ personal: group.title !== '公共知识库' }">{{ group.title }}</h2>
          <button v-for="item in group.items" :key="item.id" type="button" class="kb-item"
            :class="{ selected: item.id === selected }" :aria-current="item.id === selected"
            @click="selected = item.id">
            <span>{{ item.name }}</span><small>{{ item.ready_count }} / {{ item.doc_count }} 就绪</small>
            <i class="ready-track" aria-hidden="true"><i :style="{width:readiness(item)+'%'}"></i></i>
          </button>
          <p v-if="!group.items.length" class="kb-muted">暂无知识库</p>
        </section>
      </nav>
      <div class="kb-main">
        <section v-if="active" class="kb-card" aria-label="文档管理">
          <div class="kb-leading">
            <div>
              <h2>{{ active.name }}</h2>
              <p v-if="active.description" class="kb-muted">{{ active.description }}</p>
            </div>
            <span v-if="active.deleting" class="badge">删除中</span>
            <span v-else-if="!canEdit" class="badge">只读</span>
          </div>
          <div v-if="canRemove" class="kb-actions">
            <el-button v-if="canEdit" plain size="small" @click="editLibrary(active)">编辑知识库</el-button>
            <el-button v-if="canEdit" plain size="small" :disabled="busy" @click="rebuild(collectionUrl(active.id))">重建全库索引</el-button>
            <el-button plain size="small" type="danger" @click="confirmRemoval({ id: active.id, name: active.name })">{{ active.deleting ? "重试删除知识库" : "删除知识库" }}</el-button>
          </div>
          <p v-if="active.reindex_recommended" class="kb-warn">嵌入模型已切换，建议重建索引。</p>
          <div v-if="canEdit" class="kb-drop" :class="{ dragging: drag }" @dragover.prevent="drag = true"
            @dragleave="drag = false" @drop.prevent="drop">
            <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M14 2H5v20h14V7L14 2v5h5M9 14l3-3 3 3m-3-3v7"/></svg>
            <input ref="fileInput" type="file" accept=".md,.txt,.pdf" aria-label="选择知识库文档" hidden @change="chooseFile" />
            <el-button :disabled="busy" @click="fileInput?.click()">选择文档</el-button>
            <small>可拖入 .md、.txt 或 .pdf，单个文件最多 10 MB</small>
          </div>
          <div v-if="docs.length" class="table-scroll">
            <table class="kb-table">
              <thead><tr><th>文档</th><th>索引状态</th><th>切片</th><th>生效版本</th><th v-if="canRemove">操作</th></tr></thead>
              <tbody>
                <tr v-for="doc in docs" :key="doc.id">
                  <td><strong>{{ doc.filename }}</strong><small>{{ (doc.file_size / 1024).toFixed(1) }} KB</small></td>
                  <td data-label="索引状态"><el-tag :type="doc.status === 'READY' ? 'success' : doc.status === 'FAILED' ? 'danger' : 'info'" effect="light">{{ labels[doc.status] }}</el-tag><small v-if="doc.error_code" class="kb-warn">{{ doc.error_code }}</small></td>
                  <td data-label="切片">{{ doc.chunk_count }}</td>
                  <td data-label="生效版本">{{ doc.active_index_version || "—" }}</td>
                  <td v-if="canRemove">
                    <button v-if="canEdit && doc.status !== 'DELETING'" type="button" :disabled="busy" @click="rebuild(documentUrl(doc.id))">重建索引</button>
                    <button type="button" :disabled="busy" @click="confirmRemoval({ id: doc.id, document: true, name: doc.filename })">{{ doc.status === "DELETING" ? "重试删除文档" : "删除文档" }}</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="kb-muted">暂无文档</p>
        </section>
        <section v-else class="kb-card"><p class="kb-muted">创建或选中一个知识库后即可管理文档。</p></section>
        <KnowledgeQuery v-if="!admin" :libraries="libraries.filter((item) => !item.deleting)" :selected="selected" />
      </div>
    </div>
    <el-dialog :model-value="!!editor" :title="editor?.id ? '编辑知识库' : '新建知识库'" width="min(460px, 92vw)" @close="editor = null; error = ''">
      <form v-if="editor" class="modalform" @submit.prevent="saveLibrary">
        <label>知识库名称<input v-model.trim="editor.name" required maxlength="64" /></label>
        <label>说明<textarea v-model="editor.description" maxlength="500" rows="3" /></label>
        <label v-if="admin && !editor.id">可见范围<select v-model="editor.visibility"><option value="PUBLIC">公共</option><option value="PRIVATE">个人</option></select></label>
        <label>切片字符数<input v-model.number="editor.chunk_size" required type="number" min="100" max="2000" /></label>
        <label>重叠字符数<input v-model.number="editor.chunk_overlap" required type="number" min="0" :max="Math.min(400, editor.chunk_size - 1)" /></label>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <el-button native-type="submit" type="primary" :loading="busy">保存知识库</el-button>
      </form>
    </el-dialog>
    <el-dialog :model-value="!!removal" :title="removal?.document ? '删除文档' : '删除知识库'" width="min(450px, 92vw)" @close="removal = null">
      <p v-if="removal">确定删除「{{ removal.name }}」？删除后将清理原文件和索引。</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <el-button type="danger" :loading="busy" @click="remove">确认删除</el-button>
    </el-dialog>
  </div>
</template>
