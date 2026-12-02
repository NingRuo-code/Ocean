/* The public query transfers its exact visible selection to the existing owner session. */
(function () {
  const changes = new EventTarget();
  const digest = /^sha256:[0-9a-f]{64}$/;
  const schema = 'ocean-owner-environment-query/v1';
  const statuses = {available:'可用',partial:'部分可用',empty:'无匹配候选'};
  const support = {stored:'已保存',missing:'缺失或已清理',unverified:'身份未核',
    present_unverified:'存在，字节未复核',unknown:'未知',not_registered:'原记录未登记'};
  let staged = null;

  function append(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }
  function change(value) {
    staged = value;
    changes.dispatchEvent(new Event('change'));
  }
  function invalidate() { change(null); }
  const sameSource = source => source && OceanPublicRead.sameSource(source,OceanPublicRead.source());
  window.addEventListener('ocean-load-state',() => {
    if (staged && !sameSource(staged.source)) invalidate();
  });
  window.addEventListener('offline',invalidate);

  function seasonal(parent, capture) {
    const handoff = append(parent,'button','把已显示候选带入本人检索历史');
    handoff.id = 'environmentSeasonalStageEvidence';
    const status = append(parent,'p','');
    status.id = 'environmentSeasonalEvidenceStatus';
    status.setAttribute('role','status');
    function sync() {
      const record = capture();
      handoff.hidden = !record || !Object.hasOwn(statuses,record.status);
      if (handoff.hidden) status.textContent = '';
    }
    handoff.onclick = () => {
      const record = capture();
      if (!record || !sameSource(record.from) || !Object.hasOwn(statuses,record.status)) return;
      change({source:record.from, query_id:record.query, library_version:record.library,
        request:{...record.request},shown_result_ids:[...record.results]});
      status.textContent = '已带入 '+record.shown+' 项。打开本人受控任务中的「季节检索历史」并明确保存。';
    };
    sync();
    return {sync};
  }

  function owner(root, available, request, lock) {
    const panel = append(root,'details','');
    panel.id = 'environmentQueryEvidence';
    append(panel,'summary','季节检索历史');
    const incoming = append(panel,'p','');
    const save = append(panel,'button','保存已显示的原查询和候选');
    save.id = 'environmentQuerySave';
    const list = append(panel,'button','读取本人检索历史');
    list.id = 'environmentQueryList';
    const status = append(panel,'p','');
    status.id = 'environmentQueryStatus';
    status.setAttribute('role','status');
    const items = append(panel,'div','');
    items.id = 'environmentQueryItems';
    const details = append(panel,'div','');
    details.id = 'environmentQueryDetail';
    let active = null;

    function sync() {
      const usable = staged && sameSource(staged.source);
      const disabled = !available() || Boolean(active);
      save.disabled = disabled || !usable;
      list.disabled = disabled;
      for (const el of [...items.querySelectorAll('button'),...details.querySelectorAll('button')])
        el.disabled = disabled;
      incoming.textContent = usable ? '待保存原查询 '+staged.request.reference_date+' · '+
        staged.shown_result_ids.length+' 项。' : '可从公开季节检索带入已显示的原查询。';
    }
    function stop() { active?.abort(); active=null; sync(); }
    function clear() {
      stop(); items.replaceChildren(); details.replaceChildren();
      delete details.dataset.queryId;
      status.textContent = '';
    }
    changes.addEventListener('change',sync);
    panel.addEventListener('toggle',() => { if (!panel.open) clear(); });

    async function perform(suffix, method, body, receive) {
      if (!available() || active || !panel.open) return;
      const controller = new AbortController();
      const from = OceanPublicRead.source();
      active = controller; sync();
      try {
        const result = await request('/query-history'+suffix,body,
          AbortSignal.any([controller.signal,AbortSignal.timeout(10000)]),method);
        if (active===controller && panel.open && available() && sameSource(from)) receive(result);
      } catch (error) {
        if (active!==controller) return;
        if (['http_401','http_403','source_changed'].includes(error.message)) { lock(); return; }
        clear();
        if (error.message==='http_404') {
          invalidate(); status.textContent='检索证据或当前许可不可核实。';
        } else if (error.message==='http_409') {
          status.textContent='原查询版本或保存条件已变化，请重新检索。';
        } else {
          status.textContent='本人检索历史暂不可核实。';
        }
      } finally {
        if (active===controller) {active=null;sync();}
      }
    }
    function show(data, expected) {
      const record = data?.record;
      if (record?.schema_version!==schema || !digest.test(record.id) ||
          (expected && record.id!==expected) || !Object.hasOwn(statuses,record.status) ||
          !digest.test(record.versions?.library) || !Array.isArray(record.candidates) ||
          record.candidates.length>3 || !Array.isArray(data.sources) ||
          typeof data.reference?.active!=='boolean' || data.evidence?.task_id!==record.id) throw Error('contract');
      details.replaceChildren();
      details.dataset.queryId = record.id;
      const q = record.request;
      append(details,'h4','原季节查询 · '+statuses[record.status]);
      append(details,'p',q.reference_date+' · '+q.longitude+'°E、'+q.latitude+'°N · '+q.radius_km+
        ' km · 原索引共 '+record.total+' 项，本次保存 '+record.candidates.length+' 项。');
      append(details,'p','条件版本 '+q.region_version+' · '+q.range_version+
        (q.exclude_case_id ? ' · 排除 '+q.exclude_case_id : '')+
        (q.exclude_result_id ? ' · 排除结果 '+q.exclude_result_id : '')+'。');
      const names = {library:'候选库',index:'索引',source:'来源',source_input:'原输入',aggregate:'聚合',
        search:'检索',comparison:'特征比较',sst_snapshot:'SST 摘要',policy:'分区许可'};
      for (const [key,value] of Object.entries(record.versions)){
        if (!Object.hasOwn(names,key)) continue;
        const version = append(details,'p',names[key]+' '+(value??'未用于此检索'));
        version.style.overflowWrap='anywhere';
      }
      const catalog = data.evidence.roles.find(role=>role.role==='ordinary_artifact');
      append(details,'p','来源目录记录 '+(support[catalog?.physical_state]??'未知')+
        '。新鲜度未知。'+(data.evidence.original_recomputation==='source_missing' ?
          '原档缺失，当前无法按原版本复算。' : '原样复算仍待核验。'));
      append(details,'p',data.policy_status==='same' ? '当前许可已核验。' :
        '现行登记与原许可版本不同，当前读取已重新核验。');
      if (record.comparison) {
        const section=append(details,'p','冻结特征比较 '+record.comparison.profile+
          ' · 参考归档日 '+record.comparison.reference.date+
          (record.feature_grants?.sst ? ' · SST 来源的现行许可已核验。' : '。'));
        section.id='environmentQueryComparison';
      }
      const refs = append(details,'p',data.reference.active ?
        '本文记录的活动共享引用已启用。' : '本文记录的活动共享引用未启用。');
      refs.id = 'environmentQueryProtection';
      const toggle = append(details,'button',data.reference.active ? '解除本记录的活动引用' : '启用本记录的活动引用');
      toggle.id = 'environmentQueryReference';
      toggle.onclick = () => perform('/'+record.id+'/reference','PUT',{active:!data.reference.active},
        result=>show(result,record.id));
      const rows = append(details,'ol','');
      rows.id = 'environmentQuerySavedCandidates';
      for (const row of record.candidates) {
        const item = append(rows,'li',row.date+' · '+row.case_id+' · 有效格心 '+
          row.support.valid_grid_centres+' · 锋面格心 '+row.front_grid_centres+'。');
        const evidence = append(item,'p','原结果 '+row.source_result_id+' · '+row.source.license+
          ' · '+row.source.citation+'。');
        evidence.style.overflowWrap='anywhere';
        for (const [feature, pair] of Object.entries(row.comparison?.features??{})) {
          const unit=record.comparison?.features?.[feature]?.unit;
          const label=feature==='sst_grid_mean'?'SST 均值':feature==='front_grid_centres'?'锋面格心':feature;
          const measure=value=>Number.isFinite(value)?String(value):'未知';
          append(item,'p',label+' · 参考 '+measure(pair.reference?.value)+' · 候选 '+
            measure(pair.candidate?.value)+' · 差值 '+measure(pair.difference)+' '+(unit==='degree_C'?'°C':unit??'')+'。');
        }
      }
      for (const row of data.sources) append(details,'p',row.date+' 锋面原档 '+(support[row.state]??'未知')+'。');
      status.textContent='已读取冻结条件、候选和当前引用状态。';
    }
    save.onclick = () => {
      if (!staged || !sameSource(staged.source)) return;
      const {source,...body}=staged;
      return perform('','POST',body,result=>show(result));
    };
    list.onclick = () => perform('','GET',null,data => {
      if (data?.schema_version!=='ocean-owner-environment-query-list/v1' ||
          !Array.isArray(data.queries) || data.queries.length>64 ||
          !data.queries.every(row=>digest.test(row.id)&&Object.hasOwn(statuses,row.status))) throw Error('contract');
      items.replaceChildren(); details.replaceChildren(); delete details.dataset.queryId;
      for (const row of data.queries) {
        const button=append(items,'button',row.reference_date+' · '+statuses[row.status]+' · '+row.shown+' 项');
        button.dataset.queryId=row.id;
        button.onclick=()=>perform('/'+row.id,'GET',null,result=>show(result,row.id));
      }
      status.textContent='共有 '+data.queries.length+' 条可读的本人检索记录。';
    });
    sync();
    return {sync,clear};
  }

  window.OceanEnvironmentQueryHistory = Object.freeze({seasonal,owner,invalidate});
})();
