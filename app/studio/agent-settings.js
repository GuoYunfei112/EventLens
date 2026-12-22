'use strict';
const modelSettings = (()=>{
  const hosted=!['localhost','127.0.0.1'].includes(location.hostname);
  const vault=new Map();
  function visitor(id){
    const row=profile(id);
    return {engine:row.engine,model:row.model,base_url:row.base_url,key:vault.get(id)};
  }
  const endpoint = '/api/agent/models', preferenceKey = 'eventlens.fusion.model.v1';
  const browserVaultKey = 'eventlens.fusion.browser.v1';
  const roles = {radar:'异动筛查', baseline:'市场基线', did:'双重差分', rdit:'时间断点', placebo:'安慰剂检验', forecast:'走势预测'};
  const ranges = {
    rounds:['研究轮数',2,8], calls:['工具调用次数',1,20], seconds:['研究预算（秒）',90,265],
    timeout:['模型超时（秒）',10,100], tokens:['单次输出 Token',256,1750]
  };
  const initialLimits = () => Object.fromEntries(Object.entries(ranges).map(([k,v])=>[k,v[2]]));
  const initial = () => ({lead:'rules', mode:'team', scope:'page', members:{}, limits:initialLimits(),
                         provider:'auto', online:false, paused:false, selected:false});
  let settings = initial(), catalog = {profiles:[], providers:[], qoder:{}}, notify, dispose;
  const profile = id => catalog.profiles.find(v=>v.id===id);
  const vendor = id => catalog.providers.find(v=>v.id===id);
  function browserLoad(){
    if(!hosted)return {profiles:[],keys:{}};
    try {
      const saved=JSON.parse(localStorage.getItem(browserVaultKey)||'null');
      if(!saved || typeof saved!=='object')return {profiles:[],keys:{}};
      return {
        profiles:Array.isArray(saved.profiles)?saved.profiles:[],
        keys:saved.keys && typeof saved.keys==='object'?saved.keys:{}
      };
    } catch { return {profiles:[],keys:{}}; }
  }
  function browserWrite(data){
    if(!hosted)return;
    try { localStorage.setItem(browserVaultKey,JSON.stringify(data)); } catch {}
  }
  function browserKeep(saved,key){
    if(!hosted)return;
    const data=browserLoad();
    data.profiles=data.profiles.filter(row=>row.id!==saved.id);
    delete data.keys[saved.id];
    if(saved.auth==='browser' && key){
      data.profiles.push(saved);
      data.keys[saved.id]=key;
    }
    browserWrite(data);
  }
  function browserForget(id){
    if(!hosted)return;
    const data=browserLoad();
    data.profiles=data.profiles.filter(row=>row.id!==id);
    delete data.keys[id];
    browserWrite(data);
  }
  function browserClear(){
    if(!hosted)return;
    try { localStorage.removeItem(browserVaultKey); } catch {}
  }
  function browserHydrate(){
    if(!hosted)return;
    const data=browserLoad(), kept=[];
    for(const row of data.profiles){
      const key=data.keys[row.id], spec=row && vendor(row.engine);
      if(!key || !spec || row.base_url!==spec.base_url || !row.model)continue;
      const saved={id:row.id,name:row.name||row.model,engine:row.engine,model:row.model,
        base_url:row.base_url,configured:true,auth:'browser'};
      if(!catalog.profiles.some(v=>v.id===saved.id))catalog.profiles.push(saved);
      vault.set(saved.id,key);
      kept.push(saved);
    }
    browserWrite({profiles:kept,keys:Object.fromEntries(kept.map(row=>[row.id,data.keys[row.id]]))});
  }
  const classic = () => !hosted && config?.providers?.find(v=>v.id==='custom' && v.has_key);
  const available = id => id==='rules' || (id==='qoder'?catalog.qoder.configured:
                           id==='legacy'?!!classic():!!profile(id)?.configured);
  const labelFor = id => id==='qoder'?'Qoder CLI':id==='legacy'?'本机兼容接口':profile(id)?.name || '离线规则';
  const option = (id,name,disabled=false) => `<option value="${esc(id)}" ${disabled?'disabled':''}>${esc(name)}</option>`;
  const list = () => catalog.profiles.map(m=>option(m.id,m.name+(m.configured?'':' · 待补密钥'))).join('');

  async function api(path='', body, signal, method=body?'POST':'GET') {
    if(hosted){
      if(method==='DELETE'){const id=path.slice(1);vault.delete(id);browserForget(id);return {}}
      if(!body&&catalog.providers.length)return catalog;
      if(body){
        const old=profile(body.id), key=body.key||vault.get(body.id);
        if(!key||!body.model||body.base_url!==vendor(body.engine)?.base_url||(!body.key&&old?.engine!==body.engine))throw Error('请填写密钥、模型名并使用服务商默认地址。');
        if(path==='/test'){
          const res=await fetch('/api/chat',{method:'POST',signal,redirect:'error',headers:{'Content-Type':'application/json'},body:JSON.stringify({test:true,models:{lead:{...body,key}}})});
          const result=await res.json();if(!res.ok)throw Error(result.error||'模型连接失败');return result;
        }
        const id=body.id||crypto.randomUUID();
        const saved={id,name:body.name||body.model,engine:body.engine,model:body.model,base_url:body.base_url,configured:true,auth:body.auth==='browser'?'browser':'session'};
        vault.set(id,key);
        browserKeep(saved,key);
        return {profile:saved};
      }
    }
    let response, reply;
    try {
      response = await fetch(path==='legacy'?'/api/model-test':endpoint+path, {
        method, signal, cache:'no-store', redirect:'error',
        headers:body?{'Content-Type':'application/json'}:{},
        body:body?JSON.stringify(body):undefined
      });
      reply = await response.json();
    } catch {
      throw Error(signal?.aborted?'连接测试超时，请检查服务商网络或稍后重试。':'连接不到网站服务，请检查 EventLens 是否仍在运行。');
    }
    if (!response.ok) throw Error(reply.error || reply.message || '请求未完成，请检查模型设置。');
    return reply;
  }
  async function refresh() {
    catalog = await api();
    if(hosted)browserHydrate();
  }
  function remember(){
    try {
      if(settings.scope==='keep' && !settings.paused) {
        const {lead,mode,members,limits} = settings;
        localStorage.setItem(preferenceKey,JSON.stringify({lead,mode,members,limits}));
      } else localStorage.removeItem(preferenceKey);
      return true;
    } catch { return false; }
  }
  // Refreshing never opts a visitor into network data or a paid provider.
  const ready = refresh().then(()=>{
    let old;
    try { old=JSON.parse(localStorage.getItem(preferenceKey)); } catch { return; }
    if (!old || !['team','research'].includes(old.mode)) return;
    if (!available(old.lead)) {
      // An expired session must not silently send the next question to a different provider.
      settings.selected=true;
      return;
    }
    if (old.lead==='legacy' && old.mode!=='team') return;
    const limits = initialLimits(), members={};
    for(const [k,[,lo,hi]] of Object.entries(ranges)){
      const n=old.limits?.[k];
      if(Number.isInteger(n)&&n>=lo&&n<=hi)limits[k]=n;
    }
    for(const k of Object.keys(roles)){
      const ref=old.members?.[k];
      if(ref==='lead' || available(ref))members[k]=ref;
    }
    settings = {...settings, selected:true, lead:old.lead, mode:old.mode, scope:'keep', members, limits};
    window.dispatchEvent(new Event('eventlens-model-ready'));
  }).catch(()=>{ /* A failed read must not block the original local workbench. */ });

  function modelId(){
    return !settings.paused && available(settings.lead) ? settings.lead : 'rules';
  }
  const leadName = () => modelId()==='rules'?'':labelFor(modelId());
  function assignment(id){
    if(!id || id==='rules' || !available(id)) return null;
    if(id==='legacy')return {provider:'custom',model:classic().models[0]};
    if(id==='qoder')return {provider:'qoder'};
    return hosted?visitor(id):{profile_id:id};
  }
  function active(chatOnly=false){
    const result = {};
    if (settings.paused) return result;
    const lead = assignment(settings.lead);
    if(lead) result.lead=lead;
    if(!chatOnly && settings.mode==='team') {
      for(const id of Object.keys(roles)){
        const ref=settings.members[id];
        const selected=ref==='lead'?lead:assignment(ref);
        if(selected)result[id]={...selected};
      }
    }
    return result;
  }
  const count = () => Object.keys(active()).length;
  const label = () => !count()?'API 设置':settings.mode==='research'?
    (modelId()==='qoder'?'Qoder CLI':'主模型 · API'):`API · ${count()} 位${settings.scope==='once'?'单轮':'连续'}`;
  function pause(){
    settings.paused=true;
    remember();
    notify?.();
  }
  function take(chatOnly=false){
    const models=active(chatOnly);
    if(settings.scope==='once' && Object.keys(models).length)pause();
    return models;
  }
  function research(consume=false){
    const ref=!settings.selected && !settings.paused && catalog.qoder.configured?'qoder':modelId();
    const stored=profile(ref);
    const engine=stored?.engine || (ref==='qoder'?'qoder':'rules');
    const payload={engine, online:settings.online, provider:settings.online?settings.provider:'auto', limits:{...settings.limits}};
    if(stored){if(hosted)Object.assign(payload,visitor(stored.id));else payload.profile_id=stored.id;}
    const result={payload, preferred:settings.mode==='research', label:labelFor(ref)};
    if(consume && engine!=='rules' && settings.scope==='once')pause();
    return result;
  }
  function sync(onChange, talk=false){
    const net=$('netSource');
    if(net)eventDesk.label(net);
    onChange?.(talk);
    window.dispatchEvent(new Event('eventlens-model-ready'));
  }
  function open(onChange, initialKey='lead'){
    dispose?.();
    if(initialKey!=='data')notify=onChange;
    const dialog=$('panel');
    panel('API 设置', '<section id="agentSettings" class="api-unified"><div class="fine" role="status">正在读取模型设置…</div></section>');
    const root=$('agentSettings');
    const observer = new MutationObserver(()=>{ if(!root.isConnected || !dialog.open) close(); });
    let testing;
    function close(){
      observer.disconnect();
      testing?.abort();
      const secret=root.querySelector('#apiKey');
      if(secret)secret.value='';
      root.remove();
      if(dispose===close)dispose=null;
    }
    dispose=close;
    observer.observe(dialog,{attributes:true, attributeFilter:['open']});
    observer.observe($('inside'),{childList:true});
    ready.then(refresh).then(()=>{
      if(root.isConnected && dialog.open) render();
    }).catch(err=>{
      if(!root.isConnected)return;
      root.textContent=err.message;
    });
    function render(){
      const roleLink=Object.hasOwn(roles,initialKey);
      let tab=initialKey==='data'?'data':'model', busy=false, modelDirty=false, dataDirty=false;
      const proposed=!settings.selected && !roleLink && catalog.qoder.configured;
      const defaultId=proposed?'qoder':settings.lead;
      const draft=structuredClone(settings);
      let check=null;
      if(!settings.selected)draft.mode='research';
      if(proposed)draft.lead='qoder';
      if(roleLink)draft.mode='team';
      const sourceOptions= [['auto','自动 · 缓存优先'],['local','本地行情'],['tencent','腾讯行情'],['akshare','AKShare'],['baostock','BaoStock']];
      const numeric=Object.entries(ranges).map(([id,[title,lo,hi]])=>
        `<label class="field">${title}<input type="number" required id="api-${id}" min="${lo}" max="${hi}" step="1" value="${draft.limits[id]}"></label>`).join('');
      root.innerHTML=`
        <div class="line api-mode">
          <div class="seg" role="group" aria-label="设置分类">
            <button type="button" data-section="model">模型 API</button>
            <button type="button" data-section="data">金融数据 API</button>
          </div>
          <span id="apiStatus" role="status"></span>
        </div>
        <section id="apiModelsArea" class="api-editor">
          <div class="api-fields">
            <label class="field">默认模型<select id="apiChoice"></select></label>
            <label class="field">研究方式<select id="apiMethod">
              <option value="research">自主研究</option>
              <option value="team">原版分工</option>
            </select></label>
          </div>
          <div id="apiEditorFields" class="api-editor" hidden>
            <div class="api-fields">
              <label class="field">服务商<select id="apiProvider">${catalog.providers.map(p=>option(p.id,p.name)).join('')}</select></label>
              <label class="field">Model ID<input type="text" id="apiModel" list="apiModels" maxlength="160" autocomplete="off" spellcheck="false" placeholder="服务商的模型编号"></label>
              <datalist id="apiModels"></datalist>
            </div>
            <label class="field">Base URL<input type="text" id="apiBase" autocomplete="off" spellcheck="false" maxlength="384" placeholder="https://api.example.com/v1"></label>
            <div class="fine" id="apiBaseHint"></div>
            <div class="api-fields">
              <label class="field">API Key<input id="apiKey" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="1024"></label>
              <label class="field">密钥保存方式<select id="apiAuth">
                <option value="session">${hosted?"仅本页，刷新失效":"仅本次服务"}</option>
                ${hosted?'<option value="browser">保存在此浏览器（明文）</option>':''}
                ${!hosted&&catalog.encryption?option('local','Windows 用户加密'):''}
                <option value="environment">读取环境变量</option>
              </select></label>
            </div>
            <div class="fine" id="apiHint"></div>
            <label class="field">配置名称（可选）<input id="apiName" autocomplete="off" spellcheck="false" maxlength="72" placeholder="默认使用模型编号，同名时请区分"></label>
          </div>
          <div class="line api-actions">
            <button type="button" class="link" id="apiNew">添加模型</button>
            <button type="button" class="link" id="apiForget" hidden>删除配置</button>
            <button type="button" class="secondary" id="apiTest">测试连接（请求 1 次）</button>
          </div>
          <div id="apiFeedback" role="status"></div>
          <div class="api-note" id="apiInfo"></div>
          <div class="line api-scope">
            <label for="apiScope">启用时长</label>
            <select id="apiScope">
              <option value="once">仅下一轮</option><option value="page">本页连续启用</option>
              <option value="keep">记为此浏览器默认</option>
            </select>
          </div>
          <details id="apiAdvanced" ${roleLink?'open':''}>
            <summary>高级设置 · 研究预算与角色分工</summary>
            <section id="apiLimits">
              <div class="api-limit-grid">${numeric}</div>
              <div class="fine">均为上限。API 读取最多 40 秒，Qoder 每次最多 100 秒。工具执行中可能超出时间预算，简单任务会提前完成。</div>
            </section>
            <section id="apiRoles">
              <div class="line"><span class="fine">主 Agent 使用默认模型</span>
                <div class="row"><button type="button" class="link" id="apiShare">全部跟随主模型</button>
                <button type="button" class="link" id="apiLocal">成员全部本地</button></div></div>
              <div class="api-role-grid">${Object.entries(roles).map(([k,v])=>
                `<label class="field">${v}<select data-api-role="${k}"></select></label>`).join('')}</div>
              <div class="fine">在默认模型中添加备用配置后可分配给指定成员。成员按需调用，每位最多一次。手动组合工具不调用模型。</div>
            </section>
            <div class="line">
              <button type="button" id="apiPause" class="secondary">全部暂停</button>
              <button type="button" id="apiResume" class="secondary">恢复已选角色</button>
              <button type="button" id="apiClear" class="link">清空所有配置</button>
            </div>
          </details>
        </section>
        <section id="apiDataArea" class="api-editor" hidden>
          <label class="api-toggle"><input type="checkbox" id="toggleSources">联网检索公开资料和行情</label>
          <div class="fine">只在当前页面有效，刷新即关闭。模型调用单独设置。开启后会向公开服务提交关键词、证券代码和日期。</div>
          <label class="field">自主研究的行情来源<select id="apiDataSource">${sourceOptions.map(([k,v])=>option(k,v)).join('')}</select></label>
          <div class="api-note" id="providerNote"></div>
          <div class="fine">可查政府和统计部门公告、财经媒体及美联储声明。网页摘要只作线索，事件时间须另核原文。内置行情源不要求模型密钥。</div>
        </section>
        <div id="apiError" role="alert"></div>
        <div class="line api-foot">
          <button type="button" id="apiSpare" class="link" hidden>仅保存为备用</button>
          <div class="row">
            <button type="button" id="saveTalk" class="secondary">保存并自由对话</button>
            <button type="button" id="apiSave" class="primary">保存设置</button>
          </div>
        </div>`;
      const choice=$('apiChoice'), method=$('apiMethod'), provider=$('apiProvider'), model=$('apiModel');
      const auth=$('apiAuth'), secret=$('apiKey'), base=$('apiBase'), alias=$('apiName');
      const message=$('apiFeedback'), status=$('apiStatus'), issue=$('apiError');
      const dataSource=$('apiDataSource'), online=$('toggleSources'), scope=$('apiScope');
      const editor=$('apiEditorFields'), memberList=[...root.querySelectorAll('[data-api-role]')];
      const legacyOption=classic()?option('legacy','原版自定义 · 环境变量'):'';
      const qoderLabel=catalog.qoder.configured?'Qoder CLI':hosted?'当前服务器未启用 Qoder CLI':'Qoder CLI · 未检测到';
      const qoderOption=option('qoder',qoderLabel,!catalog.qoder.configured);
      const apiType=()=>profile(choice.value) || choice.value==='new';
      const matching=()=> {
        const old=profile(choice.value);
        return old && old.engine===provider.value && old.base_url===base.value.trim().replace(/\/+$/,'') ? old : null;
      };
      function fillChoices(ref) {
        const shared=option('rules','本地规则')+qoderOption+legacyOption+list();
        choice.innerHTML=shared+option('new','＋ 添加 API 模型');
        choice.value=ref;
        if(!choice.value)choice.value='rules';
        for (const el of memberList) {
          el.innerHTML=option('lead','跟随主模型')+shared;
          el.value=draft.members[el.dataset.apiRole] || 'rules';
          if(!el.value)el.value='rules';
        }
      }
      function configureFields(saved=null){
        const spec=vendor(provider.value);
        if(!spec)return;
        model.value=saved?.model ?? spec.model;
        alias.value=saved?.name ?? '';
        base.readOnly=hosted;base.value=saved?.base_url ?? spec.base_url;
        base.readOnly=!['qwen','custom'].includes(spec.id);
        $('apiBaseHint').textContent=spec.id==='custom'?'填写公网 HTTPS 接口根地址，不要在地址中放密钥。':
          spec.id==='qwen'?'使用阿里云百炼对应地域的兼容地址，地域须与密钥一致。':'预设仅用官方地址，其他地址请选择自定义兼容接口。';
        const models=config.providers.find(p=>p.id===spec.id)?.models || [];
        $('apiModels').innerHTML=[...new Set([spec.model,...models].filter(Boolean))].map(m=>option(m,m)).join('');
        auth.value=saved?.auth || (spec.configured?'environment':'session');
        if(!auth.value)auth.value='session';
        secret.value='';
      }
      function pick(){
        issue.textContent='';
        secret.value='';
        const selected=profile(choice.value);
        editor.hidden=!apiType();
        if(apiType()){
          provider.value=selected?.engine || 'deepseek';
          configureFields(selected);
        }
        method.disabled=choice.value==='legacy';
        if(method.disabled)method.value='team';
        check=selected?.verification || (choice.value==='qoder'?catalog.qoder.verification:null);
        update();
      }
      function authHelp(){
        const spec=vendor(provider.value), saved=matching();
        const envOK=spec.configured && spec.base_url===base.value.trim().replace(/\/+$/,'');
        auth.querySelector('[value="environment"]').disabled=!envOK;
        if(auth.value==='environment' && !envOK)auth.value='session';
        secret.disabled=auth.value==='environment';
        const exists=saved?.configured && saved.auth!=='environment';
        secret.placeholder=secret.disabled?'由本机服务读取':exists?'已保存，留空保留原密钥':'输入此服务商的密钥';
        let hint;
        if(secret.disabled)hint=`使用 ${spec.env}，浏览器不读取密钥。`;
        else if(auth.value==='browser')hint='密钥保存在此浏览器，刷新后仍保留；不要在共用电脑上使用。';
        else if(auth.value==='local')hint='密钥绑定当前 Windows 账户。';
        else hint='密钥随请求发给本站后端转交模型服务商。当前仅本页保留，刷新需重填。';
        if(!hosted && !envOK && !exists && !secret.value.trim())hint+=` 也可在启动前配置 ${spec.env} 与匹配的地址。`;
        $('apiHint').textContent=hint;
        return !!model.value.trim() && !!base.value.trim() && !!(exists || secret.value.trim() || secret.disabled);
      }
      function update(){
        const data=tab==='data';
        const isRule=choice.value==='rules', isQoder=choice.value==='qoder', isTeam=method.value==='team';
        const complete=apiType()?authHelp():available(choice.value);
        $('apiModelsArea').hidden=data;
        $('apiDataArea').hidden=!data;
        $('apiNew').hidden=choice.value==='new';
        $('apiForget').hidden=!profile(choice.value);
        $('apiSpare').hidden=data || choice.value!=='new';
        $('saveTalk').hidden=data || isRule;
        $('apiSave').textContent=(data && modelDirty || !data && dataDirty)?'保存两项设置':data?'保存数据设置':'保存设置';
        $('apiTest').hidden=isRule;
        $('apiTest').disabled=busy || !complete;
        $('apiTest').textContent=testing?'正在测试…':'测试连接（请求 1 次）';
        $('apiPause').hidden=settings.paused || !count();
        $('apiResume').hidden=!settings.paused;
        $('apiClear').disabled=!catalog.profiles.length && !settings.selected;
        $('apiLimits').hidden=isTeam;
        $('apiRoles').hidden=!isTeam;
        $('apiAdvanced').querySelector('summary').textContent=isTeam?'高级设置 · 按角色分配模型':'高级设置 · 超时与研究预算';
        for(const button of root.querySelectorAll('[data-section]')){
          const active=button.dataset.section===tab;
          button.classList.toggle('selected',active);
          button.setAttribute('aria-pressed',String(active));
        }
        const valid=complete && check?.ok===true;
        status.dataset.state=data?'':!complete?'':valid?'ok':check?'error':'';
        status.textContent=data?(online.checked?'已选择联网':'仅本地数据'):isRule?'本地运行':!complete?'未配置':testing?'测试中':valid?'连接成功':check?'连接失败':'未验证';
        message.classList.toggle('api-error',!!check && !valid);
        const stamp=check?.checked_at?' · '+new Date(check.checked_at).toLocaleString():'';
        message.textContent=check?.message?check.message+stamp:'';
        let summary;
        if(isRule)summary='主 Agent 使用本地规则，无需密钥。';
        else if(isQoder)summary=hosted?'当前服务器未启用 Qoder CLI；请改用其他模型接口或本地规则。':'使用本机已登录的 Qoder CLI。研究工具由 EventLens 执行。';
        else if(choice.value==='legacy')summary='沿用原版服务端 EVENTLENS_BASE_URL 与 EVENTLENS_API_KEY，仅供原版分工。';
        else summary='保存只检查配置，测试连接会向所选接口发送一次请求。';
        if(isTeam && !isRule)summary+='主模型可规划一次，选中复核后再请求一次。';
        else if(!isRule)summary+='自主研究按需多轮调用模型。';
        if(!isRule || (isTeam && memberList.some(v=>!['rules','lead'].includes(v.value)))){
          summary+='外部模型会接收问题或分析摘要，可能计费。';
        }
        if(scope.value==='keep')summary+='此浏览器下次会自动选用，联网取数仍需开启。';
        $('apiInfo').textContent=summary;
        dataSource.disabled=!online.checked;
        const hints={
          auto:'先查缓存，缺少行情时再尝试联网。个股估值和财报依赖 BaoStock。',
          local:'行情只查本地缓存，公开资料仍可联网。完全离线请关闭联网并选择本地规则。',
          tencent:'使用腾讯日线。指定来源后，取数失败会说明缺口。',
          akshare:'通过 AKShare 查询东方财富日线，需安装对应依赖。',
          baostock:'通过 BaoStock 获取行情，也可查询支持的个股估值和财报。'
        };
        $('providerNote').textContent=online.checked?hints[dataSource.value]:
          '仅查小组的四个指数日线及本地事件，支持用 CSV 补充数据。指定行情源在开启联网后生效。';
      }
      function connectBody(){
        if(choice.value==='qoder')return {engine:'qoder'};
        if(choice.value==='legacy')return assignment('legacy');
        return {id:profile(choice.value)?.id || '', engine:provider.value, model:model.value.trim(),
          name:alias.value.trim(), auth:auth.value, base_url:base.value.trim(), key:secret.disabled?'':secret.value.trim()};
      }
      function forgetChanges() {
        issue.textContent='';
        check=null;
        update();
      }
      async function guard(task){
        if(busy)return;
        busy=true;
        issue.textContent='';
        root.inert=true;
        try{ await task(); }
        catch(err){
          if(root.isConnected){
            issue.textContent=err.message;
            issue.scrollIntoView({block:'nearest'});
          }
        }
        finally{
          busy=false;
          if(root.isConnected) {
            root.inert=false;
            update();
          }
        }
      }
      function finish(text,talk=false){
        if(!root.isConnected)return;
        close();
        dialog.close();
        sync(onChange,talk);
        notice(text);
      }
      async function test(body){
        testing=new AbortController();
        const pending=testing;
        const timer=setTimeout(()=>pending.abort(),60000);
        status.textContent='测试中';
        $('apiTest').textContent='正在测试…';
        message.textContent='';
        try{
          const result=await api(choice.value==='legacy'?'legacy':'/test',body,pending.signal);
          check={ok:result.ok===true,message:result.message,checked_at:new Date().toISOString()};
        }catch(err){
          check={ok:false,message:err.message};
        }finally{
          clearTimeout(timer);
          testing=null;
        }
      }
      function capture(){
        if(tab==='data' && !modelDirty)return {data:true,online:online.checked,provider:dataSource.value};
        if(tab==='data'){tab='model';update();}
        const limits={};
        for(const key of Object.keys(ranges)){
          const input=$('api-'+key);
          if(method.value==='research' && !input.checkValidity()){
            $('apiAdvanced').open=true;
            input.reportValidity();
            return null;
          }
          limits[key]=input.checkValidity()?input.valueAsNumber:draft.limits[key];
        }
        const members=Object.fromEntries(memberList.map(node=>[node.dataset.apiRole,node.value]));
        if(method.value==='team' && Object.values(members).some(ref=>ref!=='lead' && !available(ref))){
          $('apiAdvanced').open=true;
          issue.textContent='有成员选用了缺少密钥的模型。请重新填写，或为该成员选择本地规则。';
          return null;
        }
        if(!apiType() && !available(choice.value)){
          issue.textContent='模型未准备好，请检查安装或切换模型。';
          return null;
        }
        return {lead:choice.value,members,limits,mode:method.value,scope:scope.value,body:apiType()?connectBody():null,
                online:online.checked,provider:dataSource.value};
      }
      async function save(input,talk=false,spare=false){
        if(input.data){
          settings.online=input.online;
          settings.provider=input.provider;
          finish(input.online?'已启用公开检索和行情获取。':'已切回本地数据。');
          return;
        }
        const {body,...next}=input;
        if(body){
          const {profile:saved}=await api('',body);
          catalog.profiles=catalog.profiles.filter(v=>v.id!==saved.id).concat(saved);
          if(!root.isConnected)return;
          secret.value='';
          if(spare){
            draft.members=next.members;
            fillChoices(defaultId);
            pick();
            issue.textContent='备用配置已保存。可在原版分工中分配给各成员。';
            return;
          }
          next.lead=saved.id;
          check=saved.verification;
        }
        settings={...settings, ...next, selected:true, paused:false};
        const stored=remember();
        const state=settings.lead==='rules'?'使用本地规则。':check?.ok?'已通过连接测试。':
          check?'上次测试未通过，请核对连接。':'尚未验证连接。';
        finish(stored?'设置已保存。'+state:'已应用到本页，浏览器未允许记住默认模型。',talk);
      }
      function remove(all){
        const ids=all?catalog.profiles.map(v=>v.id):[choice.value];
        if(!confirm(all?'删除本机全部模型配置及密钥，并清除本页的角色分配？环境变量不会被移除。':'删除此配置及本机保存的密钥？使用它的角色将切回本地。')) return;
        guard(async()=>{
          for(const id of ids){
            await api('/'+id,undefined,undefined,'DELETE');
            catalog.profiles=catalog.profiles.filter(v=>v.id!==id);
            if(settings.lead===id)settings.lead='rules';
            for(const key of Object.keys(roles))if(settings.members[key]===id)settings.members[key]='rules';
          }
          if(all)settings={...initial(),selected:true,online:settings.online,provider:settings.provider};
          if(all)browserClear();
          remember();
          finish(all?'已移除本机模型配置。':'已删除该模型配置。');
        });
      }
      for(const button of root.querySelectorAll('[data-section]')){
        button.onclick=()=>{tab=button.dataset.section;issue.textContent='';update();};
      }
      $('apiModelsArea').addEventListener('input',()=>{modelDirty=true;});
      $('apiDataArea').addEventListener('input',()=>{dataDirty=true;});
      method.onchange=scope.onchange=online.onchange=dataSource.onchange=update;
      choice.onchange=pick;
      provider.onchange=()=>{configureFields();forgetChanges();};
      secret.oninput=model.oninput=forgetChanges;
      base.oninput=()=>{secret.value='';forgetChanges();};
      auth.onchange=()=>{secret.value='';forgetChanges();};
      $('apiNew').onclick=()=>{choice.value='new';modelDirty=true;pick();provider.focus();};
      $('apiShare').onclick=()=>{modelDirty=true;memberList.forEach(el=>el.value='lead');update();};
      $('apiLocal').onclick=()=>{modelDirty=true;memberList.forEach(el=>el.value='rules');update();};
      memberList.forEach(el=>el.onchange=update);
      $('apiPause').onclick=()=>{pause();finish('模型已暂停，本页切回本地规则。');};
      $('apiResume').onclick=()=>{settings.paused=false;remember();finish('模型已恢复，使用已保存的设置。');};
      $('apiForget').onclick=()=>remove(false);
      $('apiClear').onclick=()=>remove(true);
      $('apiTest').onclick=()=>{const body=connectBody();guard(()=>test(body));};
      function submit(talk,spare){
        const data=capture();
        if(data)guard(()=>save(data,talk,spare));
      }
      $('apiSave').onclick=()=>submit(false,false);
      $('saveTalk').onclick=()=>submit(true,false);
      $('apiSpare').onclick=()=>submit(false,true);
      method.value=draft.mode;
      scope.value=draft.scope;
      dataSource.value=draft.provider;
      online.checked=draft.online;
      fillChoices(draft.lead);
      pick();
      if(roleLink)root.querySelector(`[data-api-role="${initialKey}"]`)?.focus();
    }
  }
  return {open,ready,count,take,research,label,pause,leadName,data:onChange=>open(onChange,'data')};
})();
window.modelSettings=modelSettings;
