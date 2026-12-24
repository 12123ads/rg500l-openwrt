import { ref } from 'vue'
import { getSession, login as nativeLogin, logout as nativeLogout, RpcError, type Session } from '../rpc'
import { makeAdapter,type Adapter } from '../native/dispatch'
import { native, unavailable } from '../native/core'

export interface AuthState {
  authenticated:boolean; must_change:boolean; password_set:boolean; default_kind?:'sn'|'empty'|'label'
  button_auth_available?:boolean; button_auth_location?:'front'|'rear'; expires_in?:number
  setup?:'storage'|'activation'|'factory'|'password'|'complete'; setup_requires_login?:boolean
  raw1_restore?:RecoveryState; qraw_restore?:RecoveryState; fhdata_restore?:RecoveryState
  activation?:{license:'waiting'|'none'|'valid'|'not_required';rf:'pending'|'ready'|'not_required';machine:string;applying:boolean;error?:string}
}
export type FactoryPartition='raw1'|'qraw'|'fh_data'
export interface RecoveryState {size:number;state:'required'|'rebooting'|'blocked'}
export interface Raw1Preview {token:string;partition?:FactoryPartition;sn_suffix?:string;mac?:string;size:number;sha256:string}
export interface LoginInfo {sn:string;baseband:string;ipv4:string;ipv6:string}
export interface ButtonAuthReply {waiting?:boolean;expired?:boolean;expires_in?:number;authenticated?:boolean}
export const authState=ref<AuthState>(), authLoading=ref(true), authFailure=ref(''), sessionUser=ref('')
export const raw1Busy=ref(false), raw1Reconnecting=ref(false), raw1ReconnectTimedOut=ref(false)
let installed=false, generation=0, refreshing:Promise<void>|undefined
let adapter:Adapter|undefined
function accept(session:Session|null) {
  const user=session?.username ?? ''
  if (user!==sessionUser.value) {
    adapter?.close()
    adapter=user ? makeAdapter(user) : undefined
    sessionUser.value=user
  }
  authState.value={authenticated:!!session, must_change:false,password_set:true,button_auth_available:false}
  authLoading.value=false;authFailure.value=''
}
function broadcast(event:string) {
  try { localStorage.setItem('rg500l-auth-event',event+':'+Date.now()) } catch { /* Browser storage is optional. */ }
}
export async function refreshAuth() {
  if (refreshing) return refreshing
  const epoch=generation
  refreshing=getSession().then(session=>{if (epoch===generation) accept(session)}).catch(error=>{
    if(epoch===generation){authFailure.value=error instanceof Error?error.message:'无法连接设备';authLoading.value=false}
  }).finally(()=>{refreshing=undefined})
  return refreshing
}
export async function login(password:string) {
  const epoch=++generation
  const session=await nativeLogin('root',password)
  if(epoch===generation) {accept(session);broadcast('login')}
}
export async function logout() {
  ++generation
  await nativeLogout();accept(null);broadcast('logout')
}
export async function enterPanel() {
  const session=await getSession()
  if(!session) throw new RpcError(401,'请先登录')
  return {ok:true}
}
export async function changePassword(password:string,confirmation:string) {
  if(!password || password!==confirmation) throw new Error('两次输入的密码不一致')
  const session=await getSession()
  if(!session) throw new RpcError(401,'请先登录')
  const result=await native('luci','setPassword',{username:session.username,password})
  if(result.result!==true) throw new Error('设备未确认修改密码')
  broadcast('change')
}
export async function readLoginInfo(_signal?:AbortSignal):Promise<LoginInfo> {
  throw new RpcError(401,'设备详细信息需要登录')
}
export async function buttonAuth(_action:'start'|'poll'|'cancel',_challenge:string,_acceptCurrent?:()=>boolean):Promise<ButtonAuthReply> { return unavailable('按键登录') }
export async function activateDevice(_code:string):Promise<void> {return unavailable('Air6 激活')}
export async function deferActivation():Promise<void> {return unavailable('Air6 激活')}
export async function uploadRaw1(_file:File,_partition?:FactoryPartition):Promise<Raw1Preview> {return unavailable('该机型的原厂分区恢复')}
export async function restoreRaw1(_token:string,_sn:string,_own:boolean,_partition?:FactoryPartition) {return unavailable('该机型的原厂分区恢复')}
export function beginRaw1Reconnect() {return unavailable('该机型的原厂分区恢复')}
export function stopRaw1Reconnect() {raw1Reconnecting.value=false;raw1ReconnectTimedOut.value=false}

export function installAuth() {
  if(installed)return
  installed=true
  const transport=window.fetch.bind(window)
  window.fetch=async(input,init)=>{
    const url=new URL(input instanceof Request?input.url:input.toString(),location.href)
    if(url.origin!==location.origin || !/^\/(?:rg500l-webui\/)?api\//.test(url.pathname))return transport(input,init)
    const request=new Request(url,input instanceof Request?input:init)
    const reply=(id:unknown,result:unknown)=>Response.json({jsonrpc:'2.0',id,result})
    if(url.pathname==='/api/auth'){
      const {id,method}=await request.json()
      if(method==='auth.status'){
        await refreshAuth()
        const boot=authState.value?.authenticated ? await native('file','read',{path:'/proc/sys/kernel/random/boot_id'}).catch(()=>undefined):undefined
        return reply(id,{...authState.value,boot_token:boot?.data?.trim()})
      }
      throw new Error('不支持此认证请求')
    }
    if(!adapter) throw new RpcError(401,'请先登录')
    try { return await adapter.request(url,request) }
    catch(e) {
      if(e instanceof RpcError && e.code===401) {++generation;accept(null)}
      throw e
    }
  }
  window.addEventListener('rg500l-session-expired',()=>{++generation;accept(null)})
  void refreshAuth()
  const visible=()=>{if(!document.hidden)void refreshAuth()}
  document.addEventListener('visibilitychange',visible);window.addEventListener('focus',visible)
  window.addEventListener('pageshow',e=>{if(e.persisted)void refreshAuth()})
  window.addEventListener('storage',e=>{if(e.key==='rg500l-auth-event'){++generation;if(e.newValue?.startsWith('logout:'))accept(null);void refreshAuth()}})
  window.setInterval(()=>{if(authState.value?.authenticated)visible()},60000)
}
