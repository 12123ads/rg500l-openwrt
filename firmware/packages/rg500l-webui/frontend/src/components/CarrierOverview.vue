<script setup lang="ts">
import { computed, useId } from 'vue'
import { t } from '../i18n'
import AppIcon from './AppIcon.vue'
import MetricFields from './MetricFields.vue'
import MetricValue from './MetricValue.vue'
import { blank } from '../data/metrics'
import { carrierLayout, type Carrier } from '../data/metricsLayout'

const props = defineProps<{ carriers: Carrier[]; expanded: Record<string, boolean> }>()
defineEmits<{ toggle: [key: string] }>()
const uid = useId()
const groups = computed(() => [...new Set(props.carriers.map(carrier => carrier.rat))].sort().map(rat => ({
  rat, title: rat === 'lte' ? '4G' : rat === 'nr' ? '5G' : rat.toUpperCase(),
  carriers: props.carriers.filter(carrier => carrier.rat === rat).sort((a, b) => Number(b.primary) - Number(a.primary) || a.slot - b.slot).map(carrier => ({
    ...carrier, ...carrierLayout(carrier),
    headingId: `${uid}-${carrier.key.replace(/:/g, '-')}`,
    expansionKey: `carrier:${carrier.key}`,
  })),
})))
</script>
<template>
  <div class="carrier-overview">
    <section v-for="group in groups" :key="group.rat" class="carrier-family" :aria-label="group.title">
      <h3 v-if="groups.length > 1" class="carrier-family-title">{{ group.title }}</h3>
      <div class="carrier-list">
        <section v-for="carrier in group.carriers" :key="carrier.key" class="carrier-inspector" :aria-labelledby="carrier.headingId" :data-carrier-key="carrier.key" :data-open="!!expanded[carrier.expansionKey]">
          <div class="carrier-summary">
            <header class="carrier-inspector-heading">
              <h4 :id="carrier.headingId"><strong class="carrier-band">{{ carrier.band }}</strong><span class="carrier-role">{{ carrier.title }}</span><span v-if="groups.length === 1" class="carrier-generation">{{ carrier.generation }}</span></h4>
              <span class="carrier-state" :aria-label="t(carrier.stateDescription)">{{ t(carrier.state) }}</span>
              <MetricFields class="carrier-identity" :fields="carrier.identity" />
            </header>
            <MetricFields class="carrier-essentials" :fields="carrier.summary" />
            <button type="button" class="metrics-toggle carrier-expand" :aria-expanded="!!expanded[carrier.expansionKey]" :aria-controls="carrier.headingId + '-details'" :aria-label="t('{carrier} 详细指标', { carrier: `${carrier.generation} ${carrier.title} ${carrier.band}` })" @click="$emit('toggle', carrier.expansionKey)">
              <span>{{ t('详细指标') }}</span><AppIcon name="chevronDown" :size="12" />
            </button>
          </div>
          <div v-show="expanded[carrier.expansionKey]" :id="carrier.headingId + '-details'" class="carrier-details metric-field-groups">
            <section class="metric-field-group carrier-duplex"><h5>{{ t('链路传输') }}</h5>
              <table class="carrier-link-table"><thead><tr><th scope="col">{{ t('指标') }}</th><th scope="col">{{ t('下行链路') }}</th><th scope="col">{{ t('上行链路') }}</th></tr></thead>
                <tbody><tr v-for="pair in carrier.pairs" :key="pair.key"><th scope="row">{{ t(pair.label) }}</th><td :data-metric-field="pair.downlink?.key"><span class="carrier-link-label">{{ t('下行链路') }}</span><MetricValue :value="pair.downlink?.value ?? blank()" /></td><td :data-metric-field="pair.uplink?.key"><span class="carrier-link-label">{{ t('上行链路') }}</span><MetricValue :value="pair.uplink?.value ?? blank()" /></td></tr></tbody>
              </table>
            </section>
            <section v-for="section in carrier.groups" :key="section.key" class="metric-field-group">
              <h5>{{ t(section.title) }}</h5><MetricFields :fields="section.fields" /></section>
          </div>
        </section>
      </div>
    </section>
    <p v-if="!groups.length" class="engineering-empty carrier-empty">{{ t('暂无载波信息') }}</p>
  </div>
</template>
