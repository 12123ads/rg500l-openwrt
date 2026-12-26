import { ref } from 'vue'

// The board default also labels the page while the hostname request is in flight.
export const deviceName = ref('RG500L')

export async function loadDeviceName() {
  try {
    const response = await fetch('/cgi-bin/rg500l-hostname', { cache: 'no-store', credentials: 'omit' })
    if (response.ok) {
      const name = (await response.text()).trim()
      if (/^[a-z\d][a-z\d._-]{0,63}$/i.test(name)) deviceName.value = name
    }
  } catch { /* Keep the board name if the device is temporarily unreachable. */ }
}
