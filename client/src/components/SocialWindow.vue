<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
const props = defineProps<{ title: string; code: string; autoOpen?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
// On phones the keyboard often shrinks only the visual viewport, not 100dvh.
function fitViewport() {
  const view=window.visualViewport
  const el=dialog.value
  if (!view || !el) return
  el.style.setProperty('--visible-height',`${view.height}px`)
  el.style.setProperty('--visible-top',`${view.offsetTop}px`)
}
function open() {
  fitViewport()
  dialog.value?.showModal()
  window.visualViewport?.addEventListener('resize',fitViewport)
  window.visualViewport?.addEventListener('scroll',fitViewport)
}
function detachViewport() {
  window.visualViewport?.removeEventListener('resize',fitViewport)
  window.visualViewport?.removeEventListener('scroll',fitViewport)
}
onBeforeUnmount(detachViewport)
function close() {
  if (!dialog.value?.open) return
  // Notify the owner now, before another shortcut can reopen the same dialog.
  suspend()
  emit('close')
}
onMounted(() => { if (props.autoOpen) open() })
// Temporarily yield the modal surface without discarding the open form.
function suspend() {
  detachViewport()
  dialog.value?.close()
}
defineExpose({ open, close, suspend })
</script>

<template>
  <component :is="'dialog'" ref="dialog" class="social-window" :aria-label="title" @cancel.prevent="close">
    <header class="social-header">
      <span class="mail-icon" aria-hidden="true"></span>
      <strong>{{ title }}</strong><span class="window-code">{{ code }}</span>
      <component :is="'button'" type="button" class="window-close" :aria-label="`关闭${title}`" title="关闭 (Esc)" @click="close">×</component>
    </header>
    <slot />
  </component>
</template>

<style scoped>
.social-window{position:fixed;inset:0;margin:auto;box-sizing:border-box;width:min(482px,calc(100vw - 24px));max-width:none;max-height:90dvh;padding:4px 5px 6px;overflow:auto;background:linear-gradient(110deg,#ecf2fb,#ccdced);color:#173152;font:13px/1.55 Tahoma,'Microsoft YaHei',sans-serif;border:1px solid #415978;border-radius:3px;box-shadow:inset 1px 1px white,inset -1px -1px #95a9be,2px 3px 0 #14234266,0 14px 40px #10234938;overscroll-behavior:contain}
.social-window::backdrop{background:#0b24464d}
.social-window .social-header{display:flex;align-items:center;gap:9px;min-height:36px;background:linear-gradient(110deg,#0f2a6d,#215bb0 64%,#538bc2);color:#fff;border:1px solid #0e2a5e;box-shadow:inset 1px 1px #648ec7;padding:4px 5px 4px 10px}
.social-header strong{font-size:14px;letter-spacing:.045em}.window-code{font:10px Consolas,monospace;color:#d4ebff;letter-spacing:.12em}
.social-header .mail-icon{position:relative;width:18px;height:13px;overflow:hidden;border:1px solid #142c5a;background:linear-gradient(160deg,#fff,#acdcff);box-shadow:1px 1px #c1fc72}
.social-header .mail-icon::before{content:'';position:absolute;width:13px;height:13px;left:1px;top:-9px;transform:rotate(45deg);border:1px solid #365582;background:white}
.window-close,.social-window :deep(.social-btn){cursor:pointer;font:700 12px/1.2 Tahoma,'Microsoft YaHei',sans-serif;color:#173456;background:linear-gradient(#f8fbff,#dfe7f2 52%,#ced8e7);border:1px solid;border-color:#fff #5c7394 #5c7394 #fff;border-radius:2px;padding:6px 12px;min-height:32px;white-space:nowrap;box-shadow:0 0 0 1px #8fa7c2}
.social-header .window-close{margin-left:auto;font:700 20px/1 Arial;min-height:26px;width:28px;padding:0;box-shadow:0 0 0 1px #2e4a73}
.social-window :deep(.social-btn.primary){background:linear-gradient(#377bd5,#174bab);border-color:#8eb7eb #0a3584 #0a3584 #8eb7eb;color:#fff;box-shadow:0 0 0 1px #17418c}
.social-window :deep(.social-btn:hover:not(:disabled)),.window-close:hover{filter:brightness(1.05);outline:1px solid #2965ad}.social-window :deep(.social-btn:disabled){opacity:.5;cursor:default}
.social-window :deep(:focus-visible){outline:2px solid #155dbb;outline-offset:1px}.social-header .window-close:focus-visible{outline:1px dotted #162b53;outline-offset:-4px}
.social-window :deep(.social-error){margin:8px 4px;padding:6px 9px;border:1px solid #c9968c;border-left:4px solid #a3281d;background:#fff5f4;color:#8a251e;font-size:12px}
@media(max-width:760px),(max-height:540px),(pointer:coarse){
  .social-window{
    --vh:var(--visible-height,100dvh);
    --pad-top:max(7px,env(safe-area-inset-top));
    --pad-bottom:max(9px,env(safe-area-inset-bottom));
    top:calc(var(--visible-top,0px) + var(--pad-top));
    bottom:calc(100% - var(--visible-top,0px) - var(--vh) + var(--pad-bottom));
    max-height:calc(var(--vh) - var(--pad-top) - var(--pad-bottom));
    width:min(482px,calc(100% - 16px - env(safe-area-inset-left) - env(safe-area-inset-right)));
    scroll-padding-top:50px
  }
  .social-window .social-header{position:sticky;top:-4px;z-index:3;gap:7px}
  .social-header .window-close{min-height:34px;width:36px}
  .social-window :deep(.social-btn){min-height:38px;padding:6px 10px}
}
@media(max-width:340px){.window-code{display:none}}
</style>
