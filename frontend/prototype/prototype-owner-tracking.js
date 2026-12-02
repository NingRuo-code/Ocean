/* Registered short-window tracking within the existing same-origin owner session. */
(function () {
  const purpose = 'short_window_front_tracking';
  const digest = /^sha256:[0-9a-f]{64}$/;
  const runId = /^[0-9a-f]{32}$/;
  function validRequest(value) {
    return value?.purpose === purpose && /^2024-08-\d{2}$/.test(value.observation_date) &&
      Number.isInteger(value.days) && value.days >= 1 && value.days <= 7 &&
      Number.isFinite(value.longitude) && Number.isFinite(value.latitude) && [10,20,30].includes(value.radius_km) &&
      digest.test(value.input_version) && typeof value.method_version === 'string' && value.method_version.length > 0;
  }
  function describe(request) {
    return request.observation_date+' 起 '+request.days+' 日 · '+request.longitude+'°E、'+request.latitude+'°N · '+request.radius_km+' km';
  }
  function matches(a,b) {
    return validRequest(a) && Object.keys(a).length === Object.keys(b).length &&
      Object.keys(a).every(key => a[key] === b[key]);
  }
  function archived(source, request) {
    return source?.source_id === 'zenodo_front_location' && source.record === 20356239 &&
      source.license === 'CC BY 4.0' && digest.test(source.source_version) &&
      source.date_basis === 'archive_member_name' && source.observation_time_verified === false &&
      Array.isArray(source.members) && source.members.length === request.days &&
      source.members.every((member,i) => {
        const day = new Date(Date.parse(request.observation_date+'T00:00:00Z') + i*86400000).toISOString().slice(0,10);
        return member.date === day && (member.state === 'verified' ? digest.test(member.sha256) :
          member.state === 'missing' && member.sha256 === null);
      });
  }
  function paragraph(parent,text) {
    const item = document.createElement('p');
    item.textContent = text;
    parent.append(item);
  }

  function renderTrackLayer(box, tracking, bounds) {
    const features = collection => collection?.type === 'FeatureCollection' && Array.isArray(collection.features)
      ? collection.features : [];
    const [west,south,east,north] = bounds;
    if (east <= west || north <= south) {
      paragraph(box, '读取边界无效，短窗轨迹图层暂不可用。');
      return;
    }
    const steps = new Map(tracking.steps.map((step,index) => [step.date,{step,index}]));
    const points = new Map();
    for (const feature of features(tracking.layers?.track_points)) {
      const day = feature?.properties?.date;
      const {step,index} = steps.get(day) ?? {};
      const coordinates = feature?.geometry?.coordinates;
      if (feature?.geometry?.type !== 'Point' || !Number.isInteger(step?.segment_id) ||
          step.segment_id < 1 || step.segment_id !== feature.properties.segment_id ||
          !Array.isArray(coordinates) || coordinates.length !== 2 ||
          coordinates[0] !== step.centroid_longitude || coordinates[1] !== step.centroid_latitude ||
          !(coordinates[0] >= west && coordinates[0] <= east && coordinates[1] >= south && coordinates[1] <= north)) continue;
      points.set(day,{coordinates,step,index});
    }
    if (!points.size) {
      paragraph(box, '短窗轨迹图层：没有可绘制的锋面节点。');
      return;
    }

    const namespace = 'http://www.w3.org/2000/svg';
    const svg = (tag,attrs) => {
      const node = document.createElementNS(namespace,tag);
      for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
      return node;
    };
    const width = 320, height = 200, margin = 15;
    // Fit the local read window and preserve its approximate east/north aspect ratio.
    const cos = Math.cos((north+south)*Math.PI/360);
    const scale = Math.min((width-2*margin)/((east-west)*cos),(height-2*margin)/(north-south));
    const project = ([lon,lat]) => [width/2+(lon-(west+east)/2)*cos*scale,
      height/2-(lat-(south+north)/2)*scale];
    const colors = ['#56b4e9','#e69f00','#009e73','#f0e442','#cc79a7','#d55e00','#fff'];
    const color = segment => colors[(segment-1)%colors.length];
    const chart = svg('svg',{viewBox:`0 0 ${width} ${height}`,width:'100%',height,role:'img',
      'aria-label':'短窗轨迹图层','data-tracking-layer':'true'});
    chart.append(svg('rect',{width,height,rx:8,fill:'#102537'}));
    const drawn = new Set();
    for (const feature of features(tracking.layers?.track_lines)) {
      const {from_date:from,to_date:to,segment_id:segment,distance_km:distance} = feature?.properties ?? {};
      const start = points.get(from), end = points.get(to);
      if (feature?.geometry?.type !== 'LineString' || !start || !end ||
          end.index !== start.index+1 || start.step.segment_id !== segment || end.step.segment_id !== segment ||
          !Number.isFinite(distance) || distance < 0 || distance !== end.step.distance_from_previous_km ||
          drawn.has(to)) continue;
      const lineCoordinates = feature.geometry.coordinates;
      if (!Array.isArray(lineCoordinates) || lineCoordinates.length !== 2 ||
          ![start,end].every(({coordinates},i) => Array.isArray(lineCoordinates[i]) &&
            lineCoordinates[i].length === 2 && coordinates.every((value,j) => value === lineCoordinates[i][j]))) continue;
      const [x1,y1] = project(start.coordinates), [x2,y2] = project(end.coordinates);
      const attrs = {'data-from-date':from,'data-to-date':to,'data-segment':segment,
        stroke:color(segment),'stroke-width':2.5};
      const shape = distance === 0 ? svg('circle',{...attrs,cx:x2,cy:y2,r:8,fill:'none'}) :
        svg('line',{...attrs,x1,y1,x2,y2,'stroke-linecap':'round'});
      const title = svg('title',{});
      title.textContent = from+' 至 '+to+'，第 '+segment+' 段，'+distance+' km';
      shape.append(title);
      chart.append(shape);
      drawn.add(to);
    }
    for (const [day,{coordinates,step}] of points) {
      const [cx,cy] = project(coordinates);
      const mark = svg('circle',{cx,cy,r:4.5,fill:color(step.segment_id),stroke:'#102537',
        'stroke-width':1.5,'data-date':day,'data-segment':step.segment_id});
      const title = svg('title',{});
      title.textContent = day+'，第 '+step.segment_id+' 段';
      mark.append(title);
      chart.append(mark);
    }
    paragraph(box,'短窗轨迹图层 · '+points.size+' 个锋面节点 · '+drawn.size+
      ' 条段内连线。圆环表示匹配的相邻日位移为 0 km。');
    box.append(chart);
  }

  const reviewLabels = {
    query_anchor: '初始锚定', query_anchor_after_gap: '缺口后重新锚定',
    possible_association: '段内可能关联', ambiguous: '候选歧义',
    insufficient_evidence: '匹配证据不足', no_eligible_candidate: '无合格候选，重新锚定',
    missing_file: '缺少观测文件', read_failed: '读取失败',
    no_candidate: '有观测，未检测到锋面对象', no_observation: '圆内无有效观测',
  };

  function appendReviewObject(parent, label, object) {
    if (!object) return;
    const read = value => Number.isFinite(value) ? String(value) : '未知';
    const text = (Array.isArray(object.bbox) ? object.bbox.join('、') : '未知');
    paragraph(parent,label+' '+object.date+' · 局部 '+object.front_id+' · '+read(object.pixel_count)+
      ' 像元 · 长度代理 '+read(object.length_km)+' km · bbox '+text+'。');
    const identity = document.createElement('small');
    identity.style.overflowWrap = 'anywhere';
    identity.textContent = '对象 '+object.id+' · '+object.source_id+' · 源版本 '+object.source_version+
      ' · 原档 '+object.member_sha256+' · 裁切 '+object.crop_id+' · 提取 '+object.extraction_version+
      ' · 匹配 '+object.method_version+'。';
    parent.append(identity);
  }

  function renderCandidateReview(box, review, tracking, request, sources, supportByDate) {
    if (review == null) {
      paragraph(box,'此冻结记录未保存逐候选证据，保留原有轨迹和逐日结果。');
      return;
    }
    const policy = review.policy, rows = review.days;
    const read = value => Number.isFinite(value) ? String(value) : '未知';
    const counts = value => Number.isSafeInteger(value) && value >= 0;
    function validObject(object, index) {
      const member = sources.members[index];
      return object && digest.test(object.id) && object.date === member.date &&
        object.member_sha256 === member.sha256 && digest.test(object.member_sha256) &&
        object.source_id === sources.source_id && object.source_version === sources.source_version &&
        object.method_version === request.method_version && digest.test(object.crop_id) &&
        typeof object.extraction_version === 'string' && /^\d{8}-F\d{3,}$/.test(object.front_id);
    }
    if (review.schema_version !== 'ocean-tracking-candidate-review/v1' ||
        policy?.method_version !== request.method_version || !Number.isFinite(policy.match_distance_km) ||
        !Number.isFinite(policy.ambiguity_margin) || !Number.isSafeInteger(policy.candidate_limit) ||
        !['distance','shape','bbox'].every(key => Number.isFinite(policy.weights?.[key])) ||
        policy.candidate_limit < 1 || policy.candidate_limit > 10 ||
        !Array.isArray(rows) || rows.length !== tracking.steps.length ||
        !rows.every((row,index) => row?.date === tracking.steps[index].date && Object.hasOwn(reviewLabels,row.state) &&
          counts(row.candidate_count) && counts(row.eligible_count) && row.eligible_count <= row.candidate_count &&
          counts(row.unscored_eligible_count) && row.unscored_eligible_count <= row.eligible_count &&
          Array.isArray(row.candidates) && row.candidates.length === Math.min(row.candidate_count,policy.candidate_limit) &&
          (row.object === null || validObject(row.object,index)) &&
          (row.previous === null || index > 0 && validObject(row.previous,index-1)) &&
          row.candidates.every(entry => validObject(entry?.object,index) &&
            Number.isFinite(entry.distance_km) && typeof entry.within_threshold === 'boolean'))) {
      paragraph(box,'逐候选证据暂不可核验。');
      return;
    }
    const section = document.createElement('section');
    section.setAttribute('data-candidate-review','true');
    const heading = document.createElement('h4');
    heading.textContent = '短窗候选与匹配依据';
    section.append(heading);
    paragraph(section,'质心门槛 '+policy.match_distance_km+' km，分差保留六位小数，不超过 '+policy.ambiguity_margin+
      ' 标为歧义。排序权重为距离 '+policy.weights.distance+'、尺度 '+policy.weights.shape+
      '、bbox 重叠 '+policy.weights.bbox+'。分值不能作为身份概率。');
    paragraph(section,'图中连线表示段内可能关联。局部 F 编号随日期、裁切和分辨率变化。'+
      '长度来自格点尺度估算，bbox 来自格心推导，圆外未知。人工核对不改写此记录或固定区事件。');
    for (const row of rows) {
      const details = document.createElement('details');
      details.setAttribute('data-review-date',row.date);
      details.setAttribute('data-review-state',row.state);
      const summary = document.createElement('summary');
      summary.textContent = row.date+' · '+reviewLabels[row.state]+' · '+row.candidate_count+
        ' 个跨日候选，'+row.eligible_count+' 个在距离门槛内';
      details.append(summary);
      const spacing = supportByDate?.[row.date]?.read_grid_spacing_deg;
      if (row.object) {
        const degrees = value => Number.isFinite(value) ? Number(value.toFixed(6))+'°' : '未知';
        paragraph(details,'经度格距 '+degrees(spacing?.[0])+'，纬度格距 '+degrees(spacing?.[1])+'。');
      }
      if (row.candidates.length < row.candidate_count)
        paragraph(details,'显示排序前 '+row.candidates.length+' 项，共 '+row.candidate_count+' 项。');
      if (row.previous) {
        paragraph(details,'前两项可评分的门槛内候选分差 '+read(row.score_gap)+'。'+
          (row.fully_observed === false ? '至少一日圆内有效格心未覆盖全部。' : '')+
          (row.unscored_eligible_count ? row.unscored_eligible_count+' 个门槛内候选缺少评分代理。' : ''));
        appendReviewObject(details,'前一日比较对象',row.previous);
      }
      appendReviewObject(details,row.state === 'possible_association' ? '本日关联对象' : '本日锚点',row.object);
      if (row.candidates.length) {
        const list = document.createElement('ol');
        for (const candidate of row.candidates) {
          const item = document.createElement('li');
          appendReviewObject(item,'候选',candidate.object);
          paragraph(item,'质心距离 '+read(candidate.distance_km)+' km（'+
            (candidate.within_threshold ? '门槛内' : '超过门槛')+'） · 长度相似 '+read(candidate.length_similarity)+
            ' · 像元相似 '+read(candidate.pixel_similarity)+' · bbox 重叠 '+read(candidate.bbox_overlap_ratio)+
            ' · 排序分 '+read(candidate.score)+'。');
          list.append(item);
        }
        details.append(list);
      }
      section.append(details);
    }
    box.append(section);
  }

  function render(box, record, request, expected={}) {
    if (record?.schema_version !== 'ocean-owner-front-tracking-run/v1' || !runId.test(record.id) ||
        !runId.test(record.intent_id) || !digest.test(record.record_id) || !matches(request,record.request || {}) ||
        record.input_sha256 !== request.input_version ||
        Object.entries(expected).some(([key,value]) => record[key] !== value)) throw Error('contract');
    const result = record.result;
    if (record.state === 'failed' && result === null) {
      box.replaceChildren();
      paragraph(box,(record.failure_reason === 'execution_evidence_changed' ?
        '计算期间登记资料或许可已变化，未发布追踪结果。' : '短窗计算失败。')+'任务 '+record.id+'。');
      return;
    }
    const tracking = result?.tracking;
    if (record.state !== 'completed' || result?.research_ready !== false ||
        result.evidence_kind !== 'registered_exploratory_front' || !digest.test(result.result_id) ||
        result.input_sha256 !== request.input_version || result.algorithm_version !== request.method_version ||
        !matches(request,result.parameters || {}) || !archived(result.source, request) ||
        result.geometry?.radius_km !== request.radius_km || !Array.isArray(result.geometry.read_bbox) ||
        result.geometry.read_bbox.length !== 4 || !result.geometry.read_bbox.every(Number.isFinite) ||
        !Array.isArray(tracking?.steps) || tracking.steps.length !== request.days ||
        !tracking.steps.every((step,index) => typeof step.status === 'string' && step.date === result.source.members[index].date &&
          (step.segment_id === null || Number.isInteger(step.segment_id)) &&
          (step.distance_from_previous_km === null || Number.isFinite(step.distance_from_previous_km)))) throw Error('contract');
    box.replaceChildren();
    paragraph(box,describe(request)+'。'+tracking.status+'。');
    paragraph(box,'段内相邻日位移合计 '+(tracking.cumulative_displacement_km === null ? '未知' : tracking.cumulative_displacement_km+' km')+'。');
    renderTrackLayer(box,tracking,result.geometry.read_bbox);
    for (const [index,step] of tracking.steps.entries()) {
      const read = result.read_support_by_date?.[step.date];
      const support = read ? '，圆内有效格心 '+read.valid_grid_centres+'/'+read.inside_grid_centres+
        '，读取 '+read.read_shape.join('×')+' 格，格心边界 '+(read.read_grid_centres_bbox?.join('、') ?? '未知') : '';
      const member=result.source.members[index];
      paragraph(box,step.date+' · '+(step.segment_id === null ? '' : '第 '+step.segment_id+' 段 · ')+step.status+
        '，距前一日 '+(step.distance_from_previous_km === null ? '未知' : step.distance_from_previous_km+' km')+support+
        '。归档成员 '+(member.sha256 ?? '缺失')+'。');
    }
    renderCandidateReview(box,result.candidate_review,tracking,request,result.source,result.read_support_by_date);
    paragraph(box,'归档名义日期，物理观测时刻待核。来源 '+result.source.source_id+' · '+result.source.license+' · '+result.source.citation+
      '，来源版本 '+result.source.source_version+'。');
    paragraph(box,'格心探索。读取边界 '+result.geometry.read_bbox.join('、')+'；算法 '+result.algorithm_version+'。');
    paragraph(box,'输入 '+record.input_sha256+' · 任务 '+record.id+' · 结果 '+result.result_id);
  }

  function create({root, canRead, request, lock}) {
    const panel = document.createElement('details');
    panel.id = 'ownerTracking';
    panel.innerHTML = '<summary>固定公里圆短窗锋面追踪</summary><form class="monthly-actions">'+
      '<label>归档起始日<input name="observation_date" type="date" min="2024-08-01" max="2024-08-31" value="2024-08-05" required></label>'+
      '<label>天数<input name="days" type="number" min="1" max="7" value="3" required></label>'+
      '<label>经度<input name="longitude" type="number" step="any" min="120" max="128" value="123" required></label>'+
      '<label>纬度<input name="latitude" type="number" step="any" min="27" max="34" value="30" required></label>'+
      '<label>半径（km）<select name="radius_km"><option>10</option><option>20</option><option selected>30</option></select></label>'+
      '<button type="submit" id="ownerTrackingPrepare">核对归档窗口</button></form>'+
      '<button type="button" id="ownerTrackingSubmit" disabled>明确提交短窗追踪</button>'+
      '<p id="ownerTrackingStatus" role="status"></p><div id="ownerTrackingResult"></div>';
    root.append(panel);
    const form = panel.querySelector('form'), prepare = panel.querySelector('#ownerTrackingPrepare');
    const submit = panel.querySelector('#ownerTrackingSubmit'), status = panel.querySelector('#ownerTrackingStatus');
    const box = panel.querySelector('#ownerTrackingResult');
    let prepared = null, pending = null, active = null;
    function sync() {
      prepare.disabled = !canRead() || Boolean(active);
      submit.disabled = !canRead() || !prepared || Boolean(active);
    }
    function stop() {active?.abort(); active=null; sync();}
    function invalidate() {
      prepared=null; pending=null; stop(); box.replaceChildren(); status.textContent='';
    }
    function clear() {invalidate(); form.reset();}
    async function perform(work) {
      if (!canRead() || active || !panel.open) return;
      const controller = new AbortController();
      active=controller; sync();
      try {
        const done=await work(AbortSignal.any([controller.signal,AbortSignal.timeout(30000)]));
        if (active === controller && canRead() && panel.open) done();
      } catch(error) {
        if(active !== controller)return;
        if (['http_401','http_403','source_changed'].includes(error.message)) {lock();return;}
        if (error.message==='http_409' || error.message==='http_422') {
          pending=null; prepared=null; status.textContent='登记资料或条件已变化，请重新核对。';
        } else status.textContent=pending?'提交状态待核，可重发同一意图或在任务历史回读。':'归档或服务暂不可核验。';
      } finally {if(active===controller){active=null;sync();}}
    }
    form.oninput=invalidate;
    form.onsubmit=event=>{
      event.preventDefault();
      if(!form.reportValidity())return;
      const draft=Object.fromEntries(new FormData(form));
      for(const key of ['days','longitude','latitude','radius_km'])draft[key]=Number(draft[key]);
      invalidate(); status.textContent='正在核对归档窗口。';
      perform(async signal=>{
        const options=await request('/tracking-options','POST',draft,signal);
        if(options?.schema_version!=='ocean-owner-tracking-options/v1'||!validRequest(options.request)||!archived(options.source,options.request)||
            options.input_sha256!==options.request.input_version||
            Object.entries(draft).some(([key,value])=>options.request[key]!==value))throw Error('contract');
        return ()=>{prepared=options;status.textContent=describe(prepared.request)+'。归档 '+options.source.record+
          ' · '+options.source.license+' · '+options.input_sha256+'。等待明确提交。';};
      });
    };
    submit.onclick=()=>perform(async signal=>{
      pending ??= {intent_id:crypto.randomUUID().replaceAll('-',''), input_sha256:prepared.input_sha256, request:prepared.request};
      const body=pending;
      status.textContent='正在提交短窗追踪。';
      const record=await request('','POST',body,signal);
      return ()=>{render(box,record,body.request,{intent_id:body.intent_id});pending=null;prepared=null;
        status.textContent='已读取本人任务终态，可从任务历史再次查看。';};
    });
    panel.addEventListener('toggle',()=>{if(!panel.open)stop();});
    return {sync, clear, stop};
  }
  window.OceanOwnerTracking = {purpose,validRequest,describe,render,create};
})();
