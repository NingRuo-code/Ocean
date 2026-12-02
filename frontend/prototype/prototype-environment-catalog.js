/* Explicit construction and public reading of the registered three-day environment catalog. */
(function () {
  const library = 'zenodo-front-exploration/v1';
  const hash = /^sha256:[a-f0-9]{64}$/;
  const purpose = 'build_environment_catalog';
  const states = {observed:'有锋面对象',no_object:'有效观测无对象',not_prepared:'未准备',no_observation:'无有效观测',read_failed:'读取失败'};

  function append(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }

  function owner(root, available, request, lock) {
    const panel = document.createElement('details');
    panel.id = 'environmentCatalogOwner';
    append(panel,'summary','构建公开环境候选目录');
    append(panel,'p','登记范围为 124°E、30°N、20 km，2024-08-05 至 07。确认后该服务可公开读取已登记的三日环境聚合。');
    const prepare = append(panel,'button','核对目录输入'), submit = append(panel,'button','明确构建公开目录');
    const recover = append(panel,'button','只读核对原提交状态');
    const status = append(panel,'p','');
    prepare.id='environmentCatalogPrepare'; submit.id='environmentCatalogSubmit'; status.id='environmentCatalogOwnerStatus';
    recover.id='environmentCatalogRecover';
    status.setAttribute('role','status'); root.append(panel);
    const history=window.OceanEnvironmentQueryHistory?.owner(root,available,request,lock);
    let pending=null, controller=null, attempted=false;
    function sync() {const blocked=!available()||Boolean(controller);prepare.disabled=blocked||attempted;submit.disabled=blocked||!pending;recover.hidden=!attempted;recover.disabled=blocked||!attempted;}
    function stop() {controller?.abort();controller=null;sync();}
    function clear() {pending=null;attempted=false;stop();status.textContent='';}
    function disconnect() {
      if(!attempted){clear();return;}
      stop();status.textContent='网络断开，原提交的状态待核；连接恢复后可重发同一意图。';
    }
    async function perform(action) {
      if (!panel.open || !available() || controller) return;
      const active = new AbortController(); controller=active; sync();
      try {
        const finish = await action(AbortSignal.any([active.signal,AbortSignal.timeout(30000)]));
        if(controller===active && panel.open && available())finish();
      } catch(error) {
        if(controller!==active)return;
        if(['http_401','http_403','source_changed'].includes(error.message)){lock();return;}
        if(['http_409','http_422'].includes(error.message)){pending=null;attempted=false;}
        status.textContent=pending?'未核实提交状态，可按原意图再次提交。':'目录输入、授权或服务暂不可核实。';
      } finally {if(controller===active){controller=null;sync();}}
    }
    prepare.onclick=()=>perform(async signal=>{
      pending=null;status.textContent='正在核对登记范围、许可和原件。';
      const options=await request('/options',null,signal), conditions=options?.request;
      if(conditions?.purpose!==purpose||conditions.library_id!==library||!hash.test(options.input_sha256)||
          conditions.input_version!==options.input_sha256||!hash.test(conditions.policy_id)||typeof conditions.method_version!=='string')throw Error('contract');
      return ()=>{pending={...options,intent_id:crypto.randomUUID().replaceAll('-','')};
        status.textContent='已核对 '+conditions.method_version+'，输入 '+options.input_sha256+'。请确认公开构建。';};
    });
    function finish(result,body) {
      if(result?.schema_version!=='ocean-owner-environment-catalog-run/v1'||result.intent_id!==body.intent_id||
          result.input_sha256!==body.input_sha256||!hash.test(result.record_id)||!['completed','failed'].includes(result.state))throw Error('contract');
      return ()=>{pending=null;attempted=false;status.textContent=result.state==='completed'?'已构建。可从“相似历史案例”读取环境目录。记录 '+result.record_id:'构建失败，本次没有发布新目录。';};
    }
    submit.onclick=()=>perform(async signal=>{
      if(!pending)throw Error('contract');
      attempted=true;
      const body=pending, result=await request('/runs',body,signal);
      return finish(result,body);
    });
    recover.onclick=()=>perform(async signal=>{
      if(!pending||!attempted)throw Error('contract');
      const body=pending;
      return finish(await request('/intents/'+body.intent_id,null,signal,'GET'),body);
    });
    panel.addEventListener('toggle',()=>{if(!panel.open)stop();});sync();
    return {
      sync:()=>{sync();history?.sync();},
      clear:()=>{clear();history?.clear();},
      stop:()=>{stop();history?.clear();},
      disconnect:()=>{disconnect();history?.clear();},
    };
  }

  function summary(entries, c, data) {
    const row = append(entries, 'details', '');
    append(row, 'summary', c.date + ' · ' + states[c.status] + ' · ' + (c.object_count ?? '未知') + ' 个对象');
    append(row, 'p', '锋面格心 ' + (c.front_grid_centres ?? '未知') + '，有效/圈内格心 ' + (c.support ? c.support.valid_grid_centres + '/' + c.support.inside_grid_centres : '未知') + '。');
    if (c.support) append(row, 'p', '实际读取 ' + c.support.read_shape.join('×') + ' 格，格心范围 ' + (c.support.read_grid_centres_bbox?.join('、') ?? '未知') + '。');
    append(row, 'p', '来源 Zenodo ' + c.source.record + ' · ' + c.source.license + '，名义归档日。原件 ' + (c.source.member_sha256 ?? '未准备') + '，来源版本 ' + c.source.source_version + '。');
    append(row, 'p', '原聚合 ' + c.source_result_id + '，方法 ' + (data.aggregate_method_version || data.method_version) + '，库版本 ' + data.library_version + '。');
    return row;
  }

  function publicPanel(root, applied) {
    const panel=document.createElement('details'); panel.id='environmentCatalogPublic';
    append(panel,'summary','登记环境候选 · 东海固定圆');
    append(panel,'p','124°E、30°N，半径 20 km。按参考日前的归档日期读取已构建的候选。');
    const label=append(panel,'label','参考日（不含当日）'), day=document.createElement('input');
    day.type='date';day.value='2024-08-08';label.append(day);
    const read=append(panel,'button','读取环境候选'),status=append(panel,'p',''),entries=document.createElement('div');
    read.id='environmentCatalogRead';status.id='environmentCatalogStatus';status.setAttribute('role','status');entries.id='environmentCatalogEntries';
    panel.append(entries);root.append(panel);
    const seasonal = seasonalPanel(panel, applied, day.value, () => {
      clear(); status.textContent = '当前没有可核实的公开目录。';
    });
    let active=null, displayedSource=null;
    function clear() {active?.abort();active=null;displayedSource=null;entries.replaceChildren();status.textContent='';read.disabled=false;}
    day.oninput=clear;
    read.onclick=async()=>{
      clear();const from=OceanPublicRead.source(),cutoff=day.value;
      if(from.kind!=='server'||!cutoff){status.textContent='请选参考日并连接服务。';return;}
      const controller=new AbortController();active=controller;displayedSource=from;read.disabled=true;
      try {
        const data=await OceanPublicRead.json(from.base+'/query/known-cases/environment/catalog?reference_date='+encodeURIComponent(cutoff),
          AbortSignal.any([controller.signal,AbortSignal.timeout(10000)]));
        if(active!==controller||!panel.open||!OceanPublicRead.sameSource(from,OceanPublicRead.source()))return;
        if(data.schema_version!=='ocean-public-environment-catalog-page/v1'||data.library_id!==library||!hash.test(data.page_id)||data.exploration_only!==true||data.research_ready!==false||data.reference_date!==cutoff||
            !hash.test(data.library_version)||!Array.isArray(data.candidates)||data.candidates.length>3||
            !data.candidates.every(c=>Object.hasOwn(states,c.status)&&c.case_type==='environment'&&c.date<cutoff&&
              c.response_status==='unavailable'&&c.sst_status==='unavailable'&&hash.test(c.source_result_id)&&c.source?.license==='CC BY 4.0'))throw Error('contract');
        status.textContent='参考日前共 '+data.candidates.length+' 条。探索用途；活动响应和海温均无可用证据。';
        for (const c of data.candidates) summary(entries, c, data);
      } catch(error) {if(active===controller){
        entries.replaceChildren();status.textContent='当前没有可核实的公开目录。';
        if(error.message==='http_404')seasonal.unavailable();
      }}
      finally{if(active===controller){active=null;read.disabled=false;}}
    };
    panel.addEventListener('toggle',()=>{if(!panel.open)clear();});
    window.addEventListener('ocean-load-state',()=>{if(displayedSource&&!OceanPublicRead.sameSource(displayedSource,OceanPublicRead.source()))clear();});
    window.addEventListener('ocean-history-view',event=>{if(event.detail!=='cases')clear();});
    window.addEventListener('offline',clear);
  }

  const circle = {longitude: 124, latitude: 30, radius_km: 20};
  const region = 'east-china-sea-120-128E-27-34N/v1';
  const range = 'wgs84-circle-grid-centres/v1';
  const coordinates = ['longitude', 'latitude', 'radius_km'];
  const omission = {
    different_range: '不在同一登记范围', query_source: '查询基准自身或其版本',
    not_before_reference: '锚日未早于参考日', outside_season: '在季节窗口外', duplicate: '重复案例或原聚合',
    not_prepared: '未准备', no_observation: '无有效观测', read_failed: '读取失败',
    required_feature_unavailable: '必需特征不可比较',
  };
  const featureNames = {sst_grid_mean: '圈内 SST 均值', front_grid_centres: '锋面格心数'};
  const featureUnits = {sst_grid_mean: '°C', front_grid_centres: '个格心'};
  const contractUnits = {sst_grid_mean: 'degree_C', front_grid_centres: 'native grid centres'};
  const featureReasons = {
    front_support_incomplete: '锋面有效格心未覆盖全部登记圆内格心',
    front_support_not_comparable: '锋面格心支持或来源版本不同',
    sst_public_grant_unavailable: 'SST 公共聚合许可当前不可核实',
    sst_summary_unavailable: '登记 SST 聚合不可核实', sst_day_unavailable: '此归档日无登记 SST 聚合',
  };
  const profiles = {
    'front-grid-count/v1': ['front_grid_centres'],
    'sst-with-front-grid-count/v1': ['sst_grid_mean', 'front_grid_centres'],
  };

  function verifyComparison(data, request) {
    const info = data.comparison;
    const profile = request.feature_profile;
    if (!profile || data.status === 'unsupported_condition') {
      if (info) throw Error('contract');
      return;
    }
    const features = profiles[profile];
    if (info?.schema_version !== 'fixed-circle-environment-features/v1' || info.profile !== profile ||
        info.reference?.date !== request.reference_date || info.reference.case_id !== request.exclude_case_id ||
        info.reference.source_result_id !== request.exclude_result_id ||
        !['available', 'reference_unavailable'].includes(info.status) ||
        info.feature_order?.join() !== features.join() ||
        !features.every((key, i) => info.features?.[key]?.required === (i === 0) && info.features[key].unit === contractUnits[key] &&
          (info.features[key].reference_issue === null || Object.hasOwn(featureReasons, info.features[key].reference_issue))) ||
        !Number.isInteger(info.comparable_total) || info.comparable_total < 0 ||
        !Number.isInteger(info.insufficient_optional_total) || info.insufficient_optional_total < 0 ||
        info.comparable_total + info.insufficient_optional_total !== data.total) throw Error('contract');
    function validValues(values) {
      function validSstTime(measure) {
        const time = measure.source;
        return time.time_basis === 'nominal_l4_analysis_time' && /^\d{4}-\d{2}-\d{2}T12:00:00Z$/.test(time.analysis_time_utc) &&
          Array.isArray(time.file_time_coverage_utc) && time.file_time_coverage_utc.length === 2 &&
          time.file_time_coverage_utc.every(instant => instant === time.analysis_time_utc) &&
          time.composite_input_window_utc === null && time.grid_centre_observation_time_utc === null;
      }
      return features.every(key => {
        const v = values?.[key];
        if (!v) return false;
        if (v.difference === null) return Object.hasOwn(featureReasons, v.reason);
        return Number.isFinite(v.difference) && v.difference >= 0 && v.reason === null &&
          Number.isFinite(v.reference?.value) && Number.isFinite(v.candidate?.value) && v.reference.source && v.candidate.source &&
          (key !== 'sst_grid_mean' || [v.reference, v.candidate].every(validSstTime));
      });
    }
    for (const [index, c] of data.candidates.entries()) {
      const group = data.offset + index < info.comparable_total ? 'comparable' : 'insufficient_optional';
      if (c.comparison?.status !== group || !validValues(c.comparison.features) ||
          c.comparison.features[features[0]].difference === null ||
          (group === 'comparable') !== features.every(key => c.comparison.features[key].difference !== null)) throw Error('contract');
    }
    if (data.excluded.some(c => c.reason === 'required_feature_unavailable' && !validValues(c.features))) throw Error('contract');
  }

  function verifySeasonal(data, request, old) {
    const scope = data?.scope;
    const statuses = ['available', 'partial', 'empty', 'unsupported_condition'];
    const shown = old?.shown ?? 0;
    const hasMore = Number.isInteger(data?.total) && shown + (data?.candidates?.length ?? 0) < data.total;
    if (data?.schema_version !== 'ocean-public-environment-seasonal-page/v1' || data.library_id !== library ||
        ![data.library_version, data.query_id, data.page_id].every(value => hash.test(value)) ||
        data.exploration_only !== true || data.research_ready !== false ||
        data.method_version !== 'fixed-circle-seasonal-search/v1' ||
        data.season_days !== 15 || data.season_calendar !== 'gregorian-leap-year-366-ring/v1' ||
        scope?.region_version !== region || scope?.range_version !== range ||
        !coordinates.every(key => scope.geometry?.[key] === circle[key]) ||
        !Object.entries(request).every(([key, val]) => data.request?.[key] === val) ||
        !statuses.includes(data.status) || !Number.isInteger(data.total) || data.total < shown || data.total > 3 ||
        data.offset !== shown || !Array.isArray(data.candidates) ||
        data.candidates.length !== Math.min(request.limit, data.total - shown) ||
        !Array.isArray(data.excluded) || data.excluded.length + data.total > 3 ||
        (hasMore ? typeof data.next_cursor !== 'string' || !/^[A-Za-z0-9._-]{1,128}$/.test(data.next_cursor) : data.next_cursor !== null) ||
        (old && (old.library !== data.library_version || old.query !== data.query_id || old.total !== data.total))) throw Error('contract');
    for (const c of data.candidates) {
      if (c.case_type !== 'environment' || !['observed', 'no_object'].includes(c.status) ||
          c.date !== c.anchor_date || c.date >= request.reference_date || !hash.test(c.source_result_id) ||
          !coordinates.every(key => c.geometry?.[key] === circle[key]) ||
          !Number.isInteger(c.seasonal_distance_days) || c.seasonal_distance_days < 0 || c.seasonal_distance_days > 15 ||
          c.reason !== 'same_range_earlier_in_season' || c.source?.license !== 'CC BY 4.0' ||
          c.response_status !== 'unavailable' || c.sst_status !== 'unavailable') throw Error('contract');
    }
    if (data.excluded.some(c => !Object.hasOwn(omission, c.reason) || c.case_type !== 'environment')) throw Error('contract');
    verifyComparison(data, request);
    return data;
  }

  function featureText(key, value) {
    const title = featureNames[key];
    if (value.difference === null) return `${title}不可比较（${featureReasons[value.reason]}）`;
    const digits = key === 'sst_grid_mean' ? 3 : 0;
    const format = number => number.toFixed(digits);
    return `${title} ${format(value.candidate.value)}，基准 ${format(value.reference.value)}，绝对差 ${format(value.difference)} ${featureUnits[key]}`;
  }

  function featureEvidence(row, comparison, keys) {
    const values = comparison.features;
    const parts = keys.map(key => featureText(key, values[key]));
    append(row, 'p', (comparison.status === 'comparable' ? '可比较：' : '可选特征信息不足：') + parts.join('；') + '。');
    const detail = append(row, 'details', '');
    append(detail, 'summary', '特征原值与来源');
    for (const key of keys) {
      const item = values[key];
      for (const [label, measure] of [['基准', item.reference], ['候选', item.candidate]]) {
        if (!measure?.support || !measure.source) continue;
        if (key === 'sst_grid_mean') {
          const s = measure.support, source = measure.source;
          append(detail, 'p', `${label} NOAA ${source.product} · ${source.license} · L4 名义分析时标 ${source.analysis_time_utc} · ${s.valid_centres}/${s.inside_centres} 有效/圈内格心 · 原件 ${source.member_sha256}`);
          append(detail, 'p', `文件时间覆盖首尾均为 ${source.analysis_time_utc}。输入合成窗口与单格心实际探测时刻未知。`);
        } else {
          const s = measure.support, source = measure.source;
          append(detail, 'p', `${label} Zenodo ${source.record} · ${source.license} · ${s.valid_grid_centres}/${s.inside_grid_centres} 有效/圈内格心 · 来源版本 ${source.source_version}`);
        }
      }
    }
  }

  function seasonalPanel(parent, applied, defaultDate, onUnavailable) {
    const panel = append(parent, 'details', '');
    panel.id = 'environmentSeasonal';
    append(panel, 'summary', '同海域季节筛选');
    append(panel, 'p', '东海登记海域边界 120–128°E、27–34°N。本库只支持圆心 124°E、30°N、20 km 的 WGS84 公里圆，按格心判定。地图视野不参与判定。');
    append(panel, 'p', '参考日前的归档名义日才可入选。月份和日期投到同一 366 日历，2 月 29 日单列，跨年环绕；前后 15 天含端点，仅作检索基线。');
    const label = append(panel, 'label', '参考日 ');
    const day = append(label, 'input', '');
    day.type = 'date'; day.value = defaultDate; day.id = 'environmentSeasonalReference';
    const inherit = append(panel, 'button', '沿用工作台已应用条件');
    const useRegistered = append(panel, 'button', '使用登记固定圆');
    const resetSource = append(panel, 'button', '清除基准案例');
    resetSource.hidden = true;
    const featureLabel = append(panel, 'label', '排序依据 ');
    const features = append(featureLabel, 'select', ''); features.id = 'environmentFeatureProfile';
    for (const [value, text] of [['', '季节筛选'], ['front-grid-count/v1', '比较锋面格心数'],
      ['sst-with-front-grid-count/v1', '比较 SST 均值，再看锋面格心数']]) {
      const option = append(features, 'option', text); option.value = value; option.disabled = Boolean(value);
    }
    const definition = append(panel, 'details', '');
    append(definition, 'summary', '比较配置与暂不可用特征');
    append(definition, 'p', '从候选详情选择基准再选比较配置。SST 为 NOAA 当日 12:00 UTC 名义分析的 0.05° 网格均值，采用同一登记圆内全部 48 个 mask=1 的有效格心。它与锋面归档名义日按日期对应，锋面实际观测时刻仍待核。');
    append(definition, 'p', '锋面格心数须有同源版本和完整、相同的格心支持。先比绝对差，差异相同沿季节候选顺序。SST 配置中锋面计数为可选，缺项单列。');
    append(definition, 'p', '最近锋面距离、侧别、形态、长度、方向和强度暂不可比较。最近距离需圆内有检出的有效锋面格心，侧别还需参考点有可判的有效冷暖侧分类。三日圆内未检出锋面格心，圈外最近距离和对应侧别未知。');
    append(definition, 'p', '候选仅供历史环境探索，B 事件对照和独立样本需另行核定。');
    const compareStatus = append(panel, 'p', ''); compareStatus.id = 'environmentFeatureStatus';
    const draft = append(panel, 'p', '');
    const search = append(panel, 'button', '检索同海域季节候选'); search.id = 'environmentSeasonalSearch';
    const status = append(panel, 'p', ''); status.id = 'environmentSeasonalStatus'; status.setAttribute('role', 'status');
    const conditions = append(panel, 'p', ''); conditions.id = 'environmentSeasonalConditions';
    const entries = append(panel, 'div', ''); entries.id = 'environmentSeasonalEntries';
    const more = append(panel, 'button', '查看原条件的下一页'); more.id = 'environmentSeasonalMore'; more.hidden = true;
    const coverage = append(panel, 'details', ''); coverage.hidden = true;
    append(coverage, 'summary', '允许库覆盖与排除依据');
    const scopeText = append(coverage, 'p', ''); scopeText.id = 'environmentSeasonalScope';
    const excluded = append(coverage, 'ul', ''); excluded.id = 'environmentSeasonalExcluded';
    let selected = circle, base = null, active = null, record = null;
    const evidenceHandoff = window.OceanEnvironmentQueryHistory?.seasonal(panel,()=>record);

    const request = () => ({reference_date: day.value, region_version: region, range_version: range, ...selected,
      exclude_case_id: base?.case_id ?? null, exclude_result_id: base?.source_result_id ?? null, limit: 2,
      ...(features.value ? {feature_profile: features.value} : {})});
    const describeCircle = q => `${q.longitude}°E、${q.latitude}°N · ${q.radius_km} km`;
    function updateDraft() {
      resetSource.hidden = base === null;
      const exactBase = base?.date === day.value;
      if (!exactBase) features.value = '';
      for (const option of features.options) option.disabled = Boolean(option.value) && !exactBase;
      const current = request();
      const changed = record && JSON.stringify(current) !== JSON.stringify(record.request);
      draft.textContent = '待检索范围 ' + describeCircle(current) + (base ? ' · 排除基准案例 ' + base.date : '') +
        (changed ? '。已显示内容及下一页仍使用原查询。' : '。');
    }
    function stop() { active?.abort(); active = null; search.disabled = false; more.disabled = false; }
    function clear() {
      stop(); record = null; entries.replaceChildren(); excluded.replaceChildren();
      conditions.textContent = ''; status.textContent = ''; compareStatus.textContent = ''; more.hidden = true; coverage.hidden = true;
      evidenceHandoff?.sync();
      updateDraft();
    }
    function unavailable() {
      base = null;
      window.OceanEnvironmentQueryHistory?.invalidate();
      clear(); status.textContent = '当前没有可核实的公开目录。';
    }
    function render(data, q, old, from) {
      const ids = new Set(old?.ids);
      const results = new Set(old?.results);
      for (const c of data.candidates) {
        if (ids.has(c.case_id) || results.has(c.source_result_id)) throw Error('contract');
        ids.add(c.case_id); results.add(c.source_result_id);
      }
      if (!old) entries.replaceChildren();
      for (const [index, c] of data.candidates.entries()) {
        if (c.comparison?.status === 'insufficient_optional' && data.offset + index === data.comparison.comparable_total) {
          append(entries, 'p', '可选特征信息不足');
        }
        const row = summary(entries, c, data);
        if (c.comparison) {
          const first = data.comparison.feature_order[0];
          row.querySelector(':scope > summary').textContent += ' · ' + featureText(first, c.comparison.features[first]);
          featureEvidence(row, c.comparison, data.comparison.feature_order);
        }
        append(row, 'p', `环境候选 · 锚日 ${c.anchor_date} · 季节距离 ${c.seasonal_distance_days} 天。同登记范围，早于参考日且落在季节窗口内。`);
        const setBase = append(row, 'button', '用此条锚日作参考并排除本案例');
        setBase.onclick = () => { base = c; selected = circle; day.value = c.anchor_date; updateDraft(); };
      }
      record = {request: q, from, cursor: data.next_cursor, library: data.library_version, query: data.query_id,
        total: data.total, shown: ids.size, ids, results, status:data.status};
      evidenceHandoff?.sync();
      conditions.textContent = `已查询 ${q.reference_date} · ${describeCircle(q)} · ${q.region_version} · ${q.range_version}`;
      const count = `已显示 ${ids.size} / ${data.total} 条当前允许库的匹配候选。`;
      const empty = '当前允许库未找到符合条件的候选。';
      const messages = {available: count, partial: '部分日期不可用。' + (data.total ? count : empty), empty,
        unsupported_condition: '当前登记不支持该海域定义或公里圆。请明确选择其他条件后重新检索。'};
      status.textContent = messages[data.status];
      const comparison = data.comparison;
      compareStatus.textContent = comparison ? (comparison.status === 'reference_unavailable' ?
        '基准缺少必需特征。' + comparison.feature_order.map(key => featureReasons[comparison.features[key].reference_issue]).filter(Boolean).join('。') + '。可改用普通季节筛选。' :
        `已比较 ${comparison.comparable_total} 条，可选特征信息不足 ${comparison.insufficient_optional_total} 条，必需特征不可比较 ${comparison.required_excluded_total} 条。按 ${comparison.feature_order.map(key => featureNames[key]).join('、')} 的绝对差排序。`) : '';
      more.hidden = !data.next_cursor;
      coverage.hidden = false;
      const s = data.scope;
      const days = Object.entries(s.indexed_days).map(([date, state]) => date + ' ' + states[state]);
      scopeText.textContent = `库 ${data.library_id} · ${data.library_version}。已索引名义归档日 ${s.first_date} 至 ${s.last_date}（${days.join('、')}）。` +
        '其他日期未纳入此库，支持状况未知；活动响应无可用证据。' +
        (comparison?.sst_snapshot_id ? '此配置另用已登记的 NOAA SST 聚合。' : '季节目录本身无海温聚合。') + '候选条数不代表独立事件数。';
      excluded.replaceChildren();
      for (const c of data.excluded) {
        const reasons = c.features ? Object.entries(c.features).filter(([, value]) => value.difference === null)
          .map(([key, value]) => featureText(key, value)).join('；') : '';
        append(excluded, 'li', `${c.date} · 环境候选 · ${omission[c.reason]}${reasons ? ' · ' + reasons : ''}。`);
      }
      updateDraft();
    }
    async function read(old = null) {
      stop();
      const q = old?.request ?? request();
      const from = OceanPublicRead.source();
      if (!q.reference_date || from.kind !== 'server') {
        clear(); status.textContent = '请选择参考日并连接服务。'; return;
      }
      if (!old) clear();
      const task = new AbortController(); active = task;
      search.disabled = true; more.disabled = true; status.textContent = '正在只读检索允许库…';
      const params = new URLSearchParams(Object.entries(q).filter(([, value]) => value !== null));
      if (old) params.set('cursor', old.cursor);
      try {
        const data = await OceanPublicRead.json(from.base + '/query/known-cases/environment/catalog/seasonal?' + params,
          AbortSignal.any([task.signal, AbortSignal.timeout(10000)]));
        if (active !== task || !panel.open || !parent.open) return;
        if (!OceanPublicRead.sameSource(from, OceanPublicRead.source())) throw Error('source_changed');
        render(verifySeasonal(data, q, old), q, old, from);
      } catch (error) {
        if (active !== task) return;
        if (error.message === 'http_404') { unavailable(); onUnavailable(); return; }
        clear();
        status.textContent = error.message === 'http_409' ? '查询或库版本已改变，请重新检索。' :
          '季节候选暂不可核实，请重新检索。';
      } finally { if (active === task) stop(); }
    }
    inherit.onclick = () => {
      const map = applied();
      selected = Object.fromEntries(coordinates.map(key => [key, map[key]]));
      day.value = map.reference_date; base = null; updateDraft();
    };
    useRegistered.onclick = () => { selected = circle; base = null; updateDraft(); };
    resetSource.onclick = () => { base = null; updateDraft(); };
    day.oninput = updateDraft;
    features.onchange = updateDraft;
    search.onclick = () => read();
    more.onclick = () => { if (record?.cursor) read(record); };
    for (const node of [panel, parent]) node.addEventListener('toggle', () => { if (!node.open) clear(); });
    window.addEventListener('ocean-history-view', event => { if (event.detail !== 'cases') clear(); });
    window.addEventListener('ocean-workbench-task', event => { if (event.detail.pane !== 'clim') clear(); });
    window.addEventListener('ocean-result-closed', clear);
    window.addEventListener('ocean-result-tab', event => { if (event.detail !== 'clim') clear(); });
    window.addEventListener('ocean-load-state', () => {
      if (record && !OceanPublicRead.sameSource(record.from, OceanPublicRead.source())) clear();
    });
    window.addEventListener('offline', clear);
    updateDraft();
    return {unavailable};
  }
  window.OceanEnvironmentCatalog=Object.freeze({owner,publicPanel});
})();
