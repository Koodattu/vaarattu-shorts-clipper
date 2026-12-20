const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag="div") { this.tagName=tag; this.children=[]; this.value=""; this.textContent=""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children=nodes; }
  scrollIntoView(options) { this.scrollOptions=options; }
  focus() { this.focused=true; }
  pause() {}
  querySelectorAll() { return []; }
  setAttribute(name, value) { this[name]=value; }
  getContext() { return {}; }
  showModal() { this.open=true; }
  close() { this.open=false; }
}
function find(node, label) {
  if(node.textContent===label)return node;
  for(const child of node.children){const match=find(child,label);if(match)return match;}
}

test("Twitch library fetch, source filters, split status and selection preserve provider identity", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("video-filter").value="all";
  const twitchUrl="https://www.twitch.tv/videos/12345678901";
  const whole={id:"12345678901",provider:"twitch",title:"Twitch recording",url:twitchUrl,
    published:"2026-09-24T12:00:00Z",duration:7200,available:true,processed:false,
    partially_processed:true,state:"not_started",match_status:"matched",
    thumbnail:"https://static-cdn.jtvnw.net/recording.jpg",matched_sources:[
      {title:"Export (Part 1/2)",url:"https://www.youtube.com/watch?v=abcdefghijk",processed:true},
      {title:"Export (Part 2/2)",url:"https://www.youtube.com/watch?v=lmnopqrstuv",processed:false},
    ]};
  const youtube={...whole,id:"12345678901",provider:"youtube",title:"Different YouTube video",
    url:"https://www.youtube.com/watch?v=12345678901",thumbnail:undefined,
    partially_processed:false,match_status:"unmatched",matched_sources:[]};
  let library={configured:false,channel_id:"UCfixture",has_older:false,twitch:{configured:true,channel:"vaarattu"},videos:[youtube,whole]};
  let fail=true;const calls=[];
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async(url,options)=>{
      calls.push({url,method:options.method||"GET"});
      if(url==="/api/videos/twitch"){
        if(fail)return {ok:false,json:async()=>({detail:"Twitch unavailable. Saved videos preserved."})};
        library={...library,videos:[youtube,{...whole,processed:true,partially_processed:false,processed_via_match:true,completed_run_id:"other-run"}]};
        return {ok:true,json:async()=>library};
      }
      const responses={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[],"/api/videos":library};
      if(url.startsWith("/api/streams/search?"))return {ok:true,json:async()=>({status:"ready",matches:[]})};
      assert.ok(url in responses,`Unexpected request: ${url}`);
      return {ok:true,json:async()=>responses[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);
  await new Promise(setImmediate);
  assert.equal(nodes.get("fetch-videos").disabled,true);
  assert.equal(nodes.get("fetch-twitch").disabled,false);
  const list=nodes.get("channel-videos");
  const before=calls.length;
  nodes.get("video-source").value="twitch";nodes.get("video-source").oninput();
  assert.equal(list.children.length,1);
  assert.ok(find(list,"1 of 2 parts processed"));
  assert.ok(find(list,"Matched 2 YouTube parts"));
  assert.equal(list.children[0].children[0].src,whole.thumbnail);
  assert.equal(calls.length,before,"Source filtering must not fetch metadata");
  await find(list,"Create shorts").onclick();
  assert.equal(nodes.get("video").value,twitchUrl);
  assert.ok(find(nodes.get("selected-video"),"Twitch recording"));
  assert.ok(find(nodes.get("selected-video"),"Some matching YouTube parts are already processed. This run will process the whole Twitch recording."));
  assert.ok(calls.every(c=>c.method==="GET"),"Selecting does not start processing");
  nodes.get("video").value="12345678901";
  vm.runInContext("paintSelectedVideo()",context);
  assert.ok(find(nodes.get("selected-video"),"Different YouTube video"),"A bare numeric ID remains YouTube");
  await nodes.get("fetch-twitch").onclick();
  assert.equal(nodes.get("error").textContent,"Twitch unavailable. Saved videos preserved.");
  assert.ok(find(list,"Twitch recording"));
  assert.equal(nodes.get("fetch-twitch").disabled,false);
  fail=false;await nodes.get("fetch-twitch").onclick();
  assert.equal(calls.at(-1).url,"/api/videos/twitch");
  assert.ok(find(list,"Processed on matching recording"));
  assert.ok(find(list,"Previous results"));
  nodes.get("video-filter").value="partial";nodes.get("video-filter").oninput();
  assert.ok(find(list,"No saved videos match these filters."));
  nodes.get("video-filter").value="processed";nodes.get("video-filter").oninput();
  assert.ok(find(list,"Twitch recording"));
});

test("approved and mixed queues exclude final clips and undo restores content approval",async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(staticPath,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("review-player").load=()=>{};nodes.get("review-player").removeAttribute=()=>{};
  const clips=["approved","unreviewed","ready_to_post","not_approved"].map((status,i)=>({
    id:String(i),run_id:"run",revision:1,review_status:status,status:"ready",has_preview:true,title:status,start_us:0,end_us:5000000,
  }));
  const writes=[];
  const context=vm.createContext({
    currentView:"gallery",savedLayouts:[],layouts:async()=>{},api:async()=>clips.map(c=>({...c})),
    $:id=>nodes.get(id),text:(tag,value)=>Object.assign(new Element(tag),{textContent:value}),clipNotes:()=>[],
    document:{addEventListener(){}},reviewLabels:{ready_to_post:"Ready for posting",approved:"Approved"},
    saveClipReview:async(clip,status)=>{writes.push({id:clip.id,status});clip.review_status=status;},
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"review.js"),"utf8"),context);
  nodes.get("review-mode").value="approved";
  await nodes.get("review-mode").onchange();
  assert.equal(vm.runInContext("reviewQueue.map(c=>c.id).join(',')",context),"0");
  await nodes.get("review-ready").onclick({detail:1});
  assert.deepEqual(writes,[{id:"0",status:"ready_to_post"}]);
  assert.equal(vm.runInContext("reviewQueue.length",context),0);
  await nodes.get("review-undo").onclick();
  assert.deepEqual(writes[1],{id:"0",status:"approved"});
  assert.equal(vm.runInContext("reviewQueue[0].review_status",context),"approved");
  nodes.get("review-mode").value="both";
  await nodes.get("review-mode").onchange();
  assert.equal(vm.runInContext("reviewQueue.map(c=>c.id).join(',')",context),"0,1");
});

