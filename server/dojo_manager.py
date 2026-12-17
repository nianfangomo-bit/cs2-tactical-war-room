import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


NADE_GIVE_MAP = {
    "smoke": ("weapon_smokegrenade", "slot8", "烟雾弹", "SMOKE"),
    "flash": ("weapon_flashbang", "slot7", "闪光弹", "FLASH"),
    "he": ("weapon_hegrenade", "slot6", "高爆手雷", "HE"),
    "molotov": ("weapon_molotov", "slot10", "燃烧瓶", "MOLOTOV"),
}

GETPOS_RE = re.compile(
    r"setpos\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*;\s*"
    r"setang\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)"
)


def parse_getpos_output(text: str) -> Optional[Dict[str, float]]:
    """Parse CS2 console `getpos` output: `setpos X Y Z;setang P Y R`."""
    if not text:
        return None
    matches = list(GETPOS_RE.finditer(text))
    if not matches:
        return None
    m = matches[-1]
    return {
        "x": float(m.group(1)),
        "y": float(m.group(2)),
        "z": float(m.group(3)),
        "pitch": float(m.group(4)),
        "yaw": float(m.group(5)),
        "roll": float(m.group(6)),
    }


def angle_diff_deg(a: float, b: float) -> float:
    return abs((((a - b) % 360.0) + 540.0) % 360.0 - 180.0)


def compute_lineup_errors(
    live: Dict[str, float],
    target: Dict[str, Any],
    pos_tol: float = 28.0,
    ang_tol: float = 2.4,
) -> Dict[str, Any]:
    tx = float(target.get("x", 0.0))
    ty = float(target.get("y", 0.0))
    tz = float(target.get("z", 0.0))
    tp = float(target.get("pitch", 0.0))
    tyaw = float(target.get("yaw", 0.0))

    dx = live["x"] - tx
    dy = live["y"] - ty
    dz = live["z"] - tz
    # Note: CS2 getpos returns eye Z (+64u above feet) whereas demo player Z is feet Z.
    # Use horizontal 2D distance for stand spot precision and allow vertical offset for eye height.
    pos_err_2d = round(math.hypot(dx, dy), 1)
    dz_feet = abs(dz)
    dz_eye = abs(dz - 64.0)
    z_err = round(min(dz_feet, dz_eye), 1)

    pitch_err = round(abs(live["pitch"] - tp), 2)
    yaw_err = round(angle_diff_deg(live["yaw"], tyaw), 2)
    aim_err = round(math.hypot(pitch_err, yaw_err), 2)

    pos_ok = pos_err_2d <= pos_tol and z_err <= 45.0
    aim_ok = pitch_err <= ang_tol and yaw_err <= ang_tol
    return {
        "live": live,
        "pos_error_u": pos_err_2d,
        "z_error_u": z_err,
        "pitch_error_deg": pitch_err,
        "yaw_error_deg": yaw_err,
        "aim_error_deg": aim_err,
        "pos_ok": pos_ok,
        "aim_ok": aim_ok,
        "ready": pos_ok and aim_ok,
    }


