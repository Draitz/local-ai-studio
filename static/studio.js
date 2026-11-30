const token = document.querySelector('meta[name="studio-token"]').content;
const $ = id => document.getElementById(id);
let workflows = [], latestServices = [], refreshing = false, opening = false;
let modeRefreshing = false;
const el = (tag, text, cls) => { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; };
function notice(text, error=false) { $('notice').textContent=text; $('notice').className=error?'error':''; $('notice').hidden=false; }
async function api(path, method='GET', data) {
  const headers=method==='POST'?{'X-Studio-Token':token}:{};
  if(data!==undefined)headers['Content-Type']='application/json';
  const r=await fetch(path,{method,headers,body:data===undefined?undefined:JSON.stringify(data)});
  const d=await r.json(); if(!r.ok)throw Error(d.error||`HTTP ${r.status}`); return d;
}
function renderMode(d) {
  $('mode-pill').className='local-pill';$('mode-pill').textContent='LOCAL · MANUAL';
  $('mode-label').textContent='Local mode';$('mode-detail').textContent=d.detail||'Start and stop services individually.';
  $('mode-checks').replaceChildren(...d.checks.map(c=>el('li',(c.ok?'OK · ':'CHECK · ')+c.detail)));
}
async function refreshMode() {
  if(modeRefreshing)return;modeRefreshing=true;
  try{renderMode(await api('/api/operation-mode'))}
  catch(e){$('mode-label').textContent='Local status not available';$('mode-detail').textContent=e.message}
  finally{modeRefreshing=false}
}
function confirmAction(title, text) {
  $('confirm-title').textContent=title; $('confirm-text').textContent=text; $('confirm').showModal();
  return new Promise(resolve=>{const finish=answer=>{$('confirm').close();resolve(answer)};
    $('confirm-ok').onclick=()=>finish(true); $('cancel').onclick=()=>finish(false); $('confirm').oncancel=()=>resolve(false);});
}
function renderServices(items) {
  latestServices=items; $('service-grid').replaceChildren();
  const descriptions={comfyui:'Image workflows',ollama:'Local text models · loads only when you send',open_webui:'Local chats',triposg:'3D workflows'};
  for(const s of items) {
    const card=el('article',undefined,'service-card'), top=el('div',undefined,'service-top');
    top.append(el('h3',s.name),el('span',s.state,'badge '+s.state));
    card.append(top,el('p',descriptions[s.id]||s.description));
    const actions=el('div',undefined,'service-actions');
    const action=['ONLINE','STARTING'].includes(s.state)?'stop':'start';
    const b=el('button',action==='start'?'Start':'Stop');
    b.setAttribute('aria-label',s.name+' '+(action==='start'?'Start':'Stop'));
    b.onclick=async()=>{
      if(!await confirmAction(s.name+(action==='start'?': start?':': stop?'),action==='start'
        ?'The local server will start. Loading its extensions can use CPU and RAM. No job is run.'
        :'The known local service will be stopped. ComfyUI is not stopped while its queue is busy. Save unsaved work first.'))return;
      b.disabled=true;
      try{await api('/api/services/'+s.id+'/'+action,'POST');notice(s.name+': '+(action==='start'?'start requested.':'stop requested.'));await refresh()}
      catch(e){notice(e.message,true);b.disabled=false}
    };
    actions.append(b);
    if(s.url){const a=el('a','↗');a.href=s.url;a.target='_blank';a.rel='noopener';a.setAttribute('aria-label','Open '+s.name);actions.append(a)}
    const details=el('details');details.append(el('summary','Details'),el('div',s.detail+' · Port '+s.port,'service-detail'));
    if(s.output){
      card.append(el('p','Output folder: '+s.output,'service-detail'));
      if(s.state==='ONLINE'&&s.output_matches!==true)card.append(el('p',s.detail,'inline-error'));
    }
    card.append(actions,details);$('service-grid').append(card);
  }
  $('summary').textContent=items.filter(s=>s.state==='ONLINE').length+' of '+items.length+' online';
}
async function refresh() {
  if(refreshing)return;refreshing=true;
  try{const d=await api('/api/status');renderServices(d.services);$('checked').textContent='STATUS · checked at '+new Date().toLocaleTimeString();}
  catch(e){$('checked').textContent='Dashboard not reachable';notice(e.message,true)}finally{refreshing=false}
}
function selectWorkflow() {
  const w=workflows.find(w=>w.id===$('workflow-select').value);
  $('open-workflow').disabled=opening||!w?.can_open;
  $('workflow-description').textContent=w?.description||'';
  $('workflow-category').textContent=w?`${w.category} · ${w.format}${w.version?' · v'+w.version:''}`:'';
  $('workflow-ready').replaceChildren(...(w?[el('span',w.status,'badge '+w.status.replaceAll(' ','-'))]:[]));
  const notes=w?[...(w.tags||[]),...(w.technical_notes||[]),
    ...(w.missing_models||[]).map(m=>'Model file not found: '+m),
    ...(w.model_check_partial?['Model check partial: check linked inputs and other loaders in ComfyUI.']:[]),
    ...(w.output_notes||[])]:[];
  $('workflow-review').replaceChildren(...notes.map(t=>el('span',t,'badge')));
  $('workflow-summary').textContent=w?w.source_file:'No workflow file selected.';
}
function workflowBadges(w) {
  return [w.format,w.status,...(w.tags||[])].map(s=>el('span',s,'badge '+s.replaceAll(' ','-')));
}
async function loadWorkflows() {
  const previous=$('workflow-select').value;
  workflows=(await api('/api/workflows')).workflows;
  $('workflow-select').replaceChildren();$('workflow-list').replaceChildren();
  for(const category of new Set(workflows.map(w=>w.category))){
    const group=el('optgroup');group.label=category;$('workflow-select').append(group);
    const section=el('section',undefined,'workflow-group');section.append(el('h3',category));
    for(const w of workflows.filter(w=>w.category===category)){
      const option=el('option',`${w.name} · ${w.source_file} · ${w.format}`);option.value=w.id;group.append(option);
      const item=el('div',undefined,'workflow-item'),copy=el('div',undefined,'workflow-copy');
      copy.append(el('h4',w.name),el('p',w.source_file));
      const badges=el('div',undefined,'workflow-badges');badges.append(...workflowBadges(w));
      item.append(el('span','◒','workflow-art'),copy,badges);section.append(item);
    }
    $('workflow-list').append(section);
  }
  $('workflow-select').value=workflows.some(w=>w.id===previous)?previous:(workflows[0]?.id||'');
  selectWorkflow();
}
$('workflow-select').onchange=selectWorkflow;
$('open-workflow').onclick=async()=>{
  if(opening)return;
  const selected=workflows.find(w=>w.id===$('workflow-select').value);
  if(!selected?.can_open)return;
  opening=true;selectWorkflow();
  let tab;
  try{
    const service=latestServices.find(s=>s.id==='comfyui');
    if(service?.state!=='ONLINE'&&!await confirmAction('Start ComfyUI?', 'The server loads its extensions, then your workflow opens. You start the render yourself in ComfyUI.'))return;
    tab=window.open('about:blank','_blank');
    if(!tab)throw Error('Please allow new tabs for this local dashboard and click again.');
    tab.opener=null;tab.document.title='Preparing ComfyUI';tab.document.body.textContent='Opening your selected workflow.';
    notice('Preparing ComfyUI …');
    const d=await api(`/api/workflows/${selected.id}/open`,'POST',{source_hash:selected.source_hash});
    tab.location.replace(d.url);notice(`${d.name} is open in a new tab. Start the run there yourself.`);
  }catch(e){tab?.close();notice(e.message,true)}finally{opening=false;selectWorkflow();refresh()}
};
document.querySelectorAll('[data-folder]').forEach(b=>b.onclick=async()=>{try{await api(`/api/folders/${b.dataset.folder}/open`,'POST');notice('Folder opened in Explorer.')}catch(e){notice(e.message,true)}});
$('refresh').onclick=async()=>{await refresh();try{await loadWorkflows();await loadCoachStatus()}catch(e){notice(e.message,true)}};
$('stop-all').onclick=async()=>{if(!await confirmAction('Stop services?', 'Stops only the known local services. Busy ComfyUI queues are protected. The dashboard stays open.'))return;
  try{const d=await api('/api/services/stop-all','POST');const errors=d.services.filter(s=>s.state==='ERROR');notice(errors.length?errors.map(s=>s.id+': '+s.detail).join(' · '):'Stop actions finished.',!!errors.length);refresh()}catch(e){notice(e.message,true)}};