test("context review queues direction and note, preserves the original, and returns a revision or explanation", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const player=nodes.get("review-player");
  player.load=()=>{};player.play=async()=>{};player.removeAttribute=name=>{delete player[name];};
  let clip={id:"clip",run_id:"run",revision:1,status:"ready",has_preview:true,title:"Tarina",start_us:20000000,end_us:25000000};
  let runState="running",fail=true,requestId=0;
  const writes=[],listeners={};
  const context=vm.createContext({
    currentView:"review",savedLayouts:[],layouts:async()=>{},setTimeout:()=>0,clearTimeout:()=>{},
    $:id=>nodes.get(id),text:(tag,value)=>Object.assign(new Element(tag),{textContent:value}),clipNotes:()=>[],
    document:{addEventListener:(name,fn)=>{listeners[name]=fn;}},
    api:async(url,options)=>{
      if(url==="/api/clips")return [{...clip},{...clip,id:"other"}];
      if(url==="/api/runs/run")return {state:runState,clips:[clip]};
      assert.equal(url,"/api/clips/clip/context");
      writes.push(JSON.parse(options.body));
      if(fail)throw new Error("Recording is busy");
      requestId++;
      clip={...clip,context_request:{...writes.at(-1),id:String(requestId),status:"pending"}};
      return {run_id:"run",revision:clip.revision,request_id:String(requestId)};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"review.js"),"utf8"),context);
  await vm.runInContext("loadReviewQueue()",context);
  nodes.get("review-context").onclick({detail:1});
  assert.equal(nodes.get("review-context-dialog").open,true);
  assert.equal(nodes.get("review-context-before").checked,false);
  assert.equal(nodes.get("review-context-after").checked,false);
  listeners.keydown({key:"r",target:{closest:()=>null},preventDefault(){assert.fail("Modal must block review shortcuts");}});
  nodes.get("review-context-before").checked=true;
  nodes.get("review-context-note").value="Include the question";
  await nodes.get("review-context-form").onsubmit({preventDefault(){}});
  assert.equal(nodes.get("review-context-dialog").open,true);
  assert.match(nodes.get("review-context-message").textContent,/busy/);
  assert.equal(nodes.get("review-context-note").value,"Include the question");
  fail=false;
  await Promise.all([nodes.get("review-context-form").onsubmit({preventDefault(){}}),nodes.get("review-context-form").onsubmit({preventDefault(){}})]);
  assert.equal(writes.length,2,"Double submit must queue only one request");
  assert.deepEqual(writes[1],{expected_revision:1,before:true,after:false,note:"Include the question"});
  assert.equal(nodes.get("review-context-dialog").open,false);
  assert.equal(player.src,"/api/artifacts/clip/video?revision=1");
  assert.equal(nodes.get("review-approve").disabled,true);
  assert.equal(nodes.get("review-skip").disabled,false);
  clip={...clip,revision:2,previous_revision:1,context_request:{...clip.context_request,status:"expanded"}};
  runState="completed";
  await vm.runInContext("pollReviewRender()",context);
  assert.equal(player.src,"/api/artifacts/clip/video?revision=2");
  assert.equal(nodes.get("review-approve").disabled,false);
  nodes.get("review-context").onclick({detail:1});
  await nodes.get("review-context-form").onsubmit({preventDefault(){}});
  clip={...clip,context_request:{...clip.context_request,status:"unchanged",reason:"Ei lisäkontekstia."}};
  await vm.runInContext("pollReviewRender()",context);
  assert.equal(player.src,"/api/artifacts/clip/video?revision=2");
  assert.match(nodes.get("review-message").textContent,/Original clip kept.*Ei lisäkontekstia/);
  assert.equal(nodes.get("review-approve").disabled,false);
  runState="running";
  nodes.get("review-context").onclick({detail:1});
  await nodes.get("review-context-form").onsubmit({preventDefault(){}});
  await vm.runInContext("skipReview()",context);
  assert.match(nodes.get("review-message").textContent,/Context review continues/);
  assert.equal(vm.runInContext("reviewQueue[0].id",context),"other");
  assert.equal(vm.runInContext("reviewRendering",context),null);
});

test("review queue keeps runs grouped and serves ranked clips best first", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("review-player").load=()=>{};
  const clips=[
    {id:"third",run_id:"new",review_rank:3},
    {id:"first",run_id:"new",review_rank:1},
    {id:"second",run_id:"new",review_rank:2},
    {id:"older",run_id:"old",review_rank:1},
  ].map(c=>({...c,title:c.id,status:"ready",has_preview:true,revision:1,start_us:0,end_us:5000000}));
  const context=vm.createContext({
    currentView:"gallery",savedLayouts:[],layouts:async()=>{},api:async()=>clips,
    $:id=>nodes.get(id),text:(tag,value)=>Object.assign(new Element(tag),{textContent:value}),clipNotes:()=>[],
    document:{addEventListener(){}},
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"review.js"),"utf8"),context);
  await vm.runInContext("loadReviewQueue()",context);
  assert.equal(vm.runInContext("reviewQueue.map(c=>c.id).join(',')",context),"first,second,third,older");
  assert.equal(nodes.get("review-title").textContent,"first");
  assert.match(nodes.get("review-meta").textContent,/Priority 1/);
});

