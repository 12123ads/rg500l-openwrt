import { inject, provide, type InjectionKey } from 'vue'
import { TrafficTimeline } from '../data/trafficTimeline.ts'

// One bounded 15-second timeline per authenticated shell. Page changes release
// every timer/stream, but a quick return can reuse visible history. Logout drops
// the provider and cannot expose the previous session's presentation history.
export class TrafficChartState {
  readonly timeline = new TrafficTimeline()
  private network = ''
  private boot = ''
  accept(network: string, boot: string, down: number | null, up: number | null, now: number, reduced: boolean) {
    if ((network && this.network && network !== this.network) || (boot && this.boot && boot !== this.boot)) this.timeline.reset()
    if (network) this.network = network
    if (boot) this.boot = boot
    if (down === null && up === null) this.timeline.suspend(now)
    else this.timeline.set(down, up, now, reduced)
  }
}
const key: InjectionKey<TrafficChartState> = Symbol('traffic-chart')
export function provideTrafficChart() { provide(key, new TrafficChartState()) }
export function useTrafficChart() { return inject(key, undefined) ?? new TrafficChartState() }
