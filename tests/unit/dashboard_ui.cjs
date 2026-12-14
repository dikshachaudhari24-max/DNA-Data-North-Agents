// Execute the shipped dashboard in a minimal mock DOM. No browser or network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { randomUUID } = require("node:crypto");
const { resolve } = require("node:path");
const dir = resolve(__dirname, "../../src/dna/dashboard/static");
const html = fs.readFileSync(resolve(dir,"index.html"),"utf8");
const script = fs.readFileSync(resolve(dir,"dashboard.js"),"utf8");
const id = () => randomUUID().replaceAll("-","");
const project = {
  project_id:id(), source_path:id(), display_name:id(),
  chats:[], runs:[], compatibility:{supported:true},
};
const chat = {project_id:project.project_id, chat_id:id(), title:id(), messages:[], attachments:[]};
project.chats.push(chat);

async function exercise(handoff) {
  const calls = [];
  const nodes = {};
  function element() {
    const classes = new Set();
    return {
      value:"", textContent:"", children:[], style:{removeProperty(){}}, dataset:{},
      classList:{add:x=>classes.add(x),remove:x=>classes.delete(x),contains:x=>classes.has(x),
        toggle:(x,v)=>v?classes.add(x):classes.delete(x)},
      events:{},addEventListener(name,fn){this.events[name]=fn;},replaceChildren(){this.children=[];},append(...children){this.children.push(...children);},
      prepend(){},before(){},after(){},querySelectorAll(){return [];},
    };
  }
  for (const match of html.matchAll(/id="([^"]+)"/g)) nodes["#"+match[1]]=element();
  nodes["#conversation .empty-chat"]=element();
  const document = {
    createElement:element,createComment:element,querySelectorAll:()=>[],
    querySelector(selector) {
      if (selector.includes(".chat-run-card")) return null;
      assert.ok(selector in nodes,selector);
      return nodes[selector];
    }
  };
  const inputs=new Map([
    ["/api/health",{}],["/api/model/status?refresh=1",{state:"checking"}],
    ["/api/library",{projects:[project],selected_project_id:project.project_id,reports:[]}],
    ["/api/chats/"+chat.chat_id,{chat,runs:[]}],
    ["/api/projects/"+project.project_id+"/analysis",{
      classification:"Qt Quick",supported:true,counts:{analyzed:1},reasons:{},evidence:[],
      uncertainty:[],limitations:[],source_fingerprint:id(),
    }],
  ]);
  const context={
    document,URLSearchParams, history:{replaceState(){}},
    location:{hash:"#chat",search:handoff?"?"+new URLSearchParams({project:project.project_id,chat:chat.chat_id}):""},
    setInterval(){},clearInterval(){},window:{addEventListener(){}},
    fetch:async path=>{
      calls.push(path);
      assert.ok(inputs.has(path),path);
      return {ok:true,headers:{get:()=>"application/json"},json:async()=>inputs.get(path)};
    },
  };
  vm.runInNewContext(script,context);
  await new Promise(setImmediate);
  assert.equal(nodes["#chat-error"].textContent,"");
  assert.equal(nodes["#send-run"].disabled,true);
  assert.equal(nodes["#count-total"].textContent,"\u2014");
  assert.equal(nodes["#chat"].classList.contains("no-project"),!handoff);
  assert.equal(nodes["#prompt"].disabled,!handoff);
  assert.equal(calls.some(url=>url.endsWith("/analysis")),handoff);
  assert.ok(!calls.includes("/api/runs"));
  if (handoff) {
    assert.equal(nodes["#chat-title"].textContent,chat.title);
    const prompt = "click refresh => status = updated";
    const analysis = inputs.get("/api/projects/"+project.project_id+"/analysis");
    inputs.set("/api/requirements/preview",{
      analysis, review_id:id(), format:"Chat", extracted:prompt, fingerprint:id(),
      diagnostics:[],count:1,requirements:[{requirement_id:"R1",status:"EXECUTABLE",
        adapter_status:"Requires live UI",origin:"Chat",expected:"updated",instructions:[]}],
    });
    nodes["#prompt"].value=prompt;
    const reviewing=nodes["#review-chat"].events.click();
    await new Promise(setImmediate);
    assert.ok(nodes["#modal-preview"].textContent.includes(prompt));
    assert.ok(!calls.includes("/api/runs"));
    nodes["#modal-confirm"].events.click();
    await reviewing;
    assert.equal(nodes["#oracle-confirm"].checked,true);
    assert.equal(nodes["#send-run"].disabled,true);
    nodes["#process-id"].valueAsNumber=123;
    nodes["#process-id"].validity={valid:true};
    nodes["#trust-application"].checked=true;
    nodes["#trust-application"].events.change();
    assert.equal(nodes["#send-run"].disabled,false);
    nodes["#prompt"].value+=" changed";
    nodes["#prompt"].events.input();
    assert.equal(nodes["#send-run"].disabled,true);
    assert.equal(nodes["#oracle-confirm"].checked,false);
    assert.ok(!calls.includes("/api/runs"));
    assert.ok(nodes["#capabilities"].children.some(node=>node.textContent===project.source_path));
  } else {
    assert.ok(nodes["#conversation"].innerHTML.includes("Choose a local Qt project"));
  }
}
exercise(false).then(()=>exercise(true)).then(()=>console.log("Empty state, selected chat, typed review and invalidation passed"));