test("queue rerenders the selected layout and waits on the same clip for the new preview", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const player=nodes.get("review-player");
  player.play=async()=>{};player.load=()=>{};player.removeAttribute=name=>{delete player[name];};
  const clips=Array.from({length:2},(_,i)=>({id:`clip-${i}`,run_id:"render-run",title:`Moment ${i}`,
    status:"ready",has_preview:true,review_status:"unreviewed",revision:1,start_us:0,end_us:15000000}));
  let presets=[{id:"alternate",body:{name:"Alternate camera"}}],failRender=true,failPoll=false,runState="running";
  const writes=[],timers=[];
  const context=vm.createContext({
    setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout:()=>{},
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),addEventListener(){}},
    fetch:async(url,options)=>{
      let result;
      if(url==="/api/status")result={token:"fixture",models:{turbo:true},providers:{}};
      else if(url==="/api/layouts")result=presets;
      else if(url==="/api/runs")result=[];
      else if(url==="/api/videos")result={configured:false,videos:[]};
      else if(url==="/api/clips")result=clips.filter(c=>c.has_preview).map(c=>({...c}));
      else if(url==="/api/clips/clip-0/rerender"){
        const payload=JSON.parse(options.body);writes.push(payload);
        if(failRender)return {ok:false,json:async()=>({detail:"Finish this run before editing it."})};
        assert.deepEqual(payload,{expected_revision:clips[0].revision,layout_id:"alternate",trim_silence:false,video_encoder:"libx264"});
        runState="queued";
        clips[0]={...clips[0],revision:clips[0].revision+1,status:"pending",has_preview:false};
        result={revision:clips[0].revision,run_id:"render-run"};
      }else if(url==="/api/runs/render-run"){
        if(failPoll)throw new Error("Network unavailable");
        result={state:runState,clips:clips.map(c=>({...c}))};
      }else throw new Error(`Unexpected API request: ${url}`);
      return {ok:true,json:async()=>result};
    },
  });
  for(const file of ["model-choices.js","app.js","gallery.js","review.js"])vm.runInContext(fs.readFileSync(path.join(staticPath,file),"utf8"),context);
  await new Promise(setImmediate);
  vm.runInContext('goView("review")',context);await new Promise(setImmediate);
  const select=nodes.get("review-layout"),button=nodes.get("review-rerender");
  assert.ok(find(select,"Alternate camera"));assert.equal(button.disabled,false,"Pacing/encoding can change without changing layout");
  select.value="alternate";select.onchange();assert.equal(button.disabled,false);
  await button.onclick({detail:2});assert.equal(writes.length,0);
  await button.onclick({detail:1});
  assert.equal(nodes.get("review-title").textContent,"Moment 0");assert.equal(select.value,"alternate");
  assert.match(nodes.get("review-message").textContent,/Your place in the queue has been kept/);
  failRender=false;
  await button.onclick({detail:1});
  assert.equal(nodes.get("review-title").textContent,"Moment 0","Rerender must not advance the queue");
  assert.equal(nodes.get("review-progress").textContent,"2 left");
  assert.equal(player.hidden,true,"Never show the old preview as the new revision");
  assert.equal(nodes.get("review-empty-title").textContent,"Rendering new revision");
  for(const id of ["review-approve","review-reject","review-skip","review-rerender","review-layout"])assert.equal(nodes.get(id).disabled,true,id);
  await vm.runInContext('decideReview("approved");skipReview();undoReview();rerenderReview();',context);
  assert.equal(writes.length,2,"Do not allow review actions while rendering");
  failPoll=true;await vm.runInContext('pollReviewRender()',context);
  assert.match(nodes.get("review-message").textContent,/Retrying automatically/);
  assert.equal(nodes.get("review-approve").disabled,true);
  failPoll=false;
  clips[0]={...clips[0],status:"ready",has_preview:true};runState="completed";
  await timers.at(-1)();
  assert.equal(nodes.get("review-title").textContent,"Moment 0");
  assert.equal(player.src,"/api/artifacts/clip-0/video?revision=2");
  assert.equal(player.hidden,false);assert.equal(nodes.get("review-approve").disabled,false);
  assert.equal(select.value,"alternate");
  assert.match(nodes.get("review-message").textContent,/New revision ready/);
  assert.equal(clips[0].review_status,"unreviewed");
  await button.onclick({detail:1});
  clips[0]={...clips[0],status:"held",flags:["Camera crop needs attention."]};
  await vm.runInContext('pollReviewRender()',context);
  assert.equal(nodes.get("review-title").textContent,"Moment 0");
  assert.equal(nodes.get("review-empty-title").textContent,"Render needs attention");
  assert.equal(nodes.get("review-approve").disabled,true);
  assert.equal(nodes.get("review-render-run").hidden,false);
  assert.equal(nodes.get("review-notes").disabled,false);
  presets=[];await nodes.get("refresh-review").onclick();
  assert.equal(select.disabled,true);assert.equal(button.disabled,false);
  assert.ok(find(select,"Current layout"));
});

test("manual review queue advances only after saving, supports undo and guards shortcuts", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const player=nodes.get("review-player");
  player.play=async()=>{player.paused=false;};player.pause=()=>{player.paused=true;};
  player.load=()=>{};player.removeAttribute=name=>{delete player[name];};
  const clips=Array.from({length:6},(_,i)=>({id:`clip-${i}`,run_id:"run",title:`Moment ${i}`,
    status:"ready",has_preview:true,review_status:"unreviewed",revision:1,start_us:0,end_us:15000000}));
  clips[3].status="held";clips[4].review_status="approved";clips[5].has_preview=false;
  let keydown, releaseSave, failSave=false, holdSave=false, failLoad=false;
  const writes=[];
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),
      addEventListener:(name,fn)=>{if(name==="keydown")keydown=fn;}},
    fetch:async(url,options)=>{
      let result;
      if(url==="/api/status")result={token:"fixture",models:{turbo:true},providers:{}};
      else if(url==="/api/layouts"||url==="/api/runs")result=[];
      else if(url==="/api/videos")result={configured:false,videos:[]};
      else if(url==="/api/clips"){
        if(failLoad)return {ok:false,json:async()=>({detail:"Unable to load clips."})};
        result=clips.map(c=>({...c}));
      }else if(url.endsWith("/review")){
        const body=JSON.parse(options.body);writes.push(body);
        if(holdSave)await new Promise(resolve=>{releaseSave=resolve;});
        if(failSave)return {ok:false,json:async()=>({detail:"This clip changed. Reload it before reviewing."})};
        const clip=clips.find(c=>url===`/api/clips/${c.id}/review`);
        assert.equal(body.expected_revision,clip.revision);
        clip.review_status=body.status;if(body.note!==undefined)clip.review_note=body.note.trim();result={...clip};
      }else throw new Error(`Unexpected API request: ${url}`);
      return {ok:true,json:async()=>result};
    },
  });
  for(const file of ["model-choices.js","app.js","gallery.js","review.js"])vm.runInContext(fs.readFileSync(path.join(staticPath,file),"utf8"),context);
  await new Promise(setImmediate);
  vm.runInContext('goView("review")',context);await new Promise(setImmediate);
  assert.equal(nodes.get("view-review").hidden,false);
  assert.equal(nodes.get("review-progress").textContent,"3 left","Only finished unreviewed previews enter the queue");
  assert.equal(nodes.get("review-title").textContent,"Moment 0");
  assert.equal(player.src,"/api/artifacts/clip-0/video?revision=1");
  const reason=nodes.get("review-rejection-reason");
  assert.equal(reason.disabled,false);
  reason.value="Only save this if rejected";
  const key=(value,extra={})=>keydown({key:value,code:value===" "?"Space":"",target:{closest:()=>null},preventDefault(){},...extra});
  key("a",{repeat:true});key("a",{ctrlKey:true});key("a",{target:{closest:()=>true}});
  nodes.get("clip-notes-dialog").open=true;key("a");nodes.get("clip-notes-dialog").open=false;
  assert.equal(writes.length,0);
  await nodes.get("review-approve").onclick({detail:2});assert.equal(writes.length,0,"Ignore the second click of a double click");
  holdSave=true;
  const saving=nodes.get("review-approve").onclick({detail:1});
  assert.equal(nodes.get("review-title").textContent,"Moment 0","Do not advance before a successful save");
  assert.equal(nodes.get("review-reject").disabled,true);
  assert.equal(reason.disabled,true);
  key("r");key("s");key("u");
  assert.equal(writes.length,1,"Saving blocks additional decisions and navigation");
  releaseSave();holdSave=false;await saving;
  assert.equal(clips[0].review_status,"approved");
  assert.equal(writes[0].note,undefined,"Approval does not save a draft rejection reason");
  assert.equal(reason.value,"","A reason must not leak into the next clip");
  assert.equal(nodes.get("review-title").textContent,"Moment 1");
  assert.equal(nodes.get("review-undo").disabled,false);
  await nodes.get("review-undo").onclick();
  assert.equal(clips[0].review_status,"unreviewed");
  assert.equal(nodes.get("review-title").textContent,"Moment 0");
  assert.equal(nodes.get("review-undo").disabled,true);
  nodes.get("review-notes").onclick();
  nodes.get("review-reason").value="Missing context";
  await nodes.get("save-review-reason").onclick();
  nodes.get("close-clip-notes").onclick();
  assert.equal(reason.value,"Missing context","Notes dialog saves update the queue reason");
  reason.value="Too short; missing the setup";
  const beforeTyping=writes.length;
  key("r",{target:{closest:selector=>selector.includes("textarea")?reason:null}});
  assert.equal(writes.length,beforeTyping,"Typing in the reason must not reject the clip");
  failSave=true;
  await nodes.get("review-reject").onclick({detail:1});
  assert.equal(nodes.get("review-title").textContent,"Moment 0");
  assert.match(nodes.get("review-message").textContent,/Your place in the queue has been kept/);
  assert.equal(nodes.get("review-approve").disabled,false);
  assert.equal(reason.value,"Too short; missing the setup","Failed saves preserve the draft");
  failSave=false;key("r");await new Promise(setImmediate);
  assert.equal(clips[0].review_status,"not_approved");
  assert.equal(clips[0].review_note,"Too short; missing the setup");
  assert.equal(reason.value,"");
  await nodes.get("review-undo").onclick();
  assert.equal(reason.value,"Too short; missing the setup","Undo restores the saved reason for editing");
  reason.value="";
  await nodes.get("review-reject").onclick({detail:1});
  assert.equal(clips[0].review_status,"not_approved","A reason is optional");
  assert.equal(clips[0].review_note,"","An existing reason can be cleared");
  const beforeSkip=writes.length;key("s");
  assert.equal(writes.length,beforeSkip);assert.equal(clips[1].review_status,"unreviewed");
  assert.equal(nodes.get("review-title").textContent,"Moment 2");
  key(" ");assert.equal(player.paused,true);key(" ");assert.equal(player.paused,false);
  key(" ",{target:{closest:selector=>selector==="button"?{}:null}});
  assert.equal(player.paused,true,"Space controls playback even after clicking Skip");
  key("a");await new Promise(setImmediate);
  assert.equal(nodes.get("review-empty").hidden,false);
  assert.equal(nodes.get("review-empty-title").textContent,"Remaining clips skipped");
  assert.equal(nodes.get("review-approve").disabled,true);
  assert.equal(reason.disabled,true);
  assert.equal(player.src,undefined);
  await nodes.get("refresh-review").onclick();
  assert.equal(nodes.get("review-title").textContent,"Moment 1","Refresh returns skipped clips");
  key("a");await new Promise(setImmediate);
  assert.equal(nodes.get("review-empty-title").textContent,"You're all caught up");
  await nodes.get("review-undo").onclick();
  assert.equal(nodes.get("review-title").textContent,"Moment 1","Undo works after finishing the queue");
  failLoad=true;await nodes.get("refresh-review").onclick();
  assert.equal(nodes.get("review-title").textContent,"Moment 1");
  assert.equal(nodes.get("review-message").textContent,"Unable to load clips.");
  vm.runInContext('goView("process")',context);
  assert.equal(player.paused,true,"Leaving review stops playback");
  const beforeLeave=writes.length;key("a");assert.equal(writes.length,beforeLeave);
});