$('stop-dashboard').onclick=async()=>{if(!await confirmAction('Close dashboard?', 'Only the dashboard is stopped. Other services keep running. You can open it again any time with scripts/Start-Studio.ps1.'))return;
  try{await api('/api/dashboard/stop','POST');clearInterval(poll);notice('Dashboard stopped. You can close this tab.')}catch(e){notice(e.message,true)}};
$('shutdown-studio').onclick=async()=>{
  if(!await confirmAction('Stop everything?', 'Stops the known AI services and then the studio. Running ComfyUI jobs are not cancelled. If a service cannot be stopped, the studio stays open.'))return;
  const button=$('shutdown-studio');button.disabled=true;
  try{
    await api('/api/studio/stop','POST');clearInterval(poll);
    document.querySelectorAll('button').forEach(b=>b.disabled=true);
    notice('AI services and studio stopped. You can close this browser tab now.');
  }catch(e){notice(e.message,true);button.disabled=false;refresh()}
};
refresh();refreshMode();loadWorkflows().catch(e=>notice(e.message,true));const poll=setInterval(()=>{refresh();refreshMode()},6000);

const coach={busy:false,available:false,epoch:0,models:[],history:[],selectedModel:'',storageBlocked:false};
const CHAT_STORAGE_KEY='local-ai-studio.chat.v1';
function coachError(message){$('coach-error').textContent=message;$('coach-error').hidden=!message}
function storageWarning(message){$('coach-storage-warning').textContent=message;$('coach-storage-warning').hidden=!message}
function renderConversation(){
  $('coach-messages').replaceChildren(...coach.history.map(m=>{
    const row=el('article',undefined,'chat-message '+m.role);
    row.append(el('strong',m.role==='user'?'You':m.label),el('p',m.content));return row;
  }));
  $('coach-conversation').hidden=coach.history.length===0;
  $('coach-messages').scrollTop=$('coach-messages').scrollHeight;
}
function saveConversation(){
  if(coach.storageBlocked)return;
  try{
    localStorage.setItem(CHAT_STORAGE_KEY,JSON.stringify({version:1,messages:coach.history,
      idea:$('coach-idea').value,prompt:$('coach-final-prompt').value,thinking:$('coach-thinking-text').textContent,
      model:$('coach-model-select').value||coach.selectedModel,finalState:$('coach-final-state').textContent}));
    storageWarning('');
  }catch(e){storageWarning('The browser could not save the conversation. It stays in this tab; reloading may lose unsaved changes.')}
}
function restoreConversation(){
  let saved;
  try{saved=localStorage.getItem(CHAT_STORAGE_KEY)}
  catch(e){storageWarning('Browser storage not available. The conversation is kept while this tab is open.');return}
  if(saved===null)return;
  try{
    const d=JSON.parse(saved);
    if(!d||d.version!==1||!Array.isArray(d.messages)||d.messages.length%2||
      !['idea','prompt','thinking','model','finalState'].every(k=>typeof d[k]==='string')||
      !d.messages.every((m,i)=>m&&m.role===(i%2?'assistant':'user')&&typeof m.content==='string'&&m.content.trim()&&
        m.content.length<=(i%2?64000:4000)&&(i%2?typeof m.label==='string':true)))throw Error('Invalid saved chat');
    coach.history=d.messages;coach.selectedModel=d.model;
    $('coach-idea').value=d.idea;$('coach-count').textContent=d.idea.length+' / 4000';
    $('coach-final-prompt').value=d.prompt;$('coach-final-state').textContent=d.finalState;
    $('coach-thinking-text').textContent=d.thinking;$('coach-thinking').hidden=!d.thinking;
    renderConversation();
  }catch(e){
    coach.storageBlocked=true;
    storageWarning('The saved chat is not readable and was not overwritten. “Start over” resets it.');
  }
}
function coachControls(){
  $('coach-form').setAttribute('aria-busy',String(coach.busy));
  $('coach-submit').disabled=coach.busy||!coach.available||coach.storageBlocked||!$('coach-model-select').value;
  $('coach-model-select').disabled=coach.busy||!coach.available;
  $('coach-submit').textContent=coach.busy?'Generating response …':'Send to model →';
  $('coach-copy').disabled=!$('coach-final-prompt').value.trim();
}
async function loadCoachStatus(){
  try{
    const d=await api('/api/prompt-coach/status');coach.available=d.state==='READY'&&d.available===true;
    const previous=$('coach-model-select').value||coach.selectedModel;
    const models=Array.isArray(d.models)?d.models:[];
    coach.models=models;
    $('coach-model-select').replaceChildren(...models.map(m=>{const o=el('option',m.label);o.value=m.id;return o}));
    $('coach-model-select').value=models.some(m=>m.id===previous)?previous:(models[0]?.id||'');
    if(models.length){coach.selectedModel=$('coach-model-select').value;saveConversation()}
    coach.available=coach.available&&models.length>0;
    const labels={DISABLED:'LLM DISABLED',NOT_CONFIGURED:'LLM NOT CONFIGURED',ERROR:'LLM CONFIG ERROR',READY:'LLM READY'};
    $('coach-status').textContent=labels[d.state]||'LLM STATUS UNKNOWN';
    $('coach-status').className='badge '+(coach.available?'READY':d.state==='DISABLED'?'DISABLED':'REVIEW');
    $('coach-model').textContent=d.message;
  }catch(e){coach.available=false;$('coach-status').textContent='LLM STATUS UNREACHABLE';$('coach-status').className='badge REVIEW';$('coach-model').textContent=e.message}
  coachControls();
}
$('coach-idea').addEventListener('input',()=>{
  $('coach-count').textContent=$('coach-idea').value.length+' / 4000';coachError('');
  saveConversation();
});
$('coach-model-select').onchange=()=>{coach.epoch++;coach.selectedModel=$('coach-model-select').value;coachError('');coachControls();saveConversation()};
$('coach-final-prompt').addEventListener('input',()=>{
  $('coach-final-state').textContent='Your editable prompt · review it and paste it into ComfyUI yourself.';
  coachControls();
  saveConversation();
});
$('coach-reset').onclick=()=>{
  coach.history=[];coach.storageBlocked=false;renderConversation();
  coach.epoch++;$('coach-idea').value='';$('coach-final-prompt').value='';$('coach-count').textContent='0 / 4000';
  $('coach-thinking').hidden=true;$('coach-thinking-text').textContent='';
  $('coach-final-state').textContent='Your editable prompt · review it and paste it into ComfyUI yourself.';
  coachError('');coachControls();saveConversation();$('coach-idea').focus();
};
$('coach-form').onsubmit=async(event)=>{
  event.preventDefault();if(coach.busy||!coach.available||coach.storageBlocked)return;
  const idea=$('coach-idea').value, model=$('coach-model-select').value;
  const modelLabel=coach.models.find(m=>m.id===model)?.label||model;
  if(!model)return;
  if(!idea.trim()||idea.length>4000){coachError('Please enter an idea between 1 and 4000 characters.');return}
  const epoch=coach.epoch, previousPrompt=$('coach-final-prompt').value;
  coachError('');coach.busy=true;coachControls();
  try{
    const history=coach.history.map(m=>({role:m.role,content:m.content}));
    const d=await api('/api/prompt-coach','POST',{idea,model,history});if(epoch!==coach.epoch)return;
    if(d.status!=='final'||typeof d.final_prompt!=='string'||!d.final_prompt.trim()||d.final_prompt.length>64000||
      (d.thinking!==undefined&&(typeof d.thinking!=='string'||d.thinking.length>64000)))throw Error('The response contains no valid text. Your input is kept.');
    coach.history.push({role:'user',content:idea},{role:'assistant',content:d.final_prompt,label:modelLabel});
    renderConversation();
    if($('coach-final-prompt').value===previousPrompt&&$('coach-idea').value===idea){
      $('coach-final-prompt').value=d.final_prompt;
      $('coach-thinking-text').textContent=d.thinking||'';$('coach-thinking').hidden=!d.thinking;
      $('coach-final-state').textContent='Response from '+modelLabel+' · you can edit and copy it.';
    }else{notice('The response is in the conversation. Text you edited in the meantime is kept.')}
    if($('coach-idea').value===idea){$('coach-idea').value='';$('coach-count').textContent='0 / 4000'}
    saveConversation();
  }catch(e){if(epoch===coach.epoch)coachError(e.message)}
  finally{coach.busy=false;coachControls()}
};
$('coach-copy').onclick=async()=>{
  const text=$('coach-final-prompt').value;if(!text.trim())return;
  try{await navigator.clipboard.writeText(text);notice('Prompt copied. Paste it into ComfyUI yourself.')}
  catch(e){$('coach-final-prompt').focus();$('coach-final-prompt').select();notice('Please copy the selected prompt with Ctrl+C.')}
};
restoreConversation();coachControls();loadCoachStatus();
