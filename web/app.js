'use strict';
const $ = (s) => document.querySelector(s);
const T = () => window.BUHENG_THEMES.byId[window.BUHENG_THEMES.current()].vars;
const api = async (path, opts={}) => {
  const method = (opts.method || 'GET').toUpperCase();
  let url = path;
  if(method === 'GET') url += (url.includes('?') ? '&' : '?') + '_=' + Date.now();
  const r = await fetch(url, {cache:'no-store', ...opts, headers:{'Content-Type':'application/json', ...(opts.headers||{})}});
  return r.json();
};
let curTab = 'regular';
const esc = (s) => String(s??'').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function msg(text, ok=true, sticky=false){ $('#msg').innerHTML = `<div class="msg ${ok?'ok':'err'}">${esc(text)}</div>`; if(!sticky) setTimeout(()=>$('#msg').innerHTML='', 6000); }
let raceMsgTimer = null;
// 比赛相关提示：固定显示在常规训练页月历/添加比赛三栏下方
function raceMsg(text, ok=true){
  const host = $('#raceMsg'); if(!host) return;
  if(raceMsgTimer){ clearTimeout(raceMsgTimer); raceMsgTimer = null; }
  if(!text){ host.innerHTML=''; return; }
  host.innerHTML = `<div class="msg ${ok?'ok':'err'}">${esc(text)}</div>`;
  raceMsgTimer = setTimeout(()=>{ host.innerHTML=''; raceMsgTimer = null; }, 6000);
}

// ---------- tabs ----------
document.querySelectorAll('.tab').forEach(t => t.onclick = () => {
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); $('#p-'+t.dataset.p).classList.add('active');
  curTab = t.dataset.p === 'goal' ? 'goal' : (t.dataset.p === 'regular' ? 'regular' : t.dataset.p);
  if(t.dataset.p==='overview') loadOverview();
  if(t.dataset.p==='tracks'){ loadTracks(); initTrackMap(); }
  if(t.dataset.p==='rpe') loadRpe();
  if(t.dataset.p==='cycle') loadCycle();
  if(t.dataset.p==='goal') loadGoal();
  if(t.dataset.p==='history') loadHistory();
  if(t.dataset.p==='body') { loadBody(); loadShoes(); loadPace(); }
});

// ---------- 手表同步（佳明 → 本机：活动/轨迹/总览/静息心率） ----------
let syncing = false;
let bodyRhrAuto = true;
function fmtSyncTime(iso){ return String(iso||'').slice(5,16).replace('T',' '); }
function syncStateText(st){
  if(!st || !st.synced_at) return '尚未同步过手表';
  if(!st.ok) return `上次同步失败（${fmtSyncTime(st.synced_at)}）：${st.error||'未知错误'}`;
  let s = `上次同步 ${fmtSyncTime(st.synced_at)} · 新增活动 ${st.new_activities??0} 条`;
  if(st.new_tracks) s += `（轨迹 ${st.new_tracks} 条）`;
  if(st.failed_tracks && st.failed_tracks.length) s += ` · ${st.failed_tracks.length} 条轨迹失败`;
  if(st.resting_hr!=null) s += ` · 静息心率 ${st.resting_hr} bpm`;
  return s;
}
async function refreshSyncStatus(){
  try{
    const r = await api('/api/sync/garmin');
    const st = r.last || {};
    const txt = (r.configured === false) ? '未配置佳明凭据（config/garmin）' : syncStateText(st);
    const bad = (r.configured === false) || !!(st && st.synced_at && !st.ok);
    ['#syncState','#bodySyncState'].forEach(sel=>{
      const el = $(sel); if(!el) return;
      el.textContent = txt; el.classList.toggle('err', bad);
    });
  }catch(e){
    const el = $('#syncState'); if(el){ el.textContent = '同步状态读取失败'; el.classList.add('err'); }
  }
}
async function syncGarmin(){
  if(syncing) return;
  syncing = true;
  const btns = ['#syncGarminBtn','#bodySyncBtn'].map(s=>$(s)).filter(Boolean);
  const labels = btns.map(b=>b.textContent);
  btns.forEach(b=>{ b.disabled = true; b.textContent = '同步中…'; });
  const slowTimer = setTimeout(()=>{ btns.forEach(b=>{ if(b.disabled) b.textContent = '同步中（佳明接口响应较慢，请稍候）…'; }); }, 10000);
  try{
    const r = await api('/api/sync/garmin', {method:'POST', body:'{}'});
    if(!r || r.ok !== true) throw new Error((r && r.error) || '同步失败');
    let t = `已同步：新增活动 ${r.new_activities??0} 条`;
    if(r.new_tracks) t += `，导出轨迹 ${r.new_tracks} 条`;
    if(r.resting_hr!=null) t += `，近 ${r.rhr_days} 天静息心率均值 ${r.resting_hr} bpm`;
    if(r.failed_tracks && r.failed_tracks.length) t += `；${r.failed_tracks.length} 条轨迹未导出（${r.failed_tracks.map(x=>x.reason).join('、')}）`;
    if(r.warnings && r.warnings.length) t += `；${r.warnings.join('；')}`;
    msg(t + `（用时 ${r.duration_s}s）`, true, false);
    await Promise.all([refreshStatus(), loadBody()]);
    if(curTab === 'tracks') await loadTracks();
    if(curTab === 'overview') await loadOverview();
    await refreshSyncStatus();
    if(typeof refreshOnboard === 'function') await refreshOnboard();
  }catch(e){
    const m = (e && (e.error || e.message)) ? (e.error || e.message) : '未知错误';
    msg('同步失败：' + m, false, true);
    await refreshSyncStatus();
  }finally{
    clearTimeout(slowTimer);
    syncing = false;
    btns.forEach((b,i)=>{ b.disabled = false; b.textContent = labels[i]; });
  }
}

async function refreshStatus(){
  const s = await api('/api/status');
  $('#status').innerHTML = `模型：${esc(s.model||'未配置')}　|　LLM：${s.llm_configured?'已配置':'<b style="color:var(--danger)">未配置</b>'}　|　常规计划：${s.plan_exists?'有':'无'}　|　目标计划：${s.goal_exists?'有':'无'}　|　今日阶段：${esc(s.cycle_phase||'—')}${s.cycle_day?`（第${s.cycle_day}天）`:''}　|　今天：${s.today}`;
  return s;
}

// ---------- 通用：渲染 7 天课表 ----------
// 队训名称精简：队伍内训（…）→ 内训（…）
function shortTeamName(name){
  return String(name||'队伍训练').replace(/^队伍/,'');
}
// 后台规则话术不展示到前台；只保留与当天训练/休息相关的判定理由
function cleanReason(txt){
  let t = String(txt||'').trim();
  if(!t) return '';
  // 旧数据里的后台话术（固定活动/不计数/不计入等）一律不展示，避免出现与"队训日照常排课"矛盾的说法
  if(/固定活动|不计入本周计划训练天数|不计入每周\s*N\s*天|不计数|不占训练次数|不占用日期/.test(t)){
    return '';
  }
  // 队训话术去括号套括号：周X有队训（队伍内训（跑步能力/室内核心））→ 周X有队训（内训，跑步能力/室内核心）
  t = t.replace(/(周[一二三四五六日]有队训（)队伍(内训|外训)（([^）]+)））/g, '$1$2，$3）');
  return t;
}
// 计划页「项目」分类 → 主题变量 --plan-<key>
const PLAN_FOCUS_KEYS = [['恢复','recovery'],['有氧','aerobic'],['质量','quality'],['爬升','climb'],['耐力','endurance'],['力量','strength'],['休息','rest']];
function planKeyOf(d, focusText, isRace, isRest){
  if(isRace) return 'race';
  if(isRest) return 'rest';
  const raw = String(((d && d.focus) || '') + ' ' + (focusText || ''));
  for(const [kw, key] of PLAN_FOCUS_KEYS){ if(raw.includes(kw)) return key; }
  return 'other';
}
function renderDays(days, opts={}){
  const editable = !!opts.editable;
  const todayIso = localISO(new Date());
  return (days||[]).map(d=>{
    // 已过日期：不排训练（历史页只看已保存的计划记录，不按今天重判）
    const isPast = !!d.past || (!opts.history && d.date && d.date < todayIso);
    if(isPast){
      const wd = d.weekday ? ` ${esc(d.weekday)}` : '';
      return `<div class="day past">
        <h3><span>${esc(d.date)}${wd} · Day ${esc(d.day)}</span><span class="badge-set"><span class="badge rest">已过</span></span></h3>
        <div class="rationale">已过日期，不再安排训练</div>
      </div>`;
    }
    const hasStr = !!(d.strength && d.strength.length);
    let track = d.track||'无';
    if(track==='无' && hasStr) track = '力量';
    const bcls = track==='路跑'?'road':track==='越野'?'trail':track==='力量'?'strbadge':'rest';
    const s = d.session;
    const isRace = !!d.race;
    const isRest = !s && !hasStr && !isRace;
    // 没有计划训练的日子，焦点徽标统一显示"休息"（不显示队伍内训等后台说明）
    const focusText = isRace ? '比赛' : (isRest ? '休息' : (String(d.focus||'').replace(/（[^）]*不计数[^）]*）/g,'').trim() || '训练'));
    let sess = isRace ? '' : (hasStr ? '<div class="rationale">力量训练日（不安排跑步）</div>' : '<div class="rationale">休息日</div>');
    if(s){
      const segs = (s.segments||[]).map(g=>{
        const reps = parseInt(g.reps||0);
        if(reps > 1){
          const work = g.phase === 'strides' ? `${reps}×${esc(g.min)}min 快跑` : `${reps}×${esc(g.min)}min`;
          const rest = g.rest_min!=null ? ` ｜ 组间 ${esc(g.rest_min)}min ${esc(g.rest_pace||'')}` : '';
          const ph = g.phase === 'strides' ? '加速跑' : '间歇';
          return `<div class="seg int"><span class="ph">${ph}</span><span class="dt"><b>${work}</b> @ ${esc(g.pace||'—')} · ${esc(g.hr||'—')}${rest}</span><span class="note">${esc(g.note||'')}</span></div>`;
        }
        return `<div class="seg"><span class="ph">${esc(g.phase)}</span><span class="dt">${esc(g.min)}min · ${esc(g.pace||'—')} · ${esc(g.hr||'—')}</span><span class="note">${esc(g.note||'')}</span></div>`;
      }).join('');
      let eg = s.elevation, el = s.descent;
      if(eg && typeof eg==='object'){ el = (el??eg.loss_m??eg.loss??null); eg = (eg.gain_m??eg.gain??null); }
      const ep = [];
      if(eg!=null && Number(eg)>0) ep.push(`爬升 ${Math.round(eg)}m`);
      if(el!=null && Number(el)>0) ep.push(`下降 ${Math.round(el)}m`);
      const elev = ep.length ? ' · ' + ep.join(' · ') : '';
      sess = `<div class="focus">${esc(s.title||'')} · 合计 ${esc(s.total_min)}min${elev}</div>${segs}`;
    }
    let str = '';
    if(hasStr){
      str = `<div class="str"><b>力量训练</b> <small>${d.strength.length} 个动作</small>` + d.strength.map(e=>`<div class="ex">· ${esc(e.name)} <small>[${esc(e.equip)}] ${esc(e.sets)} — ${esc(e.cue)}</small></div>`).join('') + `</div>`;
    }
    const ctrl = editable && s ? `<div class="ctrl"><label>可用时长 <input type="number" min="0" value="${esc(s.total_min)}" data-date="${esc(d.date)}" class="avail"></label>分钟 <label><input type="checkbox" data-date="${esc(d.date)}" class="skip"> 跳过改休息</label></div>` : '';
    const wd = d.weekday ? ` ${esc(d.weekday)}` : '';
    const teamBadge = d.external ? `<span class="badge proj fx-team">队训</span>` : '';
    const teamNote = d.external ? `<div class="rationale">${esc(shortTeamName(d.external_name||d.focus||''))}</div>` : '';
    const raceDayTxt = (isRace && d.race_day_total && d.race_day_total > 1) ? `（多日赛 第 ${d.race_day_index||1}/${d.race_day_total} 个比赛日）` : '';
    const raceNote = isRace ? `<div class="rationale"><b>比赛${raceDayTxt}：</b>${esc(d.race_event||'')}${d.race_location?` · ${esc(d.race_location)}`:''}</div>` : '';
    const reason = cleanReason(d.rationale);
    const reasonLine = reason ? `<div class="rationale">理由：${esc(reason)}</div>` : '';
    const projKey = planKeyOf(d, focusText, isRace, isRest);
    return `<div class="day ${isRest?'rest':''}">
      <h3><span>${esc(d.date)}${wd} · Day ${esc(d.day)}</span><span class="badge-set"><span class="badge track ${bcls}">${esc(track)}</span><span class="badge proj fx-${projKey}">${esc(focusText)}</span>${teamBadge}</span></h3>
      ${sess}${str}
      ${raceNote}
      ${teamNote}
      ${reasonLine}
      ${ctrl}
    </div>`;
  }).join('');
}

// ---------- 周总结卡片（第 8 格） ----------
const reviewDrafts = {};
const reviewTimers = {};
function weekKey(days, prefix){
  const ds = (days||[]).map(d=>d.date).filter(Boolean).sort();
  const base = ds.length ? new Date(ds[0]+'T00:00:00') : new Date();
  const offset = (base.getDay()+6)%7;
  base.setDate(base.getDate()-offset);
  const s = `${base.getFullYear()}-${String(base.getMonth()+1).padStart(2,'0')}-${String(base.getDate()).padStart(2,'0')}`;
  return prefix + ':' + s;
}
function isQualityDay(d){
  const s = d && d.session;
  if(!s) return false;
  return (s.segments||[]).some(g => (parseInt(g.reps||0)>1) || ['interval','strides','threshold','vo2','tempo','hill','fartlek'].includes(g.phase));
}
function briefPlan(days){
  const active = (days||[]).filter(d=>d.session || (d.strength&&d.strength.length));
  if(!active.length) return '本周全休';
  const parts = active.map(d=>{
    const date = (d.date||'').slice(5).replace('-','/');
    let title = d.session ? (d.session.title||d.focus||'训练') : '力量';
    title = String(title).replace(/[（(].*$/,'').trim().slice(0,16);
    return `${date} ${title}`;
  });
  return `${active.length} 个训练日：${parts.join('、')}｜其余休息`;
}
function weekSummaryHtml(plan, days, key){
  const list = days||[];
  const train = list.filter(d=>d.session || (d.strength&&d.strength.length));
  const mins = train.reduce((n,d)=>n+(parseInt((d.session&&d.session.total_min)||0)||0),0);
  const quality = list.filter(isQualityDay).length;
  const road = list.filter(d=>d.track==='路跑').length, trail = list.filter(d=>d.track==='越野').length;
  const bits = [];
  bits.push(`<b>本周要点</b>：${esc(briefPlan(days))}`);
  if(plan.goal) bits.push(`<b>目标</b>：${esc(plan.goal)}${plan.goal_date?`（${esc(plan.goal_date)}）`:''}${plan.total_weeks?` · 共 ${esc(plan.total_weeks)} 周`:''}`);
  if(plan.pace_basis) bits.push(`<b>配速基准</b>：easy ${esc(plan.pace_basis.easy||'—')} · tempo ${esc(plan.pace_basis.tempo||'—')}`);
  if(!bits.length) bits.push('（本周计划暂无说明）');
  return `<div class="day week-summary">
    <h3><span>周总结</span><span class="badge focus">${esc((list[0]&&list[0].date)||'')} 起</span></h3>
    <div class="ws-stats"><span class="badge road">训练 ${train.length} 天</span><span class="badge focus">合计 ${mins} 分钟</span><span class="badge trail">质量课 ${quality} 次</span><span class="badge rest">路跑 ${road} · 越野 ${trail}</span></div>
    <div class="ws-body">${bits.join('<br>')}</div>
    <div class="ws-list" id="wsl_${esc(key).replace(/[^a-zA-Z0-9:_-]/g,'_')}"></div>
    <div class="ws-new">
      <label class="ws-date-label">日期 <input type="date" class="ws-date" value="${localISO(new Date())}"></label>
      <textarea id="ws_${esc(key).replace(/[^a-zA-Z0-9:_-]/g,'_')}" placeholder="评价本周训练或本次训练：哪里顺、哪里累、疼痛/疲劳、下次要调整什么…"></textarea>
    </div>
    <div class="ws-foot"><span class="ws-state">填写后自动保存</span><button class="ghost mini ws-save">保存评价</button></div>
  </div>`;
}
function fmtReviewDate(d){
  const s = String(d||'');
  const m = s.match(/(\d{4})-(\d{2})-(\d{2})/);
  if(!m) return s;
  // 非今年时带上年份，跨年回看不会分不清是哪一年
  return m[1] === String(new Date().getFullYear()) ? `${m[2]}/${m[3]}` : `${m[1]}/${m[2]}/${m[3]}`;
}
function renderReviewList(box, items, key){
  const list = box.querySelector('.ws-list');
  if(!list) return;
  if(!items || !items.length){ list.innerHTML = ''; return; }
  list.innerHTML = '<div class="ws-list-title">已保存评价</div>' + items.map((it,i)=>{
    const date = fmtReviewDate(it.date);
    const editing = reviewDrafts['edit:'+key] === i;
    if(editing){
      return `<div class="ws-item ws-edit"><input type="date" class="we-date" value="${esc(it.date||'')}"><input type="text" class="we-text" value="${esc(it.text||'')}"><button class="mini we-ok">保存</button><button class="mini ghost we-cancel">取消</button></div>`;
    }
    return `<div class="ws-item"><span class="ws-item-date">${esc(date)}：</span><span class="ws-item-text">${esc(it.text||'')}</span><span class="ws-item-ops"><button class="mini ghost we-edit" data-i="${i}">改</button><button class="mini ghost we-del" data-i="${i}">删</button></span></div>`;
  }).join('');
}
async function loadReview(hostSel, key){
  const box = $(hostSel+' .week-summary');
  if(!box) return;
  const r = await api('/api/review?key='+encodeURIComponent(key));
  renderReviewList(box, r.items||[], key);
}
function bindReview(hostSel, key){
  const box = $(hostSel+' .week-summary');
  if(!box) return;
  const ta = box.querySelector('textarea'), dateEl = box.querySelector('.ws-date');
  const st = box.querySelector('.ws-state'), btn = box.querySelector('.ws-save');
  const add = async () => {
    const text = ta.value.trim();
    if(!text){ st.textContent = '请先填写评价内容'; return; }
    const date = dateEl ? dateEl.value : '';
    const r = await api('/api/review', {method:'POST', body:JSON.stringify({key, action:'add', text, date})});
    if(r.ok){ ta.value=''; st.textContent = '已保存 '+r.updated_at.slice(0,16).replace('T',' '); renderReviewList(box, r.items||[], key); }
    else st.textContent = '保存失败，请重试';
  };
  btn.onclick = () => { clearTimeout(reviewTimers[key]); add(); };
  ta.oninput = () => { reviewDrafts[key] = ta.value; };
  // 列表内：删除 / 编辑 / 保存编辑 / 取消
  box.querySelector('.ws-list').onclick = async (e) => {
    const t = e.target;
    if(t.classList.contains('we-del')){
      const i = parseInt(t.dataset.i);
      const r = await api('/api/review', {method:'POST', body:JSON.stringify({key, action:'delete', index:i})});
      if(r.ok) renderReviewList(box, r.items||[], key);
    } else if(t.classList.contains('we-edit')){
      reviewDrafts['edit:'+key] = parseInt(t.dataset.i);
      const r = await api('/api/review?key='+encodeURIComponent(key));
      renderReviewList(box, r.items||[], key);
    } else if(t.classList.contains('we-cancel')){
      delete reviewDrafts['edit:'+key];
      const r = await api('/api/review?key='+encodeURIComponent(key));
      renderReviewList(box, r.items||[], key);
    } else if(t.classList.contains('we-ok')){
      const row = t.closest('.ws-edit');
      const i = reviewDrafts['edit:'+key];
      const date = row.querySelector('.we-date').value;
      const text = row.querySelector('.we-text').value.trim();
      const r = await api('/api/review', {method:'POST', body:JSON.stringify({key, action:'update', index:i, text, date})});
      delete reviewDrafts['edit:'+key];
      if(r.ok) renderReviewList(box, r.items||[], key);
    }
  };
}
function mountDays(hostSel, plan, prefix, editable){
  const days = plan.days||[];
  const key = weekKey(days, prefix);
  $(hostSel).innerHTML = renderDays(days, {editable}) + weekSummaryHtml(plan, days, key);
  bindReview(hostSel, key);
  loadReview(hostSel, key);
}

function isoWeekInfo(dateStr){
  // 返回 {year, week}，按 ISO 周（周一为一周起点）
  const m = String(dateStr||'').match(/^(\d{4})-(\d{2})-(\d{2})/);
  if(!m) return null;
  const d = new Date(Date.UTC(+m[1], +m[2]-1, +m[3]));
  const wd = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - wd); // 移到该周周四
  const y0 = new Date(Date.UTC(d.getUTCFullYear(), 0, 1));
  const week = Math.ceil((((d - y0) / 86400000) + 1) / 7);
  return {year: d.getUTCFullYear(), week};
}
function fmtWds(arr){
  const cn=['周一','周二','周三','周四','周五','周六','周日'];
  return (arr||[]).map(w=>cn[Number(w)]).filter(Boolean).join('、');
}
let planWeekSaved = null;   // 当前计划所在周在后台已保存的档案 {week_key, saved_at} 或 null
function fmtDateTime(iso){ return String(iso||'').slice(0,16).replace('T',' '); }
function weekText(wi){
  if(!wi) return '—';
  return `${wi.week_year} 年第 ${wi.week_no} 周（${wi.week_start} ~ ${wi.week_end}）`;
}
function weekMetaOfPlan(plan){
  if(!plan) return null;
  const dates = (plan.days||[]).map(d=>d && d.date).filter(Boolean).sort();
  if(!dates.length) return null;
  const a = dates[0], b = dates[dates.length-1];
  const wi = isoWeekInfo(a);
  const start = mondayOfISO(a);
  return {
    week_key: plan.week_key || (wi ? `${wi.year}-W${String(wi.week).padStart(2,'0')}` : ''),
    week_year: plan.week_year || (wi ? wi.year : ''),
    week_no: plan.week_no || (wi ? wi.week : ''),
    week_start: plan.week_start || start,
    week_end: plan.week_end || addDaysISO(start, 6),
    first: a, last: b
  };
}
function planMetaHtml(plan){
  const def = '<span class="pm-label">默认计划</span>：每周 4 天、无跳过、无固定活动。';
  if(!plan) return def;
  const dpw = plan.days_per_week || 4;
  const wr = plan.weekday_rules || {};
  const skip = fmtWds(wr.skip||[]);
  // 固定活动：按分组列出星期
  const fixedGroups = (wr.fixed||[]).map(g=>Array.isArray(g)?{group:'outer',name:'队伍训练',weekdays:g}:g);
  const fixedBits = fixedGroups.map(g=>{
    const wds = fmtWds(g.weekdays||[]);
    // 去掉括号说明，并去掉"队伍"前缀：队伍内训 → 内训、队伍外训 → 外训
    const nm = (g.name||'').replace(/（.*?）/g,'').trim().replace(/^队伍/,'');
    return wds ? `${nm} ${wds}` : '';
  }).filter(Boolean);
  const fixed = fixedBits.join('、');
  // 周标识统一用「周年 + ISO 周次 + 周一/周日日期」（跨年周次不混淆）
  const wm = weekMetaOfPlan(plan);
  const yw = wm ? weekText(wm) : '—';
  const skipTxt = skip ? `跳过${skip}` : '无跳过';
  const fixedTxt = fixed || '无';
  let savedTxt;
  if(plan.saved_at) savedTxt = `已保存于 ${fmtDateTime(plan.saved_at)}`;
  else if(planWeekSaved && wm && planWeekSaved.week_key === wm.week_key)
    savedTxt = `已保存版本 ${fmtDateTime(planWeekSaved.saved_at)}（当前计划已更新，尚未保存）`;
  else savedTxt = '尚未保存';
  const loadedTxt = plan.loaded_from
    ? `<br><span class="pm-label">计划来源</span>：加载自 ${esc(weekText(plan.loaded_from))}${plan.loaded_at?`（加载于 ${esc(fmtDateTime(plan.loaded_at))}）`:''}，课表已对齐到本周。`
    : '';
  return def + `<br><span class="pm-label">现有计划</span>：每周 ${dpw} 天，${esc(skipTxt)}，固定活动（${esc(fixedTxt)}），${esc(yw)}。`
    + `<br><span class="pm-label">本周留档</span>：${esc(savedTxt)}。` + loadedTxt;
}

function renderRegular(plan){
  if(!plan){ $('#days').innerHTML='<p class="hint">尚无计划，点"生成本周计划"。</p>'; $('#cycle').innerHTML=''; return; }
  $('#planmeta').innerHTML = planMetaHtml(plan);
  if(plan.days_per_week && $('#dpw')) $('#dpw').value = plan.days_per_week;
  const wr = plan.weekday_rules || {};
  document.querySelectorAll('.wd-skip').forEach(cb=>{ cb.checked = (wr.skip||[]).map(Number).includes(Number(cb.value)); });
  // 兼容旧数据结构：fixed 可能是分组数组或纯数字数组；统一摊平成一组星期
  const fixedDays = [];
  (wr.fixed||[]).forEach(g=>{
    const wds = Array.isArray(g) ? g : (g && g.weekdays) || [];
    wds.forEach(w=>{ const n=Number(w); if(!fixedDays.includes(n)) fixedDays.push(n); });
  });
  document.querySelectorAll('.wd-fixed').forEach(cb=>{ cb.checked = fixedDays.includes(Number(cb.value)); });
  if($('#adjustNote')) $('#adjustNote').value = plan.adjust_note || '';
  // pace_basis.easy/tempo 已自带 /km，前端不再重复拼 /km
  const paceLine = plan.pace_basis
    ? ` <span class="hint" style="margin-left:8px">（配速基准：easy ${esc(plan.pace_basis.easy||'—')} · tempo ${esc(plan.pace_basis.tempo||'—')}）</span>` : '';
  $('#cycle').innerHTML = `<div class="cycle"><b>本周思路</b>${paceLine}<br>${esc(plan.cycle_summary||'—')}</div>`;
  mountDays('#days', plan, 'regular', true);
}

// ---------- 常规训练 ----------
let planVer = null;
let regularPlan = null;
async function loadRegular(){
  const r = await api('/api/plan');
  planVer = r.version ?? null;
  regularPlan = r.plan || null;
  planWeekSaved = r.week_saved || null;
  renderRegular(r.plan);
  setPlanWeekFromPlan(r.plan);
  renderRegularCalendar();
  loadRaces();
}
// ---------- 生成第 N 周：第 N 周取自然周（ISO 周次），与页面月历「年 第 N 周」一致 ----------
function isoYearNow(){ const wi = isoWeekInfo(localISO(new Date())); return wi ? wi.year : new Date().getFullYear(); }
function isoWeeksInYear(y){ const wi = isoWeekInfo(`${y}-12-28`); return wi ? wi.week : 52; }
function isoWeekMonday(y, n){
  // ISO 第 1 周是含 1 月 4 日的那一周，其周一 = 1 月 4 日回退到周一
  const jan4 = new Date(Date.UTC(y, 0, 4));
  const wd = jan4.getUTCDay() || 7;
  const w1 = new Date(jan4.getTime() - (wd - 1) * 86400000);
  return new Date(w1.getTime() + (n - 1) * 7 * 86400000).toISOString().slice(0, 10);
}
let planPickMonday = null;   // 「第 N 周」输入框当前指向的周一（月历里用虚线框标出）
// 可选 ISO 周年：上一年（补录）到后三年（提前排课），并并入当前选中/计划所在年，保证跨年周可选
function planYearList(){
  const y0 = isoYearNow();
  const set = new Set([y0 - 1, y0, y0 + 1, y0 + 2, y0 + 3]);
  const yEl = $('#planYear');
  const cur = yEl ? parseInt(yEl.value, 10) : NaN;
  if(Number.isFinite(cur)) set.add(cur);
  const wm = regularPlan ? weekMetaOfPlan(regularPlan) : null;
  const py = wm ? Number(wm.week_year) : NaN;
  if(Number.isFinite(py) && py > 0) set.add(py);
  return [...set].sort((a, b) => a - b);
}
function fillPlanYearOptions(keep){
  const el = $('#planYear'); if(!el) return;
  const years = planYearList();
  const cur = parseInt(keep != null ? keep : el.value, 10);
  el.innerHTML = years.map(y => `<option value="${y}">${y}</option>`).join('');
  el.value = String(years.includes(cur) ? cur : isoYearNow());
}
function planWeekSel(){
  const el = $('#planWeek'); if(!el) return null;
  const yEl = $('#planYear');
  let y = yEl ? parseInt(yEl.value, 10) : NaN;
  if(!Number.isFinite(y)) y = isoYearNow();
  const max = isoWeeksInYear(y);
  let n = parseInt(el.value, 10);
  if(!Number.isFinite(n)){ const cw = isoWeekInfo(localISO(new Date())); n = (cw && cw.year === y) ? cw.week : 1; }
  n = Math.max(1, Math.min(max, n));
  const monday = isoWeekMonday(y, n);
  const wi = isoWeekInfo(monday);
  return { year: wi ? wi.year : y, week: wi ? wi.week : n, monday, end: addDaysISO(monday, 6) };
}
function syncPlanWeekUI(opts){
  opts = opts || {};
  const el = $('#planWeek'); if(!el) return;
  const yEl = $('#planYear');
  if(yEl){
    const y0 = parseInt(yEl.value, 10);
    if(!Number.isFinite(y0)){
      // 首次渲染：优先采用当前计划所在年，否则当前 ISO 年
      const wm0 = regularPlan ? weekMetaOfPlan(regularPlan) : null;
      const py0 = wm0 ? Number(wm0.week_year) : NaN;
      fillPlanYearOptions(Number.isFinite(py0) && py0 > 0 ? py0 : isoYearNow());
    } else {
      fillPlanYearOptions(y0);
    }
  }
  const selYear = yEl ? (parseInt(yEl.value, 10) || isoYearNow()) : isoYearNow();
  el.max = String(isoWeeksInYear(selYear));
  const sel = planWeekSel(); if(!sel) return;
  if(String(el.value) !== String(sel.week)) el.value = sel.week;
  planPickMonday = sel.monday;
  const today = localISO(new Date());
  const curWi = isoWeekInfo(today);
  const isCur = !!(curWi && sel.year === curWi.year && sel.week === curWi.week);
  const hint = $('#planWeekHint');
  if(hint){
    const tag = isCur ? '本周' : (sel.end < today ? '过去周' : '未来周');
    hint.textContent = `= ${sel.year} 年第 ${sel.week} 周（${sel.monday} ~ ${sel.end}）· ${tag}`;
  }
  const genBtn = $('#gen');
  if(genBtn) genBtn.textContent = isCur ? '生成本周计划'
    : (curWi && sel.year !== curWi.year ? `生成 ${sel.year} 年第 ${sel.week} 周计划` : `生成第 ${sel.week} 周计划`);
  const lb = $('#dpwLabelTxt'); if(lb) lb.textContent = isCur ? '本周' : '该周';
  if(opts.jumpCal){
    const d = parseISO(sel.monday);
    rcalY = d.getFullYear(); rcalM = d.getMonth() + 1;
  }
  renderRegularCalendar();
}
function setPlanWeekFromPlan(plan){
  const el = $('#planWeek'); if(!el) return;
  const wm = weekMetaOfPlan(plan);
  let y = isoYearNow(), n = null;
  if(wm && Number(wm.week_year) >= 1 && Number(wm.week_no) >= 1 && Number(wm.week_no) <= isoWeeksInYear(Number(wm.week_year))){
    y = Number(wm.week_year); n = Number(wm.week_no);
  }
  if(n == null){ const cw = isoWeekInfo(localISO(new Date())); y = isoYearNow(); n = cw && cw.year === y ? cw.week : 1; }
  fillPlanYearOptions(y);
  const yEl = $('#planYear'); if(yEl) yEl.value = String(y);
  el.value = String(n);
  syncPlanWeekUI({});
}
function collectPlanInput(includeDayChanges=true){
  const changes = [];
  if(includeDayChanges){
    document.querySelectorAll('.avail').forEach(inp=>{
      changes.push({date: inp.dataset.date, available_min: parseInt(inp.value)||0});
    });
    document.querySelectorAll('.skip:checked').forEach(cb=>{
      const ch = changes.find(x=>x.date===cb.dataset.date);
      if(ch) ch.skip=true; else changes.push({date:cb.dataset.date, skip:true});
    });
  }
  const skip_weekdays = [...document.querySelectorAll('.wd-skip:checked')].map(x=>Number(x.value));
  const fixed_weekdays = [...document.querySelectorAll('.wd-fixed:checked')].map(x=>Number(x.value));
  const wsel = planWeekSel();
  return {
    days_per_week: parseInt($('#dpw').value)||4,
    start_date: wsel ? wsel.monday : undefined,
    note: $('#adjustNote').value,
    skip_weekdays, fixed_weekdays, changes
  };
}
$('#gen').onclick = async () => {
  const payload = collectPlanInput();
  const sel = planWeekSel();
  const today = localISO(new Date());
  const curWi = isoWeekInfo(today);
  const isCur = !!(sel && curWi && sel.year === curWi.year && sel.week === curWi.week);
  const label = isCur ? '本周'
    : (sel && curWi && sel.year !== curWi.year ? ` ${sel.year} 年第 ${sel.week} 周` : `第 ${sel ? sel.week : ''} 周`);
  if(sel && sel.end < today){
    if(!confirm(`第 ${sel.week} 周（${sel.monday} ~ ${sel.end}）已经过去：生成后只有今天及以后的日子可排训练（已过日期自动跳过），可训练天数需落在剩余日期内。仍要生成？`)) return;
  }
  msg(`生成中：将按左侧全部设置生成${label}计划${sel ? `（${sel.monday} ~ ${sel.end}）` : ''}，调用 LLM 约需 1-2 分钟…`, true, true);
  $('#gen').disabled = true;
  try{
    const r = await api('/api/plan/generate', {method:'POST', body:JSON.stringify(payload)});
    if(r.ok){ await loadRegular(); msg(`${label}计划已按左侧设置生成${sel ? `（${sel.monday} ~ ${sel.end}）` : ''}`); }
    else msg('生成失败：'+r.error, false);
  }catch(e){ msg('请求失败：'+e, false); }
  finally{ $('#gen').disabled=false; }
};
if($('#planWeek')){
  $('#planWeek').addEventListener('input', ()=> syncPlanWeekUI({}));
  $('#planWeek').addEventListener('change', ()=> syncPlanWeekUI({jumpCal:true}));
}
if($('#planYear')){
  $('#planYear').addEventListener('change', ()=> syncPlanWeekUI({jumpCal:true}));
}
// ---------- 保存本周计划（写入周档案，供历史计划/回到计划按周调阅） ----------
$('#saveWeek').onclick = async () => {
  if(!regularPlan || !(regularPlan.days||[]).length){ msg('尚无本周计划，无法保存', false); return; }
  const wm = weekMetaOfPlan(regularPlan);
  if(planWeekSaved && wm && planWeekSaved.week_key === wm.week_key){
    if(!confirm(`${weekText(wm)} 计划已于 ${fmtDateTime(planWeekSaved.saved_at)} 保存过，是否用当前计划覆盖？`)) return;
  }
  $('#saveWeek').disabled = true;
  try{
    const r = await api('/api/plan/save', {method:'POST', body:'{}'});
    if(r.ok){
      planWeekSaved = {week_key: r.week_key, saved_at: r.saved_at};
      regularPlan = r.plan || regularPlan;
      $('#planmeta').innerHTML = planMetaHtml(regularPlan);
      msg(`已保存 ${r.week_year} 年第 ${r.week_no} 周计划（${r.week_start} ~ ${r.week_end}），可在「历史计划」或「回到计划」中按周调阅`);
    } else msg('保存失败：'+r.error, false);
  }catch(e){ msg('保存失败：'+e, false); }
  finally{ $('#saveWeek').disabled = false; }
};

