import { computed, ref, watch } from 'vue'
import { metricsView } from '../data/metrics'
import { useLiveSource } from '../native/live'
import { cellularMetrics } from '../native/telemetry'

export function useMetrics(sections?: () => string) {
  const { sample, registration, context, extras } = useLiveSource('radio', undefined, sections)
  const hasSnapshot = ref(false)
  watch([sample, extras], ([data, topics]) => { if (data || Object.keys(topics).length) hasSnapshot.value = true })
  const view = computed(() => metricsView(cellularMetrics(sample.value, registration.value, context.value, extras.value)))
  return { hasSnapshot, view, connected: computed(() => sample.value !== null || Object.keys(extras.value).length > 0) }
}
