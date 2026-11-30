// P1 manual prompt contracts using the real script and a small offline DOM.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.resolve(__dirname,'..');
const html=fs.readFileSync(path.join(root,'templates/index.html'),'utf8');
const script=fs.readFileSync(path.join(root,'static/studio.js'),'utf8');
async function setup(state='DISABLED', storage=new Map(), storageFailure=false) {
  const nodes=new Map(), requests=[], responses=[], clipboard=[], timers=[];
  const status={state,available:state==='READY',message:state==='DISABLED'?'LLM disabled. Manual prompt available.':'LLM ready.'};
  status.models=state==='READY'?[{id:'qwen3-8b',label:'Qwen'},{id:'gemma3-12b',label:'Gemma'}]:[];
  class Element {
    constructor(tag='div'){this.tag=tag;this.children=[];this.value='';this.textContent='';this.hidden=false;this.disabled=false;this.readOnly=false;this.listeners={}}
    set id(value){this._id=value;nodes.set(value,this)}
    get id(){return this._id}
    append(...children){this.children.push(...children)}
    replaceChildren(...children){this.children=children}
    setAttribute(name,value){this[name]=value}
    addEventListener(name,handler){this.listeners[name]=handler}
    querySelectorAll(tag){return this.children.flatMap(c=>[...(c.tag===tag?[c]:[]),...c.querySelectorAll(tag)])}
    showModal(){this.open=true}
    close(){this.open=false}
    focus(){this.focused=true}
    select(){this.selected=true}
  }
  for(const match of html.matchAll(/<([a-z]+)[^>]*\bid="([^"]+)"[^>]*>/g)){
    const n=new Element(match[1]);n.id=match[2];n.hidden=/\bhidden\b/.test(match[0]);
    n.readOnly=/\breadonly\b/.test(match[0]);n.disabled=/\bdisabled\b/.test(match[0]);
  }
  const services=[{id:'comfyui',name:'ComfyUI',state:'OFFLINE',port:8188,detail:'Offline'}];
  const entries=[{id:'baseline',name:'Baseline',source_file:'baseline.json',source_hash:'a'.repeat(64),format:'GUI',can_open:true,category:'KREA 2 / REALISM',version:'1',status:'READY',description:'Baseline',tags:[]}];
  const tabs=[];
  let statusError=false, clipboardError=false;
  const context=vm.createContext({
    localStorage:{getItem:key=>{if(storageFailure)throw Error('Storage unavailable');return storage.get(key)??null},
      setItem:(key,value)=>{if(storageFailure)throw Error('Storage unavailable');storage.set(key,value)}},
    document:{querySelector:()=>({content:'test-token'}),getElementById:id=>nodes.get(id),createElement:tag=>new Element(tag),
      querySelectorAll:selector=>selector==='button'?[...nodes.values()].filter(n=>n.tag==='button'):[]},
    window:{open(){const tab={document:{body:{}},location:{replace(url){tab.url=url}},close(){tab.closed=true}};tabs.push(tab);return tab}},
    navigator:{clipboard:{writeText:async text=>{if(clipboardError)throw Error('Clipboard unavailable');clipboard.push(text)}}},
    setInterval:fn=>{timers.push(fn);return 1},clearInterval:()=>{},
    fetch:async(url,options)=>{
      requests.push({url,...options});
      assert.ok(url.startsWith('/api/'),'Only local Studio endpoints');
      if(options.method==='POST'){
        assert.ok(['/api/prompt-coach','/api/services/comfyui/start','/api/workflows/baseline/open'].includes(url),'Unexpected mutation');
        const response=responses.shift();assert.ok(response,'Unexpected text/service request');return await response;
      }
      if(url==='/api/prompt-coach/status'&&statusError)throw Error('Connection failed');
      const data=url==='/api/status'?{services}:url==='/api/operation-mode'?{mode:'STRICT_LOCAL',checks:[]}:
        url==='/api/workflows'?{workflows:entries}:status;
      return {ok:true,json:async()=>data};
    }
  });
  vm.runInContext(script,context);await new Promise(setImmediate);
  const $=id=>nodes.get(id);$('workflow-select').value='baseline';
  return {$,requests,responses,clipboard,timers,status,services,entries,tabs,storage,answer:(data,ok=true)=>({ok,json:async()=>data}),
    submit:()=>$('coach-form').onsubmit({preventDefault(){}}),
    refreshStatus:()=>vm.runInContext('loadCoachStatus()',context),refreshServices:()=>vm.runInContext('refresh()',context),
    refreshWorkflows:()=>vm.runInContext('loadWorkflows()',context),
    statusError:()=>{statusError=true},clipboardError:()=>{clipboardError=true}};
}
const posts=f=>f.requests.filter(r=>r.method==='POST');
const statusRequests=f=>f.requests.filter(r=>r.url==='/api/prompt-coach/status');
function edit(f,id,text){f.$(id).value=text;f.$(id).listeners.input()}