// ---------- 回到计划：弹窗选择「加载默认计划」或「加载第 N 周计划」 ----------
function closePlanModal(){
  const mask = $('#planModal'); if(!mask) return;
  mask.classList.remove('open'); mask.setAttribute('aria-hidden','true');
}
function openPlanModal(){
  const mask = $('#planModal'); if(!mask) return;
  mask.classList.add('open'); mask.setAttribute('aria-hidden','false');
  $('#planModalBody').innerHTML = '<div class="hint">正在读取后台已保存的周计划…</div>';
  api('/api/plan/weeks').then(w=>{
    if(!w || w.error){ $('#planModalBody').innerHTML = '<div class="hint">读取失败：'+esc((w&&w.error)||'未知错误')+'</div>'; return; }
    renderPlanModal(w);
  }).catch(e=>{ $('#planModalBody').innerHTML = '<div class="hint">读取失败：'+esc(e)+'</div>'; });
}
function renderPlanModal(w){
  const curPlan = w.current_plan_week || null;
  const curWeek = w.current_week || null;
  const weeks = w.weeks || [];
  const defHtml = `<div class="plan-opt default">
    <div class="po-main">
      <div class="po-title">加载默认计划</div>
      <div class="po-sub">每周 4 天训练、无跳过、无固定活动；按当前数据重新生成，耗时约 1–2 分钟。</div>
    </div>
    <button class="ghost" id="pmLoadDefault">加载默认计划</button>
  </div>`;
  const weekHtml = weeks.length ? weeks.map(it=>{
    const sum = it.summary || {};
    const items = (sum.items||[]).filter(x=>x.train).map(x=>`${x.weekday||''} ${x.title||x.focus||'训练'}`).join(' · ');
    const isCurPlan = curPlan && it.week_key === curPlan.week_key;
    const isCurWeek = curWeek && it.week_key === curWeek.week_key;
    const tags = (isCurPlan ? ' <span class="rc-tag" style="background:var(--tint-brand);color:var(--brand)">当前计划所在周</span>' : '')
               + (isCurWeek && !isCurPlan ? ' <span class="rc-tag" style="background:var(--tint-info);color:var(--info)">本周</span>' : '');
    return `<div class="plan-opt">
      <div class="po-main">
        <div class="po-title">加载第 ${esc(it.week_no)} 周计划（${esc(it.week_year)} 年）${tags}</div>
        <div class="po-sub">${esc(it.week_start)} ~ ${esc(it.week_end)} · 保存于 ${esc(fmtDateTime(it.saved_at))} · 每周 ${esc(sum.days_per_week||'—')} 天</div>
        <div class="po-days">${esc(items || '（该周无训练安排）')}</div>
      </div>
      <button class="ghost" data-load-week="${esc(it.week_key)}">加载</button>
    </div>`;
  }).join('') : '<div class="hint">后台还没有保存的周计划：每周结束时在常规训练页点「保存本周计划」，即可在这里按周加载，也供「历史计划」按周调阅。</div>';
  const body = $('#planModalBody');
  body.innerHTML = defHtml
    + `<div class="hint" style="margin-top:4px">已保存的周计划（按周倒序；周次为 ISO 周，括号内为周年，跨年不混淆）</div>`
    + weekHtml
    + `<div class="hint">「加载第 N 周计划」会把该周课表按星期结构对齐到本周（${esc(curWeek ? weekText(curWeek) : '本周')}，周一～周日），今天之前的日子自动标为已过；原周留档不会被修改。</div>`;
  $('#pmLoadDefault').onclick = async () => {
    if(!confirm('加载默认计划：每周 4 天训练、无跳过、无固定活动；将按当前数据重新生成并替换当前计划，确定？')) return;
    const btn = $('#pmLoadDefault');
    btn.disabled = true; btn.textContent = '生成中…';
    msg('正在生成默认计划，约需 1-2 分钟…', true, true);
    try{
      const r = await api('/api/plan/load', {method:'POST', body:JSON.stringify({week_key:'default'})});
      if(r.ok){ closePlanModal(); await loadRegular(); msg('已加载默认计划（每周 4 天、无跳过/无固定活动）'); }
      else { btn.disabled = false; btn.textContent = '加载默认计划'; msg('生成失败：'+(r.error||''), false); }
    }catch(e){ btn.disabled = false; btn.textContent = '加载默认计划'; msg('请求失败：'+e, false); }
  };
  body.querySelectorAll('[data-load-week]').forEach(btn=>{
    btn.onclick = async () => {
      const key = btn.dataset.loadWeek;
      const it = weeks.find(x=>x.week_key === key);
      const title = it ? `${it.week_year} 年第 ${it.week_no} 周（${it.week_start} ~ ${it.week_end}）` : key;
      const target = curWeek ? weekText(curWeek) : '本周';
      if(!confirm(`加载 ${title} 的计划，会替换当前计划并把它对齐到 ${target}，确定？`)) return;
      btn.disabled = true; btn.textContent = '加载中…';
      try{
        const r = await api('/api/plan/load', {method:'POST', body:JSON.stringify({week_key:key})});
        if(r.ok){
          closePlanModal(); await loadRegular();
          msg(`已加载 ${title} 计划，并已对齐到 ${r.week ? weekText(r.week) : target}`);
        } else { btn.disabled = false; btn.textContent = '加载'; msg('加载失败：'+(r.error||''), false); }
      }catch(e){ btn.disabled = false; btn.textContent = '加载'; msg('加载失败：'+e, false); }
    };
  });
}
$('#backToPlan').onclick = openPlanModal;
$('#planModalClose').onclick = closePlanModal;
$('#planModal').onclick = (e)=>{ if(e.target === $('#planModal')) closePlanModal(); };
document.addEventListener('keydown', (e)=>{ if(e.key === 'Escape' && $('#planModal').classList.contains('open')) closePlanModal(); });
// ---------- 比赛日历（常规训练顶部） + 历史计划 ----------
let raceCache = null;            // null=未加载；[]=无比赛
let raceEditId = null;           // 非空=正在修改该 id 的比赛
let rcalY = null, rcalM = null;
let histData = null;

function parseISO(s){ const [y,m,d]=String(s).slice(0,10).split('-').map(Number); return new Date(y, m-1, d); }
function daysBetweenISO(a, b){ return Math.round((parseISO(b) - parseISO(a)) / 86400000); }
function mondayOfISO(iso){ const d = parseISO(iso); const off = (d.getDay()+6)%7; d.setDate(d.getDate()-off); return localISO(d); }
function fmtMD(iso){ const m = String(iso||'').match(/^\d{4}-(\d{2})-(\d{2})/); return m ? `${m[1]}/${m[2]}` : String(iso||''); }

function buildMonthWeeks(year, month){
  const first = new Date(year, month-1, 1);
  const lead = (first.getDay()+6)%7;
  const gridStart = new Date(year, month-1, 1-lead);
  const daysInMonth = new Date(year, month, 0).getDate();
  const lastWd = (new Date(year, month-1, daysInMonth).getDay()+6)%7;
  const gridEnd = new Date(year, month-1, daysInMonth + (6-lastWd));
  const weeks = [];
  let cur = gridStart;
  while(cur <= gridEnd){
    const days = [];
    for(let i=0;i<7;i++){
      const dd = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate()+i);
      days.push({date: localISO(dd), day: dd.getDate(), in_month: dd.getMonth() === month-1});
    }
    const wi = isoWeekInfo(localISO(cur));
    weeks.push({monday: localISO(cur), week: wi.week, week_year: wi.year, days});
    cur = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate()+7);
  }
  return weeks;
}
// 周次按钮：上排周年、下排第 N 周，任何月历里都能一眼分清「26 年第 52 周」与别的年份
function weekBtnHtml(w){
  return `<button class="hcal-week" data-week="${w.monday}"><span class="hw-y">${w.week_year}年</span><span class="hw-n">第${w.week}周</span></button>`;
}
function raceEndOf(r){ return String((r && (r.end_date || r.date)) || '').slice(0,10); }
function raceSpanISO(r){
  const s = r && r.date ? String(r.date).slice(0,10) : '';
  if(!s) return [];
  let e = raceEndOf(r);
  if(!e || e < s) e = s;
  const out = [];
  let cur = s, guard = 0;
  while(cur <= e && guard < 90){ out.push(cur); const d = parseISO(cur); d.setDate(d.getDate()+1); cur = localISO(d); guard++; }
  return out;
}
function raceRangeLabel(r){
  const s = String((r&&r.date)||'').slice(0,10), e = raceEndOf(r);
  return (e && e !== s) ? `${s} ～ ${e}` : s;
}
function raceScheduleMap(r){
  // 返回 {iso: subs数组|null}，仅包含真正的比赛日；兼容旧记录（无 schedule 的多日赛按区间每天）
  const ds = raceSpanISO(r);
  if(!ds.length) return {};
  if(ds.length === 1){
    const sch0 = Array.isArray(r && r.schedule) ? r.schedule : [];
    const it0 = sch0.find(x=> x && String(x.date||'').slice(0,10) === ds[0]);
    const s0 = it0 ? normSubs(it0.subs||[]) : [];
    const one = {}; one[ds[0]] = s0.length ? s0 : null; return one;
  }
  const sch = Array.isArray(r && r.schedule) ? r.schedule : [];
  if(sch.length){
    const out = {};
    sch.forEach(it=>{
      if(!it || !it.date) return;
      const iso = String(it.date).slice(0,10);
      if(ds.indexOf(iso) < 0) return;
      const subs = normSubs(it.subs||[]);
      if(subs.length) out[iso] = subs;
    });
    if(Object.keys(out).length) return out;
  }
  const out = {};
  ds.forEach(iso=>{ out[iso] = null; });
  return out;
}
function raceEventSummary(r){
  // 展示用项目汇总：有逐日赛程时按日期顺序列出二级项目（同项多场写「短距离×2」），否则用 event
  const ev = String((r && r.event) || '').trim();
  if(!ev) return '—';
  if(!ev.startsWith('定向越野')) return ev;
  const map = raceScheduleMap(r);
  const active = Object.keys(map).sort();
  const order = [], total = {};
  active.forEach(iso=>{
    (map[iso] || []).forEach(x=>{
      if(!order.includes(x)) order.push(x);
      total[x] = (total[x]||0) + 1;
    });
  });
  if(!order.length) return ev;
  return '定向越野，' + order.map(x=> total[x] > 1 ? `${x}×${total[x]}` : x).join('、');
}
function raceDayEventText(r, subs){
  if(subs && subs.length) return '定向越野，' + fmtSubs(subs);
  return (r && r.event) || '比赛';
}
function raceByDate(){
  const m = {};
  (raceCache||[]).forEach(r=>{
    const map = raceScheduleMap(r);
    const active = Object.keys(map).sort();
    active.forEach((iso,i)=>{ m[iso] = {race:r, idx:i+1, total:active.length, subs:map[iso], span:[r.date, raceEndOf(r)]}; });
  });
  return m;
}
function renderRegularCalendar(){
  const host = $('#rcalGrid'); if(!host) return;
  if(!rcalY || !rcalM){ const d = new Date(); rcalY = d.getFullYear(); rcalM = d.getMonth()+1; }
  $('#rcalTitle').textContent = `${rcalY} 年 ${rcalM} 月`;
  $('#rcalHead').innerHTML = ['周','周一','周二','周三','周四','周五','周六','周日'].map(h=>`<div>${h}</div>`).join('');
  const weeks = buildMonthWeeks(rcalY, rcalM);
  const days = (regularPlan && regularPlan.days) || [];
  const planWeek = days.length ? mondayOfISO(days[0].date) : null;
  const rmap = raceByDate();
  const today = localISO(new Date());
  host.innerHTML = weeks.map(w=>{
    const cells = w.days.map(d=>{
      const hit = rmap[d.date];
      const race = hit ? hit.race : null;
      const cls = ['hcal-day'];
      if(!d.in_month) cls.push('out');
      if(d.date === today) cls.push('today');
      if(race) cls.push('raceday');
      let tip = d.date;
      if(race) tip += ` · 比赛：${raceDayEventText(race, hit.subs)}${race.location?' · '+race.location:''}${hit.total>1?` · 多日赛第 ${hit.idx}/${hit.total} 个比赛日`:''}`;
      return `<div class="${cls.join(' ')}" data-week="${w.monday}" title="${esc(tip)}"><span>${d.day}</span>${race?'<span class="hbar race"></span>':''}</div>`;
    }).join('');
    return `<div class="hcal-row${planWeek===w.monday?' planweek':''}${planPickMonday===w.monday?' pickweek':''}">${weekBtnHtml(w)}${cells}</div>`;
  }).join('');
}
function renderUpcomingRaces(){
  const host = $('#raceUpcoming'); if(!host) return;
  if(raceCache === null){ host.innerHTML = '<div class="hint">加载中…</div>'; return; }
  const today = localISO(new Date());
  const up = (raceCache||[]).filter(r=>raceEndOf(r) >= today).sort((a,b)=> a.date.localeCompare(b.date));
  if(!up.length){ host.innerHTML = '<div class="hint">暂无未来比赛。</div>'; return; }
  const WD = ['周日','周一','周二','周三','周四','周五','周六'];
  host.innerHTML = up.map(r=>{
    const end = raceEndOf(r) || r.date;
    const spanN = Math.max(1, daysBetweenISO(r.date, end) + 1);
    const map = raceScheduleMap(r);
    const active = Object.keys(map).sort();
    const n = active.length || 1;
    const multi = spanN > 1;
    let cd;
    if(today < r.date){
      cd = `倒数 ${daysBetweenISO(today, r.date)} 天`;
    } else if(multi){
      if(map[today]){
        const i = active.indexOf(today) + 1;
        cd = `进行中 · 第 ${i}/${n} 个比赛日` + (today === r.date ? '（今天开赛）' : '');
      } else {
        cd = '赛程期间 · 今日无比赛';
      }
    } else {
      cd = '今天 · 倒数 0 天';
    }
    const dayLines = [];
    if(multi){
      active.forEach(iso=>{
        const subs = map[iso];
        const wd = WD[parseISO(iso).getDay()];
        dayLines.push(`<div class="rc-day"><b>${fmtMD(iso)} ${wd}</b>${esc(subs && subs.length ? fmtSubs(subs) : (r.event||'比赛'))}</div>`);
      });
      if(active.length < spanN) dayLines.push(`<div class="rc-day muted">其余日期无比赛（照常排课）</div>`);
    }
    return `<div class="race-card">
      <div class="rc-top">
        <div class="rc-cd">${cd}</div>
        <span class="rc-ops"><button class="mini ghost" data-race-edit="${esc(r.id)}">改</button><button class="mini ghost" data-race-del="${esc(r.id)}">删</button></span>
      </div>
      <div class="rc-main"><b>${esc(raceRangeLabel(r))}</b>${multi?` <span class="rc-tag">多日赛 ${n} 天</span>`:''} · ${esc(r.location||'—')} · ${esc(raceEventSummary(r))}</div>
      ${dayLines.length?`<div class="rc-days">${dayLines.join('')}</div>`:''}
    </div>`;
  }).join('');
  bindRaceOps(host);
}
function refreshRaceViews(){
  renderUpcomingRaces(); renderRegularCalendar();
  if(histData){ histData.races = raceCache||[]; renderHistRaces(histData.races, histData.today); }
}
async function deleteRace(rid){
  if(!confirm('删除这场比赛？删除后请重新生成本周计划以恢复该日训练。')) return;
  const r = await api('/api/races', {method:'POST', body:JSON.stringify({action:'delete', id:rid})});
  if(r.ok){
    raceCache = r.races||[];
    if(raceEditId === rid) resetRaceForm();
    refreshRaceViews();
    raceMsg('比赛已删除');
  } else raceMsg('删除失败：'+(r.error||''), false);
}
function bindRaceOps(host){
  if(!host) return;
  host.querySelectorAll('[data-race-del]').forEach(b=> b.onclick = ()=> deleteRace(b.dataset.raceDel));
  host.querySelectorAll('[data-race-edit]').forEach(b=> b.onclick = ()=> startEditRace(b.dataset.raceEdit));
}
async function loadRaces(){
  try{
    const r = await api('/api/races');
    raceCache = r.races || [];
    renderUpcomingRaces();
    renderRegularCalendar();
  }catch(e){ /* 静默，下次重试 */ }
}
function openHistoryWeek(monday){
  document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('active', x.dataset.p==='history'));
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('active'));
  const p = $('#p-history'); if(p) p.classList.add('active');
  curTab = 'history';
  loadHistory(monday);
}
$('#rcalPrev').onclick = ()=>{
  if(!rcalY){ const d=new Date(); rcalY=d.getFullYear(); rcalM=d.getMonth()+1; }
  let m = rcalM-1, y = rcalY; if(m<1){m=12; y--;}
  rcalY=y; rcalM=m; renderRegularCalendar();
};
$('#rcalNext').onclick = ()=>{
  if(!rcalY){ const d=new Date(); rcalY=d.getFullYear(); rcalM=d.getMonth()+1; }
  let m = rcalM+1, y = rcalY; if(m>12){m=1; y++;}
  rcalY=y; rcalM=m; renderRegularCalendar();
};
$('#rcalToday').onclick = ()=>{ const d=new Date(); rcalY=d.getFullYear(); rcalM=d.getMonth()+1; renderRegularCalendar(); };
$('#rcalGrid').onclick = (e)=>{
  const el = e.target.closest('[data-week]'); if(!el) return;
  openHistoryWeek(el.dataset.week);
};
// ---------- 比赛表单：日期/多日、地点/项目、定向越野二级项目（按日或单日） ----------
const WD_CN = ['周日','周一','周二','周三','周四','周五','周六'];
const RACE_SPORTS = ['定向越野','路跑','越野跑'];
const RACE_ORIENT_SUBS = ['长距离','中距离','短距离','百米','短距离接力','接力赛','室内定向','团队赛','积分赛','夜间定向'];
const MAX_SAME_SUB = 4;   // 同一天同一项目最多可设几场
let raceSubs = [];        // 单日：已选二级项目（同一项可重复 = 多场）
let raceDaySubs = {};     // 多日：{iso: [subs]}（空数组 = 当天无比赛；同一项可重复 = 多场）
function subCounts(list){
  // 按固定顺序汇总为 [{name, n}]
  const cnt = {};
  (list||[]).forEach(x=>{ if(RACE_ORIENT_SUBS.includes(x)) cnt[x] = (cnt[x]||0)+1; });
  return RACE_ORIENT_SUBS.filter(x=> cnt[x]).map(x=>({name:x, n:cnt[x]}));
}
function normSubs(list){
  // 规范化：固定顺序 + 保留重复次数
  const out = [];
  subCounts(list).forEach(it=>{ for(let i=0;i<it.n;i++) out.push(it.name); });
  return out;
}
function fmtSubs(list){
  // 展示文本：同项多场写作「短距离×2」
  return subCounts(list).map(it=> it.n > 1 ? `${it.name}×${it.n}` : it.name).join('、');
}
function subPopHtml(list, day){
  const cnt = {};
  (list||[]).forEach(x=>{ cnt[x] = (cnt[x]||0)+1; });
  const da = day ? ` data-day="${esc(day)}"` : '';
  return RACE_ORIENT_SUBS.map(x=>{
    const on = !!cnt[x];
    return `<div class="msel-item"><label class="msel-chk"><input type="checkbox" value="${esc(x)}"${da}${on?' checked':''}>${esc(x)}</label>`
      + `<span class="msel-cnt${on?'':' hidden'}"><button type="button" class="msel-dec" data-v="${esc(x)}"${da} title="减少一场">−</button><b>${cnt[x]||1}</b><button type="button" class="msel-inc" data-v="${esc(x)}"${da} title="再加一场">+</button></span></div>`;
  }).join('');
}
function orderedRaceSubs(){ return normSubs(raceSubs); }
function renderRaceSubPop(){
  const pop = $('#raceSubPop'); if(!pop) return;
  pop.innerHTML = subPopHtml(raceSubs, '');
  updateRaceSubText();
}
function updateRaceSubText(){
  const btn = $('#raceSubBtn'); if(!btn) return;
  const txt = fmtSubs(raceSubs);
  btn.textContent = txt || '请选择（可多选）';
  btn.classList.toggle('placeholder', !txt);
}
function setRaceSubs(list){
  raceSubs = normSubs(list||[]);
  renderRaceSubPop();
}
// 对某个子项做 +1 / -1 / 勾选 / 取消（返回新数组）
function toggleSub(list, name, checked){
  const cur = normSubs(list||[]);
  if(checked){
    if(!cur.includes(name)) cur.push(name);
  } else {
    return cur.filter(x=> x !== name);
  }
  return normSubs(cur);
}
function stepSub(list, name, delta){
  const cur = normSubs(list||[]);
  const n = cur.filter(x=> x === name).length;
  if(delta > 0){
    if(n >= MAX_SAME_SUB) return cur;
    cur.push(name);
  } else {
    let idx = cur.indexOf(name);
    if(idx >= 0) cur.splice(idx, 1);
  }
  return normSubs(cur);
}
function closeRacePops(){
  document.querySelectorAll('#raceForm .msel-pop').forEach(p=> p.classList.add('hidden'));
}
function multiRangeDates(){
  const s0 = ($('#raceDate')||{}).value || '';
  if(!s0) return [];
  let e0 = ($('#raceEnd')||{}).value || s0;
  if(e0 < s0) e0 = s0;
  return raceSpanISO({date:s0, end_date:e0});
}
function renderRaceDayList(){
  const host = $('#raceDayList'); if(!host) return;
  const ds = multiRangeDates();
  if(!ds.length){ host.innerHTML = '<div class="hint">请先选择开始与结束日期。</div>'; return; }
  host.innerHTML = ds.map(iso=>{
    const list = raceDaySubs[iso] || [];
    const txt = fmtSubs(list);
    const wd = WD_CN[parseISO(iso).getDay()];
    return `<div class="rd-row" data-day="${iso}">
      <span class="rd-date">${fmtMD(iso)} ${wd}</span>
      <div class="msel">
        <button type="button" class="msel-btn${txt?'':' placeholder'}" data-day-btn="${iso}">${txt?esc(txt):'无比赛（照常排课）'}</button>
        <div class="msel-pop hidden" data-day-pop="${iso}">${subPopHtml(list, iso)}</div>
      </div>
    </div>`;
  }).join('');
}
function refreshRaceProjectUI(){
  const sport = ($('#raceSport')||{}).value || '';
  const multi = !!($('#raceMulti')||{}).checked;
  const orient = sport === '定向越野';
  const showSingle = orient && !multi;
  const showMulti = orient && multi;
  const w1 = $('#raceSubWrap'), w2 = $('#raceMultiWrap'), w3 = $('#raceRoadWrap');
  if(w1) w1.classList.toggle('hidden', !showSingle);
  if(w2) w2.classList.toggle('hidden', !showMulti);
  if(w3) w3.classList.toggle('hidden', sport !== '路跑');
  if(!orient && raceSubs.length) setRaceSubs([]);
  if(showMulti) renderRaceDayList();
  else { const h = $('#raceDayList'); if(h) h.innerHTML = ''; }
  closeRacePops();
}
function syncRaceMultiUI(){
  const chk = $('#raceMulti'), dEl = $('#raceDate'), eEl = $('#raceEnd'), wrap = $('#raceEndWrap');
  if(!chk || !dEl || !eEl || !wrap) return;
  wrap.classList.toggle('hidden', !chk.checked);
  if(chk.checked){
    const dv = dEl.value;
    if(dv) eEl.min = dv;
    if(dv && (!eEl.value || eEl.value < dv)) eEl.value = dv;
  }
  refreshRaceProjectUI();
}
function parseRaceEvent(ev){
  const txt = String(ev||'').trim();
  if(!txt) return {sport:'', subs:[]};
  let sport = '';
  if(txt.startsWith('定向越野')) sport = '定向越野';
  else if(txt.startsWith('越野跑')) sport = '越野跑';
  else if(txt.startsWith('路跑')) sport = '路跑';
  else return {sport:'', subs:[]};
  if(sport === '路跑'){
    // 兼容「路跑」「路跑，10 km」「路跑 10km」「路跑 10 公里」等写法
    const m0 = txt.slice(sport.length).match(/([0-9]+(?:\.[0-9]+)?)\s*(?:km|公里)?/i);
    return {sport, subs:[], dist: m0 ? m0[1] : ''};
  }
  if(sport !== '定向越野') return {sport, subs:[]};
  const rest = txt.slice(sport.length).replace(/^[，,：:\s]+/, '');
  const tokens = rest.split(/[、，,；;\s]+/).map(x=> x.trim()).filter(Boolean);
  const out = [];
  const addTimes = (name, times)=>{
    const cur = out.filter(x=> x === name).length;
    const want = Math.min(MAX_SAME_SUB, Math.max(times, 1));
    for(let i=cur;i<want;i++) out.push(name);
  };
  tokens.forEach(tk=>{
    // 支持「短距离×2 / 短距离x2 / 短距离*2」写法
    const m = tk.match(/^(.+?)\s*[×xX*]\s*(\d+)$/);
    const base = m ? m[1].trim() : tk;
    const times = m ? parseInt(m[2], 10) : 1;
    // 归一：旧写法「室内」「室内短距离」→ 室内定向（+ 短距离）
    const parts = [];
    let t = base;
    if(t.includes('室内')){ parts.push('室内定向'); t = t.replace(/室内定向|室内/g, ''); }
    if(RACE_ORIENT_SUBS.includes(t)){ parts.push(t); }
    else if(t){
      RACE_ORIENT_SUBS.forEach(sub=>{
        if(parts.includes(sub)) return;
        if(sub === '短距离' && t.includes('短距离接力')) return;
        if(t.includes(sub)) parts.push(sub);
      });
    }
    parts.forEach(p=> addTimes(p, times));
  });
  return {sport, subs: normSubs(out)};
}
function buildRaceProject(date, end_date){
  const sport = ($('#raceSport')||{}).value || '';
  if(!sport) return null;
  const multi = end_date > date;
  if(sport === '路跑'){
    const raw = String(($('#raceRoadDist')||{}).value || '').trim();
    if(!raw) return {event: '路跑', schedule: []};
    const dist = Number(raw);
    if(!isFinite(dist) || dist <= 0) return {error:'路跑距离请填写大于 0 的数字（单位 km）'};
    if(dist > 1000) return {error:'路跑距离看起来过大（单位 km，最多 1000）'};
    return {event: `路跑，${+dist.toFixed(2)} km`, schedule: []};
  }
  if(sport !== '定向越野'){
    return {event: sport, schedule: []};
  }
  if(!multi){
    const subs = orderedRaceSubs();
    return {event: subs.length ? `定向越野，${subs.join('、')}` : '定向越野', schedule: [{date, subs}]};
  }
  const ds = raceSpanISO({date, end_date});
  const schedule = [];
  const order = [];      // 按日期首次出现的先后
  const total = {};      // 整个赛期场次合计
  ds.forEach(iso=>{
    const subs = normSubs(raceDaySubs[iso]||[]);
    schedule.push({date: iso, subs});
    subs.forEach(x=>{
      if(!order.includes(x)) order.push(x);
      total[x] = (total[x]||0) + 1;
    });
  });
  if(!schedule.some(x=> x.subs.length)){
    return {error:'多日定向越野请至少为一天勾选比赛项目（未勾选的日期视为无比赛）'};
  }
  const evTxt = order.map(x=> total[x] > 1 ? `${x}×${total[x]}` : x).join('、');
  return {event: `定向越野，${evTxt}`, schedule};
}
$('#raceMulti').onchange = syncRaceMultiUI;
$('#raceDate').onchange = ()=>{
  if(!$('#raceMulti').checked) return;
  const dv = $('#raceDate').value, eEl = $('#raceEnd');
  if(dv) eEl.min = dv;
  if(dv && (!eEl.value || eEl.value < dv)) eEl.value = dv;
  renderRaceDayList();
};
$('#raceEnd').onchange = ()=>{ if($('#raceMulti').checked) renderRaceDayList(); };
$('#raceSport').onchange = refreshRaceProjectUI;
$('#raceSubBtn').onclick = (e)=>{
  e.preventDefault(); e.stopPropagation();
  const pop = $('#raceSubPop');
  const wasOpen = pop && !pop.classList.contains('hidden');
  closeRacePops();
  if(pop && !wasOpen) pop.classList.remove('hidden');
};
$('#raceSubPop').onchange = (e)=>{
  const cb = e.target.closest('input[type="checkbox"]'); if(!cb) return;
  raceSubs = toggleSub(raceSubs, cb.value, cb.checked);
  renderRaceSubPop();   // 重绘后弹出层保持打开状态
};
$('#raceSubPop').onclick = (e)=>{
  const b = e.target.closest('.msel-inc,.msel-dec'); if(!b) return;
  e.preventDefault(); e.stopPropagation();
  raceSubs = stepSub(raceSubs, b.dataset.v, b.classList.contains('msel-inc') ? 1 : -1);
  renderRaceSubPop();
};
function refreshRaceDayRow(iso){
  const list = raceDaySubs[iso] || [];
  const txt = fmtSubs(list);
  const btn = document.querySelector(`#raceDayList [data-day-btn="${iso}"]`);
  if(btn){
    btn.textContent = txt || '无比赛（照常排课）';
    btn.classList.toggle('placeholder', !txt);
  }
  const pop = document.querySelector(`#raceDayList [data-day-pop="${iso}"]`);
  if(pop) pop.innerHTML = subPopHtml(list, iso);   // 只重绘该日面板，不改变展开状态
}
$('#raceDayList').onclick = (e)=>{
  const step = e.target.closest('.msel-inc,.msel-dec');
  if(step){
    e.preventDefault(); e.stopPropagation();
    const iso = step.dataset.day; if(!iso) return;
    raceDaySubs[iso] = stepSub(raceDaySubs[iso]||[], step.dataset.v, step.classList.contains('msel-inc') ? 1 : -1);
    refreshRaceDayRow(iso);
    return;
  }
  const btn = e.target.closest('[data-day-btn]');
  if(btn){
    e.preventDefault(); e.stopPropagation();
    const iso = btn.dataset.dayBtn;
    const pop = document.querySelector(`#raceDayList [data-day-pop="${iso}"]`);
    const wasOpen = pop && !pop.classList.contains('hidden');
    closeRacePops();
    if(pop && !wasOpen) pop.classList.remove('hidden');
  }
};
$('#raceDayList').onchange = (e)=>{
  const cb = e.target.closest('input[type="checkbox"]'); if(!cb) return;
  const iso = cb.dataset.day; if(!iso) return;
  raceDaySubs[iso] = toggleSub(raceDaySubs[iso]||[], cb.value, cb.checked);
  refreshRaceDayRow(iso);
};
document.addEventListener('click', (e)=>{
  if(!(e.target.closest && e.target.closest('#raceForm .msel'))) closeRacePops();
});
renderRaceSubPop(); updateRaceSubText();