class UtilityLibraryStore:
    """Persistent personal utility accumulation library (`data/utility_library.json`)."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "utility_library.json"
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        try:
            raw = json.loads(self.db_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def _save_locked(self):
        tmp = self.db_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.db_path)

    def list_items(self, map_filter: str = "ALL", group_filter: str = "ALL") -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._items)
        if map_filter and map_filter != "ALL":
            items = [x for x in items if x.get("map_name") == map_filter]
        if group_filter and group_filter != "ALL":
            items = [x for x in items if x.get("group_tag", "") == group_filter]
        items.sort(key=lambda x: x.get("updated_at", x.get("created_at", 0)), reverse=True)
        return items

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for x in self._items:
                if x.get("id") == item_id:
                    return dict(x)
        return None

    def add_utility(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Add a utility to personal library, deduplicating near-identical throws on the same map."""
        map_name = str(payload.get("map_name", "de_mirage"))
        kind = str(payload.get("kind", "smoke"))
        _, _, default_cn, _ = NADE_GIVE_MAP.get(kind, NADE_GIVE_MAP["smoke"])
        kind_cn = str(payload.get("kind_cn") or default_cn)
        style = str(payload.get("style") or "站投")
        x = round(float(payload.get("x", 0.0)), 2)
        y = round(float(payload.get("y", 0.0)), 2)
        z = round(float(payload.get("z", 0.0)), 2)
        pitch = round(float(payload.get("pitch", 0.0)), 2)
        yaw = round(float(payload.get("yaw", 0.0)), 2)
        default_name = f"{map_name.replace('de_', '').upper()} · {kind_cn} ({style})"
        if payload.get("thrower"):
            default_name += f" · {str(payload['thrower'])[:10]}"
        name = str(payload.get("name") or "").strip() or default_name

        now = time.time()
        with self._lock:
            # Check for near-duplicate on same map + kind
            for i, cur in enumerate(self._items):
                if (
                    cur.get("map_name") == map_name
                    and cur.get("kind") == kind
                    and math.hypot(cur.get("x", 0) - x, cur.get("y", 0) - y) <= 18.0
                    and abs(cur.get("pitch", 0) - pitch) <= 2.8
                    and angle_diff_deg(cur.get("yaw", 0), yaw) <= 2.8
                ):
                    if payload.get("video_path"):
                        cur["video_path"] = payload["video_path"]
                    if payload.get("review_id"):
                        cur["review_id"] = payload["review_id"]
                    if payload.get("name"):
                        cur["name"] = name
                    if payload.get("trajectory"):
                        cur["trajectory"] = payload["trajectory"]
                    if payload.get("group_tag"):
                        cur["group_tag"] = str(payload["group_tag"]).strip()
                    if payload.get("role_tag"):
                        cur["role_tag"] = str(payload["role_tag"]).strip()
                    cur["updated_at"] = now
                    self._items[i] = cur
                    self._save_locked()
                    return {**cur, "_deduplicated": True}

            uid = uuid.uuid4().hex[:10]
            entry = {
                "id": uid,
                "name": name,
                "map_name": map_name,
                "kind": kind,
                "kind_cn": kind_cn,
                "team": str(payload.get("team", "")),
                "style": style,
                "thrower": str(payload.get("thrower", "")),
                "round_num": int(payload.get("round_num", 1)),
                "group_tag": str(payload.get("group_tag", "")).strip(),
                "role_tag": str(payload.get("role_tag", "")).strip(),
                "x": x,
                "y": y,
                "z": z,
                "pitch": pitch,
                "yaw": yaw,
                "det_x": payload.get("det_x"),
                "det_y": payload.get("det_y"),
                "det_z": payload.get("det_z"),
                "trajectory": payload.get("trajectory") or [],
                "video_path": str(payload.get("video_path", "")),
                "review_id": str(payload.get("review_id", "")),
                "guided_reps_done": 0,
                "mastery_reps_done": 0,
                "target_mastery_reps": int(payload.get("target_mastery_reps", 3)),
                "status": "new",
                "created_at": now,
                "created_at_str": time.strftime("%Y-%m-%d %H:%M"),
                "updated_at": now,
                "last_practiced_at": 0,
            }
            self._items.append(entry)
            self._save_locked()
            return dict(entry)

    def rename_utility(self, item_id: str, new_name: str) -> Optional[Dict[str, Any]]:
        clean = str(new_name or "").strip()
        if not clean:
            return None
        with self._lock:
            for x in self._items:
                if x.get("id") == item_id:
                    x["name"] = clean
                    x["updated_at"] = time.time()
                    self._save_locked()
                    return dict(x)
        return None

    def record_rep(self, item_id: str, stage: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for x in self._items:
                if x.get("id") == item_id:
                    if stage == "guided":
                        x["guided_reps_done"] = int(x.get("guided_reps_done", 0)) + 1
                    else:
                        x["mastery_reps_done"] = int(x.get("mastery_reps_done", 0)) + 1
                    target = max(1, int(x.get("target_mastery_reps", 3)))
                    if x["mastery_reps_done"] >= target:
                        x["status"] = "mastered"
                    else:
                        x["status"] = "practicing"
                    x["last_practiced_at"] = time.time()
                    x["updated_at"] = time.time()
                    self._save_locked()
                    return dict(x)
        return None

    def delete_utility(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [x for x in self._items if x.get("id") != item_id]
            if len(self._items) != before:
                self._save_locked()
                return True
        return False


class DojoPracticeManager:
    """
    Interactive CS2 Utility Practice Console (Dojo).
    Eliminates manual CFG imports:
      - Selects saved utilities from the personal library.
      - Automatically backs up player CFG, launches CS2 (-netconport 2121 -insecure -condebug),
        loads the map, and injects practice environment cvars directly over netcon.
      - Runs a guided -> blind-aim mastery progression loop:
          1. Guided stage: exact `setpos` + exact `setang` + auto-give grenade so user sees the lineup.
          2. Mastery stage: `setpos` + deliberately offset crosshair (+18° yaw / -6° pitch); live `getpos`
             polling verifies stand position & crosshair accuracy in real time until target reps are met.
    """

    def __init__(self, data_dir: Path, bridge, cfg_manager=None):
        self.library = UtilityLibraryStore(data_dir)
        self.bridge = bridge
        self.cfg_manager = cfg_manager
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._last_loaded_map = ""
        self._last_rep_ts = 0.0
        self._prev_had_nade = False
        self._session: Dict[str, Any] = self._empty_session()

    @staticmethod
    def _empty_session() -> Dict[str, Any]:
        return {
            "active": False,
            "launching": False,
            "cs2_ready": False,
            "map_name": "",
            "queue": [],
            "current_index": 0,
            "stage": "guided",  # "guided" | "mastery" | "completed"
            "guided_target": 2,
            "mastery_target": 3,
            "stage_reps": 0,
            "message": "就绪：从左侧勾选想练的道具，点击启动互动练习。",
            "error": "",
            "telemetry": None,
            "started_at": 0,
        }

    def get_session(self) -> Dict[str, Any]:
        with self._lock:
            st = dict(self._session)
            q = st.get("queue") or []
            idx = st.get("current_index", 0)
            st["current_utility"] = q[idx] if (0 <= idx < len(q)) else None
            st["netcon_connected"] = bool(self.bridge.get_status().get("netcon_connected"))
            return st

    def start_session(
        self,
        utility_ids: List[str],
        guided_target: int = 2,
        mastery_target: int = 3,
        auto_launch_cs2: bool = True,
    ) -> Dict[str, Any]:
        items: List[Dict[str, Any]] = []
        for uid in utility_ids:
            u = self.library.get_item(uid)
            if u:
                items.append(u)
        if not items:
            return {"ok": False, "error": "请先在道具库中勾选至少 1 颗道具"}

        # Stop any running monitor cleanly
        self.stop_session(silent=True)

        map_name = items[0]["map_name"]
        # Filter queue to same map so we load one cohesive map session
        same_map_items = [u for u in items if u["map_name"] == map_name]

        with self._lock:
            self._stop_event.clear()
            self._session = {
                "active": True,
                "launching": auto_launch_cs2,
                "cs2_ready": False,
                "map_name": map_name,
                "queue": same_map_items,
                "current_index": 0,
                "stage": "guided" if guided_target > 0 else "mastery",
                "guided_target": max(0, int(guided_target)),
                "mastery_target": max(1, int(mastery_target)),
                "stage_reps": 0,
                "message": f"正在准备 {map_name} 互动练习环境（共 {len(same_map_items)} 颗道具）...",
                "error": "",
                "telemetry": None,
                "started_at": time.time(),
            }

        t = threading.Thread(
            target=self._session_boot_and_monitor,
            args=(map_name, auto_launch_cs2),
            daemon=True,
        )
        self._worker_thread = t
        t.start()
        return {"ok": True, "session": self.get_session()}

    def _apply_practice_cvars(self):
        cmds = [
            "sv_cheats 1",
            "bot_kick",
            "mp_limitteams 0",
            "mp_autoteambalance 0",
            "mp_roundtime 60",
            "mp_roundtime_defuse 60",
            "mp_freezetime 0",
            "mp_maxmoney 60000",
            "mp_startmoney 60000",
            "mp_buytime 9999",
            "mp_buy_anywhere 1",
            "sv_infinite_ammo 1",
            "ammo_grenade_limit_total 5",
            "sv_grenade_trajectory_prac_pipreview 1",
            "sv_grenade_trajectory_prac_trailtime 6",
            "mp_warmup_end",
            'bind "n" "sv_rethrow_last_grenade"',
            'bind "F6" "echo [DOJO_CMD] reset_spot"',
            'bind "F7" "echo [DOJO_CMD] switch_stage"',
            'bind "F8" "echo [DOJO_CMD] next"',
            'bind "F9" "echo [DOJO_CMD] prev"',
            'bind "F10" "echo [DOJO_CMD] mark_rep"',
            'say_team "[练习台] 免切屏热键已绑定: F6归位 | F7引导/盲瞄 | F8下一颗 | F9上一颗 | F10计完成 | N重放"',
        ]
        self.bridge.send_commands(cmds, force=True)

    def _get_console_log_path(self) -> Optional[Path]:
        info = self.bridge.find_steam_and_cs2()
        csgo_dir = info.get("csgo_dir")
        if csgo_dir:
            p = Path(csgo_dir) / "console.log"
            if p.is_file():
                return p
        return None

    def _consume_hotkey_commands(self, text: str):
        """Parse `[DOJO_CMD] <action>` emitted by in-game F6..F10 binds and execute immediately."""
        if "[DOJO_CMD]" not in text:
            return
        valid_acts = ("reset_spot", "switch_stage", "next", "prev", "mark_rep", "lock_aim", "rethrow")
        for line in text.splitlines():
            if "[DOJO_CMD]" in line:
                act = line.split("[DOJO_CMD]", 1)[1].strip().split()[0] if line.split("[DOJO_CMD]", 1)[1].strip() else ""
                if act in valid_acts:
                    self.handle_action(act)
                    return

    def _teleport_to_current(self, lock_exact_aim: bool = True):
        with self._lock:
            q = self._session.get("queue") or []
            idx = self._session.get("current_index", 0)
            if not (0 <= idx < len(q)):
                return
            u = q[idx]
            stage = self._session.get("stage", "guided")
            reps = self._session.get("stage_reps", 0)
            target = self._session["guided_target"] if stage == "guided" else self._session["mastery_target"]

        weapon_give, slot_cmd, kind_cn, kind_en = NADE_GIVE_MAP.get(u.get("kind", "smoke"), NADE_GIVE_MAP["smoke"])
        x, y, z = float(u["x"]), float(u["y"]), float(u["z"])
        pitch, yaw = float(u["pitch"]), float(u["yaw"])

        if lock_exact_aim:
            ang_p, ang_y = pitch, yaw
            stage_note = f"引导 {reps + 1}/{max(1, target)} · 已锁准星，直接{u.get('style', '站投')}感受落点"
        else:
            # Deliberately offset aim so player must recall visual landmark & aim themselves!
            ang_p = max(-75.0, min(75.0, pitch - 7.5))
            ang_y = ((yaw + 22.0 + 180.0) % 360.0) - 180.0
            stage_note = f"盲瞄考核 {reps + 1}/{target} · 请自行找到瞄点（控制面板实时显示误差）"

        clean_name = str(u.get("name", kind_cn)).replace('"', "").replace(";", "")
        cmds = [
            f"setpos_exact {x:.2f} {y:.2f} {z:.2f}",
            f"setang {ang_p:.2f} {ang_y:.2f} 0.00",
            f"give {weapon_give}",
            f'say_team "[练习台 {idx + 1}/{len(q)}] {clean_name} ({u.get("style", "站投")}) | {stage_note}"',
            f'echo ">>> [Dojo {idx + 1}/{len(q)}] {kind_en} {clean_name} | {stage_note} <<<"',
        ]
        self.bridge.send_commands(cmds, force=True)
        # Allow 1 server tick for newly given grenade to enter inventory before equipping
        time.sleep(0.15)
        self.bridge.send_commands([f"use {weapon_give}", slot_cmd], force=True)
        with self._lock:
            self._session["message"] = f"{clean_name} — {stage_note}"

    def _session_boot_and_monitor(self, map_name: str, auto_launch_cs2: bool):
        try:
            # 1. Auto-backup native CFG before touching CS2
            if self.cfg_manager is not None:
                self.cfg_manager.backup_player_cfg(force=False)
            try:
                self.bridge.install_gsi_cfg()
            except Exception:
                pass

            # 2. Connect netcon or auto-launch CS2
            conn = self.bridge.connect_netcon()
            if not conn.get("netcon_connected"):
                if not auto_launch_cs2:
                    with self._lock:
                        self._session["launching"] = False
                        self._session["cs2_ready"] = False
                        self._session["message"] = "当前处于控制台预览模式（未连接 CS2）；可点击右侧按钮一键启动 CS2。"
                    return

                if self.bridge.is_cs2_running():
                    with self._lock:
                        self._session["launching"] = False
                        self._session["error"] = "检测到 CS2 已在运行但未开启 -netconport 2121。请先关闭当前 CS2 再重新点击启动。"
                    return

                with self._lock:
                    self._session["message"] = "正在自动启动 CS2（-insecure -netconport 2121）..."
                lres = self.bridge.launch_cs2_with_netcon()
                if not lres.get("ok"):
                    with self._lock:
                        self._session["launching"] = False
                        self._session["error"] = lres.get("error", "无法自动启动 CS2")
                    return

                for sec in range(1, 80):
                    if self._stop_event.is_set():
                        return
                    with self._lock:
                        self._session["message"] = f"正在等待 CS2 启动并建立控制台连接 ({sec}s)..."
                    time.sleep(1.0)
                    if self.bridge.connect_netcon().get("netcon_connected"):
                        break
                else:
                    with self._lock:
                        self._session["launching"] = False
                        self._session["error"] = "等待 CS2 启动超时，请确认 Steam 已登录。"
                    return

            # 3. Load map into local practice server (exit demo playback first if needed!)
            demo_check = self.bridge.send_and_read("demo_info", wait_sec=0.2).get("output", "")
            in_demo = bool(demo_check and "Not currently playing" not in demo_check)
            gsi = self.bridge.get_status().get("gsi_state") or {}
            cur_map = (gsi.get("map") or {}).get("name", "")
            status_txt = self.bridge.send_and_read("status", wait_sec=0.25).get("output", "")
            in_live_map = (not in_demo) and ("Server:  Running" in status_txt) and ("1 humans" in status_txt) and (cur_map == map_name or self._last_loaded_map == map_name)

            if not in_live_map:
                if in_demo:
                    with self._lock:
                        self._session["message"] = "正在退出 Demo 回放并准备跑图服..."
                    self.bridge.send_command("disconnect", force=True)
                    time.sleep(1.5)
                with self._lock:
                    self._session["message"] = f"正在自动加载练习地图 {map_name}..."
                self.bridge.send_command(f"map {map_name}", force=True)
                self._last_loaded_map = map_name
                for sec in range(1, 16):
                    if self._stop_event.is_set():
                        return
                    with self._lock:
                        self._session["message"] = f"正在载入 {map_name} 跑图服 ({sec}/15s)..."
                    time.sleep(1.0)
                    if sec >= 6:
                        st_probe = self.bridge.send_and_read("status", wait_sec=0.2).get("output", "")
                        if "Server:  Running" in st_probe and "1 humans" in st_probe:
                            break

            # 4. Auto-join team & spawn, inject practice cvars, then teleport cleanly to #1 utility
            with self._lock:
                first_u = (self._session.get("queue") or [{}])[0]
                start_stage = self._session["stage"]
            join_num = "3" if first_u.get("team") == "CT" else "2"
            self.bridge.send_commands(["sv_cheats 1", "bot_kick", f"jointeam {join_num} 1"], force=True)
            time.sleep(1.0)
            self._apply_practice_cvars()
            time.sleep(0.5)
            with self._lock:
                self._session["launching"] = False
                self._session["cs2_ready"] = True
            self._teleport_to_current(lock_exact_aim=(start_stage == "guided"))
            time.sleep(0.35)

            # 5. Live `getpos` telemetry + in-game F6..F10 hotkey listener loop
            con_log = self._get_console_log_path()
            con_offset = con_log.stat().st_size if (con_log and con_log.exists()) else 0

            while not self._stop_event.is_set():
                with self._lock:
                    if not self._session["active"] or self._session["stage"] == "completed":
                        break
                    q = self._session["queue"]
                    idx = self._session["current_index"]
                    u = q[idx] if (0 <= idx < len(q)) else None
                    cur_stage = self._session["stage"]

                if not u:
                    break

                # Check console.log tail for F6..F10 in-game hotkey presses
                if con_log is None:
                    con_log = self._get_console_log_path()
                    if con_log and con_log.exists():
                        con_offset = con_log.stat().st_size
                elif con_log.exists():
                    try:
                        sz = con_log.stat().st_size
                        if sz < con_offset:
                            con_offset = 0
                        if sz > con_offset:
                            with con_log.open("r", encoding="utf-8", errors="ignore") as f:
                                f.seek(con_offset)
                                delta = f.read(65536)
                                con_offset = f.tell()
                            if delta:
                                self._consume_hotkey_commands(delta)
                    except Exception:
                        pass

                raw = self.bridge.send_and_read("getpos", wait_sec=0.14)
                raw_txt = raw.get("output", "") if isinstance(raw, dict) else str(raw)
                # Also check direct netcon output for [DOJO_CMD] echoes (works even without -condebug!)
                if raw_txt and "[DOJO_CMD]" in raw_txt:
                    self._consume_hotkey_commands(raw_txt)
                live = parse_getpos_output(raw_txt)
                if live:
                    tel = compute_lineup_errors(live, u)
                    with self._lock:
                        self._session["telemetry"] = tel

                    # Optional auto throw detection via GSI active weapon switch when player is lined up
                    self._check_gsi_throw_trigger(tel, cur_stage)

                time.sleep(0.4)
        except Exception as e:
            with self._lock:
                self._session["launching"] = False
                self._session["error"] = str(e)

    def _check_gsi_throw_trigger(self, telemetry: Dict[str, Any], cur_stage: str):
        """Detect grenade release via GSI weapons snapshot when standing on spot & aimed accurately."""
        now = time.time()
        if now - self._last_rep_ts < 3.2:
            return
        gsi = self.bridge.get_status().get("gsi_state") or {}
        weapons = (gsi.get("player") or {}).get("weapons") or {}
        has_active_nade = any(
            isinstance(w, dict) and w.get("type") == "Grenade" and w.get("state") == "active"
            for w in weapons.values()
        )
        # Transition from holding active grenade -> just released it while lined up!
        if self._prev_had_nade and not has_active_nade and telemetry.get("ready"):
            self._last_rep_ts = now
            self._prev_had_nade = False
            self.advance_rep(auto_triggered=True)
            return
        self._prev_had_nade = has_active_nade

    def advance_rep(self, auto_triggered: bool = False) -> Dict[str, Any]:
        """Count 1 completed throw rep and advance guided -> mastery -> next utility."""
        with self._lock:
            if not self._session["active"]:
                return {"ok": False, "error": "当前没有进行中的练习"}
            q = self._session["queue"]
            idx = self._session["current_index"]
            if not (0 <= idx < len(q)):
                return {"ok": False, "error": "道具队列为空"}
            u = q[idx]
            stage = self._session["stage"]
            if stage == "completed":
                return {"ok": True, "session": self.get_session()}

            self._session["stage_reps"] += 1
            reps = self._session["stage_reps"]
            updated_u = self.library.record_rep(u["id"], stage)
            if updated_u:
                q[idx] = updated_u

            cs2_ready = self._session.get("cs2_ready", False)
            next_action = "reset_same"

            if stage == "guided" and reps >= self._session["guided_target"]:
                self._session["stage"] = "mastery"
                self._session["stage_reps"] = 0
                next_action = "enter_mastery"
            elif stage == "mastery" and reps >= self._session["mastery_target"]:
                if idx + 1 < len(q):
                    self._session["current_index"] = idx + 1
                    self._session["stage"] = "guided" if self._session["guided_target"] > 0 else "mastery"
                    self._session["stage_reps"] = 0
                    next_action = "next_utility"
                else:
                    self._session["stage"] = "completed"
                    self._session["message"] = "全部道具练习达标完成！"
                    next_action = "completed"

            new_stage = self._session["stage"]

        if cs2_ready:
            if next_action == "completed":
                self.bridge.send_command('say_team "[练习台] 恭喜！本组全部道具考核达标！"', force=True)
            elif next_action == "enter_mastery":
                self.bridge.send_command('say_team "[练习台] 引导完成！进入【盲瞄考核】，准星将偏移，请自己找瞄点！"', force=True)
                time.sleep(0.35)
                self._teleport_to_current(lock_exact_aim=False)
            elif next_action == "next_utility":
                self.bridge.send_command('say_team "[练习台] 当前道具已掌握！自动切换下一颗！"', force=True)
                time.sleep(0.35)
                self._teleport_to_current(lock_exact_aim=(new_stage == "guided"))
            else:
                self._teleport_to_current(lock_exact_aim=(new_stage == "guided"))

        return {"ok": True, "auto": auto_triggered, "session": self.get_session()}

    def handle_action(self, action: str) -> Dict[str, Any]:
        if action == "mark_rep":
            return self.advance_rep(auto_triggered=False)

        if action == "stop":
            self.stop_session()
            return {"ok": True, "session": self.get_session()}

        with self._lock:
            if not self._session["active"]:
                return {"ok": False, "error": "请先启动练习"}
            q = self._session["queue"]
            idx = self._session["current_index"]
            cs2_ready = self._session.get("cs2_ready", False)
            stage = self._session["stage"]

        if action == "reset_spot":
            if cs2_ready:
                self._teleport_to_current(lock_exact_aim=(stage == "guided"))
            return {"ok": True, "session": self.get_session()}

        if action == "lock_aim":
            if cs2_ready:
                self._teleport_to_current(lock_exact_aim=True)
            return {"ok": True, "session": self.get_session()}

        if action == "rethrow":
            if cs2_ready:
                self.bridge.send_command("sv_rethrow_last_grenade", force=True)
            return {"ok": True, "session": self.get_session()}

        if action == "switch_stage":
            with self._lock:
                self._session["stage"] = "mastery" if stage == "guided" else "guided"
                self._session["stage_reps"] = 0
                new_stage = self._session["stage"]
            if cs2_ready:
                self._teleport_to_current(lock_exact_aim=(new_stage == "guided"))
            return {"ok": True, "session": self.get_session()}

        if action in ("next", "prev"):
            with self._lock:
                if not q:
                    return {"ok": False, "error": "队列为空"}
                self._session["current_index"] = (idx + 1) % len(q) if action == "next" else (idx - 1) % len(q)
                self._session["stage"] = "guided" if self._session["guided_target"] > 0 else "mastery"
                self._session["stage_reps"] = 0
                new_stage = self._session["stage"]
            if cs2_ready:
                self._teleport_to_current(lock_exact_aim=(new_stage == "guided"))
            return {"ok": True, "session": self.get_session()}

        return {"ok": False, "error": f"未知操作: {action}"}

    def stop_session(self, silent: bool = False):
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.5)
        if not silent:
            try:
                if self.bridge.get_status().get("netcon_connected"):
                    self.bridge.send_commands(
                        ["unbind F6", "unbind F7", "unbind F8", "unbind F9", "unbind F10"],
                        force=True,
                    )
            except Exception:
                pass
        with self._lock:
            if not silent:
                self._session = self._empty_session()
