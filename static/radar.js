class TacticalRadar {
  constructor(canvas, onPlayerClick) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.onPlayerClick = onPlayerClick;

    this.mapData = {};
    this.images = {};
    this.currentMap = null;
    this.levelMode = 'auto'; // auto | upper | lower

    this.viewRect = { x: 0, y: 0, size: 512 };
    this.lastRenderedPlayers = [];
    this.fallbackBounds = {}; // auto-computed bounds for custom/workshop maps without map-data entry

    this._bindEvents();
    this.resize();
  }

  async loadMapMetadata() {
    const res = await fetch(`/maps/map-data.json?t=${Date.now()}`, { cache: 'no-store' });
    this.mapData = await res.json();
  }

  _bindEvents() {
    window.addEventListener('resize', () => this.resize());
    if (typeof ResizeObserver !== 'undefined' && this.canvas.parentElement) {
      const ro = new ResizeObserver(() => this.resize());
      ro.observe(this.canvas.parentElement);
    }
    this.canvas.addEventListener('click', (e) => {
      if (!this.lastRenderedPlayers.length || !this.onPlayerClick) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;

      let best = null;
      let bestDist = 22;
      for (const p of this.lastRenderedPlayers) {
        const d = Math.hypot(mx - p.sx, my - p.sy);
        if (d < bestDist) {
          bestDist = d;
          best = p;
        }
      }
      if (best) {
        this.onPlayerClick(best);
      }
    });
  }

  resize() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const w = parent.clientWidth || 600;
    const h = parent.clientHeight || 600;
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = Math.floor(w * dpr);
    this.canvas.height = Math.floor(h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const padTop = 14;
    const padBottom = 86; // leave clean breathing room for floating cinema timeline dock
    const size = Math.max(100, Math.min(w - 28, h - padTop - padBottom));
    this.viewRect = {
      x: (w - size) / 2,
      y: padTop + (h - padTop - padBottom - size) / 2,
      size,
      w,
      h,
    };
  }

  _getImage(key) {
    if (this.images[key]) return this.images[key];
    const img = new Image();
    img.src = `/maps/${key}.png`;
    img.loaded = false;
    img.failed = false;
    img.onload = () => { img.loaded = true; };
    img.onerror = () => { img.failed = true; };
    this.images[key] = img;
    return img;
  }

  ensureFallbackBounds(demo) {
    if (!demo || !demo.map_name || this.mapData[demo.map_name]) return;
    if (this.fallbackBounds[demo.map_name]) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const r of demo.rounds || []) {
      for (const fr of r.frames || []) {
        for (const p of fr[1] || []) {
          if (p[6] !== 1) continue;
          if (p[1] < minX) minX = p[1];
          if (p[1] > maxX) maxX = p[1];
          if (p[2] < minY) minY = p[2];
          if (p[2] > maxY) maxY = p[2];
        }
      }
    }
    if (isFinite(minX) && maxX > minX && maxY > minY) {
      const span = Math.max(maxX - minX, maxY - minY) * 1.18;
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2;
      this.fallbackBounds[demo.map_name] = {
        pos_x: cx - span / 2,
        pos_y: cy + span / 2,
        scale: span / 1024,
      };
    }
  }

  worldToScreen(wx, wy, mapName) {
    const cfg = this.mapData[mapName] || this.fallbackBounds[mapName];
    if (!cfg) return null;
    const rx = (wx - cfg.pos_x) / cfg.scale;
    const ry = (cfg.pos_y - wy) / cfg.scale;
    const sx = this.viewRect.x + (rx / 1024) * this.viewRect.size;
    const sy = this.viewRect.y + (ry / 1024) * this.viewRect.size;
    return { sx, sy };
  }

  _chooseMapImage(mapName, focusZ) {
    const cfg = this.mapData[mapName];
    const hasLower = cfg && cfg.lower_level_max_units > -100000;
    let useLower = false;
    if (hasLower) {
      if (this.levelMode === 'lower') useLower = true;
      else if (this.levelMode === 'auto' && focusZ !== null && focusZ !== undefined) {
        useLower = focusZ <= cfg.lower_level_max_units;
      }
    }
    const primary = this._getImage(useLower ? `${mapName}_lower` : mapName);
    if (primary.failed) return this._getImage(mapName);
    return primary;
  }

  _drawMapBackground(mapName, focusZ) {
    const ctx = this.ctx;
    const { w, h, x, y, size } = this.viewRect;
    ctx.clearRect(0, 0, w, h);

    // Subtle holographic tactical grid
    ctx.save();
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.045)';
    ctx.lineWidth = 1;
    const step = 36;
    for (let gx = 0; gx < w; gx += step) {
      ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, h); ctx.stroke();
    }
    for (let gy = 0; gy < h; gy += step) {
      ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(w, gy); ctx.stroke();
    }
    ctx.restore();

    if (!mapName) return false;
    const img = this._chooseMapImage(mapName, focusZ);
    if (img && img.loaded) {
      ctx.drawImage(img, x, y, size, size);
      return true;
    }
    if (img && img.failed) {
      ctx.fillStyle = 'rgba(148, 163, 184, 0.72)';
      ctx.font = '12px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(`未收录 ${mapName} 底图，已自动启用坐标投影`, w / 2, y + 20);
      return false;
    }
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(`正在加载地图 ${mapName}...`, w / 2, h / 2);
    return false;
  }

  static lerpAngleDeg(a, b, t) {
    const diff = ((((b - a) % 360) + 540) % 360) - 180;
    return a + diff * t;
  }

  renderReplay(state) {
    const { demo, round, currentTick, focusSteamId, focusLineup, options } = state;
    if (!demo || !round) {
      this._drawMapBackground(null, null);
      this.lastRenderedPlayers = [];
      return;
    }
    this.ensureFallbackBounds(demo);

    const frames = round.frames || [];
    if (!frames.length) return;

    // Binary search for bracketing frames
    let lo = 0;
    let hi = frames.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (frames[mid][0] <= currentTick) lo = mid;
      else hi = mid - 1;
    }
    const f0 = frames[lo];
    const f1 = frames[Math.min(lo + 1, frames.length - 1)];
    const span = Math.max(1, f1[0] - f0[0]);
    const alpha = f1[0] === f0[0] ? 0 : Math.max(0, Math.min(1, (currentTick - f0[0]) / span));

    // Build player lookup by slot
    const pMeta = {};
    for (const p of round.players) pMeta[p.slot] = p;

    const f1Map = new Map();
    for (const row of f1[1]) f1Map.set(row[0], row);

    // Determine focus player's Z for auto lower-level switching
    let focusZ = null;
    const interpPlayers = [];
    for (const r0 of f0[1]) {
      const slot = r0[0];
      const meta = pMeta[slot];
      if (!meta) continue;
      const r1 = f1Map.get(slot) || r0;
      const alive = r0[6] === 1;
      const x = alive ? r0[1] + (r1[1] - r0[1]) * alpha : r0[1];
      const y = alive ? r0[2] + (r1[2] - r0[2]) * alpha : r0[2];
      const z = alive ? r0[3] + (r1[3] - r0[3]) * alpha : r0[3];
      const yaw = alive ? TacticalRadar.lerpAngleDeg(r0[4], r1[4], alpha) : r0[4];

      if (focusSteamId && meta.steamid === focusSteamId) {
        focusZ = z;
      }

      interpPlayers.push({
        slot,
        steamid: meta.steamid,
        name: meta.name,
        team: meta.team,
        x, y, z, yaw,
        hp: r0[5],
        alive,
        weapon: r0[7],
        walk: r0[8] === 1,
        defuser: r0[9] === 1,
        armor: r0[10],
      });
    }

    const mapName = demo.map_name;
    this._drawMapBackground(mapName, focusZ);
    const ctx = this.ctx;

    // 1. Recent movement trails (last ~4.5s)
    if (options.showTrail) {
      const trailStartTick = currentTick - 64 * 4.5;
      const trailBySlot = new Map();
      for (let i = Math.max(0, lo - 75); i <= lo; i++) {
        const fr = frames[i];
        if (fr[0] < trailStartTick) continue;
        for (const pr of fr[1]) {
          if (pr[6] !== 1) continue;
          let arr = trailBySlot.get(pr[0]);
          if (!arr) {
            arr = [];
            trailBySlot.set(pr[0], arr);
          }
          arr.push(pr);
        }
      }
      for (const [slot, pts] of trailBySlot.entries()) {
        if (pts.length < 2) continue;
        const meta = pMeta[slot];
        if (!meta) continue;
        const isFocus = focusSteamId && meta.steamid === focusSteamId;
        ctx.save();
        ctx.beginPath();
        let started = false;
        for (const pt of pts) {
          const sp = this.worldToScreen(pt[1], pt[2], mapName);
          if (!sp) continue;
          if (!started) {
            ctx.moveTo(sp.sx, sp.sy);
            started = true;
          } else {
            ctx.lineTo(sp.sx, sp.sy);
          }
        }
        ctx.strokeStyle = isFocus
          ? 'rgba(251, 191, 36, 0.92)'
          : meta.team === 'CT'
            ? 'rgba(59, 130, 246, 0.42)'
            : 'rgba(245, 158, 11, 0.42)';
        ctx.lineWidth = isFocus ? 3 : 1.7;
        ctx.stroke();
        ctx.restore();
      }
    }

    // 2. In-flight grenades & selected lineup preview (from round.lineups)
    const nadeStyleMap = {
      smoke: { stroke: '#e2e8f0', fill: 'rgba(203, 213, 225, 0.56)', badge: '烟', text: '#0f172a' },
      flash: { stroke: '#fef08a', fill: 'rgba(254, 249, 195, 0.78)', badge: '闪', text: '#854d0e' },
      molotov: { stroke: '#fb923c', fill: 'rgba(239, 68, 68, 0.42)', badge: '火', text: '#fff7ed' },
      he: { stroke: '#fb7185', fill: 'rgba(244, 63, 94, 0.45)', badge: '雷', text: '#fff1f2' },
    };

    if (options.showNades && round.lineups) {
      for (const lu of round.lineups) {
        const isPicked = focusLineup && focusLineup.tick === lu.tick && focusLineup.steamid === lu.steamid;
        const detTick = lu.det_tick || (lu.tick + 64 * 1.8);
        const inFlight = currentTick >= lu.tick && currentTick < detTick;
        if (!inFlight && !isPicked) continue;

        const pStart = this.worldToScreen(lu.x, lu.y, mapName);
        const hasDet = lu.det_x !== undefined && lu.det_y !== undefined;
        const pEnd = hasDet ? this.worldToScreen(lu.det_x, lu.det_y, mapName) : null;
        const st = nadeStyleMap[lu.kind] || nadeStyleMap.smoke;

        if (pStart && pEnd) {
          ctx.save();
          // Full dashed arc/line preview
          ctx.setLineDash([5, 4]);
          ctx.strokeStyle = isPicked ? '#fde047' : st.stroke;
          ctx.globalAlpha = isPicked ? 0.9 : 0.65;
          ctx.lineWidth = isPicked ? 2.4 : 1.7;
          ctx.beginPath();
          ctx.moveTo(pStart.sx, pStart.sy);
          ctx.lineTo(pEnd.sx, pEnd.sy);
          ctx.stroke();
          ctx.setLineDash([]);

          // Target landing crosshair dot
          ctx.globalAlpha = isPicked ? 0.95 : 0.7;
          ctx.strokeStyle = isPicked ? '#fde047' : st.stroke;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.arc(pEnd.sx, pEnd.sy, isPicked ? 9 : 6, 0, Math.PI * 2);
          ctx.stroke();

          // Moving projectile dot while in flight
          if (inFlight) {
            const prog = Math.max(0, Math.min(1, (currentTick - lu.tick) / Math.max(1, detTick - lu.tick)));
            const cx = pStart.sx + (pEnd.sx - pStart.sx) * prog;
            const cy = pStart.sy + (pEnd.sy - pStart.sy) * prog;
            ctx.globalAlpha = 1;
            ctx.fillStyle = st.stroke;
            ctx.shadowColor = st.stroke;
            ctx.shadowBlur = 8;
            ctx.beginPath();
            ctx.arc(cx, cy, 5, 0, Math.PI * 2);
            ctx.fill();
            ctx.shadowBlur = 0;
            ctx.strokeStyle = '#0f172a';
            ctx.lineWidth = 1.4;
            ctx.stroke();
          }
          ctx.restore();
        }
      }
    }

    // 2b. Detonated / active grenades (smoke cloud, molotov fire, flash starburst, HE blast)
    if (options.showNades && round.grenades) {
      for (const g of round.grenades) {
        const displayEnd = (g.kind === 'flash' || g.kind === 'he')
          ? Math.max(g.end_tick, g.tick + Math.round(64 * 2.8))
          : g.end_tick;
        if (currentTick < g.tick || currentTick > displayEnd) continue;
        const sp = this.worldToScreen(g.x, g.y, mapName);
        if (!sp) continue;
        const progress = (currentTick - g.tick) / Math.max(1, displayEnd - g.tick);
        const scaleUnit = this.viewRect.size / 1024;
        ctx.save();

        if (g.kind === 'smoke') {
          const radius = Math.max(18, scaleUnit * 36);
          const fade = progress > 0.88 ? (1 - progress) / 0.12 : 1;
          ctx.fillStyle = `rgba(226, 232, 240, ${0.56 * fade})`;
          ctx.strokeStyle = `rgba(248, 250, 252, ${0.92 * fade})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, radius, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();

          // Remaining time arc + badge
          ctx.strokeStyle = `rgba(56, 189, 248, ${0.95 * fade})`;
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, radius + 3, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * (1 - progress));
          ctx.stroke();

          ctx.fillStyle = `rgba(15, 23, 42, ${0.9 * fade})`;
          ctx.font = 'bold 11px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('烟', sp.sx, sp.sy + 4);
        } else if (g.kind === 'molotov') {
          const radius = Math.max(16, scaleUnit * 32);
          const pulse = 1 + 0.08 * Math.sin(currentTick * 0.25);
          ctx.fillStyle = 'rgba(239, 68, 68, 0.42)';
          ctx.strokeStyle = 'rgba(251, 146, 60, 0.96)';
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, radius * pulse, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = '#fff7ed';
          ctx.font = 'bold 11px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('火', sp.sx, sp.sy + 4);
        } else if (g.kind === 'flash') {
          const fade = 1 - progress;
          const burstR = Math.max(12, scaleUnit * (14 + Math.min(1, progress * 3) * 26));
          // Outer bright ring
          ctx.fillStyle = `rgba(254, 249, 195, ${0.55 * fade})`;
          ctx.strokeStyle = `rgba(250, 204, 21, ${0.98 * fade})`;
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, burstR, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();

          // 8-ray starburst
          ctx.strokeStyle = `rgba(255, 255, 255, ${0.95 * fade})`;
          ctx.lineWidth = 1.8;
          for (let a = 0; a < 8; a++) {
            const ang = (a * Math.PI) / 4;
            ctx.beginPath();
            ctx.moveTo(sp.sx + Math.cos(ang) * 5, sp.sy + Math.sin(ang) * 5);
            ctx.lineTo(sp.sx + Math.cos(ang) * (burstR + 5), sp.sy + Math.sin(ang) * (burstR + 5));
            ctx.stroke();
          }
          ctx.fillStyle = `rgba(113, 63, 18, ${Math.min(1, fade * 1.4)})`;
          ctx.font = 'bold 11px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('闪', sp.sx, sp.sy + 4);
        } else if (g.kind === 'he') {
          const fade = 1 - progress;
          const blastR = Math.max(14, scaleUnit * (14 + Math.min(1, progress * 3) * 30));
          ctx.fillStyle = `rgba(244, 63, 94, ${0.38 * fade})`;
          ctx.strokeStyle = `rgba(244, 63, 94, ${0.96 * fade})`;
          ctx.lineWidth = 2.6;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, blastR, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = `rgba(255, 241, 242, ${Math.min(1, fade * 1.4)})`;
          ctx.font = 'bold 11px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('雷', sp.sx, sp.sy + 4);
        }
        ctx.restore();
      }
    }

    // 3. Bomb planted marker
    if (round.bomb) {
      const planted = round.bomb.find((b) => b.type === 'planted' && currentTick >= b.tick);
      const defused = round.bomb.find((b) => b.type === 'defused' && currentTick >= b.tick);
      if (planted && !defused) {
        const sp = this.worldToScreen(planted.x, planted.y, mapName);
        if (sp) {
          const pulse = 1 + 0.3 * Math.sin(currentTick * 0.12);
          ctx.save();
          ctx.strokeStyle = '#ef4444';
          ctx.fillStyle = 'rgba(239, 68, 68, 0.25)';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(sp.sx, sp.sy, 11 * pulse, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = '#fef08a';
          ctx.font = 'bold 10px sans-serif';
          ctx.textAlign = 'center';
          ctx.fillText('C4', sp.sx, sp.sy + 3.5);
          ctx.restore();
        }
      }
    }

    // 4. Recent kill lines (within 2.5 seconds after kill)
    if (round.kills) {
      for (const k of round.kills) {
        if (currentTick >= k.tick && currentTick <= k.tick + 64 * 2.5) {
          const p1 = this.worldToScreen(k.ax, k.ay, mapName);
          const p2 = this.worldToScreen(k.vx, k.vy, mapName);
          if (p1 && p2) {
            const fade = 1 - (currentTick - k.tick) / (64 * 2.5);
            ctx.save();
            ctx.strokeStyle = k.headshot
              ? `rgba(244, 63, 94, ${0.95 * fade})`
              : `rgba(251, 146, 60, ${0.85 * fade})`;
            ctx.lineWidth = k.headshot ? 2.4 : 1.6;
            ctx.setLineDash([5, 4]);
            ctx.beginPath();
            ctx.moveTo(p1.sx, p1.sy);
            ctx.lineTo(p2.sx, p2.sy);
            ctx.stroke();
            ctx.restore();
          }
        }
      }
    }

    // 5. Players (dead crosses first, then alive players on top)
    this.lastRenderedPlayers = [];
    const sortedPlayers = [...interpPlayers].sort((a, b) => Number(a.alive) - Number(b.alive));

    for (const p of sortedPlayers) {
      const sp = this.worldToScreen(p.x, p.y, mapName);
      if (!sp) continue;

      const isFocus = focusSteamId && p.steamid === focusSteamId;
      const color = p.team === 'CT' ? '#3b82f6' : '#f59e0b';

      if (!p.alive) {
        ctx.save();
        ctx.strokeStyle = p.team === 'CT' ? 'rgba(59, 130, 246, 0.55)' : 'rgba(245, 158, 11, 0.55)';
        ctx.lineWidth = 2;
        const r = 4.5;
        ctx.beginPath();
        ctx.moveTo(sp.sx - r, sp.sy - r);
        ctx.lineTo(sp.sx + r, sp.sy + r);
        ctx.moveTo(sp.sx + r, sp.sy - r);
        ctx.lineTo(sp.sx - r, sp.sy + r);
        ctx.stroke();
        ctx.restore();
        continue;
      }

      this.lastRenderedPlayers.push({ ...p, sx: sp.sx, sy: sp.sy });

      // FOV cone (note: in CS2 radar, world +Y is screen -Y, so screen angle = -yaw)
      if (options.showFov) {
        const rad = (-p.yaw * Math.PI) / 180;
        const fovLen = isFocus ? 78 : 42;
        const halfSpread = isFocus ? 0.34 : 0.30;
        ctx.save();
        ctx.beginPath();
        ctx.moveTo(sp.sx, sp.sy);
        ctx.arc(sp.sx, sp.sy, fovLen, rad - halfSpread, rad + halfSpread);
        ctx.closePath();
        ctx.fillStyle = isFocus
          ? 'rgba(251, 191, 36, 0.30)'
          : p.team === 'CT'
            ? 'rgba(59, 130, 246, 0.18)'
            : 'rgba(245, 158, 11, 0.18)';
        ctx.fill();

        // Center aim line for focused player
        if (isFocus) {
          ctx.beginPath();
          ctx.moveTo(sp.sx, sp.sy);
          ctx.lineTo(sp.sx + Math.cos(rad) * (fovLen + 26), sp.sy + Math.sin(rad) * (fovLen + 26));
          ctx.strokeStyle = 'rgba(251, 191, 36, 0.9)';
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
        ctx.restore();
      }

      // Focus halo
      const radius = isFocus ? 8.5 : 7;
      if (isFocus) {
        ctx.save();
        ctx.beginPath();
        ctx.arc(sp.sx, sp.sy, radius + 4.5, 0, Math.PI * 2);
        ctx.strokeStyle = '#fbbf24';
        ctx.lineWidth = 2.2;
        ctx.stroke();
        ctx.restore();
      }

      // Player body circle + HP arc ring
      ctx.save();
      ctx.shadowColor = isFocus ? 'rgba(251, 191, 36, 0.55)' : 'rgba(0, 0, 0, 0.6)';
      ctx.shadowBlur = isFocus ? 10 : 5;
      ctx.beginPath();
      ctx.arc(sp.sx, sp.sy, radius, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.strokeStyle = 'rgba(255,255,255,0.28)';
      ctx.lineWidth = 2;
      ctx.stroke();

      // HP ring arc
      const hpRatio = Math.max(0, Math.min(1, p.hp / 100));
      if (hpRatio > 0) {
        ctx.beginPath();
        ctx.arc(sp.sx, sp.sy, radius + 0.5, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * hpRatio);
        ctx.strokeStyle = hpRatio > 0.35 ? '#ffffff' : '#f43f5e';
        ctx.lineWidth = 2;
        ctx.stroke();
      }

      // Crisp CS2 broadcast-style solid directional pointer triangle outside player circle
      const rad = (-p.yaw * Math.PI) / 180;
      const tipDist = radius + 7.5;
      const baseDist = radius + 1.5;
      const spread = 0.42;
      ctx.beginPath();
      ctx.moveTo(sp.sx + Math.cos(rad) * tipDist, sp.sy + Math.sin(rad) * tipDist);
      ctx.lineTo(sp.sx + Math.cos(rad - spread) * baseDist, sp.sy + Math.sin(rad - spread) * baseDist);
      ctx.lineTo(sp.sx + Math.cos(rad + spread) * baseDist, sp.sy + Math.sin(rad + spread) * baseDist);
      ctx.closePath();
      ctx.fillStyle = isFocus ? '#fde047' : '#ffffff';
      ctx.fill();
      ctx.strokeStyle = 'rgba(15, 23, 42, 0.85)';
      ctx.lineWidth = 1;
      ctx.stroke();

      // Name label
      if (options.showNames || isFocus) {
        const label = p.name.length > 10 ? p.name.slice(0, 10) + '…' : p.name;
        ctx.font = isFocus ? 'bold 11px sans-serif' : '10px sans-serif';
        ctx.textAlign = 'center';
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = 'rgba(15, 23, 42, 0.78)';
        ctx.fillRect(sp.sx - tw / 2 - 4, sp.sy - radius - 17, tw + 8, 14);
        ctx.fillStyle = isFocus ? '#fde047' : '#f8fafc';
        ctx.fillText(label, sp.sx, sp.sy - radius - 6);
      }
      ctx.restore();
    }
  }

  renderRouteOverlay(state) {
    const { mapName, paths, nades, maxSec, focusSteamId, soloPlayer, showNades } = state;
    this.lastRenderedPlayers = [];
    this._drawMapBackground(mapName, null);
    if (!mapName) return;

    const ctx = this.ctx;
    const scaleUnit = this.viewRect.size / 1024;

    // 1. Render utilities (smoke / molotov / flash / HE) thrown up to maxSec
    if (showNades && nades && nades.length) {
      for (const g of nades) {
        const detSec = g.sec !== undefined ? g.sec : 0;
        const throwSec = g.throw_sec !== undefined ? g.throw_sec : Math.max(0, detSec - 1.5);
        if (maxSec < throwSec) continue;

        const sp = this.worldToScreen(g.x, g.y, mapName);
        if (!sp) continue;

        // Draw throw line from thrower position to detonation point
        if (g.throw_x !== undefined && g.throw_y !== undefined) {
          const p0 = this.worldToScreen(g.throw_x, g.throw_y, mapName);
          if (p0) {
            ctx.save();
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle =
              g.kind === 'molotov' ? 'rgba(251, 146, 60, 0.72)'
                : g.kind === 'smoke' ? 'rgba(226, 232, 240, 0.65)'
                  : g.kind === 'he' ? 'rgba(244, 63, 94, 0.72)'
                    : 'rgba(250, 204, 21, 0.72)';
            ctx.lineWidth = 1.6;
            ctx.beginPath();
            ctx.moveTo(p0.sx, p0.sy);
            ctx.lineTo(sp.sx, sp.sy);
            ctx.stroke();
            ctx.restore();
          }
        }

        if (maxSec < detSec) continue;

        ctx.save();
        if (g.kind === 'smoke') {
          const r = Math.max(14, scaleUnit * 30);
          ctx.fillStyle = 'rgba(226, 232, 240, 0.36)';
          ctx.strokeStyle = 'rgba(248, 250, 252, 0.85)';
          ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.arc(sp.sx, sp.sy, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.fillStyle = '#0f172a'; ctx.font = 'bold 10px sans-serif'; ctx.textAlign = 'center';
          ctx.fillText('烟', sp.sx, sp.sy + 3.5);
        } else if (g.kind === 'molotov') {
          const r = Math.max(13, scaleUnit * 28);
          ctx.fillStyle = 'rgba(239, 68, 68, 0.36)';
          ctx.strokeStyle = 'rgba(251, 146, 60, 0.95)';
          ctx.lineWidth = 1.8;
          ctx.beginPath(); ctx.arc(sp.sx, sp.sy, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.fillStyle = '#fff7ed'; ctx.font = 'bold 10px sans-serif'; ctx.textAlign = 'center';
          ctx.fillText('火', sp.sx, sp.sy + 3.5);
        } else if (g.kind === 'he') {
          const r = Math.max(11, scaleUnit * 22);
          ctx.fillStyle = 'rgba(244, 63, 94, 0.28)';
          ctx.strokeStyle = 'rgba(244, 63, 94, 0.92)';
          ctx.lineWidth = 1.8;
          ctx.beginPath(); ctx.arc(sp.sx, sp.sy, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.fillStyle = '#fff1f2'; ctx.font = 'bold 10px sans-serif'; ctx.textAlign = 'center';
          ctx.fillText('雷', sp.sx, sp.sy + 3.5);
        } else if (g.kind === 'flash') {
          const r = Math.max(9, scaleUnit * 16);
          ctx.fillStyle = 'rgba(254, 249, 195, 0.42)';
          ctx.strokeStyle = 'rgba(250, 204, 21, 0.92)';
          ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.arc(sp.sx, sp.sy, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.fillStyle = '#854d0e'; ctx.font = 'bold 10px sans-serif'; ctx.textAlign = 'center';
          ctx.fillText('闪', sp.sx, sp.sy + 3.5);
        }
        ctx.restore();
      }
    }

    if (!paths || !paths.length) return;

    const soloPalette = ['#fbbf24', '#38bdf8', '#fb7185', '#4ade80', '#c084fc', '#f97316', '#2dd4bf', '#facc15'];
    const pendingLabels = [];

    paths.forEach((item, idx) => {
      const raw = item.points || [];
      if (raw.length < 2) return;

      // Collect points up to maxSec + smooth interpolated head point & real yaw at exact maxSec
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
      if (pts.length < 2) return;

      const isFocus = focusSteamId && item.steamid === focusSteamId;
      const baseColor = item.team === 'CT' ? '59, 130, 246' : '245, 158, 11';
      const alpha = soloPlayer ? 0.9 : (focusSteamId ? (isFocus ? 0.92 : 0.12) : 0.55);
      const strokeColor = soloPlayer
        ? soloPalette[idx % soloPalette.length]
        : (isFocus ? `rgba(251, 191, 36, ${alpha})` : `rgba(${baseColor}, ${alpha})`);

      ctx.save();
      ctx.beginPath();
      let started = false;
      let lastSp = null;
      let prevSp = null;
      for (const pt of pts) {
        const sp = this.worldToScreen(pt[0], pt[1], mapName);
        if (!sp) continue;
        if (!started) {
          ctx.moveTo(sp.sx, sp.sy);
          started = true;
        } else {
          ctx.lineTo(sp.sx, sp.sy);
        }
        prevSp = lastSp;
        lastSp = sp;
      }

      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = (soloPlayer || isFocus) ? 3.0 : 2.1;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (soloPlayer || isFocus) {
        ctx.shadowColor = strokeColor;
        ctx.shadowBlur = 8;
      }
      ctx.stroke();
      ctx.shadowBlur = 0;

      // Draw endpoint dot + REAL player aim FOV cone & directional pointer (using real yaw!)
      if (lastSp) {
        const lastPt = pts[pts.length - 1];
        const hasRealYaw = lastPt && lastPt.length >= 5 && typeof lastPt[4] === 'number';
        const aimRad = hasRealYaw
          ? (-lastPt[4] * Math.PI) / 180
          : (prevSp ? Math.atan2(lastSp.sy - prevSp.sy, lastSp.sx - prevSp.sx) : null);

        const endColor = soloPlayer ? strokeColor : (isFocus ? '#fbbf24' : `rgba(${baseColor}, ${Math.min(1, alpha + 0.35)})`);

        // Real aim FOV cone at endpoint
        if (aimRad !== null) {
          const coneLen = (soloPlayer || isFocus) ? 32 : 20;
          ctx.beginPath();
          ctx.moveTo(lastSp.sx, lastSp.sy);
          ctx.arc(lastSp.sx, lastSp.sy, coneLen, aimRad - 0.32, aimRad + 0.32);
          ctx.closePath();
          ctx.fillStyle = soloPlayer ? 'rgba(255, 255, 255, 0.16)' : `rgba(${baseColor}, 0.20)`;
          ctx.fill();
        }

        // Endpoint circle
        const rDot = (soloPlayer || isFocus) ? 5 : 3.8;
        ctx.fillStyle = endColor;
        ctx.beginPath();
        ctx.arc(lastSp.sx, lastSp.sy, rDot, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.3;
        ctx.stroke();

        // Crisp solid aim direction triangle pointing along real player yaw
        if (aimRad !== null) {
          const tip = rDot + 6.5;
          const base = rDot + 1;
          ctx.beginPath();
          ctx.moveTo(lastSp.sx + Math.cos(aimRad) * tip, lastSp.sy + Math.sin(aimRad) * tip);
          ctx.lineTo(lastSp.sx + Math.cos(aimRad - 0.45) * base, lastSp.sy + Math.sin(aimRad - 0.45) * base);
          ctx.lineTo(lastSp.sx + Math.cos(aimRad + 0.45) * base, lastSp.sy + Math.sin(aimRad + 0.45) * base);
          ctx.closePath();
          ctx.fillStyle = '#ffffff';
          ctx.fill();
        }

        if (soloPlayer) {
          pendingLabels.push({
            ax: lastSp.sx,
            ay: lastSp.sy,
            tag: `R${item.round}${item.econLabel ? '·' + item.econLabel : ''}`,
            color: strokeColor,
          });
        }
      }
      ctx.restore();
    });

    // 2. Anti-overlap round badge placement for solo player mode
    if (pendingLabels.length) {
      ctx.save();
      ctx.font = 'bold 10px sans-serif';
      ctx.textAlign = 'center';
      const placed = [];
      const offsets = [
        [0, -16], [0, 18], [44, -14], [-44, -14], [44, 16], [-44, 16],
        [0, -34], [0, 36], [62, 0], [-62, 0], [44, -32], [-44, -32],
      ];
      const overlaps = (r1, r2) => !(r1.x + r1.w + 3 < r2.x || r2.x + r2.w + 3 < r1.x || r1.y + r1.h + 3 < r2.y || r2.y + r2.h + 3 < r1.y);

      for (const lbl of pendingLabels) {
        const tw = ctx.measureText(lbl.tag).width;
        const bw = tw + 8;
        const bh = 15;
        let chosen = null;
        for (const [dx, dy] of offsets) {
          const cx = lbl.ax + dx;
          const cy = lbl.ay + dy;
          const rect = { x: cx - bw / 2, y: cy - bh / 2, w: bw, h: bh, cx, cy };
          if (!placed.some((p) => overlaps(rect, p))) {
            chosen = rect;
            break;
          }
        }
        if (!chosen) {
          const cx = lbl.ax;
          const cy = lbl.ay - 16 - placed.length * 16;
          chosen = { x: cx - bw / 2, y: cy - bh / 2, w: bw, h: bh, cx, cy };
        }
        placed.push(chosen);

        // Draw subtle leader line if shifted away from anchor
        if (Math.hypot(chosen.cx - lbl.ax, chosen.cy - lbl.ay) > 22) {
          ctx.strokeStyle = 'rgba(226, 232, 240, 0.45)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(lbl.ax, lbl.ay);
          ctx.lineTo(chosen.cx, chosen.cy);
          ctx.stroke();
        }
        ctx.fillStyle = 'rgba(15, 23, 42, 0.88)';
        ctx.fillRect(chosen.x, chosen.y, chosen.w, chosen.h);
        ctx.strokeStyle = lbl.color;
        ctx.lineWidth = 1;
        ctx.strokeRect(chosen.x, chosen.y, chosen.w, chosen.h);
        ctx.fillStyle = lbl.color;
        ctx.fillText(lbl.tag, chosen.cx, chosen.cy + 3.5);
      }
      ctx.restore();
    }
  }
}

window.TacticalRadar = TacticalRadar;