function resetRaceForm(){
  raceEditId = null;
  const f = $('#raceForm'); if(f) f.classList.remove('editing');
  const t = $('#raceFormTitle'); if(t) t.textContent = '添加比赛';
  const b = $('#raceAdd'); if(b) b.textContent = '添加比赛';
  const c = $('#raceCancelEdit'); if(c) c.classList.add('hidden');
  $('#raceDate').value=''; $('#raceEnd').value=''; $('#raceMulti').checked=false;
  $('#raceLoc').value=''; $('#raceSport').value=''; $('#raceRoadDist').value='';
  raceDaySubs = {};
  setRaceSubs([]);
  syncRaceMultiUI();
  closeRacePops();
}
function startEditRace(rid){
  const r = (raceCache||[]).find(x=> x.id === rid);
  if(!r){ raceMsg('未找到该比赛，请刷新页面后重试', false); return; }
  if(curTab !== 'regular'){
    const tb = document.querySelector('.tab[data-p="regular"]');
    if(tb) tb.click();
  }
  raceEditId = rid;
  $('#raceForm').classList.add('editing');
  $('#raceFormTitle').textContent = '修改比赛';
  $('#raceAdd').textContent = '保存修改';
  $('#raceCancelEdit').classList.remove('hidden');
  const s0 = String(r.date||'').slice(0,10);
  const e0 = raceEndOf(r) || s0;
  const multi = !!(s0 && e0 && e0 > s0);
  $('#raceDate').value = s0;
  $('#raceMulti').checked = multi;
  $('#raceEnd').min = s0;
  $('#raceEnd').value = multi ? e0 : '';
  $('#raceLoc').value = r.location || '';
  const pev = parseRaceEvent(r.event);
  $('#raceSport').value = RACE_SPORTS.includes(pev.sport) ? pev.sport : '';
  $('#raceRoadDist').value = (pev.sport === '路跑' && pev.dist) ? pev.dist : '';
  setRaceSubs(pev.subs || []);
  raceDaySubs = {};
  if(pev.sport === '定向越野' && multi){
    const ds = raceSpanISO({date:s0, end_date:e0});
    const legacy = pev.subs || [];
    const sch = Array.isArray(r.schedule) ? r.schedule : [];
    if(sch.length){
      ds.forEach(iso=>{
        const it = sch.find(x=> x && String(x.date||'').slice(0,10) === iso);
        raceDaySubs[iso] = it ? normSubs(it.subs||[]) : [];
      });
    } else {
      // 旧数据没有逐日登记：默认每天沿用整场的二级项目，编辑时可逐天取消无比赛的日子
      ds.forEach(iso=>{ raceDaySubs[iso] = normSubs(legacy); });
    }
  }
  syncRaceMultiUI();
  const f = $('#raceForm'); if(f && f.scrollIntoView) f.scrollIntoView({block:'nearest', behavior:'smooth'});
  raceMsg('正在修改：' + (r.event||'比赛') + '（改完点「保存修改」）');
}
$('#raceCancelEdit').onclick = ()=>{ resetRaceForm(); raceMsg('已取消修改'); };
$('#raceAdd').onclick = async ()=>{
  const date = $('#raceDate').value;
  if(!date){ raceMsg('请选择比赛日期', false); return; }
  let end_date = date;
  if($('#raceMulti').checked){
    end_date = $('#raceEnd').value;
    if(!end_date){ raceMsg('多日比赛请选择结束日期', false); return; }
    if(end_date < date){ raceMsg('结束日期不能早于开始日期', false); return; }
  }
  const proj = buildRaceProject(date, end_date);
  if(!proj){ raceMsg('请选择比赛项目', false); return; }
  if(proj.error){ raceMsg(proj.error, false); return; }
  const editing = raceEditId;
  const payload = {action: editing ? 'update' : 'add', date, end_date,
    location:$('#raceLoc').value.trim(), event: proj.event, schedule: proj.schedule};
  if(editing) payload.id = editing;
  const r = await api('/api/races', {method:'POST', body:JSON.stringify(payload)});
  if(r.ok){
    raceCache = r.races||[];
    const n = daysBetweenISO(date, end_date) + 1;
    resetRaceForm();
    refreshRaceViews();
    if(editing) raceMsg(`比赛已修改${n > 1 ? `（多日赛，区间 ${n} 天）` : ''}；如需本周课表生效，请点「生成本周计划」重新生成`);
    else raceMsg((n > 1 ? `多日比赛已添加（区间 ${n} 天）` : '比赛已添加') + '；如需本周课表避开，请点「生成本周计划」重新生成');
  } else raceMsg((editing ? '修改失败：' : '添加失败：')+(r.error||''), false);
};

async function loadHistory(weekIso){
  let q = '';
  if(weekIso) q = '?week=' + encodeURIComponent(weekIso);
  else if(histData && histData.week_start) q = '?week=' + encodeURIComponent(histData.week_start);
  const r = await api('/api/history' + q);
  if(!r || r.error){ msg('历史计划加载失败：' + ((r&&r.error)||'未知错误'), false); return; }
  histData = r;
  renderHistory();
}
function renderHistory(){
  const d = histData; if(!d) return;
  $('#histMonthTitle').textContent = `${d.year} 年 ${d.month} 月`;
  $('#histHead').innerHTML = ['周','周一','周二','周三','周四','周五','周六','周日'].map(h=>`<div>${h}</div>`).join('');
  const flags = d.days || {};
  $('#histGrid').innerHTML = (d.weeks||[]).map(w=>{
    const sel = w.monday === d.week_start;
    const cells = w.days.map(dd=>{
      const f = flags[dd.date] || {};
      const cls = ['hcal-day'];
      if(!dd.in_month) cls.push('out');
      if(dd.date === d.today) cls.push('today');
      if(f.trained) cls.push('trained');
      if(f.race && f.race.length) cls.push('raceday');
      const tips = [dd.date];
      if(f.trained) tips.push((f.planned && f.activity) ? '训练（计划+实际）' : (f.planned ? '有计划训练' : '有实际训练'));
      if(f.race && f.race.length) tips.push('比赛：' + f.race.map(x=>(x.event||'比赛') + ((x.day_total && x.day_total>1) ? `（第 ${x.day_index||1}/${x.day_total} 个比赛日）` : '')).join('、'));
      return `<div class="${cls.join(' ')}" data-week="${w.monday}" title="${esc(tips.join(' · '))}"><span>${dd.day}</span>${f.trained?'<span class="hbar train"></span>':''}${(f.race&&f.race.length)?'<span class="hbar race"></span>':''}</div>`;
    }).join('');
    return `<div class="hcal-row${sel?' sel':''}">${weekBtnHtml(w)}${cells}</div>`;
  }).join('');
  renderHistWeek(d.week);
  updateHistDelBtn(d.week);
  renderHistRaces(d.races||[], d.today);
}
// 历史月历右上角「删除本周计划」：仅当当前查看的周有已保存留档时可用
function updateHistDelBtn(w){
  const btn = $('#histDelWeek'); if(!btn) return;
  const saved = !!(w && w.source === '已保存');
  btn.disabled = !saved;
  btn.title = saved
    ? `删除 ${w.week_year} 年第 ${w.week_no} 周（${w.start} ~ ${w.end}）已保存的计划留档`
    : '当前查看的周没有已保存的计划留档（只删除留档，不影响当前常规/目标计划）';
}
function renderHistWeek(w){
  const head = $('#histWeekHead'), daysEl = $('#histDays'), doneEl = $('#histDone');
  if(!head) return;
  if(!w){ head.innerHTML=''; daysEl.innerHTML=''; doneEl.innerHTML=''; return; }
  const label = `${w.week_year} 年第 ${w.week_no} 周（${w.start} ~ ${w.end}）`;
  const srcMap = {'已保存':'已保存周计划', '当前常规':'当前常规计划', '目标':'目标训练计划'};
  let srcHtml = '';
  if(w.plan){
    const bits = [`计划来源：${esc(srcMap[w.source] || w.source || '—')}`];
    if(w.source === '已保存' && (w.saved_at || w.at)) bits.push(`保存于 ${esc(fmtDateTime(w.saved_at || w.at))}`);
    else if(w.plan.generated_at) bits.push(`生成于 ${esc(fmtDateTime(w.plan.generated_at))}`);
    if(w.plan.loaded_from) bits.push(`加载自 ${esc(weekText(w.plan.loaded_from))}`);
    if(w.cycle) bits.push(`Cycle ${esc(w.cycle)}${w.cycle_phase?` · ${esc(w.cycle_phase)}`:''}${w.week_in_cycle?` · 该 Cycle 第 ${esc(w.week_in_cycle)}/${esc(w.cycle_week_total)} 周`:''}`);
    srcHtml = `<span class="hint">${bits.join(' · ')}</span>`;
  }
  head.innerHTML = `<h3>${esc(label)}</h3>` + srcHtml;
  const pd = (w.plan && w.plan.days) || [];
  if(pd.length){
    const histKey = 'hist:' + (w.start || '');
    const planForView = Object.assign({}, w.plan, {days: pd});
    daysEl.innerHTML = renderDays(pd, {editable:false, history:true}) + weekSummaryHtml(planForView, pd, histKey);
    bindHistWeekSummary(w);
  } else {
    daysEl.innerHTML = '<div class="hint">该周没有保存的计划记录：每周结束时在「常规训练」页点「保存本周计划」或目标训练页点「保存为当周计划」，即可按周留档并在历史计划/回到计划中调阅。</div>';
  }
  const blocks = [];
  const reviews = w.reviews || [];
  if(reviews.length){
    blocks.push(`<div class="done-block"><h4>每次训练的评价（周总结）</h4>${reviews.map(it=>`<div class="done-row"><span class="ws-item-date">${esc(fmtMD(it.date))}：</span>${esc(it.text||'')}</div>`).join('')}</div>`);
  }
  const rpe = w.rpe || [];
  if(rpe.length){
    blocks.push(`<div class="done-block"><h4>RPE 反馈</h4>${rpe.map(x=>`<div class="done-row"><b>${esc(x.date)}</b> · ${esc(x.activity||'训练')} · RPE <b>${esc(x.rpe)}</b>${x.note?` · ${esc(x.note)}`:''}</div>`).join('')}</div>`);
  }
  const acts = w.activities || [];
  if(acts.length){
    blocks.push(`<div class="done-block"><h4>实际活动（佳明）</h4>${acts.map(a=>{
      const bits = [fmtMD(a.date), a.name];
      if(a.distance_km!=null) bits.push(a.distance_km + ' km');
      if(a.duration_min!=null) bits.push(a.duration_min + ' 分钟');
      return `<div class="done-row">${bits.map(esc).join(' · ')}</div>`;
    }).join('')}</div>`);
  }
  const races = w.races || [];
  if(races.length){
    blocks.push(`<div class="done-block"><h4>本周比赛</h4>${races.map(r=>{
      const map = raceScheduleMap(r);
      const active = Object.keys(map).sort();
      const n = active.length || 1;
      const detail = (active.length > 1 || (raceEndOf(r) > r.date && active.length))
        ? ' · ' + active.map(iso=>`${fmtMD(iso)} ${esc((map[iso]&&map[iso].length)?fmtSubs(map[iso]):(r.event||'比赛'))}`).join('；')
        : '';
      return `<div class="done-row"><b>${esc(raceRangeLabel(r))}</b>${(raceEndOf(r) > r.date)?` <span class="rc-tag">多日赛 ${n} 天</span>`:''} · ${esc(r.location||'—')} · ${esc(raceEventSummary(r))}${detail}</div>`;
    }).join('')}</div>`);
  }
  doneEl.innerHTML = `<h4>当周完成情况</h4>` + (blocks.length ? blocks.join('') : '<div class="hint">该周暂无评价、RPE 或实际活动记录。</div>');
}
// 历史计划·当周周总结卡片（与常规/目标页同一张卡片样式，4 列网格 7 天 + 周总结）
function bindHistWeekSummary(w){
  const box = $('#histDays .week-summary'); if(!box) return;
  const list = box.querySelector('.ws-list');
  const revs = w.reviews || [];
  if(list){
    list.innerHTML = revs.length
      ? '<div class="ws-list-title">已保存评价</div>' + revs.map(it=>`<div class="ws-item"><span class="ws-item-date">${esc(fmtReviewDate(it.date))}：</span><span class="ws-item-text">${esc(it.text||'')}</span></div>`).join('')
      : '';
  }
  const ta = box.querySelector('textarea'), dt = box.querySelector('.ws-date');
  const stEl = box.querySelector('.ws-state'), btn = box.querySelector('.ws-save');
  if(!btn || !ta) return;
  if(dt && w.start) dt.value = w.start;
  const saveKey = w.review_key || ((w.origin === 'goal' ? 'goal:' : 'regular:') + (w.start || ''));
  stEl.textContent = '评价写入该周周总结（自动同步酸痛描述到 RPE）';
  btn.onclick = async () => {
    const text = ta.value.trim();
    if(!text){ stEl.textContent = '请先填写评价内容'; return; }
    stEl.textContent = '保存中…';
    btn.disabled = true;
    try{
      const r = await api('/api/review', {method:'POST', body:JSON.stringify({key: saveKey, action:'add', text, date: dt ? dt.value : ''})});
      if(r.ok){ msg(`已保存 ${w.start} 当周评价`); await loadHistory(w.start); }
      else { stEl.textContent = '保存失败'; msg('保存失败：'+(r.error||''), false); btn.disabled=false; }
    }catch(e){ stEl.textContent = '保存失败'; msg('保存失败：'+e, false); btn.disabled=false; }
  };
}
function renderHistRaces(races, today){
  const host = $('#histRaceList'); if(!host) return;
  const past = (races||[]).filter(r=> r.date && r.date <= today).sort((a,b)=> (raceEndOf(b)||'').localeCompare(raceEndOf(a)||''));
  if(!past.length){ host.innerHTML = '<div class="hint">暂无历史比赛记录（比赛日当天及以前会出现在这里）。</div>'; return; }
  host.innerHTML = past.map(r=>{
    const map = raceScheduleMap(r);
    const active = Object.keys(map).sort();
    const n = active.length || 1;
    const multi = raceEndOf(r) > r.date;
    const detail = active.length > 1
      ? active.map(iso=>`<div class="hr-line">${fmtMD(iso)} · ${esc((map[iso]&&map[iso].length)?fmtSubs(map[iso]):(r.event||'比赛'))}</div>`).join('')
      : '';
    return `<div class="hr-item">
      <div class="hr-date">${esc(raceRangeLabel(r))}${multi?` <span class="rc-tag">多日赛 ${n} 天</span>`:''}</div>
      <div class="hr-line">${esc(r.location||'—')} · ${esc(raceEventSummary(r))}</div>
      ${detail}
      <div class="hr-ops"><button class="mini ghost" data-race-edit="${esc(r.id)}">改</button><button class="mini ghost" data-race-del="${esc(r.id)}">删</button></div>
    </div>`;
  }).join('');
  bindRaceOps(host);
}
async function loadHistoryMonth(y, m){
  const r = await api(`/api/history?year=${y}&month=${m}`);
  if(!r || r.error){ msg('历史计划加载失败：' + ((r&&r.error)||'未知错误'), false); return; }
  histData = r;
  renderHistory();
}
$('#histPrevMonth').onclick = ()=>{ if(!histData) return; let y=histData.year, m=histData.month-1; if(m<1){m=12; y--;} loadHistoryMonth(y, m); };
$('#histNextMonth').onclick = ()=>{ if(!histData) return; let y=histData.year, m=histData.month+1; if(m>12){m=1; y++;} loadHistoryMonth(y, m); };
$('#histToday').onclick = ()=>{ histData = null; loadHistory(); };
$('#histGrid').onclick = (e)=>{
  const el = e.target.closest('[data-week]'); if(!el) return;
  loadHistory(el.dataset.week);
};
$('#histDelWeek').onclick = async () => {
  const w = histData && histData.week;
  if(!w || w.source !== '已保存'){ msg('当前查看的周没有已保存的计划留档', false); return; }
  const title = `${w.week_year} 年第 ${w.week_no} 周（${w.start} ~ ${w.end}）`;
  if(!confirm(`删除 ${title} 已保存的计划？\n\n只删除这一周的留档：该周在「历史计划」「回到计划」中不再有已保存记录；当周评价、RPE 与实际活动记录保留，当前常规/目标训练计划不受影响。`)) return;
  const btn = $('#histDelWeek'); btn.disabled = true;
  try{
    const r = await api('/api/plan/delete_week', {method:'POST', body:JSON.stringify({week: w.week_key})});
    if(r.ok){ msg(`已删除 ${title} 的已保存计划`); await loadHistory(w.start); }
    else { msg('删除失败：'+(r.error||''), false); updateHistDelBtn(w); }
  }catch(e){ msg('删除失败：'+e, false); updateHistDelBtn(w); }
};

// ---------- 目标训练 ----------
// 长期目标计划：按周查阅（上一周/下一周/回到本周）+ 显示 ISO 周与 Cycle/阶段位置 + 保存为当周计划
let goalData = null;   // {plan, week_state, body_score, ...}
function goalSavedInfo(st){ return st && st.saved_at ? `已保存为当周计划于 ${fmtDateTime(st.saved_at)}` : ''; }
function goalBodyScoreText(bs){
  if(bs && bs.available && bs.latest){
    const l = bs.latest;
    return `当前身体状态评分 ${esc(l.score)}/100（${esc(l.label)}，${esc(l.date)}；近 ${esc(bs.count)} 天均值 ${esc(bs.avg)}）· 生成时自动参考`;
  }
  return '当前身体状态评分：暂无近 7 天身体日汇总数据（可在「身体基础」页同步身体状态）';
}
function renderGoalStartControls(plan){
  const sc = $('#goalStartCycle'), sw = $('#goalStartWeek'); if(!sc || !sw) return;
  const ov = (plan && plan.overview) || [];
  const prevSel = sc.value;
  sc.innerHTML = `<option value="">从头开始（Cycle 1 第 1 周）</option>` + ov.map(c=>{
    const a = c.start_week||1, b = c.end_week||a;
    return `<option value="${esc(c.cycle)}">从 Cycle ${esc(c.cycle)}${c.phase?` · ${esc(c.phase)}`:''} 重新衔接（原第 ${esc(a)}-${esc(b)} 周）</option>`;
  }).join('');
  sc.value = ov.some(c=>String(c.cycle)===prevSel) ? prevSel : '';
  const fillWeeks = () => {
    const c = ov.find(x=>String(x.cycle)===sc.value);
    if(!c){ sw.innerHTML='<option value="1">第 1 周</option>'; sw.disabled = true; return; }
    const cw = Math.max(1, (c.end_week||1)-(c.start_week||1)+1);
    sw.innerHTML = Array.from({length:cw}, (_,i)=>`<option value="${i+1}">该 Cycle 第 ${i+1} 周（共 ${cw} 周）</option>`).join('');
    sw.disabled = false;
  };
  sc.onchange = fillWeeks;
  fillWeeks();
}
function renderGoalTarget(plan, target){
  const host = $('#goalTarget'); if(!host) return;
  if(!plan || !target || !target.parsed){ host.innerHTML=''; return; }
  const p = target.parsed||{}, a = target.assess||{};
  const bits=[];
  if(p.distance_name) bits.push(`${p.distance_name} ${p.distance_km} km`);
  if(p.time_str) bits.push(`目标成绩 ${p.time_str}`);
  if(p.pace_str) bits.push(`目标配速 ${p.pace_str}/km`);
  if(p.date) bits.push(`目标日期 ${p.date}${target.weeks?`（共 ${target.weeks} 周）`:''}`);
  if(!bits.length){ host.innerHTML=''; return; }
  let tail='';
  if(a.has_pace){
    const d = Number(a.delta_vs_threshold||0);
    const rel = d>0 ? `比当前阈值锚点快 ${Math.abs(d).toFixed(1).replace(/\.0$/,'')} s/km`
              : (d<0 ? `比当前阈值锚点慢 ${Math.abs(d).toFixed(1)} s/km` : '与当前阈值锚点持平');
    const cls = a.level_key==='aggressive'?'bad':(a.level_key==='hard'?'warn':(a.level_key==='challenging'?'mid':'ok'));
    let extra='';
    if(a.level_key==='aggressive' && a.suggested_time) extra = `；按当前锚点建议现实目标约 ${a.suggested_time}（${a.suggested_pace}/km）`;
    tail = ` · ${esc(rel)} · <span class="gt-lv ${cls}">${esc(a.level_label||'')}</span>${extra?esc(extra):''}`;
  }
  host.innerHTML = `<div class="gt-line"><b>目标解析</b>：${esc(bits.join(' · '))}${tail}</div>`;
}
function renderGoal(plan, st, bodyScore, target){
  if($('#clearGoal')) $('#clearGoal').disabled = !plan;
  if($('#goalBodyScore')) $('#goalBodyScore').innerHTML = goalBodyScoreText(bodyScore);
  renderGoalStartControls(plan);
  if(!plan){
    $('#goalMeta').textContent='';
    $('#goalOverview').innerHTML=''; $('#goalCycle').innerHTML='';
    renderGoalTarget(null, null);
    if($('#goalWeekBar')) $('#goalWeekBar').innerHTML='';
    $('#goalDays').innerHTML='<p class="hint">尚未生成目标训练计划：填目标与日期后点上方按钮。</p>';
    return;
  }
  let meta = `生成于 ${plan.generated_at||'—'} · 总周数 ${plan.total_weeks||'—'} 周 · 每周 ${plan.days_per_week||'—'} 天`;
  if(plan.resume){
    meta += ` · 断档续接：自原 Cycle ${esc(plan.resume.from_cycle)} 第 ${esc(plan.resume.from_week_in_cycle)} 周起（原计划共 ${esc(plan.resume.orig_total_weeks)} 周，断档约 ${esc(plan.resume.break_weeks)} 周 → 本次剩余 ${esc(plan.total_weeks)} 周）`;
  }
  $('#goalMeta').textContent = meta;
  if(plan.days_per_week && $('#goalDpw')) $('#goalDpw').value = plan.days_per_week;
  if(plan.goal && !$('#goalText').value) $('#goalText').value = plan.goal;
  if(plan.goal_date && !$('#goalDate').value) $('#goalDate').value = plan.goal_date;
  const ov = plan.overview||[];
  $('#goalOverview').innerHTML = `<h3 style="margin:4px 0 10px;font-size:15px">计划总览（按 Cycle 分阶段）</h3><div class="overview-list">` +
    (ov.length ? ov.map(c=>{
      const cur = st && st.in_range && String(c.cycle)===String(st.cycle);
      return `<div class="ov-card${cur?' cur':''}">
        <div class="ovh">Cycle ${esc(c.cycle)} · ${esc(c.phase||'')}${cur?' <span class="rc-tag" style="background:var(--tint-brand);color:var(--brand)">当前查看</span>':''}</div>
        <div class="ovw">${esc(c.weeks||'')}${c.days_per_week?` · 每周 ${esc(c.days_per_week)} 天`:''}</div>
        <p>${esc(c.focus||'')}</p>
        ${c.key?`<p><b>关键：</b>${esc(c.key)}</p>`:''}
      </div>`;
    }).join('') : '<p class="hint">（无总览数据）</p>') + `</div>`;
  const inR = st && st.in_range;
  const wLine = inR ? ` · ${st.week_year} 年第 ${st.week_no} 周（${st.week_start} ~ ${st.week_end}）· Cycle ${st.cycle}${st.cycle_phase?`（${st.cycle_phase}）`:''} · 该 Cycle 第 ${st.week_in_cycle}/${st.cycle_week_total} 周 · 计划第 ${st.abs_week}/${st.total_weeks} 周` : '';
  const wp = (st && st.weekly) || {};
  const themeTxt = inR ? (wp.focus || st.cycle_summary || plan.cycle_summary || '—') : (plan.cycle_summary || '—');
  $('#goalCycle').innerHTML = `<div class="cycle"><b>目标：</b>${esc(plan.goal||'—')}${plan.goal_date?`　<span class="hint">目标日期 ${esc(plan.goal_date)}</span>`:''}${wLine?`<br><b>本周位置</b>：${esc(wLine.replace(/^ · /,''))}`:''}<br><b>本周思路</b>：${esc(themeTxt)}${inR && wp.key?`<br><b>本周关键课</b>：${esc(wp.key)}`:''}</div>`;
  renderGoalTarget(plan, target || (goalData && goalData.target));
  renderGoalWeek(plan, st);
}
function renderGoalWeek(plan, st){
  const bar = $('#goalWeekBar'), host = $('#goalDays');
  if(!bar || !host) return;
  if(!st){ bar.innerHTML=''; host.innerHTML=''; return; }
  const wkLabel = `${st.week_year} 年第 ${st.week_no} 周（${st.week_start} ~ ${st.week_end}）`;
  let badges = '', actions = '', body = '';
  if(st.in_range){
    badges = `<span class="gwb-badge">Cycle ${esc(st.cycle)}${st.cycle_phase?` · ${esc(st.cycle_phase)}`:''}</span>`
      + `<span class="gwb-sub">该 Cycle 第 ${esc(st.week_in_cycle)}/${esc(st.cycle_week_total)} 周</span>`
      + `<span class="gwb-sub">计划第 ${esc(st.abs_week)}/${esc(st.total_weeks)} 周</span>`
      + (st.saved_at ? `<span class="gwb-saved">已保存 ${esc(fmtDateTime(st.saved_at))}</span>` : '');
    actions = `<button class="ghost mini" id="goalPrevWeek" ${st.abs_week<=1?'disabled':''}>‹ 上一周</button>
      <button class="ghost mini" id="goalNextWeek" ${st.abs_week>=st.total_weeks?'disabled':''}>下一周 ›</button>
      <button class="ghost mini" id="goalBackThisWeek">回到本周</button>
      <button class="mini" id="goalSaveWeekBtn" ${st.has_detail?'':'disabled'} title="${st.has_detail?'把当前查看的这一周保存为该年份周次的当周计划（历史计划可查）':'该周详细课表尚未生成，请先生成'}">保存为当周计划</button>`;
    if(st.has_detail){
      const days = st.days || [];
      const key = weekKey(days, 'goal');
      const planForView = Object.assign({}, plan, {days});
      host.innerHTML = renderDays(days, {editable:false, history:true}) + weekSummaryHtml(planForView, days, key);
      bindReview('#goalDays', key);
      loadReview('#goalDays', key);
    } else {
      const w = st.weekly || {};
      host.innerHTML = `<div class="goal-week-empty">
        <div class="gwe-title">${esc(wkLabel)} · Cycle ${esc(st.cycle)} · ${esc(st.cycle_phase)} · 该 Cycle 第 ${esc(st.week_in_cycle)}/${esc(st.cycle_week_total)} 周</div>
        <div class="gwe-row"><b>本周主题</b>：${esc(w.focus||'—')}</div>
        ${w.key?`<div class="gwe-row"><b>本周关键课</b>：${esc(w.key)}</div>`:''}
        <div class="gwe-row"><b>本周可训练天数</b>：${esc(st.days_per_week)} 天</div>
        <div class="gwe-hint">该周详细课表尚未生成。点下方按钮由 AI 按所在 Cycle/阶段、上一周课表、最新身体状态评分、近 28 天 RPE 与周总结酸痛、经期阶段生成（约 1–2 分钟）；生成后可逐日查看，并「保存为当周计划」写入历史计划。</div>
        <button id="goalGenWeekBtn">生成本周详细课表（AI，约 1–2 分钟）</button>
      </div>`;
    }
  } else {
    const jumpTxt = st.before_plan ? '查看计划第 1 周' : '查看计划最后一周';
    actions = `<button class="ghost mini" id="goalJumpPlanWeek">${jumpTxt}</button><button class="ghost mini" id="goalBackThisWeek">回到本周</button>`;
    body = `<div class="goal-week-empty"><div class="gwe-title">${esc(wkLabel)} 不在目标计划范围内</div>
      <div class="gwe-row">当前目标计划共 <b>${esc(st.total_weeks)}</b> 周，起始周一 <b>${esc(st.start_monday)}</b>（第 1 周）。</div>
      <div class="gwe-hint">可用「${jumpTxt}」进入计划范围，或用上方「上一周 / 下一周」翻阅。</div></div>`;
    host.innerHTML = body;
  }
  bar.innerHTML = `<div class="gwb-left"><div class="gwb-title">${esc(wkLabel)}</div><div class="gwb-meta">${badges}</div></div><div class="gwb-actions">${actions}</div>`;
  bindGoalWeekHandlers(st);
}
async function genGoalWeek(st){
  const btn = $('#goalGenWeekBtn');
  if(btn){ btn.disabled = true; btn.textContent = '生成中…（约 1–2 分钟，请勿关闭页面）'; }
  msg(`正在生成 ${st.week_year} 年第 ${st.week_no} 周（Cycle ${st.cycle} 第 ${st.week_in_cycle}/${st.cycle_week_total} 周）详细课表，约需 1–2 分钟…`, true, true);
  try{
    const r = await api('/api/goal/week/generate', {method:'POST', body:JSON.stringify({week:st.week_key})});
    if(r.ok){
      await loadGoal(st.week_start);
      msg(`已生成 ${st.week_year} 年第 ${st.week_no} 周详细课表（Cycle ${st.cycle} · ${st.cycle_phase}）`);
    } else {
      msg('生成失败：'+(r.error||'未知错误'), false);
      if(btn){ btn.disabled = false; btn.textContent = '生成本周详细课表（AI，约 1–2 分钟）'; }
    }
  }catch(e){ msg('请求失败：'+e, false); if(btn){ btn.disabled = false; btn.textContent = '生成本周详细课表（AI，约 1–2 分钟）'; } }
}
async function saveGoalWeek(st){
  if(!st.has_detail){ msg('该周详细课表尚未生成，请先生成本周课表', false); return; }
  if(st.saved_at){
    if(!confirm(`${st.week_year} 年第 ${st.week_no} 周计划已于 ${fmtDateTime(st.saved_at)} 保存过，是否覆盖？`)) return;
  }
  const btn = $('#goalSaveWeekBtn');
  if(btn){ btn.disabled = true; btn.textContent = '保存中…'; }
  try{
    const r = await api('/api/goal/save_week', {method:'POST', body:JSON.stringify({week:st.week_key})});
    if(r.ok){
      await loadGoal(st.week_start);
      msg(`已把 ${r.week_year} 年第 ${r.week_no} 周保存为当周计划（${r.week_start} ~ ${r.week_end}），可在「历史计划」查看`);
    } else { msg('保存失败：'+(r.error||''), false); if(btn){ btn.disabled = false; btn.textContent = '保存为当周计划'; } }
  }catch(e){ msg('保存失败：'+e, false); if(btn){ btn.disabled = false; btn.textContent = '保存为当周计划'; } }
}
function bindGoalWeekHandlers(st){
  const prev = $('#goalPrevWeek'); if(prev) prev.onclick = () => loadGoal(addDaysISO(st.week_start, -7));
  const next = $('#goalNextWeek'); if(next) next.onclick = () => loadGoal(addDaysISO(st.week_start, 7));
  const back = $('#goalBackThisWeek'); if(back) back.onclick = () => loadGoal();
  const jump = $('#goalJumpPlanWeek');
  if(jump) jump.onclick = () => loadGoal(st.before_plan ? st.start_monday : addDaysISO(st.start_monday, (Math.max(1, st.total_weeks) - 1) * 7));
  const sv = $('#goalSaveWeekBtn'); if(sv) sv.onclick = () => saveGoalWeek(st);
  const gn = $('#goalGenWeekBtn'); if(gn) gn.onclick = () => genGoalWeek(st);
}
let goalVer = null;
async function loadGoal(weekMon){
  const q = weekMon ? ('?week=' + encodeURIComponent(weekMon)) : '';
  const r = await api('/api/goal' + q);
  goalVer = r.version ?? null;
  goalData = r;
  renderGoal(r.plan, r.week_state, r.body_score, r.target);
}
$('#clearGoal').onclick = async () => {
  if(!confirm('删除当前目标训练计划？删除后此页恢复空白，不影响常规训练计划（已保存为当周计划的历史档案不会被删除）。')) return;
  const r = await api('/api/goal/clear', {method:'POST', body:'{}'});
  if(r.ok){
    $('#goalText').value = ''; $('#goalDate').value = '';
    goalVer = r.version ?? 0;
    renderGoal(null, null, null);
    refreshStatus();
    msg('目标训练计划已删除，可重新填写目标后再生成');
  } else msg('删除失败：'+r.error, false);
};
$('#genGoal').onclick = async () => {
  const goal = $('#goalText').value.trim();
  if(!goal){ msg('请填写训练目标', false); return; }
  const dpw = parseInt($('#goalDpw').value)||4;
  const startCycle = $('#goalStartCycle') ? $('#goalStartCycle').value : '';
  const startWeek = startCycle && $('#goalStartWeek') ? ($('#goalStartWeek').value || '1') : '';
  const payload = {goal, goal_date:$('#goalDate').value, days_per_week:dpw};
  if(startCycle){
    if(!confirm(`将从原计划的 Cycle ${startCycle} 第 ${startWeek} 周重新衔接：以本周一为起点重新生成剩余周数并替换当前目标计划（已保存为当周计划的历史档案不受影响）。确定？`)) return;
    payload.start_cycle = parseInt(startCycle);
    payload.start_week = parseInt(startWeek) || 1;
  }
  msg('生成中，调用 LLM 约需 1-2 分钟，请勿关闭页面…', true, true);
  $('#genGoal').disabled = true;
  try{
    const r = await api('/api/goal/generate', {method:'POST', body:JSON.stringify(payload)});
    if(r.ok){
      await loadGoal();
      const rsv = r.plan && r.plan.resume;
      msg(`目标训练计划已生成（总 ${r.plan ? r.plan.total_weeks : '—'} 周${rsv ? `，断档续接自原 Cycle ${rsv.from_cycle} 第 ${rsv.from_week_in_cycle} 周` : ''}）`);
    }
    else msg('生成失败：'+r.error, false);
  }catch(e){ msg('请求失败：'+e, false); }
  finally{ $('#genGoal').disabled=false; }
};

