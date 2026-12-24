import { computed, ref, watch } from 'vue'
import { metricsView } from '../data/metrics'
import { useLiveSource } from '../native/live'
import { cellularMetrics } from '../native/telemetry'

export function useMetrics() {
  const { sample, registration } = useLiveSource('radio')
  const hasSnapshot = ref(false)
  watch(sample, data => { if (data) hasSnapshot.value = true })
  const view = computed(() => metricsView(cellularMetrics(sample.value, registration.value)))
  return { hasSnapshot, view, connected: computed(() => sample.value !== null) }
}
