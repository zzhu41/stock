/* Offline projections. No writes, no implicit access to the personal ledger. */
(() => {
"use strict";
const models = {V14_cash:"V14 估值缺失压力", V14:"V14 核心（不含溢价限制）", R2:"V12-R2",
  base_sqrt:"三弱空仓", shock_sqrt:"同步急跌", strict_sqrt:"广泛弱势"};
const colors=["#67dfbf","#f3bf77","#ad9afa","#70aeff","#ec899b"];
const clocks={close:"同收盘",open:"次日开盘",lag:"次日收盘"};
const pct=(n,p=2)=>finite(n)?(n*100).toFixed(p)+"%":"—";
const num=(n,p=0)=>finite(n)?n.toLocaleString("zh-CN",{maximumFractionDigits:p}):"—";
const val=x=>esc(x??"—");
const stamp=x=>val(x?.replace("T"," ").replace(/(\.\d+)?\+08:00$/,""));
const gain=x=>`<span class="${cls(x)}">${finite(x)?fmtPct(x*100):"—"}</span>`;
const chartMap=new Map();
let data=null, result=null, requestId=0, nowTab="";
const asset=c=>`<span class="asset">${val(data?.names?.[c]||c)}<i>${c&&c!=="CNY"?esc(c):""}</i></span>`;
const card=(k,v,s="")=>`<div><label>${k}</label><b>${v}</b>${s?`<small>${s}</small>`:""}</div>`;
const pair=(k,v)=>`<div class="line"><span>${k}</span><span>${v}</span></div>`;
const tag=(v,k="")=>`<span class="pill ${k}">${v}</span>`;
const empty=s=>`<div class="empty">${s}</div>`;
const panel=(name,content,link="")=>`<article class="panel"><div class="row between"><h2>${name}</h2>${link}</div><div class="gap"></div>${content}</article>`;
const title=(k,v,extra="")=>`<div class="section-head"><div><h2>${k}</h2><p>${v}</p></div>${extra}</div>`;
const note=s=>`<div class="note">${s}</div>`;
const list=(xs,msg)=>xs?.length?`<ul class="alist">${xs.map(x=>`<li>${esc(x)}</li>`).join("")}</ul>`:note(msg);
const table=(headers,rows)=>`<div class="table-wrap"><table><thead><tr>${headers.map(v=>`<th>${v}</th>`).join("")}</tr></thead>
<tbody>${rows.map(row=>`<tr>${row.map(x=>`<td>${x}</td>`).join("")}</tr>`).join("")}</tbody></table>${rows.length?"":empty("暂无匹配记录")}</div>`;
const bar=(value,color)=>`<div class="bar"><i style="width:${finite(value)?Math.max(0,Math.min(100,value*100)):0}%;background:${color}"></i></div>`;
const heat=v=>finite(v)?`<span class="heat ${cls(v)}" style="background:rgba(${v>0?"244,105,103":"58,199,151"},${Math.min(.25,Math.abs(v)*1.1+.04)})">${fmtPct(v*100)}</span>`:"—";
function clear(root){for(const [id,obj] of chartMap)if(root.contains(obj.getDom())){obj.dispose();chartMap.delete(id);}}
function graph(id,dates,lines,unit="",log=false){
  const el=$("#"+id); if(!el || !dates.length || !el.clientWidth)return;
  if(!window.echarts){el.innerHTML=empty("图表资源不可用");return;}
  let obj=chartMap.get(id);
  if(!obj){obj=echarts.init(el);chartMap.set(id,obj);}
  obj.setOption({animation:false,grid:{left:58,right:25,top:47,bottom:36},
    color:colors,legend:{left:9,top:2,type:"scroll",textStyle:{color:"#bbcbd8"}},
    tooltip:{trigger:"axis",confine:true,renderMode:"richText",backgroundColor:"#192635",borderColor:"#354653",textStyle:{color:"#dae6ef"}},
    xAxis:{data:dates,type:"category",axisLabel:{color:"#98aabc",hideOverlap:true},axisLine:{lineStyle:{color:"#2c3e50"}}},
    yAxis:{type:log?"log":"value",scale:true,axisLabel:{color:"#98aabc",formatter:x=>num(x,3)+unit},splitLine:{lineStyle:{color:"#223140"}}},
    dataZoom:[{type:"inside"}],series:lines.map(([name,points],i)=>({name,type:"line",data:points.map(x=>finite(x)?+x.toFixed(unit?2:4):null),showSymbol:dates.length<4,
      lineStyle:{width:i?1.7:2.5,type:i===1?"dashed":"solid"},areaStyle:i?undefined:{opacity:.055}}))},true);
}
const shape=a=>a.target==="CNY"?"空仓 · 现金":a.target==="511880"?"货币 ETF 停靠":val(data.names[a.target]||a.target);
function overview(){
  const s=data.strategy,a=s.accounts?.v14, flow=s.mode==="forward", m=s.market||{}, lab=data.lab.health||{};
  const caption=!a?"等待生成":!flow?"预览 · 未计入净值":s.date===data.today?"当日虚拟记录":"历史虚拟记录";
  const ratio=a?.risk_weight;
  const weight=Object.entries(a?.weights||{}).filter(([k,w])=>w>0).map(([k,w])=>`${asset(k)}　${pct(w,1)}`).join("　");
  const intro=`<div class="columns">
    <article class="panel hero">
    <div class="row between"><h2 style="font-size:17px">V14 动态防御</h2>${tag(caption,flow&&s.date===data.today?"ok":"alert")}</div>
    ${a?`<div class="lead"><div><div class="hint">${flow?"虚拟持仓":"模型预览"} · ${val(s.date)}</div>
    <h2>${shape(a)}</h2><div class="explain">${val(a.reason)}</div></div>
    <div class="portion" style="--pct:${finite(ratio)?pct(ratio):"0%"}"><div><b>${pct(ratio,1)}</b><small>风险仓位</small></div></div></div>
    ${pair("核心目标",asset(a.intended)+(finite(a.desired_risk)?"　"+pct(a.desired_risk,1):""))}
    ${pair(flow?"模拟配置":"预览配置",weight||"—")}
    ${pair("抄底保护",a.locked?"剩余 "+num(a.lock_remaining)+" 个交易日":"未锁仓")}
    ${pair("独立净值",flow?fmtNum(a.nav,4):"待首个有效交易窗口")}`:empty("暂无可核验的 V14 记录，不沿用旧版本信号。")}
    </article>
    ${panel("市场风险开关",`<div class="cards">${card("沪深300 偏离 MA180",gain(m.bench_ma180))}
      ${card("境内双弱",num(m.weak)+" / "+num(m.domestic),"20 日及 60 日动量非正")}</div><div class="gap"></div>
      ${pair("外部强势品种",m.leaders?.map(asset).join("　")||(m.valid?"暂无":"—"))}
      ${pair("广泛弱势",m.strict_veto==null?"—":tag(m.strict_veto?"触发":"未触发",m.strict_veto?"alert":"ok"))}
      ${pair("同步急跌清仓",m.shock_veto==null?"—":tag(m.shock_veto?"触发":"未触发",m.shock_veto?"alert":"ok"))}
      ${note("仅按策略池判断。V14 在广泛弱势叠加境内与外部两组同步急跌时清仓。普通目标三弱或跨境估值限制也可能导致空仓。")}`,'<a href="#market">查看全市场 ↗</a>')}
    </div>`;
  const snap=data.indicators, rows=Object.entries(snap.assets||{}).filter(([c])=>c!=="511880").sort((a,b)=>b[1].score-a[1].score);
  const heatmap=table(["策略池 · 评分降序","趋势评分","当日","5 日","20 日","60 日","偏离 MA250","偏离 MA500","量比"],
    rows.map(([c,r])=>[asset(c),fmtNum(r.score,1),heat(r.ret1),heat(r.mom5),heat(r.mom20),heat(r.mom60),heat(r.ma250),heat(r.ma500),fmtNum(r.volume_ratio)]));
  const warn=lab.issues||[];
  const heading=title("策略总览",`快照 ${stamp(s.quote_time||s.date)}　·　虚拟观察，不自动下单`,
    `<a href="#lab">${tag(warn.length?num(warn.length)+" 项数据提示":"研究与数据 ↗",warn.length?"alert":"ok")}</a>`);
  $("#overview").innerHTML=heading+intro+`<div class="block columns even">${
    panel("抄底与退出",`<div class="row"><label class="dim">观察标的</label><select id="inspect">${rows.map(([c])=>`<option value="${c}">${val(data.names[c])} ${c}</option>`).join("")}</select></div><div id="details" class="standalone"></div>`,tag(val(snap.date)))}
    ${panel("回测与执行差异",`<div id="riskExamples">读取冻结历史…</div>${note("2014/01/02 至 2026/09/24，同收盘、单边 1 bp。核心模型没有历史同步估值约束。压力情景假设无法核验估值，不等同于实际业绩。")}`,'<a href="#test">更改成本与时点 ↗</a>')}
    </div><div class="block">${panel("趋势与长期位置",heatmap+note("按各 ETF 自身有效报价计算。红色为正，绿色为负。量比为当时累计量相对前 20 个报价日的均量。"),tag(val(snap.date)))}</div>`;
  const select=$("#inspect");
  if(snap.assets?.[a?.intended]&&a.intended!=="511880") select.value=a.intended;
  function details(){
    const v=snap.assets?.[select.value];
    if(!v){$("#details").innerHTML=empty("暂无指标快照");return;}
    const dip=v.mom5<=-.08&&v.ma250<-.20,vol=v.mom5<=-.04&&v.ma250<-.1&&v.volume_ratio>=2;
    const weak=Math.max(v.mom20,v.mom60,v.score)<=0;
    $("#details").innerHTML=`<div class="cards">${card("偏离 MA500",gain(v.ma500))}${card("前期日波动",pct(v.vol20))}</div>
      ${pair("候选条件",[dip?"深跌":"",vol?"放量":"",weak?"普通仓三弱":""].filter(Boolean).join(" · ")||"均未满足")}
      ${pair("相对已披露净值",v.premium?.reference_date?gain(v.premium.spread)+"　"+val(v.premium.reference_date):"—")}
      ${note("仅检查单个标的，需结合排序、锁仓和市场开关。滞后净值估算不代表实时溢价。")}`;
  }
  select.onchange=details;details();
  const box=$("#riskExamples");
  Promise.all(["V14_cash","V14","R2"].map(model=>get("/api/replay?compare=none&model="+model))).then(values=>{
    box.innerHTML=table(["冻结回测","年化","最大回撤"],values.map(({main:x})=>[models[x.model],gain(x.metrics.cagr),gain(x.metrics.mdd)]));
  }).catch(()=>box.innerHTML=note("冻结回放暂不可用。"));
}

function market(){
 const h=data.hub,b=h.breadth||{},mas=["ma20","ma60","ma250","ma500"];
 const breadth=`<div class="cards">${card("上涨",`<span class="up">${num(b.up)}</span>`)}${card("下跌",`<span class="down">${num(b.down)}</span>`)}${card("平盘",num(b.flat))}</div>
 <div class="bar standalone">${["up","flat","down"].map((k,i)=>`<i style="background:${["#fa8883","#6c8095","#55cea2"][i]};width:${b.quoted?100*b[k]/b.quoted:0}%"></i>`).join("")}</div>
 ${pair("行情覆盖",num(b.quoted)+" / "+num(b.total))}${pair("涨停 / 跌停",num(b.limit_up)+" / "+num(b.limit_down))}${note("涨跌停核验样本 "+num(b.limit_eligible)+" 只。广度统计与策略池风险开关分开列示。")}`;
 const averages=mas.map((k,i)=>`<div class="labelbar"><span>${k.toUpperCase()}</span>${bar(b[k]?.ratio,colors[i])}<b>${pct(b[k]?.ratio,1)}</b>
 <small>${num(b[k]?.above)} / ${num(b[k]?.eligible)}</small></div>`).join("");
 const etf=Object.entries(h.etf||{});
 const labels={vix:"VIX",qvix:"50ETF QVIX",if_basis:"IF 期指基差",usdcny:"USD / CNY",hkdcny:"HKD / CNY"};
 const history=h.history||[];
 $("#market").innerHTML=title("市场温度","全 A 股广度与跨市场指标　·　采集于 "+stamp(h.generated_at),tag(h.coverage_ok?"广度已覆盖":"样本回填中",h.coverage_ok?"ok":"alert"))+
  `<div class="columns even">${panel("全市场涨跌",breadth,tag(val(b.date)))}
  ${panel("高于均线的比例",averages+note(`站上均线数 / 有效样本数。已缓存 ${num(b.cached)} / ${num(b.total)}。${h.coverage_ok?"":"回填期间仅代表已有样本，不推断全市场。"}`))}</div>
  <div class="block cards">${Object.entries(labels).map(([k,label])=>{const v=h.risk?.[k]||{};return card(label,k==="if_basis"?gain(v.value):fmtNum(v.value,k.includes("cny")?4:2),val(v.date)+(v.stale?" · 已过期":""));}).join("")}</div>
  <div class="stack block">
  ${panel("市场广度走势",history.length>1?'<div class="graph compact" id="breadthGraph"></div>':empty("积累两个以上有效日期后可查看走势。"))}
  ${panel("ETF 报价与流动性",table(["标的","最新价","买一","买量（手）","卖一","卖量（手）","价差 bp","成交额（亿）","份额（亿）","份额日","行情时间"],etf.map(([k,v])=>[asset(k),fmtNum(v.price,3),fmtNum(v.bid,3),num(v.bid_lots),fmtNum(v.ask,3),num(v.ask_lots),fmtNum(v.spread_bp),fmtNum((v.turnover_cny??NaN)/1e8),fmtNum((v.shares??NaN)/1e8),val(v.shares_date),val(v.quote_at)])))}
  ${panel("跨境溢价与估值",table(["标的","最新价","已披露净值","净值日","滞后溢价","参考 IOPV","参考溢价","同步核验"],etf.filter(([c])=>["513100","513120"].includes(c)).map(([k,v])=>[asset(k),fmtNum(v.price,3),fmtNum(v.nav,4),val(v.nav_date),gain(v.premium),fmtNum(v.iopv,4),gain(v.iopv_premium),v.iopv_trusted?tag("已核验","ok"):tag("不可确认","alert")]))+note("参考数据可能滞后。证券估值未经同步核验时，不得将它视为实际可成交净值。"))}
  ${panel("采集说明",list(h.issues,"暂无额外说明。"))}</div>`;
 if(history.length>1)graph("breadthGraph",history.map(x=>x.date),mas.map(k=>[k.toUpperCase(),history.map(x=>finite(x[k])?x[k]*100:null)]),"%");
}
function race(){
 const s=data.strategy,rows=Object.entries(s.accounts||{}), forward=s.mode==="forward";
 const dates=[...new Set(rows.flatMap(([k,x])=>x.events.map(v=>v.date)))].sort();
 const races=rows.map(([k,x])=>{const lookup=Object.fromEntries(x.events.map(v=>[v.date,v.nav]));return [x.name||k,dates.map(d=>lookup[d])];});
 const entries=rows.flatMap(([k,x])=>x.events.filter(e=>e.turnover>0).map(e=>[e.date,x.name||k,asset(e.target),pct(e.risk_weight,1),fmtNum(e.nav,4),gain(e.ret),val(e.reason)])).sort((a,b)=>b[0].localeCompare(a[0]));
 $("#race").innerHTML=title("影子竞赛","每个账户独立记账，正式跟踪从 1 起算。仅比较共同日期，不拼接历史回测。",'<a href="#shadow">RSI 2.0 自动旁路 ↗</a>'+tag(forward?"前向跟踪":"预览 · 未计入净值",forward?"ok":"alert"))+
 `<div class="stack">${panel("独立账户",table(["模型","起始日","目标","风险仓位","净值","最近收益","最大回撤","条件"],rows.map(([k,x])=>[val(x.name||k),val(x.start_date),asset(x.target),pct(x.risk_weight,1),fmtNum(x.nav,4),gain(x.last_return),gain(x.max_drawdown),val(x.reason)])),tag(val(s.date)))}
 ${panel("前向净值",dates.length?'<div class="graph" id="raceGraph"></div>':empty("尚无正式记录。预览不参与排名和收益计算。"))}
 ${panel("模拟调整记录",table(["日期","账户","目标","风险仓位","净值","当日收益","说明"],entries))}</div>`;
 if(dates.length)graph("raceGraph",dates,races);
}

// RSI2 uses signed research projections only. No paper fetching or trading in the browser.
const familyNames={trend:"趋势",reversal:"反转",volatility:"波动率",breadth:"市场广度",liquidity:"流动性"};
const cases=[["close1","同收盘 1 bp"],["close11","同收盘 11 bp"],["open11","次开 11 bp"],["lag11","次收 11 bp"],
 ["cash11","估值缺失 · 次开 11 bp"],["dev","2014–23 开发"],["validation","2024–25 复核"],["recent","近期冷启动"]];
const familyLabel=k=>familyNames[k]||"其他";
const autoLink=(id,k="shadow")=>"#"+k+(id?"/"+id:"");
const expName=c=>c?val(c.name||c.id):"等待登记";
const statTag=c=>tag(val(c.status||"待确认"),c.status==="旁路观察"?"ok":c.status==="淘汰"?"":"alert");
const metric=(m,k)=>gain(m?.[k]?.[k==="recent"?"total":"cagr"]);
const dd=(m,k)=>pct(m?.[k]?.mdd);

const gapLabel=key=>({research:"研究报告",lane:"旁路快照",papers:"文献清单"})[key];
const msg=(missing=[],keys=[])=>{const absent=missing.filter(k=>keys.includes(k)).map(gapLabel);
 return absent.length?'<div class="warning">'+absent.join("、")+" 尚未生成或未通过校验。其他栏目独立展示。</div>":"";};
let researchData=null, researchRequest=null, researchSeq=0;

function paperCard(p){
 const url=/^https:\/\/(doi\.org\/10\.|arxiv\.org\/abs\/|www\.nber\.org\/papers\/w)/.test(p.url||"");
 return `<details class="paper"><summary><span>${tag(familyLabel(p.family))} <span class="dim">${val(p.year)} · ${val(p.source)} · ${p.abstract_available?"有摘要":"元数据"}</span></span>
 <b>${val(p.title)}</b></summary>
 ${p.summary?'<p>'+val(p.summary)+'</p>':""}${p.hypothesis?'<p>待检验假设　'+val(p.hypothesis)+'</p>':""}
 ${url?`<a href="${val(p.url)}" target="_blank" rel="noopener noreferrer nofollow" referrerpolicy="no-referrer">打开论文页面 ↗</a>`:""}</details>`;
}
function card2(c,base,papers,active){
 const links=papers.filter(p=>c.paper_ids.includes(p.id));
 const jump=active.includes(c.id)?`<a href="${autoLink(c.id)}">查看同起点旁路 ↗</a>`:"";
 return `<div class="columns">
   ${panel(expName(c),`
   <div class="row">${statTag(c)} ${tag(familyLabel(c.family))} ${c.method?tag(val(c.method)):""} <span class="dim">${val(c.born)} 登记</span></div>
   <div class="formula">${c.formula?val(c.formula):"暂缺公开公式"}</div>
   <p class="hypothesis">${val(c.hypothesis)}</p>
   ${pair("候选编号",val(c.id))}
   ${c.parents.length?pair("来自",c.parents.map(k=>researchData.research.candidates.some(x=>x.id===k)?`<a href="${autoLink(k,"lab")}">${val(k)}</a>`:val(k)).join("、")):""}
   ${pair("开发期评分",fmtNum(c.score,4))}
   ${finite(c.changes)?pair("相对基准的仓位差异",num(c.changes)+" 日"):""}
   <div class="decision">${val(c.reason||"等待评估记录")}</div>
   ${links.map(paperCard).join("")}`,jump)}
   ${panel("候选与基准",table(["情景","候选收益","基准收益","候选回撤","基准回撤"],
    cases.map(([k,t])=>[t,metric(c.metrics,k),metric(base,k),dd(c.metrics,k),dd(base,k)]))+
    note("回撤列为最大回撤幅度。前五行是截至 2026/9/24 的冻结历史。开发、复核与近期采用估值缺失、次开 11 bp 情景。近期从 2026/9/29 独立起算累计收益，其他行显示年化。历史结果不能作为旁路成绩。"),tag("V14"))}
 </div>`;
}
function researchHome(d,id){
 const root=$("#rsi2");
 const a=d.research, active=a.active||[], pool=a.candidates||[], r=a.researcher||{}, papers=d.papers.papers||[];
 const chosen=pool.find(x=>x.id===id)||pool.find(x=>active.includes(x.id))||pool[0];
 const ranks=Object.entries(r.family_weights||{}).filter(([k,v])=>finite(v)).sort((a,b)=>b[1]-a[1]);
 const status=active.length?"旁路观察 "+active.length+" 项":"暂无自动旁路";
 root.innerHTML=msg(d.missing,["research","papers"])+title("RSI 2.0 研究中心","研究报告 "+val(a.as_of)+"　·　行情截止 "+val(a.through)+"　·　不自动替换主策略",
   `<a href="#shadow">${tag(status+" ↗",active.length?"ok":"")}</a>`)+`
 <div class="stack">
   <div class="columns">
   ${panel("研究进度",`<div class="cards">${card("当前代数",num(a.generation),val(a.round))}${card("已展示候选",num(pool.length),"每轮预算 "+num(r.budget))}${card("登记旁路",num(active.length),"仅虚拟账户")}${card("文献线索",num(papers.length),"按方向筛选")}</div>
   ${list(a.notice,"候选先经固定评估器检查。旁路无人通过时保留空位。")}`,tag("研究报告"))}
   ${panel("下一轮研究分配",`<div class="alloc">${ranks.map(([k,w],i)=>`<div class="labelbar"><span>${familyLabel(k)}</span>${bar(w,colors[i%colors.length])}<b>${pct(w,1)}</b></div>`).join("")||note("暂无研究方向权重")}</div>
   ${note("权重用于分配研究预算，与持仓比例无关。")}
   ${r.notes?.length?`<details class="why"><summary>查看分配依据</summary>${list(r.notes,"")}</details>`:""}`,tag(val(r.name)))}
   </div>
   ${chosen?`<div class="row between"><h2>候选规则</h2><label class="row dim">切换候选 <select id="candidatePick">${pool.map(x=>`<option value="${x.id}" ${x===chosen?"selected":""}>${expName(x)} · ${val(x.status)}</option>`).join("")}</select></label></div>${card2(chosen,a.baseline,papers,active)}`:empty("还没有已登记的候选规则。")}
   ${pool.length?panel("候选记录",'<div id="candidateList"></div>',`<label class="row dim">筛选 <select id="trialState"><option value="">全部状态</option>${[...new Set(pool.map(x=>x.status).filter(Boolean))].map(v=>`<option>${val(v)}</option>`).join("")}</select></label>`):""}
   ${panel("论文与假设",`<div class="row between">
       <span class="hint">${val(d.papers.as_of)}　·　共 ${num(papers.length)} 条。论文是研究线索，尚未验证本池策略。</span>
       <select aria-label="论文方向" id="paperFilter"><option value="">全部方向</option>${Object.entries(familyNames).map(([k,n])=>`<option value="${k}">${n}</option>`).join("")}</select>
     </div>${d.papers.issues?.length?list(d.papers.issues,""):""}<div id="literature"></div>`,d.papers.status&&d.papers.status!=="ok"?tag("来源不全","alert"):"")}
 </div>`;
 if(chosen){
  $("#candidatePick").onchange=e=>{location.hash=autoLink(e.target.value,"lab");};
  const filter=()=>{const found=pool.filter(x=>!$("#trialState").value||x.status===$("#trialState").value);
   $("#candidateList").innerHTML=table(["名称","方向","状态","次开 11 bp","估值缺失","回撤幅度¹","研究结论"],
     found.map(c=>[`<a href="${autoLink(c.id,"lab")}">${expName(c)} ↗</a>`,familyLabel(c.family),statTag(c),metric(c.metrics,"open11"),metric(c.metrics,"cash11"),dd(c.metrics,"cash11"),`<div class="whycell">${val(c.reason)}</div>`]))+
     note("¹ 估值缺失情景的最大回撤。点击候选名称查看对应公式和各项历史检验。");};
  $("#trialState").onchange=filter;filter();
 }
 const library=()=>{const list=papers.filter(p=>!$("#paperFilter").value||p.family===$("#paperFilter").value);
   $("#literature").innerHTML=list.map(paperCard).join("")||empty("暂无该方向的公开文献记录。");};
 $("#paperFilter").onchange=library;library();
}
function shadowHome(d,id){
 const root=$("#shadow"), run=d.lane, report=d.research;
 const active=report.active||[];
 const rows=run.accounts||[];
 const errors=Object.entries(run.errors||{}).map(([k,v])=>(k==="global"?"整批":k)+" · "+v);
 const model=rows.find(x=>x.id===id)||rows.find(x=>active.includes(x.id))||rows[0];
 const liveCount=rows.filter(x=>x.mode==="forward").length;
 const missed=active.filter(k=>!rows.some(a=>a.id===k));
 const hold=x=>x.mode==="forward"?tag(x.date===d.today?"前向":"历史前向",x.date===d.today?"ok":""):tag("预览","alert");
 const diff=x=>x.mode==="forward"&&finite(x.nav)&&finite(x.baseline_nav)&&x.baseline_nav>0?x.nav/x.baseline_nav-1:null;
 const blocked=run.status==="failed"?"旁路生成失败，保留核验信息。":active.length?"已登记，等待当前清单的旁路快照。":"尚无自动旁路账户。候选通过筛选并登记后，从下一个有效交易窗口独立记账。";
 root.innerHTML=title("RSI 2.0 自动旁路","每个候选与同起点 V14 同步模拟，旁路不下单、不切换主策略。",'<a href="#lab">候选检验与论文 ↗</a>')+
   msg(d.missing,["research","lane"])+`<div class="stack">
   <div class="cards">${card("登记旁路",num(active.length),"候选规则")}${card("前向账户",num(liveCount),"净值从 1 开始")}
    ${card("预览账户",num(rows.length-liveCount),"未记账")}${card("快照日期",val(run.date),"状态按各账户标注")}</div>
   ${errors.length?panel("需要核验",list(errors,"")):""}
   ${missed.length?note("以下候选尚无可用记录　"+missed.map(val).join("、")):""}
   ${!model?empty(blocked):panel("旁路账户",table(["策略","状态","日期","模拟持仓","风险仓位","净值","V14 净值","相对收益","最大回撤"],rows.map(x=>[
      `<a href="${autoLink(x.id)}">${expName(x)} ↗</a>`,hold(x),val(x.date),asset(x.target),pct(x.risk,1),fmtNum(x.nav,4),fmtNum(x.baseline_nav,4),gain(diff(x)),gain(x.max_drawdown)]))+
      note("相对收益是候选净值除以同起点基准净值再减一。不同登记批次之间不直接排名。"))}
    <div id="laneDetail"></div></div>`;
 if(!model)return;
 const events=model.events||[], c=report.candidates?.find(x=>x.id===model.id), flow=model.mode==="forward";
 const previewText="当前只展示模型判断。预览没有虚拟净值、成交或收益，不会补录到前向账户。";
 const reason=run.errors?.[model.id]||run.errors?.global;
 $("#laneDetail").innerHTML=`<div class="stack">
    <div class="row between"><h2>${expName(model)}</h2>
     <select id="chooseLane" aria-label="选择旁路账户">${rows.map(x=>`<option value="${x.id}" ${x.id===model.id?"selected":""}>${expName(x)}</option>`).join("")}</select></div>
    ${(!flow||reason||!active.includes(model.id))?`<div class="warning">${!flow?previewText:""} ${reason?"本轮未正常推进，以下按已保存日期展示。":""} ${!active.includes(model.id)?"当前研究清单未列此项，仅供历史核验。":""}</div>`:""}
    <div class="columns even">
    ${panel("候选观察",pair("观察日",val(model.date))+pair("模拟目标",asset(model.target))+
       pair("风险仓位",pct(model.risk,1))+pair("模型动作",val(model.action))+
       pair("因子数值",fmtNum(model.factor,4))+note(val(model.reason)),hold(model))}
    ${panel("同起点 V14 对照",pair("登记日",val(model.born||c?.born))+pair("首次记账",val(model.start_date))+
       pair("基准目标",asset(model.baseline_target))+pair("基准风险仓位",pct(model.baseline_risk,1))+
       pair("当前回撤 · 候选 / 基准",gain(model.drawdown)+" / "+gain(model.baseline_drawdown))+
       note(c?val(c.formula):"暂无已匹配的候选说明。"),c?`<a href="${autoLink(c.id,"lab")}">查看检验 ↗</a>`:"")}
    </div>
    ${flow&&events.length?panel("前向净值",'<div id="laneGraph" class="graph compact"></div>'+note("按同一组正式日期绘制。预览和历史回测不进入此图。"))+
       panel("每日记录",table(["日期","候选目标","基准目标","风险仓位","当日收益","基准收益","净值","基准净值"],
         [...events].reverse().map(x=>[val(x.day),asset(x.target),asset(x.baseline_target),pct(x.risk,1),gain(x.ret),gain(x.baseline_ret),fmtNum(x.nav,4),fmtNum(x.baseline_nav,4)]))):""}
    </div>`;
 $("#chooseLane").onchange=e=>{location.hash=autoLink(e.target.value);};
 if(flow&&events.length)graph("laneGraph",events.map(x=>x.day),[["候选",events.map(x=>x.nav)],["同起点 V14",events.map(x=>x.baseline_nav)]]);
}
async function loadResearch(view,id){
 const seq=++researchSeq;
 const box=view==="lab"?$("#rsi2"):$("#shadow"); if(!box)return;
 if(!researchData)box.innerHTML=empty("读取 RSI 2.0 研究快照…");
 try{
  if(!researchData){
   if(!researchRequest)researchRequest=get("/api/rsi2");
   const result=await researchRequest;
   if(seq!==researchSeq||nowTab!==view)return;
   researchData=result;
  }
  if(view==="lab")researchHome(researchData,id);else shadowHome(researchData,id);
  if(!id)requestAnimationFrame(()=>{if(seq===researchSeq&&view===nowTab)window.scrollTo(0,0);});
  if(id)requestAnimationFrame(()=>{
    if(seq===researchSeq&&view===nowTab)$(view==="lab"?"#candidatePick":"#chooseLane")?.scrollIntoView({block:"start"});
  });
 }catch(e){
  if(seq!==researchSeq)return;
  researchRequest=null;
  box.innerHTML=note("RSI 2.0 快照暂不可用。请稍后刷新。");
 }
}

function lab(){
 const h=data.lab.health||{},r=data.lab.research||{}, registry=data.experiments||[];
 const notes=[...(h.issues||[]),...(data.hub.issues||[])];
 $("#lab").innerHTML='<div id="rsi2"></div><div class="legacyHead"></div>'+title("历史研究与数据质量","原研究流程　·　报告日期 "+val(r.as_of),tag("主策略自动替换关闭"))+
 `<div class="stack">
 <div class="cards">${card("登记配置",num(r.registered))}${card("研究判断卡",num(h.cards))}${card("已评分区间",num(h.scored))}${card("数据状态",h.status==="ok"?"正常":h.status?"待核验":"待采集")}</div>
 <div class="columns even">${panel("定点报价覆盖",Object.entries(h.coverage||{}).map(([k,v])=>pair(k,num(v)+" 个交易日")).join("")+note("只统计规定时点的完整快照。不同步、缺价或晚到的判断不补分。"))}
 ${panel("质量提示",list([...new Set(notes)],"暂无异常记录。")+note("历史信号缺口　"+((data.indicators.gaps||[]).map(esc).join("、")||"—")+"　·　全池报价时间差 "+num(data.indicators.quote_skew_seconds)+" 秒"))}</div>
 <div class="columns even">${panel("每周诊断",list(r.weekly,"未产生周报。"))}${panel("每月研究",list(r.monthly,"未产生月度报告。"))}</div>
 ${panel("候选与晋级",table(["候选名称","状态","原因"],(r.challengers||[]).map(x=>[val(x.name),val(x.status),val(x.reason)])))}
 ${panel("历史实验登记 · "+registry.length+" 项",'<div id="exp"></div>'+note("年度复合收益 / 最大回撤幅度。通过历史筛选不代表已获准替换策略。"),'<input type="search" id="search" placeholder="按模型名称搜索" aria-label="按模型名称搜索">')}
 </div>`;
 function filter(){
  const test=$("#search").value.trim().toLowerCase();
  const labels={close1:"同收万一",close11:"同收高费",open11:"次开高费",lag11:"次收高费"};
  $("#exp").innerHTML=table(["配置",...Object.values(labels),"未达标项"],registry.filter(x=>x.name?.toLowerCase().includes(test)).map(x=>[val(x.name),
    ...Object.keys(labels).map(k=>gain(x[k+"_growth"])+" / "+pct(x[k+"_drawdown"])),x.failures?x.failures.split("|").map(f=>esc(f.replace(/^(close11|close1|open11|lag11)_/,(_,k)=>labels[k]).replace("growth","收益").replace("drawdown","回撤"))).join("、"):tag("通过筛选","ok")]));
 }
 $("#search").oninput=filter;filter();
}
async function get(url){
 const r=await fetch(url);
 if(!r.ok)throw Error((await r.json().catch(()=>({}))).error||"数据暂不可用");
 return r.json();
}
function plots(){
 if(!result)return;
 const series=[result.main,result.compare].filter(Boolean),dates=series[0].curve.map(x=>x[0]);
 graph("returns",dates,series.map(s=>[models[s.model],s.curve.map(x=>x[1])]),"",$("#curveLog").checked);
 graph("drawdowns",dates,series.map(s=>[models[s.model],s.curve.map(x=>x[2]*100)]),"%");
 graph("exposure",dates,series.map(s=>[models[s.model],s.curve.map(x=>x[4]*100)]),"%");
}
function draw(){
 const s=result.main, lines=[s,result.compare].filter(Boolean),m=s.metrics;
 const last=s.curve.at(-1);
 $("#replayResults").innerHTML=`<div class="warning">V14 估值缺失压力情景假设无法核验跨境同步估值。V14 核心曲线未含溢价限制。两者都是历史模拟，不代表上线收益。</div>
 ${panel(models[s.model],`<div class="cards">${card("区间收益",gain(m.total))}${card("复合年化",gain(m.cagr))}${card("最大回撤",gain(m.mdd))}${card("夏普",fmtNum(m.sharpe))}${card("平均风险仓位",pct(m.risk,1))}${card("现金空仓",m.cash+" 日")}</div>
 <div class="gap"></div>${pair("区间末模型持仓",asset(last[3])+"　"+pct(last[4],1))}
 ${note("沿用此前持仓，区间首日收益计入。每年 244 个交易日，不足一年隐藏年化与夏普。仅对实际基金腿收取费用，整条路径首日免费。")}`,tag(`${result.start} 至 ${result.end}　·　${m.days} 日　·　${clocks[result.clock]}　·　${result.bp} bp`))}
 ${panel("归一净值",'<div id="returns" class="graph"></div>'+table(["模型","区间收益","年化","最大回撤","交易天数"],lines.map(x=>[models[x.model],gain(x.metrics.total),gain(x.metrics.cagr),gain(x.metrics.mdd),x.metrics.orders])))}
 <div class="columns even">${panel("回撤",'<div class="graph compact" id="drawdowns"></div>')}${panel("风险仓位",'<div class="graph compact" id="exposure"></div>')}</div>
 ${panel("逐年收益",table(["年份",...lines.map(x=>models[x.model])],s.annual.map(([y],i)=>[y,...lines.map(l=>gain(l.annual[i][1]))]))+note("首尾年份只统计所选交易日。"))}
 ${panel("模拟调仓",table(["日期","原持仓","收盘持仓","风险仓位","双边换手","费后净值"],s.trades.slice().reverse().map(x=>[x[0],asset(x[1]),asset(x[2]),pct(x[3]),pct(x[4]),fmtNum(x[5],4)])))}`;
 plots();
}
async function runReplay(){
 const section=$("#replayResults"), ticket=++requestId;
 clear(section);section.innerHTML=empty("正在按新口径计算…");$("#exportReplay").disabled=true;
 const p=new URLSearchParams({model:$("#strategyId").value,compare:$("#reference").value,clock:$("#clockId").value,bp:$("#bps").value,start:$("#fromDate").value,end:$("#toDate").value});
 result=null;
 try{
  const reply=await get("/api/replay?"+p);
  if(ticket!==requestId)return;
  result=reply;draw();$("#exportReplay").disabled=false;
 }catch(e){if(ticket===requestId)section.innerHTML=empty(esc(e.message));}
}
for(const [k,label] of Object.entries(models)){
 $("#strategyId").add(new Option(label,k));$("#reference").add(new Option(label,k));
}
$("#reference").add(new Option("无对照","none"));$("#reference").value="R2";
$("#replayForm").onsubmit=e=>{e.preventDefault();runReplay();};
$("#curveLog").onchange=plots;
document.querySelectorAll("[data-preset]").forEach(btn=>btn.onclick=()=>{
 const p=btn.dataset.preset;
 const full=result?.available||["2014-01-02","2026-12-30"];
 if(["post","full"].includes(p)){
   $("#fromDate").value=p==="post"?"2026-09-29":full[0];$("#toDate").value=full[1];
 }else{
   $("#fromDate").value=full[0];$("#toDate").value="2026-09-24";
   $("#clockId").value=p==="delay"?"open":"close";$("#bps").value=p==="standard"?1:11;
 }
 runReplay();
});
$("#exportReplay").onclick=()=>{
 if(!result)return;
 const csv=["日期,归一净值,回撤,标的,风险仓位",...result.main.curve.map(row=>row.join(","))].join("\r\n");
 const link=document.createElement("a");link.href=URL.createObjectURL(new Blob(["\uFEFF"+csv],{type:"text/csv"}));
 link.download=`${result.main.model}-${result.clock}-${result.bp}bp.csv`;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),500);
};
function route(){
 const [name,id]=location.hash.slice(1).split("/");
 const next=["archive","personal","race","lab","shadow","test","market"].includes(name)?name:"overview";
 if(nowTab==="personal"&&next!==nowTab)$("#forget").click();
 nowTab=next;
 document.querySelectorAll("[data-section]").forEach(el=>{el.hidden=el.id!==next;});
 document.querySelectorAll("#tabs a").forEach(el=>el.toggleAttribute("aria-current",el.hash==="#"+next));
 if(innerWidth<=870)$("#tabs a[aria-current]")?.scrollIntoView({block:"nearest",inline:"center"});
 if(next==="archive")openArchive();
 else if(next==="test"){if(!result)runReplay();else plots();}
 else if(data&&next!=="personal"){
   clear($("#"+next));
   if(next!=="shadow")({overview,lab,race,market})[next]();
   if(next==="lab"||next==="shadow")loadResearch(next,id);
 }
}
async function reload(){
 $("#reload").disabled=true;
 try{
  data=await get("/api/desk");
  researchSeq++; researchData=null; researchRequest=null;
  $("#sysDate").textContent="上海 · "+data.today+"　｜　数据 "+(data.lab.health?.status==="ok"?"正常":"待核验");
  $("#notice").hidden=true;
  route();
 }catch(e){$("#notice").textContent="快照读取异常 · "+e.message;$("#notice").hidden=false;}
 finally{$("#reload").disabled=false;}
}
window.addEventListener("hashchange",()=>{ route(); window.scrollTo(0,0); });
window.addEventListener("resize",()=>chartMap.forEach(o=>{if(o.getDom().clientWidth)o.resize();}));
$("#reload").onclick=reload;
route();reload();
})();