// ---------- 导出佳明 FIT 课程 ----------
function renderFitOut(box, d){
  const files=(d.files||[]).filter(f=>!f.error);
  const items=files.map(f=>`<li><b>${esc(f.plan)}</b> ${esc(f.date)} ${esc(f.weekday||'')} · ${esc(f.title)} <span class="hint">${esc(f.kind)} · ${esc(f.steps)} 个步骤 · 约 ${esc(f.duration_min)} 分钟</span></li>`).join('');
  const errs=(d.errors||[]).length ? `<div class="hint" style="color:var(--danger)">${esc(d.errors.map(e=>e.date+' '+e.title+'：'+e.error).join('；'))}</div>` : '';
  const warns=(d.warnings||[]).length ? `<div class="hint" style="color:var(--warn)">${esc(d.warnings.join('；'))}</div>` : '';
  box.innerHTML = `<div class="fit-head"><b>已生成 ${esc(d.count)} 个佳明课程（.fit）</b><a class="dlbtn" href="/api/garmin/download" download>下载 ZIP</a><span class="hint">已保存到 ${esc(d.dir)}</span></div>`
    + `<ol class="fit-list">${items||'<li>没有可导出的训练日</li>'}</ol>${errs}${warns}`
    + `<div class="hint">解压后把 .fit 复制到手表 <code>GARMIN/NewFiles</code>（没有该文件夹就新建一个；也可放 <code>GARMIN/Workouts</code>），拔掉数据线后到手表「训练 → 我的训练 / 训练课程」里选择。课程只导入手表本地，不会写进 Garmin Connect 日历；重新导出会覆盖之前导出的文件。</div>`;
  box.style.display='block';
}
async function exportGarmin(boxId, btn, plans){
  btn.disabled=true;
  try{
    const payload = Array.isArray(plans) ? JSON.stringify({plans}) : '{}';
    const r=await fetch('/api/garmin/export',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json'},body:payload});
    const d=await r.json();
    if(!d.ok){ msg('导出失败：'+(d.error||'未知错误'), false); return; }
    renderFitOut($('#'+boxId), d);
    msg(`已导出 ${d.count} 个佳明课程，可下载 ZIP 或到导出文件夹拷到手表`);
  }catch(e){ msg('导出失败：'+e, false); }
  finally{ btn.disabled=false; }
}
// 常规页只导出常规训练，目标页只导出目标训练：ZIP 内不会出现另一个计划的内容
$('#exportFit').onclick = () => exportGarmin('fitOutRegular', $('#exportFit'), ['regular']);
$('#exportFitGoal').onclick = () => exportGarmin('fitOutGoal', $('#exportFitGoal'), ['goal']);

// ---------- 经期记录 ----------
let calY=null, calM=null, cycleCache=null, cycPickSel=null;

function drawRing(ring, today){
  const C = today.cycle_length || 31;
  const cx=115, cy=115, r=88;
  let segs='';
  (ring||[]).forEach(seg=>{
    const startPct = (seg.start-1)/C*100;
    const lenPct = (seg.end-seg.start+1)/C*100;
    segs += `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${seg.color}" stroke-width="22"
      pathLength="100" stroke-dasharray="${lenPct} ${100-lenPct}" stroke-dashoffset="${-startPct}"
      transform="rotate(-90 ${cx} ${cy})"></circle>`;
  });
  let marker='';
  if(today.cycle_day){
    const ang = ((today.cycle_day-0.5)/C)*360 - 90;
    const rad = ang*Math.PI/180;
    const mx = cx + r*Math.cos(rad), my = cy + r*Math.sin(rad);
    marker = `<circle cx="${mx.toFixed(1)}" cy="${my.toFixed(1)}" r="7" fill="var(--glow)" stroke="var(--ink)" stroke-width="3"></circle>`;
  }
  const big = today.cycle_day ? today.cycle_day : '—';
  $('#ringWrap').innerHTML = `<svg viewBox="0 0 230 230" aria-label="周期环">${segs}${marker}</svg>
    <div class="ring-center"><div class="d">周期第</div><div class="big">${esc(big)}</div><div class="ph">${esc(today.phase_name||'无记录')}</div><div class="d">/ ${esc(C)} 天</div></div>`;
}

function renderCycle(){
  const d = cycleCache; if(!d) return;
  const t = d.today || {};
  if(t.phase_name && t.phase_name!=='无记录'){
    $('#cycToday').innerHTML = `当前：<span style="color:${(d.phase_meta[t.phase]||{}).color||'var(--ink)'}">${esc(t.phase_name)}</span> · 周期第 ${esc(t.cycle_day)}/${esc(t.cycle_length)} 天<br>起始 ${esc(t.cycle_start)} · 预测下次月经 ${esc(t.next_period)}`;
  } else {
    $('#cycToday').textContent = '当前：无经期记录';
  }
  const st = d.stats||{};
  $('#cycStats').textContent = st.count ? `时长：周期 ${esc(d.settings.cycle_length)} 天 · 经期 ${esc(d.settings.period_length)} 天（已记录 ${st.count} 次）` : '暂无经期记录';
  // 最近一年统计（帮助调整周期/经期参数）
  const sy = d.stats_year || {};
  if(sy.period_count){
    const sg = sy.suggest||{}, cur = sy.current||{};
    const diffC = sg.cycle_length!=null ? (cur.cycle_length - sg.cycle_length) : null;
    const diffP = sg.period_length!=null ? (cur.period_length - sg.period_length) : null;
    const cmp = [];
    if(diffC) cmp.push(`周期${diffC>0?'偏长':'偏短'} ${Math.abs(diffC)} 天`);
    if(diffP) cmp.push(`经期${diffP>0?'偏长':'偏短'} ${Math.abs(diffP)} 天`);
    $('#cycYear').innerHTML = `<div class="yr-title">最近一年统计 <span class="hint">${esc(sy.window.from)} ~ ${esc(sy.window.to)}</span></div>
      <div class="yr-grid">
        <div class="yr-kpi"><div class="k">经期次数</div><div class="v">${sy.period_count}<small> 次</small></div></div>
        <div class="yr-kpi"><div class="k">完整周期</div><div class="v">${sy.cycle_count}<small> 个</small></div></div>
        <div class="yr-kpi"><div class="k">周期长度（均值）</div><div class="v">${esc(sy.cycle_avg??'—')}<small> 天</small></div><div class="s">${sy.cycle_min}–${sy.cycle_max} 天 · 中位 ${esc(sy.cycle_median??'—')}</div></div>
        <div class="yr-kpi"><div class="k">经期时长（均值）</div><div class="v">${esc(sy.period_avg??'—')}<small> 天</small></div><div class="s">${sy.period_min}–${sy.period_max} 天 · 中位 ${esc(sy.period_median??'—')}</div></div>
      </div>
      <div class="yr-suggest">参考设置：周期 <b>${esc(sg.cycle_length??'—')}</b> 天 · 经期 <b>${esc(sg.period_length??'—')}</b> 天
        　<button class="ghost" id="applyAvg" style="padding:3px 10px">按均值填入参数</button>
        <span class="hint">${cmp.length?`（当前设定 ${cur.cycle_length}/${cur.period_length}，与均值相比：${cmp.join('、')}）`:'（当前设定与均值一致）'}</span></div>`;

    $('#cycTableWrap').innerHTML = `<h3 style="font-size:14px;margin:0 0 6px">最近一年周期明细</h3><table>
      <tr><th>经期开始</th><th>经期结束</th><th>经期时长</th><th>周期长度（距下次月经）</th></tr>` +
      (sy.rows||[]).map(r=>`<tr><td>${esc(r.start)}</td><td>${esc(r.end)}</td><td>${r.period_length} 天</td><td>${r.cycle_length?r.cycle_length+' 天':'—（最近一次）'}</td></tr>`).join('') +
      `</table><div class="hint" style="margin-top:6px">周期长度＝本次月经开始日到下次月经开始日的天数。上方「按均值填入参数」只填入输入框，需点「保存设置」才生效。</div>`;
    const btn = $('#applyAvg');
    if(btn) btn.onclick = ()=>{
      $('#cycLen').value = sg.cycle_length; $('#perLen').value = sg.period_length;
      msg('已按最近一年均值填入参数，点「保存设置」生效');
    };
  } else {
    $('#cycYear').innerHTML = '<div class="hint">最近一年暂无经期记录</div>';
    $('#cycTableWrap').innerHTML = '';
  }
  $('#cycLen').value = d.settings.cycle_length;
  $('#perLen').value = d.settings.period_length;
  renderCyclePredict(d.prediction, d.settings, t);
  renderCycleLast(d.last_period);
  // legend
  $('#cycLegend').innerHTML = Object.keys(d.phase_meta).map(k=>`<span><i style="background:${d.phase_meta[k].color}"></i>${esc(d.phase_meta[k].name)}</span>`).join('');
  drawRing(d.ring, t);
  renderMonth(d.month);
}

function fmtDayCN(iso){
  const m = String(iso||'').match(/(\d{4})-(\d{2})-(\d{2})/);
  if(!m) return esc(iso||'');
  const dt = new Date(+m[1], +m[2]-1, +m[3]);
  return `${+m[2]}/${+m[3]} 周${'日一二三四五六'[dt.getDay()]}`;
}
function renderCyclePredict(pred, settings, t){
  const box = $('#cycPredict'); if(!box) return;
  if(!pred || !pred.has_start){
    box.innerHTML = '<h4>本次经期预测</h4><div class="hint">尚未标记经期第一天。点上方「指定为经期第一天」后，将按设定经期长度实时生成该次经期的预测日子。</div>';
    return;
  }
  const today = localISO(new Date());
  const chips = (pred.days||[]).map(iso=>`<span class="cm-day${iso===today?' today':''}${iso<today?' past':''}" title="${esc(fmtDayCN(iso))}">${esc(iso.slice(5))}</span>`).join('');
  const title = pred.state==='current' ? '本次经期预测（开始日已按实际标记）' : '下次经期预测（尚未标记实际开始）';
  box.innerHTML = `<h4>${title}</h4>
    <div>预测经期：<b>${esc(pred.start)} ~ ${esc(pred.end)}</b> · 共 <b>${esc(pred.count)}</b> 天（设定经期 ${esc(settings.period_length)} 天，周期 ${esc(settings.cycle_length)} 天）</div>
    <div class="cm-days">${chips}</div>
    <div class="hint" style="margin-top:8px">${esc(pred.note||'')}${pred.day_of_cycle?` · 今天为本次经期第 ${esc(pred.day_of_cycle)} 天`:''} · 预计下次月经 ${esc(pred.next_period)}</div>`;
}
function renderCycleLast(last){
  const box = $('#cycLast'); if(!box) return;
  if(!last || !last.has_last){
    box.innerHTML = '<h4>上个经期实际时长</h4><div class="hint">' + esc((last&&last.message)||'暂无已确认的上个经期') + '</div>';
    return;
  }
  const gap = last.cycle_length!=null ? ` · 距本次开始间隔 <b>${esc(last.cycle_length)}</b> 天（实际周期）` : '';
  box.innerHTML = `<h4>上个经期实际时长</h4>
    <div><b>${esc(last.start)} ~ ${esc(last.end)}</b> · 实际持续 <b>${esc(last.duration)}</b> 天${gap}</div>
    <div class="hint" style="margin-top:8px">仅统计已确认结束日的经期；${last.unconfirmed_between?'中间存在结束日未确认的预测经期，不计入实际时长。':'标记新的经期开始日或「本次经期最后一天」后自动结算。'}</div>`;
}

function renderMonth(m){
  if(!m) return;
  calY = m.year; calM = m.month;
  $('#calTitle').textContent = `${m.year} 年 ${m.month} 月`;
  $('#calHead').innerHTML = ['周','周一','周二','周三','周四','周五','周六','周日'].map(h=>`<div>${h}</div>`).join('');
  const meta = (cycleCache && cycleCache.phase_meta) || {};
  const byDate = {};
  (m.days||[]).forEach(day=>{ if(day.date) byDate[day.date] = day; });
  const today = localISO(new Date());
  const weeks = buildMonthWeeks(m.year, m.month);
  $('#calGrid').innerHTML = weeks.map(w=>{
    const cells = w.days.map(dd=>{
      const d = byDate[dd.date];
      const cls = ['hcal-day','plain'];
      if(!dd.in_month) cls.push('out');
      if(dd.date === today) cls.push('today');
      if(dd.in_month) cls.push('pickable');
      if(dd.date === cycPickSel) cls.push('picked');
      let tip = dd.date, bar = '';
      if(d && dd.in_month){
        const color = d.phase ? (meta[d.phase]||{}).color : null;
        const rec = d.recorded_period || d.recorded_ovulation;
        const tag = d.recorded_period ? '（已记录）' : (d.predicted_period ? '（预测经期）' : (rec ? '（已记录）' : '（预测）'));
        if(d.phase_name) tip += ` · ${d.phase_name}${tag}`;
        if(color) bar = `<span class="hbar" style="background:${color};opacity:${rec?1:.4}"></span>`;
      }
      return `<div class="${cls.join(' ')}"${dd.in_month?` data-pick="${dd.date}"`:''} title="${esc(tip)}"><span>${dd.day}</span>${bar}</div>`;
    }).join('');
    return `<div class="hcal-row"><span class="hcal-week static"><span class="hw-y">${w.week_year}年</span><span class="hw-n">第${w.week}周</span></span>${cells}</div>`;
  }).join('');
  $('#calGrid').querySelectorAll('[data-pick]').forEach(el=>{
    el.onclick = ()=>selectCycDate(el.dataset.pick);
  });
}

async function loadCycle(y, mo){
  if(y===undefined || mo===undefined){
    // keep current month if set, else today
    if(calY && calM){ y=calY; mo=calM; }
    else { y=undefined; mo=undefined; }
  }
  const q = (y && mo) ? `?year=${y}&month=${mo}` : '';
  const d = await api('/api/cycle'+q);
  cycleCache = d;
  if(!calY || !calM){ calY = d.month.year; calM = d.month.month; }
  if(!cycPickSel) cycPickSel = localISO(new Date());
  $('#cycPick').value = cycPickSel;
  renderCycle();
  // also list periods
  const ps = d.periods||[];
  $('#cycPeriods').innerHTML = ps.length
    ? '已记录经期：' + ps.map(p=>`${p.start} ~ ${p.end}${p.tentative?'<span style="color:var(--danger)">（预测结束）</span>':''} <button class="ghost" style="padding:1px 7px;font-size:11px" data-del="${p.start}">删</button>`).join('　')
    : '暂无经期记录';
  document.querySelectorAll('[data-del]').forEach(b=>b.onclick = async ()=>{
    if(!confirm('删除该条经期记录？')) return;
    await api('/api/cycle/periods', {method:'POST', body:JSON.stringify({action:'delete', start:b.dataset.del})});
    msg('已删除'); loadCycle(calY, calM);
  });
}

function selectCycDate(iso){
  if(!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return;
  cycPickSel = iso;
  $('#cycPick').value = iso;
  $('#cycPickHint').textContent = `已选 ${iso}（${fmtDayCN(iso)}）：点「指定为经期第一天」标记实际开始，或点「指定为本次经期最后一天」结算实际时长。`;
  if(cycleCache && cycleCache.month) renderMonth(cycleCache.month);
}

async function markCyclePeriod(action){
  const iso = $('#cycPick').value || cycPickSel || localISO(new Date());
  if(!/^\d{4}-\d{2}-\d{2}$/.test(iso)){ msg('请先选择有效日期', false); return; }
  const btn = action==='mark_start' ? $('#markStart') : $('#markEnd');
  btn.disabled = true;
  try{
    const r = await api('/api/cycle/periods', {method:'POST', body:JSON.stringify({[action==='mark_start'?'start':'end']:iso, action})});
    if(!r.ok){ msg('标记失败：'+(r.error||'未知错误'), false); return; }
    cycPickSel = iso;
    msg((r.notes||[]).join('；') || '已更新经期记录');
    await loadCycle(calY, calM);
    refreshStatus();
  }catch(e){ msg('标记失败：'+e, false); }
  finally{ btn.disabled = false; }
}
$('#cycPick').onchange = ()=>selectCycDate($('#cycPick').value);
$('#markStart').onclick = ()=>markCyclePeriod('mark_start');
$('#markEnd').onclick = ()=>markCyclePeriod('mark_end');

$('#calPrev').onclick = ()=>{
  if(!calY) return;
  let m = calM-1, y = calY; if(m<1){m=12; y--;}
  loadCycle(y,m);
};
$('#calNext').onclick = ()=>{
  if(!calY) return;
  let m = calM+1, y = calY; if(m>12){m=1; y++;}
  loadCycle(y,m);
};
$('#calToday').onclick = ()=>{ const d=new Date(); loadCycle(d.getFullYear(), d.getMonth()+1); };
$('#saveCycSettings').onclick = async ()=>{
  const C = parseInt($('#cycLen').value)||31;
  const P = parseInt($('#perLen').value)||7;
  const r = await api('/api/cycle/settings', {method:'POST', body:JSON.stringify({cycle_length:C, period_length:P})});
  if(r.ok){ msg('周期设置已保存'); loadCycle(calY, calM); refreshStatus(); }
  else msg('保存失败：'+r.error, false);
};

// ---------- RPE ----------
let rpeEditOld = null;
function localISO(d){ const p=n=>String(n).padStart(2,'0'); return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}`; }
function addDaysISO(iso, n){ const [y,m,d]=iso.split('-').map(Number); return localISO(new Date(y, m-1, d+n)); }

async function loadRpe(){
  const r = await api('/api/rpe');
  const arr = r.rpe||[];
  $('#rpeList').innerHTML = arr.length ? `<table><tr><th>日期</th><th>活动</th><th>RPE</th><th>备注</th><th>操作</th></tr>`+
    arr.map(x=>`<tr><td>${esc(x.date)}</td><td>${esc(x.activity||'')}</td><td><b>${esc(x.rpe)}</b></td><td>${esc(x.note||'')}</td><td><button class="ghost mini" data-rpe-edit="${esc(x.date)}">编辑</button> <button class="warn mini" data-rpe-del="${esc(x.date)}">删除</button></td></tr>`).join('')+`</table>`
    : '<p class="hint">暂无 RPE 反馈。录入后将在下次生成/重排时回流到计划。</p>';
  const byDate = {};
  arr.forEach(x => { byDate[x.date] = x; });
  document.querySelectorAll('[data-rpe-edit]').forEach(b => b.onclick = () => editRpe(byDate[b.dataset.rpeEdit]));
  document.querySelectorAll('[data-rpe-del]').forEach(b => b.onclick = () => delRpe(b.dataset.rpeDel));
  // 周总结里写的酸痛/不适描述：自动同步展示在 RPE 反馈页，并随计划生成上下文一起参考
  const soreBox = $('#rpeSoreList');
  if(soreBox){
    const rs = r.review_sore || [];
    soreBox.innerHTML = rs.length
      ? `<table><tr><th>日期</th><th>来源</th><th>周总结中的酸痛/不适描述</th></tr>` +
        rs.map(x=>`<tr><td>${esc(x.date||'—')}</td><td><span class="rc-tag">周总结同步</span></td><td>${esc(x.sore_text||'')}</td></tr>`).join('') + `</table>`
      : '<p class="hint">周总结中暂未出现酸痛/不适描述。在周总结里写到「酸、痛、紧、胀、抽筋、拉伤、不适」等会自动同步到这里，并在下次生成/重排计划时作为个人状态参考。</p>';
  }
}

function editRpe(item){
  if(!item) return;
  rpeEditOld = item.date;
  $('#rpeDate').value = item.date;
  $('#rpeAct').value = item.activity || '';
  $('#rpeVal').value = item.rpe;
  $('#rpeNote').value = item.note || '';
  $('#rpeEditingText').textContent = `正在编辑 ${item.date} 的记录：改完点「更新」`;
  $('#rpeEditing').hidden = false;
  $('#rpeAdd').textContent = '更新';
  $('#rpeForm').scrollIntoView({behavior:'smooth', block:'start'});
}

function cancelRpeEdit(keepDate){
  rpeEditOld = null;
  $('#rpeEditing').hidden = true;
  $('#rpeAdd').textContent = '保存';
  $('#rpeAct').value = '';
  $('#rpeVal').value = 5;
  $('#rpeNote').value = '';
  if(!keepDate) $('#rpeDate').value = localISO(new Date());
}

// RPE 变化后：按复选框决定是否把现有常规/目标计划按最新反馈重排（从明天起，若改的是旧记录则从今天起）
async function afterRpeChange(changedDate, savedText){
  const auto = $('#rpeAutoRegen') && $('#rpeAutoRegen').checked;
  const st = await api('/api/status');
  if(!auto){
    msg(savedText + '（未勾选自动重排，现有计划未改）');
    return;
  }
  if(!st.plan_exists && !st.goal_exists){
    msg(savedText + '；当前没有已生成的计划，无需重排。');
    return;
  }
  const today = localISO(new Date());
  const start_date = (changedDate && changedDate >= today) ? addDaysISO(today, 1) : today;
  const fails = [];
  if(st.plan_exists){
    msg(savedText + `。正在按最新 RPE 重排常规计划（从 ${start_date} 起 7 天，约 1–2 分钟）…`, true, true);
    const pr = await api('/api/plan');
    const dpw = (pr.plan && pr.plan.days_per_week) || 4;
    const g = await api('/api/plan/generate', {method:'POST', body:JSON.stringify({days_per_week: dpw, start_date})});
    if(!g.ok) fails.push('常规计划：' + g.error);
  }
  if(st.goal_exists){
    if(st.plan_exists) msg('常规计划已更新，正在重排目标计划（约 1–2 分钟）…', true, true);
    else msg(savedText + '。正在按最新 RPE 重排目标计划（约 1–2 分钟）…', true, true);
    const gr = await api('/api/goal');
    const gp = gr.plan || {};
    const wst = gr.week_state || {};
    if(!gp.goal){
      fails.push('目标计划：缺少目标原文，无法自动重排');
    } else if(wst.in_range && wst.week_key){
      // 保持长期目标计划的分阶段结构：只按最新反馈重排当前这一周，不重置整份多周计划
      const g = await api('/api/goal/week/generate', {method:'POST', body:JSON.stringify({week: wst.week_key, force: true})});
      if(!g.ok) fails.push('目标计划：' + g.error);
    } else {
      fails.push('目标计划：本周不在计划范围内，未重排');
    }
  }
  await Promise.all([loadRegular(), loadGoal(), refreshStatus(), loadRpe()]);
  if(fails.length) msg(savedText + '，但重排有失败：' + fails.join('；'), false);
  else msg(savedText + '，并按最新反馈重排了现有计划。');
}

async function delRpe(day){
  if(!confirm(`删除 ${day} 的 RPE 记录？（删除后也会按剩余反馈重排现有计划）`)) return;
  msg('删除中…', true, true);
  const r = await api('/api/rpe/delete', {method:'POST', body:JSON.stringify({date: day})});
  if(!r.ok){ msg('删除失败：'+r.error, false); return; }
  if(rpeEditOld === day) cancelRpeEdit();
  await loadRpe();
  await afterRpeChange(day, 'RPE 已删除');
}

$('#rpeDate').value = localISO(new Date());
$('#rpeCancelEdit').onclick = () => cancelRpeEdit();
$('#rpeAdd').onclick = async () => {
  const entry = {date:$('#rpeDate').value, activity:$('#rpeAct').value, rpe:parseInt($('#rpeVal').value), note:$('#rpeNote').value};
  if(!entry.date){ msg('请填日期', false); return; }
  if(!(entry.rpe >= 1 && entry.rpe <= 10)){ msg('RPE 需为 1–10', false); return; }
  const old_date = rpeEditOld;
  msg('保存中…', true, true);
  $('#rpeAdd').disabled = true;
  try{
    const r = await api('/api/rpe', {method:'POST', body:JSON.stringify({entry, old_date})});
    if(!r.ok){ msg('失败：'+r.error, false); return; }
    const savedText = old_date ? `RPE 已更新（${old_date} → ${entry.date}）` : 'RPE 已保存';
    cancelRpeEdit();
    await loadRpe();
    await afterRpeChange(entry.date, savedText);
  }catch(e){ msg('请求失败：'+e, false); }
  finally{ $('#rpeAdd').disabled = false; }
};

// ---------- 总览 / 轨迹 ----------
async function loadOverview(){
  const r = await api('/api/overview');
  const src = r.text||'（无数据）';
  const host = $('#ovText');
  if(window.BUHENG_MD && typeof window.BUHENG_MD.render === 'function') host.innerHTML = window.BUHENG_MD.render(src);
  else host.textContent = src;
}
async function loadTracks(){
  const r = await api('/api/tracks');
  const arr = r.tracks||[];
  const host = $('#trackList');
  if(!arr.length){ host.innerHTML = '<p class="hint">暂无轨迹</p>'; return; }
  const sections = [
    {key:'road', title:'路跑（累计上升和下降均 <75m）', tip:'与训练总览同口径；按配速衡量', cls:'road'},
    {key:'trail', title:'越野跑（累计上升或下降 ≥75m）', tip:'任一超阈值即算越野，含纯下坡；按爬升/下降与时长衡量', cls:'trail'}
  ];
  host.innerHTML = sections.map(g=>{
    const list = arr.filter(t=>(t.group||'trail')===g.key);
    if(!list.length) return '';
    const cards = list.map(t=>{
      const info = [];
      if(t.distance_km!=null) info.push(`${esc(t.distance_km)} km`);
      if(t.elevation!=null) info.push(`↑${esc(t.elevation)}m`);
      if(t.descent!=null) info.push(`↓${esc(t.descent)}m`);
      if(t.duration_min!=null) info.push(`${esc(t.duration_min)} 分钟`);
      if(t.pace) info.push(`${esc(t.pace)}`);
      if(t.avg_hr) info.push(`均心率 ${esc(t.avg_hr)}`);
      return `<div class="trk">
        ${t.svg?`<a href="${t.svg}" target="_blank" title="查看大图"><img src="${t.svg}" alt="轨迹图" loading="lazy"></a>`:'<div class="trk-nosvg">无轨迹图</div>'}
        <div class="trk-meta">
          <div class="trk-date"><b>${esc(t.date||'—')}</b>${t.time?` <span class="hint">${esc(t.time)}</span>`:''}${t.custom?' <span class="trk-custom-tag" title="在轨迹页手动添加的自定义轨迹">自定义</span>':''} <span class="hint">${esc(t.name||'')}${t.custom && t.place ? ' · ' + esc(t.place) : ''}</span></div>
          <div class="trk-info">${info.join(' · ')||'—'}</div>
          <div class="trk-links"><a href="${t.gpx}" download>下载 GPX</a>${t.svg?` · <a href="${t.svg}" target="_blank">轨迹大图</a>`:''} · <button type="button" class="map-toggle ${mapHasTrack(t.id)?'on':''}" data-track="${esc(t.id)}">${mapHasTrack(t.id)?'移出地图':'叠加到地图'}</button>${t.custom?` · <button type="button" class="trk-del" data-del="${esc(t.id)}" title="删除这条自定义轨迹（仅本机）">删除</button>`:''}</div>
        </div>
      </div>`;
    }).join('');
    return `<div class="trk-group">
      <h3><span class="badge ${g.cls}">${g.cls==='road'?'路跑':'越野'}</span> ${esc(g.title)} <span class="hint">· ${list.length} 条 · ${esc(g.tip)}</span></h3>
      <div class="grid">${cards}</div>
    </div>`;
  }).join('');
  mapTrackMeta = {};
  arr.forEach(t => { mapTrackMeta[t.id] = t; });
  renderMapSideList();
  document.querySelectorAll('.map-toggle').forEach(b => b.onclick = async () => {
    await toggleMapTrack(b.dataset.track);
    syncMapTrackUI();
  });
  document.querySelectorAll('.trk-del').forEach(b => b.onclick = async () => {
    const id = b.dataset.del;
    const rec = mapTrackMeta[id] || {};
    if(!confirm(`确认删除自定义轨迹「${rec.name || id}」？只删除这条手动添加的记录，原始轨迹不受影响。`)) return;
    try {
      const r = await api('/api/tracks/custom/delete', {method:'POST', body: JSON.stringify({id})});
      if(r && r.error) throw r;
      mapState.selected.delete(id);
      if(mapState.trackCache) delete mapState.trackCache[id];
      renderTrackLayers();
      await loadTracks();
      syncMapTrackUI();
      await refreshGroups();
      mapStatus('已删除自定义轨迹');
    } catch(e){ mapStatus('删除失败：' + (e.error || e.message || '未知错误'), true); }
  });
}

// ---------- 自定义轨迹：比赛不允许佩戴手表时，按时间/地点生成匀速直线跑 ----------
let ctPickMode = false;
function parsePaceToSec(v){
  let s = String(v ?? '').trim().replace(/[’′]/g, "'").replace(/[“”″]/g, '"');
  if(!s) return null;
  let m = s.match(/^(\d{1,2})\s*[:']\s*(\d{1,2})\s*"?$/);
  if(m){ const mm = +m[1], ss = +m[2]; if(ss >= 60) return null; return mm * 60 + ss; }
  m = s.match(/^(\d+(?:\.\d+)?)$/);
  if(m) return Math.round(parseFloat(m[1]) * 60);
  return null;
}
function fmtPaceSec(sec){ return `${Math.floor(sec / 60)}'${String(sec % 60).padStart(2, '0')}"`; }
function fillCustomTrackDefaults(){
  const d = new Date(), p = n => String(n).padStart(2, '0');
  if(!$('#ctDate').value) $('#ctDate').value = localISO(d);
  if(!$('#ctTime').value) $('#ctTime').value = `${p(d.getHours())}:${p(d.getMinutes())}`;
  if($('#ctLat').value === '' || $('#ctLon').value === ''){
    if(mapState.map){
      const c = mapState.map.getCenter();
      $('#ctLat').value = c.lat.toFixed(6);
      $('#ctLon').value = c.lng.toFixed(6);
    }
  }
}
function updateCustomTrackSummary(){
  const sum = $('#ctSummary'); if(!sum) return;
  const dur = parseFloat($('#ctDuration').value), pace = parsePaceToSec($('#ctPace').value);
  const dirSel = $('#ctDir');
  const dir = dirSel && dirSel.selectedOptions[0] ? dirSel.selectedOptions[0].textContent : '东';
  const lat = parseFloat($('#ctLat').value), lon = parseFloat($('#ctLon').value);
  if(!(dur >= 0.5 && dur <= 600)){ sum.textContent = '时长需在 0.5–600 分钟之间'; return; }
  if(!pace || pace < 120 || pace > 1800){ sum.textContent = '配速格式如 6\'00" 或 6:00（2\'00"–30\'00"/km）'; return; }
  const dist = dur * 60 / pace;
  const pts = Math.max(4, Math.round(dur * 60 / 5)) + 1;
  const pos = (isFinite(lat) && isFinite(lon)) ? `起点 ${lat.toFixed(6)}, ${lon.toFixed(6)}（WGS-84）` : '尚未选择起点';
  sum.innerHTML = `预计：<b>${esc(+dur.toFixed(2))} 分钟</b> · <b>${esc(fmtPaceSec(pace))}/km</b> → <b>${dist.toFixed(2)} km</b> · 方向 ${esc(dir)}（直线）· ${pts} 个点 ｜ ${esc(pos)}`;
}
function openCustomTrackModal(){
  fillCustomTrackDefaults();
  $('#ctState').textContent = '';
  updateCustomTrackSummary();
  $('#customTrackModal').classList.add('open');
  setTimeout(() => { const f = $('#ctDate'); if(f) f.focus(); }, 30);
}
function closeCustomTrackModal(){ const el = $('#customTrackModal'); if(el) el.classList.remove('open'); }
function cancelCustomTrackPick(){
  ctPickMode = false;
  if(mapState.map){ const mc = mapState.map.getContainer(); if(mc) mc.classList.remove('picking-point'); }
}
function startCustomTrackPick(){
  if(!mapState.map){ mapStatus('地图未初始化', true); return; }
  closeCustomTrackModal();
  ctPickMode = true;
  const mc = mapState.map.getContainer();
  if(mc) mc.classList.add('picking-point');
  mapStatus('请在地图上点击选择自定义轨迹的起点（Esc 取消）');
}
async function submitCustomTrack(){
  const state = $('#ctState');
  const date = $('#ctDate').value, time = $('#ctTime').value || '07:00';
  if(!date){ state.textContent = '请选择日期'; return; }
  const lat = parseFloat($('#ctLat').value), lon = parseFloat($('#ctLon').value);
  if(!isFinite(lat) || !isFinite(lon)){ state.textContent = '请填写或在地图上选择起点'; return; }
  if(lat < -90 || lat > 90 || lon < -180 || lon > 180){ state.textContent = '起点经纬度超出范围'; return; }
  const dur = parseFloat($('#ctDuration').value);
  if(!(dur >= 0.5 && dur <= 600)){ state.textContent = '时长需在 0.5–600 分钟之间'; return; }
  const pace = parsePaceToSec($('#ctPace').value);
  if(!pace || pace < 120 || pace > 1800){ state.textContent = '配速格式如 6\'00" 或 6:00（2\'00"–30\'00"/km）'; return; }
  const payload = {
    date, time,
    name: ($('#ctName').value || '').trim(),
    place: ($('#ctPlace').value || '').trim(),
    lat, lon, duration_min: dur, pace_sec: pace,
    bearing_deg: parseFloat($('#ctDir').value)
  };
  state.textContent = '正在生成…';
  $('#ctSave').disabled = true;
  try {
    const r = await api('/api/tracks/custom', {method:'POST', body: JSON.stringify(payload)});
    if(r && r.error) throw r;
    closeCustomTrackModal();
    await loadTracks();
    await toggleMapTrack(r.track.id, true);
    syncMapTrackUI();
    const t = r.track;
    mapStatus(`已添加自定义轨迹「${t.name}」：${t.date} ${t.time} · ${t.distance_km} km · ${t.duration_min} 分钟 · ${t.pace} · 方向 ${t.direction}`);
  } catch(e){ state.textContent = '生成失败：' + (e.error || e.message || '未知错误'); }
  finally { $('#ctSave').disabled = false; }
}
function bindCustomTrackControls(){
  const btn = $('#trackCustomBtn'); if(!btn) return;
  btn.onclick = openCustomTrackModal;
  $('#ctClose').onclick = closeCustomTrackModal;
  $('#ctCancel').onclick = closeCustomTrackModal;
  $('#ctSave').onclick = submitCustomTrack;
  $('#ctPickMap').onclick = startCustomTrackPick;
  $('#ctCenter').onclick = () => {
    if(!mapState.map) return;
    const c = mapState.map.getCenter();
    $('#ctLat').value = c.lat.toFixed(6);
    $('#ctLon').value = c.lng.toFixed(6);
    updateCustomTrackSummary();
  };
  ['#ctDuration','#ctPace','#ctDir','#ctLat','#ctLon','#ctPlace','#ctName'].forEach(sel => {
    const el = $(sel);
    if(el){ el.oninput = updateCustomTrackSummary; el.onchange = updateCustomTrackSummary; }
  });
  ['#ctDate','#ctTime'].forEach(sel => {
    const el = $(sel);
    if(el) el.onchange = updateCustomTrackSummary;
  });
}

// ---------- 身体基础：心率区间 + 跑鞋 ----------
let bodyVer = null, shoesVer = null;
const ZONE_COLORS = {Z1:'var(--zone-1)', Z2:'var(--zone-2)', Z3:'var(--zone-3)', Z4:'var(--zone-4)', Z5:'var(--zone-5)'};
async function loadBody(){
  const r = await api('/api/body');
  bodyVer = r.version ?? null;
  const d = r.body||{}, z = r.zones||{}, rhr = r.rhr || {};
  $('#bodyAge').value = d.age ?? '';
  $('#bodyRhr').value = d.resting_hr ?? '';
  $('#bodyHrMaxMethod').value = d.hr_max_method || 'tanaka';
  $('#bodyHrMaxManual').value = d.hr_max_manual ?? '';
  $('#bodyNote').value = d.note || '';
  $('#hrFormula').textContent = (z.formula||'') + ' ｜ ' + (z.hr_max_note||'') +
    (z.hr_max ? `（最大心率 ${z.hr_max} bpm，心率储备 ${z.hr_reserve} bpm）` : '');
  $('#zonePcts').innerHTML = (z.zones||[]).map(x=>
    `<label>${esc(x.zone)} <input type="number" min="1" max="99" step="1" id="zpct_${x.zone}_lo" value="${Math.round(x.lo_raw*100)}">–<input type="number" min="2" max="100" step="1" id="zpct_${x.zone}_hi" value="${Math.round(x.hi_raw*100)}"> %</label>`).join('');
  $('#zoneTable').innerHTML = `<table><tr><th>区间</th><th>强度（心率储备）</th><th>心率范围</th><th>用途</th></tr>` +
    (z.zones||[]).map(x=>`<tr>
      <td><span class="z-sample" style="background:${ZONE_COLORS[x.zone]||'var(--sub)'}">${esc(x.zone)}</span></td>
      <td>${esc(x.pct)}</td>
      <td>${x.low!=null?`${esc(x.low)}–${esc(x.high)} bpm`:'—'}</td>
      <td>${esc(x.desc)}</td></tr>`).join('') + `</table>`;
  // 静息心率：口径（自动/手动）+ 近 28 天趋势
  bodyRhrAuto = (d.resting_hr_source || 'garmin_28d_mean') !== 'manual';
  updateBodyRhrHint(d, rhr);
  const h = r.history || {};
  vizHist = {from: h.from || '', to: h.to || dateStr(new Date()), days: Array.isArray(h.days) ? h.days : []};
  bindBodyVizNav();
  renderBodyViz();
  const foot = $('#rhrFoot');
  if(foot) foot.textContent = '数据来源：佳明中国 Personal API（日汇总 + 睡眠汇总），本地保存于 data/body_daily.json（保留去年 1 月 1 日至今）。睡眠柱：底部为入睡时刻、顶部为醒来时刻，柱内深/浅/快速眼动/清醒按各期总时长占比分段示意（Personal API 不提供夜间分期时间轴）；身体电量为当日最高值（睡醒后达到）。各量表右上角可「上一月」回溯，或切换「年度总览」查看整年演化（年度视图中睡眠只画柱、不标数字）。';
  const autoBtn = $('#bodyRhrAutoBtn');
  if(autoBtn) autoBtn.onclick = () => {
    if(rhr.mean == null){ msg('暂无近 28 天静息心率均值，请先点「同步身体状态」拉取', false); return; }
    $('#bodyRhr').value = rhr.mean;
    bodyRhrAuto = true;
    updateBodyRhrHint({...d, resting_hr_source:'garmin_28d_mean', resting_hr_synced_at: d.resting_hr_synced_at}, rhr, true);
    msg('已填入近 28 天均值，点「保存参数」后恢复自动更新');
  };
  const rhrInput = $('#bodyRhr');
  if(rhrInput) rhrInput.oninput = () => {
    if(bodyRhrAuto){ bodyRhrAuto = false; updateBodyRhrHint({...d, resting_hr_source:'manual'}, rhr); }
  };
  const bs = $('#bodySyncState');
  if(bs && r.last_sync){ bs.textContent = syncStateText(r.last_sync); bs.classList.toggle('err', !r.last_sync.ok); }
}
function updateBodyRhrHint(d, rhr, pendingAuto=false){
  const el = $('#bodyRhrHint'); if(!el) return;
  const src = pendingAuto ? 'garmin_28d_mean' : (d.resting_hr_source || 'garmin_28d_mean');
  if(src === 'manual'){
    el.innerHTML = `静息心率口径：<b>手动填写</b>${d.resting_hr_manual_at?`（${esc(fmtSyncTime(d.resting_hr_manual_at))}）`:''} —— 同步手表时不会覆盖；点「用 28 天均值」可恢复自动。`;
  }else{
    el.innerHTML = `静息心率口径：<b>随同步自动更新为近 28 天均值</b>${d.resting_hr_synced_at?`（最近 ${esc(fmtSyncTime(d.resting_hr_synced_at))}）`:''}；当前近 28 天均值 <b>${rhr.mean!=null?esc(rhr.mean):'—'} bpm</b>（样本 ${rhr.count||0} 天）${pendingAuto?' · 待保存':''}。`;
  }
}
// ---------- 身体状态趋势图（静息心率 / 睡眠 / 身体电量；支持上一月回溯与年度总览） ----------
const VIZ_C = {sleepDeep:'var(--sleep-deep)', sleepLight:'var(--sleep-light)', sleepRem:'var(--sleep-rem)', sleepAwake:'var(--sleep-awake)'};
let vizHist = {from:'', to:'', days:[]}, vizResizeTimer = 0;
const VIZ_KEYS = ['rhr','sleep','battery'];
const vizNav = {
  rhr: {mode:'month', off:0, year:null},
  sleep: {mode:'month', off:0, year:null},
  battery: {mode:'month', off:0, year:null}
};
function pad2(n){ return String(n).padStart(2,'0'); }
function dateStr(d){ return d.getFullYear() + '-' + pad2(d.getMonth()+1) + '-' + pad2(d.getDate()); }
function parseD(s){ const a = String(s).split('-').map(Number); return new Date(a[0], (a[1]||1)-1, a[2]||1); }
function addDays(s, n){ const d = parseD(s); d.setDate(d.getDate() + n); return dateStr(d); }
function dayTs(s){ return parseD(s).getTime(); }
function daysDiff(a, b){ return Math.round((dayTs(b) - dayTs(a)) / 86400000); }
function fmtMD(ts){ const d = new Date(ts); return pad2(d.getMonth()+1) + '-' + pad2(d.getDate()); }
function hhmm(min){ min = ((Math.round(min) % 1440) + 1440) % 1440; return pad2(Math.floor(min/60)) + ':' + pad2(min%60); }
function fmtDur(min){ min = Math.round(min); const h = Math.floor(min/60), m = min%60; return h ? `${h}h${pad2(m)}m` : `${m}m`; }
function fmtDurShort(min){ min = Math.round(min); const h = Math.floor(min/60), m = min%60; return m ? `${h}h${pad2(m)}` : `${h}h`; }
function niceScale(min, max, maxTicks=5){
  if(min === max){ min -= 1; max += 1; }
  const raw = (max - min) / Math.max(1, maxTicks - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for(let v = lo; v <= hi + step * 1e-6; v += step) ticks.push(+v.toFixed(6));
  return {lo, hi, ticks};
}
// 按容器实测宽度出图（viewBox 宽度 = 容器像素宽），三列并排时文字仍按 1:1 像素显示
function chartW(host, min=240, fallback=420){
  const w = host.clientWidth || 0;
  return Math.max(min, Math.round(w || fallback));
}
// 横坐标：28 天窗口从起始日每 7 天一个刻度
function weekTicks(from, to, xOfDate, W, L, R){
  const span = Math.max(1, daysDiff(from, to));
  const ticks = [];
  for(let i = 0; i <= span; i += 7) ticks.push({x: xOfDate(i), label: addDays(from, i).slice(5)});
  if(ticks.length){ const lastX = xOfDate(span); if(lastX - ticks[ticks.length-1].x > 26) ticks.push({x: lastX, label: addDays(from, span).slice(5)}); }
  ticks.forEach(k => { k.anchor = k.x > W - R - 14 ? 'end' : (k.x < L + 14 ? 'start' : 'middle'); });
  return ticks;
}
// 横坐标：年度总览按自然月，每月一个刻度（1 月 … 12 月）
function monthTicks(from, xOfDate, midShift=0){
  const y = +String(from).slice(0, 4);
  const ticks = [];
  for(let m = 1; m <= 12; m++){
    const idx = daysDiff(from, `${y}-${pad2(m)}-01`) + midShift;
    ticks.push({x: xOfDate(idx), label: `${m}月`, anchor: 'middle'});
  }
  return ticks;
}
function bindVizHover(host, svg, W, H, pts, tipOf, hitPx){
  const tip = host.querySelector('.viz-tip');
  const guide = svg.querySelector('.viz-guide');
  const act = svg.querySelector('.viz-active');
  const hide = () => { tip.style.display = 'none'; if(guide) guide.style.display = 'none'; if(act) act.style.display = 'none'; };
  svg.addEventListener('mousemove', ev => {
    const r = svg.getBoundingClientRect();
    const vx = (ev.clientX - r.left) / r.width * W;
    let best = null, bd = 1e9;
    for(const p of pts){ const d = Math.abs(p.x - vx); if(d < bd){ bd = d; best = p; } }
    const lim = hitPx || (pts.length > 1 ? Math.max(4, (W / pts.length) * 0.95) : 30);
    if(!best || bd > lim){ hide(); return; }
    tip.innerHTML = tipOf(best);
    tip.style.display = 'block';
    if(guide){ guide.setAttribute('x1', best.x); guide.setAttribute('x2', best.x); guide.style.display = ''; }
    if(act){ act.setAttribute('cx', best.x); act.setAttribute('cy', best.y); act.style.display = ''; }
    const wr = host.getBoundingClientRect();
    const px = best.x / W * wr.width, py = (best.y || H/2) / H * wr.height;
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = Math.max(4, Math.min(wr.width - tw - 4, px - tw/2)) + 'px';
    tip.style.top = Math.max(2, py - th - 10) + 'px';
  });
  svg.addEventListener('mouseleave', hide);
}
// 折线图：静息心率 / 身体电量共用
function renderLineViz(host, o){
  const tr = o.trend || [];
  if(!tr.length){ host.innerHTML = `<div class="rhr-empty">${esc(o.emptyText || '暂无数据')}</div>`; return; }
  const W = chartW(host), H = 250, L = 38, R = 16, T = 26, B = 30;
  const vals = tr.map(x => +x.v);
  const sc = niceScale(Math.min(...vals), Math.max(...vals), 5);
  const span = Math.max(1, daysDiff(o.from, o.to));
  const idxOfDate = ds => daysDiff(o.from, ds);
  const xOfDate = i => L + i / span * (W - L - R);
  const yOf = v => T + (sc.hi - v) / (sc.hi - sc.lo) * (H - T - B);
  const pts = tr.map(x => ({ x: xOfDate(idxOfDate(x.date)), y: yOf(+x.v), date: x.date, v: +x.v }));
  const poly = pts.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  const baseY = (H - B).toFixed(1);
  const area = `${L},${baseY} ${poly} ${pts[pts.length-1].x.toFixed(1)},${baseY}`;
  const grids = sc.ticks.map(v => `<line x1="${L}" y1="${yOf(v).toFixed(1)}" x2="${W-R}" y2="${yOf(v).toFixed(1)}" stroke="var(--line)" stroke-width="1"/>` +
    `<text x="${L-6}" y="${(yOf(v)+3.4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--sub)">${+v.toFixed(2)}</text>`).join('');
  const ticks = o.tickMode === 'month' ? monthTicks(o.from, xOfDate) : weekTicks(o.from, o.to, xOfDate, W, L, R);
  const xt = ticks.map(k => `<line x1="${k.x.toFixed(1)}" y1="${H-B}" x2="${k.x.toFixed(1)}" y2="${H-B+4}" stroke="var(--line-strong)"/>` +
    `<text x="${k.x.toFixed(1)}" y="${H-9}" text-anchor="${k.anchor}" font-size="10.5" fill="var(--sub)">${k.label}</text>`).join('');
  const meanLine = (o.mean != null) ? (() => {
    const my = yOf(+o.mean);
    return `<line x1="${L}" y1="${my.toFixed(1)}" x2="${W-R}" y2="${my.toFixed(1)}" stroke="${o.color}" stroke-width="1" stroke-dasharray="4 3" opacity=".65"/>` +
      `<text x="${L+4}" y="${(my-5).toFixed(1)}" text-anchor="start" font-size="10" fill="${o.color}" stroke="var(--glow)" stroke-width="3" stroke-linejoin="round" paint-order="stroke">均值 ${esc(o.mean)}</text>`;
  })() : '';
  const dots = pts.map(p => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${pts.length > 120 ? 1.6 : 2.4}" fill="var(--glow)" stroke="${o.color}" stroke-width="${pts.length > 120 ? 1 : 1.5}"/>`).join('');
  const last = pts[pts.length-1];
  const lastLabel = `<circle cx="${last.x.toFixed(1)}" cy="${last.y.toFixed(1)}" r="${pts.length > 120 ? 2.4 : 3.4}" fill="${o.color}"/>` +
    `<text x="${(last.x > W - R - 44 ? last.x - 4 : last.x).toFixed(1)}" y="${(last.y-9).toFixed(1)}" text-anchor="${last.x > W - R - 44 ? 'end' : 'middle'}" font-size="11" font-weight="700" fill="${o.color}" stroke="var(--glow)" stroke-width="3" stroke-linejoin="round" paint-order="stroke">${esc(o.fmt(last.v))}</text>`;
  host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.aria)}">
    <path d="M ${area} Z" fill="${o.fill}"/>
    ${grids}${xt}
    ${meanLine}
    <polyline points="${poly}" fill="none" stroke="${o.color}" stroke-width="${pts.length > 120 ? 1.4 : 2}" stroke-linejoin="round" stroke-linecap="round"/>
    ${dots}${lastLabel}
    <line class="viz-guide" x1="0" y1="${T}" x2="0" y2="${H-B}" stroke="var(--line-strong)" stroke-width="1" stroke-dasharray="3 3" style="display:none"/>
    <circle class="viz-active" cx="0" cy="0" r="4.6" fill="${o.color}" stroke="var(--glow)" stroke-width="2" style="display:none"/>
  </svg><div class="viz-tip"></div>`;
  bindVizHover(host, host.querySelector('svg'), W, H, pts, p => o.tip(p), o.hitPx || 0);
}
// 睡眠柱图：底部为入睡时刻、顶部为醒来时刻（时间自下而上流逝），柱高=实际在床区间，柱内按分期总时长占比四色分段
function renderSleepViz(host, o){
  const tr = o.trend || [];
  if(!tr.length){ host.innerHTML = `<div class="rhr-empty">${esc(o.emptyText || '暂无数据')}</div>`; return; }
  const compact = !!o.compact;                  // 年度总览：不标柱顶数字
  const W = chartW(host), H = 250, L = 42, R = 14, T = compact ? 14 : 46, B = 28;
  const daysN = Math.max(1, daysDiff(o.from, o.to) + 1);
  const slot = (W - L - R) / daysN;
  const barW = compact ? Math.max(1, Math.min(4, slot * 0.85)) : Math.min(20, Math.max(5, slot * 0.66));
  const horizLbl = !compact && slot >= 30;
  // 以 15:00 为锚点把入睡换算成相对分钟（单位：分钟，15:00=0），跨零点连续且 17:00–07:00 入睡顺序单调
  const toRel = m => ((m - 900) % 1440 + 1440) % 1440;
  const recs = tr.map(x => {
    const idx = Math.max(0, daysDiff(o.from, x.date));
    const dur = Math.max(1, x.end_min - x.start_min);
    const s = toRel(x.start_min);
    return {...x, idx, s, e: s + dur, cx: L + (idx + 0.5) * slot};
  }).filter(r => r.idx < daysN);
  // 纵轴范围取稳健分位（剔除个别超长/异常记录主导坐标轴），再向下/向上取整到整点
  const sSorted = recs.map(r => r.s).sort((a, b) => a - b);
  const eSorted = recs.map(r => r.e).sort((a, b) => a - b);
  const qIdx = (arr, p) => arr[Math.max(0, Math.min(arr.length - 1, Math.floor((arr.length - 1) * p)))];
  const hiQ = eSorted[Math.max(0, Math.floor((eSorted.length - 1) * 0.98))];
  // 入睡端默认取真实最早时刻（不裁入睡）；仅当最早一条明显早于常规（>90 分钟，如白天小睡）时用 2% 分位兜底
  const s2 = sSorted[Math.min(sSorted.length - 1, Math.max(0, Math.ceil((sSorted.length - 1) * 0.02)))];
  const startBasis = (s2 - sSorted[0] > 90) ? s2 : sSorted[0];
  const relLo = Math.floor(startBasis / 60) * 60;
  let relHi = Math.ceil(Math.max(hiQ, relLo + 180) / 60) * 60;
  relHi = Math.min(relHi, relLo + 1320);          // 最多跨 22 小时，避免个别超长记录把纵轴撑成整日循环
  const spanRel = relHi - relLo;
  const tickStep = spanRel <= 540 ? 60 : (spanRel <= 960 ? 120 : 180);
  // 纵轴反向：rel 越小越靠下（入睡在底部），rel 越大越靠上（醒来在顶部）
  const yOf = rel => (H - B) - (Math.max(relLo, Math.min(relHi, rel)) - relLo) / Math.max(60, spanRel) * (H - T - B);
  let grids = '';
  for(let v = relLo; v <= relHi + 1; v += tickStep){
    const yy = yOf(v).toFixed(1);
    grids += `<line x1="${L}" y1="${yy}" x2="${W-R}" y2="${yy}" stroke="var(--line)" stroke-width="1"/>` +
      `<text x="${L-6}" y="${(+yy+3.4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="var(--sub)">${hhmm((900+v)%1440)}</text>`;
  }
  const xt = [];
  if(o.tickMode === 'month'){
    const y = +String(o.from).slice(0, 4);
    for(let m = 1; m <= 12; m++){
      const idx = daysDiff(o.from, `${y}-${pad2(m)}-01`) + 14;
      if(idx < 0 || idx >= daysN) continue;
      const cx = L + (idx + 0.5) * slot;
      xt.push(`<text x="${cx.toFixed(1)}" y="${H-8}" text-anchor="middle" font-size="${compact ? 9.5 : 10.5}" fill="var(--sub)">${m}月</text>`);
    }
  } else {
    for(let idx = 0; idx < daysN; idx += 7){
      const cx = L + (idx + 0.5) * slot;
      const anchor = cx > W - R - 14 ? 'end' : 'middle';
      xt.push(`<text x="${cx.toFixed(1)}" y="${H-8}" text-anchor="${anchor}" font-size="10.5" fill="var(--sub)">${daysDiff(o.from, o.to) >= idx ? addDays(o.from, idx).slice(5) : ''}</text>`);
    }
  }
  let bars = '', labels = '';
  for(const r of recs){
    const x = r.cx - barW / 2;
    const yBot = yOf(r.s), yTop = yOf(r.e), h = Math.max(1.5, yBot - yTop);
    const stages = [[r.deep_min, VIZ_C.sleepDeep], [r.light_min, VIZ_C.sleepLight], [r.rem_min, VIZ_C.sleepRem], [r.awake_min, VIZ_C.sleepAwake]];
    const tot = stages.reduce((a, b) => a + (b[0] || 0), 0) || 1;
    let cur = yBot;
    for(const [m, c] of stages){
      if(!(m > 0)) continue;
      const sh = h * m / tot;
      cur -= sh;
      bars += `<rect x="${x.toFixed(1)}" y="${cur.toFixed(2)}" width="${barW.toFixed(1)}" height="${Math.max(0.8, sh).toFixed(2)}" fill="${c}"/>`;
    }
    if(compact) continue;
    const txt = fmtDurShort(r.total_min);
    if(horizLbl){
      labels += `<text x="${r.cx.toFixed(1)}" y="${(yTop-6).toFixed(1)}" text-anchor="middle" font-size="11" fill="var(--sub)" stroke="var(--glow)" stroke-width="3" stroke-linejoin="round" paint-order="stroke">${txt}</text>`;
    }else{
      const fz = Math.max(8.5, Math.min(10.5, slot - 1.4));
      const ax = r.cx + fz * 0.28, ay = yTop - 6;
      labels += `<text x="${ax.toFixed(1)}" y="${ay.toFixed(1)}" text-anchor="start" font-size="${fz.toFixed(1)}" fill="var(--sub)" stroke="var(--glow)" stroke-width="3" stroke-linejoin="round" paint-order="stroke" transform="rotate(-90 ${ax.toFixed(1)} ${ay.toFixed(1)})">${txt}</text>`;
    }
  }
  host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.aria)}">
    ${grids}${xt}${bars}${labels}
    <line class="viz-guide" x1="0" y1="${T}" x2="0" y2="${H-B}" stroke="var(--line-strong)" stroke-width="1" stroke-dasharray="3 3" style="display:none"/>
  </svg><div class="viz-tip"></div>`;
  const pts = recs.map(r => ({x: r.cx, y: yOf(r.e), payload: r}));
  bindVizHover(host, host.querySelector('svg'), W, H, pts, p => {
    const r = p.payload;
    const wake = r.end_min % 1440;
    return `<b>${r.date}</b><br>入睡 ${hhmm(r.start_min)} → 醒来 ${hhmm(wake)}<br>总睡眠 <b>${fmtDur(r.total_min)}</b><br>` +
      `深 ${fmtDur(r.deep_min)} · 浅 ${fmtDur(r.light_min)} · 快速眼动 ${fmtDur(r.rem_min)}` +
      (r.awake_min ? ` · 醒 ${fmtDur(r.awake_min)}` : '');
  }, o.hitPx || (compact ? 4 : 0));
}

// ---- 窗口与导航：month=28 天滚动窗口（off 0 为近 28 天），year=自然年 ----
function vizLatest(){ return vizHist.to || dateStr(new Date()); }
function vizWin(key){
  const st = vizNav[key], latest = vizLatest();
  if(st.mode === 'year'){
    const y = st.year || +latest.slice(0, 4);
    return {mode:'year', year:y, from:`${y}-01-01`, to:`${y}-12-31`, label:`${y} 年`};
  }
  const off = Math.max(0, st.off | 0);
  const wTo = addDays(latest, -28 * off), wFrom = addDays(wTo, -27);
  return {mode:'month', off, from:wFrom, to:wTo, label: off === 0 ? '近 28 天' : `${wFrom.slice(5)} ~ ${wTo.slice(5)}`};
}
function vizCanPrev(key){
  const st = vizNav[key], latest = vizLatest();
  if(!vizHist.from) return false;
  if(st.mode === 'year') return (st.year || +latest.slice(0, 4)) > +vizHist.from.slice(0, 4);
  const nFrom = addDays(latest, -28 * (Math.max(0, st.off | 0) + 1) - 27);
  return nFrom >= vizHist.from;
}
function renderModule(key){
  const st = vizNav[key], win = vizWin(key), latest = vizLatest(), curYear = +latest.slice(0, 4);
  const period = $('#' + key + 'Period');
  if(period) period.textContent = '· ' + win.label;
  const prev = $('#' + key + 'NavPrev'), next = $('#' + key + 'NavNext'), modeBtn = $('#' + key + 'NavMode');
  if(win.mode === 'year'){
    if(prev){ prev.textContent = '‹ 上一年'; prev.disabled = !vizCanPrev(key); }
    if(next){ next.textContent = '下一年 ›'; next.disabled = win.year >= curYear; }
    if(modeBtn) modeBtn.textContent = '返回近 28 天';
  }else{
    if(prev){ prev.textContent = '‹ 上一月'; prev.disabled = !vizCanPrev(key); }
    if(next){ next.textContent = '下一月 ›'; next.disabled = win.off === 0; }
    if(modeBtn) modeBtn.textContent = '年度总览';
  }
  const rows = (vizHist.days || []).filter(d => d.d >= win.from && d.d <= win.to);
  const tickMode = win.mode === 'year' ? 'month' : 'week';
  const sum = $('#' + key + 'Summary');
  const range = win.mode === 'year' ? `${win.year} 年` : `${win.from} ~ ${win.to}`;
  if(key === 'rhr'){
    const tr = rows.filter(d => typeof d.rhr === 'number').map(d => ({date: d.d, v: d.rhr}));
    const mean = tr.length ? +(tr.reduce((a, x) => a + x.v, 0) / tr.length).toFixed(1) : null;
    renderLineViz($('#rhrTrend'), {
      trend: tr, from: win.from, to: win.to, tickMode,
      color: T()['--rhr'], fill: T()['--rhr-fill'], mean,
      fmt: v => `${v} bpm`, aria: `${win.label}静息心率趋势`,
      emptyText: `该时段暂无静息心率记录（${range}）—— 可点「同步身体状态」从佳明拉取。`,
      tip: p => `<b>${p.date}</b><br>静息心率 <b>${p.v} bpm</b>`,
      hitPx: win.mode === 'year' ? 5 : 0
    });
    if(sum){ sum.textContent = tr.length ? `均值 ${mean} bpm · ${tr.length} 天` : '暂无数据'; sum.title = tr.length ? range : ''; }
  }else if(key === 'battery'){
    const tr = rows.filter(d => typeof d.bat === 'number').map(d => ({date: d.d, v: d.bat}));
    const mean = tr.length ? +(tr.reduce((a, x) => a + x.v, 0) / tr.length).toFixed(1) : null;
    renderLineViz($('#batteryChart'), {
      trend: tr, from: win.from, to: win.to, tickMode,
      color: T()['--battery'], fill: T()['--battery-fill'], mean,
      fmt: v => `${v}`, aria: `${win.label}醒后身体电量峰值`,
      emptyText: `该时段暂无身体电量记录（${range}）—— 可点「同步身体状态」从佳明拉取。`,
      tip: p => `<b>${p.date}</b><br>醒后身体电量峰值 <b>${p.v}</b>`,
      hitPx: win.mode === 'year' ? 5 : 0
    });
    if(sum){ sum.textContent = tr.length ? `均值 ${mean} · ${tr.length} 天` : '暂无数据'; sum.title = tr.length ? range : ''; }
  }else{
    const tr = rows.filter(d => d.sl).map(d => ({
      date: d.d, total_min: d.sl.t, deep_min: d.sl.dp, light_min: d.sl.lt,
      rem_min: d.sl.rm, awake_min: d.sl.aw, start_min: d.sl.s, end_min: d.sl.e
    }));
    const avg = tr.length ? tr.reduce((a, x) => a + x.total_min, 0) / tr.length : null;
    renderSleepViz($('#sleepChart'), {
      trend: tr, from: win.from, to: win.to, tickMode, compact: win.mode === 'year',
      aria: `${win.label}睡眠时长与分期`,
      emptyText: `该时段暂无睡眠记录（${range}）—— 可点「同步身体状态」从佳明拉取。`,
      hitPx: win.mode === 'year' ? 10 : 0
    });
    if(sum){ sum.textContent = tr.length ? `平均 ${fmtDur(avg)} · ${tr.length} 天` : '暂无数据'; sum.title = tr.length ? range : ''; }
  }
}
function bodyVizStep(key, dir){
  const st = vizNav[key], latest = vizLatest(), curYear = +latest.slice(0, 4);
  if(st.mode === 'year'){
    const y = st.year || curYear;
    if(dir < 0 && vizCanPrev(key)) st.year = y - 1;
    if(dir > 0 && y < curYear) st.year = y + 1;
  }else if(dir < 0){
    if(vizCanPrev(key)) st.off = Math.max(0, st.off | 0) + 1;
  }else{
    st.off = Math.max(0, (st.off | 0) - 1);
  }
  renderModule(key);
}
function bodyVizMode(key){
  const st = vizNav[key], latest = vizLatest();
  if(st.mode === 'year'){ st.mode = 'month'; st.off = 0; st.year = null; }
  else { st.mode = 'year'; st.year = +latest.slice(0, 4); }
  renderModule(key);
}
function bindBodyVizNav(){
  VIZ_KEYS.forEach(key => {
    const p = $('#' + key + 'NavPrev'), n = $('#' + key + 'NavNext'), m = $('#' + key + 'NavMode');
    if(p) p.onclick = () => bodyVizStep(key, -1);
    if(n) n.onclick = () => bodyVizStep(key, 1);
    if(m) m.onclick = () => bodyVizMode(key);
  });
}
function renderBodyViz(){
  if(!vizHist.days || !vizHist.days.length) return;
  const lg = $('#sleepLegend');
  if(lg) lg.innerHTML =
    `<span><i style="background:${VIZ_C.sleepDeep}"></i>深睡眠</span>` +
    `<span><i style="background:${VIZ_C.sleepLight}"></i>浅睡眠</span>` +
    `<span><i style="background:${VIZ_C.sleepRem}"></i>快速眼动</span>` +
    `<span><i style="background:${VIZ_C.sleepAwake}"></i>中途清醒</span>`;
  renderModule('rhr');
  renderModule('sleep');
  renderModule('battery');
}
window.addEventListener('resize', () => {
  clearTimeout(vizResizeTimer);
  vizResizeTimer = setTimeout(() => { if(curTab === 'body') renderBodyViz(); }, 160);
});
$('#bodySave').onclick = async ()=>{
  const zone_pct = {};
  ['Z1','Z2','Z3','Z4','Z5'].forEach(z=>{
    const lo = parseFloat($('#zpct_'+z+'_lo').value), hi = parseFloat($('#zpct_'+z+'_hi').value);
    if(lo>0 && hi>lo && hi<=100) zone_pct[z] = [lo/100, hi/100];
  });
  const body = {
    age: $('#bodyAge').value ? parseInt($('#bodyAge').value) : null,
    resting_hr: parseFloat($('#bodyRhr').value) || 48,
    resting_hr_source: bodyRhrAuto ? 'garmin_28d_mean' : 'manual',
    hr_max_method: $('#bodyHrMaxMethod').value,
    hr_max_manual: $('#bodyHrMaxManual').value ? parseInt($('#bodyHrMaxManual').value) : null,
    note: $('#bodyNote').value,
    zone_pct
  };
  const r = await api('/api/body', {method:'POST', body:JSON.stringify(body)});
  if(r.ok){ msg('身体参数已保存'); loadBody(); }
  else msg('保存失败：'+r.error, false);
};

// ---------- 配速校准（RPE 体感量表） ----------
let paceData = null;
function paceTxt(sec){ sec=Math.round(sec); return `${Math.floor(sec/60)}'${String(sec%60).padStart(2,'0')}"`; }
function paceOptions(sel, chosen, lo=240, hi=450){
  if(!sel) return;
  const opts=[];
  for(let sec=hi; sec>=lo; sec-=5){
    const t=paceTxt(sec);
    opts.push(`<option value="${t}"${t===chosen?' selected':''}>${t}/km</option>`);
  }
  sel.innerHTML = opts.join('');
}
function syncPaceHighlight(){
  if(!paceData) return;
  const e=$('#calEasy')?.value, t=$('#calTempo')?.value;
  const v=$('#calVo2')?.value, r=$('#calRep')?.value, sp=$('#calSpeed')?.value;
  document.querySelectorAll('#paceScaleWrap tr[data-sec]').forEach(tr=>{
    const p=paceTxt(parseInt(tr.dataset.sec));
    tr.classList.toggle('hit-easy', p===e);
    tr.classList.toggle('hit-tempo', p===t);
    tr.classList.toggle('hit-vo2', p===v);
    tr.classList.toggle('hit-rep', p===r);
    tr.classList.toggle('hit-speed', p===sp);
    const tags=tr.querySelector('.pace-tags');
    if(tags) tags.innerHTML = (p===e?'<span class="pace-pill e">EASY</span>':'') + (p===t?'<span class="pace-pill t">TEMPO</span>':'')
      + (p===v?'<span class="pace-pill v">VO2max</span>':'') + (p===r?'<span class="pace-pill r">400m</span>':'') + (p===sp?'<span class="pace-pill s">200m</span>':'');
  });
}
async function loadPace(){
  const r = await api('/api/pace');
  paceData = r;
  const eff=r.effective||{}, scale=r.scale||[], sug=r.suggest||{};
  let now = `<b>当前生效</b>：easy <b>${esc(eff.easy)}</b>/km · tempo/阈值 <b>${esc(eff.tempo)}</b>/km · VO2max 间歇 <b>${esc(eff.vo2||'—')}</b>/km · 400m 重复 <b>${esc(eff.rep||'—')}</b>/km · 200m 短冲 <b>${esc(eff.speed||'—')}</b>/km ｜ 来源：${esc(eff.source_label||'—')}`;
  if(eff.source==='user'){
    now += ` <span class="hint">（已覆盖历史统计 ${esc(eff.stats_easy)} / ${esc(eff.stats_tempo)}${eff.updated_at?'；校准于 '+esc(eff.updated_at):''}${eff.note?'；备注：'+esc(eff.note):''}）</span>`;
  }else{
    now += ` <span class="hint">（尚未校准，下面选好并保存后才会覆盖统计值）</span>`;
  }
  $('#paceNow').innerHTML = now;
  if($('#methodList')){
    const ms = r.methods||[];
    $('#methodList').innerHTML = `<table class="pace-table"><tr><th>课型</th><th>目的</th><th>典型处方（按当前配速）</th><th>RPE</th><th>心率</th></tr>` +
      ms.map(x=>`<tr><td><b>${esc(x.name)}</b></td><td>${esc(x.purpose)}</td><td>${esc(x.rx)}</td><td>${esc(x.rpe)}</td><td>${esc(x.hr)}</td></tr>`).join('') + `</table>
      <div class="hint">资料依据：李卓业定向亚锦赛体能准备（阈值 82–90%HRmax、把 10km 节奏拆成 6×1600m 阈值间歇、有氧后 100–150m 加速跑）；芬兰/瑞士定向队周计划（每周 2–3 次高强度、以阈值为主，1–2 次力量，山坡 5–7×800m、公路 8×4min）；极化原则（低强度 75–85%）。业余 3–4 天/周不照搬一日双练，改为每周 1 次结构化质量课轮换：阈值间歇为主，每 7–10 天最多 1 次 VO2max 间歇或越野法特莱克/爬坡间歇。</div>`;
  }
  $('#paceScaleWrap').innerHTML = `<table class="pace-table"><tr><th>配速 /km</th><th>RPE</th><th>这个配速的体感</th><th>说话测试</th><th>适合用途</th><th></th></tr>` +
    scale.map(x=>`<tr data-sec="${esc(x.sec)}"><td><b>${esc(x.pace)}</b></td><td>${esc(x.rpe)}</td><td>${esc(x.feel)}</td><td>${esc(x.talk)}</td><td>${esc(x.use)}</td><td class="pace-tags"></td></tr>`).join('') + `</table>`;
  const chosenEasy = eff.source==='user' ? eff.easy : (sug.easy||"6'00\"");
  const chosenTempo = eff.source==='user' ? eff.tempo : (sug.tempo||"5'15\"");
  paceOptions($('#calEasy'), chosenEasy, 270, 450);
  paceOptions($('#calTempo'), chosenTempo, 255, 420);
  paceOptions($('#calVo2'), eff.vo2 || sug.vo2, 230, 360);
  paceOptions($('#calRep'), eff.rep || sug.rep, 195, 330);
  paceOptions($('#calSpeed'), eff.speed || sug.speed, 160, 290);
  $('#calNote').value = eff.note || '';
  $('#paceStatus').textContent = eff.source==='user' ? '已启用自报校准' : `建议起点：easy ${sug.easy||'—'} / tempo ${sug.tempo||'—'}，可自行改选`;
  ['#calEasy','#calTempo','#calVo2','#calRep','#calSpeed'].forEach(id=>{ const el=$(id); if(el) el.onchange = syncPaceHighlight; });
  syncPaceHighlight();
}
$('#paceSave').onclick = async ()=>{
  const r = await api('/api/pace', {method:'POST', body:JSON.stringify({easy:$('#calEasy').value, tempo:$('#calTempo').value,
    vo2:$('#calVo2').value, rep:$('#calRep').value, speed:$('#calSpeed').value, note:$('#calNote').value})});
  if(r.ok){ msg('配速校准已保存，下次生成/调整计划将使用新配速'); await loadPace(); }
  else msg('保存失败：'+r.error, false);
};
$('#paceReset').onclick = async ()=>{
  if(!confirm('恢复为历史统计反推的 easy / tempo 配速？')) return;
  const r = await api('/api/pace', {method:'POST', body:JSON.stringify({action:'reset'})});
  if(r.ok){ msg('已恢复历史统计配速'); await loadPace(); }
  else msg('操作失败：'+r.error, false);
};

