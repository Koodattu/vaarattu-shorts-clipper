const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"../src/vaarattu_shorts/static/analytics.js"),"utf8");
const {metrics,forecast,ranges,summarize}=vm.runInNewContext(source+"\nstudioAnalytics",{displayTitle:title=>title});

test("period boundaries use Helsinki dates and a Monday week, with pending amounts separate",()=>{
  const rows=[{date:"2026-11-30",cost:1},{date:"2026-12-13",cost:2},{date:"2026-12-14",cost:4},
    {date:"2026-12-20",cost:8,pending:1}];
  assert.deepEqual([...ranges("2026-12-20",rows)],[8,12,14,15]);
  const run=summarize({runs:[{usage:rows}]}).runs[0];
  assert.equal(run.cost,15);
  assert.equal(run.pending,1);
});

test("rates count reviewed clips and weight by the number of clips and source hours",()=>{
  const stats=metrics([{generated:10,approved:1,rejected:2,duration:3600,cost:1},
    {generated:5,approved:1,rejected:1,duration:7200,cost:2}]);
  assert.equal(stats.approval,.4);
  assert.equal(stats.rejection,.6);
  assert.equal(stats.perClip,.2);
  assert.equal(stats.perHour,1);
  assert.equal(stats.perApproved,1.5);
  assert.equal(stats.yield,2/3);
  assert.equal(metrics([]).perApproved,null);
  assert.equal(metrics([{generated:3,approved:0,rejected:0,cost:3}]).approval,null);
  assert.equal(metrics([{cost:3}]).perHour,null);
});

test("batch estimates exclude work already paid for and respect each video's cap",()=>{
  const active={state:"running",cost:.25,duration:7200,cap:5};
  assert.equal(forecast([active]),null);
  const completed={state:"completed",cost:.5,duration:3600};
  assert.equal(forecast([active,completed,{state:"queued",duration:36000,cap:2,cost:0}]),2.75);
  assert.equal(forecast([completed]),0);
  assert.equal(forecast([active,completed,{state:"cancelled",cost:.8}]),.75);
});
