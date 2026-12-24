import { call, canCall, RpcError } from '../rpc'
import { UciTransaction, type SectionEdit } from '../uci'
import { native, section, diff, rows, requireRevision, revision, type Fields } from './core'

const flags:Record<string,boolean>={enabled:false,enable_upnp:true,enable_natpmp:true,secure_mode:true,igdv1:true,log_output:false,
  system_uptime:true,use_stun:false,ipv6_disable:false}
const textOptions='download upload port uuid serial_number model_number notify_interval clean_ruleset_threshold clean_ruleset_interval presentation_url upnp_lease_file stun_host stun_port external_iface external_iface6 external_zone external_ip internal_iface'.split(' ')
const ruleKeys=['comment','ext_ports','int_addr','int_ports','action']
const flag=(v:unknown,def:boolean)=>v==null?def:['1','on','yes','true'].includes(String(v))

interface Entry {id:string;values:Record<string,string>}
async function writeRows(pkg:string,type:string,raw:Fields,edits:SectionEdit[],desired:Entry[],reorder=false){
  const trx=new UciTransaction()
  const old=Object.keys(raw).sort((a,b)=>raw[a]['.index']-raw[b]['.index'])
  const keys=old.filter(id=>raw[id]['.type']===type), removed=keys.filter(id=>!desired.some(item=>item.id===id))
  for(const {id,values} of desired){
    if(keys.includes(id) && Object.keys(values).length)edits.push({config:pkg,section:id,values})
    else if(!keys.includes(id) && !/^new-\d+$/.test(id))throw new Error('配置节已变化')
  }
  if(new Set(desired.map(e=>e.id)).size!==desired.length)throw new Error('重复的配置节')
  if(edits.some(e=>Object.keys(e.values).length))await trx.stage(edits)
  for(const id of removed)await trx.structure(pkg,'delete',{section:id})
  const ids:string[]=[]
  for(const item of desired)ids.push(keys.includes(item.id)?item.id:await trx.structure(pkg,'add',{type,values:item.values}))
  if(reorder){
    const expected=[...keys.filter(id=>!removed.includes(id)),...ids.filter(id=>!keys.includes(id))]
    if(ids.join('\n')!==expected.join('\n')){
      const staged=await section(pkg), names=Object.keys(staged).sort((a,b)=>staged[a]['.index']-staged[b]['.index'])
      let i=0
      await trx.structure(pkg,'order',{sections:names.map(id=>staged[id]['.type']===type?ids[i++]:id)})
    }
  }
  if(trx.owned)await trx.apply()
}
export function serviceApi(user:string){
  const upVersion=revision(),sshVersion=revision(),keysVersion=revision()
  const mappings=new Map<string,string>()
  async function upState(raw:Fields) {
    const [service,list]=await Promise.all([native('rc','list',{name:'miniupnpd'}),native('luci.upnp','get_status')])
    const running=service.miniupnpd?.running===true,c=raw.config
    if(!c || !Array.isArray(list.rules))throw new Error('UPnP 原生接口未就绪')
    const writable=await canCall('luci.upnp','delete_rule')
    const active=rows(list.rules).map(r=>{
      const id=JSON.stringify([r.proto,r.extport,r.intaddr,r.intport])
      mappings.set(id,String(r.num))
      return {id,proto:r.proto,extport:r.extport,intaddr:r.intaddr,intport:r.intport,host:r.host_hint??'',
        description:r.descr,expires:r.expires,deletable:writable}
    })
    return {available:!!service.miniupnpd,running,backend:'fw4',mappings:active,mappings_readable:true,upnp:running&&flag(c.enable_upnp,true),
      natpmp:running&&flag(c.enable_natpmp,true),pcp:running?'unknown':'stopped',custom_config:c.config_file??''}
  }
  async function upnp(method:string,p:Fields):Promise<Fields>{
    const raw=await section('upnpd'),c=raw.config
    if(!c)throw new Error('未安装 UPnP')
    const runtime=await upState(raw)
    if(method==='upnp.status')return runtime
    const settings:Fields={}
    for(const [key,def] of Object.entries(flags))settings[key]=flag(c[key],def)
    for(const key of textOptions)settings[key]=c[key]??''
    const rules=Object.entries(raw).filter(([,v])=>v['.type']==='perm_rule').map(([id,v])=>({id,...Object.fromEntries(ruleKeys.map(k=>[k,v[k]??'']))}))
    const rev=String(upVersion(raw))
    if(method==='upnp.get'){
      const [net,fw]=await Promise.all([native('network.interface','dump'),section('firewall')])
      return {settings,rules,revision:rev,runtime,interfaces:rows(net.interface).map(i=>i.interface),
        zones:Object.values(fw).filter(v=>v['.type']==='zone').map(v=>v.name)}
    }
    requireRevision(rev,p.revision)
    if(method==='upnp.delete'){
      const row=runtime.mappings.find(m=>m.id===p.id)
      if(!row?.deletable)throw new Error('这条映射已经变化')
      const r=await native('luci.upnp','delete_rule',{token:mappings.get(row.id)})
      if(r.result!=='OK'||(await upState(raw)).mappings.some(m=>m.id===row.id))throw new Error('尚未确认删除映射')
    }else if(method==='upnp.apply'){
      if(runtime.custom_config)throw new Error('服务使用自定义配置')
      const newValues:Fields={}
      for(const k of Object.keys(settings))if(p.settings[k]!==settings[k])newValues[k]=k in flags?(p.settings[k]?'1':'0'):p.settings[k]
      const desired=rows(p.rules).map(r=>({id:r.id,values:diff(raw[r.id]??{},Object.fromEntries(ruleKeys.map(k=>[k,r[k]])))}))
      await writeRows('upnpd','perm_rule',raw,[{config:'upnpd',section:'config',values:diff(c,newValues)}],desired,true)
    }else throw new Error('不支持此 UPnP 操作')
    return upnp('upnp.get',{})
  }

  const keyfile='/etc/dropbear/authorized_keys'
  async function readKeys():Promise<string>{
    try{return (await call<Fields>('file','read',{path:keyfile})).data??''}
    catch(e){if(e instanceof RpcError && e.code===4)return '';throw e}
  }
  const supported=['ssh-ed25519','ssh-rsa','ecdsa-sha2-nistp256','ecdsa-sha2-nistp384','ecdsa-sha2-nistp521']
  async function keyInfo(line:string,i:number) {
    // OpenSSH options may contain spaces inside quoted strings. Preserve the
    // original line even when its attributes cannot be represented in the UI.
    const m=line.match(/(?:^|\s)(ssh-[\w@.-]+|ecdsa-[\w@.-]+|sk-[\w@.-]+)\s+([A-Za-z0-9+/]+={0,2})(?:\s+(.*))?$/)
    let valid=false,fingerprint=''
    if(m)try{
      const bytes=Uint8Array.from(atob(m[2]!),c=>c.charCodeAt(0))
      const len=new DataView(bytes.buffer).getUint32(0)
      valid=len===m[1]!.length && bytes.length>4+len && new TextDecoder().decode(bytes.subarray(4,4+len))===m[1]
      if(valid && crypto.subtle){const hash=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));fingerprint='SHA256:'+btoa(String.fromCharCode(...hash)).replace(/=+$/,'')}
    }catch{valid=false}
    return {id:String(i),algorithm:m?.[1]??'',public_key:line,comment:m?.[3]??'',valid,supported:!!m && supported.includes(m[1]!),fingerprint}
  }
  async function access(method:string,p:Fields):Promise<Fields>{
    if(method==='access.status')return {authenticated:!!user,password_set:true}
    const [raw,net,text]=await Promise.all([section('dropbear'),native('network.interface','dump'),readKeys()])
    const keyRev=String(keysVersion(text)),sshRev=String(sshVersion(raw))
    const lines=text.split('\n'), keys=await Promise.all(lines.map((l,i)=>l.trim()&&!l.trim().startsWith('#')?keyInfo(l,i):null))
    const instances=Object.entries(raw).filter(([,v])=>v['.type']==='dropbear').map(([id,c])=>({id,interface:c.DirectInterface??c.Interface??'',port:Number(c.Port??22),
      enabled:flag(c.enable,true),password_auth:flag(c.PasswordAuth,true),root_password_auth:flag(c.RootPasswordAuth,true),gateway_ports:flag(c.GatewayPorts,false),root_login:flag(c.RootLogin,true)}))
    if(method==='access.get')return {password_set:true,ssh_available:true,instances,interfaces:rows(net.interface).map(i=>i.interface),
      revision:sshRev,keys:keys.filter(Boolean),keys_revision:keyRev,key_algorithms:supported}
    if(method==='access.ssh'){
      requireRevision(sshRev,p.revision)
      const desired=rows(p.instances).map(r=>{
        const before=instances.find(i=>i.id===r.id), c=raw[r.id]??{},v:Record<string,string>={}
        if(!Number.isInteger(r.port)||r.port<1||r.port>65535)throw new Error('端口无效')
        for(const [ui,native] of Object.entries({enabled:'enable',password_auth:'PasswordAuth',root_password_auth:'RootPasswordAuth',root_login:'RootLogin',gateway_ports:'GatewayPorts',port:'Port',interface:c.DirectInterface?'DirectInterface':'Interface'})){
          if(before && r[ui]===(before as Fields)[ui])continue
          v[native]=typeof r[ui]==='boolean'?(native==='enable'?(r[ui]?'1':'0'):(r[ui]?'on':'off')):String(r[ui])
        }
        return {id:r.id,values:v}
      })
      await writeRows('dropbear','dropbear',raw,[],desired)
    }else if(method==='access.key_add'||method==='access.key_remove'){
      requireRevision(keyRev,p.revision)
      let next:string
      if(method==='access.key_remove'){
        const i=Number(p.id)
        if(!keys[i] || String(i)!==p.id)throw new Error('公钥记录已变化')
        next=lines.filter((_,n)=>n!==i).join('\n')
      }else{
        const add=String(p.text).trim().split(/\r?\n/)
        if(!add.length||add.length>16||String(p.text).length>32768)throw new Error('公钥数量或长度超限')
        for(const line of add){
          const k=await keyInfo(line,0)
          if(!k.valid || !k.supported || !line.startsWith(k.algorithm+' '))throw new Error('仅支持有效的 OpenSSH 公钥')
          if(lines.includes(line))throw new Error('公钥已存在')
        }
        next=text+(text&&!text.endsWith('\n')?'\n':'')+add.join('\n')+'\n'
      }
      if(await readKeys()!==text)throw new Error('公钥记录已变化，请刷新')
      await call('file','write',{path:keyfile,data:next,mode:384})
      if(await readKeys()!==next)throw new Error('公钥写入未确认')
    }else throw new Error('不支持此账户操作')
    return access('access.get',{})
  }
  return {upnp,access}
}