function shoeCard(s){
  const spec = s.spec || {};
  let st = '';
  if(s.status==='pending') st = '<span class="pending">后台生成中…（稍后自动刷新）</span>';
  else if(s.status==='failed') st = `<span class="failed">生成失败：${esc(s.error||'')}</span>`;
  const fields = [['定位','summary'],['参考重量','weight_g'],['落差','drop_mm'],['中底厚度','stack_mm'],
    ['缓震','cushion'],['板材','plate'],['甜点配速','sweet_spot_pace'],['甜点说明','sweet_spot_note'],
    ['适合路况','terrain'],['适合课表','best_use'],['不建议','avoid'],['耐久','durability_note'],
    ['计划建议','match_to_plan'],['说明','disclaimer']];
  return `<div class="shoe-card"><div class="sh-head"><b>${esc(s.name)}</b><span>${st}
    <button class="ghost" data-shoe-refresh="${esc(s.id)}" style="padding:2px 8px;font-size:11px">重新生成</button>
    <button class="ghost" data-shoe-del="${esc(s.id)}" style="padding:2px 8px;font-size:11px">删除</button></span></div>
    ${s.note?`<div class="hint">备注：${esc(s.note)}</div>`:''}
    ${Object.keys(spec).length?`<div class="spec-grid">${fields.filter(([_,k])=>spec[k]).map(([label,k])=>`<div><b>${label}：</b>${esc(spec[k])}</div>`).join('')}</div>`:''}</div>`;
}
async function loadShoes(){
  const r = await api('/api/shoes');
  shoesVer = r.version ?? null;
  const arr = r.shoes||[];
  [['road','路跑鞋','#shoeRoad'],['trail','越野跑鞋','#shoeTrail']].forEach(([key,title,sel])=>{
    const list = arr.filter(x=>x.category===key);
    $(sel).innerHTML = `<div class="shoe-group"><h4>${title}（${list.length} 双）</h4>` +
      (list.length ? list.map(shoeCard).join('') : '<div class="hint">暂无，添加一双试试</div>') + '</div>';
  });
  document.querySelectorAll('[data-shoe-del]').forEach(b=>b.onclick = async ()=>{
    if(!confirm('删除这双鞋的记录？')) return;
    await api('/api/shoes/delete', {method:'POST', body:JSON.stringify({id:b.dataset.shoeDel})});
    msg('已删除'); loadShoes();
  });
  document.querySelectorAll('[data-shoe-refresh]').forEach(b=>b.onclick = async ()=>{
    msg('已提交后台重新生成…');
    await api('/api/shoes/refresh', {method:'POST', body:JSON.stringify({id:b.dataset.shoeRefresh})});
    loadShoes();
  });
}
$('#shoeAdd').onclick = async ()=>{
  const name = $('#shoeName').value.trim();
  if(!name){ msg('请填写鞋款名称', false); return; }
  const r = await api('/api/shoes', {method:'POST', body:JSON.stringify({
    category:$('#shoeCat').value, name, note:$('#shoeNote').value})});
  if(r.ok){ msg('已添加，参数正在后台生成，稍后自动显示'); $('#shoeName').value=''; $('#shoeNote').value=''; loadShoes(); }
  else msg('添加失败：'+r.error, false);
};

