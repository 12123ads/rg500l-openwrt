import { ref } from 'vue'
import type { LoginInfo } from './useAuth'

// The native session bridge publishes no anonymous identity or WAN address.
export function useLoginInfo() {
  return ref<LoginInfo>({sn:'',baseband:'',ipv4:'',ipv6:''})
}
