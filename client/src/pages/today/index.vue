<template><AtlasDashboard :model="model" :actions="actions" /></template>
<script setup lang="ts">
import AtlasDashboard from '../../components/AtlasDashboard.vue'
import { useAgenda } from '../../atlas/useAgenda'
const {model,actions}=useAgenda()
</script>