// ---------- 定时同步：磁盘上的计划变了就自动重绘 ----------
async function pollPlanVersion(){
  try{
    const r = await api('/api/plan');
    if(planVer === null) planVer = r.version ?? null;
    else if(r.version !== planVer){
      planVer = r.version;
      regularPlan = r.plan || null;
      if(curTab === 'regular') { renderRegular(r.plan); renderRegularCalendar(); }
    }
    const g = await api('/api/goal');
    if(goalVer === null) goalVer = g.version ?? null;
    else if(g.version !== goalVer){
      goalVer = g.version;
      if(curTab === 'goal') renderGoal(g.plan);
    }
    const sh = await api('/api/shoes');
    if(shoesVer === null) shoesVer = sh.version ?? null;
    else if(sh.version !== shoesVer){
      shoesVer = sh.version;
      if(curTab === 'body') loadShoes();
    }
  }catch(e){ /* 服务暂时不可达时静默，下次重试 */ }
}
setInterval(pollPlanVersion, 2500);
window.addEventListener('pageshow', (e)=>{
  if(e.persisted){
    refreshStatus();
    loadRegular();
    if(curTab === 'goal') loadGoal();
    if(curTab === 'cycle') loadCycle();
    if(curTab === 'history') loadHistory();
    if(curTab === 'body') { loadBody(); loadShoes(); }
    loadPace();
  }
});
document.addEventListener('visibilitychange', ()=>{
  if(!document.hidden) pollPlanVersion();
});

// ---------- 首次使用引导（示例数据模式） ----------
const OB_PRESETS = {
  ollama: {provider:'openai-compatible', endpoint:'http://127.0.0.1:11434/v1', model:'qwen2.5:14b',
    hint:'安装 Ollama 后执行 ollama pull qwen2.5:14b；endpoint 与模型名照填，apiKey 留空，数据完全不出本机。'},
  deepseek: {provider:'openai-compatible', endpoint:'https://api.deepseek.com/v1', model:'deepseek-flash',
    hint:'到 platform.deepseek.com/api_keys 创建以 sk- 开头的 API Key，填在 apiKey；模型 deepseek-flash，调用发往 DeepSeek 云端。'},
  workbuddy: {provider:'workbuddy-cloud', endpoint:'', model:'auto',
    hint:'endpoint 形如 https://<your-app>.app.workbuddy.host，publishableKey 形如 wbpk_...；需由 WorkBuddy 为该应用激活云服务后获得。'},
  custom: {provider:'openai-compatible', endpoint:'', model:'',
    hint:'任何兼容 /v1/chat/completions 的服务（如 LM Studio http://127.0.0.1:1234/v1）；apiKey 按服务要求填写。'}
};
function applyObPreset(key, fillFields){
  const p = OB_PRESETS[key] || OB_PRESETS.ollama;
  const hint = $('#obProviderHint'); if(hint) hint.textContent = p.hint;
  if(fillFields){
    if($('#obEp')) $('#obEp').value = p.endpoint;
    if($('#obModel')) $('#obModel').value = p.model;
    if($('#obKey')) $('#obKey').value = '';
    if($('#obPk')) $('#obPk').value = '';
  }
}
async function refreshOnboard(){
  const bar = $('#onboardBar'); if(!bar) return;
  let s;
  try { s = await api('/api/sample'); } catch(e){ return; }
  bar.hidden = !s.sample_mode;
  if(!s.sample_mode) return;
  let cfg = {};
  try { cfg = await api('/api/setup/config'); } catch(e){}
  const sel = $('#obProvider');
  if(sel && !sel.dataset.touched){
    const ep = cfg.endpoint || '';
    let key = 'ollama';
    if(cfg.provider_detected === 'workbuddy-cloud' || cfg.provider === 'workbuddy-cloud') key = 'workbuddy';
    else if(ep.includes('api.deepseek.com')) key = 'deepseek';
    else if(ep.includes('11434')) key = 'ollama';
    else if(ep) key = 'custom';
    sel.value = key;
    applyObPreset(key, !ep);
  }
  if(!$('#obEp').value && cfg.endpoint) $('#obEp').value = cfg.endpoint;
  if(cfg.endpoint && cfg.model) $('#obModel').value = cfg.model;
  const states = [
    ['#obStep1', s.llm_configured],
    ['#obStep2', s.tianditu_configured],
    ['#obStep3', s.garmin_configured],
  ];
  states.forEach(([sel, ok]) => {
    const el = $(sel); if(!el) return;
    el.classList.toggle('done', !!ok);
    const tag = el.querySelector('.ob-state');
    if(tag) tag.textContent = ok ? '已配置' : '待配置';
  });
}
function bindOnboard(){
  const bar = $('#onboardBar'); if(!bar) return;
  const toggle = $('#obToggle'), body = $('#obBody');
  if(toggle) toggle.onclick = () => {
    const open = body.hidden;
    body.hidden = !open;
    toggle.textContent = open ? '收起首次使用指引' : '展开首次使用指引';
  };
  const close = $('#obClose');
  if(close) close.onclick = () => { bar.hidden = true; };
  const clear = $('#obClear');
  if(clear) clear.onclick = async () => {
    if(!confirm('确认清空全部合成示例数据？只会删除示例清单中的文件，之后新增的数据不受影响。')) return;
    try {
      const r = await api('/api/sample', {method:'POST', body:JSON.stringify({action:'clear'})});
      if(!r || r.ok !== true) throw new Error((r && r.error) || '清空失败');
      msg('示例数据已清空，现在可以开始录入自己的数据或点击「同步手表」。', true, false);
      await refreshOnboard();
      await Promise.all([refreshStatus(), loadRegular(), refreshSyncStatus()]);
    } catch(e){ msg('清空失败：' + (e.message || e), false, true); }
  };
  const provSel = $('#obProvider');
  if(provSel) provSel.onchange = () => {
    provSel.dataset.touched = '1';
    applyObPreset(provSel.value, true);
  };
  const saveCfg = $('#obSaveCfg');
  if(saveCfg) saveCfg.onclick = async () => {
    saveCfg.disabled = true;
    try {
      const key = provSel ? provSel.value : 'ollama';
      const r = await api('/api/setup/config', {method:'POST', body:JSON.stringify({
        provider: (OB_PRESETS[key] || OB_PRESETS.ollama).provider,
        endpoint: $('#obEp').value.trim(),
        apiKey: $('#obKey') ? $('#obKey').value.trim() : '',
        publishableKey: $('#obPk').value.trim(),
        model: $('#obModel').value.trim()
      })});
      if(!r || r.ok !== true) throw new Error((r && r.error) || '保存失败');
      if($('#obKey')) $('#obKey').value = '';
      if($('#obPk')) $('#obPk').value = '';
      msg('AI 模型服务配置已保存在本机 config.json。', true, false);
      await Promise.all([refreshOnboard(), refreshStatus()]);
    } catch(e){ msg('保存失败：' + (e.message || e), false, true); }
    finally { saveCfg.disabled = false; }
  };
  const saveTk = $('#obSaveTk');
  if(saveTk) saveTk.onclick = async () => {
    const tk = $('#obTk').value.trim();
    if(!tk){ msg('请先填写天地图 tk（也可留空跳过，使用离线路网）。', false, false); return; }
    saveTk.disabled = true;
    try {
      const r = await api('/api/map/config', {method:'POST', body:JSON.stringify({tk})});
      if(!r || r.error) throw new Error((r && r.error) || '保存失败');
      $('#obTk').value = '';
      msg('天地图 Key 已保存在项目目录 config/tianditu-tk。', true, false);
      await refreshOnboard();
    } catch(e){ msg('保存失败：' + (e.message || e), false, true); }
    finally { saveTk.disabled = false; }
  };
  const goMap = $('#obGoMap');
  if(goMap) goMap.onclick = () => { const t = document.querySelector('.tab[data-p="tracks"]'); if(t) t.click(); };
  const saveGarmin = $('#obSaveGarmin');
  if(saveGarmin) saveGarmin.onclick = async () => {
    const key = $('#obGarminKey').value.trim();
    if(!key){ msg('请先填写佳明 Personal API Key。', false, false); return; }
    saveGarmin.disabled = true;
    try {
      const r = await api('/api/setup/garmin', {method:'POST', body:JSON.stringify({apiKey: key})});
      if(!r || r.ok !== true) throw new Error((r && r.error) || '保存失败');
      $('#obGarminKey').value = '';
      msg('佳明凭据已保存在项目目录 config/garmin。现在可以点「同步手表」。', true, false);
      await Promise.all([refreshOnboard(), refreshSyncStatus()]);
    } catch(e){ msg('保存失败：' + (e.message || e), false, true); }
    finally { saveGarmin.disabled = false; }
  };
  const syncNow = $('#obSyncNow');
  if(syncNow) syncNow.onclick = () => syncGarmin();
}

// ---------- init ----------
(async () => {
  const act = document.querySelector('.tab.active');
  if(act) curTab = act.dataset.p === 'regular' ? 'regular' : act.dataset.p;
  const sgBtn = $('#syncGarminBtn'); if(sgBtn) sgBtn.onclick = () => syncGarmin();
  const bsBtn = $('#bodySyncBtn'); if(bsBtn) bsBtn.onclick = () => syncGarmin();
  bindOnboard();
  refreshOnboard();
  refreshSyncStatus();
  await refreshStatus();
  await loadRegular();
  await pollPlanVersion();
  if(curTab === 'body') { await loadBody(); await loadShoes(); }
  loadPace();
})();

// ---------- 轨迹地图：天地图在线代理 + OSM 路网离线包（合规架构） ----------
var mapTrackMeta = {};
var mapState = {
  map: null, baseLayer: null, roadLayer: null, trackGroup: null,
  mode: 'online', base: 'vec', color: 'ele', onlyTrails: false,
  selected: new Set(), areas: [], drawMode: false, drawStart: null, drawRect: null,
  tkConfigured: false, activeArea: null, legendPos: 'right',
  groups: [], editingGroup: null, tileErr: 0, tileWarn: false,
  baseLabelLayer: null,
  contour: { mode: 'off', demZoom: 13, cache: new Map(), inflight: new Map(), canvas: null, seq: 0, timer: 0, last: null, stat: null, err: '' }
};
const ELE_COLORS = () => ['--elev-1','--elev-2','--elev-3','--elev-4','--elev-5'].map(k => T()[k]);
var TRAIL_HW = new Set(['path', 'footway', 'steps', 'track', 'bridleway', 'cycleway', 'pedestrian']);

function mapHasTrack(id){ return !!mapState.selected.has(id); }
function mapStatus(text, err){
  const el = $('#mapStatus'); if(!el) return;
  if(!text){ el.className = 'map-status'; el.innerHTML = ''; return; }
  el.className = 'map-status show' + (err ? ' err' : '');
  el.textContent = text;
}
function mapHasRoads(){
  return !!(mapState.roadLayer && mapState.roadLayer.getLayers && mapState.roadLayer.getLayers().length);
}
function mapEmptyState(){
  const el = $('#mapEmpty'); if(!el) return;
  if(mapState.mode === 'offline' && !mapHasRoads()){
    el.innerHTML = `<b>当前没有离线路网数据</b>离线区域仅含 OSM 路网，不含天地图瓦片。请切回「在线底图」后点「框选保存离线区域」或「按已叠加轨迹保存」，也可点「导入本地路网」加载 Geofabrik 裁剪的 GeoJSON。`;
    el.classList.add('show');
  } else el.classList.remove('show');
}
function mapCompliance(){
  const el = $('#mapCompliance'); if(!el) return;
  const osm = '路网：© OpenStreetMap contributors (ODbL 1.0)';
  const dem = (mapState.contour && mapState.contour.mode !== 'off')
    ? ' · 等高线高程：AWS Terrain Tiles（Mapzen；SRTM、Copernicus 等公开 DEM）' : '';
  let html;
  if(mapState.mode === 'offline'){
    html = (mapHasRoads()
      ? `离线模式：仅加载本地 OSM 路网与 GPX 轨迹，不含天地图瓦片`
      : `离线模式：暂无离线路网数据（不含天地图瓦片）`) + ` · ${osm}`;
  } else if(mapState.tkConfigured){
    html = `底图：天地图（审图号以天地图官方页面公布为准） · ${osm} · 瓦片仅在线代理、不落地`;
  } else {
    html = `未配置天地图 Key，当前仅显示路网与轨迹 · ${osm} · <a href="#" id="mapComplianceKey">设置 Key</a>`;
  }
  el.innerHTML = html + dem;
  if(mapState.mode !== 'offline' && !mapState.tkConfigured){
    const a = $('#mapComplianceKey');
    if(a) a.onclick = (e) => { e.preventDefault(); openMapKeyModal(); };
  }
}
function mapLegend(){
  const el = $('#mapLegend'); if(!el) return;
  if(mapState.color !== 'ele'){ el.innerHTML = '单色轨迹'; return; }
  el.innerHTML = `按高程着色（GPX 不含心率）<div class="bar"></div><span>低 → 高</span>`;
}

// 轨迹图例：把已叠加的轨迹汇总成「MM-DD · x.xkm」清单，位置可选右侧/下侧
function legendShortDate(d){
  const s = String(d || '');
  return s.length >= 10 ? s.slice(5) : (s || '—');
}
function legendItems(){
  return sortedTrackMetas()
    .filter(t => mapState.selected.has(t.id))
    .map(t => `${legendShortDate(t.date)}${t.distance_km != null ? ' · ' + t.distance_km + 'km' : ''}`);
}
function renderTrackLegend(){
  const el = $('#mapTrackLegend'); if(!el) return;
  const items = legendItems();
  el.classList.toggle('right', mapState.legendPos !== 'bottom');
  el.classList.toggle('bottom', mapState.legendPos === 'bottom');
  el.classList.toggle('show', items.length > 0);
  if(!items.length){ el.innerHTML = ''; return; }
  el.innerHTML = `<div class="mtl-title">轨迹图例 · ${items.length} 条</div><div class="mtl-list">` +
    items.map(s => `<span class="mtl-item">${esc(s)}</span>`).join('') + `</div>`;
}

