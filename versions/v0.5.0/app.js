'use strict';
const $=id=>document.getElementById(id), put=(id,text)=>$(id).textContent=text;
const api='/api/v1/runs', modes=['直行','左转','右转'];
const pct=v=>(v*100).toFixed(1)+'%', clock=v=>new Date(v).toLocaleTimeString('zh-CN',{hour12:false});
let meta,base,cursor=0,filter='all',auto=true,pinned=false,current=null,lastHealth=null,lastDog=null,offline=false;
let items=[],frames=[],responses=new Map(),alerts=0;
const lastLogs=new Map();
const age=e=>Math.max(0,Math.floor((Date.now()-Date.parse(e.occurred_at))/1000));
function add(el,tag,value='',cls=''){
 const n=document.createElement(tag);n.className=cls;n.textContent=value;el.append(n);return n
}
function status(id,label,cls){put(id,label);$(id).className=cls}
function draw(pts){
 const g=$('map');g.replaceChildren();
 function shape(tag,attrs){let n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const k in attrs)n.setAttribute(k,attrs[k]);g.append(n)}
 const line=(x1,y1,x2,y2,stroke,w=1)=>shape('line',{x1,y1,x2,y2,stroke,'stroke-width':w});
 for(let i=1;i<8;i++){line(20*i,8,20*i,135,'#ffffff23');line(6,15*i,154,15*i,'#ffffff18')}
 let x=80,y=120;
 const k=64/Math.max(.25,...pts.map(([a,b])=>Math.hypot(a,b)));
 shape('circle',{cx:x,cy:y,r:5,fill:'white'});
 for(const [a,b,t] of pts){
   const u=80-b*k,v=120-a*k;line(x,y,u,v,'#81edd4',2.5);x=u;y=v;
   shape('circle',{cx:x,cy:y,r:3.5,fill:'#81edd4'});line(x,y,x-9*Math.sin(t),y-9*Math.cos(t),'#ffd176',2)
 }
}
function select(e,freeze){
 pinned=freeze;current=e;
 const p=e.payload,d=responses.get(p.frame_ts)?.payload;
 const src=base+'/frames/'+p.frame_id;
 if($('image').getAttribute('src')!==src){
   $('image').hidden=true;$('mini').hidden=true;$('badge').hidden=true;$('empty').hidden=false;put('empty','正在读取图像');
   $('image').onload=()=>{$('empty').hidden=true;$('image').hidden=false;$('mini').hidden=false;$('badge').hidden=false};
   $('image').onerror=()=>{put('empty','证据图像读取失败')};$('image').src=src;
 }
 put('instruction',p.instruction||'未提供指令');put('badge','#'+p.frame_id+'　'+p.size.join(' × '));
 put('direction',modes[p.mode]);put('stop',pct(p.stop_prob));put('angle',(p.waypoints[4][2]*180/Math.PI).toFixed(1)+'°');
 put('latency',d?.infer_time_ms==null?'—':d.infer_time_ms+' ms');
 put('source',e.mode==='simulation'?'模拟帧':'VLN /frame · '+(p.cached?'启动前缓存':'服务器决策帧'));
 put('stamp','服务端 '+clock(p.frame_ts*1000)+'　接收 '+clock(e.occurred_at));
 put('details',JSON.stringify(p,null,2));draw(p.waypoints);
 for(const n of $('frames').children)n.classList.toggle('active',+n.dataset.id===p.frame_id);
 for(const n of $('feed').children)n.classList.toggle('selected',+n.dataset.ts===p.frame_ts);
 refresh();
}
function refresh(){
 if(!meta)return;
 if(meta.replay||meta.mode==='simulation'){
  status('server','VLN · 离线','');status('dog','Go2 · 离线','');
 }else{
  const ready=!offline&&lastHealth&&age(lastHealth)<18&&lastHealth.type==='system.health';
  status('server',ready?'VLN 已连接':'VLN 未确认',ready?'good':'bad');
  const ok=!offline&&lastDog&&age(lastDog)<15&&lastDog.type==='system.heartbeat';
  status('dog',ok?'Go2 日志在线':lastDog?'Go2 日志中断':'Go2 未接入',ok?'good':'bad');
 }
 if(!current)return;
 const sec=age(current),old=pinned||current.payload.cached||meta.replay||meta.mode!=='live'||sec>5||offline;
 status('fresh',pinned?'查看历史':meta.replay||meta.mode!=='live'?'离线帧':current.payload.cached?'启动前缓存':offline?'连接中断':sec>5?'已停更 '+sec+' 秒':'新帧 · '+sec+' 秒前',old?'bad':'good');
}
function visible(e){
 return filter==='all'||(filter==='ai'&&isAI(e))||(filter==='dialog'&&e.source!=='go2'&&!isAI(e))||(filter==='dog'&&e.source==='go2')||(filter==='warn'&&e.payload.level!=='info')
}
const isAI=e=>e.mode==='replay'&&!!e.task_id;
const verdicts={CORRECT:'位置符合',INCORRECT:'位置不符',UNCERTAIN:'证据不足'};
function aiCard(e,box){
 const p=e.payload;
 if(e.type==='planner.requested')add(box,'small','回放编号 '+e.task_id+' · 仅分析历史证据');
 if(e.type==='tool.completed'&&p.result?.instruction)add(box,'small','原 VLN 指令　'+p.result.instruction);
 if(p.arguments)add(box,'small','参数 '+JSON.stringify(p.arguments));
 if(p.recorded_instruction)add(box,'small','原 VLN 指令　'+p.recorded_instruction);
 if(p.verdict){
  add(box,'b','视觉判断 · '+verdicts[p.verdict]+'　/　未确认停稳');
  add(box,'small','共复核 '+p.reviewed.length+' 帧 · 仅视觉参考，未改变任务状态');
 }
 const stats=[];
 if(p.duration_ms!=null)stats.push(p.duration_ms+' ms');
 if(p.usage?.total_tokens!=null)stats.push(p.usage.total_tokens+' tokens');
 if(p.total_usage!=null)stats.push('本轮共 '+p.total_usage+' tokens');
 if(stats.length)add(box,'small',stats.join(' · '));
 for(const id of p.frames||[]){
   const f=frames.find(r=>r.payload.frame_id===id);
   if(f)add(box,'button','帧 #'+id).onclick=()=>select(f,true);
 }
}
function card(e){
 if(!visible(e))return;
 const p=e.payload,box=add($('feed'),'article','','event '+e.source+' '+p.level),h=add(box,'div');
 const labels={planner:'规划',model:'工具选择',tool:'工具调用',verifier:'终点验收',review:'回放异常'};
 const label=isAI(e)?'回放 · '+({pc:'系统',qwen:'千问',tools:'工具返回'}[e.source]||e.source)+' / '+labels[e.type.split('.')[0]]:
 e.source==='go2'?'Go2 / '+(p.module||'日志'):e.source==='pc'?'系统 → VLN':'VLN → 系统';
 add(h,'b',label);add(h,'time',(p.history?'启动记录 · ':'')+(p.device_time?.includes?.('T')?p.device_time.slice(11,19):clock(e.occurred_at)));
 add(box,'p',(p.level==='warn'?'⚠ 告警　':p.level==='error'?'错误　':'')+p.message);
 if(p.instruction&&e.type!=='evidence.received')add(box,'small',p.instruction);
 if(isAI(e))aiCard(e,box);
 if(e.type==='inference.requested')add(box,'small',p.reset?'重置推理历史':'沿用推理历史');
 if(p.stop_prob!=null)add(box,'small',modes[p.mode]+'　停止概率 '+pct(p.stop_prob)+(p.infer_time_ms!=null?'　推理 '+p.infer_time_ms+' ms':''));
 if(p.frame_ts){
  box.dataset.ts=p.frame_ts;
  const target=frames.find(f=>f.payload.frame_ts===p.frame_ts);
  if(target)add(box,'button','查看帧 #'+target.payload.frame_id).onclick=()=>select(target,true)
 }
 const details=add(box,'details');add(details,'summary','事件详情　#'+e.sequence);add(details,'pre',JSON.stringify(e,null,2));
 if($('feed').children.length>350)$('feed').firstChild.remove();
}
function renderFeed(){
 $('feed').replaceChildren();
 items.filter(visible).slice(-350).forEach(card);
 $('feed').scrollTop=$('feed').scrollHeight
}
function ingest(e){
 const p=e.payload;
 if(e.type==='system.health'||e.source==='vln'&&e.type==='system.failed')lastHealth=e;
 if(e.type==='system.heartbeat'||e.type==='system.disconnected')lastDog=e;
 if(p.quiet)return;
 if(isAI(e)){
  if(e.type==='planner.requested')put('audit','六帧回放中');
  if(e.type==='review.failed')put('audit','回放未完成');
  if(e.type==='verifier.completed')put('audit','回放 · '+verdicts[p.verdict]);
 }
 if(e.type.startsWith('inference.'))put('phase',({'inference.failed':'推理中断','inference.completed':'推理验证结束 · 未执行运动'})[e.type]||'推理验证中');
 if(e.type==='system.log'&&p.level==='info'){
  const key=p.module+'|'+p.message;
  if(lastLogs.has(key)&&Date.parse(e.occurred_at)-lastLogs.get(key)<300000)return;
  lastLogs.set(key,Date.parse(e.occurred_at));
  if(lastLogs.size>500)lastLogs.delete(lastLogs.keys().next().value);
 }
 if(e.type==='inference.response'){
  responses.set(p.frame_ts,e);
  if(responses.size>2000)responses.delete(responses.keys().next().value);
  if(current?.payload.frame_ts===p.frame_ts)select(current,pinned);
 }
 if(p.level!=='info')put('warn','异常 '+(++alerts));
 if(e.type==='evidence.received'){
  frames.push(e);
  const btn=add($('frames'),'button');btn.dataset.id=p.frame_id;
  const thumb=add(btn,'img');thumb.loading='lazy';thumb.src=base+'/frames/'+p.frame_id;thumb.alt='帧 '+p.frame_id;
  add(btn,'span','#'+p.frame_id);btn.onclick=()=>select(e,true);
  if($('frames').children.length>60)$('frames').firstChild.remove();
  if(!pinned){select(e,false);$('frames').scrollLeft=$('frames').scrollWidth}
 }
 items.push(e);if(items.length>2000)items.shift();
 if(frames.length>2000)frames.shift();
 if(e.type==='evidence.received'){
  for(const b of $('feed').children)if(+b.dataset.ts===p.frame_ts&&!b.querySelector('button'))add(b,'button','查看帧 #'+p.frame_id).onclick=()=>select(e,true)
 }
 card(e);
 if(auto)$('feed').scrollTop=$('feed').scrollHeight
}
document.querySelectorAll('[data-filter]').forEach(n=>n.onclick=()=>{
 filter=n.dataset.filter;document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('active',b===n));renderFeed()
});
$('feed').onscroll=()=>{let n=$('feed');auto=n.scrollTop+n.clientHeight>=n.scrollHeight-24};
$('follow').onclick=()=>{auto=true;$('feed').scrollTop=$('feed').scrollHeight};
$('latest').onclick=()=>{if(frames.length){select(frames.at(-1),false);$('frames').scrollLeft=$('frames').scrollWidth}};
async function read(url){
 const r=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(4500)});
 if(!r.ok)throw Error('HTTP '+r.status);return r.json()
}
async function poll(){
 let delay=700;
 try{
  if(!meta){
   meta=(await read(api))[0];base=api+'/'+meta.run_id;
   put('env',meta.replay?'历史回放':meta.mode==='live'?'实时观测':'模拟环境');
   put('run',meta.run_id);
  }
  const page=await read(base+'/events?after='+cursor+'&limit=100');
  for(const e of page.events){
   if(e.sequence<=cursor)continue;
   if(e.schema_version!==1||e.sequence!==cursor+1||e.run_id!==meta.run_id)throw Error('事件序号或版本异常');
   ingest(e);cursor=e.sequence
  }
  if(page.events.length===100)delay=20;
  offline=false;status('ui','UI 在线','good');put('updated','已同步 #'+cursor+' · '+clock(Date.now()));
 }catch(err){offline=true;status('ui','同步中断','bad');put('updated',err.message+' · 正在重连');delay=2000;
   if(meta){try{const latest=(await read(api))[0];if(latest.run_id!==meta.run_id)location.reload()}catch{}}
 }
 refresh();setTimeout(poll,delay)
}
if(new URLSearchParams(location.search).get('tab')==='qwen')document.querySelector('[data-filter="ai"]').click();
poll();
