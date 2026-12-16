"""Build a self-contained, read-only comparison from the frozen study CSV."""
import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERIODS = dict(full="全期", release="发布后", dev="开发期", validation="验证期",
               ytd="2026 年内", walk="2018–2025 固定组合")
CLOCKS = ("close", "open", "lag")
FEES = (1, 11, 31)
MODELS = [f"B{b}T{t}" for b in range(9) for t in range(8)] + ["V13"]


def collect(directory):
    """The last model is V13. Only percentages and relevant counts leave the CSV."""
    source = json.loads((directory / "selection.json").read_text(encoding="utf-8"))
    if source["chosen"] not in MODELS[:-1]:
        raise ValueError("Invalid diagnostic model")
    periods = {}
    groups = {f"{p}-{c}-{bp}": [None] * len(MODELS)
              for p in PERIODS for c in CLOCKS for bp in FEES}
    with (directory / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
        for r in csv.DictReader(stream):
            p, name = r["period"], r["model"]
            if p not in PERIODS or name not in MODELS:
                continue
            annual = p not in ("release", "ytd")
            stamp = [PERIODS[p], r["start"], r["end"], int(r["days"]), annual]
            if periods.setdefault(p, stamp) != stamp:
                raise ValueError("Mismatched date range")
            key = f"{p}-{r['clock']}-{r['bp']}"
            index = MODELS.index(name)
            if groups[key][index] is not None:
                raise ValueError("Repeated result for " + name + " " + key)
            # Retain six decimal places in percentage points before display.
            numbers = [round(100 * float(r[f]), 6) for f in
                       ("cagr" if annual else "total", "mdd", "worst")]
            if not 0 <= numbers[1] <= 100 or not all(map(math.isfinite, numbers)):
                raise ValueError("Invalid percentage")
            if p in ("full", "release"):
                numbers.extend((round(100 * float(r["exposure"]), 4), int(r["resizes"]),
                                int(r["dips"]), int(r["top_cuts"])))
            groups[key][index] = numbers
    if any(None in values for values in groups.values()):
        raise ValueError("Missing results in the comparison grid")
    return dict(chosen=source["chosen"], passed=len(source["development_pass"]),
                periods={p: periods[p] for p in PERIODS}, groups=groups)


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>抄底与止盈对照 · ETF 轮动研究</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f6f6;color:#142f40;font:15px/1.55 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1250px;margin:auto;padding:26px 24px}h1,h2,p{margin:0}h1{font-size:27px}h2{font-size:18px}button,select{font:inherit;color:inherit;cursor:pointer}
button:focus-visible,select:focus-visible{outline:3px solid #3156c8;outline-offset:2px;z-index:3}
header,.heading,.legend{display:flex;align-items:center;justify-content:space-between;gap:10px}
.eyebrow{font-size:12px;color:#06665f;font-weight:700;letter-spacing:.09em}
#reset{border:1px solid #b0c3c7;border-radius:8px;padding:8px 12px;background:white;font-size:14px}
.filters{display:grid;grid-template-columns:1.2fr 1fr .75fr 1.1fr 1.1fr;gap:12px;margin:14px 0 10px}
label,.note,.legend,#range,footer{color:#526976;font-size:13px}
select{display:block;color:#153447;font-size:15px;margin-top:4px;padding:8px;border:1px solid #c9d4d8;border-radius:7px;background:white;width:100%;height:42px}
#range{margin-bottom:13px}
#strip{display:grid;grid-template-columns:1.3fr repeat(3,1fr);border-radius:12px;background:#123548;color:white;padding:17px 20px;gap:14px}
.kpi{border-left:1px solid #ffffff33;padding-left:20px}#strip strong{display:block;font-size:25px;line-height:1.32}
#strip small{font-size:13px;display:block;color:#dce9ed}#strip .gain{color:#8ce6ce}#strip .loss{color:#ffc6a8}
.deck{display:grid;grid-template-columns:1.18fr 1fr;gap:16px;margin:16px 0}
section{background:#fff;border:1px solid #dbe3e6;border-radius:12px;padding:19px;min-width:0}
.heading{margin-bottom:10px}.heading select{width:auto;margin:0;font-size:14px;height:38px}
#grid{display:grid;grid-template-columns:28px repeat(8,minmax(0,1fr));gap:3px;margin:9px 0 12px}
#grid b{font-size:13px;align-self:center;text-align:center;color:#425867}
.tile{padding:0;border:0;border-radius:4px;height:39px;position:relative;font-size:14px}
.tile[aria-pressed=true]{box-shadow:inset 0 0 0 2.5px #0e293c,inset 0 0 0 4px white;font-weight:bold}
.tile:hover{outline:2px solid #153447;z-index:2}
.legend{justify-content:flex-start;gap:6px;flex-wrap:wrap}.legend i{width:24px;height:13px;border-radius:2px}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}th,td{text-align:right;padding:10px 5px;border-bottom:1px solid #e7ecef}
th:first-child,td:first-child{text-align:left}thead th{font-size:13px;color:#526976;font-weight:500}
tbody tr:first-child{background:#e5f4f1;color:#005c54;font-weight:bold}tbody th{font-weight:500}tbody small{margin-left:6px;color:#546875}
#activity{margin:13px 0}#rules p{font-size:14px;margin-top:12px}#rules b{color:#00655f}
footer{border-top:1px solid #cbdadd;padding-top:12px}footer p+p{margin-top:6px}
@media(max-width:1060px){.deck{grid-template-columns:1fr 1fr}.tile{font-size:12px}section{padding:13px}tbody small{display:block;margin-left:0}}
@media(max-width:880px){main{max-width:700px;padding:18px 12px}.deck{grid-template-columns:1fr}.filters{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.filters label:first-child{grid-column:1/-1}
#strip{position:sticky;top:0;z-index:4;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;padding:10px 12px}
#strip>div:first-child{grid-column:1/-1;display:flex;gap:8px;align-items:center;flex-wrap:wrap}#strip>div:first-child strong{font-size:16px}
#strip>div:first-child small:first-child{display:none}.kpi{padding-left:9px}.kpi:nth-child(2){border:0;padding-left:0}#strip strong{font-size:20px}
#strip small{font-size:12px}.tile{font-size:13px}tbody small{display:inline;margin-left:6px}}
@media(max-width:520px){main{padding:12px 8px}h1{font-size:21px}h2{font-size:16px}#reset{font-size:12px;padding:7px}
select{font-size:14px;padding:6px 2px}section{padding:11px 8px}.deck{margin:10px 0;gap:10px}
#grid{grid-template-columns:20px repeat(8,minmax(0,1fr));gap:2px}#grid b{font-size:11px}.tile{font-size:clamp(8px,2.55vw,12px);height:38px;letter-spacing:-.25px}
#strip strong{font-size:17px}#strip small{font-size:11px}#strip{padding:7px;gap:4px}
th,td{padding:6px 2px}table,thead th{font-size:12px}tbody small{display:block;margin:0}#strip>div:first-child{gap:4px}.legend{gap:4px}
.legend i{width:18px}.note,.legend,#range,footer{font-size:12px}}
</style></head>
<body><main>
<header><div><p class="eyebrow">ETF 轮动研究 · 离线回测</p><h1>抄底与止盈对照</h1></div><button id="reset">恢复初始设置</button></header>
<div class="filters">
<label>回测时段<select id="period"></select></label>
<label>成交时点<select id="clock"><option value="close">理想同收盘</option><option value="open">下一交易日开盘</option><option value="lag">延迟一个收盘</option></select></label>
<label>单边费用<select id="cost"><option value="1">1 bp</option><option value="11">11 bp</option><option value="31">31 bp</option></select></label>
<label>抄底规则<select id="bottom"></select></label>
<label>盈利保护<select id="top"></select></label>
</div>
<p id="range"></p>
<div id="strip" aria-live="polite"></div>
<div class="deck">
<section>
<div class="heading"><h2>72 组规则</h2><select id="metric" aria-label="热图指标"><option value="0">收益差</option><option value="1">回撤改善</option><option value="2">最差日改善</option></select></div>
<p class="note">行选抄底 B，列选止盈 T。点击格子切换组合。数值为相对原版的差异，单位为百分点。</p>
<div id="grid"></div>
<div class="legend" id="legend"></div>
</section>
<section>
<div class="heading"><h2>分项对照</h2><span class="note">最大回撤越小越好</span></div>
<table aria-label="同一时段与费用的方案对照"><thead><tr><th>方案</th><th id="return"></th><th>最大回撤</th><th>最差日</th></tr></thead><tbody id="compare"></tbody></table>
<p id="activity" class="note"></p>
<div id="rules"></div>
</section>
</div>
<footer>
<p id="bias"></p>
<p>数据取自本次 11 只 ETF 的策略模拟。每年按 244 个交易日计算，2026 年内与发布后均显示累计收益。1 bp 等于万分之一。最大回撤按跌幅的正值显示，改善值为原版回撤减去组合回撤。最差日显示单日收益率。</p>
<p>同收盘假设可按生成信号的收盘价成交。其余情景按下一交易日开盘或收盘成交。回测结果不代表实际成交或未来收益。</p>
</footer>
<noscript>请在本地浏览器启用 JavaScript 查看交互对照。</noscript>
</main>
<script>
"use strict";
const db=__DATABASE__;
const $=id=>document.getElementById(id);
const bottom=[
 ["原版","深跌或放量触发，按原版仓位持有五个交易日。"],
 ["持续走弱退出","已持有至少三日，连续三日下跌且累计亏损超过一个日风险尺度时，转入货币 ETF 至保护期结束。"],
 ["反弹止盈","保留持续走弱退出。反弹高点超过五日风险尺度后，按五日风险尺度与峰值收益之比限仓。"],
 ["冲击与量能","在反弹止盈规则上，根据当日下跌强度和量比历史分位确定初始仓位，反弹时逐步恢复。"],
 ["MA500 定仓","在反弹止盈规则上，以价格低于 500 日均线的幅度和自身波动率确定初始仓位，反弹时逐步恢复。"],
 ["分步试仓","在反弹止盈规则上，若连续下跌且缺少当日急跌，先小仓位试探，反弹时逐步恢复。"],
 ["偏离分位","以年线偏离处在自身历史最低 5% 且五日跌幅较大为入场条件，放量时放宽跌幅要求。"],
 ["RSI 确认","年线下方且近 20 日回撤较深，14 日 RSI 不高于 30、五日仍跌且当天止跌时入场。"],
 ["MA500 触发","改用 500 日均线判断深跌与放量入场位置。历史不足时保留原版均线。"]
];
const topRules=[
 ["原版","沿用普通换仓与风险退出规则。"],
 ["高点回撤","从持仓高点回落超过两倍日风险尺度后，按回撤幅度降低仓位。"],
 ["MA500 分位","根据持有期内偏离 500 日均线的历史高分位收紧回吐上限，短期转弱时执行。"],
 ["动量分歧","20 日仍涨、5 日已跌且跌破 5 日均线时，按回撤和下跌效率限仓。"],
 ["过热止盈","14 日 RSI 超过 70 且量比分位超过 80% 时减仓。"],
 ["波动冲击","从持仓高点回落且五日波动放大时，按波动比限仓。"],
 ["市场广度","境内持仓跌破 5 日均线、五日转弱且站上 20 日均线的有效境内基金不足一半时，仓位上限等于该比例的两倍。"],
 ["放量下跌","峰值盈利超过五日风险尺度，跌破 5 日均线且放量下跌时减仓。"]
];
const entries=Object.entries(db.periods);
for(const [key,[label,start,end]] of entries){
  const years=start.slice(0,4)===end.slice(0,4)?"":" · "+start.slice(0,4)+"–"+end.slice(0,4);
  $("period").add(new Option(label+(key==="walk"?"":years),key));
}
for(const [id,list] of [["bottom",bottom],["top",topRules]]){
  list.forEach(([name],i)=>$(id).add(new Option((id==="bottom"?"B":"T")+i+" · "+name,i)));
}
const colors=["#a53920","#e99e7f","#fae1d6","#edf1f2","#d2eee8","#72c5b7","#006b60"];
function shade(x){return x<=-3?0:x<=-1?1:x<-.005?2:x<.005?3:x<1?4:x<3?5:6;}
$("legend").innerHTML="较差"+colors.map(c=>'<i style="background:'+c+'"></i>').join("")+"较好　绝对差达到 1、3 个百分点时加深";
$("bias").textContent="本轮用开发期历史筛选 56 个联合组合，"+db.passed+" 个通过开发门槛。初始展示 "+db.chosen+" 供诊断。反复选择历史表现突出的组合会高估其效果。";
const code=(b,t)=>"B"+b+"T"+t;
const cells=[];
const head=txt=>{const node=document.createElement("b");node.textContent=txt;$("grid").append(node)};
head("");topRules.forEach((_,i)=>head("T"+i));
bottom.forEach((item,b)=>{
  head("B"+b);
  topRules.forEach((_,t)=>{
    const button=document.createElement("button");button.className="tile";
    button.onclick=()=>{$("bottom").value=b;$("top").value=t;render()};
    cells.push(button);$("grid").append(button);
  });
});
const fixed=x=>(Math.abs(x)<.005?0:x).toFixed(2);
const signed=x=>(x>=.005?"+":"")+fixed(x);
const diff=(a,ref,k)=>Math.round((a[k]-ref[k])*(k===1?-1:1)*1e6)/1e6;
function render(){
  const p=$("period").value, b=+$("bottom").value, t=+$("top").value, k=+$("metric").value;
  const data=db.groups[[p,$("clock").value,$("cost").value].join("-")];
  const [label,start,end,days,annual]=db.periods[p], title=annual?"年化收益":"累计收益";
  const idx=b*8+t,a=data[idx],ref=data[0],name=code(b,t);
  $("range").textContent=start+" 至 "+end+" · "+days+" 个交易日 · "+(p==="release"?"自首次发布日从空仓开始模拟":"沿用全期的仓位路径，各段按期初净值重新统计");
  $("metric").options[0].textContent=title+"差";
  $("return").textContent=title;
  $("strip").innerHTML="<div><small>当前组合</small><strong>"+name+"</strong><small>相对 V12-R2 · 单位为百分点</small></div>"+
    [title,"最大回撤","最差日"].map((metric,i)=>{
      const d=diff(a,ref,i), css=Math.abs(d)<.005?"":d>0?"gain":"loss";
      return '<div class="kpi"><small>'+metric+'</small><strong>'+fixed(a[i])+'%</strong><small class="'+css+'">'+(i===1?"回撤改善 ":"差异 ")+signed(d)+'</small></div>';
    }).join("");
  cells.forEach((el,i)=>{
    const d=diff(data[i],ref,k), level=shade(d);
    el.textContent=signed(d);el.style.backgroundColor=colors[level];
    el.style.color=level===0||level===6?"white":"#122d3d";
    el.setAttribute("aria-pressed",String(i===idx));
    const x=Math.floor(i/8),y=i%8;
    el.title=code(x,y)+" · "+bottom[x][0]+" / "+topRules[y][0]+" · "+$("metric").options[k].textContent+" "+signed(d)+" 个百分点";
    el.setAttribute("aria-label",el.title);
  });
  const comparisons=[["当前组合",name,idx],["原版 R2","B0T0",0],["V13","",72],
                     ["只改抄底",code(b,0),b*8],["只改止盈",code(0,t),t]];
  $("compare").innerHTML=comparisons.map(([label,tag,i])=>
    "<tr><th scope='row'>"+label+"<small>"+tag+"</small></th>"+data[i].slice(0,3).map(x=>"<td>"+fixed(x)+"%</td>").join("")+"</tr>").join("");
  $("activity").textContent=a.length===7?"当前组合日均风险仓位 "+a[3].toFixed(1)+"%，抄底 "+a[5]+" 次，同标的调仓 "+a[4]+" 次，其中普通盈利保护减仓 "+a[6]+" 次。":"";
  $("rules").innerHTML="<p><b>B"+b+" · "+bottom[b][0]+"</b>　"+bottom[b][1]+(b>=6?"保留持续走弱退出和反弹止盈。":"")+"</p>"+
    "<p><b>T"+t+" · "+topRules[t][0]+"</b>　"+(t?"普通持仓曾有浮盈且未换标的时生效。":"")+topRules[t][1]+"</p>";
}
function reset(){
  $("period").value="full";$("clock").value="close";$("cost").value="1";
  $("bottom").value=db.chosen[1];$("top").value=db.chosen[3];$("metric").value="0";render();
}
document.querySelectorAll("select").forEach(el=>el.onchange=render);
$("reset").onclick=reset;
reset();
</script></body></html>
"""


def build():
    encoded = json.dumps(collect(HERE / "results"), ensure_ascii=False, separators=(",", ":"),
                         allow_nan=False).replace("<", r"\u003c")
    (HERE / "explorer.html").write_text(PAGE.replace("__DATABASE__", encoded), encoding="utf-8")


if __name__ == "__main__":
    build()