function initTrackMap(){
  if(mapState.map) return;
  if(typeof L === 'undefined'){ mapStatus('地图组件未加载', true); return; }
  // 缩放粒度：0.25 级刻度（zoomSnap），滚轮 0.25 级/格、按钮与双击 0.5 级/次（默认 zoomSnap=1 每格直接跳一整级，难停在合适尺度）
  mapState.map = L.map('trackMap', {
    preferCanvas: true, zoomControl: true,
    zoomSnap: 0.25, zoomDelta: 0.5,
    wheelPxPerZoomLevel: 180, wheelDebounceTime: 25,
    bounceAtZoomLimits: false
  }).setView([32.06, 118.80], 11);
  // 固定层级：tilePane(200) < labelsPane(260，地形注记) < contourPane(300，等高线) < roadsPane(350) < tracksPane(450)
  mapState.map.createPane('labelsPane').style.zIndex = 260;
  mapState.map.createPane('contourPane').style.zIndex = 300;
  mapState.map.createPane('roadsPane').style.zIndex = 350;
  mapState.map.createPane('tracksPane').style.zIndex = 450;
  mapState.roadRenderer = L.canvas({pane: 'roadsPane'});
  mapState.trackRenderer = L.canvas({pane: 'tracksPane'});
  mapState.trackGroup = L.featureGroup({renderer: mapState.trackRenderer}).addTo(mapState.map);
  initContourLayer();
  mapLegend();
  mapCompliance();
  refreshMapConfig();
  refreshOfflineAreas();
  refreshGroups();
  bindMapControls();
  setTimeout(() => mapState.map.invalidateSize(), 60);
  // 地图容器尺寸变化（窗口缩放、侧栏布局变化）后让 Leaflet 重算尺寸
  if(window.ResizeObserver){
    const host = document.getElementById('trackMap');
    if(host) new ResizeObserver(() => { if(mapState.map) mapState.map.invalidateSize(); }).observe(host);
  }
  // 默认不预加载任何轨迹（避免一进页面就叠加多条轨迹与天地图瓦片请求把 Key 限流）；由用户手动勾选/叠加
}

// 右侧「快速路线叠加」：多选列表，与地图共用 mapState.selected
function mapSideMetaText(t){
  const p = [];
  if(t.distance_km != null) p.push(t.distance_km + ' km');
  if(t.elevation != null) p.push('↑' + t.elevation + 'm');
  if(t.descent != null) p.push('↓' + t.descent + 'm');
  return p.join(' · ');
}
function syncMapSideCount(){
  const el = $('#mapSideCount'); if(!el) return;
  el.textContent = `已叠加 ${mapState.selected.size} 条`;
}
function syncMapTrackUI(){
  document.querySelectorAll('.map-toggle').forEach(b => {
    const on = mapHasTrack(b.dataset.track);
    b.classList.toggle('on', on);
    b.textContent = on ? '移出地图' : '叠加到地图';
  });
  document.querySelectorAll('#mapSideList input[data-track]').forEach(cb => {
    const on = mapHasTrack(cb.dataset.track);
    cb.checked = on;
    const item = cb.closest('.map-side-item');
    if(item) item.classList.toggle('on', on);
  });
  syncMapSideCount();
  renderGroupChips();
  renderGroupEditBar();
}
function sortedTrackMetas(){
  return Object.values(mapTrackMeta || {}).sort((a,b) =>
    String(b.date||'').localeCompare(String(a.date||'')) || String(b.id||'').localeCompare(String(a.id||'')));
}
function renderMapSideList(){
  const host = $('#mapSideList'); if(!host) return;
  const arr = sortedTrackMetas();
  if(!arr.length){ host.innerHTML = '<div class="map-side-empty">暂无轨迹</div>'; syncMapSideCount(); return; }
  host.innerHTML = arr.map(t => {
    const on = mapState.selected.has(t.id);
    const info = mapSideMetaText(t) || '—';
    return `<label class="map-side-item${on?' on':''}" title="${esc(t.date||'')} ${esc(t.name||'')}${t.group==='trail'?'（越野）':'（路跑）'}">
      <input type="checkbox" data-track="${esc(t.id)}"${on?' checked':''}>
      <span class="ms-main">
        <span class="ms-date">${esc(t.date||'—')}</span>
        <span class="ms-name">${esc(t.name||t.id)}</span>
        <span class="ms-info">${esc(info)}</span>
      </span>
    </label>`;
  }).join('');
  host.querySelectorAll('input[data-track]').forEach(cb => cb.onchange = async () => {
    const id = cb.dataset.track;
    const ok = await toggleMapTrack(id, cb.checked);
    if(!ok) cb.checked = mapHasTrack(id);
    syncMapTrackUI();
  });
  syncMapSideCount();
}

