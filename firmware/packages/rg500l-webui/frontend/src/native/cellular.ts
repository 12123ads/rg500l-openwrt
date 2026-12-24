import { canCall } from '../rpc'
import { confirmed, diff, editUci, mayEdit, native, radio, requireRevision, revision, section, unavailable, type Fields } from './core'

export function cellularApi() {
  const version=revision()
  let plmn:Fields|undefined
  async function read(refresh=false) {
    const wan=await section('network','wan')
    if(refresh || plmn===undefined)plmn=await radio(()=>native('rg500l.mobile','plmn')).catch(()=>({}))
    const op=plmn ?? {}
    const apn=wan.proto==='rg500l'?{available:await mayEdit('network'),automatic:!wan.apn,apn:wan.apn??'',username:wan.username??'',
      has_password:!!wan.password,auth:wan.auth??'0',iptype:wan.iptype??'3'}:undefined
    return {wan,state:{phase:'idle',revision:version([wan,op.mode,op.plmn]),apn,
      native_available:typeof op.mode==='number' && await canCall('rg500l.mobile','plmn_set'),
      operator:typeof op.mode==='number'?{mode:op.mode===1?'manual':'auto',plmn:op.plmn??''}:undefined}}
  }
  return async(method:string,p:Fields)=>{
    const {wan,state}=await read(method==='refresh' || method==='operator.set')
    if(method==='status' || method==='refresh')return state
    requireRevision(state.revision,p.expected_revision)
    if(!p.confirm)throw new Error('请确认蜂窝设置')
    if(method==='operator.set'){
      const manual=p.value?.mode==='manual'
      if(!state.native_available || manual && !/^\d{5,6}$/.test(p.value?.plmn))throw new Error('运营商代码无效或权限不足')
      confirmed(await radio(()=>native('rg500l.mobile','plmn_set',{mode:manual?1:0,plmn:manual?p.value.plmn:'',act:0,confirm:true})))
      return (await read(true)).state
    }
    if(method!=='apn.set')return unavailable('运营商全网扫描')
    if(!state.apn?.available)throw new Error('本账号或当前 WAN 协议不能修改 APN')
    const form=p.value
    const desired:Fields={}
    if(form.automatic!==state.apn.automatic || (!form.automatic && form.apn!==state.apn.apn))desired.apn=form.automatic?'':form.apn
    for(const k of ['auth','iptype','username'] as const)if(!form.automatic && form[k]!==state.apn[k])desired[k]=form[k]
    if(Object.hasOwn(form,'password'))desired.password=form.password
    if(desired.auth!==undefined && !['0','1','2','3'].includes(desired.auth) || desired.iptype!==undefined && !['1','2','3'].includes(desired.iptype))
      throw new Error('无效的 WAN 认证或 IP 类型')
    await editUci([{config:'network',section:'wan',values:diff(wan,desired)}])
    return (await read()).state
  }
}
