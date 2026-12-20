"use strict";
const studioAnalytics=(()=>{
  let data, timer, loading=false, filtered=[], sort="created", descending=true;
  const expanded=new Set();
  const usd=new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",maximumFractionDigits:4});
  const money=n=>n==null?"N/A":n>0&&n<.0001?"<$0.0001":usd.format(n);
  const number=n=>n==null?"N/A":n.toLocaleString("en-US",{maximumFractionDigits:2});
  const rate=n=>n==null?"N/A":n.toLocaleString("en-US",{style:"percent",maximumFractionDigits:1});
  const ratio=(n,d)=>d?n/d:null;
  const sum=(rows,key)=>rows.reduce((n,r)=>n+(r[key]??0),0);
  const total=(rows,key)=>rows.some(r=>r[key]!=null)?sum(rows,key):null;
  const duration=n=>n==null?"N/A":n<60?number(n)+" s":highlightClock(n);
  const paid=u=>!["local","codex"].includes(u.provider);
  const date=d=>new Date(d+"T00:00:00Z");
  const shift=(d,n)=>new Date(+date(d)+86400000*n).toISOString().slice(0,10);
  const label=d=>date(d).toLocaleDateString("en-GB",{day:"numeric",month:"short",timeZone:"UTC"});
  const active=r=>["queued","running"].includes(r.state)&&!r.archived;
  function groups(rows,key){
    const map=new Map();
    for(const row of rows){
      const k=key(row);
      if(!map.has(k))map.set(k,[]);
      map.get(k).push(row);
    }
    return map;
  }
  function metrics(rows){
    const approved=sum(rows,"approved"), generated=sum(rows,"generated"), rejected=sum(rows,"rejected");
    const cost=sum(rows,"cost"), reviewed=approved+rejected;
    const hours=rows.every(r=>r.duration>0)?sum(rows,"duration")/3600:0;
    return {approved,generated,rejected,reviewed,cost,approval:ratio(approved,reviewed),
      rejection:ratio(rejected,reviewed),perApproved:ratio(cost,approved),perClip:ratio(cost,generated),
      perHour:ratio(cost,hours),yield:ratio(approved,hours)};
  }
  function forecast(runs){
    const done=runs.filter(r=>r.state==="completed"), waiting=runs.filter(active);
    const hourly=done.every(r=>r.duration>0)&&waiting.every(r=>r.duration>0);
    const avg=ratio(sum(done,"cost"),hourly?sum(done,"duration"):done.length);
    let remaining=0;
    for(const r of waiting){
      if(avg==null)return null;
      remaining+=Math.max(0,Math.min(r.cap??Infinity,avg*(hourly?r.duration:1))-r.cost);
    }
    return remaining;
  }
  function ranges(today,usage){
    const week=shift(today,-((date(today).getUTCDay()+6)%7));
    const spend=start=>sum(usage.filter(u=>u.date>=start&&u.date<=today),"cost");
    return [spend(today),spend(week),spend(today.slice(0,8)+"01"),sum(usage,"cost")];
  }
  function summarize(payload){
    for(const r of payload.runs){
      r.cost=sum(r.usage,"cost");
      r.pending=sum(r.usage,"pending");
      r.title=displayTitle(r.title);
      r.models=[...new Set(r.usage.map(u=>u.model))].join(", ")||r.model||r.provider;
    }
    return payload;
  }
  function block(tag,cls,...nodes){
    const node=text(tag,"",cls);
    node.append(...nodes);
    return node;
  }
  function stats(pairs){
    return block("dl","spend-stats",...pairs.map(([name,value])=>
      block("div","",text("dt",name),text("dd",value))));
  }
  function table(name,headers,rows){
    const header=block("tr","",...headers.map(h=>{
      const th=block("th","",h);th.scope="col";return th;
    }));
    const body=block("tbody","",...rows.map(row=>block("tr","",...row.map(cell=>block("td","",cell)))));
    const grid=block("table","",block("thead","",header),body);
    grid.setAttribute("aria-label",name);
    const scroller=block("div","spend-table",grid);
    scroller.tabIndex=0;
    return scroller;
  }
  function overview(){
    const {today,runs}=data, usage=runs.flatMap(r=>r.usage).filter(paid);
    const totals=ranges(today,usage);
    const root=$("spend-overview");
    root.replaceChildren(stats(["Today","This week","This month","All time"].map((k,i)=>[k,money(totals[i])])),
      text("p",`Estimated API spend in USD · Helsinki time · ${money(sum(usage,"pending"))} pending, excluded from totals`,"muted"));
    const batches=groups(runs.filter(r=>r.batch),r=>r.batch);
    const current=[...batches.values()].filter(batch=>batch.some(active));
    if(!current.length&&batches.size)current.push(batches.values().next().value);
    for(const batch of current){
      const done=batch.filter(r=>r.state==="completed").length;
      const title=batch.some(active)?"Current batch":"Latest batch";
      const cap=batch.every(r=>r.cap!=null&&paid(r))?" of "+money(sum(batch,"cap"))+" limit":"";
      const remaining=forecast(batch);
      const note=remaining==null?"Forecast after the first completed video":
        batch.some(active)?`About ${money(remaining)} left based on completed videos`:"";
      root.append(block("div","batch-spend",text("strong",title),
        text("span",`${done} of ${batch.length} completed`),text("span",money(sum(batch,"cost"))+cap),
        text("span",money(sum(batch,"pending"))+" pending"),text("span",note,"muted")));
    }
  }
  function chart(usage,start,end){
    const daily=groups(usage,u=>u.date), entries=[];
    for(let d=start;d<=end;d=shift(d,1)){
      const rows=daily.get(d)||[];
      const shorts=sum(rows.filter(u=>u.pipeline==="Shorts"),"cost");
      const highlights=sum(rows.filter(u=>u.pipeline==="Highlights"),"cost");
      entries.push({d,shorts,highlights,cost:shorts+highlights});
    }
    const max=Math.max(...entries.map(e=>e.cost));
    const bars=text("div","","spend-bars");
    const readout=text("output","","muted");
    const detail=e=>`${e.d} · Shorts ${money(e.shorts)} · Highlights ${money(e.highlights)}`;
    const peak=entries.find(e=>e.cost===max);
    const reset=()=>{readout.textContent="Peak day · "+detail(peak);};
    reset();
    for(const e of entries){
      const bar=text("div","","spend-bar");
      for(const field of ["highlights","shorts"]){
        const part=text("span","",field);
        part.style.height=(max?100*e[field]/max:0)+"%";
        bar.append(part);
      }
      bar.onpointerenter=bar.onclick=()=>{readout.textContent=detail(e);};
      bars.append(bar);
    }
    bars.onpointerleave=reset;
    const scale=block("div","spend-scale",text("span",money(max)),text("span","$0"));
    const axis=block("div","spend-axis",text("span",label(start)),text("span",start===end?"":label(end)));
    const legend=block("div","spend-key",...["Shorts","Highlights"].map(k=>
      text("span",k+" "+money(sum(entries,k.toLowerCase())),k.toLowerCase())));
    const days=block("details","",text("summary","Daily totals"),
      table("Days with requests",["Date","Shorts","Highlights","Total"],entries.filter(e=>daily.has(e.d)).reverse()
        .map(e=>[e.d,money(e.shorts),money(e.highlights),money(e.cost)])));
    days.open=$("spend-history").querySelector("details")?.open||false;
    return block("div","spend-plot",block("div","section-head",text("h2","Daily spend"),legend),
      block("div","spend-graph",scale,bars,axis),readout,days);
  }
  function byModel(usage){
    const models=[...groups(usage,u=>u.model)].map(([name,items])=>({
      name,calls:sum(items,"calls"),cost:sum(items,"cost")
    })).sort((a,b)=>b.cost-a.cost);
    const panel=block("div","spend-models",text("h2","Spend by model"));
    for(const m of models){
      const bar=document.createElement("progress");
      bar.max=sum(models,"cost")||1;bar.value=m.cost;
      bar.setAttribute("aria-label",m.name+" share of spend");
      panel.append(block("div","spend-model",text("strong",m.name),text("span",money(m.cost)),bar,
        text("small",number(m.calls)+" requests · "+rate(ratio(m.cost,bar.max)),"muted")));
    }
    return panel;
  }
  function breakdown(usage){
    const phases=groups(usage,u=>[u.phase,u.provider,u.model].join("|"));
    const rows=[...phases.values()].sort((a,b)=>sum(b,"cost")-sum(a,"cost")).map(items=>{
      const u=items[0],audio=total(items,"audio_cost");
      return [u.phase,u.model,paid(u)?money(sum(items,"cost")):u.provider==="codex"?"Subscription":"Local",
        money(sum(items,"pending")),number(sum(items,"calls")),number(total(items,"input_tokens")),
        number(total(items,"output_tokens")),number(total(items,"cached_input_tokens")),
        number(total(items,"reasoning_tokens")),duration(total(items,"elapsed_seconds")),
        duration(total(items,"audio_seconds")),money(audio)];
    });
    return table("Processing stages",["Stage","Model","Cost","Pending","Requests","Input tokens","Output tokens",
      "Cached tokens","Reasoning tokens","Request time","Audio","Audio cost"],rows);
  }
  function quality(){
    const rows=filtered.filter(r=>r.pipeline==="Shorts"&&r.state==="completed"&&paid(r));
    $("spend-quality").hidden=$("spend-pipeline").value==="Highlights";
    const root=$("spend-cohorts");
    if(!rows.length){
      root.replaceChildren(text("p","No completed API Shorts runs started in this period.","muted"));return;
    }
    const m=metrics(rows), field=$("spend-compare").value;
    const comparison=groups(rows,r=>{
      if(field==="editor")return {Off:"No Astra edit",Text:"Text only",Audio:"With audio"}[r.editor];
      if(field==="version")return r.version||"Unknown";
      return (r.model||r.provider)+" · "+(r.effort||"Unknown");
    });
    const details=[...comparison].map(([key,items])=>{
      const x=metrics(items);
      return [key,items.length,x.generated,x.reviewed,x.approved,rate(x.approval),rate(x.rejection),
        money(x.cost),money(x.perApproved),money(x.perClip),money(x.perHour),number(x.yield)];
    });
    root.replaceChildren(stats([["Per approved Short",money(m.perApproved)],["Per Short",money(m.perClip)],
      ["Per source hour",money(m.perHour)],["Approved per hour",number(m.yield)]]),
      table("Shorts comparison",["Group","Videos","Shorts","Reviewed","Approved","Approval","Rejection","Cost",
        "Per approved","Per Short","Per hour","Approved/h"],details),
      text("p","Completed API runs started in this period, including all their costs. Rates use reviewed Shorts only. Approved includes ready to post.","muted"));
  }
  function attempt(r){
    const status=r.archived?"Archived":r.state==="running"?r.stage:r.state;
    const info=[r.date,r.pipeline,status,r.mode,r.models,r.effort,r.version,
      r.editor!=="Off"?"Astra · "+r.editor:null,money(r.cost)];
    const node=block("div","spend-attempt",text("strong",displayTitle(r.title)),text("p",info.filter(Boolean).join(" · "),"muted"));
    if(r.pipeline==="Shorts"){
      const value=metrics([r]);
      node.append(text("p",`${r.generated} Shorts · ${r.approved} approved · ${r.rejected} rejected`+
        (paid(r)&&r.approved?" · "+money(value.perApproved)+" per approved Short":"")));
    }
    if(r.asr_seconds!=null)node.append(text("p","Initial transcript · Local Whisper "+r.asr+" · "+duration(r.asr_seconds)+" · $0.00 API cost","muted"));
    else if(r.mode==="rediscover")node.append(text("p","Reused transcript · $0.00 API cost","muted"));
    if(r.usage.length)node.append(breakdown(r.usage));
    return node;
  }
  function recordings(){
    const term=$("spend-search").value.toLowerCase().trim();
    const rows=filtered.filter(r=>[r.title,r.models,r.source,r.id].join(" ").toLowerCase().includes(term));
    const root=$("spend-recordings");
    if(!rows.length){
      root.replaceChildren(text("p",term?"No matching videos. Try another title or model.":"No runs started in this period.","muted"));return;
    }
    const columns={title:"Video",created:"Started",duration:"Source",cost:"API cost",generated:"Shorts",
      approved:"Approved",worker:"Processing",models:"Models"};
    const headers=Object.entries(columns).map(([field,name])=>{
      const button=action(name+(sort===field?(descending?" ↓":" ↑"):""),()=>{
        descending=sort===field?!descending:field!=="title"&&field!=="models";
        sort=field;recordings();root.querySelector("[data-column='"+field+"']").focus({preventScroll:true});
      });
      button.dataset.column=field;
      return button;
    });
    const attempts=groups(data.runs,r=>r.group);
    const sorted=rows.slice().sort((a,b)=>{
      if(a[sort]==null||b[sort]==null)return Number(a[sort]==null)-Number(b[sort]==null);
      return (descending?-1:1)*(typeof a[sort]==="string"?a[sort].localeCompare(b[sort]):a[sort]-b[sort]);
    });
    const cells=sorted.map(r=>{
      const button=action(r.title,()=>{
        if(expanded.has(r.id))expanded.delete(r.id);else expanded.add(r.id);
        recordings();root.querySelector('[data-run="'+r.id+'"]').focus({preventScroll:true});
      });
      button.dataset.run=r.id;
      button.setAttribute("aria-expanded",expanded.has(r.id));
      const tag=r.archived?"Archived":r.state==="running"?r.stage:r.state;
      const title=block("div","spend-title",button,text("small",r.pipeline+" · "+tag,"muted"));
      return [title,r.date,duration(r.duration),paid(r)||r.cost?money(r.cost):"Included",
        r.pipeline==="Shorts"?r.generated:"N/A",r.pipeline==="Shorts"?r.approved:"N/A",duration(r.worker),
        block("div","spend-config",r.models,text("small",r.effort||"","muted"))];
    });
    const grid=table("Video history",headers,cells);
    grid.querySelector("[data-column='"+sort+"']").parentElement.setAttribute("aria-sort",descending?"descending":"ascending");
    const tr=grid.querySelectorAll("tbody > tr");
    sorted.forEach((r,i)=>{
      if(!expanded.has(r.id))return;
      const related=attempts.get(r.group);
      const full=block("td","spend-detail",text("h3","All attempts · "+money(sum(related,"cost"))+" total"),
        attempt(r),...related.filter(x=>x!==r).map(attempt));
      full.colSpan=headers.length;
      tr[i].after(block("tr","",full));
    });
    root.replaceChildren(text("p","One row per run started in this period. Select a title to compare all attempts, including matched recordings.","muted"),grid);
  }
  function render(){
    if(!data)return;
    const {today,runs}=data;
    const period=$("spend-period").value,pipeline=$("spend-pipeline").value;
    const from=$("spend-from"),to=$("spend-to");
    from.parentElement.hidden=to.parentElement.hidden=period!=="custom";
    const source=runs.filter(r=>!pipeline||r.pipeline===pipeline);
    const all=source.flatMap(r=>r.usage.filter(paid).map(u=>({...u,pipeline:r.pipeline})));
    const earliest=[today,...source.map(r=>r.date),...all.map(u=>u.date)].sort()[0];
    const end=period==="custom"?to.value:today;
    const start=period==="all"?earliest:period==="month"?today.slice(0,8)+"01":
      period==="custom"?from.value:shift(today,1-Number(period));
    const invalid=!start||!end||start>end||end>today||start<"1970-01-01"||start.length!==10||end.length!==10;
    $("spend-warning").hidden=!invalid;
    $("spend-warning").textContent=invalid?"Choose a valid date range ending today or earlier.":"";
    const root=$("spend-history");
    root.hidden=$("spend-videos").hidden=$("spend-quality").hidden=invalid;
    if(invalid)return;
    const within=r=>r.date>=start&&r.date<=end;
    const usage=all.filter(within);
    filtered=source.filter(within);
    if(usage.length){
      root.replaceChildren(block("div","spend-pair",chart(usage,start,end),byModel(usage)),
        text("h2","Processing stages"),text("p",`${money(sum(usage,"cost"))} estimated · ${money(sum(usage,"pending"))} pending · ${number(sum(usage,"calls"))} API requests`,"muted"),
        breakdown(usage),text("p","Audio cost is part of the edit total. N/A means a value was unavailable or didn’t apply.","muted"));
    }else root.replaceChildren(text("p","No API requests in this period.","muted"));
    const local=filtered.filter(r=>r.asr_seconds!=null);
    if(local.length)root.append(text("p",`Local Whisper · ${duration(sum(local,"asr_seconds"))} of transcription for runs started in this period · $0.00 API cost`,"muted"));
    quality();recordings();
  }
  async function load(){
    if(loading)return;
    clearTimeout(timer);
    loading=true;
    const status=$("analytics-status"), refresh=$("analytics-refresh");
    refresh.disabled=true;
    status.textContent=data?"Updating…":"Loading usage…";
    try{
      const payload=await api("/api/analytics");
      data=summarize(payload);
      for(const field of [$("spend-from"),$("spend-to")]){
        field.max=data.today;
        if(!field.value)field.value=field.id==="spend-from"?shift(data.today,-29):data.today;
      }
      // Keep table focus and horizontal scroll while the queue refreshes.
      const content=$("view-analytics");
      const focus=document.activeElement, key=focus.dataset?.run, column=focus.dataset?.column;
      const scroll=[...content.querySelectorAll(".spend-table")].map(node=>node.scrollLeft);
      overview();render();
      content.querySelectorAll(".spend-table").forEach((node,i)=>{node.scrollLeft=scroll[i]||0;});
      if(key||column)content.querySelector(key?'[data-run="'+key+'"]':'[data-column="'+column+'"]')?.focus({preventScroll:true});
      status.textContent="Updated "+new Date(data.updated*1000).toLocaleTimeString();
    }catch(error){
      status.textContent=error.status===404?"Restart the studio after processing finishes to enable Analytics.":data?"Showing older totals. Refresh to try again.":"Couldn’t load usage. Refresh to try again.";
    }finally{
      refresh.disabled=false;loading=false;
      if(currentView==="analytics"&&data?.runs.some(active)){
        timer=setTimeout(()=>{
          if(currentView==="analytics")load();
        },30000);
      }
    }
  }
  if(typeof document!=="undefined"){
    for(const id of ["spend-period","spend-from","spend-to","spend-pipeline"])$(id).onchange=render;
    $("spend-compare").onchange=()=>{if(data)quality();};
    $("spend-search").oninput=()=>{if(data)recordings();};
    $("analytics-refresh").onclick=load;
  }
  return {load,metrics,forecast,ranges,summarize};
})();