// ---------- 轨迹分组：命名保存选中的轨迹，点击分组直接叠加整组；支持增删成员、改名、删除 ----------
function groupDefaultName(){
  const d = new Date(), p = n => String(n).padStart(2, '0');
  return `分组 ${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
async function refreshGroups(){
  try {
    const r = await api('/api/map/groups');
    mapState.groups = r.groups || [];
  } catch(e){ mapState.groups = mapState.groups || []; }
  if(mapState.editingGroup && !mapState.groups.some(g => g.id === mapState.editingGroup)) mapState.editingGroup = null;
  renderGroupChips();
  renderGroupEditBar();
}
function groupMatchSelection(g){
  if(!g || !g.tracks || g.tracks.length !== mapState.selected.size) return false;
  return g.tracks.every(id => mapState.selected.has(id));
}
function renderGroupChips(){
  const host = $('#mapGroupChips'); if(!host) return;
  const groups = mapState.groups || [];
  const hint = $('#mapGroupHint');
  if(hint) hint.textContent = groups.length ? '点名称叠加整组，✎ 可增删成员/改名' : '勾选轨迹后点右侧按钮存为分组';
  if(!groups.length){ host.innerHTML = ''; return; }
  host.innerHTML = groups.map(g => {
    const on = groupMatchSelection(g);
    const editing = mapState.editingGroup === g.id;
    const tt = g.name + '（' + g.tracks.length + ' 条）：点击直接叠加整组轨迹';
    return `<span class="map-gchip${on?' on':''}${editing?' editing':''}" data-gid="${esc(g.id)}">
      <button type="button" class="mg-main" data-gact="apply" data-gid="${esc(g.id)}" title="${esc(tt)}">${esc(g.name)} · ${g.tracks.length}</button>
      <button type="button" class="mg-edit" data-gact="edit" data-gid="${esc(g.id)}" title="编辑分组：增删成员 / 改名 / 删除">✎</button>
    </span>`;
  }).join('');
  host.querySelectorAll('button[data-gact]').forEach(b => {
    b.onclick = (e) => {
      e.stopPropagation();
      if(b.dataset.gact === 'edit') enterGroupEdit(b.dataset.gid);
      else applyGroup(b.dataset.gid);
    };
  });
}
function renderGroupEditBar(){
  const bar = $('#mapGroupEdit'); if(!bar) return;
  const g = mapState.editingGroup ? (mapState.groups || []).find(x => x.id === mapState.editingGroup) : null;
  bar.classList.toggle('show', !!g);
  if(!g) return;
  const txt = $('#mapGroupEditText');
  if(txt) txt.innerHTML = `正在编辑分组「${esc(g.name)}」：在下方列表勾选/取消轨迹即增删成员（原 ${g.tracks.length} 条，当前已选 ${mapState.selected.size} 条），改完点「保存修改」。`;
}
// 一次性把地图叠加集合替换为给定轨迹（供点分组、进入分组编辑使用）
async function setMapSelection(ids){
  if(!mapState.trackCache) mapState.trackCache = {};
  const valid = (ids || []).filter(id => mapTrackMeta && mapTrackMeta[id]);
  const missing = valid.filter(id => !mapState.trackCache[id]);
  await Promise.all(missing.map(async id => {
    try { mapState.trackCache[id] = await api('/api/map/track?id=' + encodeURIComponent(id)); } catch(e){}
  }));
  mapState.selected = new Set(valid.filter(id => mapState.trackCache[id]));
  renderTrackLayers();
  syncMapTrackUI();
  const b = trackBounds();
  if(b && mapState.map){ mapState.map.invalidateSize(); mapState.map.fitBounds(b.pad(0.15), {animate:false}); }
}
async function applyGroup(gid){
  const g = (mapState.groups || []).find(x => x.id === gid); if(!g) return;
  mapState.editingGroup = null;
  await setMapSelection(g.tracks);
  renderGroupChips();
  renderGroupEditBar();
  mapStatus(`已按分组「${g.name}」叠加 ${mapState.selected.size} 条轨迹`);
}
async function enterGroupEdit(gid){
  const g = (mapState.groups || []).find(x => x.id === gid); if(!g) return;
  mapState.editingGroup = gid;
  await setMapSelection(g.tracks);
  renderGroupChips();
  renderGroupEditBar();
  mapStatus(`正在编辑分组「${g.name}」：勾选/取消轨迹调整成员，完成后点「保存修改」`);
}
var groupDlgState = {mode: '', id: ''};
function openGroupNameModal(mode, opts){
  opts = opts || {};
  groupDlgState = {mode, id: opts.id || ''};
  const title = $('#groupNameTitle'), hint = $('#groupNameHint'), input = $('#groupNameInput'), ok = $('#groupNameOk');
  if(!title || !input) return;
  $('#groupNameState').textContent = '';
  if(mode === 'rename'){
    title.textContent = '分组改名';
    hint.textContent = '只修改分组名称，成员轨迹保持不变。';
    ok.textContent = '保存名称';
    input.placeholder = '输入新的分组名称';
    input.value = opts.name || '';
  } else {
    title.textContent = '保存为轨迹分组';
    hint.textContent = `将把当前已叠加的 ${mapState.selected.size} 条轨迹存为一个分组（保存在本机 data/track_groups.json），之后点分组名即可一次显示整组，也可随时回来增删成员。`;
    ok.textContent = '保存分组';
    input.placeholder = '如：示例公园越野路线';
    input.value = opts.defaultName || '';
  }
  $('#groupNameModal').classList.add('open');
  setTimeout(() => { input.focus(); input.select(); }, 30);
}
function closeGroupNameModal(){ const el = $('#groupNameModal'); if(el) el.classList.remove('open'); groupDlgState = {mode: '', id: ''}; }
async function submitGroupName(){
  const st = groupDlgState; if(!st.mode) return;
  const name = ($('#groupNameInput').value || '').trim().slice(0, 40);
  if(!name){ $('#groupNameState').textContent = '请输入分组名称'; return; }
  try {
    let body;
    if(st.mode === 'rename'){
      const g = (mapState.groups || []).find(x => x.id === st.id);
      if(!g){ $('#groupNameState').textContent = '分组不存在'; return; }
      body = {action: 'save', id: st.id, name, tracks: g.tracks};
    } else {
      const tracks = Array.from(mapState.selected).filter(id => mapTrackMeta && mapTrackMeta[id]);
      if(!tracks.length){ $('#groupNameState').textContent = '请先勾选轨迹'; return; }
      body = {action: 'save', name, tracks};
    }
    const r = await api('/api/map/groups', {method:'POST', body: JSON.stringify(body)});
    closeGroupNameModal();
    await refreshGroups();
    if(st.mode === 'create') mapStatus(`已保存分组「${r.group.name}」：${r.group.tracks.length} 条轨迹`);
    else mapStatus(`分组已改名为「${r.group.name}」`);
  } catch(e){ $('#groupNameState').textContent = '保存失败：' + (e.error || '未知错误'); }
}

function refreshBaseLayer(){
  const m = mapState.map; if(!m) return;
  if(mapState.baseLayer){ m.removeLayer(mapState.baseLayer); mapState.baseLayer = null; }
  if(mapState.baseLabelLayer){ m.removeLayer(mapState.baseLabelLayer); mapState.baseLabelLayer = null; }
  mapState.tileErr = 0;
  if(mapState.mode === 'online' && mapState.tkConfigured){
    const layer = mapState.base;
    const url = `/api/map/tile?layer=${encodeURIComponent(layer)}&z={z}&x={x}&y={y}`;
    // updateWhenIdle/updateWhenZooming=false + keepBuffer=1：拖动/缩放过程中不抢发成批瓦片，减少对天地图的突发请求
    const tileOpts = {maxZoom: 18, minZoom: 3, attribution: '', updateWhenIdle: true, updateWhenZooming: false, keepBuffer: 1};
    const tl = L.tileLayer(url, tileOpts);
    tl.on('tileload', () => { if(mapState.baseLayer === tl && mapState.tileErr > 0) mapState.tileErr = 0; });
    tl.on('tileerror', () => {
      if(mapState.baseLayer !== tl || mapState.tileErr < 0) return;
      mapState.tileErr += 1;
      if(mapState.tileErr >= 8) handleBaseTileFailure(layer);
    });
    mapState.baseLayer = tl.addTo(m);
    mapState.baseLayer.bringToBack();
    // 地形晕渲不含地名注记：叠一层地形注记（cta）在 labelsPane（260），位于路网与轨迹之下
    if(layer === 'ter'){
      mapState.baseLabelLayer = L.tileLayer('/api/map/tile?layer=cta&z={z}&x={x}&y={y}', Object.assign({}, tileOpts, {pane: 'labelsPane'})).addTo(m);
    }
  }
  mapCompliance();
  mapEmptyState();
  applyRoadStyle();
}

// 底图瓦片连续失败：矢量被限流时自动降级到影像底图，并给出明确提示（不再是无提示的灰底）
function handleBaseTileFailure(layer){
  mapState.tileErr = -1;
  mapState.tileWarn = true;
  if(layer === 'vec'){
    mapState.base = 'img';
    const sel = $('#mapBase'); if(sel) sel.value = 'img';
    refreshBaseLayer();
    mapStatus('天地图「矢量」底图被限流（密钥配额受限，code 302010），已临时切换为「影像」底图；配额恢复后可切回矢量，或改用「离线路网」模式。', true);
  } else {
    mapStatus('底图瓦片加载失败：天地图密钥可能被限流或本机网络异常；可切换到「离线路网」模式继续查看已保存路网与轨迹。', true);
  }
}

// ---------- 地形高程：DEM 等高线叠加（AWS Terrain Tiles terrarium 编码；服务端代理 /api/map/dem + 本机缓存） ----------
var CONTOUR_MIN_Z = 9, CONTOUR_MAX_Z = 14, CONTOUR_CACHE_MAX = 80;
// marching squares 查表：case 位序 TL=1, TR=2, BR=4, BL=8；边号 0=上 1=右 2=下 3=左（case 5/10 鞍点单独判断）
var CONTOUR_MS = [null, [[3, 0]], [[0, 1]], [[3, 1]], [[1, 2]], null, [[0, 2]], [[3, 2]], [[2, 3]], [[0, 2]], null, [[2, 1]], [[1, 3]], [[1, 0]], [[0, 3]], null];
var CONTOUR_PAIRS_A = [[0, 1], [2, 3]], CONTOUR_PAIRS_B = [[3, 0], [1, 2]];

function contourInterval(mode, zoom){
  if(mode === 'off') return 0;
  if(mode !== 'auto') return Math.max(1, Number(mode) || 0);
  if(zoom < 11.5) return 100;
  if(zoom < 13.2) return 50;
  if(zoom < 14.5) return 20;
  return 10;
}
function contourDemZoom(zoom){ return Math.max(CONTOUR_MIN_Z, Math.min(CONTOUR_MAX_Z, Math.floor(zoom + 0.001))); }

function initContourLayer(){
  const m = mapState.map; if(!m) return;
  const c = mapState.contour;
  if(!c.canvas){
    const cv = L.DomUtil.create('canvas', 'leaflet-contour-canvas');
    cv.style.position = 'absolute';
    cv.style.pointerEvents = 'none';
    cv.style.zIndex = 1;
    m.getPane('contourPane').appendChild(cv);
    c.canvas = cv;
  }
  m.on('move', contourReposition);
  m.on('moveend resize', () => scheduleContourDraw(120));
  m.on('zoomstart', () => { if(c.canvas) c.canvas.style.display = 'none'; });
  m.on('zoomend', () => { if(c.canvas) c.canvas.style.display = ''; scheduleContourDraw(60); });
  m.on('mousemove', contourHover);
  m.on('mouseout', () => updateElevBadge(null));
  scheduleContourDraw(300);
}
function contourReposition(){
  const c = mapState.contour, m = mapState.map;
  if(c.canvas && c.last && m) L.DomUtil.setPosition(c.canvas, m.containerPointToLayerPoint([0, 0]));
}
function scheduleContourDraw(delay){
  const c = mapState.contour;
  clearTimeout(c.timer);
  c.timer = setTimeout(() => { drawContours(); }, delay == null ? 160 : delay);
}
function updateElevBadge(html){
  const el = $('#mapElev'); if(!el) return;
  if(!html){ el.classList.remove('show'); el.innerHTML = ''; return; }
  el.innerHTML = html; el.classList.add('show');
}
function contourHover(e){
  const c = mapState.contour, m = mapState.map;
  if(c.mode === 'off' || !c.last || !c.canvas || c.canvas.style.display === 'none'){ updateElevBadge(null); return; }
  const z = c.demZoom;
  const p = m.project(e.latlng, z);
  const gx = Math.floor(p.x), gy = Math.floor(p.y);
  if(gx < 0 || gy < 0){ updateElevBadge(null); return; }
  const tile = c.cache.get(z + '/' + (gx >> 8) + '/' + (gy >> 8));
  if(!tile){ updateElevBadge(null); return; }
  const v = tile[(gy & 255) * 256 + (gx & 255)];
  if(!(v === v)){ updateElevBadge(null); return; }
  updateElevBadge('海拔 <b>' + Math.round(v) + '</b> m');
}
function setContourMode(mode){
  const c = mapState.contour;
  c.mode = mode;
  if(mode === 'off'){
    c.seq++; c.last = null;
    updateElevBadge(null);
    paintContours();
    mapCompliance();
    return;
  }
  mapCompliance();
  scheduleContourDraw(0);
}

function loadDemTile(z, x, y){
  const c = mapState.contour;
  const k = z + '/' + x + '/' + y;
  if(c.cache.has(k)){
    const v = c.cache.get(k); c.cache.delete(k); c.cache.set(k, v);
    return Promise.resolve(v);
  }
  if(c.inflight.has(k)) return c.inflight.get(k);
  const p = new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      try {
        const cv = document.createElement('canvas'); cv.width = 256; cv.height = 256;
        const cx = cv.getContext('2d', {willReadFrequently: true});
        cx.drawImage(img, 0, 0);
        const d = cx.getImageData(0, 0, 256, 256).data;
        const arr = new Float32Array(65536);
        for(let i = 0, j = 0; i < 65536; i++, j += 4) arr[i] = d[j] * 256 + d[j + 1] + d[j + 2] / 256 - 32768;
        c.cache.set(k, arr);
        while(c.cache.size > CONTOUR_CACHE_MAX){ const first = c.cache.keys().next().value; c.cache.delete(first); }
        c.inflight.delete(k);
        resolve(arr);
      } catch(e){ c.inflight.delete(k); reject(e); }
    };
    img.onerror = () => { c.inflight.delete(k); reject(new Error('DEM 瓦片加载失败')); };
    img.src = '/api/map/dem?z=' + z + '&x=' + x + '&y=' + y;
  });
  c.inflight.set(k, p);
  return p;
}

function fetchDemWindow(z, x0, y0, x1, y1){
  const tx0 = Math.floor(x0 / 256), tx1 = Math.floor(x1 / 256);
  const ty0 = Math.floor(y0 / 256), ty1 = Math.floor(y1 / 256);
  const max = 1 << z;
  const tasks = [];
  for(let ty = ty0; ty <= ty1; ty++) for(let tx = tx0; tx <= tx1; tx++){
    if(tx < 0 || ty < 0 || tx >= max || ty >= max) continue;
    tasks.push(loadDemTile(z, tx, ty).catch(() => null));
  }
  return Promise.all(tasks);
}

function buildDemGrid(z, x0, y0, x1, y1){
  const w = x1 - x0 + 1, h = y1 - y0 + 1;
  const data = new Float32Array(w * h).fill(NaN);
  const c = mapState.contour;
  const tx0 = Math.floor(x0 / 256), tx1 = Math.floor(x1 / 256);
  const ty0 = Math.floor(y0 / 256), ty1 = Math.floor(y1 / 256);
  for(let ty = ty0; ty <= ty1; ty++) for(let tx = tx0; tx <= tx1; tx++){
    const tile = c.cache.get(z + '/' + tx + '/' + ty);
    if(!tile) continue;
    const gx0 = Math.max(x0, tx * 256), gx1 = Math.min(x1, tx * 256 + 255);
    const gy0 = Math.max(y0, ty * 256), gy1 = Math.min(y1, ty * 256 + 255);
    if(gx0 > gx1 || gy0 > gy1) continue;
    const len = gx1 - gx0 + 1;
    for(let gy = gy0; gy <= gy1; gy++){
      const src = (gy - ty * 256) * 256 + (gx0 - tx * 256);
      data.set(tile.subarray(src, src + len), (gy - y0) * w + (gx0 - x0));
    }
  }
  return { x0: x0, y0: y0, w: w, h: h, data: data };
}

// marching squares：输出各级别等高线线段（全局 DEM 像素坐标，扁平整型数组）
function marchingContours(grid, interval){
  const x0 = grid.x0, y0 = grid.y0, w = grid.w, h = grid.h, g = grid.data;
  const cw = w - 1, ch = h - 1;
  const buckets = new Map();
  for(let j = 0; j < ch; j++){
    const r0 = j * w, r1 = r0 + w;
    for(let i = 0; i < cw; i++){
      const v00 = g[r0 + i], v10 = g[r0 + i + 1], v11 = g[r1 + i + 1], v01 = g[r1 + i];
      if(!(v00 === v00) || !(v10 === v10) || !(v11 === v11) || !(v01 === v01)) continue;
      let lo = v00, hi = v00;
      if(v10 < lo) lo = v10; else if(v10 > hi) hi = v10;
      if(v11 < lo) lo = v11; else if(v11 > hi) hi = v11;
      if(v01 < lo) lo = v01; else if(v01 > hi) hi = v01;
      if(hi - lo < 1e-6) continue;
      const kEnd = Math.floor(hi / interval);
      for(let k = Math.ceil(lo / interval); k <= kEnd; k++){
        const L = k * interval;
        if(L < lo || L > hi) continue;
        const cse = (v00 >= L ? 1 : 0) | (v10 >= L ? 2 : 0) | (v11 >= L ? 4 : 0) | (v01 >= L ? 8 : 0);
        if(cse === 0 || cse === 15) continue;
        let pairs;
        if(cse === 5 || cse === 10){
          const cen = (v00 + v10 + v11 + v01) * 0.25;
          if(cse === 5) pairs = cen >= L ? CONTOUR_PAIRS_A : CONTOUR_PAIRS_B;
          else pairs = cen >= L ? CONTOUR_PAIRS_B : CONTOUR_PAIRS_A;
        } else pairs = CONTOUR_MS[cse];
        if(!pairs) continue;
        let t0 = (L - v00) / (v10 - v00), t1 = (L - v10) / (v11 - v10);
        let t2 = (L - v01) / (v11 - v01), t3 = (L - v00) / (v01 - v00);
        if(!(t0 >= 0 && t0 <= 1)) t0 = 0;
        if(!(t1 >= 0 && t1 <= 1)) t1 = 0;
        if(!(t2 >= 0 && t2 <= 1)) t2 = 0;
        if(!(t3 >= 0 && t3 <= 1)) t3 = 0;
        const gx = x0 + i, gy = y0 + j;
        let segs = buckets.get(k);
        if(!segs){ segs = []; buckets.set(k, segs); }
        for(let q = 0; q < pairs.length; q++){
          const ea = pairs[q][0], eb = pairs[q][1];
          let ax, ay, bx, by;
          if(ea === 0){ ax = gx + t0; ay = gy; } else if(ea === 1){ ax = gx + 1; ay = gy + t1; } else if(ea === 2){ ax = gx + t2; ay = gy + 1; } else { ax = gx; ay = gy + t3; }
          if(eb === 0){ bx = gx + t0; by = gy; } else if(eb === 1){ bx = gx + 1; by = gy + t1; } else if(eb === 2){ bx = gx + t2; by = gy + 1; } else { bx = gx; by = gy + t3; }
          segs.push(ax, ay, bx, by);
        }
      }
    }
  }
  const levels = [];
  buckets.forEach((segs, k) => { levels.push({ level: k * interval, major: (k % 5 === 0), segs: segs }); });
  return levels;
}

function paintContours(){
  const c = mapState.contour, m = mapState.map, cv = c.canvas;
  if(!cv || !m) return;
  const size = m.getSize();
  if(!size.x || !size.y) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round(size.x * dpr), h = Math.round(size.y * dpr);
  if(cv.width !== w || cv.height !== h){
    cv.width = w; cv.height = h; cv.style.width = size.x + 'px'; cv.style.height = size.y + 'px';
  }
  L.DomUtil.setPosition(cv, m.containerPointToLayerPoint([0, 0]));
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size.x, size.y);
  if(!c.last || !c.last.levels || !c.last.levels.length) return;
  const zoom = m.getZoom();
  const scale = Math.pow(2, zoom - c.last.demZoom);
  const origin = m.project(m.containerPointToLatLng([0, 0]), zoom);
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  c.last.levels.forEach(lv => {
    const segs = lv.segs;
    if(!segs.length) return;
    ctx.beginPath();
    for(let i = 0; i < segs.length; i += 4){
      const x1 = segs[i] * scale - origin.x, y1 = segs[i + 1] * scale - origin.y;
      const x2 = segs[i + 2] * scale - origin.x, y2 = segs[i + 3] * scale - origin.y;
      if((x1 < -20 && x2 < -20) || (y1 < -20 && y2 < -20) || (x1 > size.x + 20 && x2 > size.x + 20) || (y1 > size.y + 20 && y2 > size.y + 20)) continue;
      ctx.moveTo(x1, y1); ctx.lineTo(x2, y2);
    }
    ctx.strokeStyle = lv.major ? 'var(--contour-major)' : 'var(--contour-minor)';
    ctx.lineWidth = lv.major ? 1.6 : 1;
    ctx.stroke();
  });
}

async function drawContours(){
  const c = mapState.contour, m = mapState.map;
  if(!c.canvas || !m) return;
  if(c.mode === 'off'){ c.seq++; c.last = null; paintContours(); return; }
  const seq = ++c.seq;
  const zoom = m.getZoom();
  const interval = contourInterval(c.mode, zoom);
  if(!interval){ c.last = null; paintContours(); return; }
  const dz = contourDemZoom(zoom);
  const size = m.getSize();
  if(!size.x || !size.y) return;
  const pad = 48;
  const tl = m.project(m.containerPointToLatLng([-pad, -pad]), dz);
  const br = m.project(m.containerPointToLatLng([size.x + pad, size.y + pad]), dz);
  const world = 256 * Math.pow(2, dz);
  const x0 = Math.max(0, Math.floor(tl.x)), y0 = Math.max(0, Math.floor(tl.y));
  const x1 = Math.min(world - 1, Math.ceil(br.x)), y1 = Math.min(world - 1, Math.ceil(br.y));
  if(x1 - x0 < 1 || y1 - y0 < 1){ c.last = null; paintContours(); return; }
  c.demZoom = dz;
  const t0 = performance.now();
  try { await fetchDemWindow(dz, x0, y0, x1, y1); }
  catch(e){ c.err = 'DEM 加载失败'; }
  if(seq !== c.seq || c.mode === 'off' || mapState.map !== m) return;
  const grid = buildDemGrid(dz, x0, y0, x1, y1);
  const levels = marchingContours(grid, interval);
  let segs = 0; levels.forEach(l => { segs += l.segs.length / 4; });
  c.last = { demZoom: dz, interval: interval, levels: levels };
  c.demZoom = dz;
  paintContours();
  c.stat = { ms: Math.round(performance.now() - t0), segs: segs, levels: levels.length, tiles: c.cache.size, demZoom: dz, interval: interval };
}

function roadStyle(hw, opacity){
  const trail = TRAIL_HW.has(hw);
  if(trail) return {color: T()['--accent'], weight: 2.2, opacity: opacity, dashArray: '5,4'};
  if(/^(motorway|trunk|primary|secondary|tertiary)/.test(hw)) return {color: T()['--sub'], weight: 1.8, opacity: opacity};
  return {color: T()['--line-strong'], weight: 1.3, opacity: opacity};
}

function applyRoadStyle(){
  if(!mapState.roadLayer || !mapState.roadLayer.eachLayer) return;
  const opacity = mapState.mode === 'offline' ? 0.95 : 0.55;
  mapState.roadLayer.eachLayer(l => {
    const hw = (l.feature && l.feature.properties && l.feature.properties.highway) || '';
    const st = roadStyle(hw, opacity);
    l.setStyle(st);
    if(mapState.onlyTrails){
      if(!TRAIL_HW.has(hw) && mapState.map.hasLayer(l)) mapState.map.removeLayer(l);
      else if(TRAIL_HW.has(hw) && !mapState.map.hasLayer(l)) mapState.map.addLayer(l);
    } else if(!mapState.map.hasLayer(l)) mapState.map.addLayer(l);
  });
  if(mapState.trackGroup) mapState.trackGroup.bringToFront();
}

function renderRoads(fc){
  const m = mapState.map; if(!m) return;
  if(mapState.roadLayer) m.removeLayer(mapState.roadLayer);
  const opacity = mapState.mode === 'offline' ? 0.95 : 0.55;
  mapState.roadLayer = L.geoJSON(fc, {
    style: f => roadStyle((f.properties && f.properties.highway) || '', opacity),
    renderer: mapState.roadRenderer,
    interactive: false
  }).addTo(m);
  applyRoadStyle();
  mapCompliance();
  mapEmptyState();
  if(mapState.trackGroup) mapState.trackGroup.bringToFront();
}

function renderTrackLayers(){
  const m = mapState.map; if(!m) return;
  mapState.trackGroup.clearLayers();
  const all = [];
  mapState.selected.forEach(id => {
    const d = mapState.trackCache && mapState.trackCache[id];
    if(d && Array.isArray(d.points)) all.push({id, points: d.points});
  });
  const eles = [];
  all.forEach(d => d.points.forEach(p => { if(p[2] != null) eles.push(p[2]); }));
  eles.sort((a,b) => a-b);
  const lo = eles.length ? eles[Math.floor(eles.length * 0.02)] : 0;
  const hi = eles.length ? eles[Math.floor(eles.length * 0.98)] : 1;
  const span = Math.max(1, hi - lo);
  const lvl = e => Math.min(4, Math.max(0, Math.floor(((e - lo) / span) * 5)));
  let segCount = 0;
  all.forEach(d => {
    const pts = d.points;
    const meta = mapTrackMeta[d.id] || {};
    const tip = `${meta.date || ''} ${meta.name || d.id}${meta.distance_km ? ' · ' + meta.distance_km + ' km' : ''}`;
    if(mapState.color !== 'ele'){
      const latlngs = pts.map(p => [p[0], p[1]]);
      L.polyline(latlngs, {color: T()['--danger'], weight: 3.2, opacity: 0.92, renderer: mapState.trackRenderer}).bindTooltip(tip).addTo(mapState.trackGroup);
    } else {
      // 同色相邻点合并成段，减少图元数量
      let i = 0;
      while(i < pts.length - 1 && segCount < 3000){
        const c = pts[i][2] == null ? 2 : lvl(pts[i][2]);
        let j = i + 1;
        while(j < pts.length - 1 && (pts[j][2] == null ? 2 : lvl(pts[j][2])) === c) j++;
        const seg = pts.slice(i, j + 1).map(p => [p[0], p[1]]);
        if(seg.length >= 2){
          L.polyline(seg, {color: ELE_COLORS()[c], weight: 3.2, opacity: 0.92, renderer: mapState.trackRenderer}).addTo(mapState.trackGroup);
          segCount++;
        }
        i = j;
      }
      L.polyline(pts.map(p => [p[0], p[1]]), {color: 'transparent', weight: 1, opacity: 0, renderer: mapState.trackRenderer})
        .bindTooltip(tip).addTo(mapState.trackGroup);
    }
    const s = pts[0], e = pts[pts.length - 1];
    L.circleMarker([s[0], s[1]], {radius: 5, color: T()['--glow'], weight: 1.5, fillColor: T()['--elev-2'], fillOpacity: 1, renderer: mapState.trackRenderer})
      .bindTooltip('起点：' + tip).addTo(mapState.trackGroup);
    L.circleMarker([e[0], e[1]], {radius: 5, color: T()['--glow'], weight: 1.5, fillColor: T()['--danger'], fillOpacity: 1, renderer: mapState.trackRenderer})
      .bindTooltip('终点：' + tip).addTo(mapState.trackGroup);
  });
  mapLegend();
  renderTrackLegend();
}

// ---------- 导出当前地图图像：底图瓦片 + 路网 + 轨迹 canvas + 图例/色条/合规署名 ----------
function canvasRoundRect(ctx, x, y, w, h, r){
  ctx.beginPath();
  if(ctx.roundRect){ ctx.roundRect(x, y, w, h, r); return; }
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}
function drawElevLegendOnCanvas(ctx, mapRect){
  const el = $('#mapLegend'); if(!el) return;
  const r = el.getBoundingClientRect(); if(r.width < 2 || r.height < 2) return;
  const x = r.left - mapRect.left, y = r.top - mapRect.top;
  ctx.save();
  canvasRoundRect(ctx, x + 0.5, y + 0.5, r.width - 1, r.height - 1, 6);
  ctx.fillStyle = T()['--white-a94']; ctx.fill();
  ctx.strokeStyle = T()['--line']; ctx.lineWidth = 1; ctx.stroke();
  ctx.font = '11px "Segoe UI","Microsoft YaHei",sans-serif';
  ctx.textBaseline = 'top';
  if(mapState.color === 'ele'){
    ctx.fillStyle = T()['--ink'];
    ctx.fillText('按高程着色（GPX 不含心率）', x + 9, y + 6);
    const bx = x + 9, by = y + 25, bw = Math.min(150, r.width - 18), bh = 8;
    const g = ctx.createLinearGradient(bx, 0, bx + bw, 0);
    g.addColorStop(0, T()['--elev-1']); g.addColorStop(0.25, T()['--elev-2']); g.addColorStop(0.5, T()['--elev-3']);
    g.addColorStop(0.75, T()['--elev-4']); g.addColorStop(1, T()['--elev-5']);
    ctx.fillStyle = g; ctx.fillRect(bx, by, bw, bh);
    ctx.fillStyle = T()['--ink']; ctx.fillText('低 → 高', x + 9, by + 11);
  } else {
    ctx.fillStyle = T()['--ink']; ctx.fillText('单色轨迹', x + 9, y + 6);
  }
  ctx.restore();
}
function drawTrackLegendOnCanvas(ctx, mapRect){
  const el = $('#mapTrackLegend');
  if(!el || !el.classList.contains('show')) return;
  const pr = el.getBoundingClientRect(); if(pr.width < 2 || pr.height < 2) return;
  const x = pr.left - mapRect.left, y = pr.top - mapRect.top;
  ctx.save();
  canvasRoundRect(ctx, x + 0.5, y + 0.5, pr.width - 1, pr.height - 1, 6);
  ctx.fillStyle = T()['--white-a95']; ctx.fill();
  ctx.strokeStyle = T()['--line']; ctx.lineWidth = 1; ctx.stroke();
  const list = el.querySelector('.mtl-list');
  const clip = list ? list.getBoundingClientRect() : null;
  const drawText = (node, useClip) => {
    const r = node.getBoundingClientRect();
    if(useClip && (r.top < clip.top - 1 || r.bottom > clip.bottom + 1)) return;
    const cs = getComputedStyle(node);
    ctx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    ctx.fillStyle = cs.color;
    ctx.textBaseline = 'middle';
    ctx.fillText(node.textContent, r.left - mapRect.left, r.top - mapRect.top + r.height / 2);
  };
  const title = el.querySelector('.mtl-title');
  if(title) drawText(title, false);
  el.querySelectorAll('.mtl-item').forEach(it => drawText(it, true));
  ctx.restore();
}
function drawComplianceOnCanvas(ctx, W, H){
  const el = $('#mapCompliance'); if(!el) return;
  const txt = (el.textContent || '').replace(/\s+/g, ' ').trim();
  if(!txt) return;
  ctx.save();
  ctx.font = '11px "Segoe UI","Microsoft YaHei",sans-serif';
  const h = 22;
  let s = txt;
  while(ctx.measureText(s).width > W - 24 && s.length > 12) s = s.slice(0, -2);
  const tw = ctx.measureText(s).width;
  ctx.fillStyle = T()['--white-a92'];
  ctx.fillRect(0, H - h, Math.min(W, tw + 20), h);
  ctx.fillStyle = T()['--ink']; ctx.textBaseline = 'middle';
  ctx.fillText(s, 9, H - h / 2);
  ctx.restore();
}
function exportMapImage(){
  initTrackMap();
  const map = mapState.map;
  if(!map){ mapStatus('地图尚未加载，无法导出', true); return; }
  const size = map.getSize();
  if(!size.x || !size.y){ mapStatus('地图尚未初始化，无法导出', true); return; }
  const scale = 2;
  const cv = document.createElement('canvas');
  cv.width = Math.round(size.x * scale);
  cv.height = Math.round(size.y * scale);
  const ctx = cv.getContext('2d');
  ctx.scale(scale, scale);
  ctx.fillStyle = T()['--surface-map']; ctx.fillRect(0, 0, size.x, size.y);
  const mapRect = map.getContainer().getBoundingClientRect();
  try {
    // 1) 天地图底图瓦片（在线模式，同源代理）；地形底图另含 cta 注记层
    [mapState.baseLayer, mapState.baseLabelLayer].forEach(bl => {
      if(!bl || !bl._tiles) return;
      const tiles = bl._tiles;
      Object.keys(tiles).forEach(k => {
        const im = tiles[k] && tiles[k].el;
        if(!im || !im.complete || !im.naturalWidth) return;
        const r = im.getBoundingClientRect();
        const x = r.left - mapRect.left, y = r.top - mapRect.top;
        if(x + r.width <= 0 || y + r.height <= 0 || x >= size.x || y >= size.y) return;
        ctx.drawImage(im, x, y, r.width, r.height);
      });
    });
    // 2) DEM 等高线叠加画布（视口定位的单画布）
    const cc = mapState.contour && mapState.contour.canvas;
    if(cc && cc.width && cc.height){
      const cr = cc.getBoundingClientRect();
      if(cr.width >= 1 && cr.height >= 1) ctx.drawImage(cc, cr.left - mapRect.left, cr.top - mapRect.top, cr.width, cr.height);
    }
    // 3) OSM 路网与轨迹（Leaflet Canvas 渲染层）
    //    注意：Leaflet 的 canvas 会按当前视图外扩并整体平移（宽度/高度可大于地图视口，带 CSS translate），
    //    不能当作「从 (0,0) 起、与视口等大」来画，否则轨道会被压缩偏移；必须按其在屏幕上的矩形定位。
    [mapState.roadRenderer, mapState.trackRenderer].forEach(rd => {
      const c = rd && rd._container;
      if(!c || !c.width || !c.height) return;
      const cr = c.getBoundingClientRect();
      if(cr.width < 1 || cr.height < 1) return;
      ctx.drawImage(c, cr.left - mapRect.left, cr.top - mapRect.top, cr.width, cr.height);
    });
    // 3) 图例、高程色条、合规署名
    drawElevLegendOnCanvas(ctx, mapRect);
    drawTrackLegendOnCanvas(ctx, mapRect);
    drawComplianceOnCanvas(ctx, size.x, size.y);
  } catch(err){
    mapStatus('导出失败：' + (err.message || '画布绘制异常'), true);
    return;
  }
  cv.toBlob(blob => {
    if(!blob){ mapStatus('导出失败：浏览器未生成图像', true); return; }
    const d = new Date(), p = n => String(n).padStart(2, '0');
    const name = `步衡_轨迹地图_${d.getFullYear()}${p(d.getMonth()+1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}.png`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    mapStatus('已导出当前地图图像：' + name + `（${cv.width}×${cv.height}）`);
  }, 'image/png');
}

function trackBounds(){
  const b = L.latLngBounds([]);
  mapState.selected.forEach(id => {
    const d = mapState.trackCache && mapState.trackCache[id];
    if(d && d.bounds){
      b.extend(L.latLng(d.bounds[0][0], d.bounds[0][1]));
      b.extend(L.latLng(d.bounds[1][0], d.bounds[1][1]));
    }
  });
  return b.isValid() ? b : null;
}

async function toggleMapTrack(id, force){
  initTrackMap();
  const want = (force === undefined) ? !mapState.selected.has(id) : !!force;
  if(!want){
    if(mapState.selected.delete(id)){ renderTrackLayers(); syncMapTrackUI(); }
    return true;
  }
  if(mapState.selected.has(id)) return true;
  if(!mapState.trackCache) mapState.trackCache = {};
  if(!mapState.trackCache[id]){
    try {
      mapState.trackCache[id] = await api('/api/map/track?id=' + encodeURIComponent(id));
    } catch(e){ mapStatus('轨迹解析失败：' + (e.error || '未知错误'), true); return false; }
  }
  mapState.selected.add(id);
  renderTrackLayers();
  const b = trackBounds();
  if(b){ mapState.map.invalidateSize(); mapState.map.fitBounds(b.pad(0.15), {animate:false}); }
  syncMapTrackUI();
  return true;
}

async function refreshMapConfig(){
  try {
    const s = await api('/api/map/config');
    mapState.tkConfigured = !!s.configured;
    refreshBaseLayer();
    return s;
  } catch(e){ return {}; }
}

async function refreshOfflineAreas(){
  try {
    const r = await api('/api/map/areas');
    mapState.areas = r.areas || [];
    const sel = $('#mapAreaSel');
    if(!sel) return;
    const cur = mapState.activeArea || '';
    sel.innerHTML = '<option value="">（未选择）</option>' + mapState.areas.map(a =>
      `<option value="${esc(a.id)}" ${a.id === cur ? 'selected' : ''}>${esc(a.name)} · ${a.ways} 段 · ${(a.size_bytes/1024).toFixed(0)} KB</option>`
    ).join('');
    if(mapState.mode === 'offline' && !mapState.activeArea && mapState.areas.length){
      const pick = pickOfflineArea();
      await loadOfflineArea(pick.id);
      sel.value = pick.id;
    } else mapEmptyState();
  } catch(e){ mapStatus('离线区域列表读取失败', true); }
}

function pickOfflineArea(){
  if(!mapState.areas.length) return null;
  const tb = trackBounds();
  if(tb){
    const c = tb.getCenter();
    const hit = mapState.areas.find(a => a.bbox && c.lat >= a.bbox[0] && c.lat <= a.bbox[2] && c.lng >= a.bbox[1] && c.lng <= a.bbox[3]);
    if(hit) return hit;
  }
  return mapState.areas[0];
}

async function loadOfflineArea(id){
  if(!id){
    mapState.activeArea = null;
    if(mapState.roadLayer){ mapState.map.removeLayer(mapState.roadLayer); mapState.roadLayer = null; }
    mapCompliance(); mapEmptyState();
    return;
  }
  try {
    const r = await api('/api/map/area?id=' + encodeURIComponent(id));
    mapState.activeArea = id;
    renderRoads(r.roads);
    const ab = L.latLngBounds([r.meta.bbox[0], r.meta.bbox[1]], [r.meta.bbox[2], r.meta.bbox[3]]);
    const tb = trackBounds();
    let fit = ab, outside = false;
    if(tb){
      const c = tb.getCenter();
      outside = !(c.lat >= r.meta.bbox[0] && c.lat <= r.meta.bbox[2] && c.lng >= r.meta.bbox[1] && c.lng <= r.meta.bbox[3]);
      if(outside) fit = ab.extend(tb);
    }
    mapState.map.invalidateSize(); mapState.map.fitBounds(fit, {animate:false});
    mapStatus(outside
      ? `已加载离线路网：${r.meta.name}（${r.meta.ways} 段）；当前叠加轨迹不在该区域内，可对该轨迹重新「按已叠加轨迹保存」`
      : `已加载离线路网：${r.meta.name}（${r.meta.ways} 段，不含天地图瓦片）`);
  } catch(e){ mapStatus('离线区域加载失败：' + (e.error || ''), true); }
}

function startDrawArea(){
  initTrackMap();
  mapState.drawMode = true;
  $('#mapDrawHint').classList.add('show');
  $('#mapSaveAreaBtn').classList.add('act');
  mapState.map.dragging.disable();
  mapStatus('在地图上按住并拖拽矩形框选需要保存的区域');
}
function stopDrawArea(){
  mapState.drawMode = false;
  $('#mapDrawHint').classList.remove('show');
  $('#mapSaveAreaBtn').classList.remove('act');
  if(mapState.map) mapState.map.dragging.enable();
  if(mapState.drawRect){ mapState.map.removeLayer(mapState.drawRect); mapState.drawRect = null; }
  mapState.drawStart = null;
}
function bboxPad(b, ratio){
  const la = (b[2]-b[0])*ratio, lo = (b[3]-b[1])*ratio;
  return [b[0]-la, b[1]-lo, b[2]+la, b[3]+lo];
}
// 离线区域命名弹窗：mode='create' 框选/按轨迹保存前命名；mode='rename' 重命名已有区域
var areaDlgState = { mode: '', bbox: null, id: null };
function areaDefaultName(){
  const d = new Date(), p = n => String(n).padStart(2, '0');
  return `离线区域 ${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function openAreaNameModal(mode, opts){
  opts = opts || {};
  areaDlgState = { mode, bbox: opts.bbox || null, id: opts.id || null };
  const title = $('#areaNameTitle'), hint = $('#areaNameHint'), input = $('#areaNameInput'), ok = $('#areaNameOk');
  if(!title || !input) return;
  $('#areaNameState').textContent = '';
  if(mode === 'rename'){
    title.textContent = '重命名离线区域';
    hint.textContent = '修改后的名称仅保存在本机，显示在「离线区域」下拉与列表里；路网数据不变。';
    ok.textContent = '保存名称';
    input.placeholder = '输入新的区域名称';
    input.value = opts.name || '';
  } else {
    title.textContent = '保存离线区域';
    hint.textContent = '给这块区域起个名字（仅保存在本机，显示在「离线区域」下拉里）；留空则使用默认名。';
    ok.textContent = '保存并获取路网';
    input.placeholder = '如：示例公园越野路网';
    input.value = opts.defaultName || '';
  }
  $('#areaNameModal').classList.add('open');
  setTimeout(() => { input.focus(); input.select(); }, 30);
}
function closeAreaNameModal(){
  const el = $('#areaNameModal'); if(el) el.classList.remove('open');
  areaDlgState = { mode: '', bbox: null, id: null };
}
async function submitAreaName(){
  const st = areaDlgState;
  if(!st.mode) return;
  const name = ($('#areaNameInput').value || '').trim().slice(0, 40);
  if(st.mode === 'rename'){
    const id = st.id;
    if(!name){ $('#areaNameState').textContent = '请输入名称'; return; }
    try {
      const r = await api('/api/map/area/rename', {method:'POST', body: JSON.stringify({id, name})});
      closeAreaNameModal();
      await refreshOfflineAreas();
      $('#mapAreaSel').value = id;
      mapState.activeArea = id;
      mapStatus(`已将离线区域重命名为「${r.meta.name}」`);
    } catch(e){ $('#areaNameState').textContent = '重命名失败：' + (e.error || '未知错误'); }
    return;
  }
  const bbox = st.bbox;
  closeAreaNameModal();
  await saveOfflineArea(bbox, name);
}

async function saveOfflineArea(bbox, name){
  stopDrawArea();
  const nm = String(name || '').trim().slice(0, 40);
  mapStatus('正在联网获取 OSM 路网并保存离线区域，约需 10–60 秒…');
  try {
    const r = await api('/api/map/area', {method:'POST', body: JSON.stringify({bbox, name: nm})});
    await refreshOfflineAreas();
    $('#mapAreaSel').value = r.meta.id;
    mapState.activeArea = r.meta.id;
    renderRoads(r.roads);
    mapState.map.invalidateSize();
    mapState.map.fitBounds(L.latLngBounds([r.meta.bbox[0], r.meta.bbox[1]], [r.meta.bbox[2], r.meta.bbox[3]]), {animate:false});
    mapStatus(`已保存离线区域「${r.meta.name}」：${r.meta.ways} 段路网（${(r.meta.size_bytes/1024).toFixed(0)} KB），不含天地图瓦片`);
  } catch(e){
    mapStatus('区域保存失败：' + (e.error || '网络超时') + '；可改用「导入本地路网」', true);
  }
}

function keyPoolText(s){
  if(!s || !s.configured) return '尚未配置';
  const LN = {vec: '矢量', img: '影像', ter: '地形', cva: '矢量注记', cta: '地形注记'};
  const list = (s.keys || []).map(k => {
    if(k.status === 'ok') return k.masked;
    if(k.status === 'invalid') return k.masked + '（失效，暂时跳过）';
    const ls = (k.limited_layers || []).map(x => LN[x] || x).join('/');
    return k.masked + '（' + (ls ? '仅' + ls + '图层' : '') + '限流冷却中，暂时跳过）';
  });
  const cache = s.tile_cache ? `；服务端内存短时复用瓦片 ${s.tile_cache.entries}/${s.tile_cache.max} 张（${s.tile_cache.ttl_sec}s，不写盘）` : '';
  return `已配置 ${s.count || list.length} 个 Key（按顺序优先尝试，某 Key 某图层限流时自动切换/冷却）：${list.join('、')}${cache}`;
}
function openMapKeyModal(){
  $('#mapKeyModal').classList.add('open');
  refreshMapConfig().then(s => {
    $('#mapKeyState').textContent = keyPoolText(s);
  });
}
function closeMapKeyModal(){ $('#mapKeyModal').classList.remove('open'); }

function bindMapControls(){
  const m = mapState.map;
  $('#mapMode').onchange = async (e) => {
    mapState.mode = e.target.value;
    refreshBaseLayer();
    if(mapState.mode === 'offline' && !mapState.activeArea && mapState.areas.length){
      const pick = pickOfflineArea();
      await loadOfflineArea(pick.id);
      $('#mapAreaSel').value = pick.id;
    }
    if(mapState.mode === 'online') mapStatus('');
  };
  const contourSel = $('#mapContour');
  if(contourSel){
    contourSel.value = mapState.contour.mode;
    contourSel.onchange = (e) => setContourMode(e.target.value);
  }
  $('#mapBase').onchange = (e) => {
    mapState.base = e.target.value;
    if(mapState.tileWarn){ mapState.tileWarn = false; mapStatus(''); }
    refreshBaseLayer();
  };
  $('#mapColor').onchange = (e) => { mapState.color = e.target.value; renderTrackLayers(); };
  const clearBtn = $('#mapSideClear');
  if(clearBtn) clearBtn.onclick = () => {
    if(!mapState.selected.size) return;
    mapState.selected.clear();
    renderTrackLayers();
    syncMapTrackUI();
    mapStatus('');
  };
  // 轨迹分组：存为分组 / 命名弹窗 / 编辑分组（保存修改、改名、删除、退出）
  const groupNewBtn = $('#mapGroupNew');
  if(groupNewBtn) groupNewBtn.onclick = () => {
    if(!mapState.selected.size){ mapStatus('请先在右侧列表勾选要归入分组的轨迹', true); return; }
    openGroupNameModal('create', {defaultName: groupDefaultName()});
  };
  const groupNameOk = $('#groupNameOk');
  if(groupNameOk) groupNameOk.onclick = submitGroupName;
  const groupNameCancel = $('#groupNameCancel');
  if(groupNameCancel) groupNameCancel.onclick = closeGroupNameModal;
  const groupNameClose = $('#groupNameClose');
  if(groupNameClose) groupNameClose.onclick = closeGroupNameModal;
  const groupNameInput = $('#groupNameInput');
  if(groupNameInput) groupNameInput.onkeydown = (e) => { if(e.key === 'Enter'){ e.preventDefault(); submitGroupName(); } };
  const groupSaveEdit = $('#mapGroupSaveEdit');
  if(groupSaveEdit) groupSaveEdit.onclick = async () => {
    const g = mapState.editingGroup && (mapState.groups || []).find(x => x.id === mapState.editingGroup);
    if(!g){ mapStatus('当前没有正在编辑的分组', true); return; }
    const tracks = Array.from(mapState.selected).filter(id => mapTrackMeta && mapTrackMeta[id]);
    if(!tracks.length){ mapStatus('分组至少需要一条轨迹，请先勾选', true); return; }
    try {
      const r = await api('/api/map/groups', {method:'POST', body: JSON.stringify({action:'save', id: g.id, name: g.name, tracks})});
      mapState.editingGroup = null;
      await refreshGroups();
      mapStatus(`分组「${r.group.name}」已更新：${r.group.tracks.length} 条轨迹`);
    } catch(e){ mapStatus('保存分组失败：' + (e.error || '未知错误'), true); }
  };
  const groupRenameBtn = $('#mapGroupRename');
  if(groupRenameBtn) groupRenameBtn.onclick = () => {
    const g = mapState.editingGroup && (mapState.groups || []).find(x => x.id === mapState.editingGroup);
    if(!g){ mapStatus('请先点分组上的 ✎ 进入编辑', true); return; }
    openGroupNameModal('rename', {id: g.id, name: g.name});
  };
  const groupDelBtn = $('#mapGroupDelete');
  if(groupDelBtn) groupDelBtn.onclick = async () => {
    const g = mapState.editingGroup && (mapState.groups || []).find(x => x.id === mapState.editingGroup);
    if(!g){ mapStatus('请先点分组上的 ✎ 进入编辑', true); return; }
    if(!confirm('确认删除分组「' + g.name + '」？只删除分组本身，不会删除轨迹。')) return;
    try {
      await api('/api/map/groups', {method:'POST', body: JSON.stringify({action:'delete', id: g.id})});
      mapState.editingGroup = null;
      await refreshGroups();
      mapStatus(`已删除分组「${g.name}」（轨迹本身未删除）`);
    } catch(e){ mapStatus('删除分组失败：' + (e.error || '未知错误'), true); }
  };
  const groupExitBtn = $('#mapGroupExit');
  if(groupExitBtn) groupExitBtn.onclick = () => {
    mapState.editingGroup = null;
    renderGroupChips();
    renderGroupEditBar();
    mapStatus('');
  };
  const lpSel = $('#mapLegendPos');
  if(lpSel){
    lpSel.value = mapState.legendPos;
    lpSel.onchange = (e) => { mapState.legendPos = e.target.value; renderTrackLegend(); };
  }
  const exBtn = $('#mapExportBtn');
  if(exBtn) exBtn.onclick = exportMapImage;
  $('#mapOnlyTrails').onchange = (e) => { mapState.onlyTrails = e.target.checked; applyRoadStyle(); };
  $('#mapKeyBtn').onclick = openMapKeyModal;
  $('#mapKeyClose').onclick = closeMapKeyModal;
  $('#mapKeySave').onclick = async () => {
    const tk = $('#mapKeyInput').value.trim();
    if(!tk){ mapStatus('请输入天地图 Key', true); return; }
    try {
      const s = await api('/api/map/config', {method:'POST', body: JSON.stringify({tk})});
      $('#mapKeyInput').value = '';
      $('#mapKeyState').textContent = keyPoolText(s);
      mapState.tkConfigured = true;
      refreshBaseLayer();
      mapStatus(`天地图 Key 已保存（共 ${s.count} 个，新 Key 置顶优先；被限流或失效时后台自动换下一个）`);
    } catch(e){ mapStatus('Key 保存失败：' + (e.error || ''), true); }
  };
  $('#mapKeyClear').onclick = async () => {
    await api('/api/map/config', {method:'POST', body: JSON.stringify({action:'clear'})});
    $('#mapKeyState').textContent = '已清除';
    mapState.tkConfigured = false;
    refreshBaseLayer();
  };
  $('#mapSaveAreaBtn').onclick = () => { if(mapState.drawMode) stopDrawArea(); else startDrawArea(); };
  $('#mapSaveTrackBtn').onclick = () => {
    const b = trackBounds();
    if(!b){ mapStatus('请先叠加至少一条轨迹', true); return; }
    openAreaNameModal('create', {bbox: bboxPad([b.getSouth(), b.getWest(), b.getNorth(), b.getEast()], 0.15), defaultName: areaDefaultName()});
  };
  // 命名弹窗按钮与重命名入口
  const areaNameOk = $('#areaNameOk');
  if(areaNameOk) areaNameOk.onclick = submitAreaName;
  const areaNameCancel = $('#areaNameCancel');
  if(areaNameCancel) areaNameCancel.onclick = closeAreaNameModal;
  const areaNameClose = $('#areaNameClose');
  if(areaNameClose) areaNameClose.onclick = closeAreaNameModal;
  const areaNameInput = $('#areaNameInput');
  if(areaNameInput) areaNameInput.onkeydown = (e) => { if(e.key === 'Enter'){ e.preventDefault(); submitAreaName(); } };
  const areaRenameBtn = $('#mapAreaRename');
  if(areaRenameBtn) areaRenameBtn.onclick = () => {
    const id = $('#mapAreaSel').value;
    if(!id){ mapStatus('请先在「离线区域」下拉里选择要重命名的区域', true); return; }
    const a = mapState.areas.find(x => x.id === id);
    openAreaNameModal('rename', {id, name: a ? a.name : ''});
  };
  $('#mapImportBtn').onclick = () => $('#mapImportFile').click();
  $('#mapImportFile').onchange = async (e) => {
    const f = e.target.files && e.target.files[0]; e.target.value = '';
    if(!f) return;
    try {
      const txt = await f.text();
      const gj = JSON.parse(txt);
      const name = f.name.replace(/\.(geo)?json$/i, '');
      mapStatus('正在导入本地路网 GeoJSON…');
      const r = await api('/api/map/area/import', {method:'POST', body: JSON.stringify({geojson: gj, name})});
      await refreshOfflineAreas();
      $('#mapAreaSel').value = r.meta.id;
      mapState.activeArea = r.meta.id;
      renderRoads(r.roads);
      mapState.map.invalidateSize();
    mapState.map.fitBounds(L.latLngBounds([r.meta.bbox[0], r.meta.bbox[1]], [r.meta.bbox[2], r.meta.bbox[3]]), {animate:false});
      mapStatus(`已导入「${r.meta.name}」：${r.meta.ways} 段路网（不含天地图瓦片）`);
    } catch(err){ mapStatus('导入失败：' + (err.error || err.message || 'GeoJSON 无效'), true); }
  };
  $('#mapAreaSel').onchange = (e) => loadOfflineArea(e.target.value);
  $('#mapAreaDel').onclick = async () => {
    const id = $('#mapAreaSel').value;
    if(!id){ mapStatus('请先选择要删除的离线区域', true); return; }
    const a = mapState.areas.find(x => x.id === id);
    if(!confirm('确认删除离线区域「' + (a ? a.name : id) + '」？此操作不可撤销。')) return;
    try {
      await api('/api/map/area/delete', {method:'POST', body: JSON.stringify({id})});
      $('#mapAreaSel').value = '';
      await loadOfflineArea('');
      await refreshOfflineAreas();
      mapStatus('已删除离线区域');
    } catch(e){ mapStatus('删除失败：' + (e.error || ''), true); }
  };
  m.on('mousedown', e => {
    if(!mapState.drawMode) return;
    mapState.drawStart = e.latlng;
    if(mapState.drawRect) m.removeLayer(mapState.drawRect);
    mapState.drawRect = L.rectangle(L.latLngBounds(e.latlng, e.latlng), {color:T()['--warn'], weight:2, fillOpacity:0.15}).addTo(m);
  });
  m.on('mousemove', e => {
    if(!mapState.drawMode || !mapState.drawStart || !mapState.drawRect) return;
    mapState.drawRect.setBounds(L.latLngBounds(mapState.drawStart, e.latlng));
  });
  m.on('mouseup', e => {
    if(!mapState.drawMode || !mapState.drawStart) return;
    const b = L.latLngBounds(mapState.drawStart, e.latlng);
    const s = b.getSouth(), w = b.getWest(), n = b.getNorth(), ee = b.getEast();
    stopDrawArea();
    if((n-s) < 0.001 || (ee-w) < 0.001){ mapStatus('框选区域过小，请重新框选', true); return; }
    openAreaNameModal('create', {bbox: [s, w, n, ee], defaultName: areaDefaultName()});
  });
  m.on('click', e => {
    if(!ctPickMode) return;
    const lat = +e.latlng.lat.toFixed(6), lon = +e.latlng.lng.toFixed(6);
    cancelCustomTrackPick();
    $('#ctLat').value = lat;
    $('#ctLon').value = lon;
    openCustomTrackModal();
    mapStatus(`已选择起点：${lat}, ${lon}（WGS-84）`);
  });
  bindCustomTrackControls();
  document.addEventListener('keydown', e => {
    if(e.key !== 'Escape') return;
    if(ctPickMode){ cancelCustomTrackPick(); openCustomTrackModal(); mapStatus(''); return; }
    if($('#customTrackModal').classList.contains('open')){ closeCustomTrackModal(); return; }
    if($('#groupNameModal').classList.contains('open')){ closeGroupNameModal(); return; }
    if($('#areaNameModal').classList.contains('open')){ closeAreaNameModal(); return; }
    if(mapState.drawMode) stopDrawArea();
  });
}

// ---------- 主题切换：重绘受主题影响的动态视图 ----------
window.addEventListener('buheng:themechange', () => {
  try {
    if (typeof renderBodyViz === 'function') renderBodyViz();
    if (curTab === 'body') { if (typeof loadBody === 'function') loadBody(); }
    if (curTab === 'cycle') { if (typeof loadCycle === 'function') loadCycle(); }
    if (curTab === 'tracks') {
      document.querySelectorAll('.trk img[src*="/data/tracks/"]').forEach(img => {
        const base = img.getAttribute('src').split('?')[0];
        img.setAttribute('src', base + '?theme=' + window.BUHENG_THEMES.current());
      });
      if (typeof applyRoadStyle === 'function') applyRoadStyle();
      if (typeof renderTrackLayers === 'function') renderTrackLayers();
      if (typeof mapLegend === 'function') mapLegend();
      if (mapState.contour && mapState.contour.cache) { mapState.contour.cache.clear(); if (typeof drawContours === 'function') drawContours(); }
      if (typeof renderTrackLegend === 'function') renderTrackLegend();
    }
    if (typeof loadOverview === 'function' && curTab === 'overview') loadOverview();
  } catch(e) { console.warn('theme redraw', e); }
});
