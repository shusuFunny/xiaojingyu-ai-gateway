<script setup>
// 示例随模型和草稿更新。模板以纯文本显示代码，不把用户输入当成 HTML。
// 两个页面只传请求体，不传会话令牌、已签发的密钥或密钥前缀。
import { computed, ref } from "vue";
import { snippet, tokenize } from "./playground";
import CopyButton from "./CopyButton.vue";
const props = defineProps({body:Object, quick:Boolean});
const language = ref(props.quick ? "Python" : "curl");
const code = computed(() => snippet(props.body, language.value));
const tokens = computed(() => tokenize(code.value));
const output = ref(null);
</script>
<template>
  <section class="sdk panel">
    <div class="sdk-heading">
      <h2>{{ quick ? "30 秒快速接入" : "实时 SDK" }}</h2>
      <span class="sdk-mark" aria-hidden="true">&lt;/&gt;</span>
    </div>
    <p v-if="quick" class="muted">选择语言，在服务端用自己的 Key 替换占位符。</p>
    <div class="languages" aria-label="示例语言">
      <button v-for="lang in ['curl','Python',quick?'Node.js':'JavaScript']" :key="lang" type="button"
        :aria-pressed="language===lang" @click="language=lang">{{ lang }}</button>
    </div>
    <div class="sample">
      <div class="console-bar">
        <i aria-hidden="true"></i><b>{{ language }}</b>
        <CopyButton :target="output" label="复制代码">复制代码</CopyButton>
      </div>
      <!-- 令牌之间不插空格或换行，复制和手动选区与原文一致。 -->
      <pre ref="output" tabindex="0" aria-label="接入代码"><span v-for="(t,i) in tokens" :key="i" :class="'tok-'+t.type">{{ t.text }}</span></pre>
    </div>
  </section>
</template>