test("gallery reviews persist in the UI, filter across runs and preserve playback", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("gallery-filter").value="all";
  nodes.get("gallery-posting-filter").value="all";
  nodes.get("video-filter").value="all";
  const clips=Array.from({length:14},(_,i)=>({id:`clip-${i}`,run_id:`run-${i%2}`,title:`Moment ${i}`,
    status:"ready",review_status:"unreviewed",start_us:0,end_us:15000000,revision:1,has_preview:true,
    source_url:`https://www.youtube.com/watch?v=source-${i%2}`}));
  const calls=[];let failReview=false;
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async(url,options)=>{
      calls.push({url,options});let result;
      if(url==="/api/status")result={token:"fixture",models:{turbo:true},providers:{}};
      else if(url==="/api/layouts"||url==="/api/runs")result=[];
      else if(url==="/api/videos")result={configured:false,videos:[{id:"source-1",title:"Second recording",url:clips[1].source_url}]};
      else if(url==="/api/clips")result=clips.map(c=>({...c}));
      else if(url==="/api/publishing/buffer")result={clips:[]};
      else if(url.endsWith("/review")){
        if(failReview)return {ok:false,json:async()=>({detail:"Review could not be saved."})};
        const body=JSON.parse(options.body),clip=clips.find(c=>url===`/api/clips/${c.id}/review`);
        assert.equal(options.headers["X-Local-Token"],"fixture");assert.equal(body.expected_revision,1);
        clip.review_status=body.status;if(body.note!==undefined)clip.review_note=body.note.trim();result={...clip};
      }else throw new Error(`Unexpected API request: ${url}`);
      return {ok:true,json:async()=>result};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"gallery.js"),"utf8"),context);
  await new Promise(setImmediate);
  vm.runInContext('goView("gallery")',context);
  await new Promise(setImmediate);
  assert.equal(nodes.get("view-gallery").hidden,false);
  assert.equal(nodes.get("nav-gallery")["aria-current"],"page");
  const grid=nodes.get("gallery-clips"),first=grid.children[0],video=first.children[0];
  video.currentTime=5;
  assert.equal(grid.children.length,12);
  assert.equal(nodes.get("gallery-page").textContent,"1–12 of 14 clips");
  await find(first,"Approve").onclick();
  assert.equal(clips[0].review_status,"approved");
  assert.ok(find(first,"Approved"));
  assert.equal(grid.children[0],first);
  assert.equal(first.children[0],video);assert.equal(video.currentTime,5);
  await nodes.get("refresh-gallery").onclick();
  assert.equal(grid.children[0],first,"Refreshing unchanged clips preserves preview nodes");
  await find(first,"Not approved").onclick();
  assert.equal(clips[0].review_status,"not_approved");
  find(first,"Review reason").onclick();
  nodes.get("review-reason").value="Needs more context";
  await nodes.get("save-review-reason").onclick();
  assert.equal(clips[0].review_status,"not_approved","Saving a reason does not approve or clear the clip");
  assert.equal(clips[0].review_note,"Needs more context");
  assert.equal(nodes.get("review-reason-message").textContent,"Reason saved.");
  nodes.get("close-clip-notes").onclick();
  await nodes.get("refresh-gallery").onclick();
  find(first,"Review reason").onclick();
  assert.equal(nodes.get("review-reason").value,"Needs more context");
  failReview=true;nodes.get("review-reason").value="Keep this unsaved draft";
  await nodes.get("save-review-reason").onclick();
  assert.equal(nodes.get("review-reason").value,"Keep this unsaved draft");
  assert.equal(nodes.get("review-reason-message").textContent,"Review could not be saved.");
  assert.equal(clips[0].review_note,"Needs more context");
  failReview=false;nodes.get("close-clip-notes").onclick();
  await find(first,"Clear review").onclick();
  assert.equal(clips[0].review_status,"unreviewed");
  assert.equal(clips[0].review_note,"Needs more context");
  failReview=true;
  await find(first,"Approve").onclick();
  assert.ok(find(first,"Unreviewed"));assert.equal(find(first,"Approve").disabled,false);
  assert.equal(nodes.get("error").textContent,"Review could not be saved.");
  failReview=false;
  const before=calls.length;
  nodes.get("next-gallery").onclick();
  assert.equal(grid.children.length,2);assert.equal(nodes.get("gallery-page").textContent,"13–14 of 14 clips");
  nodes.get("previous-gallery").onclick();
  nodes.get("gallery-search").value="Second recording";nodes.get("gallery-search").oninput();
  assert.equal(grid.children.length,7);assert.ok(find(grid,"Moment 13"));
  assert.equal(calls.length,before,"Search and pagination stay local");
  nodes.get("gallery-search").value="";nodes.get("gallery-filter").value="unreviewed";nodes.get("gallery-filter").oninput();
  await find(grid.children[0],"Approve").onclick();
  assert.equal(find(grid,"Moment 0"),undefined,"Reviewed clips leave the Unreviewed filter");
  nodes.get("gallery-filter").value="approved";nodes.get("gallery-filter").oninput();
  assert.equal(grid.children.length,1);assert.ok(find(grid,"Moment 0"));
  clips[0].revision=2;clips[0].review_status="unreviewed";
  await nodes.get("refresh-gallery").onclick();
  assert.ok(find(grid,"No clips match these filters."));
  clips.length=0;
  await nodes.get("refresh-gallery").onclick();
  assert.ok(find(grid,"No rendered clips yet."));
});