test('followups include the full visible conversation and native answers stay immutable',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','  Merke: Rubin.\n');
  f.responses.push(f.answer({status:'final',final_prompt:'  Gemerkt.\n',thinking:'private native thinking'}));await f.submit();
  assert.equal(f.$('coach-conversation').hidden,false);assert.equal(f.$('coach-messages').children.length,2);
  assert.equal(f.$('coach-idea').value,'');assert.equal(f.$('coach-messages').children[0].children[1].textContent,'  Merke: Rubin.\n');
  edit(f,'coach-final-prompt','Manually edited output');edit(f,'coach-idea','Which word?');
  f.responses.push(f.answer({status:'final',final_prompt:'Rubin'}));await f.submit();
  assert.deepEqual(JSON.parse(posts(f)[1].body),{idea:'Which word?',model:'qwen3-8b',history:[
    {role:'user',content:'  Merke: Rubin.\n'},{role:'assistant',content:'  Gemerkt.\n'}]});
  assert.equal(f.$('coach-messages').children.length,4);
});

test('reload and model changes preserve saved conversation drafts and copy text',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Merke Rubin');
  f.responses.push(f.answer({status:'final',final_prompt:'Noted.',thinking:'Native thought'}));await f.submit();
  f.$('coach-model-select').value='gemma3-12b';f.$('coach-model-select').onchange();
  edit(f,'coach-idea','Which word?');edit(f,'coach-final-prompt','Editable draft');
  const g=await setup('READY',f.storage);
  assert.equal(g.$('coach-model-select').value,'gemma3-12b');assert.equal(g.$('coach-idea').value,'Which word?');
  assert.equal(g.$('coach-final-prompt').value,'Editable draft');assert.equal(g.$('coach-thinking-text').textContent,'Native thought');
  assert.equal(g.$('coach-messages').children.length,2);assert.equal(posts(g).length,0);
  g.responses.push(g.answer({status:'final',final_prompt:'Rubin'}));await g.submit();
  assert.deepEqual(JSON.parse(posts(g)[0].body).history,[{role:'user',content:'Merke Rubin'},{role:'assistant',content:'Noted.'}]);
});

test('only reset removes conversation and the next request starts with empty history',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Merke Rubin');
  f.responses.push(f.answer({status:'final',final_prompt:'Noted.'}));await f.submit();await f.$('refresh').onclick();
  assert.equal(f.$('coach-messages').children.length,2);
  f.$('coach-reset').onclick();assert.equal(f.$('coach-conversation').hidden,true);
  const g=await setup('READY',f.storage);assert.equal(g.$('coach-messages').children.length,0);
  edit(g,'coach-idea','Neuer Chat');g.responses.push(g.answer({status:'final',final_prompt:'Neu'}));await g.submit();
  assert.deepEqual(JSON.parse(posts(g)[0].body).history,[]);
});

test('failed followup preserves the earlier chat and retry sends no duplicate failed turn',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','First');f.responses.push(f.answer({status:'final',final_prompt:'Answer'}));await f.submit();
  edit(f,'coach-idea','Next');f.responses.push(f.answer({error:'Offline'},false));await f.submit();
  assert.equal(f.$('coach-messages').children.length,2);assert.equal(f.$('coach-idea').value,'Next');
  f.responses.push(f.answer({status:'final',final_prompt:'Done'}));await f.submit();
  assert.deepEqual(JSON.parse(posts(f)[1].body).history,JSON.parse(posts(f)[2].body).history);
  assert.equal(f.$('coach-messages').children.length,4);
});

