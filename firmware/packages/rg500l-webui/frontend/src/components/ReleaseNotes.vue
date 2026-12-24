<script setup lang="ts">
import { computed } from 'vue'
import { locale } from '../i18n'
import { renderReleaseNotes, selectReleaseNotes, type ReleaseNotes } from '../composables/releaseNotes'
const props = defineProps<{ notes: ReleaseNotes }>()
const html = computed(() => renderReleaseNotes(selectReleaseNotes(props.notes, locale.value)))
</script>
<template><article class="release-notes" v-html="html" /></template>
<style>
.release-notes { min-width: 0; line-height: 1.65; overflow-wrap: anywhere; text-align: start; }
.release-notes > :first-child { margin-top: 0; }
.release-notes > :last-child { margin-bottom: 0; }
.release-notes h1, .release-notes h2, .release-notes h3 { font-size: 1.1em; line-height: 1.4; margin: 1.1em 0 .6em; }
.release-notes h1 { font-size: 1.25em; }
.release-notes ul, .release-notes ol { padding-inline-start: 1.5em; }
.release-notes li + li { margin-top: .35em; }
.release-notes pre { white-space: pre-wrap; padding: .8rem; border-radius: .6rem; background: var(--surface-subtle); }
.release-notes code { font-size: .9em; }
.release-notes a { color: var(--accent); text-decoration: underline; }
.release-notes table { display: block; overflow-x: auto; max-width: 100%; border-collapse: collapse; }
.release-notes td, .release-notes th { padding: .5em; border: 1px solid var(--border); }
.release-notes blockquote { margin-inline: 0; padding-inline-start: 1em; border-inline-start: 3px solid var(--border); }
</style>
