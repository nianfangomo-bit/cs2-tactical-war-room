(() => {
  const TICK_RATE = 64;

  const state = {
    demos: [],          // loaded demo objects
    overlayDemoIds: new Set(),
    activeDemoId: null,
    activeRoundNum: null,
    viewMode: 'replay', // 'replay' | 'routes'

    // Replay state
    playing: false,
    speed: 1.0,
    currentTick: 0,
    focusSteamId: null,
    focusLineup: null,
    lastFrameTs: 0,

    // Display options
    options: {
      showFov: true,
      showNames: true,
      showNades: true,
      showTrail: true,
    },

    // Route overlay options
    routeTeam: 'ALL',
    routeScope: 'pistol',   // pistol | eco | force | full | all
    routePlayerId: 'ALL',   // 'ALL' or specific steamid
    routeMaxSec: 18,
    routePlaying: false,
    routeShowNades: true,
    roundListFilter: 'pistol',

    // CS2 Sync state
    syncMode: 'off', // off | web_to_cs | cs_to_web | both
    cs2Status: {
      netcon_connected: false,
      gsi_connected: false,
      netcon_port: 2121,
      gsi_state: {},
    },
  };

  // DOM refs
  const $ = (id) => document.getElementById(id);
  const canvas = $('radarCanvas');
  let radar = null;

  function getActiveDemo() {
    return state.demos.find((d) => d.id === state.activeDemoId) || null;
  }

  function getActiveRound() {
    const demo = getActiveDemo();
    if (!demo) return null;
    return demo.rounds.find((r) => r.round === state.activeRoundNum) || demo.rounds[0] || null;
  }

  function setStatus(msg, isErr = false) {
    const el = $('parseStatus');
    el.textContent = msg;
    el.classList.toggle('err', isErr);
  }

  // ---------- CS2 Sync Helpers ----------
  function canControlCs2() {
    return state.syncMode === 'web_to_cs' || state.syncMode === 'both';
  }

  function canFollowCs2() {
    return state.syncMode === 'cs_to_web' || state.syncMode === 'both';
  }

  async function cs2Control(payload) {
    if (!canControlCs2() && !payload.force) return;
    try {
      await fetch('/api/cs2/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch (e) {
      console.warn('cs2Control failed:', e);
    }
  }

  function updateSyncUI() {
    document.querySelectorAll('#syncModeGroup .seg-btn').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.mode === state.syncMode);
    });
    const isEn = window.__uiLang === 'en';
    const modeLabels = isEn
      ? { off: '2D Only', web_to_cs: 'Ctrl CS2', cs_to_web: 'Follow CS2', both: 'Two-Way' }
      : { off: '纯 2D', web_to_cs: '控 CS2', cs_to_web: '跟 CS2', both: '双向' };
    if ($('syncModeLabel')) {
      $('syncModeLabel').textContent = modeLabels[state.syncMode] || (isEn ? '2D Only' : '纯 2D');
    }

    const dot = $('cs2StatusDot');
    dot.classList.remove('ok', 'warn');
    if (state.syncMode !== 'off') {
      if (state.cs2Status.netcon_connected || state.cs2Status.gsi_connected) {
        dot.classList.add('ok');
      } else {
        dot.classList.add('warn');
      }
    }

    $('btnPushToCs2').classList.toggle('hidden', !canControlCs2());

    // Modal status
    $('modalNetconState').textContent = state.cs2Status.netcon_connected
      ? '已连接'
      : (state.cs2Status.netcon_error ? '连接失败' : '未连接');
    $('modalNetconState').style.color = state.cs2Status.netcon_connected ? '#16a34a' : '#64748b';

    $('modalGsiState').textContent = state.cs2Status.gsi_connected ? '实时推送中' : '未收到推送';
    $('modalGsiState').style.color = state.cs2Status.gsi_connected ? '#16a34a' : '#64748b';

    const gsi = state.cs2Status.gsi_state || {};
    if (state.cs2Status.gsi_connected && gsi.map_name) {
      $('modalGsiDetail').textContent = `地图: ${gsi.map_name} · 回合 R${gsi.round || '-'} · 观战: ${gsi.observed_name || '-'}`;
    } else {
      $('modalGsiDetail').textContent = '打开 CS2 播放 Demo 后自动上线';
    }
  }

  function connectSSE() {
    const es = new EventSource('/api/events');
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'status') {
          state.cs2Status = msg.data;
          state.syncMode = msg.data.sync_mode || state.syncMode;
          updateSyncUI();
        } else if (msg.type === 'gsi') {
          state.cs2Status.gsi_connected = true;
          state.cs2Status.gsi_state = msg.data;
          updateSyncUI();
          if (canFollowCs2()) {
            handleIncomingGsi(msg.data);
          }
        } else if (msg.type === 'demo_ingested') {
          if (typeof window.__onDemoAutoIngested === 'function') {
            window.__onDemoAutoIngested(msg.data);
          }
        }
      } catch (e) {}
    };
  }

  function handleIncomingGsi(gsi) {
    const demo = getActiveDemo();
    if (!demo) return;
    if (gsi.observed_steamid && gsi.observed_steamid !== state.focusSteamId) {
      state.focusSteamId = gsi.observed_steamid;
      renderPlayersPanel();
      updateHud();
    }
    if (gsi.round && gsi.round !== state.activeRoundNum) {
      const target = demo.rounds.find((r) => r.round === gsi.round);
      if (target) {
        selectRound(target.round, false);
      }
    }
  }

  // ---------- Demo Loading ----------
  async function loadLocalDemoPath(path) {
    setStatus(`正在解析 ${path.split(/[\\/]/).pop()} ...`);
    try {
      const res = await fetch('/api/parse-local', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      });
      const data = await res.json();
      if (!data.ok) throw new Error(data.error || '解析失败');
      addLoadedDemo(data.demo);
      setStatus(`解析完成 (${data.demo.parsed_in_sec}s): ${data.demo.map_name} · ${data.demo.total_rounds} 回合`);
    } catch (e) {
      setStatus(`解析失败: ${e.message}`, true);
    }
  }

  async function uploadDemoFile(file) {
    setStatus(`正在上传并解析 ${file.name} ...`);
    try {
      const res = await fetch('/api/upload-demo', {
        method: 'POST',
        headers: { 'X-Demo-Filename': encodeURIComponent(file.name) },
        body: file,
      });
      const data = await res.json();
      if (!data.ok) throw new Error(data.error || '解析失败');
      addLoadedDemo(data.demo);
      setStatus(`解析完成 (${data.demo.parsed_in_sec}s): ${data.demo.map_name} · ${data.demo.total_rounds} 回合`);
    } catch (e) {
      setStatus(`解析失败: ${e.message}`, true);
    }
  }

  function addLoadedDemo(demo) {
    const existingIdx = state.demos.findIndex((d) => d.id === demo.id);
    if (existingIdx >= 0) {
      state.demos[existingIdx] = demo;
    } else {
      state.demos.push(demo);
    }
    state.overlayDemoIds.add(demo.id);
    selectDemo(demo.id);
  }

  function selectDemo(demoId) {
    state.activeDemoId = demoId;
    const demo = getActiveDemo();
    if (!demo) return;
    $('radarEmpty').classList.add('hidden');
    renderDemoList();
    renderRoundList();
    populateRoutePlayerSelect();

    // Default to first pistol round (R1)
    const firstPistol = demo.rounds.find((r) => r.is_pistol) || demo.rounds[0];
    if (firstPistol) {
      selectRound(firstPistol.round, false);
    }
    if (state.viewMode === 'grid') {
      renderMultiRoundGrid();
    }
  }

  function populateRoutePlayerSelect() {
    const sel = $('routePlayerFilter');
    const active = getActiveDemo();
    if (!sel || !active) return;
    const prev = state.routePlayerId;
    sel.innerHTML = '<option value="ALL">全部选手 (5v5)</option>';
    const seen = new Map();
    for (const d of state.demos) {
      if (d.map_name !== active.map_name) continue;
      for (const p of d.players || []) {
        if (!seen.has(p.steamid)) seen.set(p.steamid, p.name);
      }
    }
    for (const [sid, name] of seen.entries()) {
      const opt = document.createElement('option');
      opt.value = sid;
      opt.textContent = `单人: ${name}`;
      sel.appendChild(opt);
    }
    if (prev !== 'ALL' && seen.has(prev)) {
      sel.value = prev;
    } else {
      state.routePlayerId = 'ALL';
      sel.value = 'ALL';
    }
  }

  function selectRound(roundNum, syncToCs2 = true) {
    const demo = getActiveDemo();
    if (!demo) return;
    const r = demo.rounds.find((x) => x.round === roundNum);
    if (!r) return;

    state.activeRoundNum = roundNum;
    state.playing = false;
    state.focusLineup = null;
    state.currentTick = r.freeze_end_tick;
    updatePlayBtn();

    const slider = $('timelineSlider');
    slider.min = r.start_tick;
    slider.max = r.tail_tick;
    slider.value = state.currentTick;

    renderRoundList();
    renderTimelineMarkers(r);
    renderPlayersPanel();
    renderKillList(r);
    renderUtilList(r);
    updateHud();

    if (syncToCs2 && canControlCs2()) {
      cs2Control({
        action: 'goto_tick',
        tick: state.currentTick,
        steamid: state.focusSteamId || '',
        player_name: getFocusedPlayerName(),
        timescale: state.speed,
        pause: true,
      });
    }
  }

  function getFocusedPlayerName() {
    const r = getActiveRound();
    if (!r || !state.focusSteamId) return '';
    const p = r.players.find((x) => x.steamid === state.focusSteamId);
    return p ? p.name : '';
  }

  function focusPlayer(steamid, playerName, syncToCs2 = true) {
    state.focusSteamId = steamid || null;
    if (state.viewMode === 'routes' || state.viewMode === 'grid') {
      state.routePlayerId = steamid || 'ALL';
      const sel = $('routePlayerFilter');
      if (sel) sel.value = state.routePlayerId;
      if (state.viewMode === 'grid') renderMultiRoundGrid();
    }
    renderPlayersPanel();
    updateHud();
    if (syncToCs2 && canControlCs2() && (steamid || playerName)) {
      cs2Control({ action: 'spec_player', steamid: steamid || '', player_name: playerName || '' });
    }
  }

  // ---------- UI Renderers ----------
  function renderDemoList() {
    $('demoCount').textContent = state.demos.length;
    const box = $('demoList');
    if (!state.demos.length) {
      box.innerHTML = '<div class="empty-tip">尚未载入 Demo，点击上方「本机快选」或拖入文件</div>';
      return;
    }
    box.innerHTML = '';
    for (const d of state.demos) {
      const div = document.createElement('div');
      div.className = 'demo-item' + (d.id === state.activeDemoId ? ' active' : '');
      const checked = state.overlayDemoIds.has(d.id) ? 'checked' : '';
      div.innerHTML = `
        <input type="checkbox" class="demo-chk" ${checked} title="参与路线叠加" />
        <div class="demo-item-info">
          <div class="demo-item-name" title="${d.filename}">${d.filename}</div>
          <div class="demo-item-meta">${d.map_name} · 比分 ${d.final_score.ct}:${d.final_score.t} · 手枪局 R${d.pistol_rounds.join('/R')}</div>
        </div>
      `;
      div.querySelector('.demo-chk').addEventListener('click', (e) => {
        e.stopPropagation();
        if (e.target.checked) state.overlayDemoIds.add(d.id);
        else state.overlayDemoIds.delete(d.id);
        if (state.viewMode === 'grid') renderMultiRoundGrid();
      });
      div.addEventListener('click', () => selectDemo(d.id));
      box.appendChild(div);
    }
  }

  function renderRoundList() {
    const demo = getActiveDemo();
    const box = $('roundList');
    if (!demo) {
      box.innerHTML = '<div class="empty-tip">载入 Demo 后显示回合</div>';
      return;
    }
    const f = state.roundListFilter || 'pistol';
    const list = demo.rounds.filter((r) => {
      if (f === 'all') return true;
      if (f === 'pistol') return r.is_pistol;
      const ec = r.economy || {};
      return (ec.CT && ec.CT.type === f) || (ec.T && ec.T.type === f);
    });
    if (!list.length) {
      box.innerHTML = '<div class="empty-tip">当前筛选条件下暂无回合</div>';
      return;
    }
    box.innerHTML = '';
    for (const r of list) {
      const div = document.createElement('div');
      const ec = r.economy || {};
      const econCls = r.is_pistol
        ? 'econ-pistol'
        : ((ec.CT?.type === 'full' || ec.T?.type === 'full')
          ? 'econ-full'
          : ((ec.CT?.type === 'force' || ec.T?.type === 'force') ? 'econ-force' : 'econ-eco'));
      div.className = `round-item ${econCls}` + (r.round === state.activeRoundNum ? ' active' : '');
      const winCls = r.winner === 'CT' ? 'badge-win-ct' : 'badge-win-t';
      const ctEq = ec.CT ? `${ec.CT.label} $${(ec.CT.equip / 1000).toFixed(1)}k` : '';
      const tEq = ec.T ? `${ec.T.label} $${(ec.T.equip / 1000).toFixed(1)}k` : '';
      div.innerHTML = `
        <div style="display:flex;flex-direction:column;gap:2px;min-width:0;">
          <div style="display:flex;align-items:center;gap:6px;">
            <strong>R${r.round}</strong>
            ${r.is_pistol ? '<span class="badge-pistol">手枪局</span>' : ''}
            <span class="hint">${r.duration_sec}s</span>
          </div>
          ${(ctEq || tEq) ? `<div class="hint" style="font-size:10px;">CT ${ctEq} · T ${tEq}</div>` : ''}
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">
          <span class="${winCls}">${r.winner || '-'} 胜</span>
          <span class="hint">${r.score_ct}:${r.score_t}</span>
        </div>
      `;
      div.addEventListener('click', () => {
        if (state.viewMode !== 'replay') setViewMode('replay');
        selectRound(r.round, true);
      });
      box.appendChild(div);
    }
  }

  function renderTimelineMarkers(r) {
    const wrap = $('timelineMarkers');
    wrap.innerHTML = '';
    const span = Math.max(1, r.tail_tick - r.start_tick);
    for (const k of r.kills || []) {
      const pct = ((k.tick - r.start_tick) / span) * 100;
      const m = document.createElement('div');
      m.className = 'tl-marker kill';
      m.style.left = `${Math.max(0, Math.min(100, pct))}%`;
      m.title = `${k.sec}s: ${k.attacker} 击杀 ${k.victim} (${k.weapon})`;
      m.addEventListener('click', () => jumpToKillReview(k));
      wrap.appendChild(m);
    }
    for (const g of r.grenades || []) {
      const pct = ((g.tick - r.start_tick) / span) * 100;
      const m = document.createElement('div');
      m.className = 'tl-marker nade';
      m.style.left = `${Math.max(0, Math.min(100, pct))}%`;
      const sec = ((g.tick - r.freeze_end_tick) / TICK_RATE).toFixed(1);
      m.title = `${sec}s: ${g.thrower || ''} ${g.kind} 爆点`;
      m.addEventListener('click', () => {
        state.currentTick = g.tick;
        $('timelineSlider').value = Math.round(state.currentTick);
        updateHud();
      });
      wrap.appendChild(m);
    }
    for (const b of r.bomb || []) {
      if (b.type !== 'planted') continue;
      const pct = ((b.tick - r.start_tick) / span) * 100;
      const m = document.createElement('div');
      m.className = 'tl-marker bomb';
      m.style.left = `${Math.max(0, Math.min(100, pct))}%`;
      m.title = `下包: ${b.player}`;
      wrap.appendChild(m);
    }
  }

  function getCurrentFramePlayers(r) {
    if (!r || !r.frames || !r.frames.length) return [];
    const frames = r.frames;
    let lo = 0;
    let hi = frames.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (frames[mid][0] <= state.currentTick) lo = mid;
      else hi = mid - 1;
    }
    const f = frames[lo];
    const map = new Map();
    for (const row of f[1]) {
      map.set(row[0], { hp: row[5], alive: row[6] === 1, weapon: row[7], defuser: row[9] === 1, armor: row[10] });
    }
    return r.players.map((p) => ({
      ...p,
      ...(map.get(p.slot) || { hp: 0, alive: false, weapon: '', defuser: false, armor: 0 }),
    }));
  }

  function renderPlayersPanel() {
    const r = getActiveRound();
    const box = $('playersPanel');
    if (!r) {
      box.innerHTML = '<div class="empty-tip">载入回合后显示 10 名选手</div>';
      return;
    }
    const current = getCurrentFramePlayers(r);
    const cts = current.filter((p) => p.team === 'CT');
    const ts = current.filter((p) => p.team === 'T');

    box.innerHTML = '';
    const renderGroup = (title, cls, list) => {
      const h = document.createElement('div');
      h.className = `team-header ${cls}`;
      h.textContent = title;
      box.appendChild(h);
      for (const p of list) {
        const row = document.createElement('div');
        const teamCls = p.team === 'CT' ? 'team-ct' : 'team-t';
        row.className = `player-row ${teamCls}`
          + (state.focusSteamId === p.steamid ? ' focused' : '')
          + (!p.alive ? ' dead' : '');
        const hpPct = p.alive ? Math.max(0, Math.min(100, p.hp)) : 0;
        const eq = `${p.armor > 0 ? '🛡' : ''}${p.defuser ? '🔧' : ''}`;
        row.innerHTML = `
          <div class="player-hp-bar" style="width:${hpPct}%"></div>
          <div style="min-width:0;">
            <div class="player-name" title="${p.name}">${p.name}</div>
            <div class="player-weapon">${p.weapon || '-'} ${eq}</div>
          </div>
          <div class="hp-pill">${p.alive ? p.hp : 'DEAD'}</div>
        `;
        row.addEventListener('click', () => {
          const nextId = state.focusSteamId === p.steamid ? null : p.steamid;
          focusPlayer(nextId, nextId ? p.name : '', true);
        });
        box.appendChild(row);
      }
    };

    renderGroup('防守方 (CT)', 'ct', cts);
    renderGroup('进攻方 (T)', 't', ts);
  }

  function renderKillList(r) {
    const box = $('tabKills');
    if (!r || !r.kills || !r.kills.length) {
      box.innerHTML = '<div class="empty-tip">本回合暂无击杀记录</div>';
      return;
    }
    box.innerHTML = '';
    for (const k of r.kills) {
      const div = document.createElement('div');
      div.className = 'kill-item';
      const aCls = k.attacker_team === 'CT' ? 'kill-ct' : 'kill-t';
      const vCls = k.victim_team === 'CT' ? 'kill-ct' : 'kill-t';
      div.innerHTML = `
        <div class="kill-top">
          <div class="kill-names">
            <span class="${aCls}">${k.attacker || '?'}</span>
            <span> → </span>
            <span class="${vCls}">${k.victim || '?'}</span>
          </div>
          <span class="hint">${k.sec}s</span>
        </div>
        <div class="kill-bottom">
          <span class="kill-meta">${k.weapon}${k.headshot ? ' · 爆头' : ''}</span>
          <button class="btn btn-xs btn-primary btn-review">慢放 3s</button>
        </div>
      `;
      div.querySelector('.btn-review').addEventListener('click', () => jumpToKillReview(k));
      box.appendChild(div);
    }
  }

  function renderUtilList(r) {
    const box = $('utilList');
    if (!box) return;
    const list = (r && r.lineups) ? r.lineups : [];
    if (!list.length) {
      box.innerHTML = '<div class="empty-tip">本回合暂无投掷物记录</div>';
      return;
    }
    const demo = getActiveDemo();
    box.innerHTML = '';
    list.forEach((lu, idx) => {
      const div = document.createElement('div');
      div.className = 'util-item';
      const tCls = lu.team === 'CT' ? 'kill-ct' : 'kill-t';
      const stCls = lu.style === '跳投' ? 'jump' : (lu.style === '跑投' ? 'run' : '');
      div.innerHTML = `
        <div class="util-top">
          <div>
            <strong>#${idx + 1} ${lu.kind_cn}</strong>
            <span class="style-tag ${stCls}">${lu.style}</span>
          </div>
          <span class="hint">${lu.sec}s</span>
        </div>
        <div class="util-bottom">
          <span class="kill-meta"><span class="${tCls}">${lu.thrower}</span> · ${lu.team}</span>
          <div class="util-btn-group">
            <button class="btn btn-xs btn-glass btn-save-util" title="收藏到个人道具练习库">收藏</button>
            <button class="btn btn-xs btn-glass btn-rec-3p" title="第三人称避墙机位录制/预览">录3P</button>
            <button class="btn btn-xs btn-primary btn-watch-util">看投掷</button>
          </div>
        </div>
      `;
      div.querySelector('.btn-watch-util').addEventListener('click', () => jumpToUtilReview(lu));
      const saveBtn = div.querySelector('.btn-save-util');
      saveBtn.addEventListener('click', async () => {
        if (!demo) return;
        saveBtn.disabled = true;
        try {
          const res = await fetch('/api/dojo/library/add', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              map_name: demo.map_name,
              round_num: r.round,
              ...lu,
            }),
          });
          const data = await res.json();
          if (data.ok) {
            saveBtn.textContent = '已藏';
            saveBtn.classList.add('btn-primary');
            saveBtn.classList.remove('btn-glass');
          }
        } finally {
          setTimeout(() => { saveBtn.disabled = false; }, 600);
        }
      });
      div.querySelector('.btn-rec-3p').addEventListener('click', () => {
        $('recordModal').classList.remove('hidden');
        $('recModeSelect').value = 'hlae_3p';
        $('recScopeSelect').value = 'utils';
        if (typeof window.__openRecordForLineup === 'function') {
          window.__openRecordForLineup(lu);
        }
      });
      box.appendChild(div);
    });
  }

  function jumpToUtilReview(lu) {
    const r = getActiveRound();
    if (!r) return;
    if (state.viewMode !== 'replay') setViewMode('replay');
    const targetTick = Math.max(r.start_tick, lu.tick - Math.round(TICK_RATE * 2.0));
    state.currentTick = targetTick;
    state.speed = 0.5;
    state.playing = true;
    state.focusSteamId = lu.steamid || state.focusSteamId;
    state.focusLineup = lu;
    updateSpeedBtns();
    updatePlayBtn();
    $('timelineSlider').value = state.currentTick;
    renderPlayersPanel();
    updateHud();
    if (canControlCs2()) {
      cs2Control({
        action: 'goto_tick',
        tick: targetTick,
        steamid: lu.steamid || '',
        player_name: lu.thrower || '',
        timescale: 0.5,
        pause: false,
      });
    }
  }

  function jumpToKillReview(k) {
    const r = getActiveRound();
    if (!r) return;
    // Switch to replay view if currently in routes mode
    if (state.viewMode !== 'replay') setViewMode('replay');

    const targetTick = Math.max(r.start_tick, k.tick - TICK_RATE * 3);
    state.currentTick = targetTick;
    state.speed = 0.5;
    state.playing = true;
    state.focusSteamId = k.attacker_steamid || state.focusSteamId;

    updateSpeedBtns();
    updatePlayBtn();
    $('timelineSlider').value = state.currentTick;
    renderPlayersPanel();
    updateHud();

    if (canControlCs2()) {
      cs2Control({
        action: 'goto_tick',
        tick: targetTick,
        steamid: k.attacker_steamid || '',
        player_name: k.attacker || '',
        timescale: 0.5,
        pause: false,
      });
    }
  }

  function updateHud() {
    const demo = getActiveDemo();
    const r = getActiveRound();
    if (!demo || !r) return;

    $('hudMapName').textContent = demo.map_name.toUpperCase();
    $('hudRoundInfo').textContent = `R${r.round}${r.is_pistol ? ' 手枪局' : ''}`;
    $('sbCtScore').textContent = r.score_ct;
    $('sbTScore').textContent = r.score_t;

    const ec = r.economy || {};
    $('sbCtEcon').textContent = ec.CT ? `${ec.CT.label} $${(ec.CT.equip / 1000).toFixed(1)}k` : '-';
    $('sbTEcon').textContent = ec.T ? `${ec.T.label} $${(ec.T.equip / 1000).toFixed(1)}k` : '-';

    const sec = Math.max(0, (state.currentTick - r.freeze_end_tick) / TICK_RATE);
    $('hudClock').textContent = `${sec.toFixed(1)}s`;
    $('metaTick').textContent = `Tick ${Math.round(state.currentTick)}`;
    $('metaTime').textContent = `${sec.toFixed(1)}s / ${r.duration_sec.toFixed(1)}s`;

    const focusName = getFocusedPlayerName();
    const focusEl = $('hudFocusPlayer');
    if (focusName) {
      focusEl.textContent = `追踪视角: ${focusName}`;
      focusEl.classList.remove('hidden');
    } else {
      focusEl.classList.add('hidden');
    }
  }

  function updatePlayBtn() {
    const isEn = window.__uiLang === 'en';
    $('btnPlayPause').textContent = state.playing ? (isEn ? '⏸ Pause' : '⏸ 暂停') : (isEn ? '▶ Play' : '▶ 播放');
  }

  function updateSpeedBtns() {
    document.querySelectorAll('#speedGroup .speed-btn').forEach((b) => {
      b.classList.toggle('active', Number(b.dataset.speed) === state.speed);
    });
  }

  function setViewMode(mode) {
    state.viewMode = mode;
    document.querySelectorAll('#viewModeGroup .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.view === mode);
    });
    const isRouteLike = mode === 'routes' || mode === 'grid';
    $('replayOpts').classList.toggle('hidden', mode !== 'replay');
    $('routeOpts').classList.toggle('hidden', !isRouteLike);
    $('btnRoutePlay').classList.toggle('hidden', !isRouteLike);
    $('timelineBar').classList.toggle('hidden', mode !== 'replay');
    $('roundGridStage').classList.toggle('hidden', mode !== 'grid');

    // Trigger smooth zoom-fade animation on view change
    const stageEl = mode === 'grid' ? $('roundGridStage') : $('radarStage');
    if (stageEl) {
      stageEl.classList.remove('stage-anim');
      void stageEl.offsetWidth;
      stageEl.classList.add('stage-anim');
    }

    if (mode !== 'replay') {
      state.playing = false;
      updatePlayBtn();
    }
    if (!isRouteLike) {
      state.routePlaying = false;
      const rbtn = $('btnRoutePlay');
      if (rbtn) rbtn.textContent = '▶ 同步起跑';
    }
    if (mode === 'grid') {
      renderMultiRoundGrid();
    } else {
      setTimeout(() => radar && radar.resize(), 20);
    }
  }

  let gridCache = { mapName: null, mapImg: null, cfg: null, items: [] };

  function drawGridFrames(maxSec) {
    const { mapImg, cfg, items } = gridCache;
    if (!cfg || !items.length) return;
    const size = 280;
    const dpr = window.devicePixelRatio || 1;
    const paletteT = ['#f59e0b', '#fbbf24', '#fb923c', '#f97316', '#fde047'];
    const paletteCT = ['#38bdf8', '#60a5fa', '#3b82f6', '#22d3ee', '#818cf8'];

    for (const entry of items) {
      const { cvs, ctx, paths, nades, timeEl } = entry;
      if (cvs.width !== size * dpr) {
        cvs.width = size * dpr;
        cvs.height = size * dpr;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#0b1220';
      ctx.fillRect(0, 0, size, size);
      if (mapImg && mapImg.complete && mapImg.naturalWidth > 0) {
        ctx.drawImage(mapImg, 0, 0, size, size);
      }

      // Draw round utilities (smoke/molotov/he/flash) inside each grid cell
      if (state.routeShowNades && nades && nades.length) {
        for (const g of nades) {
          const detSec = g.sec !== undefined ? g.sec : 0;
          if (maxSec < detSec) continue;
          const sx = ((g.x - cfg.pos_x) / cfg.scale / 1024) * size;
          const sy = ((cfg.pos_y - g.y) / cfg.scale / 1024) * size;
          ctx.save();
          if (g.kind === 'smoke') {
            ctx.fillStyle = 'rgba(226, 232, 240, 0.42)';
            ctx.strokeStyle = 'rgba(248, 250, 252, 0.85)';
            ctx.lineWidth = 1.2;
            ctx.beginPath(); ctx.arc(sx, sy, 8.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          } else if (g.kind === 'molotov') {
            ctx.fillStyle = 'rgba(239, 68, 68, 0.48)';
            ctx.strokeStyle = 'rgba(251, 146, 60, 0.95)';
            ctx.lineWidth = 1.3;
            ctx.beginPath(); ctx.arc(sx, sy, 8, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          } else if (g.kind === 'he') {
            ctx.fillStyle = 'rgba(244, 63, 94, 0.38)';
            ctx.strokeStyle = 'rgba(244, 63, 94, 0.92)';
            ctx.lineWidth = 1.3;
            ctx.beginPath(); ctx.arc(sx, sy, 6.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          } else if (g.kind === 'flash') {
            ctx.fillStyle = 'rgba(254, 249, 195, 0.55)';
            ctx.strokeStyle = 'rgba(250, 204, 21, 0.95)';
            ctx.lineWidth = 1.2;
            ctx.beginPath(); ctx.arc(sx, sy, 5.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          }
          ctx.restore();
        }
      }

      let tIdx = 0;
      let ctIdx = 0;

      for (const p of paths) {
        const raw = p.points || [];
        if (raw.length < 2) continue;

        // Smooth interpolated head & real player yaw at exact maxSec
        const pts = [];
        for (let i = 0; i < raw.length; i++) {
          if (raw[i][3] <= maxSec) {
            pts.push(raw[i]);
          } else {
            if (i > 0 && raw[i - 1][3] < maxSec) {
              const p0 = raw[i - 1];
              const p1 = raw[i];
              const ratio = (maxSec - p0[3]) / Math.max(0.001, p1[3] - p0[3]);
              const interpYaw = (p0.length >= 5 && p1.length >= 5)
                ? TacticalRadar.lerpAngleDeg(p0[4], p1[4], ratio)
                : undefined;
              pts.push([
                p0[0] + (p1[0] - p0[0]) * ratio,
                p0[1] + (p1[1] - p0[1]) * ratio,
                p0[2] + (p1[2] - p0[2]) * ratio,
                maxSec,
                interpYaw,
              ]);
            }
            break;
          }
        }
        if (pts.length < 2) continue;

        const color = p.team === 'CT'
          ? paletteCT[(ctIdx++) % paletteCT.length]
          : paletteT[(tIdx++) % paletteT.length];

        ctx.save();
        ctx.beginPath();
        let started = false;
        let last = null;
        let prev = null;
        for (const pt of pts) {
          const sx = ((pt[0] - cfg.pos_x) / cfg.scale / 1024) * size;
          const sy = ((cfg.pos_y - pt[1]) / cfg.scale / 1024) * size;
          if (!started) { ctx.moveTo(sx, sy); started = true; }
          else ctx.lineTo(sx, sy);
          prev = last;
          last = { sx, sy };
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = 2.2;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.stroke();

        if (last) {
          const lastPt = pts[pts.length - 1];
          const hasRealYaw = lastPt && lastPt.length >= 5 && typeof lastPt[4] === 'number';
          const aimRad = hasRealYaw
            ? (-lastPt[4] * Math.PI) / 180
            : (prev ? Math.atan2(last.sy - prev.sy, last.sx - prev.sx) : null);

          if (aimRad !== null) {
            ctx.beginPath();
            ctx.moveTo(last.sx, last.sy);
            ctx.arc(last.sx, last.sy, 16, aimRad - 0.34, aimRad + 0.34);
            ctx.closePath();
            ctx.fillStyle = p.team === 'CT' ? 'rgba(56, 189, 248, 0.22)' : 'rgba(245, 158, 11, 0.22)';
            ctx.fill();
          }

          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.arc(last.sx, last.sy, 3.6, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 1.2;
          ctx.stroke();

          if (aimRad !== null) {
            const tip = 8.5;
            const base = 4.2;
            ctx.beginPath();
            ctx.moveTo(last.sx + Math.cos(aimRad) * tip, last.sy + Math.sin(aimRad) * tip);
            ctx.lineTo(last.sx + Math.cos(aimRad - 0.45) * base, last.sy + Math.sin(aimRad - 0.45) * base);
            ctx.lineTo(last.sx + Math.cos(aimRad + 0.45) * base, last.sy + Math.sin(aimRad + 0.45) * base);
            ctx.closePath();
            ctx.fillStyle = '#ffffff';
            ctx.fill();
          }
        }
        ctx.restore();
      }
      if (timeEl) timeEl.textContent = `前 ${maxSec.toFixed(1)}s`;
    }
  }

  function renderMultiRoundGrid() {
    const wrap = $('roundGridWrap');
    const active = getActiveDemo();
    if (!wrap || !active) return;

    const mapName = active.map_name;
    if (radar) radar.ensureFallbackBounds(active);
    const cfg = radar ? (radar.mapData[mapName] || radar.fallbackBounds[mapName]) : null;
    const soloSid = state.routePlayerId !== 'ALL' ? state.routePlayerId : null;

    // Collect matching rounds across all checked demos of the same map
    const cards = [];
    for (const d of state.demos) {
      if (d.map_name !== mapName) continue;
      if (!state.overlayDemoIds.has(d.id)) continue;

      for (const r of d.rounds) {
        const ec = r.economy || {};
        if (state.routeScope !== 'all') {
          if (state.routeScope === 'pistol') {
            if (!r.is_pistol) continue;
          } else {
            if (state.routeTeam === 'T' && ec.T?.type !== state.routeScope) continue;
            if (state.routeTeam === 'CT' && ec.CT?.type !== state.routeScope) continue;
            if (state.routeTeam === 'ALL' && ec.T?.type !== state.routeScope && ec.CT?.type !== state.routeScope) continue;
          }
        }

        const pBySid = {};
        for (const p of r.players) pBySid[p.steamid] = p;
        const paths = [];
        for (const [sid, pts] of Object.entries(r.opening_paths || {})) {
          const meta = pBySid[sid];
          if (!meta) continue;
          if (soloSid && sid !== soloSid) continue;
          if (state.routeTeam !== 'ALL' && meta.team !== state.routeTeam) continue;
          paths.push({ steamid: sid, name: meta.name, team: meta.team, points: pts });
        }
        if (!paths.length) continue;
        const roundNades = (r.grenades || []).filter((g) => {
          const gTeam = g.team || (pBySid[g.steamid] ? pBySid[g.steamid].team : '');
          if (soloSid && g.steamid !== soloSid) return false;
          if (state.routeTeam !== 'ALL' && gTeam && gTeam !== state.routeTeam) return false;
          return true;
        });
        cards.push({ demo: d, round: r, paths, nades: roundNades });
      }
    }

    if (!cards.length) {
      gridCache = { mapName, mapImg: null, cfg, items: [] };
      wrap.innerHTML = '<div class="empty-tip" style="grid-column:1/-1;padding:40px;">当前阵营/经济筛选下暂无匹配回合，可切换上方筛选条件</div>';
      return;
    }

    wrap.innerHTML = '';
    const mapImg = new Image();
    mapImg.src = `/maps/${mapName}.png`;
    const items = [];

    for (const c of cards) {
      const r = c.round;
      const ec = r.economy || {};
      const sideEc = state.routeTeam === 'CT' ? ec.CT : (state.routeTeam === 'T' ? ec.T : (ec.T || ec.CT));
      const econStr = sideEc ? `${sideEc.label} $${(sideEc.equip / 1000).toFixed(1)}k` : '';
      const winCls = r.winner === 'CT' ? 'badge-win-ct' : 'badge-win-t';
      const cardEl = document.createElement('div');
      cardEl.className = 'grid-round-card';
      cardEl.title = '点击进入该回合 2D 战术回放';
      cardEl.innerHTML = `
        <div class="grid-card-head">
          <div><strong>R${r.round}</strong> <span class="hint">${econStr}</span></div>
          <span class="${winCls}">${r.winner || '-'} 胜 (${r.score_ct}:${r.score_t})</span>
        </div>
        <canvas class="grid-card-canvas"></canvas>
        <div class="grid-card-foot">
          <span>${c.demo.filename.slice(0, 18)}…</span>
          <span class="grid-time-lbl">前 ${state.routeMaxSec.toFixed(1)}s</span>
        </div>
      `;
      cardEl.addEventListener('click', () => {
        state.activeDemoId = c.demo.id;
        renderDemoList();
        selectRound(r.round, true);
        setViewMode('replay');
      });
      wrap.appendChild(cardEl);
      const cvs = cardEl.querySelector('canvas.grid-card-canvas');
      items.push({
        cvs,
        ctx: cvs.getContext('2d'),
        paths: c.paths,
        nades: c.nades || [],
        timeEl: cardEl.querySelector('.grid-time-lbl'),
      });
    }

    gridCache = { mapName, mapImg, cfg, items };
    const triggerDraw = () => drawGridFrames(state.routeMaxSec);
    if (mapImg.complete) triggerDraw();
    else {
      mapImg.onload = triggerDraw;
      mapImg.onerror = triggerDraw;
    }
  }

  // ---------- Route Overlay Aggregation ----------
  function collectOverlayData() {
    const active = getActiveDemo();
    if (!active) return { paths: [], nades: [] };
    const targetMap = active.map_name;
    const paths = [];
    const nades = [];
    const soloSid = state.routePlayerId !== 'ALL' ? state.routePlayerId : null;

    for (const d of state.demos) {
      if (d.map_name !== targetMap) continue;
      if (!state.overlayDemoIds.has(d.id)) continue;

      for (const r of d.rounds) {
        const pBySid = {};
        for (const p of r.players) pBySid[p.steamid] = p;
        const ec = r.economy || {};

        for (const [sid, pts] of Object.entries(r.opening_paths || {})) {
          const meta = pBySid[sid];
          if (!meta) continue;
          if (soloSid && sid !== soloSid) continue;
          if (state.routeTeam !== 'ALL' && meta.team !== state.routeTeam) continue;

          const teamEcon = ec[meta.team] || { type: r.is_pistol ? 'pistol' : 'unknown', label: r.is_pistol ? '手枪局' : '' };
          if (state.routeScope !== 'all') {
            if (state.routeScope === 'pistol' && !r.is_pistol) continue;
            if (state.routeScope !== 'pistol' && teamEcon.type !== state.routeScope) continue;
          }

          paths.push({
            demoId: d.id,
            round: r.round,
            steamid: sid,
            name: meta.name,
            team: meta.team,
            econType: teamEcon.type,
            econLabel: teamEcon.label,
            points: pts,
          });
        }

        // Collect matching utilities for the same rounds/team/player
        for (const g of r.grenades || []) {
          const gTeam = g.team || (pBySid[g.steamid] ? pBySid[g.steamid].team : '');
          if (soloSid && g.steamid !== soloSid) continue;
          if (state.routeTeam !== 'ALL' && gTeam && gTeam !== state.routeTeam) continue;

          const teamEcon = ec[gTeam] || { type: r.is_pistol ? 'pistol' : 'unknown' };
          if (state.routeScope !== 'all') {
            if (state.routeScope === 'pistol' && !r.is_pistol) continue;
            if (state.routeScope !== 'pistol' && teamEcon.type !== state.routeScope) continue;
          }
          const gSec = g.sec !== undefined ? g.sec : Math.max(0, (g.tick - r.freeze_end_tick) / TICK_RATE);
          if (gSec <= 28) {
            nades.push({ ...g, sec: gSec, team: gTeam, round: r.round });
          }
        }
      }
    }
    return { paths, nades };
  }

  // ---------- Animation Loop ----------
  let lastPlayersRefreshTs = 0;
  function loop(ts) {
    if (!state.lastFrameTs) state.lastFrameTs = ts;
    const dt = Math.min(0.1, (ts - state.lastFrameTs) / 1000);
    state.lastFrameTs = ts;

    const demo = getActiveDemo();
    const round = getActiveRound();

    if (state.viewMode === 'replay' && demo && round) {
      if (state.playing) {
        state.currentTick += dt * TICK_RATE * state.speed;
        if (state.currentTick >= round.tail_tick) {
          state.currentTick = round.tail_tick;
          state.playing = false;
          updatePlayBtn();
        }
        $('timelineSlider').value = Math.round(state.currentTick);
        updateHud();
        if (ts - lastPlayersRefreshTs > 250) {
          renderPlayersPanel();
          lastPlayersRefreshTs = ts;
        }
      }
      radar.renderReplay({
        demo,
        round,
        currentTick: state.currentTick,
        focusSteamId: state.focusSteamId,
        focusLineup: state.focusLineup,
        options: state.options,
      });
    } else if ((state.viewMode === 'routes' || state.viewMode === 'grid') && demo) {
      if (state.routePlaying) {
        state.routeMaxSec += dt * 1.4; // smooth real-time+ synchronized ghost start
        if (state.routeMaxSec >= 25) {
          state.routeMaxSec = 25;
          state.routePlaying = false;
          const rbtn = $('btnRoutePlay');
          if (rbtn) rbtn.textContent = '▶ 同步起跑';
        }
        $('routeSecSlider').value = state.routeMaxSec.toFixed(1);
        $('routeSecVal').textContent = state.routeMaxSec.toFixed(1);
        $('hudClock').textContent = `${state.routeMaxSec.toFixed(1)}s`;
        if (state.viewMode === 'grid') {
          drawGridFrames(state.routeMaxSec);
        }
      }
      if (state.viewMode === 'routes') {
        const soloPlayer = state.routePlayerId !== 'ALL';
        const overlay = collectOverlayData();
        radar.renderRouteOverlay({
          mapName: demo.map_name,
          paths: overlay.paths,
          nades: overlay.nades,
          maxSec: state.routeMaxSec,
          focusSteamId: state.focusSteamId,
          soloPlayer,
          showNades: state.routeShowNades,
        });
      }
    }

    requestAnimationFrame(loop);
  }

  // ---------- Local Demo Picker Modal ----------
  async function openLocalDemoModal() {
    $('localDemoModal').classList.remove('hidden');
    await refreshLocalDemos();
  }

  async function refreshLocalDemos() {
    const customDir = $('customDemoDir').value.trim();
    const listEl = $('localDemoList');
    listEl.innerHTML = '<div class="empty-tip">正在扫描本机 Demo...</div>';
    try {
      const q = customDir ? `?dir=${encodeURIComponent(customDir)}` : '';
      const res = await fetch(`/api/local-demos${q}`);
      const data = await res.json();
      const demos = data.demos || [];
      if (!demos.length) {
        listEl.innerHTML = '<div class="empty-tip">未找到 .dem 文件，请在上方输入你的 Demo 目录路径</div>';
        return;
      }
      listEl.innerHTML = '';
      for (const item of demos) {
        const row = document.createElement('div');
        row.className = 'local-demo-row';
        row.innerHTML = `
          <div style="min-width:0;">
            <div class="local-demo-name">${item.name}</div>
            <div class="local-demo-dir">${item.dir} · ${item.size_mb} MB</div>
          </div>
          <button class="btn btn-sm btn-primary">载入</button>
        `;
        row.querySelector('button').addEventListener('click', async () => {
          $('localDemoModal').classList.add('hidden');
          await loadLocalDemoPath(item.path);
        });
        listEl.appendChild(row);
      }
    } catch (e) {
      listEl.innerHTML = `<div class="empty-tip">扫描失败: ${e.message}</div>`;
    }
  }

  // ---------- Bind Events ----------
  function bindEvents() {
    // Dropzone & file input
    const dz = $('dropzone');
    const fi = $('fileInput');
    dz.addEventListener('click', () => fi.click());
    fi.addEventListener('change', async () => {
      for (const f of fi.files) await uploadDemoFile(f);
      fi.value = '';
    });
    dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', async (e) => {
      e.preventDefault();
      dz.classList.remove('dragover');
      for (const f of e.dataTransfer.files) {
        if (f.name.toLowerCase().endsWith('.dem')) await uploadDemoFile(f);
      }
    });

    // Local demo modal
    $('btnScanLocal').addEventListener('click', openLocalDemoModal);
    $('btnCloseLocalModal').addEventListener('click', () => $('localDemoModal').classList.add('hidden'));
    $('btnRefreshLocalDemos').addEventListener('click', refreshLocalDemos);

    // Round filter select
    $('roundFilterSelect').addEventListener('change', (e) => {
      state.roundListFilter = e.target.value;
      renderRoundList();
    });

    // View mode switch
    document.querySelectorAll('#viewModeGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => setViewMode(btn.dataset.view));
    });

    // Replay options
    $('optFov').addEventListener('change', (e) => { state.options.showFov = e.target.checked; });
    $('optNames').addEventListener('change', (e) => { state.options.showNames = e.target.checked; });
    $('optNades').addEventListener('change', (e) => { state.options.showNades = e.target.checked; });
    $('optTrail').addEventListener('change', (e) => { state.options.showTrail = e.target.checked; });
    $('optLevel').addEventListener('change', (e) => { radar.levelMode = e.target.value; });

    // Route overlay & grid options
    const onRouteFilterChange = () => {
      if (state.viewMode === 'grid') renderMultiRoundGrid();
    };
    $('routeTeamFilter').addEventListener('change', (e) => { state.routeTeam = e.target.value; onRouteFilterChange(); });
    $('routeScopeFilter').addEventListener('change', (e) => { state.routeScope = e.target.value; onRouteFilterChange(); });
    $('routePlayerFilter').addEventListener('change', (e) => {
      state.routePlayerId = e.target.value;
      state.focusSteamId = state.routePlayerId === 'ALL' ? null : state.routePlayerId;
      renderPlayersPanel();
      updateHud();
      onRouteFilterChange();
    });
    $('optRouteNades').addEventListener('change', (e) => {
      state.routeShowNades = e.target.checked;
      if (state.viewMode === 'grid') drawGridFrames(state.routeMaxSec);
    });
    $('btnRoutePlay').addEventListener('click', () => {
      if (!state.routePlaying && state.routeMaxSec >= 24.5) {
        state.routeMaxSec = 0;
        $('routeSecSlider').value = '0';
        $('routeSecVal').textContent = '0.0';
      }
      state.routePlaying = !state.routePlaying;
      $('btnRoutePlay').textContent = state.routePlaying ? '⏸ 暂停起跑' : '▶ 同步起跑';
    });
    $('routeSecSlider').addEventListener('input', (e) => {
      state.routePlaying = false;
      $('btnRoutePlay').textContent = '▶ 同步起跑';
      state.routeMaxSec = Number(e.target.value);
      $('routeSecVal').textContent = state.routeMaxSec.toFixed(1);
      $('hudClock').textContent = `${state.routeMaxSec.toFixed(1)}s`;
      if (state.viewMode === 'grid') drawGridFrames(state.routeMaxSec);
    });
    $('btnClearFocus').addEventListener('click', () => {
      state.routePlayerId = 'ALL';
      const sel = $('routePlayerFilter');
      if (sel) sel.value = 'ALL';
      focusPlayer(null, '', false);
    });

    // Timeline controls
    $('btnPlayPause').addEventListener('click', () => {
      const r = getActiveRound();
      if (!r) return;
      if (state.currentTick >= r.tail_tick) state.currentTick = r.freeze_end_tick;
      state.playing = !state.playing;
      updatePlayBtn();
      if (canControlCs2()) {
        cs2Control({ action: state.playing ? 'resume' : 'pause' });
      }
    });

    $('btnBack3s').addEventListener('click', () => {
      const r = getActiveRound();
      if (!r) return;
      state.currentTick = Math.max(r.start_tick, state.currentTick - TICK_RATE * 3);
      $('timelineSlider').value = Math.round(state.currentTick);
      updateHud();
      renderPlayersPanel();
      if (canControlCs2()) {
        cs2Control({ action: 'goto_tick', tick: Math.round(state.currentTick), steamid: state.focusSteamId || '', player_name: getFocusedPlayerName() });
      }
    });

    $('btnResetStart').addEventListener('click', () => {
      const r = getActiveRound();
      if (!r) return;
      state.currentTick = r.freeze_end_tick;
      $('timelineSlider').value = Math.round(state.currentTick);
      updateHud();
      renderPlayersPanel();
      if (canControlCs2()) {
        cs2Control({ action: 'goto_tick', tick: Math.round(state.currentTick), steamid: state.focusSteamId || '', player_name: getFocusedPlayerName() });
      }
    });

    document.querySelectorAll('#speedGroup .speed-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.speed = Number(btn.dataset.speed);
        updateSpeedBtns();
        if (canControlCs2()) {
          cs2Control({ action: 'timescale', timescale: state.speed });
        }
      });
    });

    $('timelineSlider').addEventListener('input', (e) => {
      state.currentTick = Number(e.target.value);
      updateHud();
      renderPlayersPanel();
    });

    $('timelineSlider').addEventListener('change', (e) => {
      state.currentTick = Number(e.target.value);
      if (canControlCs2()) {
        cs2Control({
          action: 'goto_tick',
          tick: Math.round(state.currentTick),
          steamid: state.focusSteamId || '',
          player_name: getFocusedPlayerName(),
        });
      }
    });

    $('btnPushToCs2').addEventListener('click', () => {
      cs2Control({
        action: 'goto_tick',
        tick: Math.round(state.currentTick),
        steamid: state.focusSteamId || '',
        player_name: getFocusedPlayerName(),
        timescale: state.speed,
        pause: !state.playing,
      });
    });

    // Keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
      if (e.code === 'Escape') {
        ['localDemoModal', 'cs2Modal', 'cfgModal', 'recordModal', 'cfgMgrModal'].forEach((id) =>
          $(id)?.classList.add('hidden')
        );
        return;
      }
      if (e.code === 'Space') {
        e.preventDefault();
        if (state.viewMode === 'replay') $('btnPlayPause').click();
        else $('btnRoutePlay').click();
      } else if (e.code === 'KeyF') {
        e.preventDefault();
        $('btnFocusCanvas').click();
      } else if (e.code === 'ArrowLeft') {
        if (state.viewMode === 'replay') {
          const r = getActiveRound();
          if (!r) return;
          state.currentTick = Math.max(r.start_tick, state.currentTick - TICK_RATE);
          $('timelineSlider').value = Math.round(state.currentTick);
          updateHud();
        } else {
          state.routePlaying = false;
          $('btnRoutePlay').textContent = '▶ 同步起跑';
          state.routeMaxSec = Math.max(0, state.routeMaxSec - 1);
          $('routeSecSlider').value = state.routeMaxSec.toFixed(1);
          $('routeSecVal').textContent = state.routeMaxSec.toFixed(1);
          $('hudClock').textContent = `${state.routeMaxSec.toFixed(1)}s`;
          if (state.viewMode === 'grid') drawGridFrames(state.routeMaxSec);
        }
      } else if (e.code === 'ArrowRight') {
        if (state.viewMode === 'replay') {
          const r = getActiveRound();
          if (!r) return;
          state.currentTick = Math.min(r.tail_tick, state.currentTick + TICK_RATE);
          $('timelineSlider').value = Math.round(state.currentTick);
          updateHud();
        } else {
          state.routePlaying = false;
          $('btnRoutePlay').textContent = '▶ 同步起跑';
          state.routeMaxSec = Math.min(25, state.routeMaxSec + 1);
          $('routeSecSlider').value = state.routeMaxSec.toFixed(1);
          $('routeSecVal').textContent = state.routeMaxSec.toFixed(1);
          $('hudClock').textContent = `${state.routeMaxSec.toFixed(1)}s`;
          if (state.viewMode === 'grid') drawGridFrames(state.routeMaxSec);
        }
      }
    });

    // Sync mode buttons
    document.querySelectorAll('#syncModeGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const mode = btn.dataset.mode;
        state.syncMode = mode;
        updateSyncUI();
        await fetch('/api/cs2/mode', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode }),
        });
        if (mode !== 'off' && !state.cs2Status.netcon_connected && (mode === 'web_to_cs' || mode === 'both')) {
          await fetch('/api/cs2/connect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ port: Number($('inputNetconPort').value || 2121) }),
          });
        }
      });
    });

    // Player CFG Backup & Recording CFG Manager Modal
    const refreshCfgManager = async () => {
      try {
        const res = await fetch('/api/cfg/status');
        const st = await res.json();
        if (st.has_backup) {
          $('cfgBackupState').textContent = `已备份 ${st.backup_count} 个配置文件`;
          $('cfgBackupState').style.color = st.restore_recommended ? '#d97706' : '#16a34a';
          $('cfgBackupSub').textContent = `最近备份: ${st.backup_time}${st.restore_recommended ? ' · 上次录制后尚未恢复原生配置' : ''}`;
        } else {
          $('cfgBackupState').textContent = '尚未备份';
          $('cfgBackupState').style.color = '#64748b';
          $('cfgBackupSub').textContent = '首次录屏前会自动备份你的画质、准星与键位配置';
        }
        $('recCfgEditor').value = st.recording_cfg || '';
      } catch (e) {}
    };

    $('btnCfgMgr').addEventListener('click', () => {
      $('cfgMgrModal').classList.remove('hidden');
      $('cfgMgrBackupMsg').textContent = '';
      $('cfgMgrRecMsg').textContent = '';
      refreshCfgManager();
    });
    $('btnCloseCfgMgr').addEventListener('click', () => $('cfgMgrModal').classList.add('hidden'));

    $('btnDoBackupCfg').addEventListener('click', async () => {
      $('cfgMgrBackupMsg').textContent = '正在备份游戏配置...';
      $('cfgMgrBackupMsg').classList.remove('err');
      const res = await fetch('/api/cfg/backup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: true }),
      });
      const data = await res.json();
      if (data.ok) {
        $('cfgMgrBackupMsg').textContent = `备份成功 (${data.count} 个文件): ${data.backup_dir}`;
        refreshCfgManager();
      } else {
        $('cfgMgrBackupMsg').textContent = data.error || '备份失败';
        $('cfgMgrBackupMsg').classList.add('err');
      }
    });

    $('btnDoRestoreCfg').addEventListener('click', async () => {
      $('cfgMgrBackupMsg').textContent = '正在恢复游戏配置...';
      $('cfgMgrBackupMsg').classList.remove('err');
      const res = await fetch('/api/cfg/restore', { method: 'POST' });
      const data = await res.json();
      if (data.ok) {
        $('cfgMgrBackupMsg').textContent = `已成功恢复 ${data.restored} 个原生游戏配置文件（备份时间 ${data.backup_time}）`;
        refreshCfgManager();
      } else {
        $('cfgMgrBackupMsg').textContent = data.error || '恢复失败';
        $('cfgMgrBackupMsg').classList.add('err');
      }
    });

    $('btnSaveRecCfg').addEventListener('click', async () => {
      $('cfgMgrRecMsg').textContent = '正在保存录制配置...';
      const res = await fetch('/api/cfg/recording', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: $('recCfgEditor').value, sync_to_cs2: true }),
      });
      const data = await res.json();
      if (data.ok) {
        $('cfgMgrRecMsg').textContent = data.cs2_cfg_path
          ? `已保存并同步到 CS2: ${data.cs2_cfg_path}`
          : `已保存到本地: ${data.saved_path}`;
      } else {
        $('cfgMgrRecMsg').textContent = data.error || '保存失败';
      }
    });

    // CS2 Helper modal
    $('btnCs2Setup').addEventListener('click', async () => {
      $('cs2Modal').classList.remove('hidden');
      try {
        const res = await fetch('/api/cs2/status');
        const st = await res.json();
        state.cs2Status = st;
        $('inputNetconPort').value = st.netcon_port || 2121;
        $('launchOptCode').textContent = `-netconport ${st.netcon_port || 2121}`;
        if (st.detected_cfg_dirs && st.detected_cfg_dirs.length && !$('inputCs2CfgDir').value) {
          $('inputCs2CfgDir').value = st.detected_cfg_dirs[0];
        }
        updateSyncUI();
      } catch (e) {}
    });
    $('btnCloseCs2Modal').addEventListener('click', () => $('cs2Modal').classList.add('hidden'));

    $('btnConnectNetcon').addEventListener('click', async () => {
      const port = Number($('inputNetconPort').value || 2121);
      $('launchOptCode').textContent = `-netconport ${port}`;
      const res = await fetch('/api/cs2/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ port }),
      });
      const data = await res.json();
      if (data.status) {
        state.cs2Status = data.status;
        updateSyncUI();
      }
    });

    $('btnCopyLaunchOpt').addEventListener('click', () => {
      navigator.clipboard?.writeText($('launchOptCode').textContent);
      $('btnCopyLaunchOpt').textContent = '已复制';
      setTimeout(() => { $('btnCopyLaunchOpt').textContent = '复制'; }, 1200);
    });

    const installGsi = async (customDir) => {
      const msgEl = $('gsiInstallMsg');
      msgEl.textContent = '正在写入 GSI 配置...';
      msgEl.classList.remove('err');
      const res = await fetch('/api/cs2/install-gsi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cfg_dir: customDir || '' }),
      });
      const data = await res.json();
      if (data.ok) {
        msgEl.textContent = `已写入: ${data.path}`;
      } else {
        msgEl.textContent = data.error || '写入失败';
        msgEl.classList.add('err');
      }
    };
    $('btnInstallGsi').addEventListener('click', () => installGsi($('inputCs2CfgDir').value.trim()));
    $('btnInstallGsiCustom').addEventListener('click', () => installGsi($('inputCs2CfgDir').value.trim()));

    $('btnCs2PlayCurrentDemo').addEventListener('click', () => {
      const demo = getActiveDemo();
      if (!demo) {
        alert('请先载入一个 Demo');
        return;
      }
      cs2Control({ action: 'playdemo', path: demo.filepath, force: true });
    });
    $('btnCs2Pause').addEventListener('click', () => cs2Control({ action: 'pause', force: true }));
    $('btnCs2Resume').addEventListener('click', () => cs2Control({ action: 'resume', force: true }));

    // Streamlined Topbar Popovers & Primary Nav Active State
    const closeAllPopovers = () => {
      if ($('syncPopover')) $('syncPopover').classList.add('hidden');
      if ($('morePopover')) $('morePopover').classList.add('hidden');
    };
    const setPrimaryNavActive = (activeId) => {
      document.querySelectorAll('#primaryNav .nav-pill').forEach((b) => {
        b.classList.toggle('active', b.id === activeId);
      });
    };
    window.__setPrimaryNavActive = setPrimaryNavActive;

    if ($('btnSyncPopover')) {
      $('btnSyncPopover').addEventListener('click', (e) => {
        e.stopPropagation();
        const wasHidden = $('syncPopover').classList.contains('hidden');
        closeAllPopovers();
        if (wasHidden) $('syncPopover').classList.remove('hidden');
      });
    }
    if ($('btnMorePopover')) {
      $('btnMorePopover').addEventListener('click', (e) => {
        e.stopPropagation();
        const wasHidden = $('morePopover').classList.contains('hidden');
        closeAllPopovers();
        if (wasHidden) $('morePopover').classList.remove('hidden');
      });
    }
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.popover-wrap')) closeAllPopovers();
    });
    ['btnCs2Setup', 'btnFocusCanvas', 'btnHudMode', 'btnOpenReviewModal', 'btnCfgMgr'].forEach((id) => {
      if ($(id)) $(id).addEventListener('click', closeAllPopovers);
    });
    if ($('navRadarHome')) {
      $('navRadarHome').addEventListener('click', () => {
        closeAllPopovers();
        ['scoutModal', 'cloneModal', 'dojoModal', 'reviewModal', 'cfgMgrModal', 'cs2Modal', 'recordModal', 'cfgModal', 'localDemoModal'].forEach((mid) => {
          if ($(mid)) $(mid).classList.add('hidden');
        });
        setPrimaryNavActive('navRadarHome');
      });
    }
    if ($('btnQuickPlatImport')) {
      $('btnQuickPlatImport').addEventListener('click', () => {
        $('scoutModal').classList.remove('hidden');
        setPrimaryNavActive('btnOpenScoutModal');
        document.querySelector('#scoutMainTabs [data-stab="import"]')?.click();
      });
    }

    // Focus Canvas Mode (smoothly hide/show sidebars so radar/grid zooms to full width)
    const toggleFocusCanvas = (forceVal) => {
      const next = typeof forceVal === 'boolean' ? forceVal : !document.body.classList.contains('focus-canvas');
      document.body.classList.toggle('focus-canvas', next);
      const btn = $('btnFocusCanvas');
      if (btn) {
        btn.classList.toggle('active-item', next);
        btn.title = next ? '退出专注大屏（快捷键 F）' : '专注大屏（快捷键 F）';
      }
    };
    $('btnFocusCanvas').addEventListener('click', () => toggleFocusCanvas());

    // Dark / Light Desktop Theme Toggle (default: sleek matte dark matching CS工具箱)
    const applyTheme = (dark) => {
      document.body.classList.toggle('theme-dark', dark);
      const tbtn = $('btnThemeToggle');
      if (tbtn) {
        tbtn.title = dark ? '切换为浅色主题' : '切换为深色桌面主题';
        tbtn.innerHTML = dark
          ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>'
          : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
      }
    };
    const savedTheme = localStorage.getItem('cs2_warroom_theme');
    applyTheme(savedTheme !== 'light');
    if ($('btnThemeToggle')) {
      $('btnThemeToggle').addEventListener('click', () => {
        const nextDark = !document.body.classList.contains('theme-dark');
        localStorage.setItem('cs2_warroom_theme', nextDark ? 'dark' : 'light');
        applyTheme(nextDark);
      });
    }

    // Bilingual UI Toggle (中文 / English) + ?lang=en URL support
    const I18N_MAP = {
      // [selector, zh, en]
      '.brand-title': ['CS2 战术复盘台', 'CS2 Tactical War Room'],
      '.brand-sub': ['本地优先 · 雷达分析与赛前侦察', 'Local-First · 2D Radar & Scouting'],
      '#navRadarHome .rail-lbl': ['雷达', 'Radar'],
      '#btnOpenScoutModal .rail-lbl': ['侦察', 'Scout'],
      '#btnOpenCloneModal .rail-lbl': ['战术库', '1P Lib'],
      '#btnOpenDojoModal .rail-lbl': ['练习台', 'Trainer'],
      '#btnOpenReviewModal .rail-lbl': ['审核', 'Review'],
      '#btnCfgMgr .rail-lbl': ['配置', 'CFG'],
      '.rail-ver-lbl': ['版本', 'VER'],
      '#syncPopover .popover-title': ['CS2 客户端同步模式', 'CS2 Client Sync Mode'],
      '#syncModeGroup [data-mode="off"]': ['纯 2D', '2D Only'],
      '#syncModeGroup [data-mode="web_to_cs"]': ['控 CS2', 'Ctrl CS2'],
      '#syncModeGroup [data-mode="cs_to_web"]': ['跟 CS2', 'Follow'],
      '#syncModeGroup [data-mode="both"]': ['双向', 'Two-Way'],
      '#btnCs2Setup span:first-child': ['CS2 连接与端口配置', 'CS2 Connection Setup'],
      '.left-panel .card:nth-child(1) h3': ['导入 Demo', 'Import Demo'],
      '#btnScanLocal': ['本机', 'Local'],
      '#btnQuickPlatImport': ['平台监听', 'Auto-Watch'],
      '.drop-title': ['拖入或选择 .dem 文件', 'Drop or select .dem files'],
      '.left-panel .card:nth-child(3) h3': ['回合', 'Rounds'],
      '#viewModeGroup [data-view="replay"]': ['2D 战术回放', '2D Replay'],
      '#viewModeGroup [data-view="routes"]': ['路线叠加', 'Routes'],
      '#viewModeGroup [data-view="grid"]': ['多回合宫格对比', 'Multi-Round Grid'],
      '#btnQuickRecordRound1P': ['录本回合 5人1P', 'Record 5-POV'],
      '#btnRoutePlay': ['▶ 同步起跑', '▶ Sync Play'],
      '#btnBack3s': ['↺ -3s', '↺ -3s'],
      '#btnResetStart': ['开局', 'Start'],
      '#btnPushToCs2': ['同步到 CS2', 'Sync CS2'],
      '.right-panel .card:nth-child(1) h3': ['选手', 'Players'],
      '#btnClearFocus': ['重置', 'Reset'],
      '#rightBottomTabs [data-tab="kills"]': ['交火切片', 'Duels'],
      '#rightBottomTabs [data-tab="utils"]': ['道具复盘', 'Utility'],
      '#btnOpenRecordModal': ['批量录屏', 'Batch Record'],
      '#btnOpenCfgModal': ['跑图 CFG', 'Practice CFG'],
      '#scoutModal .modal-head h3': ['多平台赛前对手侦察', 'Pre-Match Opponent Scouting'],
      '#scoutMainTabs [data-stab="dossier"]': ['对手预测与简报', 'Dossier & Stats'],
      '#scoutMainTabs [data-stab="import"]': ['多平台导入 Demo', 'Auto-Watch & Import'],
      '#btnCloseScoutModal': ['关闭', 'Close'],
      '#scoutSideGroup [data-side="T"]': ['进攻端 T', 'T Side'],
      '#scoutSideGroup [data-side="CT"]': ['防守端 CT', 'CT Side'],
      '#scoutFocusGroup [data-focus="pistol"]': ['手枪局专项', 'Pistol Focus'],
      '#scoutFocusGroup [data-focus="full"]': ['长枪 Timing', 'Gun Timing'],
      '#scoutFocusGroup [data-focus="force"]': ['强起局', 'Force'],
      '#scoutFocusGroup [data-focus="all"]': ['全局', 'All'],
      '#btnGenScoutCard': ['刷新简报图', 'Refresh Card'],
      '#btnOpenScoutCardFile': ['定位当前图', 'Locate PNG'],
      '#btnExportDualCards': ['导出 T+CT 双面简报', 'Export T+CT Pack'],
      '#btnCopyAiPrompt': ['复制给 DS / AI', 'Copy Prompt for AI'],
      '#btnRefreshScoutPool': ['刷新', 'Refresh'],
      '#scoutKeyRoundsCard .sc-label': ['最近场次必看关键回合（手枪局 / 首长枪 / CT 前压 · 点一下直跳 2D 复盘）', 'Recent Matches Key Rounds (Pistol / 1st Gun / CT Push · Click to Jump to 2D Replay)'],
      '#scoutGunTimingCard .sc-label': ['长枪第一时间击杀 Timing 分布（首杀时间段 · 拿首杀率 · 首杀胜率）', 'Gun-Round First-Kill Timing Distribution (Time Buckets · FK% · Win-after-FK%)'],
      '#cloneModal .modal-head h3': ['战术视频库与 5 人复刻', '5-POV Tactic Video Library'],
      '#cloneMainTabs [data-ctab="library"]': ['战术视频库', 'Video Library'],
      '#cloneMainTabs [data-ctab="record"]': ['录制新战术', 'Record New Tactic'],
      '#btnCloseCloneModal': ['关闭', 'Close'],
      '#dojoModal .modal-head h3': ['个人道具积累库与互动练习台', 'Utility Library & In-Game Trainer'],
      '#btnCloseDojoModal': ['关闭', 'Close'],
      '#reviewModal .modal-head h3': ['第三人称避墙录制审核队列', '3P Anti-Occlusion Review Queue'],
      '#btnCloseReviewModal': ['关闭', 'Close'],
    };

    const applyUiLang = (lang) => {
      const isEn = lang === 'en';
      window.__uiLang = isEn ? 'en' : 'zh';
      document.documentElement.lang = isEn ? 'en' : 'zh-CN';
      document.title = isEn ? 'CS2 Tactical War Room' : 'CS2 战术复盘台 · 桌面工作站';
      const idx = isEn ? 1 : 0;
      for (const [sel, pair] of Object.entries(I18N_MAP)) {
        const el = document.querySelector(sel);
        if (el) el.textContent = pair[idx];
      }
      // Translate checkbox labels cleanly while preserving <input>
      const chkLabels = {
        optFov: ['视野', 'FOV'],
        optNames: ['名字', 'Names'],
        optNades: ['道具', 'Nades'],
        optTrail: ['尾迹', 'Trails'],
        optRouteNades: ['道具', 'Nades'],
      };
      for (const [cid, pair] of Object.entries(chkLabels)) {
        const inp = $(cid);
        if (inp && inp.parentElement) {
          const nodes = [...inp.parentElement.childNodes].filter((n) => n.nodeType === 3);
          if (nodes.length) nodes[nodes.length - 1].textContent = ' ' + pair[idx];
        }
      }
      // Translate play button & round filter options
      if ($('btnPlayPause')) {
        $('btnPlayPause').textContent = state.playing ? (isEn ? '⏸ Pause' : '⏸ 暂停') : (isEn ? '▶ Play' : '▶ 播放');
      }
      const rfMap = {
        pistol: ['仅手枪局', 'Pistol Only'],
        all: ['全部回合', 'All Rounds'],
        eco: ['含 ECO 局', 'Eco Rounds'],
        force: ['含强起/半起', 'Force / Half'],
        full: ['含长枪局', 'Full Buy'],
      };
      if ($('roundFilterSelect')) {
        [...$('roundFilterSelect').options].forEach((opt) => {
          if (rfMap[opt.value]) opt.textContent = rfMap[opt.value][idx];
        });
      }
      // Translate floor level dropdown & Matches header
      const lvMap = { auto: ['自动楼层', 'Auto Level'], upper: ['仅上层', 'Upper Only'], lower: ['仅下层', 'Lower Only'] };
      if ($('optLevel')) {
        [...$('optLevel').options].forEach((opt) => {
          if (lvMap[opt.value]) opt.textContent = lvMap[opt.value][idx];
        });
      }
      const matchH3 = document.querySelector('.left-panel .card:nth-child(2) h3');
      if (matchH3 && matchH3.firstChild && matchH3.firstChild.nodeType === 3) {
        matchH3.firstChild.textContent = isEn ? 'Matches ' : '场次 ';
      }
      if ($('scoutPlayerSearch')) {
        $('scoutPlayerSearch').placeholder = isEn ? 'Search nickname or SteamID64...' : '搜索对手昵称或 SteamID64...';
      }
      const rsMap = {
        clean: ['主干流向 (清爽)', 'Main Corridors (Clean)'],
        minimal: ['极简 (仅大方向)', 'Minimal (Macro Only)'],
        raw: ['全量细线', 'All Raw Paths'],
      };
      if ($('scoutRouteStyle')) {
        [...$('scoutRouteStyle').options].forEach((opt) => {
          if (rsMap[opt.value]) opt.textContent = rsMap[opt.value][idx];
        });
      }
      if ($('btnLangToggle')) {
        $('btnLangToggle').textContent = isEn ? '中' : 'EN';
      }
      updatePlayBtn();
      updateSyncUI();
    };

    const urlLang = new URLSearchParams(window.location.search).get('lang');
    const initLang = urlLang === 'en' || urlLang === 'zh'
      ? urlLang
      : (localStorage.getItem('cs2_warroom_lang') || 'zh');
    applyUiLang(initLang);
    if ($('btnLangToggle')) {
      $('btnLangToggle').addEventListener('click', () => {
        const nextLang = window.__uiLang === 'en' ? 'zh' : 'en';
        localStorage.setItem('cs2_warroom_lang', nextLang);
        applyUiLang(nextLang);
      });
    }

    // Pure Mini-Map HUD Mode (for Picture-in-Picture / OBS)
    const setHudMode = (on) => {
      if (on && state.viewMode === 'grid') setViewMode('replay');
      document.body.classList.toggle('hud-mode', on);
      setTimeout(() => radar && radar.resize(), 30);
    };
    $('btnHudMode').addEventListener('click', () => setHudMode(true));
    $('btnExitHud').addEventListener('click', () => setHudMode(false));

    // Right Bottom Tabs (Kills vs Utilities)
    document.querySelectorAll('#rightBottomTabs .tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tab = btn.dataset.tab;
        document.querySelectorAll('#rightBottomTabs .tab-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.tab === tab)
        );
        $('tabKills').classList.toggle('hidden', tab !== 'kills');
        $('tabUtils').classList.toggle('hidden', tab !== 'utils');
      });
    });

    // Physics-based duplicate grenade clustering:
    // Same grenade kind + throw stand distance <= 64u + landing distance <= 140u (or aim angle within 12 deg)
    const deduplicateLineups = (items) => {
      const clusters = [];
      const angleDiff = (a, b) => Math.abs(((((a - b) % 360) + 540) % 360) - 180);

      for (const lu of items) {
        let matched = null;
        for (const cl of clusters) {
          const rep = cl.rep;
          if (rep.kind !== lu.kind) continue;
          const standDist = Math.hypot((rep.x || 0) - (lu.x || 0), (rep.y || 0) - (lu.y || 0), (rep.z || 0) - (lu.z || 0));
          if (standDist > 64) continue;

          const bothHaveDet = rep.det_x !== undefined && lu.det_x !== undefined;
          if (bothHaveDet) {
            const detDist = Math.hypot(rep.det_x - lu.det_x, rep.det_y - lu.det_y);
            if (detDist <= 140) {
              matched = cl;
              break;
            }
          } else if (angleDiff(rep.yaw || 0, lu.yaw || 0) <= 12 && Math.abs((rep.pitch || 0) - (lu.pitch || 0)) <= 10) {
            matched = cl;
            break;
          }
        }

        if (matched) {
          matched.count += 1;
          if (lu._round && !matched.rounds.includes(lu._round)) matched.rounds.push(lu._round);
        } else {
          clusters.push({
            rep: lu,
            count: 1,
            rounds: lu._round ? [lu._round] : [],
          });
        }
      }
      // Sort repeated signature utilities first
      clusters.sort((a, b) => b.count - a.count || (a.rep._round || 0) - (b.rep._round || 0) || a.rep.sec - b.rep.sec);
      return clusters.map((cl) => ({
        ...cl.rep,
        _dupCount: cl.count,
        _dupRounds: cl.rounds,
      }));
    };

    // In-Game Practice CFG Modal
    const refreshPracticeCfg = async (writeToCs2 = false) => {
      const demo = getActiveDemo();
      const r = getActiveRound();
      if (!demo || !r) return;
      $('cfgStatusMsg').textContent = writeToCs2 ? '正在写入教学脚本...' : '';
      const cfgScope = $('cfgScopeSelect') ? $('cfgScopeSelect').value : 'round';
      let srcLineups = [];
      if (cfgScope === 'match_dedup') {
        const all = [];
        for (const rd of demo.rounds || []) {
          for (const lu of rd.lineups || []) all.push({ ...lu, _round: rd.round });
        }
        srcLineups = deduplicateLineups(all);
      } else {
        srcLineups = r.lineups || [];
      }
      const res = await fetch('/api/tactics/practice-cfg', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          map_name: demo.map_name,
          round_num: r.round,
          lineups: srcLineups,
          team_filter: $('cfgTeamSelect').value,
          write_to_cs2: writeToCs2,
        }),
      });
      const data = await res.json();
      if (data.ok) {
        $('cfgPreviewBox').textContent = data.content;
        if (writeToCs2 && data.written_path) {
          $('cfgStatusMsg').textContent = `已写入 (${data.count} 颗道具): ${data.written_path}`;
        } else {
          $('cfgStatusMsg').textContent = `已生成 ${data.count} 颗道具教学脚本${cfgScope === 'match_dedup' ? '（整场已自动去重）' : ''}`;
        }
      } else {
        $('cfgStatusMsg').textContent = data.error || '生成失败';
      }
    };

    $('btnOpenCfgModal').addEventListener('click', () => {
      $('cfgModal').classList.remove('hidden');
      refreshPracticeCfg(false);
    });
    $('btnCloseCfgModal').addEventListener('click', () => $('cfgModal').classList.add('hidden'));
    $('cfgTeamSelect').addEventListener('change', () => refreshPracticeCfg(false));
    $('cfgScopeSelect').addEventListener('change', () => refreshPracticeCfg(false));
    $('btnWritePracticeCfg').addEventListener('click', () => refreshPracticeCfg(true));
    $('btnCopyPracticeCfg').addEventListener('click', () => {
      navigator.clipboard?.writeText($('cfgPreviewBox').textContent);
      $('btnCopyPracticeCfg').textContent = '已复制';
      setTimeout(() => { $('btnCopyPracticeCfg').textContent = '复制脚本'; }, 1200);
    });

    // FFmpeg Batch Recorder Modal (with Player + Time Range + Per-Clip Selection)
    let recPollTimer = null;
    let recCurrentClips = [];

    const populateRecPlayerSelect = () => {
      const r = getActiveRound();
      const sel = $('recPlayerSelect');
      if (!r || !sel) return;
      sel.innerHTML = '<option value="ALL">全部选手</option>';
      for (const p of r.players || []) {
        const opt = document.createElement('option');
        opt.value = p.steamid;
        opt.textContent = `[${p.team}] ${p.name}`;
        sel.appendChild(opt);
      }
      const maxDur = Math.max(15, Math.ceil(r.duration_sec || 60));
      $('recStartSec').value = 0;
      $('recEndSec').value = maxDur;
    };

    const buildRecClipCandidates = () => {
      const demo = getActiveDemo();
      const r = getActiveRound();
      if (!demo || !r) return [];
      const scope = $('recScopeSelect').value;
      const playerSid = $('recPlayerSelect').value;
      const startSec = Math.max(0, Number($('recStartSec').value || 0));
      const endSec = Math.max(startSec + 1, Number($('recEndSec').value || 60));

      if (scope === 'utils' || scope === 'match_utils') {
        const useDedup = $('chkRecDedup') && $('chkRecDedup').checked;
        let rawList = [];
        if (scope === 'match_utils') {
          for (const rd of demo.rounds || []) {
            for (const lu of rd.lineups || []) {
              if (playerSid !== 'ALL' && lu.steamid !== playerSid) continue;
              if (lu.sec < startSec || lu.sec > endSec) continue;
              rawList.push({ ...lu, _round: rd.round, _roundStartTick: rd.start_tick });
            }
          }
        } else {
          for (const lu of r.lineups || []) {
            if (playerSid !== 'ALL' && lu.steamid !== playerSid) continue;
            if (lu.sec < startSec || lu.sec > endSec) continue;
            rawList.push({ ...lu, _round: r.round, _roundStartTick: r.start_tick });
          }
        }
        const finalList = useDedup ? deduplicateLineups(rawList) : rawList;
        return finalList.map((lu, i) => {
          const dupTag = lu._dupCount && lu._dupCount > 1
            ? ` · 重复×${lu._dupCount} (R${lu._dupRounds.slice(0, 4).join('/R')})`
            : '';
          const rNum = lu._round || r.round;
          return {
            checked: true,
            round_num: rNum,
            start_tick: Math.max(lu._roundStartTick || r.start_tick, lu.tick - Math.round(TICK_RATE * 2.5)),
            duration_sec: 5.0,
            player_name: lu.thrower,
            player_steamid: lu.steamid || '',
            lineup: lu,
            slug: `R${rNum}_${lu.team}_${lu.kind}_${i + 1}`,
            timeText: `R${rNum} ${lu.sec}s`,
            label: `${lu.thrower} · ${lu.kind_cn} [${lu.style}]${dupTag}`,
            banner: `#${i + 1} ${lu.thrower} | ${lu.kind_cn} (${lu.style}) | R${rNum} ${lu.sec}s`,
          };
        });
      }

      if (scope === 'kills') {
        return (r.kills || [])
          .filter((k) => {
            if (playerSid !== 'ALL' && k.attacker_steamid !== playerSid && k.victim_steamid !== playerSid) return false;
            return k.sec >= startSec && k.sec <= endSec;
          })
          .map((k, i) => {
            const isVic = playerSid !== 'ALL' && k.victim_steamid === playerSid;
            return {
              checked: true,
              start_tick: Math.max(r.start_tick, k.tick - Math.round(TICK_RATE * 3.0)),
              duration_sec: 4.5,
              player_name: isVic ? k.victim : k.attacker,
              player_steamid: isVic ? (k.victim_steamid || '') : (k.attacker_steamid || ''),
              slug: `kill_${i + 1}`,
              timeText: `${k.sec}s`,
              label: `${k.attacker} → ${k.victim} (${k.weapon}${k.headshot ? ' 爆头' : ''})`,
              banner: `#${i + 1} ${k.attacker} [${k.weapon}] ${k.victim} | R${r.round} ${k.sec}s`,
            };
          });
      }

      // custom_pov: record continuous POV of chosen player from startSec to endSec
      const targetPlayer = playerSid !== 'ALL'
        ? (r.players || []).find((p) => p.steamid === playerSid)
        : (r.players || [])[0];
      if (!targetPlayer) return [];
      const dur = Math.min(45, Math.max(2, endSec - startSec));
      return [{
        checked: true,
        start_tick: Math.max(r.start_tick, r.freeze_end_tick + Math.round(startSec * TICK_RATE)),
        duration_sec: dur,
        player_name: targetPlayer.name,
        player_steamid: targetPlayer.steamid || '',
        slug: `pov_${targetPlayer.team}_${Math.round(startSec)}s_${Math.round(endSec)}s`,
        timeText: `${startSec}s ~ ${endSec}s`,
        label: `[完整视角] ${targetPlayer.name} (${targetPlayer.team}) · 时长 ${dur.toFixed(1)}s`,
        banner: `POV ${targetPlayer.name} (${targetPlayer.team}) | R${r.round} ${startSec}s-${endSec}s`,
      }];
    };

    const renderRecClipList = () => {
      recCurrentClips = buildRecClipCandidates();
      const box = $('recClipList');
      const updateCount = () => {
        $('recClipCount').textContent = recCurrentClips.filter((c) => c.checked).length;
      };
      updateCount();
      if (!recCurrentClips.length) {
        box.innerHTML = '<div class="empty-tip">当前角色与时间段内没有符合条件的片段（可切换为「自定义时间段」直接录完整视角）</div>';
        return;
      }
      box.innerHTML = '';
      recCurrentClips.forEach((c, idx) => {
        const row = document.createElement('label');
        row.className = 'rec-clip-row';
        row.innerHTML = `
          <div class="rec-clip-left">
            <input type="checkbox" ${c.checked ? 'checked' : ''} />
            <strong>#${idx + 1}</strong>
            <span>${c.label}</span>
          </div>
          <span class="hint" style="font-family:var(--mono);flex-shrink:0;">${c.timeText}</span>
        `;
        row.querySelector('input').addEventListener('change', (e) => {
          c.checked = e.target.checked;
          updateCount();
        });
        box.appendChild(row);
      });
    };

    const syncHlaeUi = async () => {
      const mode = $('recModeSelect').value;
      const is3p = mode === 'hlae_3p' || mode === 'dual_1p_3p' || mode === 'preview_3p';
      $('recHlaeRow').classList.toggle('hidden', !is3p);
      $('recHlaeStatus').classList.toggle('hidden', !is3p);
      if (!is3p) return;
      try {
        const res = await fetch('/api/hlae/config');
        const info = await res.json();
        if (info.custom_path && !$('inputHlaePath').value) {
          $('inputHlaePath').value = info.custom_path;
        }
        if (info.found && info.hook_dll) {
          $('recHlaeStatus').textContent = `已就绪 HLAE: ${info.hlae_exe}（将启用 mirv_campath 电影轨道）`;
        } else {
          $('recHlaeStatus').textContent = '未检测到 HLAE.exe：将自动使用 CS2 原生避墙平滑追踪（仍会导出 HLAE XML/CFG）';
        }
      } catch (e) {}
    };

    $('recModeSelect').addEventListener('change', syncHlaeUi);
    $('btnSaveHlaePath').addEventListener('click', async () => {
      const p = $('inputHlaePath').value.trim();
      const res = await fetch('/api/hlae/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: p }),
      });
      const info = await res.json();
      if (info.found && info.hook_dll) {
        $('recHlaeStatus').textContent = `已保存并检测到 HLAE: ${info.hlae_exe}`;
      } else {
        $('recHlaeStatus').textContent = '路径已保存，但未找到 HLAE.exe 与 AfxHookSource2.dll（将自动回退原生追踪）';
      }
    });

    window.__openRecordForLineup = (lu) => {
      populateRecPlayerSelect();
      if (lu.steamid) $('recPlayerSelect').value = lu.steamid;
      $('recStartSec').value = Math.max(0, Math.floor((lu.sec || 0) - 2));
      $('recEndSec').value = Math.ceil((lu.sec || 0) + 2);
      renderRecClipList();
      syncHlaeUi();
      pollRecordStatus();
    };

    let lastRecordOutputPath = '';
    const pollRecordStatus = async () => {
      try {
        const res = await fetch('/api/tactics/record-status');
        const st = await res.json();
        $('recStateText').textContent = st.running
          ? `录制中 (${st.current}/${st.total})`
          : (st.error ? '录制失败' : (st.done ? '录制完成' : (st.ffmpeg_path ? 'FFmpeg 就绪' : '未找到 FFmpeg')));
        $('recProgressText').textContent = st.current_label || (st.ffmpeg_path ? '已就绪，点击开始即可自动出片' : '请安装 FFmpeg');
        $('btnStopBatchRecord').classList.toggle('hidden', !st.running);
        const hasReview = Array.isArray(st.review_ids) && st.review_ids.length > 0;
        $('btnGoReviewFromRec').classList.toggle('hidden', !hasReview || st.running);
        if (st.error) {
          $('recResultMsg').textContent = st.error;
          $('recResultMsg').classList.add('err');
          $('btnOpenRecordDir').classList.add('hidden');
        } else if (st.merged_video) {
          lastRecordOutputPath = st.merged_video;
          $('recResultMsg').classList.remove('err');
          $('recResultMsg').textContent = `已生成: ${st.merged_video}`;
          $('btnOpenRecordDir').classList.remove('hidden');
        }
        if (!st.running && recPollTimer) {
          clearInterval(recPollTimer);
          recPollTimer = null;
          if (hasReview && typeof window.__refreshReviewBadge === 'function') {
            window.__refreshReviewBadge();
          }
        }
      } catch (e) {}
    };

    $('btnOpenRecordDir').addEventListener('click', async () => {
      if (!lastRecordOutputPath) return;
      await fetch('/api/tactics/open-dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: lastRecordOutputPath }),
      });
    });

    $('btnGoReviewFromRec').addEventListener('click', () => {
      $('recordModal').classList.add('hidden');
      $('btnOpenReviewModal').click();
    });

    $('btnOpenRecordModal').addEventListener('click', () => {
      $('recordModal').classList.remove('hidden');
      populateRecPlayerSelect();
      renderRecClipList();
      syncHlaeUi();
      pollRecordStatus();
    });
    $('btnCloseRecordModal').addEventListener('click', () => $('recordModal').classList.add('hidden'));
    ['recScopeSelect', 'recPlayerSelect', 'recStartSec', 'recEndSec', 'chkRecDedup'].forEach((id) => {
      $(id).addEventListener('change', renderRecClipList);
      $(id).addEventListener('input', renderRecClipList);
    });

    $('btnStartBatchRecord').addEventListener('click', async () => {
      const demo = getActiveDemo();
      const r = getActiveRound();
      if (!demo || !r) return;
      const timescale = Number($('recSpeedSelect').value || 1);
      const clips = recCurrentClips.filter((c) => c.checked);
      if (!clips.length) {
        $('recResultMsg').textContent = '请至少勾选一条待录制片段';
        $('recResultMsg').classList.add('err');
        return;
      }
      const recordMode = $('recModeSelect').value;
      const startTips = {
        radar2d: '正在极速渲染 2D 战术视频...',
        preview_3p: '正在计算避墙机位并渲染 3P 校验预览...',
        cs2: '正在启动自动录制（如未开 CS2 将自动拉起）...',
        hlae_3p: '正在计算避墙机位并启动第三人称录制...',
        dual_1p_3p: '正在启动 1P+3P 双视角录制...',
      };
      $('recResultMsg').textContent = startTips[recordMode] || '正在启动录制...';
      $('recResultMsg').classList.remove('err');
      $('btnOpenRecordDir').classList.add('hidden');
      $('btnGoReviewFromRec').classList.add('hidden');
      const res = await fetch('/api/tactics/record-start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          map_name: demo.map_name,
          round_num: r.round,
          demo_id: demo.id,
          demo_filepath: demo.filepath,
          record_mode: recordMode,
          clips,
          timescale,
        }),
      });
      const data = await res.json();
      if (!data.ok) {
        $('recResultMsg').textContent = data.error || '启动失败';
        $('recResultMsg').classList.add('err');
        return;
      }
      if (recPollTimer) clearInterval(recPollTimer);
      recPollTimer = setInterval(pollRecordStatus, 1200);
      pollRecordStatus();
    });

    $('btnStopBatchRecord').addEventListener('click', async () => {
      await fetch('/api/tactics/record-stop', { method: 'POST' });
      pollRecordStatus();
    });

    // =========================================================================
    // Human Review Queue Modal (3P Video + Live 2D Wall-Occlusion Ray Canvas)
    // =========================================================================
    let reviewFilter = 'pending';
    let reviewItems = [];
    let selectedReviewId = '';
    const mapImgCache = {};

    const getCachedMapImg = (mapName, onLoadCb) => {
      if (mapImgCache[mapName]) return mapImgCache[mapName];
      const img = new Image();
      img.onload = () => onLoadCb && onLoadCb();
      img.src = `/maps/${mapName}.png`;
      mapImgCache[mapName] = img;
      return img;
    };

    const refreshReviewBadge = async () => {
      try {
        const res = await fetch('/api/review/list?status=all');
        const data = await res.json();
        const badge = $('reviewPendingBadge');
        const cnt = data.pending_count || 0;
        badge.textContent = cnt;
        badge.classList.toggle('hidden', cnt <= 0);
        if ($('morePendingDot')) $('morePendingDot').classList.toggle('hidden', cnt <= 0);
      } catch (e) {}
    };
    window.__refreshReviewBadge = refreshReviewBadge;

    const drawCameraOcclusionDiagram = (item, cand) => {
      const cvs = $('reviewCamCanvas');
      if (!cvs || !item) return;
      const ctx = cvs.getContext('2d');
      const size = 230;
      const dpr = window.devicePixelRatio || 1;
      if (cvs.width !== size * dpr) {
        cvs.width = size * dpr;
        cvs.height = size * dpr;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#0b1220';
      ctx.fillRect(0, 0, size, size);

      const mapName = item.map_name || 'de_mirage';
      const cfg = radar && radar.mapData ? radar.mapData[mapName] : null;
      const plan = item.camera_plan || null;
      if (!cfg || !plan) return;

      const worldToMapPx = (wx, wy) => [
        (wx - cfg.pos_x) / cfg.scale,
        (cfg.pos_y - wy) / cfg.scale,
      ];

      // Compute zoomed viewport centered on thrower + landing + candidate camera
      const keyWorldPts = [plan.thrower_pos, plan.mid_pos, plan.end_pos];
      if (cand && cand.cam_pos) keyWorldPts.push(cand.cam_pos);
      const mapPts = keyWorldPts.map((p) => worldToMapPx(p[0], p[1]));
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      for (const [mx, my] of mapPts) {
        if (mx < minX) minX = mx;
        if (mx > maxX) maxX = mx;
        if (my < minY) minY = my;
        if (my > maxY) maxY = my;
      }
      const span = Math.max(190, Math.max(maxX - minX, maxY - minY) * 1.55);
      const cxM = (minX + maxX) / 2;
      const cyM = (minY + maxY) / 2;
      const vx0 = Math.max(0, Math.min(1024 - span, cxM - span / 2));
      const vy0 = Math.max(0, Math.min(1024 - span, cyM - span / 2));
      const toCvs = (wx, wy) => {
        const [mx, my] = worldToMapPx(wx, wy);
        return [((mx - vx0) / span) * size, ((my - vy0) / span) * size];
      };

      const img = getCachedMapImg(mapName, () => drawCameraOcclusionDiagram(item, cand));
      if (img && img.complete && img.naturalWidth > 0) {
        ctx.drawImage(img, vx0, vy0, span, span, 0, 0, size, size);
      }

      // Draw trajectory
      const lu = item.lineup || {};
      const traj = lu.trajectory || [];
      ctx.save();
      if (traj.length >= 2) {
        ctx.beginPath();
        traj.forEach((pt, i) => {
          const [sx, sy] = toCvs(pt[1], pt[2]);
          if (i === 0) ctx.moveTo(sx, sy);
          else ctx.lineTo(sx, sy);
        });
        ctx.strokeStyle = 'rgba(250, 204, 21, 0.9)';
        ctx.lineWidth = 2.2;
        ctx.stroke();
      } else {
        const [tx, ty] = toCvs(plan.thrower_pos[0], plan.thrower_pos[1]);
        const [ex, ey] = toCvs(plan.end_pos[0], plan.end_pos[1]);
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(ex, ey);
        ctx.strokeStyle = 'rgba(250, 204, 21, 0.85)';
        ctx.lineWidth = 2;
        ctx.stroke();
      }

      const [tx, ty] = toCvs(plan.thrower_pos[0], plan.thrower_pos[1]);
      const [mx, my] = toCvs(plan.mid_pos[0], plan.mid_pos[1]);
      const [ex, ey] = toCvs(plan.end_pos[0], plan.end_pos[1]);

      // Landing marker
      ctx.beginPath();
      ctx.arc(ex, ey, 9, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(226, 232, 240, 0.35)';
      ctx.strokeStyle = '#f8fafc';
      ctx.lineWidth = 1.5;
      ctx.fill();
      ctx.stroke();

      // Candidate camera & LOS occlusion rays
      if (cand && cand.cam_pos) {
        const [kx, ky] = toCvs(cand.cam_pos[0], cand.cam_pos[1]);
        const rays = cand.rays || {};
        const targets = [
          { key: 'thrower', pt: [tx, ty] },
          { key: 'mid', pt: [mx, my] },
          { key: 'end', pt: [ex, ey] },
        ];
        for (const t of targets) {
          const rinfo = rays[t.key] || { clear: true };
          ctx.beginPath();
          ctx.moveTo(kx, ky);
          ctx.lineTo(t.pt[0], t.pt[1]);
          ctx.strokeStyle = rinfo.clear ? 'rgba(74, 222, 128, 0.85)' : 'rgba(248, 113, 113, 0.92)';
          ctx.lineWidth = t.key === 'thrower' ? 2.2 : 1.4;
          ctx.setLineDash(rinfo.clear ? [] : [4, 3]);
          ctx.stroke();
          ctx.setLineDash([]);
          if (!rinfo.clear && rinfo.hit_world) {
            const [hx, hy] = toCvs(rinfo.hit_world[0], rinfo.hit_world[1]);
            ctx.strokeStyle = '#fb7185';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(hx - 4, hy - 4); ctx.lineTo(hx + 4, hy + 4);
            ctx.moveTo(hx + 4, hy - 4); ctx.lineTo(hx - 4, hy + 4);
            ctx.stroke();
          }
        }

        // Camera diamond
        ctx.fillStyle = cand.occluded ? '#f43f5e' : '#10b981';
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(kx, ky - 7); ctx.lineTo(kx + 7, ky);
        ctx.lineTo(kx, ky + 7); ctx.lineTo(kx - 7, ky);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }

      // Thrower dot
      ctx.beginPath();
      ctx.arc(tx, ty, 5.5, 0, Math.PI * 2);
      ctx.fillStyle = '#3b82f6';
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = 1.6;
      ctx.fill();
      ctx.stroke();

      // Compact legend
      ctx.fillStyle = 'rgba(15, 23, 42, 0.82)';
      ctx.fillRect(0, size - 22, size, 22);
      ctx.font = '10px sans-serif';
      ctx.fillStyle = '#e2e8f0';
      ctx.fillText('蓝点:投掷  菱形:机位  绿:无遮挡  红:穿墙', 10, size - 7);
      ctx.restore();
    };

    const updateSelectedCamTelemetry = (item, cand) => {
      if (!cand) return;
      drawCameraOcclusionDiagram(item, cand);
      const badge = $('reviewOccBadge');
      if (cand.occluded) {
        badge.textContent = `穿墙风险 · ${cand.score}分`;
        badge.className = 'occ-pill bad';
      } else if (cand.score < 80) {
        badge.textContent = `建议复核 · ${cand.score}分`;
        badge.className = 'occ-pill warn';
      } else {
        badge.textContent = `无遮挡 · ${cand.score}分`;
        badge.className = 'occ-pill ok';
      }
      $('reviewCamMetrics').innerHTML = `
        <div class="cam-metric-cell"><span>避墙评分</span><strong>${cand.score}</strong></div>
        <div class="cam-metric-cell"><span>离墙净空</span><strong>${cand.clearance_u}u</strong></div>
        <div class="cam-metric-cell"><span>投掷视线</span><strong>${cand.rays?.thrower?.clear ? '清晰' : '受阻'}</strong></div>
      `;
      $('reviewCamReason').textContent = (cand.reasons && cand.reasons.length)
        ? `检测备注: ${cand.reasons.join('；')}`
        : `机位安全，${item.hlae_used ? 'HLAE mirv_campath 已启用' : '已生成 HLAE XML + 原生平滑追踪'}`;
    };

    const renderReviewDetail = (item) => {
      if (!item) {
        $('reviewEmptyState').classList.remove('hidden');
        $('reviewDetailContent').classList.add('hidden');
        return;
      }
      $('reviewEmptyState').classList.add('hidden');
      $('reviewDetailContent').classList.remove('hidden');
      $('reviewActionMsg').textContent = '';

      const vid = $('reviewVideo');
      vid.src = `/api/review/video/${encodeURIComponent(item.id)}?t=${Date.now()}`;
      vid.load();

      const lu = item.lineup || {};
      const defaultName = item.review_note || `${(item.map_name || '').replace('de_', '').toUpperCase()} ${lu.kind_cn || '道具'} (${lu.style || '站投'})`;
      $('reviewApproveName').value = defaultName;

      const cands = (item.camera_plan && item.camera_plan.candidates) ? item.camera_plan.candidates : [];
      const sel = $('reviewCamSelect');
      sel.innerHTML = '';
      cands.forEach((c) => {
        const opt = document.createElement('option');
        opt.value = c.id;
        const tag = c.occluded ? '[穿墙]' : (c.score >= 85 ? '[优]' : '[可用]');
        opt.textContent = `#${c.rank} ${c.label} · ${c.score}分 · 净空${c.clearance_u}u ${tag}`;
        sel.appendChild(opt);
      });
      if (item.selected_cam_id && cands.some((c) => c.id === item.selected_cam_id)) {
        sel.value = item.selected_cam_id;
      }
      const curCand = cands.find((c) => c.id === sel.value) || cands[0];
      updateSelectedCamTelemetry(item, curCand);
    };

    const refreshReviewQueue = async () => {
      try {
        const res = await fetch(`/api/review/list?status=${encodeURIComponent(reviewFilter)}`);
        const data = await res.json();
        reviewItems = data.items || [];
        const badge = $('reviewPendingBadge');
        badge.textContent = data.pending_count || 0;
        badge.classList.toggle('hidden', (data.pending_count || 0) <= 0);

        const box = $('reviewList');
        if (!reviewItems.length) {
          box.innerHTML = '<div class="empty-tip">当前筛选下没有审核片段</div>';
          selectedReviewId = '';
          renderReviewDetail(null);
          return;
        }
        if (!selectedReviewId || !reviewItems.some((x) => x.id === selectedReviewId)) {
          selectedReviewId = reviewItems[0].id;
        }
        box.innerHTML = '';
        for (const it of reviewItems) {
          const div = document.createElement('div');
          div.className = 'review-item' + (it.id === selectedReviewId ? ' active' : '');
          const pillCls = it.status === 'approved' ? 'ok' : (it.occluded ? 'bad' : (it.needs_human_review ? 'warn' : 'ok'));
          const pillTxt = it.status === 'approved' ? '已入库' : (it.occluded ? '疑似挡墙' : `${Math.round(it.cam_score || 0)}分`);
          div.innerHTML = `
            <div class="util-top">
              <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${it.label || '未命名片段'}</strong>
              <span class="occ-pill ${pillCls}">${pillTxt}</span>
            </div>
            <div class="util-bottom">
              <span class="kill-meta">${it.map_name} · R${it.round_num} · ${it.selected_cam_label || '-'}</span>
            </div>
          `;
          div.addEventListener('click', () => {
            selectedReviewId = it.id;
            box.querySelectorAll('.review-item').forEach((el) => el.classList.remove('active'));
            div.classList.add('active');
            renderReviewDetail(it);
          });
          box.appendChild(div);
        }
        renderReviewDetail(reviewItems.find((x) => x.id === selectedReviewId));
      } catch (e) {}
    };

    $('btnOpenReviewModal').addEventListener('click', () => {
      $('reviewModal').classList.remove('hidden');
      refreshReviewQueue();
    });
    $('btnCloseReviewModal').addEventListener('click', () => {
      $('reviewModal').classList.add('hidden');
      const vid = $('reviewVideo');
      if (vid) vid.pause();
    });

    document.querySelectorAll('#reviewFilterGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        reviewFilter = btn.dataset.filter;
        document.querySelectorAll('#reviewFilterGroup .seg-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.filter === reviewFilter)
        );
        refreshReviewQueue();
      });
    });

    $('reviewCamSelect').addEventListener('change', () => {
      const item = reviewItems.find((x) => x.id === selectedReviewId);
      if (!item || !item.camera_plan) return;
      const cand = (item.camera_plan.candidates || []).find((c) => c.id === $('reviewCamSelect').value);
      if (cand) updateSelectedCamTelemetry(item, cand);
    });

    $('btnApproveReview').addEventListener('click', async () => {
      if (!selectedReviewId) return;
      const name = $('reviewApproveName').value.trim();
      const res = await fetch('/api/review/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: selectedReviewId, name }),
      });
      const data = await res.json();
      if (data.ok) {
        $('reviewActionMsg').textContent = `已通过审核并加入练习控制台道具库：${data.utility?.name || name}`;
        $('reviewActionMsg').classList.remove('err');
        refreshReviewQueue();
      } else {
        $('reviewActionMsg').textContent = data.error || '操作失败';
        $('reviewActionMsg').classList.add('err');
      }
    });

    $('btnDeleteReview').addEventListener('click', async () => {
      if (!selectedReviewId) return;
      await fetch('/api/review/reject', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: selectedReviewId, remove: true }),
      });
      selectedReviewId = '';
      refreshReviewQueue();
    });

    $('btnOpenReviewFile').addEventListener('click', async () => {
      const item = reviewItems.find((x) => x.id === selectedReviewId);
      if (!item || !item.video_path) return;
      await fetch('/api/tactics/open-dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: item.video_path }),
      });
    });

    $('btnRerecordCam').addEventListener('click', async () => {
      if (!selectedReviewId) return;
      const camId = $('reviewCamSelect').value;
      $('reviewActionMsg').textContent = '正在切换机位重新录制...';
      $('reviewActionMsg').classList.remove('err');
      const res = await fetch('/api/review/rerecord', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: selectedReviewId, camera_id: camId }),
      });
      const data = await res.json();
      if (!data.ok) {
        $('reviewActionMsg').textContent = data.error || '重录启动失败';
        $('reviewActionMsg').classList.add('err');
        return;
      }
      const waitTimer = setInterval(async () => {
        const sr = await fetch('/api/tactics/record-status');
        const st = await sr.json();
        $('reviewActionMsg').textContent = st.current_label || '重录中...';
        if (!st.running) {
          clearInterval(waitTimer);
          if (st.error) {
            $('reviewActionMsg').textContent = st.error;
            $('reviewActionMsg').classList.add('err');
          } else {
            $('reviewActionMsg').textContent = '新机位录制完成，已自动刷新预览。';
            refreshReviewQueue();
          }
        }
      }, 1000);
    });

    // =========================================================================
    // Interactive Utility Practice Console (Dojo)
    // =========================================================================
    let dojoLibrary = [];
    let dojoCheckedIds = new Set();
    let dojoFocusedId = '';
    let dojoPollTimer = null;
    let lastShownDojoUtilId = '';

    const drawDojoMiniPreview = (util) => {
      const cvs = $('dojoMiniCanvas');
      if (!cvs || !util) return;
      const ctx = cvs.getContext('2d');
      const W = 300, H = 220;
      const dpr = window.devicePixelRatio || 1;
      if (cvs.width !== W * dpr) {
        cvs.width = W * dpr;
        cvs.height = H * dpr;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = '#0b1220';
      ctx.fillRect(0, 0, W, H);

      const mapName = util.map_name || 'de_mirage';
      const cfg = radar && radar.mapData ? radar.mapData[mapName] : null;
      if (!cfg) return;

      const w2m = (wx, wy) => [(wx - cfg.pos_x) / cfg.scale, (cfg.pos_y - wy) / cfg.scale];
      const [sxM, syM] = w2m(util.x || 0, util.y || 0);
      const hasDet = util.det_x !== null && util.det_x !== undefined;
      const [exM, eyM] = hasDet ? w2m(util.det_x, util.det_y) : [sxM + 80, syM];

      const span = Math.max(220, Math.hypot(exM - sxM, eyM - syM) * 1.65);
      const cxM = (sxM + exM) / 2;
      const cyM = (syM + eyM) / 2;
      const vx0 = Math.max(0, Math.min(1024 - span, cxM - span / 2));
      const vy0 = Math.max(0, Math.min(1024 - span, cyM - span / 2));
      const toC = (wx, wy) => {
        const [mx, my] = w2m(wx, wy);
        return [((mx - vx0) / span) * W, ((my - vy0) / span) * H];
      };

      const img = getCachedMapImg(mapName, () => drawDojoMiniPreview(util));
      if (img && img.complete && img.naturalWidth > 0) {
        ctx.drawImage(img, vx0, vy0, span, span, 0, 0, W, H);
      }

      const [tx, ty] = toC(util.x || 0, util.y || 0);
      if (Array.isArray(util.trajectory) && util.trajectory.length >= 2) {
        ctx.beginPath();
        util.trajectory.forEach((pt, i) => {
          const [px, py] = toC(pt[1], pt[2]);
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.strokeStyle = 'rgba(250, 204, 21, 0.92)';
        ctx.lineWidth = 2.4;
        ctx.stroke();
      } else if (hasDet) {
        const [ex, ey] = toC(util.det_x, util.det_y);
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(ex, ey);
        ctx.strokeStyle = 'rgba(250, 204, 21, 0.88)';
        ctx.lineWidth = 2.2;
        ctx.stroke();
      }

      if (hasDet) {
        const [ex, ey] = toC(util.det_x, util.det_y);
        ctx.beginPath();
        ctx.arc(ex, ey, 11, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(226, 232, 240, 0.42)';
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.6;
        ctx.fill();
        ctx.stroke();
      }

      // Thrower spot + aim direction
      const rad = -((util.yaw || 0) * Math.PI) / 180;
      ctx.beginPath();
      ctx.moveTo(tx, ty);
      ctx.lineTo(tx + Math.cos(rad) * 26, ty + Math.sin(rad) * 26);
      ctx.strokeStyle = '#38bdf8';
      ctx.lineWidth = 2.2;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(tx, ty, 6, 0, Math.PI * 2);
      ctx.fillStyle = '#2563eb';
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = 1.8;
      ctx.fill();
      ctx.stroke();
    };

    const showDojoUtilityShowcase = (util) => {
      if (!util) {
        $('dojoCurTitle').textContent = '请从左侧勾选道具';
        $('dojoCurMeta').textContent = '-';
        $('dojoDemoVideo').classList.add('hidden');
        $('dojoMiniCanvas').classList.remove('hidden');
        return;
      }
      $('dojoCurTitle').textContent = util.name;
      $('dojoCurMeta').textContent = `${util.map_name} · ${util.kind_cn} (${util.style}) · Pitch ${util.pitch}° / Yaw ${util.yaw}°`;
      const vid = $('dojoDemoVideo');
      const cvs = $('dojoMiniCanvas');
      if (util.video_path) {
        cvs.classList.add('hidden');
        vid.classList.remove('hidden');
        if (lastShownDojoUtilId !== util.id) {
          vid.src = `/api/dojo/video/${encodeURIComponent(util.id)}?t=${Date.now()}`;
          vid.load();
          lastShownDojoUtilId = util.id;
        }
      } else {
        vid.pause();
        vid.classList.add('hidden');
        cvs.classList.remove('hidden');
        lastShownDojoUtilId = util.id;
        drawDojoMiniPreview(util);
      }
    };

    const refreshDojoLibrary = async () => {
      try {
        const mapVal = $('dojoMapFilter').value || 'ALL';
        const groupVal = $('dojoGroupFilter') ? ($('dojoGroupFilter').value || 'ALL') : 'ALL';
        const res = await fetch(`/api/dojo/library?map=${encodeURIComponent(mapVal)}&group=${encodeURIComponent(groupVal)}`);
        const data = await res.json();
        dojoLibrary = data.items || [];
        $('dojoLibCount').textContent = `${data.total || 0} 颗`;

        // Sync map dropdown options
        const sel = $('dojoMapFilter');
        const prevMap = sel.value;
        sel.innerHTML = '<option value="ALL">全部地图</option>';
        for (const m of data.maps || []) {
          const opt = document.createElement('option');
          opt.value = m;
          opt.textContent = m;
          sel.appendChild(opt);
        }
        if ([...sel.options].some((o) => o.value === prevMap)) sel.value = prevMap;

        // Sync tactic pack dropdown options
        const gsel = $('dojoGroupFilter');
        if (gsel) {
          const prevG = gsel.value;
          gsel.innerHTML = '<option value="ALL">全部战术包</option>';
          for (const g of data.groups || []) {
            const opt = document.createElement('option');
            opt.value = g;
            opt.textContent = g;
            gsel.appendChild(opt);
          }
          if ([...gsel.options].some((o) => o.value === prevG)) gsel.value = prevG;
        }

        const box = $('dojoLibList');
        if (!dojoLibrary.length) {
          box.innerHTML = '<div class="empty-tip">道具库为空，可在「道具复盘」点收藏或通过审核队列入库</div>';
          showDojoUtilityShowcase(null);
          return;
        }

        if (!dojoFocusedId || !dojoLibrary.some((u) => u.id === dojoFocusedId)) {
          dojoFocusedId = dojoLibrary[0].id;
        }
        if (dojoCheckedIds.size === 0) {
          dojoCheckedIds.add(dojoLibrary[0].id);
        }

        box.innerHTML = '';
        for (const u of dojoLibrary) {
          const div = document.createElement('div');
          div.className = 'dojo-lib-item' + (u.id === dojoFocusedId ? ' active' : '');
          const stCls = u.status === 'mastered' ? 'ok' : (u.status === 'practicing' ? 'warn' : '');
          const stTxt = u.status === 'mastered'
            ? '已掌握'
            : (u.status === 'practicing' ? `考核 ${u.mastery_reps_done}/${u.target_mastery_reps}` : '未练');
          div.innerHTML = `
            <div class="util-top">
              <label style="display:flex;align-items:center;gap:6px;min-width:0;cursor:pointer;flex:1;">
                <input type="checkbox" class="dojo-chk" ${dojoCheckedIds.has(u.id) ? 'checked' : ''} />
                <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${u.name}</strong>
              </label>
              <span class="occ-pill ${stCls}">${stTxt}</span>
            </div>
            <div class="util-bottom">
              <span class="kill-meta">${u.map_name} · ${u.kind_cn} · ${u.style}${u.video_path ? ' · 含视频' : ''}</span>
              <div class="util-btn-group">
                <button class="btn btn-xs btn-glass btn-dojo-rename" title="重命名">改名</button>
                <button class="btn btn-xs btn-glass btn-dojo-del" title="删除">删</button>
              </div>
            </div>
          `;
          div.querySelector('.dojo-chk').addEventListener('change', (e) => {
            e.stopPropagation();
            if (e.target.checked) dojoCheckedIds.add(u.id);
            else dojoCheckedIds.delete(u.id);
          });
          div.addEventListener('click', (e) => {
            if (e.target.closest('button') || e.target.closest('input')) return;
            dojoFocusedId = u.id;
            box.querySelectorAll('.dojo-lib-item').forEach((el) => el.classList.remove('active'));
            div.classList.add('active');
            showDojoUtilityShowcase(u);
          });
          div.querySelector('.btn-dojo-rename').addEventListener('click', async () => {
            const next = prompt('修改道具名称：', u.name);
            if (!next || !next.trim()) return;
            await fetch('/api/dojo/library/rename', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ id: u.id, name: next.trim() }),
            });
            refreshDojoLibrary();
          });
          div.querySelector('.btn-dojo-del').addEventListener('click', async () => {
            dojoCheckedIds.delete(u.id);
            await fetch('/api/dojo/library/delete', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ id: u.id }),
            });
            refreshDojoLibrary();
          });
          box.appendChild(div);
        }

        const activeUtil = dojoLibrary.find((u) => u.id === dojoFocusedId) || dojoLibrary[0];
        showDojoUtilityShowcase(activeUtil);
      } catch (e) {}
    };

    const renderDojoSession = (s) => {
      if (!s) return;
      $('btnDojoStop').classList.toggle('hidden', !s.active);
      $('dojoSessionMsg').textContent = s.message || '就绪';
      $('dojoErrorMsg').textContent = s.error || '';
      $('dojoErrorMsg').classList.toggle('err', Boolean(s.error));

      const badge = $('dojoStageBadge');
      if (!s.active) {
        badge.textContent = '未开始';
        badge.className = 'occ-pill';
        $('dojoProgressText').textContent = '0 / 0';
        $('dojoProgressFill').style.width = '0%';
      } else if (s.launching) {
        badge.textContent = '启动 CS2 中';
        badge.className = 'occ-pill warn';
      } else if (s.stage === 'completed') {
        badge.textContent = '全部达标';
        badge.className = 'occ-pill ok';
        $('dojoProgressFill').style.width = '100%';
      } else {
        const isGuided = s.stage === 'guided';
        const target = isGuided ? Math.max(1, s.guided_target) : Math.max(1, s.mastery_target);
        badge.textContent = isGuided ? `引导 ${s.stage_reps}/${target}` : `盲瞄考核 ${s.stage_reps}/${target}`;
        badge.className = isGuided ? 'occ-pill warn' : 'occ-pill ok';

        const totalU = Math.max(1, (s.queue || []).length);
        const stepPerU = s.guided_target + s.mastery_target;
        const doneInU = isGuided ? s.stage_reps : (s.guided_target + s.stage_reps);
        const pct = Math.min(100, Math.round(((s.current_index * stepPerU + doneInU) / Math.max(1, totalU * stepPerU)) * 100));
        $('dojoProgressText').textContent = `道具 ${s.current_index + 1}/${totalU} · ${pct}%`;
        $('dojoProgressFill').style.width = `${pct}%`;

        if (s.current_utility) {
          showDojoUtilityShowcase(s.current_utility);
        }
      }

      const tel = s.telemetry;
      if (tel) {
        $('telPosErr').textContent = `${tel.pos_error_u}u`;
        $('telPosErr').className = 'tel-val ' + (tel.pos_ok ? 'ok' : 'warn');
        $('telPitchErr').textContent = `${tel.pitch_error_deg}°`;
        $('telPitchErr').className = 'tel-val ' + (tel.pitch_error_deg <= 2.4 ? 'ok' : 'warn');
        $('telYawErr').textContent = `${tel.yaw_error_deg}°`;
        $('telYawErr').className = 'tel-val ' + (tel.yaw_error_deg <= 2.4 ? 'ok' : 'warn');
        $('telReadyState').textContent = tel.ready ? '精准到位' : (tel.pos_ok ? '微调准星' : '请归位');
        $('telReadyState').className = 'tel-val ' + (tel.ready ? 'ok' : 'warn');
      } else {
        $('telPosErr').textContent = '--';
        $('telPosErr').className = 'tel-val';
        $('telPitchErr').textContent = '--';
        $('telPitchErr').className = 'tel-val';
        $('telYawErr').textContent = '--';
        $('telYawErr').className = 'tel-val';
        $('telReadyState').textContent = s.cs2_ready ? '同步中' : '等待 CS2';
        $('telReadyState').className = 'tel-val';
      }
    };

    const pollDojoSession = async () => {
      try {
        const res = await fetch('/api/dojo/session');
        const s = await res.json();
        renderDojoSession(s);
      } catch (e) {}
    };

    $('btnOpenDojoModal').addEventListener('click', () => {
      $('dojoModal').classList.remove('hidden');
      refreshDojoLibrary();
      pollDojoSession();
      if (dojoPollTimer) clearInterval(dojoPollTimer);
      dojoPollTimer = setInterval(pollDojoSession, 900);
    });
    $('btnCloseDojoModal').addEventListener('click', () => {
      $('dojoModal').classList.add('hidden');
      const vid = $('dojoDemoVideo');
      if (vid) vid.pause();
      if (dojoPollTimer) {
        clearInterval(dojoPollTimer);
        dojoPollTimer = null;
      }
    });
    $('dojoMapFilter').addEventListener('change', refreshDojoLibrary);
    if ($('dojoGroupFilter')) $('dojoGroupFilter').addEventListener('change', refreshDojoLibrary);
    $('btnDojoSelectMap').addEventListener('click', () => {
      const targetMap = $('dojoMapFilter').value !== 'ALL'
        ? $('dojoMapFilter').value
        : (dojoLibrary[0]?.map_name || '');
      dojoCheckedIds.clear();
      for (const u of dojoLibrary) {
        if (!targetMap || u.map_name === targetMap) dojoCheckedIds.add(u.id);
      }
      refreshDojoLibrary();
    });

    $('btnDojoStartCs2').addEventListener('click', async () => {
      let ids = [...dojoCheckedIds].filter((id) => dojoLibrary.some((u) => u.id === id));
      if (!ids.length && dojoFocusedId) ids = [dojoFocusedId];
      if (!ids.length) {
        $('dojoErrorMsg').textContent = '请先在左侧收藏并勾选至少 1 颗道具';
        $('dojoErrorMsg').classList.add('err');
        return;
      }
      const res = await fetch('/api/dojo/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          utility_ids: ids,
          guided_target: Number($('dojoGuidedReps').value || 2),
          mastery_target: Number($('dojoMasteryReps').value || 3),
          auto_launch_cs2: true,
        }),
      });
      const data = await res.json();
      if (!data.ok) {
        $('dojoErrorMsg').textContent = data.error || '启动失败';
        $('dojoErrorMsg').classList.add('err');
      } else {
        renderDojoSession(data.session);
      }
    });

    $('btnDojoStop').addEventListener('click', async () => {
      const res = await fetch('/api/dojo/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'stop' }),
      });
      const data = await res.json();
      if (data.session) renderDojoSession(data.session);
      refreshDojoLibrary();
    });

    document.querySelectorAll('[data-dojo-act]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const act = btn.dataset.dojoAct;
        const res = await fetch('/api/dojo/action', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: act }),
        });
        const data = await res.json();
        if (data.ok && data.session) {
          renderDojoSession(data.session);
          if (act === 'mark_rep') refreshDojoLibrary();
        } else if (data.error) {
          $('dojoErrorMsg').textContent = data.error;
          $('dojoErrorMsg').classList.add('err');
        }
      });
    });

    // =========================================================================
    // One-Click Team Tactic Cloner (Default Clustering + 5-POV Pack + 6-Grid)
    // =========================================================================
    let cloneTeam = 'T';
    let cloneSelectedRound = 1;
    let cloneBlueprint = null;
    let clonePollTimer = null;
    let lastCloneOutputDir = '';

    const loadCloneBlueprint = async (roundNum) => {
      const demo = getActiveDemo();
      if (!demo) return;
      cloneSelectedRound = roundNum;
      const startSec = Math.max(0, Number($('cloneStartSec').value || 0));
      const endSec = Math.max(startSec + 4, Number($('cloneEndSec').value || 22));
      const res = await fetch('/api/tactics/team-blueprint', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          demo_id: demo.id,
          round_num: roundNum,
          team: cloneTeam,
          start_sec: startSec,
          end_sec: endSec,
        }),
      });
      const bp = await res.json();
      if (!bp.ok) {
        $('cloneRoleList').innerHTML = `<div class="empty-tip">${bp.error || '加载失败'}</div>`;
        return;
      }
      cloneBlueprint = bp;
      const sideCn = cloneTeam === 'T' ? '进攻方 (T)' : '防守方 (CT)';
      const pTag = bp.is_pistol ? '手枪局' : bp.econ_label;
      $('cloneTargetTitle').textContent = `${bp.map_name.toUpperCase()} R${bp.round_num} ${pTag} · ${sideCn}`;
      $('cloneTargetMeta').textContent = `共 ${bp.roles.length} 名选手 · 时间窗内投掷 ${bp.total_utilities} 颗道具 · 胜方: ${bp.winner || '-'}`;
      if ($('cloneTacticName')) {
        $('cloneTacticName').value = `R${bp.round_num}_${cloneTeam}_${pTag}`;
      }

      const box = $('cloneRoleList');
      box.innerHTML = '';
      for (const role of bp.roles) {
        role._checked = true;
        const row = document.createElement('label');
        row.className = 'clone-role-row';
        row.innerHTML = `
          <div class="clone-role-left">
            <input type="checkbox" checked />
            <span class="role-badge ${cloneTeam === 'T' ? 't' : ''}">${role.role_tag}</span>
            <div style="min-width:0;flex:1;">
              <div style="font-weight:700;font-size:12px;">${role.name}</div>
              <div class="kill-meta" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${role.summary}</div>
            </div>
          </div>
          <span class="occ-pill ${role.util_count > 0 ? 'ok' : ''}">${role.util_count} 道具</span>
        `;
        row.querySelector('input').addEventListener('change', (e) => {
          role._checked = e.target.checked;
        });
        box.appendChild(row);
      }
    };

    const refreshCloneClusters = async () => {
      const demo = getActiveDemo();
      const box = $('cloneClusterList');
      if (!demo) {
        box.innerHTML = '<div class="empty-tip">请先在左侧载入一个 Demo</div>';
        return;
      }
      const econ = $('cloneEconFilter').value || 'all';
      const res = await fetch('/api/tactics/cluster-defaults', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          demo_id: demo.id,
          team: cloneTeam,
          econ_filter: econ,
          window_sec: 16.0,
        }),
      });
      const data = await res.json();
      const clusters = data.clusters || [];
      const curRound = getActiveRound();
      box.innerHTML = '';

      // Quick card for currently active round (e.g., R1 Pistol Round)
      if (curRound) {
        const curCard = document.createElement('div');
        curCard.className = 'review-item' + (cloneSelectedRound === curRound.round ? ' active' : '');
        curCard.innerHTML = `
          <div class="util-top">
            <strong>当前回合 · R${curRound.round}${curRound.is_pistol ? ' 手枪局' : ''}</strong>
            <span class="occ-pill warn">快速复刻</span>
          </div>
          <div class="util-bottom">
            <span class="kill-meta">${demo.map_name} · ${cloneTeam} 5人开局分工</span>
          </div>
        `;
        curCard.addEventListener('click', () => {
          box.querySelectorAll('.review-item').forEach((el) => el.classList.remove('active'));
          curCard.classList.add('active');
          loadCloneBlueprint(curRound.round);
        });
        box.appendChild(curCard);
      }

      for (const cl of clusters) {
        const div = document.createElement('div');
        div.className = 'review-item' + (cloneSelectedRound === cl.rep_round && (!curRound || curRound.round !== cl.rep_round) ? ' active' : '');
        const rTxt = cl.rounds.slice(0, 6).map((n) => `R${n}`).join('/');
        div.innerHTML = `
          <div class="util-top">
            <strong>#${cl.rank} ${cl.shape}</strong>
            <span class="occ-pill ${cl.count >= 2 ? 'ok' : ''}">出现 ${cl.count} 次</span>
          </div>
          <div class="util-bottom">
            <span class="kill-meta">${rTxt} · 胜率 ${cl.win_rate}% · 均${cl.avg_utils}道具</span>
          </div>
        `;
        div.addEventListener('click', () => {
          box.querySelectorAll('.review-item').forEach((el) => el.classList.remove('active'));
          div.classList.add('active');
          loadCloneBlueprint(cl.rep_round);
        });
        box.appendChild(div);
      }

      const initR = curRound ? curRound.round : (clusters[0]?.rep_round || 1);
      loadCloneBlueprint(initR);
    };

    let cloneSavedPacks = [];
    let clonePlayRate = 1.0;
    let currentClonePack = null;
    let currentSelectedPovPath = '';

    const setCloneMainTab = (tabName) => {
      document.querySelectorAll('#cloneMainTabs .seg-btn').forEach((b) =>
        b.classList.toggle('active', b.dataset.ctab === tabName)
      );
      $('cloneTabLibrary').classList.toggle('hidden', tabName !== 'library');
      $('cloneTabRecord').classList.toggle('hidden', tabName !== 'record');
      if (tabName === 'record') {
        refreshCloneClusters();
      } else {
        refreshSavedClonePacks();
      }
    };

    document.querySelectorAll('#cloneMainTabs .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => setCloneMainTab(btn.dataset.ctab));
    });

    const loadCloneVideoPath = (filePath, preserveTime = true) => {
      if (!filePath) return;
      currentSelectedPovPath = filePath;
      const vid = $('clonePreviewVideo');
      const prevTime = preserveTime ? (vid.currentTime || 0) : 0;
      vid.src = `/api/tactics/preview-video?path=${encodeURIComponent(filePath)}&t=${Date.now()}`;
      vid.onloadedmetadata = () => {
        vid.playbackRate = clonePlayRate;
        if (preserveTime && prevTime > 0 && prevTime < vid.duration - 0.5) {
          vid.currentTime = prevTime;
        }
      };
      vid.load();
    };

    const renderClonePackStudy = (pack) => {
      currentClonePack = pack || null;
      if (!pack) {
        $('cloneLibEmpty').classList.remove('hidden');
        $('cloneLibDetail').classList.add('hidden');
        return;
      }
      $('cloneLibEmpty').classList.add('hidden');
      $('cloneLibDetail').classList.remove('hidden');
      lastCloneOutputDir = pack.dir || lastCloneOutputDir;

      $('cloneLibTitle').textContent = pack.tactic_name || pack.name;
      $('cloneLibSub').textContent = `${pack.demo_name || ''} · ${pack.pov_videos?.length || 0} 个独立第一视角${pack.six_grid_video ? ' · 含 6 宫格展示片' : ''}`;

      // First-class individual 1P POVs first; optional 6-grid showcase quietly at the end
      const tabs = [];
      for (const p of (pack.pov_videos || [])) {
        tabs.push({ label: p.label, path: p.path, isSix: false });
      }
      if (pack.six_grid_video) {
        tabs.push({ label: '6 宫格展示', path: pack.six_grid_video, isSix: true });
      }

      const tabBox = $('clonePovTabs');
      tabBox.innerHTML = '';
      tabs.forEach((t, idx) => {
        const b = document.createElement('button');
        b.className = 'btn btn-sm ' + (idx === 0 ? 'btn-primary' : (t.isSix ? 'btn-outline' : 'btn-glass'));
        b.textContent = t.label;
        b.addEventListener('click', () => {
          tabBox.querySelectorAll('button').forEach((x) => {
            x.classList.remove('btn-primary');
            x.classList.add('btn-glass');
          });
          b.classList.remove('btn-glass');
          b.classList.add('btn-primary');
          loadCloneVideoPath(t.path, true);
        });
        tabBox.appendChild(b);
      });
      if (tabs.length) {
        loadCloneVideoPath(tabs[0].path, false);
      }
    };

    const refreshSavedClonePacks = async (selectDir = '') => {
      try {
        const res = await fetch('/api/tactics/team-packs');
        const data = await res.json();
        cloneSavedPacks = data.packs || [];
        const demos = data.demos || [];
        const treeBox = $('cloneFolderTree');
        if (!demos.length) {
          treeBox.innerHTML = '<div class="empty-tip">暂无已录制战术视频，切换到「录制新战术」一键录制</div>';
          renderClonePackStudy(null);
          return;
        }
        let targetPack = null;
        if (selectDir) {
          targetPack = cloneSavedPacks.find((p) => p.dir === selectDir) || null;
        }
        if (!targetPack && currentClonePack) {
          targetPack = cloneSavedPacks.find((p) => p.dir === currentClonePack.dir) || null;
        }
        if (!targetPack) targetPack = cloneSavedPacks[0];

        treeBox.innerHTML = '';
        for (const grp of demos) {
          const gDiv = document.createElement('div');
          gDiv.className = 'folder-group';
          const hd = document.createElement('div');
          hd.className = 'folder-demo-head';
          hd.title = grp.demo_name;
          hd.textContent = grp.demo_name;
          gDiv.appendChild(hd);

          for (const tac of grp.tactics || []) {
            const row = document.createElement('div');
            row.className = 'review-item' + (targetPack && targetPack.dir === tac.dir ? ' active' : '');
            row.innerHTML = `
              <div class="util-top">
                <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${tac.tactic_name || tac.name}</strong>
                <span class="occ-pill ok">${(tac.pov_videos || []).length} 人</span>
              </div>
              <div class="util-bottom">
                <span class="kill-meta">${tac.map_name ? `${tac.map_name} · ` : ''}${tac.created_at || ''}</span>
                <div class="util-btn-group">
                  <button class="btn btn-xs btn-glass btn-tac-ren">改名</button>
                  <button class="btn btn-xs btn-glass btn-tac-del">删</button>
                </div>
              </div>
            `;
            row.addEventListener('click', (e) => {
              if (e.target.closest('button')) return;
              treeBox.querySelectorAll('.review-item').forEach((el) => el.classList.remove('active'));
              row.classList.add('active');
              renderClonePackStudy(tac);
            });
            row.querySelector('.btn-tac-ren').addEventListener('click', async () => {
              const next = prompt('修改战术名称：', tac.tactic_name || tac.name);
              if (!next || !next.trim()) return;
              await fetch('/api/tactics/team-packs/rename', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ dir: tac.dir, new_name: next.trim() }),
              });
              refreshSavedClonePacks(tac.dir);
            });
            row.querySelector('.btn-tac-del').addEventListener('click', async () => {
              if (!confirm(`确定删除战术文件夹「${tac.tactic_name || tac.name}」？`)) return;
              await fetch('/api/tactics/team-packs/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ dir: tac.dir }),
              });
              currentClonePack = null;
              refreshSavedClonePacks();
            });
            gDiv.appendChild(row);
          }
          treeBox.appendChild(gDiv);
        }
        renderClonePackStudy(targetPack);
      } catch (e) {}
    };

    const pollCloneStatus = async () => {
      try {
        const res = await fetch('/api/tactics/record-status');
        const st = await res.json();
        $('cloneStatusMsg').textContent = st.error || st.current_label || '';
        $('cloneStatusMsg').classList.toggle('err', Boolean(st.error));
        $('btnStopTeamClone').classList.toggle('hidden', !st.running);
        if (st.output_dir && st.done) {
          lastCloneOutputDir = st.output_dir;
          $('btnGoCloneLibrary').classList.remove('hidden');
        }
        if (!st.running && clonePollTimer) {
          clearInterval(clonePollTimer);
          clonePollTimer = null;
          if (st.done && !st.error) {
            refreshSavedClonePacks(st.output_dir || '');
          }
        }
      } catch (e) {}
    };

    $('btnOpenCloneModal').addEventListener('click', () => {
      $('cloneModal').classList.remove('hidden');
      if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('btnOpenCloneModal');
      const curR = getActiveRound();
      if (curR) cloneSelectedRound = curR.round;
      setCloneMainTab('library');
    });
    if ($('btnQuickRecordRound1P')) {
      $('btnQuickRecordRound1P').addEventListener('click', () => {
        $('cloneModal').classList.remove('hidden');
        if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('btnOpenCloneModal');
        const curR = getActiveRound();
        if (curR) {
          cloneSelectedRound = curR.round;
          setCloneMainTab('record');
        } else {
          setCloneMainTab('library');
        }
      });
    }
    $('btnGoCloneLibrary').addEventListener('click', () => setCloneMainTab('library'));
    $('btnLocateCurrentPov').addEventListener('click', async () => {
      const targetP = currentSelectedPovPath || lastCloneOutputDir;
      if (!targetP) return;
      await fetch('/api/tactics/open-dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: targetP }),
      });
    });
    document.querySelectorAll('#cloneStudySpeed .speed-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        clonePlayRate = Number(btn.dataset.rate || 1);
        document.querySelectorAll('#cloneStudySpeed .speed-btn').forEach((b) =>
          b.classList.toggle('active', b === btn)
        );
        const vid = $('clonePreviewVideo');
        if (vid) vid.playbackRate = clonePlayRate;
      });
    });
    $('btnCloseCloneModal').addEventListener('click', () => {
      $('cloneModal').classList.add('hidden');
      if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('navRadarHome');
      const vid = $('clonePreviewVideo');
      if (vid) vid.pause();
    });

    document.querySelectorAll('#cloneTeamGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        cloneTeam = btn.dataset.team;
        document.querySelectorAll('#cloneTeamGroup .seg-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.team === cloneTeam)
        );
        refreshCloneClusters();
      });
    });
    $('cloneEconFilter').addEventListener('change', refreshCloneClusters);
    ['cloneStartSec', 'cloneEndSec'].forEach((id) => {
      $(id).addEventListener('change', () => loadCloneBlueprint(cloneSelectedRound));
    });

    $('btnStartTeamClone').addEventListener('click', async () => {
      const demo = getActiveDemo();
      if (!demo || !cloneBlueprint) return;
      const selectedRoles = (cloneBlueprint.roles || []).filter((r) => r._checked !== false);
      if (!selectedRoles.length) {
        $('cloneStatusMsg').textContent = '请至少勾选 1 名选手';
        $('cloneStatusMsg').classList.add('err');
        return;
      }
      const tacName = $('cloneTacticName') ? $('cloneTacticName').value.trim() : '';
      $('cloneStatusMsg').textContent = '正在启动 5 人独立第一视角录制...';
      $('cloneStatusMsg').classList.remove('err');
      $('btnGoCloneLibrary').classList.add('hidden');
      const res = await fetch('/api/tactics/team-clone-start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          map_name: demo.map_name,
          round_num: cloneBlueprint.round_num,
          team: cloneTeam,
          roles: selectedRoles,
          start_sec: Number($('cloneStartSec').value || 0),
          end_sec: Number($('cloneEndSec').value || 22),
          freeze_end_tick: cloneBlueprint.freeze_end_tick,
          demo_id: demo.id,
          demo_filepath: demo.filepath,
          include_6grid: $('chkClone6Grid').checked,
          tactic_name: tacName,
          fps: 30,
          timescale: 1.0,
        }),
      });
      const data = await res.json();
      if (!data.ok) {
        $('cloneStatusMsg').textContent = data.error || '启动失败';
        $('cloneStatusMsg').classList.add('err');
        return;
      }
      if (clonePollTimer) clearInterval(clonePollTimer);
      clonePollTimer = setInterval(pollCloneStatus, 1200);
      pollCloneStatus();
    });

    $('btnStopTeamClone').addEventListener('click', async () => {
      await fetch('/api/tactics/record-stop', { method: 'POST' });
      pollCloneStatus();
    });

    $('btnOpenCloneDir').addEventListener('click', async () => {
      if (!lastCloneOutputDir) return;
      await fetch('/api/tactics/open-dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: lastCloneOutputDir }),
      });
    });

    $('btnImportPackToDojo').addEventListener('click', async () => {
      if (!cloneBlueprint) return;
      const selectedRoles = (cloneBlueprint.roles || []).filter((r) => r._checked !== false);
      const tag = `${cloneBlueprint.map_name.replace('de_', '').toUpperCase()} R${cloneBlueprint.round_num} ${cloneTeam}${cloneBlueprint.is_pistol ? '手枪局' : '默认包'}`;
      const res = await fetch('/api/dojo/library/import-pack', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          map_name: cloneBlueprint.map_name,
          round_num: cloneBlueprint.round_num,
          group_tag: tag,
          roles: selectedRoles,
        }),
      });
      const data = await res.json();
      if (data.ok) {
        $('cloneStatusMsg').textContent = data.count > 0
          ? `已将 ${data.count} 颗道具按选手分工导入练习台（战术包：${data.group_tag}）！`
          : '当前时间窗内选中选手没有投掷物记录（可调大时间窗后再导入）';
        $('cloneStatusMsg').classList.remove('err');
      } else {
        $('cloneStatusMsg').textContent = data.error || '导入失败';
        $('cloneStatusMsg').classList.add('err');
      }
    });

    // =========================================================================
    // Multi-Platform Demo Importer & Multi-Match Opponent Scouting Engine
    // =========================================================================
    let scoutPoolPlayers = [];
    let scoutCurrentDossier = null;
    let scoutSide = 'T';
    let scoutFocus = 'pistol';
    let scoutLastCardPath = '';
    let scoutAllTargetMatches = [];
    let scoutSelectedDemoIds = new Set();
    let platSource = 'pwa';
    let platFoundItems = [];
    let platPollTimer = null;

    const setScoutMainTab = (tabName) => {
      document.querySelectorAll('#scoutMainTabs .seg-btn').forEach((b) =>
        b.classList.toggle('active', b.dataset.stab === tabName)
      );
      $('scoutTabDossier').classList.toggle('hidden', tabName !== 'dossier');
      $('scoutTabImport').classList.toggle('hidden', tabName !== 'import');
      if (tabName === 'dossier') {
        refreshScoutPool();
      } else {
        loadPlatConfig();
      }
    };

    document.querySelectorAll('#scoutMainTabs .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => setScoutMainTab(btn.dataset.stab));
    });

    const generateScoutCard = async () => {
      if (!scoutCurrentDossier) return;
      $('btnGenScoutCard').disabled = true;
      $('btnGenScoutCard').textContent = '生成中...';
      try {
        const res = await fetch('/api/scouting/card', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            map_name: scoutCurrentDossier.map_name,
            target_query: scoutCurrentDossier.target.steamid || scoutCurrentDossier.target.name,
            side: scoutSide,
            econ_focus: scoutFocus,
            route_style: $('scoutRouteStyle')?.value || 'clean',
            dossier: scoutCurrentDossier,
          }),
        });
        const data = await res.json();
        if (data.ok && data.url) {
          scoutLastCardPath = data.path || '';
          $('scoutCardImg').src = data.url;
          $('scoutCardPreviewWrap').classList.remove('hidden');
          $('btnOpenScoutCardFile').classList.toggle('hidden', !scoutLastCardPath);
        }
      } finally {
        $('btnGenScoutCard').disabled = false;
        $('btnGenScoutCard').textContent = window.__uiLang === 'en' ? 'Refresh Card' : '刷新简报图';
      }
    };

    const renderScoutDossierView = () => {
      const d = scoutCurrentDossier;
      if (!d || !d.ok) {
        $('scoutEmptyState').classList.remove('hidden');
        $('scoutDossierContent').classList.add('hidden');
        return;
      }
      $('scoutEmptyState').classList.add('hidden');
      $('scoutDossierContent').classList.remove('hidden');

      const t = d.target;
      $('scoutTargetName').textContent = `${t.name}  (${d.map_cn || d.map_name})`;
      $('scoutTargetMeta').textContent = `SteamID: ${t.steamid} · ${t.matches_count} 场去重 / ${t.total_rounds} 回合 · ${t.stack_size} 人车队 · 胜率 ${t.win_rate_pct}%`;

      // Render clickable match filter chips so user can exclude unwanted/old matches (e.g. Valve MM)
      const mfBox = $('scoutMatchFilterBar');
      if (mfBox) {
        mfBox.innerHTML = '';
        if (scoutAllTargetMatches.length > 1) {
          for (const mm of scoutAllTargetMatches) {
            const fn = String(mm.filename || '');
            const tag = fn.startsWith('match730') ? '官匹' : (fn.startsWith('g16') ? '5E' : (/^\d{15,}/.test(fn) ? '完美' : 'Demo'));
            const lbl = document.createElement('label');
            lbl.className = 'scout-match-chip';
            lbl.title = fn;
            const checked = scoutSelectedDemoIds.has(mm.demo_id);
            lbl.innerHTML = `<input type="checkbox" ${checked ? 'checked' : ''} /><span>${tag} ${mm.demo_id.slice(0, 6)} (${mm.rounds_played}r)</span>`;
            lbl.querySelector('input').addEventListener('change', (ev) => {
              if (ev.target.checked) scoutSelectedDemoIds.add(mm.demo_id);
              else if (scoutSelectedDemoIds.size > 1) scoutSelectedDemoIds.delete(mm.demo_id);
              else { ev.target.checked = true; return; }
              analyzeScoutTarget(d.map_name, t.steamid, [...scoutSelectedDemoIds]);
            });
            mfBox.appendChild(lbl);
          }
          mfBox.classList.remove('hidden');
        } else {
          mfBox.classList.add('hidden');
        }
      }

      // Render Recent Matches Key-Rounds Index with 1-click jump to 2D Radar Replay
      const krBox = $('scoutKeyRoundsList');
      const krAll = d.recent_key_rounds || [];
      const krSide = krAll.filter((x) => x.side === scoutSide);
      const krList = krSide.length ? krSide : krAll;
      if (krBox) {
        if (!krList.length) {
          $('scoutKeyRoundsCard')?.classList.add('hidden');
        } else {
          $('scoutKeyRoundsCard')?.classList.remove('hidden');
          krBox.innerHTML = '';
          for (const kr of krList.slice(0, 10)) {
            const row = document.createElement('div');
            row.className = 'review-item';
            row.innerHTML = `
              <div class="util-top">
                <strong style="font-size:12px;">[${kr.demo_short}] R${kr.round_num} · ${kr.side} ${kr.tag}</strong>
                <span class="occ-pill ${kr.is_win ? 'ok' : ''}">${kr.is_win ? '胜' : '负'}</span>
              </div>
              <div class="util-bottom">
                <span class="kill-meta">${kr.summary}</span>
                <button class="btn btn-xs btn-primary btn-jump-2d">进 2D 复盘</button>
              </div>
            `;
            const jumpFn = async (ev) => {
              if (ev) ev.stopPropagation();
              const btn = row.querySelector('.btn-jump-2d');
              if (btn) btn.textContent = '载入中...';
              try {
                let loaded = state.demos.find((x) => x.demo_id === kr.demo_id);
                if (!loaded) {
                  const res = await fetch('/api/demo/load-cached', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ demo_id: kr.demo_id }),
                  });
                  const jr = await res.json();
                  if (!jr.ok || !jr.demo) throw new Error(jr.error || '加载失败');
                  addLoadedDemo(jr.demo);
                } else {
                  state.activeDemoId = loaded.demo_id;
                  state.selectedDemoIds.add(loaded.demo_id);
                  renderDemoList();
                }
                $('scoutModal').classList.add('hidden');
                if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('navRadarHome');
                state.roundListFilter = 'all';
                if ($('roundFilterSelect')) $('roundFilterSelect').value = 'all';
                renderRoundList();
                setViewMode('replay');
                selectRound(kr.round_num, true);
              } catch (e) {
                if (btn) btn.textContent = '加载失败';
              }
            };
            row.querySelector('.btn-jump-2d').addEventListener('click', jumpFn);
            row.addEventListener('click', jumpFn);
            krBox.appendChild(row);
          }
        }
      }

      // Render economy direction bars for selected side
      const sidePreds = (d.predictions && d.predictions[scoutSide]) || {};
      const predBox = $('scoutPredBars');
      predBox.innerHTML = '';
      for (const ek of ['pistol', 'force', 'full', 'eco']) {
        const cell = sidePreds[ek];
        if (!cell || cell.n <= 0) continue;
        const pA = cell.macro_probs?.['A区'] || 0;
        const pM = cell.macro_probs?.['中路'] || 0;
        const pB = cell.macro_probs?.['B区'] || 0;
        const confCls = cell.confidence === '高' ? 'ok' : (cell.confidence === '中' ? 'warn' : '');
        const row = document.createElement('div');
        row.className = 'scout-pred-row';
        const pistolSub = (ek === 'pistol' && Array.isArray(cell.pistol_details) && cell.pistol_details.length)
          ? `<div class="sc-sub" style="margin-top:2px;font-family:var(--mono);font-size:11px;">逐局核对：${cell.pistol_details.map((pr) => {
              const tag = scoutSide === 'T'
                ? `${pr.via_mid && pr.team_macro !== '中路' ? '中夹' : ''}${pr.team_macro}${pr.bomb_site ? `(包${pr.bomb_site[0]})` : ''}`
                : pr.lane_shape;
              return `${pr.demo_id} R${pr.round_num} ${tag}`;
            }).join(' · ')}</div>`
          : '';
        row.innerHTML = `
          <div class="scout-pred-head">
            <div><strong>${cell.econ_label}</strong> <span class="hint">(n=${cell.n})</span> · ${cell.prediction_headline}</div>
            <span class="occ-pill ${confCls}">置信度:${cell.confidence}</span>
          </div>
          <div class="scout-bar-track">
            ${pA > 0 ? `<div class="scout-bar-seg seg-a" style="width:${pA}%">${pA >= 12 ? `A区 ${pA}%` : ''}</div>` : ''}
            ${pM > 0 ? `<div class="scout-bar-seg seg-mid" style="width:${pM}%">${pM >= 12 ? `中路 ${pM}%` : ''}</div>` : ''}
            ${pB > 0 ? `<div class="scout-bar-seg seg-b" style="width:${pB}%">${pB >= 12 ? `B区 ${pB}%` : ''}</div>` : ''}
          </div>
          ${pistolSub}
        `;
        predBox.appendChild(row);
      }

      // Render Gun-Round First-Kill Timing Distribution card (<15s / 15-25s / 25-40s / >40s)
      const gtBox = $('scoutGunTimingBody');
      const gt = d.details?.gun_timing?.[scoutSide];
      if (gtBox && gt && (gt.fk_n || 0) > 0) {
        $('scoutGunTimingCard').classList.remove('hidden');
        let gtHtml = (gt.summary_lines || []).map((line) => `<div class="scout-playbook-item">${line}</div>`).join('');
        if (Array.isArray(gt.fk_buckets) && gt.fk_buckets.length) {
          gtHtml += `<div class="scout-timing-grid-4">${gt.fk_buckets.map((bk) => `
            <div class="scout-timing-box">
              <span class="tel-label">${bk.label}</span>
              <span class="tel-val">${bk.pct}% <span class="hint">(${bk.count}/${gt.fk_n})</span></span>
              <span class="sc-sub">拿首杀 ${bk.got_fk_pct}% · 胜率 ${Math.round(bk.win_rate_pct)}%</span>
            </div>
          `).join('')}</div>`;
        }
        gtBox.innerHTML = gtHtml;
      } else if ($('scoutGunTimingCard')) {
        $('scoutGunTimingCard').classList.add('hidden');
      }

      // Render objective statistical facts summary
      const pbBox = $('scoutPlaybookList');
      const pbList = (d.details?.snowball_by_side?.[scoutSide]) || d.details?.snowball_playbook || [];
      pbBox.innerHTML = pbList.length
        ? pbList.map((txt, i) => `<div class="scout-playbook-item"><strong>#${i + 1}</strong> ${txt}</div>`).join('')
        : '<div class="empty-tip">暂无足够统计样本</div>';

      // Render position-agnostic mathematical habit profiles (clickable to pivot!)
      const stBox = $('scoutStackList');
      const habits = d.player_habits || [];
      if (!habits.length) {
        stBox.innerHTML = '<div class="empty-tip">暂无车队行为习惯数据</div>';
      } else {
        stBox.innerHTML = '';
        const cKey = scoutSide === 'CT' ? 'ct_consistency_pct' : 't_consistency_pct';
        for (const h of habits) {
          const cons = (typeof h[cKey] === 'number' ? h[cKey] : h.consistency_pct) || 0;
          const consCls = cons >= 50 ? 'ok' : (cons >= 30 ? 'warn' : '');
          const tagsHtml = (h.tags || []).map((tg) => `<span class="habit-tag">${tg}</span>`).join('');
          const item = document.createElement('div');
          item.className = 'review-item' + (h.is_target ? ' active' : '');
          item.innerHTML = `
            <div class="util-top">
              <strong>${h.name}${h.is_target ? ' (当前)' : ''}</strong>
              <span class="occ-pill ${consCls}">规律度 ${cons}%</span>
            </div>
            <div class="util-bottom" style="flex-wrap:wrap;gap:4px;">
              <div style="display:flex;gap:4px;flex-wrap:wrap;">${tagsHtml}</div>
              <span class="kill-meta">${h.matches}场 · 首接触${Math.round(h.first_contact_pct)}% · 道具${h.utils_per_round}/局 · ${scoutSide === 'T' ? `单走${Math.round(h.solo_pct)}%` : `前压${Math.round(h.ct_push_pct)}%`}</span>
            </div>
          `;
          item.addEventListener('click', () => analyzeScoutTarget(d.map_name, h.steamid || h.name));
          stBox.appendChild(item);
        }
      }

      // Render signature opening utilities (with 1-click bookmark into Dojo!)
      const uBox = $('scoutUtilList');
      const utils = d.details?.signature_utilities || [];
      if (!utils.length) {
        uBox.innerHTML = '<div class="empty-tip">暂无高频开局道具</div>';
      } else {
        uBox.innerHTML = '';
        for (const u of utils) {
          const row = document.createElement('div');
          row.className = 'review-item';
          row.innerHTML = `
            <div class="util-top">
              <strong>${u.team} ${u.zone} ${u.kind_cn} (${u.style})</strong>
              <span class="occ-pill warn">×${u.use_count}</span>
            </div>
            <div class="util-bottom">
              <span class="kill-meta">${u.thrower} · R${u.round_num} ${u.sec}s</span>
              <button class="btn btn-xs btn-glass btn-scout-save-u">收藏练习</button>
            </div>
          `;
          const sbtn = row.querySelector('.btn-scout-save-u');
          sbtn.addEventListener('click', async () => {
            const resp = await fetch('/api/dojo/library/add', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                map_name: d.map_name,
                name: `${d.map_name.replace('de_', '').toUpperCase()} ${u.zone}${u.kind_cn} (${u.style})`,
                group_tag: `侦察:${t.name}`,
                ...u,
              }),
            });
            const jr = await resp.json();
            if (jr.ok) {
              sbtn.textContent = '已藏';
              sbtn.classList.add('btn-primary');
              sbtn.classList.remove('btn-glass');
            }
          });
          uBox.appendChild(row);
        }
      }

      generateScoutCard();
    };

    const analyzeScoutTarget = async (mapName, targetQuery, demoIdsOverride = null) => {
      if (!targetQuery) return;
      $('scoutEmptyState').classList.add('hidden');
      $('scoutDossierContent').classList.remove('hidden');
      $('scoutTargetName').textContent = `正在多场聚合分析 ${targetQuery}...`;
      try {
        const body = { map_name: mapName, target_query: targetQuery };
        if (Array.isArray(demoIdsOverride) && demoIdsOverride.length) body.demo_ids = demoIdsOverride;
        const res = await fetch('/api/scouting/analyze', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (data.ok) {
          scoutCurrentDossier = data;
          if (!demoIdsOverride) {
            scoutAllTargetMatches = data.matches || [];
            scoutSelectedDemoIds = new Set(scoutAllTargetMatches.map((m) => m.demo_id));
          }
          renderScoutDossierView();
        } else {
          $('scoutTargetName').textContent = data.error || '分析失败';
        }
      } catch (e) {
        $('scoutTargetName').textContent = `分析出错: ${e}`;
      }
    };

    const renderScoutPlayerList = () => {
      const mapVal = $('scoutMapFilter').value || 'de_mirage';
      const q = ($('scoutPlayerSearch').value || '').trim().toLowerCase();
      const box = $('scoutPlayerList');
      const filtered = scoutPoolPlayers.filter((p) => {
        if (mapVal !== 'ALL' && !(p.maps && p.maps[mapVal])) return false;
        if (!q) return true;
        return (p.name || '').toLowerCase().includes(q) || (p.steamid || '').includes(q);
      });
      if (!filtered.length) {
        box.innerHTML = '<div class="empty-tip">当前地图暂无匹配对手，可切到「多平台导入 Demo」拉取对局</div>';
        return;
      }
      box.innerHTML = '';
      for (const p of filtered.slice(0, 60)) {
        const mCnt = mapVal === 'ALL' ? p.total_matches : (p.maps?.[mapVal] || 1);
        const isAct = scoutCurrentDossier && scoutCurrentDossier.target?.steamid === p.steamid;
        const div = document.createElement('div');
        div.className = 'review-item' + (isAct ? ' active' : '');
        div.innerHTML = `
          <div class="util-top">
            <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${p.name}</strong>
            <span class="occ-pill ${mCnt >= 2 ? 'ok' : ''}">${mCnt} 场</span>
          </div>
          <div class="util-bottom">
            <span class="kill-meta">${p.steamid} · ${p.total_rounds} 回合</span>
          </div>
        `;
        div.addEventListener('click', () => {
          box.querySelectorAll('.review-item').forEach((el) => el.classList.remove('active'));
          div.classList.add('active');
          const useMap = mapVal === 'ALL' ? Object.keys(p.maps || {})[0] || 'de_mirage' : mapVal;
          analyzeScoutTarget(useMap, p.steamid);
        });
        box.appendChild(div);
      }
    };

    const refreshScoutPool = async () => {
      try {
        const res = await fetch('/api/scouting/players?map=ALL');
        const data = await res.json();
        scoutPoolPlayers = data.players || [];
        const sel = $('scoutMapFilter');
        const prev = sel.value;
        sel.innerHTML = '';
        for (const m of (data.maps || ['de_mirage'])) {
          const opt = document.createElement('option');
          opt.value = m;
          opt.textContent = m;
          sel.appendChild(opt);
        }
        if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
        else if ([...sel.options].some((o) => o.value === 'de_mirage')) sel.value = 'de_mirage';
        renderScoutPlayerList();

        // Auto-select top multi-match player on first open
        if (!scoutCurrentDossier && scoutPoolPlayers.length) {
          const mapVal = sel.value || 'de_mirage';
          const firstP = scoutPoolPlayers.find((p) => p.maps && p.maps[mapVal]) || scoutPoolPlayers[0];
          if (firstP) analyzeScoutTarget(mapVal, firstP.steamid);
        }
      } catch (e) {}
    };

    $('btnOpenScoutModal').addEventListener('click', () => {
      $('scoutModal').classList.remove('hidden');
      if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('btnOpenScoutModal');
      setScoutMainTab('dossier');
    });
    $('btnCloseScoutModal').addEventListener('click', () => {
      $('scoutModal').classList.add('hidden');
      if (window.__setPrimaryNavActive) window.__setPrimaryNavActive('navRadarHome');
    });
    $('btnRefreshScoutPool').addEventListener('click', refreshScoutPool);
    $('scoutMapFilter').addEventListener('change', () => {
      renderScoutPlayerList();
    });
    $('scoutPlayerSearch').addEventListener('input', renderScoutPlayerList);

    document.querySelectorAll('#scoutSideGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        scoutSide = btn.dataset.side;
        document.querySelectorAll('#scoutSideGroup .seg-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.side === scoutSide)
        );
        renderScoutDossierView();
      });
    });
    document.querySelectorAll('#scoutFocusGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        scoutFocus = btn.dataset.focus || 'pistol';
        document.querySelectorAll('#scoutFocusGroup .seg-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.focus === scoutFocus)
        );
        generateScoutCard();
      });
    });
    if ($('scoutRouteStyle')) {
      $('scoutRouteStyle').addEventListener('change', generateScoutCard);
    }
    $('btnGenScoutCard').addEventListener('click', generateScoutCard);
    $('btnOpenScoutCardFile').addEventListener('click', async () => {
      if (!scoutLastCardPath) return;
      await fetch('/api/tactics/open-dir', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: scoutLastCardPath }),
      });
    });
    const buildScoutAiPrompt = (d) => {
      const isEn = window.__uiLang === 'en';
      const t = d.target || {};
      const preds = d.predictions || {};
      const gtT = d.details?.gun_timing?.T || {};
      const gtCT = d.details?.gun_timing?.CT || {};
      const ctAgg = d.details?.ct_aggression || {};
      const habits = d.player_habits || [];
      const krs = (d.recent_key_rounds || []).slice(0, 12);
      const utils = (d.details?.signature_utilities || []).slice(0, 4);

      const fmtSide = (side) => {
        const sp = preds[side] || {};
        return ['pistol', 'force', 'full'].map((ek) => {
          const c = sp[ek];
          if (!c || !c.n) return null;
          if (side === 'T') {
            const cc = c.counts || {};
            return `- ${side} ${c.econ_label} (n=${c.n}, WR ${c.win_rate_pct}%): A:${cc['A区'] || 0} / Mid:${cc['中路'] || 0} / B:${cc['B区'] || 0} (via Mid: ${c.via_mid_count || 0})`;
          }
          const ad = c.avg_defenders || {};
          return `- ${side} ${c.econ_label} (n=${c.n}, WR ${c.win_rate_pct}%): 7-13s avg defenders ${c.avg_shape || '-'} (A:${ad['A区'] || 0} / Mid:${ad['中路'] || 0} / B:${ad['B区'] || 0})`;
        }).filter(Boolean).join('\n');
      };

      const fmtFk = (gt, label) => {
        if (!gt || !gt.fk_n) return `- ${label}: no samples`;
        const bks = (gt.fk_buckets || []).map((b) => `${b.label} ${b.pct}% (${b.count}/${gt.fk_n})`).join(' | ');
        return `- ${label} (n=${gt.fk_n}): median ${gt.median_fk_sec}s, avg ${gt.avg_first_kill_sec}s, team FK ${gt.got_fk_pct}%, win-after-FK ${gt.win_after_fk_pct}% | ${bks}`;
      };

      const habitLines = habits.map((h) =>
        `- ${h.name} (${h.matches} matches, ${h.rounds}r): consistency T:${h.t_consistency_pct}% / CT:${h.ct_consistency_pct}%, first-contact ${h.first_contact_pct}%, FK ${h.first_kill_pct}%, opening utils ${h.utils_per_round}/r, T-solo ${h.solo_pct}%, CT-push ${h.ct_push_pct}%, tags=[${(h.tags || []).join(', ')}]`
      ).join('\n');

      const krLines = krs.map((k) =>
        `- [${k.demo_short}] R${k.round_num} ${k.side} ${k.tag} (${k.is_win ? 'W' : 'L'}): ${k.summary}`
      ).join('\n');

      const utilLines = utils.map((u) =>
        `- ${u.team} ${u.thrower} @ ${u.sec}s: ${u.zone} ${u.kind_cn} (${u.style}) x${u.use_count}`
      ).join('\n');

      if (isEn) {
        return [
          `You are an experienced CS2 tactical coach & IGL analyst. Analyze the opponent below strictly based on the verified local demo statistics (exported by CS2 Tactical War Room).`,
          ``,
          `## Anti-Overfitting Rules (STRICT)`,
          `1. NEVER invent stats, positions, or grenades not listed below.`,
          `2. Respect sample sizes: treat small samples (e.g., pistol n<=7) as light tendencies, not certainties.`,
          `3. Do NOT pin fixed map positions onto players with low Shannon-entropy consistency (<45%) — they dynamically swap/fill spots based on spawn.`,
          ``,
          `## Opponent Profile`,
          `- Map: ${d.map_name} (${d.map_cn || d.map_name})`,
          `- Target: ${t.name} | Sample: ${t.matches_count} unique matches / ${t.total_rounds} rounds (${t.stack_size}-stack, WR ${t.win_rate_pct}%)`,
          ``,
          `## 1. Economy-Split Direction Stats`,
          fmtSide('T'),
          fmtSide('CT'),
          ``,
          `## 2. Gun-Round First-Kill Timing`,
          fmtFk(gtT, 'T Gun Rounds'),
          fmtFk(gtCT, 'CT Gun Rounds'),
          `- CT Early Push (<14s): ${ctAgg.team_push_pct || 0}% (${ctAgg.team_pushes || 0}/${ctAgg.ct_rounds || 0} rounds), top push spot: ${ctAgg.favorite_team_zone || '-'}`,
          ``,
          `## 3. Position-Agnostic Math Habit Profiles (Shannon Entropy)`,
          habitLines || '- None',
          ``,
          `## 4. Signature Opening Utilities`,
          utilLines || '- None',
          ``,
          `## 5. Recent Matches Key Rounds (Newest First)`,
          krLines || '- None',
          ``,
          `## Please Give Me:`,
          `1. **First 4 Rounds Gameplan (Pistol + Force + 1st Gun):** Practical anti-strat ideas grounded in sample size (no generic cliches).`,
          `2. **Tempo & Habit Exploits:** How to punish their first-kill timing window, CT push tendencies, utility core, and any high-consistency player.`,
          `3. **Top 3 Key Rounds to Watch in 2D/POV:** Pick the 3 most informative rounds from Section 5 and tell me exact questions to check when watching them.`,
        ].join('\n');
      }

      return [
        `你是一名资深 CS2 战队教练兼指挥分析师。请严格基于下面由「CS2 战术复盘台」本地解析导出的客观硬统计数据，帮我拆解这个对手并给出实战备战方案。`,
        ``,
        `## 严格防过拟合约束`,
        `1. 严禁编造下方未出现的数据、站位或道具；所有判断必须标注对应的原始样本量 (x/n)。`,
        `2. 区分样本权重：手枪局等小样本仅作轻度倾向参考，切忌过度下绝对结论。`,
        `3. 严禁给香农熵规律度低 (<45%) 的选手硬贴固定地图站位——他们属于「按出生身位灵活补位」型选手，请从行为特征（首接触、道具核心、单走、前压）切入分析。`,
        ``,
        `## 对手基础档案`,
        `- 地图：${d.map_cn || d.map_name} (${d.map_name})`,
        `- 目标样本：${t.name} ｜ ${t.matches_count} 场去重对局 / ${t.total_rounds} 回合（${t.stack_size} 人车队 · 总胜率 ${t.win_rate_pct}%）`,
        ``,
        `## 一、分经济方向原始统计`,
        fmtSide('T'),
        fmtSide('CT'),
        ``,
        `## 二、长枪第一时间击杀 Timing & CT 前压`,
        fmtFk(gtT, '进攻端 T 长枪'),
        fmtFk(gtCT, '防守端 CT 长枪'),
        `- CT 开局 <14s 前压：全队 ${ctAgg.team_push_pct || 0}%（${ctAgg.team_pushes || 0}/${ctAgg.ct_rounds || 0} 局），高频前压点：${ctAgg.favorite_team_zone || '-'}`,
        ``,
        `## 三、车队数学习惯画像（香农熵算法，不绑死位置）`,
        habitLines || '- 暂无',
        ``,
        `## 四、招牌开局道具 Top 4`,
        utilLines || '- 暂无',
        ``,
        `## 五、最近场次必看关键回合（按最新对局排序）`,
        krLines || '- 暂无',
        ``,
        `## 请帮我输出 3 块可直接落地的内容：`,
        `1. **开局前 4 分（手枪局 + 强起 + 首个长枪局）博弈思路**：结合 T/CT 各自样本量，给出具体可执行的对策与防前压注意点（不要空泛套话）。`,
        `2. **节奏与人员习惯针对**：结合他们的长枪首杀集中时段、拿首杀胜率、道具核心与高规律度/爱抢首杀成员，给出打乱对方节奏的切入点。`,
        `3. **最值得点进 2D 雷达重点复盘的 3 个回合**：从上面「第五部分」挑出 3 个最关键的回合，告诉我打开 2D 回放后重点盯什么细节（如道具配合、回防时机、补位习惯）。`,
      ].join('\n');
    };

    if ($('btnCopyAiPrompt')) {
      $('btnCopyAiPrompt').addEventListener('click', async () => {
        if (!scoutCurrentDossier) return;
        const promptText = buildScoutAiPrompt(scoutCurrentDossier);
        const btn = $('btnCopyAiPrompt');
        const isEn = window.__uiLang === 'en';
        try {
          await navigator.clipboard.writeText(promptText);
          btn.textContent = isEn ? 'Copied! Paste to DS/AI' : '已复制！直接粘给 DS';
          setTimeout(() => {
            btn.textContent = isEn ? 'Copy Prompt for AI' : '复制给 DS / AI';
          }, 2600);
        } catch (e) {
          const ta = document.createElement('textarea');
          ta.value = promptText;
          ta.style.position = 'fixed';
          ta.style.left = '-9999px';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
          btn.textContent = isEn ? 'Copied! Paste to DS/AI' : '已复制！直接粘给 DS';
          setTimeout(() => {
            btn.textContent = isEn ? 'Copy Prompt for AI' : '复制给 DS / AI';
          }, 2600);
        }
      });
    }

    $('btnExportDualCards').addEventListener('click', async () => {
      if (!scoutCurrentDossier) return;
      const btn = $('btnExportDualCards');
      btn.disabled = true;
      btn.textContent = '生成双面简报中...';
      try {
        const res = await fetch('/api/scouting/card-pack', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            map_name: scoutCurrentDossier.map_name,
            target_query: scoutCurrentDossier.target.steamid || scoutCurrentDossier.target.name,
            econ_focus: scoutFocus,
            route_style: $('scoutRouteStyle')?.value || 'clean',
            dossier: scoutCurrentDossier,
          }),
        });
        const data = await res.json();
        if (data.ok && data.paths && data.paths.length) {
          scoutLastCardPath = data.paths[0];
          if (data.urls && data.urls[scoutSide]) {
            $('scoutCardImg').src = data.urls[scoutSide];
            $('scoutCardPreviewWrap').classList.remove('hidden');
            $('btnOpenScoutCardFile').classList.remove('hidden');
          }
          await fetch('/api/tactics/open-dir', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: data.paths[0] }),
          });
        }
      } finally {
        btn.disabled = false;
        btn.textContent = '导出 T+CT 双面简报';
      }
    });

    // Multi-Platform Importer Tab Logic
    let autoWatchEnabled = true;

    const refreshAutoWatchStatus = async () => {
      try {
        const res = await fetch('/api/platforms/watch');
        const st = await res.json();
        autoWatchEnabled = !!st.enabled;
        const badge = $('autoWatchBadge');
        badge.textContent = st.running ? '自动监听中' : '监听已暂停';
        badge.className = 'occ-pill ' + (st.running ? 'ok' : '');
        $('btnToggleAutoWatch').textContent = st.enabled ? '暂停监听' : '开启自动监听';
        const dirsCnt = (st.watched_dirs || []).length;
        const recent = (st.recent || [])[0];
        let desc = `正在监控 ${dirsCnt} 个本机平台目录（完美/5E/官匹），客户端点下载后自动解析入库`;
        if (st.parsing_file) desc = `自动监听捕获新 Demo，正在后台解析：${st.parsing_file}`;
        else if (recent) desc = `最近自动入库：${recent.filename}（${recent.map_name} · ${recent.total_rounds}回合 @ ${recent.ingested_at || ''}）`;
        $('autoWatchDesc').textContent = desc;
        const ucnt = Number(st.unparsed_count || 0);
        $('btnSyncUnparsedLocal').textContent = ucnt > 0 ? `一键补录本机未解析 (${ucnt})` : '本机 Demo 已全入库';
        $('btnSyncUnparsedLocal').disabled = ucnt <= 0;
      } catch (e) {}
    };

    $('btnToggleAutoWatch').addEventListener('click', async () => {
      await fetch('/api/platforms/watch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !autoWatchEnabled }),
      });
      refreshAutoWatchStatus();
    });

    $('btnSyncUnparsedLocal').addEventListener('click', async () => {
      $('btnSyncUnparsedLocal').disabled = true;
      $('platImportProgress').textContent = '正在扫描并排队解析全部本机未入库 Demo...';
      $('platImportProgress').classList.remove('err');
      try {
        const res = await fetch('/api/platforms/sync-unparsed', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ map_filter: 'ALL', max_count: 30 }),
        });
        const data = await res.json();
        if (data.already_synced) {
          $('platImportProgress').textContent = data.message || '全部已入库';
          refreshAutoWatchStatus();
          return;
        }
        if (!data.ok) {
          $('platImportProgress').textContent = data.error || '补录失败';
          $('platImportProgress').classList.add('err');
          refreshAutoWatchStatus();
          return;
        }
        if (platPollTimer) clearInterval(platPollTimer);
        platPollTimer = setInterval(pollPlatImport, 900);
        pollPlatImport();
      } catch (e) {
        $('platImportProgress').textContent = `补录异常: ${e}`;
        refreshAutoWatchStatus();
      }
    });

    window.__onDemoAutoIngested = (info) => {
      if (!info) return;
      refreshAutoWatchStatus();
      if (!$('scoutModal').classList.contains('hidden')) {
        refreshScoutPool();
      }
      if ($('platImportProgress')) {
        $('platImportProgress').textContent = `自动入库完成：${info.filename || ''}（${info.map_name || ''} · ${info.total_rounds || 0} 回合）`;
        $('platImportProgress').classList.remove('err');
        $('btnGoScoutAfterImport').classList.remove('hidden');
      }
    };

    const loadPlatConfig = async () => {
      try {
        refreshAutoWatchStatus();
        const res = await fetch('/api/platforms/config');
        const cfg = await res.json();
        $('inputPwaSteamId').value = cfg.pwa_steamid || '';
        $('inputCustomDemoDirs').value = (cfg.custom_dirs || []).join('; ');
        $('platAuthHint').innerHTML =
          `完美Token: ${cfg.has_pwa_token ? '已保存(' + cfg.pwa_token_masked + ')' : '未配置'} | ` +
          `FACEIT Key: ${cfg.has_faceit_key ? '已保存(' + cfg.faceit_key_masked + ')' : '未配置'} | ` +
          `FACEIT官方Key: <a href="https://developers.faceit.com/" target="_blank" rel="noopener">developers.faceit.com</a>`;
      } catch (e) {}
    };

    $('btnTogglePlatAuth').addEventListener('click', () => {
      $('platAuthBox').classList.toggle('hidden');
      loadPlatConfig();
    });

    $('btnSavePlatAuth').addEventListener('click', async () => {
      const payload = {
        pwa_steamid: $('inputPwaSteamId').value.trim(),
        custom_dirs: $('inputCustomDemoDirs').value.split(';').map((s) => s.trim()).filter(Boolean),
      };
      if ($('inputPwaToken').value.trim()) payload.pwa_token = $('inputPwaToken').value.trim();
      if ($('inputFaceitKey').value.trim()) payload.faceit_api_key = $('inputFaceitKey').value.trim();
      const res = await fetch('/api/platforms/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data.ok) {
        $('inputPwaToken').value = '';
        $('inputFaceitKey').value = '';
        $('platQueryMsg').textContent = '平台授权与目录配置已加密保存至本机。';
        $('platQueryMsg').classList.remove('err');
        loadPlatConfig();
      }
    });

    document.querySelectorAll('#platSourceGroup .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        platSource = btn.dataset.plat;
        document.querySelectorAll('#platSourceGroup .seg-btn').forEach((b) =>
          b.classList.toggle('active', b.dataset.plat === platSource)
        );
        $('platUrlBox').classList.toggle('hidden', platSource !== 'url');
        $('platQueryBar').classList.toggle('hidden', platSource === 'url');
      });
    });

    const renderPlatMatchList = (items) => {
      platFoundItems = items || [];
      $('platFoundCount').textContent = platFoundItems.length;
      const box = $('platMatchList');
      if (!platFoundItems.length) {
        box.innerHTML = '<div class="empty-tip">未找到匹配的 Demo</div>';
        return;
      }
      box.innerHTML = '';
      platFoundItems.forEach((it, idx) => {
        it._checked = true;
        const row = document.createElement('label');
        row.className = 'rec-clip-row';
        const srcTag = it.source || (it.platform ? it.platform.toUpperCase() : 'Demo');
        const mapTxt = it.map_name || it.map || '-';
        const title = it.filename || it.match_id || it.url || `Demo #${idx + 1}`;
        const sub = it.score ? `比分 ${it.score} · ${it.time || ''}` : (it.size_mb ? `${it.size_mb} MB` : (it.demo_id ? '已解析缓存' : ''));
        row.innerHTML = `
          <div class="rec-clip-left">
            <input type="checkbox" checked />
            <span class="occ-pill">${srcTag}</span>
            <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${title}</strong>
          </div>
          <span class="hint" style="font-family:var(--mono);flex-shrink:0;">${mapTxt} · ${sub}</span>
        `;
        row.querySelector('input').addEventListener('change', (e) => {
          it._checked = e.target.checked;
        });
        box.appendChild(row);
      });
    };

    $('btnRunPlatQuery').addEventListener('click', async () => {
      const q = $('platQueryInput').value.trim();
      const mapF = $('platMapSelect').value || 'ALL';
      const limit = Number($('platLimitSelect').value || 10);
      $('platQueryMsg').textContent = platSource === 'local' ? '正在扫描本机所有平台 Demo 目录...' : `正在查询 ${platSource.toUpperCase()} 比赛记录...`;
      $('platQueryMsg').classList.remove('err');

      if (platSource === 'local') {
        const res = await fetch(`/api/platforms/scan?map=${encodeURIComponent(mapF)}&q=${encodeURIComponent(q)}`);
        const data = await res.json();
        renderPlatMatchList(data.items || []);
        $('platQueryMsg').textContent = `扫描完成：共找到 ${(data.items || []).length} 场去重对局（含完美/5E/官匹/已解析缓存）。`;
        return;
      }

      const res = await fetch('/api/platforms/query', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ platform: platSource, query: q, map_filter: mapF, limit }),
      });
      const data = await res.json();
      if (data.ok) {
        renderPlatMatchList(data.matches || []);
        $('platQueryMsg').textContent = `已查到 ${(data.matches || []).length} 场符合条件的对局，勾选后点击「批量下载并解析入库」。`;
      } else {
        $('platQueryMsg').textContent = data.error || '查询失败';
        $('platQueryMsg').classList.add('err');
        if (data.needs_auth) $('platAuthBox').classList.remove('hidden');
        if (data.local_matches && data.local_matches.length) {
          renderPlatMatchList(data.local_matches);
        }
      }
    });

    $('btnPlatSelectAll').addEventListener('click', () => {
      platFoundItems.forEach((it) => { it._checked = true; });
      $('platMatchList').querySelectorAll('input[type="checkbox"]').forEach((c) => { c.checked = true; });
    });

    const pollPlatImport = async () => {
      try {
        const res = await fetch('/api/platforms/import-status');
        const st = await res.json();
        $('platImportProgress').textContent = st.running
          ? `导入中 (${st.current}/${st.total}): ${st.current_label}`
          : (st.done ? `导入完成：成功入库 ${(st.imported_demo_ids || []).length} 场${(st.errors || []).length ? `（${st.errors.length} 条跳过）` : ''}` : '');
        if (!st.running && platPollTimer) {
          clearInterval(platPollTimer);
          platPollTimer = null;
          refreshAutoWatchStatus();
          if ((st.imported_demo_ids || []).length > 0) {
            $('btnGoScoutAfterImport').classList.remove('hidden');
          }
        }
      } catch (e) {}
    };

    $('btnStartPlatImport').addEventListener('click', async () => {
      let items = [];
      if (platSource === 'url') {
        const urls = ($('platUrlsText').value || '').split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        items = urls.map((u) => ({ type: 'url', url: u, platform: 'url' }));
      } else {
        items = platFoundItems.filter((x) => x._checked).map((x) => {
          if (x.demo_url) return { type: 'url', url: x.demo_url, filename: x.filename || `${x.match_id || 'match'}.dem`, platform: x.platform || platSource };
          if (x.filepath && !x.demo_id) return { type: 'local_path', path: x.filepath };
          if (x.demo_id) return { type: 'cached', demo_id: x.demo_id };
          return { type: 'local_path', path: x.filepath || '' };
        }).filter((x) => x.url || x.path || x.demo_id);
      }
      if (!items.length) {
        $('platImportProgress').textContent = '请先查询/扫描并勾选至少 1 条 Demo（或在直链框粘贴下载链接）';
        $('platImportProgress').classList.add('err');
        return;
      }
      $('platImportProgress').classList.remove('err');
      $('btnGoScoutAfterImport').classList.add('hidden');
      const res = await fetch('/api/platforms/import-start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items }),
      });
      const data = await res.json();
      if (!data.ok) {
        $('platImportProgress').textContent = data.error || '启动导入失败';
        $('platImportProgress').classList.add('err');
        return;
      }
      if (platPollTimer) clearInterval(platPollTimer);
      platPollTimer = setInterval(pollPlatImport, 900);
      pollPlatImport();
    });

    $('btnGoScoutAfterImport').addEventListener('click', () => {
      scoutCurrentDossier = null;
      setScoutMainTab('dossier');
    });
  }

  // ---------- Init ----------
  async function init() {
    radar = new TacticalRadar(canvas, (player) => {
      focusPlayer(player.steamid, player.name, true);
    });
    await radar.loadMapMetadata();
    bindEvents();
    const params = new URLSearchParams(window.location.search);
    if (!params.get('nosse')) connectSSE();
    updateSyncUI();
    if (typeof window.__refreshReviewBadge === 'function') window.__refreshReviewBadge();
    requestAnimationFrame(loop);

    // Optional URL params: ?demo=mirage&view=replay|routes|grid&sec=14&hud=1&focus=1&tab=utils
    if (params.get('hud') === '1') {
      document.body.classList.add('hud-mode');
      setTimeout(() => radar && radar.resize(), 40);
    }
    if (params.get('focus') === '1') {
      document.body.classList.add('focus-canvas');
      const fBtn = $('btnFocusCanvas');
      if (fBtn) {
        fBtn.classList.add('active-item');
        fBtn.title = '退出专注大屏（快捷键 F）';
      }
    }
    const initTab = params.get('tab');
    if (initTab === 'utils') {
      document.querySelectorAll('#rightBottomTabs .tab-btn').forEach((b) =>
        b.classList.toggle('active', b.dataset.tab === 'utils')
      );
      $('tabKills').classList.add('hidden');
      $('tabUtils').classList.remove('hidden');
    }
    const autoDemo = params.get('demo');
    if (autoDemo) {
      try {
        const res = await fetch('/api/local-demos');
        const data = await res.json();
        const match = (data.demos || []).find((d) =>
          d.name.toLowerCase().includes(autoDemo.toLowerCase())
        );
        if (match) {
          await loadLocalDemoPath(match.path);
          const view = params.get('view');
          if (view === 'routes' || view === 'grid') {
            const scope = params.get('scope');
            if (scope) {
              state.routeScope = scope;
              $('routeScopeFilter').value = scope;
            }
            const team = params.get('team');
            if (team) {
              state.routeTeam = team;
              $('routeTeamFilter').value = team;
            }
            if (params.get('solo') === '1') {
              const r = getActiveRound();
              const targetP = r && r.players && r.players.find((p) => p.team === (team || 'T'));
              if (targetP) {
                state.routePlayerId = targetP.steamid;
                state.focusSteamId = targetP.steamid;
                $('routePlayerFilter').value = targetP.steamid;
                state.roundListFilter = 'all';
                $('roundFilterSelect').value = 'all';
                renderRoundList();
                renderPlayersPanel();
                updateHud();
              }
            }
            setViewMode(view);
          } else {
            const sec = Number(params.get('sec') || '0');
            const r = getActiveRound();
            if (r && sec > 0) {
              state.currentTick = Math.min(r.tail_tick, r.freeze_end_tick + sec * TICK_RATE);
              $('timelineSlider').value = Math.round(state.currentTick);
              if (r.kills && r.kills.length) {
                state.focusSteamId = r.kills[0].attacker_steamid || null;
              }
              renderPlayersPanel();
              updateHud();
            }
          }
          const openModal = params.get('modal');
          if (openModal === 'cfg') {
            $('btnOpenCfgModal').click();
          } else if (openModal === 'record') {
            $('btnOpenRecordModal').click();
          }
        }
      } catch (e) {
        console.warn('autoload failed:', e);
      }
    }
    const directModal = params.get('modal');
    if (directModal === 'review') {
      $('btnOpenReviewModal').click();
    } else if (directModal === 'dojo') {
      $('btnOpenDojoModal').click();
    } else if (directModal === 'clone') {
      $('btnOpenCloneModal').click();
    } else if (directModal === 'scout') {
      $('btnOpenScoutModal').click();
    } else if (directModal === 'scout_import') {
      $('scoutModal').classList.remove('hidden');
      document.querySelector('#scoutMainTabs [data-stab="import"]')?.click();
    }
  }

  init();
})();