test('editing during generation preserves drafts while retaining completed turn as context',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','First');let release;
  f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();edit(f,'coach-idea','Already writing next');
  release(f.answer({status:'final',final_prompt:'Answer'}));await pending;
  assert.equal(f.$('coach-idea').value,'Already writing next');assert.equal(f.$('coach-messages').children.length,2);
  f.responses.push(f.answer({status:'final',final_prompt:'Second'}));await f.submit();
  assert.deepEqual(JSON.parse(posts(f)[1].body).history,[{role:'user',content:'First'},{role:'assistant',content:'Answer'}]);
});

test('reset during generation prevents stale answer from reappearing after reload',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','First');let release;
  f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();f.$('coach-reset').onclick();
  release(f.answer({status:'final',final_prompt:'Stale'}));await pending;
  const g=await setup('READY',f.storage);assert.equal(g.$('coach-messages').children.length,0);
  assert.equal(g.$('coach-final-prompt').value,'');assert.equal(g.$('coach-idea').value,'');
});

test('corrupt saved chat is preserved until explicit reset and storage failure remains visible',async()=>{
  const storage=new Map([['local-ai-studio.chat.v1','invalid data']]);const f=await setup('READY',storage);
  assert.equal(f.$('coach-submit').disabled,true);assert.equal(storage.get('local-ai-studio.chat.v1'),'invalid data');
  assert.equal(f.$('coach-storage-warning').hidden,false);f.$('coach-reset').onclick();
  assert.equal(f.$('coach-submit').disabled,false);assert.deepEqual(JSON.parse(storage.get('local-ai-studio.chat.v1')).messages,[]);
  const g=await setup('READY',new Map(),true);edit(g,'coach-idea','Idea');g.responses.push(g.answer({status:'final',final_prompt:'Answer'}));await g.submit();
  assert.equal(g.$('coach-messages').children.length,2);assert.equal(g.$('coach-storage-warning').hidden,false);
});

test('model selection is explicit, survives refresh and never starts inference itself',async()=>{
  const f=await setup('READY');assert.equal(f.$('coach-model-select').children.length,2);
  f.$('coach-model-select').value='gemma3-12b';f.$('coach-model-select').onchange();await f.refreshStatus();
  assert.equal(f.$('coach-model-select').value,'gemma3-12b');assert.equal(posts(f).length,0);
  edit(f,'coach-idea','  My exact text\n');f.responses.push(f.answer({status:'final',final_prompt:'  RAW answer\n',thinking:'<script>native text</script>'}));await f.submit();
  assert.deepEqual(JSON.parse(posts(f)[0].body),{idea:'  My exact text\n',model:'gemma3-12b',history:[]});
  assert.equal(f.$('coach-thinking').hidden,false);assert.equal(f.$('coach-thinking-text').textContent,'<script>native text</script>');
  assert.equal(f.$('coach-thinking-text').children.length,0);await f.$('coach-copy').onclick();
  assert.deepEqual(f.clipboard,['  RAW answer\n']);assert.match(f.$('coach-final-state').textContent,/Gemma/);
  f.$('coach-model-select').value='qwen3-8b';f.$('coach-model-select').onchange();await f.refreshStatus();
  assert.match(f.$('coach-final-state').textContent,/Gemma/);assert.equal(f.$('coach-final-prompt').value,'  RAW answer\n');
  f.$('coach-reset').onclick();assert.equal(f.$('coach-thinking').hidden,true);
});

test('pending answer locks model selection and a changed selection discards stale output',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Idea');let release;
  f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();
  assert.equal(f.$('coach-model-select').disabled,true);
  f.$('coach-model-select').value='gemma3-12b';f.$('coach-model-select').onchange();
  release(f.answer({status:'final',final_prompt:'Stale'}));await pending;
  assert.equal(f.$('coach-final-prompt').value,'');assert.equal(f.$('coach-model-select').disabled,false);
});

