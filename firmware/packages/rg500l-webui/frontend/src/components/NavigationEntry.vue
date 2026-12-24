<script setup lang="ts">
import {computed} from 'vue'
import {useRoute} from 'vue-router'
import {t} from '../i18n'
import {navigationEntry} from '../composables/useToolbox'
import AppIcon from './AppIcon.vue'
const props=defineProps<{id:string;icon?:boolean}>()
const route=useRoute(), entry=computed(()=>navigationEntry(props.id))
const current=computed(()=>route.name===props.id || props.id==='plugin:'+String(route.params.id || ''))
defineEmits<{select:[]}>()
</script>
<template>
 <a v-if="entry.href" :href="entry.href" target="_blank" rel="noopener noreferrer" @click="$emit('select')"><AppIcon v-if="icon" :name="entry.icon" :size="18"/><span>{{t(entry.title)}}</span></a>
 <RouterLink v-else :to="entry.path" :aria-current="current?'page':undefined" @click="$emit('select')"><AppIcon v-if="icon" :name="entry.icon" :size="18"/><span>{{id.startsWith('plugin:')?entry.title:t(entry.title)}}</span></RouterLink>
</template>
