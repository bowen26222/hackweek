<script setup lang="ts">
import { ref, watch } from 'vue'

const props = defineProps<{ src: string; alt: string }>()
const viewer = ref<HTMLDialogElement | null>(null)
const failed = ref(false)
watch(() => props.src, () => { failed.value = false })
</script>

<template>
  <span v-if="failed" class="photo-error" role="status">图片不可用或已过期</span>
  <template v-else>
    <component :is="'button'" type="button" class="post-photo" :aria-label="`放大查看${alt}`" @click="viewer?.showModal()">
      <component :is="'img'" :src="src" :alt="alt" loading="lazy" @error="failed = true" />
    </component>
    <component :is="'dialog'" ref="viewer" class="photo-viewer" :aria-label="alt" @click.self="viewer?.close()">
      <header><span>{{ alt }}</span><component :is="'button'" type="button" autofocus @click="viewer?.close()">关闭</component></header>
      <component :is="'img'" :src="src" :alt="alt" loading="lazy" />
    </component>
  </template>
</template>

<style scoped>
.post-photo{display:block;width:fit-content;max-width:100%;margin:4px 0 8px;padding:2px;background:white;border:1px solid #6580a1;box-shadow:1px 1px #a9bed4;cursor:zoom-in}
.post-photo img{display:block;width:auto;height:auto;max-height:115px;max-width:min(100%,210px)}
.photo-viewer{position:fixed;inset:0;margin:auto;max-width:94vw;max-height:90dvh;background:#e3edf7;border:1px solid #607ca2;padding:4px;box-shadow:0 8px 30px #04153070}
.photo-viewer::backdrop{background:#071739b8}
.photo-viewer header{display:flex;align-items:center;justify-content:space-between;gap:12px;background:linear-gradient(95deg,#112f74,#2162ae);color:white;padding:4px 6px;font-size:13px}
.photo-viewer [type=button]{border:1px outset #deeafd;cursor:pointer;min-height:30px;padding:3px 12px;background:#e4edf7;color:#132e56}
.photo-viewer img{display:block;max-width:90vw;max-height:76dvh;object-fit:contain;margin:4px auto 0}
.photo-error{font-size:12px;color:#7d3723}
</style>