test('disabled page has editable visible manual prompt and no fake answer or POST',async()=>{
  const f=await setup();assert.equal(f.$('coach-final').hidden,false);
  assert.equal(f.$('coach-final-prompt').readOnly,false);assert.equal(f.$('coach-idea').readOnly,false);
  assert.equal(f.$('coach-submit').disabled,true);assert.equal(f.$('coach-copy').disabled,true);
  assert.equal(f.$('coach-final-prompt').value,'');assert.match(f.$('coach-status').textContent,/LLM DISABLED/);
  assert.equal(posts(f).length,0);assert.equal(statusRequests(f).length,1);
});
test('manual editing and copy preserve exact text and workflow selection',async()=>{
  const f=await setup();edit(f,'coach-idea','Mein Motiv');edit(f,'coach-final-prompt','  My prompt.\nSecond line.  ');
  assert.equal(f.$('coach-copy').disabled,false);await f.$('coach-copy').onclick();
  assert.deepEqual(f.clipboard,['  My prompt.\nSecond line.  ']);assert.equal(f.$('workflow-select').value,'baseline');
  assert.equal(posts(f).length,0);
});
test('forced form submit while disabled does nothing and preserves input',async()=>{
  const f=await setup();edit(f,'coach-idea','Idee');edit(f,'coach-final-prompt','Manueller Prompt');await f.submit();
  assert.equal(posts(f).length,0);assert.equal(f.$('coach-final-prompt').value,'Manueller Prompt');
});
test('background timers never poll model or coach state',async()=>{
  const f=await setup();const count=statusRequests(f).length;
  f.timers.forEach(fn=>fn());await new Promise(setImmediate);
  assert.equal(statusRequests(f).length,count);assert.equal(posts(f).length,0);
});
test('explicit refresh preserves manual edits and disabled state',async()=>{
  const f=await setup();edit(f,'coach-idea','Idea');edit(f,'coach-final-prompt','Prompt');await f.$('refresh').onclick();
  assert.equal(f.$('coach-submit').disabled,true);assert.equal(f.$('coach-idea').value,'Idea');
  assert.equal(f.$('coach-final-prompt').value,'Prompt');assert.equal(posts(f).length,0);
});
test('explicit service action cannot reactivate or poll the text adapter',async()=>{
  const f=await setup();const count=statusRequests(f).length;
  const button=f.$('service-grid').children[0].children[2].children[0];
  f.responses.push(f.answer({state:'STARTING'}));const pending=button.onclick();f.$('confirm-ok').onclick();await pending;
  assert.equal(statusRequests(f).length,count);assert.equal(f.$('coach-submit').disabled,true);
  assert.deepEqual(posts(f).map(r=>r.url),['/api/services/comfyui/start']);
});
test('disabled, missing configuration and technical status failure are distinct',async()=>{
  for(const [state,label] of [['DISABLED','DISABLED'],['NOT_CONFIGURED','NOT CONFIGURED'],['ERROR','CONFIG ERROR']]){
    const f=await setup(state);assert.match(f.$('coach-status').textContent,new RegExp(label));assert.equal(f.$('coach-submit').disabled,true);
  }
  const f=await setup();edit(f,'coach-final-prompt','Keep me');f.statusError();await f.refreshStatus();
  assert.match(f.$('coach-status').textContent,/UNREACHABLE/);assert.equal(f.$('coach-final-prompt').value,'Keep me');
  assert.equal(f.$('coach-copy').disabled,false);
});
test('dummy text answer is editable and does not change workflows',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','A sword');
  f.responses.push(f.answer({status:'final',final_prompt:'A sword.'}));await f.submit();
  assert.deepEqual(JSON.parse(posts(f)[0].body),{idea:'A sword',model:'qwen3-8b',history:[]});
  edit(f,'coach-final-prompt','A blue sword.');await f.$('coach-copy').onclick();
  assert.deepEqual(f.clipboard,['A blue sword.']);assert.equal(f.$('workflow-select').value,'baseline');
  assert.equal(posts(f).length,1);assert.equal(f.$('coach-idea').readOnly,false);
});
test('failed request preserves idea and manual prompt without retry',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Idea');edit(f,'coach-final-prompt','Old prompt');
  f.responses.push(f.answer({error:'LLM request failed.'},false));await f.submit();
  assert.equal(f.$('coach-idea').value,'Idea');assert.equal(f.$('coach-final-prompt').value,'Old prompt');
  assert.equal(f.$('coach-error').hidden,false);assert.equal(f.$('coach-copy').disabled,false);
  assert.equal(posts(f).length,1);assert.equal(f.$('coach-submit').disabled,false);
});
test('malformed or oversized response leaves previous prompt intact',async()=>{
  for(const response of [{status:'final',final_prompt:''},{status:'advice',final_prompt:'x'},{status:'final',final_prompt:'x'.repeat(64001)}]){
    const f=await setup('READY');edit(f,'coach-idea','Idea');edit(f,'coach-final-prompt','Old');
    f.responses.push(f.answer(response));await f.submit();assert.equal(f.$('coach-final-prompt').value,'Old');
    assert.equal(f.$('coach-error').hidden,false);
  }
});
test('long or blank input never sends a text request',async()=>{
  const f=await setup('READY');for(const idea of [' ','x'.repeat(4001)]){edit(f,'coach-idea',idea);await f.submit()}
  assert.equal(posts(f).length,0);
});
test('manual edits made during a request are never overwritten',async()=>{
  for(const field of ['coach-idea','coach-final-prompt']){
    const f=await setup('READY');edit(f,'coach-idea','Idea');edit(f,'coach-final-prompt','Old');
    let release;f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();
    edit(f,field,'New manual text');release(f.answer({status:'final',final_prompt:'Generated'}));await pending;
    assert.equal(f.$(field).value,'New manual text');assert.notEqual(f.$('coach-final-prompt').value,'Generated');
  }
});
test('reset invalidates pending answer and leaves workflow intact',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Idea');let release;
  f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();
  f.$('coach-reset').onclick();release(f.answer({status:'final',final_prompt:'Stale'}));await pending;
  assert.equal(f.$('coach-final-prompt').value,'');assert.equal(f.$('coach-idea').value,'');
  assert.equal(f.$('workflow-select').value,'baseline');assert.equal(f.$('coach-copy').disabled,true);
});
test('duplicate submit while busy sends only one request',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Idea');let release;
  f.responses.push(new Promise(resolve=>{release=resolve}));const pending=f.submit();await f.submit();
  await f.refreshStatus();assert.equal(f.$('coach-submit').disabled,true);assert.equal(posts(f).length,1);
  release(f.answer({status:'final',final_prompt:'Text'}));await pending;
});
test('clipboard failure selects manual text without changing it',async()=>{
  const f=await setup();edit(f,'coach-final-prompt','Manual');f.clipboardError();await f.$('coach-copy').onclick();
  assert.equal(f.$('coach-final-prompt').selected,true);assert.equal(f.$('coach-final-prompt').value,'Manual');
  assert.match(f.$('notice').textContent,/Ctrl\+C/);
});
test('response HTML remains text and historical advisors are absent',async()=>{
  const f=await setup('READY');edit(f,'coach-idea','Idea');const text='<script>alert(1)</script>';
  f.responses.push(f.answer({status:'final',final_prompt:text}));await f.submit();
  assert.equal(f.$('coach-final-prompt').value,text);assert.equal(f.$('coach-final-prompt').children.length,0);
  assert.doesNotMatch(script,/coach_looks|thermal_abort|model_loaded|pendingLook|coach-camera-help/);
  assert.doesNotMatch(html,/id="coach-look-help"|id="coach-camera-help"/);
});