test("channel selection, local filters and continuous loading preserve existing cards", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("video-filter").value="all";
  const videos=[
    {id:"abc_def-ghI",title:"Uusi keskustelu",published:"2026-09-01T12:00:00Z",duration:3600,
     available:true,processed:false,state:"not_started",url:"https://www.youtube.com/watch?v=abc_def-ghI"},
    {id:"0123456789_",title:"Vanha keskustelu",published:"2026-08-01T12:00:00Z",duration:3600,
     available:true,processed:true,state:"completed",outcome:"no_candidates",url:"https://www.youtube.com/watch?v=0123456789_"},
  ];
  const library={configured:true,channel_id:"UCfixture",channel_title:"VaarattuVODs",has_older:true,fetched_at:1,videos};
  const calls=[],streamSearches=[];
  const context=vm.createContext({
    document:{getElementById(id){assert.ok(nodes.has(id),`Missing HTML element: ${id}`);return nodes.get(id);},
              createElement:tag=>new Element(tag)},
    fetch:async(url,options)=>{
      if(url.startsWith("/api/streams/search?")){
        streamSearches.push(url);
        return {ok:true,json:async()=>({status:"ready",matches:[],suggestedStreamId:null})};
      }
      calls.push({url,method:options.method||"GET"});
      const responses={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},
                       "/api/layouts":[],"/api/runs":[],"/api/videos":library,
                       "/api/videos/older":{...library,has_older:false}};
      assert.ok(url in responses,`Unexpected API request: ${url}`);
      return {ok:true,json:async()=>responses[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);
  await new Promise(setImmediate);
  const list=nodes.get("channel-videos");
  assert.equal(list.children.length,2);
  assert.ok(calls.every(c=>c.method==="GET"));
  await find(list,"Create shorts").onclick();
  assert.equal(nodes.get("video").value,videos[0].url);
  assert.equal(nodes.get("view-process").hidden,false);
  assert.equal(nodes.get("view-library").hidden,true);
  assert.equal(nodes.get("nav-process")["aria-current"],"page");
  assert.ok(find(nodes.get("selected-video"),videos[0].title));
  assert.ok(calls.every(c=>c.method==="GET"),"Selection must not queue a run");
  const before=calls.length;
  nodes.get("video-filter").value="processed";
  nodes.get("video-filter").oninput();
  assert.equal(list.children.length,1);
  assert.ok(find(list,"Vanha keskustelu"));
  assert.ok(find(list,"Processed · No suitable clips"));
  await find(list,"Create shorts again").onclick();
  assert.equal(nodes.get("video").value,videos[1].url);
  nodes.get("video-search").value="no match";
  nodes.get("video-search").oninput();
  assert.ok(find(list,"No saved videos match these filters."));
  assert.equal(calls.length,before,"Filtering must not use API quota");
  assert.equal(streamSearches.length,2,"Each selected recording gets one read-only stream lookup");
  vm.runInContext('goView("library")',context);
  await nodes.get("load-more-videos").onclick();
  assert.deepEqual(calls.at(-1),{url:"/api/videos/older",method:"POST"});
  assert.equal(nodes.get("load-more-videos").hidden,true);
  nodes.get("video-search").value="";
  nodes.get("video-filter").value="all";
  for(let i=0;i<24;i++)videos.push({...videos[0],id:`fixture-${i}`,title:`Recording ${i}`});
  nodes.get("video-filter").oninput();
  assert.equal(list.children.length,12);
  assert.equal(nodes.get("video-count").textContent,"26 saved videos");
  const pageCalls=calls.length, firstCard=list.children[0];
  await nodes.get("load-more-videos").onclick();
  assert.equal(list.children.length,24);
  assert.equal(list.children[0],firstCard,"Loading more must preserve existing card elements");
  await nodes.get("load-more-videos").onclick();
  assert.equal(list.children.length,26);
  assert.equal(nodes.get("load-more-videos").hidden,true);
  assert.equal(calls.length,pageCalls,"Revealing saved recordings must not call the API");
  nodes.get("video-search").value="Recording 8";
  nodes.get("video-search").oninput();
  assert.equal(list.children.length,1);
  assert.equal(nodes.get("video-count").textContent,"1 saved video");
  assert.equal(nodes.get("video-count").focused,undefined,"Typing a filter must retain input focus");
  vm.runInContext('editing={};goView("editor");goView("layouts");',context);
  assert.equal(nodes.get("layout-return").href,"#editor");
  vm.runInContext('goView("process");goView("layouts");',context);
  assert.equal(nodes.get("layout-return").href,"#process");
  assert.equal(nodes.get("video").value,videos[1].url,"Navigation must preserve the selected source");
});

test("scroll loading appends cached cards, serializes remote fetches and stops on errors or empty batches",async()=>{
  const directory=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(directory,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("video-filter").value="all";
  const videos=Array.from({length:25},(_,i)=>({id:`video-${i}`,provider:"youtube",title:`Recording ${i}`,
    url:`https://www.youtube.com/watch?v=video-${i}`,available:true,state:"not_started"}));
  let library={configured:true,has_older:true,videos};
  let intersect,finishFetch,requests=0,observing=false;
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    IntersectionObserver:class {
      constructor(callback){intersect=()=>callback([{isIntersecting:true}]);}
      observe(node){assert.equal(node,nodes.get("video-load-more"));observing=true;}
      disconnect(){observing=false;}
    },
    fetch:async(url,options)=>{
      if(url==="/api/videos/older"){
        requests++;assert.equal(options.method,"POST");
        return new Promise(resolve=>{finishFetch=resolve;});
      }
      const initial={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[],"/api/videos":library};
      assert.ok(url in initial,url);return {ok:true,json:async()=>initial[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(directory,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(directory,"app.js"),"utf8"),context);
  await new Promise(setImmediate);
  const list=nodes.get("channel-videos"), first=list.children[0];
  assert.equal(list.children.length,12);assert.equal(observing,true);
  vm.runInContext('goView("gallery")',context);intersect();
  assert.equal(list.children.length,12,"A hidden library must not load more");
  vm.runInContext('goView("library")',context);
  intersect();assert.equal(list.children.length,24);assert.equal(requests,0);
  intersect();assert.equal(list.children.length,25);assert.equal(requests,0);
  assert.equal(list.children[0],first);
  intersect();intersect();await nodes.get("load-more-videos").onclick();
  assert.equal(requests,1,"Repeated intersections and clicks share one pending request");
  assert.equal(nodes.get("fetch-videos").disabled,true);
  finishFetch({ok:false,json:async()=>({detail:"YouTube temporarily unavailable"})});
  await new Promise(setImmediate);
  assert.match(nodes.get("video-load-status").textContent,/temporarily unavailable/);
  assert.equal(nodes.get("load-more-videos").textContent,"Retry loading videos");
  assert.equal(list.children[0],first);assert.equal(observing,false);
  assert.equal(nodes.get("error").scrollOptions,undefined,"Background failure must not scroll to the page header");
  intersect();assert.equal(requests,1,"An error must not trigger automatic retries");
  const retry=nodes.get("load-more-videos").onclick();
  library={...library,videos:[...videos,{...videos[0],id:"older",title:"Older recording"}]};
  finishFetch({ok:true,json:async()=>library});await retry;
  assert.equal(requests,2);assert.equal(list.children.length,26);assert.equal(list.children[0],first);
  assert.equal(observing,true);
  intersect();finishFetch({ok:true,json:async()=>library});await new Promise(setImmediate);
  assert.equal(observing,false);intersect();assert.equal(requests,3,"An empty batch must not drain the remote archive");
  assert.match(nodes.get("video-load-status").textContent,/No new matches/);
  const pending=nodes.get("load-more-videos").onclick();
  nodes.get("video-search").value="Recording";nodes.get("video-search").oninput();
  finishFetch({ok:true,json:async()=>library});await pending;
  assert.equal(list.children.length,12,"A delayed load cannot expand a newly changed filter");
  nodes.get("video-source").value="twitch";nodes.get("video-source").oninput();
  assert.equal(nodes.get("load-more-videos").hidden,true);
  intersect();assert.equal(requests,4,"A Twitch-only filter must not fetch YouTube pages");
  nodes.get("video-search").value="";nodes.get("video-source").value="all";
  nodes.get("video-source").oninput();intersect();intersect();
  const last=nodes.get("load-more-videos").onclick();
  finishFetch({ok:true,json:async()=>({...library,has_older:false})});await last;
  assert.equal(nodes.get("load-more-videos").hidden,true);assert.equal(observing,false);
  assert.match(nodes.get("video-load-status").textContent,/reached the end/);
});

test("opening the process page waits for the saved title and automatically matches once", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(staticPath,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes.get("video").value="aaaaaaaaaaa";
  let loadLibrary,finishSearch;
  const searches=[];
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async(url)=>{
      if(url==="/api/videos")return new Promise(resolve=>{loadLibrary=data=>resolve({ok:true,json:async()=>data});});
      if(url.startsWith("/api/streams/search?")){
        searches.push(url);return new Promise(resolve=>{finishSearch=data=>resolve({ok:true,json:async()=>data});});
      }
      const responses={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[]};
      assert.ok(url in responses,url);return {ok:true,json:async()=>responses[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);
  vm.runInContext('goView("process")',context);await new Promise(setImmediate);
  assert.equal(searches.length,0,"Wait for saved metadata before attempting the automatic lookup");
  loadLibrary({videos:[{id:"aaaaaaaaaaa",url:"https://www.youtube.com/watch?v=aaaaaaaaaaa",title:"9.7.2026 - Saved title"}]});await new Promise(setImmediate);
  assert.equal(searches.length,1);
  assert.equal(new URL(searches[0],"http://localhost").searchParams.get("q"),"9.7.2026 - Saved title");
  assert.equal(nodes.get("stream-query").value,"9.7.2026 - Saved title");
  vm.runInContext('goView("library");goView("process")',context);
  assert.equal(searches.length,1,"Opening during lookup must not duplicate it");
  finishSearch({status:"ready",matches:[{id:254,startTime:"2026-07-09T12:00:00Z",titles:["Saved title"],reason:"Similar title",streamOffsetSeconds:null}],suggestedStreamId:254});await new Promise(setImmediate);
  assert.equal(nodes.get("stream-id").value,"254");
  nodes.get("stream-id").value="99";nodes.get("stream-id").oninput();
  vm.runInContext('goView("library");goView("process")',context);
  assert.equal(searches.length,1);assert.equal(nodes.get("stream-id").value,"99","Returning preserves a manual mapping");
  nodes.get("video").value="bbbbbbbbbbb";
  vm.runInContext('goView("library");goView("process")',context);
  assert.equal(searches.length,2,"Opening with a different video must automatically look it up");
  assert.equal(nodes.get("stream-query").value,"");
  finishSearch({status:"ready",matches:[],suggestedStreamId:null});await new Promise(setImmediate);
});

test("stream matching fills clear suggestions, preserves manual input and discards stale responses", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(staticPath,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const pending=[];
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async(url)=>{
      if(url.startsWith("/api/streams/search?"))return new Promise(resolve=>pending.push(value=>resolve({ok:true,json:async()=>value})));
      const responses={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[],"/api/videos":{videos:[]},"/api/streams/99":{id:99,startTime:"2026-07-09T12:00:00Z",segments:[{title:"Manual stream"}],youtubeVideos:[]}};
      assert.ok(url in responses,url);return {ok:true,json:async()=>responses[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);await new Promise(setImmediate);
  const match={id:254,startTime:"2026-07-09T12:00:00Z",titles:["Title"],reason:"Saved YouTube association",streamOffsetSeconds:12000};
  const result={status:"ready",matches:[match],suggestedStreamId:254};
  nodes.get("video").value="aaaaaaaaaaa";nodes.get("video").oninput();
  const first=nodes.get("find-stream").onclick();pending.shift()(result);await first;
  assert.equal(nodes.get("stream-id").value,"254");assert.equal(nodes.get("stream-offset").value,"12000");
  assert.equal(nodes.get("alignment").checked,false,"Identity and saved offsets are not timing confirmation");
  nodes.get("alignment").checked=true;
  nodes.get("video").value="bbbbbbbbbbb";nodes.get("video").oninput();
  assert.equal(nodes.get("stream-id").value,"");assert.equal(nodes.get("stream-offset").value,"");assert.equal(nodes.get("alignment").checked,false);
  const second=nodes.get("find-stream").onclick();
  nodes.get("stream-id").value="99";nodes.get("stream-id").oninput();
  pending.shift()(result);await second;
  assert.equal(nodes.get("stream-id").value,"99","Delayed search cannot overwrite a manual ID");
  assert.equal(nodes.get("find-stream").disabled,false);
  await nodes.get("check-stream").onclick();assert.match(nodes.get("stream-match-status").textContent,/Manual stream/);
  nodes.get("stream-query").value="Other title";nodes.get("stream-query").oninput();
  const third=nodes.get("find-stream").onclick();pending.shift()({...result,suggestedStreamId:null});await third;
  assert.equal(nodes.get("stream-id").value,"","Ambiguous matches require a choice");
  await find(nodes.get("stream-matches"),"Use this stream").onclick();assert.equal(nodes.get("stream-id").value,"254");
  nodes.get("alignment").checked=true;nodes.get("stream-offset").oninput();assert.equal(nodes.get("alignment").checked,false);
  const fourth=nodes.get("find-stream").onclick();
  nodes.get("video").value="ccccccccccc";nodes.get("video").oninput();pending.shift()(result);await fourth;
  assert.equal(nodes.get("stream-id").value,"","A previous video's result must not populate the new video");
  nodes.get("video").value="https://www.twitch.tv/videos/123";nodes.get("video").oninput();
  const twitch=nodes.get("video").onchange();
  pending.shift()({status:"ready",matches:[],recording_title:"Diablo evening"});await twitch;
  assert.equal(nodes.get("stream-query").value,"Diablo evening");
  assert.equal(nodes.get("alignment").checked,false);
  assert.equal(vm.runInContext('recordingContextUrl("https://www.twitch.tv/videos/123", 3720000000)',context),"https://www.twitch.tv/videos/123?t=1h1m50s");
  assert.equal(vm.runInContext('recordingContextUrl("aaaaaaaaaaa", 5000000)',context),"https://www.youtube.com/watch?v=aaaaaaaaaaa&t=0s");

});

test("Codex selection disables dollar cap and renders unknown costs", async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const html=fs.readFileSync(path.join(staticPath,"index.html"),"utf8");
  const nodes=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const run={id:"fixture-run",state:"completed",stage:"complete",message:"",clips:[],
    config:{video:"abc_def-ghI",provider:"codex",final_transcription:true,codex:{model:"gpt-6-luna"}},result:{coverage:"complete"},
    usage:{estimated_cost_usd:null,reserved_usd:null,budget_usd:null,request_count:1,input_tokens:800,
      output_tokens:120,cached_input_tokens:100,reasoning_tokens:20,unreported_requests:0,
      reported_counts:{cached_input_tokens:1,reasoning_tokens:1}}};
  let queued=false, submitted;
  const context=vm.createContext({
    crypto:{randomUUID:()=>"fixture-request"},
    setTimeout:()=>0,
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),body:{classList:{toggle(){}}},querySelectorAll:()=>[]},
    fetch:async(url,options)=>{
      let result;
      if(url==="/api/llm-preference")result=JSON.parse(options.body);
      else if(url==="/api/status")result={llm_preference:{choice:"default",budget_usd:null},llm_profiles:{codex:{provider:"codex"},openai:{provider:"openai"},"codex:gpt-6.1-terra":{provider:"codex",codex_model:"gpt-6.1-terra"}},token:"fixture",max_concurrent_jobs:2,models:{turbo:true,"large-v3":true},providers:{
        codex:{model:"gpt-6-luna",configured:true,available:true,reasoning_efforts:["low","high","max"]},openai:{model:"gpt-6-luna",configured:true,available:true,reasoning_efforts:["low","high","max"]}}};
      else if(url==="/api/concurrency"){
        assert.equal(options.method,"POST");
        assert.deepEqual(JSON.parse(options.body),{max_concurrent_jobs:3});
        result={max_concurrent_jobs:3};
      }
      else if(url==="/api/layouts")result=[];
      else if(url==="/api/videos")result={configured:false,videos:[]};
      else if(url==="/api/runs"&&options.method==="POST"){
        queued=true;submitted=JSON.parse(options.body);result={id:run.id};
      }else if(url==="/api/runs")result=queued?[run]:[];
      else if(url==="/api/runs/fixture-run")result=run;
      else throw new Error(`Unexpected API request: ${url}`);
      return {ok:true,json:async()=>result};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);
  await new Promise(setImmediate);
  assert.equal(nodes.get("job-concurrency").value,"2");
  assert.equal(nodes.get("final-transcription").disabled,false);
  nodes.get("final-transcription").checked=true;
  nodes.get("job-concurrency").value="3";
  await nodes.get("job-concurrency").onchange();
  assert.equal(nodes.get("job-concurrency").disabled,false);
  assert.ok(find(nodes.get("provider"),"Codex gpt-6-luna"));
  nodes.get("provider").value="codex";
  nodes.get("provider").onchange();
  assert.equal(nodes.get("budget").disabled,true);
  assert.equal(nodes.get("codex-note").hidden,false);
  assert.equal(nodes.get("local-settings").hidden,true);
  assert.equal(nodes.get("budget-field").hidden,true);
  nodes.get("budget").value="9";
  nodes.get("video").value="abc_def-ghI";
  await nodes.get("run-form").onsubmit({preventDefault(){}});
  assert.equal(submitted.provider,"codex");
  assert.equal(submitted.final_transcription,true);
  assert.ok(find(nodes.get("provider"),"OpenAI API - gpt-6-luna"));
  assert.equal(nodes.get("provider").children.filter(o=>o.value==="codex").length,1);
  assert.equal(nodes.get("provider").children.length,3);
  assert.ok(find(nodes.get("run-detail"),"Final clip captions: large-v3 · selected sections only."));
  assert.equal(submitted.budget_usd,0);
  assert.ok(find(nodes.get("provider"),"Codex gpt-6-luna"));
  nodes.get("provider").value="codex";nodes.get("provider").onchange();
  assert.equal(nodes.get("budget-field").hidden,true);
  assert.equal(nodes.get("codex-note").hidden,false);
  await nodes.get("run-form").onsubmit({preventDefault(){}});
  assert.equal(submitted.provider,"codex");assert.equal(submitted.codex_model,"gpt-6-luna");
  assert.equal(submitted.budget_usd,0);
  assert.equal(nodes.get("error").textContent,"");
  assert.equal(nodes.get("view-results").hidden,false);
  assert.equal(nodes.get("view-process").hidden,true);
  assert.ok(find(nodes.get("run-detail"),"Codex · gpt-6-luna · subscription usage · monetary cost unavailable."));
  nodes.get("provider").value="openai";
  nodes.get("provider").onchange();
  assert.equal(nodes.get("budget").disabled,false);
  assert.equal(nodes.get("budget-field").hidden,false);

  nodes.get("budget").defaultValue=html.match(/id="budget"[^>]*value="([^"]+)"/)?.[1];
  assert.equal(Number(html.match(/id="highlight-budget"[^>]*value="([^"]+)"/)?.[1]),2);
  const workspace=nodes.get("workspace-model"),apply=nodes.get("workspace-model-form").onsubmit;
  const open=nodes.get("workspace-model-open"),dialog=nodes.get("workspace-model-dialog"),effort=nodes.get("workspace-effort");
  open.onclick();
  workspace.value="openai";workspace.onchange();
  assert.equal(nodes.get("workspace-budget-field").hidden,false);
  assert.equal(Number(nodes.get("workspace-budget").value),2,"New workspace limits use the recording default");
  nodes.get("workspace-model-cancel").onclick();open.onclick();
  assert.equal(workspace.value,"default","Cancel discards the draft");
  workspace.value="codex:gpt-6.1-terra";workspace.onchange();effort.value="high";
  assert.equal(nodes.get("workspace-budget-field").hidden,true);
  await apply({preventDefault(){}});
  await nodes.get("run-form").onsubmit({preventDefault(){}});
  assert.deepEqual([submitted.provider,submitted.codex_model,submitted.budget_usd],["codex","gpt-6.1-terra",0]);
  assert.equal(dialog.open,false);
  open.onclick();assert.equal(effort.value,"high","Reopening shows the saved effort");
  workspace.value="default";workspace.onchange();
  assert.equal(nodes.get("workspace-effort-field").hidden,true);
  await apply({preventDefault(){}});
  await nodes.get("run-form").onsubmit({preventDefault(){}});
  assert.deepEqual([submitted.provider,submitted.budget_usd],["openai",9],"Default restores the individual choice and cap");
  run.clips=Array.from({length:12},(_,i)=>({id:`clip-${i}`,title:`Moment ${i}`,status:"pending",
    start_us:0,end_us:15000000,revision:1,has_preview:false,source_url:"https://www.youtube.com/watch?v=abc_def-ghI"}));
  await vm.runInContext('detail()',context);
  assert.equal(nodes.get("clips").children.length,10);
  assert.equal(nodes.get("clip-page").textContent,"1–10 of 12 clips");
  const firstClip=nodes.get("clips").children[0];
  run.message="Updated run status";
  await vm.runInContext('detail()',context);
  assert.equal(nodes.get("clips").children[0],firstClip,"Progress updates must preserve existing previews and focus");
  nodes.get("next-clips").onclick();
  assert.equal(nodes.get("clips").children.length,2);
  assert.ok(find(nodes.get("clips"),"Moment 10"));
  assert.equal(nodes.get("next-clips").hidden,true);
  nodes.get("previous-clips").onclick();
  assert.ok(find(nodes.get("clips"),"Moment 0"));
  run.state="running";
  await vm.runInContext('refresh()',context);
  assert.equal(nodes.get("run-button").disabled,false,"Active jobs must not block submitting another video");
  assert.equal(nodes.get("run-availability").hidden,false);
  run.state="paused";
  await vm.runInContext('refresh()',context);
  assert.equal(nodes.get("run-button").disabled,false);
  assert.equal(nodes.get("run-availability").hidden,true,"Paused jobs do not occupy a processing slot");
});

test("API errors preserve JSON messages and report plain-text server failures without retrying",async()=>{
  const staticPath=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(staticPath,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  let response,calls=0;
  const context=vm.createContext({
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async url=>{
      if(url==="/api/publishing/buffer/fill"){calls++;return response;}
      const initial={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[],"/api/videos":{videos:[]}};
      assert.ok(url in initial,url);return {ok:true,json:async()=>initial[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(staticPath,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(staticPath,"app.js"),"utf8"),context);await new Promise(setImmediate);
  const request=()=>vm.runInContext('api("/api/publishing/buffer/fill",{method:"POST"})',context);
  response={ok:false,status:500,json:async()=>{throw new SyntaxError("Unexpected token I");}};
  await assert.rejects(request(),/HTTP 500.*check its status before retrying/);assert.equal(calls,1);
  response={ok:false,status:400,json:async()=>({detail:"An existing submission needs attention."})};
  await assert.rejects(request(),/An existing submission needs attention/);assert.equal(calls,2);
  response={ok:false,status:502,json:async()=>null};
  await assert.rejects(request(),/HTTP 502/);assert.equal(calls,3);
  response={ok:true,status:200,json:async()=>{throw new SyntaxError("truncated");}};
  await assert.rejects(request(),/unreadable response/);assert.equal(calls,4);
  response={ok:false,status:422,json:async()=>({detail:[{msg:"Value error, Set a spending limit for the selected API provider.",loc:["body"],input:{private:"do not display"}}]})};
  await assert.rejects(request(),e=>e.message==="Set a spending limit for the selected API provider."&&e.status===422);assert.equal(calls,5);

});


test("held clips can still be rejected from their recording after cleanup controls move",async()=>{
  const directory=path.join(__dirname,"../src/vaarattu_shorts/static");
  const nodes=new Map([...fs.readFileSync(path.join(directory,"index.html"),"utf8").matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const writes=[];
  const run={state:"completed",clips:[{id:"held",revision:2,title:"Held clip",status:"held",has_preview:false,start_us:0,end_us:5000000,source_url:"https://www.youtube.com/watch?v=aaaaaaaaaaa"}]};
  const context=vm.createContext({run,
    document:{getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag)},
    fetch:async(url,options)=>{
      if(options.method==="POST"){writes.push({url,body:JSON.parse(options.body)});return {ok:true,json:async()=>({})};}
      const data={"/api/status":{token:"fixture",models:{turbo:true},providers:{}},"/api/layouts":[],"/api/runs":[],"/api/videos":{videos:[]}};
      assert.ok(url in data,url);return {ok:true,json:async()=>data[url]};
    },
  });
  vm.runInContext(fs.readFileSync(path.join(directory,"model-choices.js"),"utf8"),context);
  vm.runInContext(fs.readFileSync(path.join(directory,"app.js"),"utf8"),context);await new Promise(setImmediate);
  vm.runInContext('displayedRun=run;paintClips()',context);
  assert.equal(writes.length,0);await find(nodes.get("clips"),"Mark not approved").onclick();
  assert.deepEqual(writes,[{url:"/api/clips/held/review",body:{expected_revision:2,status:"not_approved"}}]);
});
