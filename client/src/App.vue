<script setup lang="ts">
import { onLaunch } from '@dcloudio/uni-app'
onLaunch(() => { document.documentElement.lang = 'zh-CN' })
</script>
<style>
:root{color-scheme:light;--os-blue:#174db7;--os-ink:#102646;--os-silver:#d6deea;--os-ice:#d6e7f4;--os-lime:#b8f55a}
html,body,#app,uni-app,uni-page,uni-page-body{margin:0;min-height:100%;background:var(--os-ice);color:var(--os-ink)}
*,*::before,*::after{box-sizing:border-box}
body{font-family:Tahoma,"Microsoft YaHei",system-ui,sans-serif}
button,input,select,textarea{font:inherit}
button{cursor:pointer}button:disabled{cursor:default}
:focus-visible{outline:2px solid #174db7;outline-offset:2px}
::selection{background:#164daf;color:white}
</style>