test('service card shows shared output and running mismatch without implicit actions',async()=>{
  const f=await setup();const service=f.services[0];
  Object.assign(service,{state:'ONLINE',output:'D:\\AI\\outputs',runtime_output:'D:\\AI\\old',output_matches:false,detail:'Output folder differs: D:\\AI\\old. Restart it.'});
  await f.refreshServices();
  const card=f.$('service-grid').children[0];
  assert.ok(card.children.some(n=>n.textContent==='Output folder: D:\\AI\\outputs'));
  assert.ok(card.children.some(n=>n.className==='inline-error'&&n.textContent.includes('differs')));
  assert.equal(posts(f).length,0);
});

test('obsolete operation-mode switches are absent and local status is read-only',async()=>{
  const f=await setup();f.timers.forEach(fn=>fn());await new Promise(setImmediate);
  assert.equal(f.$('mode-pill').textContent,'LOCAL · MANUAL');assert.equal(posts(f).length,0);
  assert.doesNotMatch(script,/switchMode|\/api\/operation-mode','POST|mode-strict|mode-maintenance/);
  assert.doesNotMatch(html,/id="mode-strict"|id="mode-maintenance"/);
});

test('workflow selection and catalog refresh never start services or submit a prompt',async()=>{
  const f=await setup();f.$('workflow-select').onchange();await f.refreshWorkflows();
  assert.equal(posts(f).length,0);assert.equal(f.tabs.length,0);
  assert.equal(f.$('open-workflow').disabled,false);
  assert.equal(f.$('workflow-summary').textContent,'baseline.json');
});
test('API and invalid entries remain visible and cannot open',async()=>{
  const f=await setup();
  for(const format of ['API','INVALID']){
    f.entries[0].format=format;f.entries[0].can_open=false;f.entries[0].status=format;
    await f.refreshWorkflows();assert.equal(f.$('open-workflow').disabled,true);
    await f.$('open-workflow').onclick();
  }
  assert.equal(posts(f).length,0);assert.equal(f.tabs.length,0);
  assert.equal(f.$('workflow-list').children.length,1);
});
test('missing models and saver warnings leave GUI document editable',async()=>{
  const f=await setup();f.entries[0].missing_models=['loras: missing.safetensors'];
  f.entries[0].model_check_partial=true;f.entries[0].output_notes=['WAS own absolute destination'];
  await f.refreshWorkflows();assert.equal(f.$('open-workflow').disabled,false);
  const notes=f.$('workflow-review').children.map(n=>n.textContent).join(' ');
  assert.match(notes,/missing.safetensors/);assert.match(notes,/partial/);assert.match(notes,/absolute/);
  assert.equal(posts(f).length,0);
});
test('refresh removes stale selection and clears details when catalog is empty',async()=>{
  const f=await setup();f.entries.splice(0);await f.refreshWorkflows();
  assert.equal(f.$('workflow-select').value,'');assert.equal(f.$('open-workflow').disabled,true);
  assert.equal(f.$('workflow-description').textContent,'');assert.equal(f.$('workflow-review').children.length,0);
  await f.$('open-workflow').onclick();assert.equal(posts(f).length,0);
});
test('explicit open captures selected version through confirmation and sends only open request',async()=>{
  const f=await setup();f.responses.push(f.answer({name:'Baseline',url:'http://127.0.0.1:8188/?template=fixture'}));
  const pending=f.$('open-workflow').onclick();
  f.$('workflow-select').value='another';await f.$('open-workflow').onclick();
  f.$('confirm-ok').onclick();await pending;
  assert.deepEqual(posts(f).map(r=>r.url),['/api/workflows/baseline/open']);
  assert.deepEqual(JSON.parse(posts(f)[0].body),{source_hash:'a'.repeat(64)});
  assert.equal(f.tabs.length,1);assert.match(f.tabs[0].url,/template=fixture/);
});
test('cancel opening sends no mutation and releases opening guard',async()=>{
  const f=await setup();const pending=f.$('open-workflow').onclick();f.$('cancel').onclick();await pending;
  assert.equal(posts(f).length,0);assert.equal(f.tabs.length,0);assert.equal(f.$('open-workflow').disabled,false);
});
test('stale source or template failure closes blank tab and preserves manual prompt',async()=>{
  const f=await setup();edit(f,'coach-final-prompt','keep my prompt');f.services[0].state='ONLINE';await f.refreshServices();
  f.responses.push(f.answer({error:'Source changed. Refresh the catalog.'},false));await f.$('open-workflow').onclick();
  assert.equal(f.tabs[0].closed,true);assert.equal(f.$('coach-final-prompt').value,'keep my prompt');
  assert.match(f.$('notice').textContent,/Source changed/);assert.equal(posts(f).length,1);
});
