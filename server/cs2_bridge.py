import json
import os
import queue
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


GSI_CFG_TEMPLATE = '''"CS2 Tactical Scout Live Sync"
{{
 "uri" "http://127.0.0.1:{http_port}/api/gsi"
 "timeout" "5.0"
 "buffer"  "0.05"
 "throttle" "0.05"
 "heartbeat" "5.0"
 "data"
 {{
   "provider"            "1"
   "map"                 "1"
   "round"               "1"
   "player_id"           "1"
   "player_state"        "1"
   "player_weapons"      "1"
   "allplayers_id"       "1"
   "allplayers_state"    "1"
   "allplayers_position" "1"
 }}
}}
'''


class CS2SyncBridge:
    """
    Manages optional synchronization between the 2D Tactical Web UI and the CS2 client.
    Uses only official CS2 interfaces:
      - Outbound control: CS2 `-netconport <port>` TCP console
      - Inbound state: CS2 Game State Integration (GSI) HTTP POST
    Sync modes:
      - 'off'       : Pure 2D web mode (no CS2 interaction)
      - 'web_to_cs' : Web controls CS2 (goto tick, spec player, pause/resume, timescale)
      - 'cs_to_web' : Web follows CS2 (observed player & round from GSI)
      - 'both'      : Bidirectional sync
    """

    def __init__(self, netcon_host: str = "127.0.0.1", netcon_port: int = 2121, http_port: int = 18765):
        self.netcon_host = netcon_host
        self.netcon_port = netcon_port
        self.http_port = http_port
        self.sync_mode = "off"  # default to pure 2D web mode!

        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._netcon_connected = False
        self._netcon_error = ""
        self._last_cmd_time = 0.0

        self._gsi_last_seen = 0.0
        self._gsi_state: Dict[str, Any] = {}
        self._slot_by_steamid: Dict[str, int] = {}
        self._slot_by_name: Dict[str, int] = {}
        self._custom_hlae_path: str = ""

        self._subscribers: List[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, event_type: str, payload: Dict[str, Any]):
        msg = json.dumps({"type": event_type, "data": payload, "ts": time.time()}, ensure_ascii=False)
        with self._lock:
            dead = []
            for q in self._subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._subscribers.remove(q)

    def set_sync_mode(self, mode: str) -> Dict[str, Any]:
        if mode not in ("off", "web_to_cs", "cs_to_web", "both"):
            raise ValueError(f"Invalid sync mode: {mode}")
        with self._lock:
            self.sync_mode = mode
            if mode == "off":
                self._close_socket_locked()
        status = self.get_status()
        self._broadcast("status", status)
        return status

    def set_netcon_port(self, port: int) -> Dict[str, Any]:
        with self._lock:
            self.netcon_port = int(port)
            self._close_socket_locked()
        status = self.get_status()
        self._broadcast("status", status)
        return status

    def _close_socket_locked(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._netcon_connected = False

    def connect_netcon(self) -> Dict[str, Any]:
        with self._lock:
            self._close_socket_locked()
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(1.5)
                s.connect((self.netcon_host, self.netcon_port))
                s.settimeout(0.2)
                self._sock = s
                self._netcon_connected = True
                self._netcon_error = ""
            except Exception as e:
                self._netcon_connected = False
                self._netcon_error = str(e)
        status = self.get_status()
        self._broadcast("status", status)
        return status

    def send_command(self, cmd: str, force: bool = False) -> Dict[str, Any]:
        if not force and self.sync_mode not in ("web_to_cs", "both"):
            return {"ok": False, "skipped": True, "reason": f"sync_mode is {self.sync_mode}"}

        cmd = cmd.strip()
        if not cmd:
            return {"ok": False, "reason": "empty command"}

        with self._lock:
            if not self._netcon_connected or self._sock is None:
                # Auto-attempt connect once
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(1.0)
                    s.connect((self.netcon_host, self.netcon_port))
                    s.settimeout(0.2)
                    self._sock = s
                    self._netcon_connected = True
                    self._netcon_error = ""
                except Exception as e:
                    self._netcon_connected = False
                    self._netcon_error = str(e)
                    return {"ok": False, "error": f"未连接到 CS2 netcon ({self.netcon_host}:{self.netcon_port}): {e}"}

            try:
                payload = (cmd + "\n").encode("utf-8")
                self._sock.sendall(payload)
                self._last_cmd_time = time.time()
                return {"ok": True, "cmd": cmd}
            except Exception as e:
                self._close_socket_locked()
                self._netcon_error = str(e)
                return {"ok": False, "error": f"发送失败: {e}"}

    def send_commands(self, cmds: List[str], force: bool = False) -> Dict[str, Any]:
        if not force and self.sync_mode not in ("web_to_cs", "both"):
            return {"ok": False, "skipped": True, "reason": f"sync_mode is {self.sync_mode}"}
        joined = "; ".join(c.strip() for c in cmds if c.strip())
        return self.send_command(joined, force=force)

    def send_and_read(self, cmd: str, wait_sec: float = 0.25, force: bool = True) -> Dict[str, Any]:
        """Send a console command over netcon and read back CS2 console output (e.g., `getpos`)."""
        cmd = cmd.strip()
        if not cmd:
            return {"ok": False, "output": ""}
        with self._lock:
            if not self._netcon_connected or self._sock is None:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(1.0)
                    s.connect((self.netcon_host, self.netcon_port))
                    s.settimeout(0.15)
                    self._sock = s
                    self._netcon_connected = True
                    self._netcon_error = ""
                except Exception as e:
                    self._netcon_connected = False
                    self._netcon_error = str(e)
                    return {"ok": False, "output": "", "error": str(e)}
            try:
                # Drain any stale buffered console lines before issuing query
                self._sock.settimeout(0.02)
                try:
                    while self._sock.recv(4096):
                        pass
                except Exception:
                    pass
                self._sock.sendall((cmd + "\n").encode("utf-8"))
                time.sleep(wait_sec)
                self._sock.settimeout(0.12)
                chunks: List[str] = []
                deadline = time.time() + 0.35
                while time.time() < deadline:
                    try:
                        data = self._sock.recv(4096)
                        if not data:
                            break
                        chunks.append(data.decode("utf-8", errors="replace"))
                        if len(data) < 4096:
                            break
                    except socket.timeout:
                        break
                self._last_cmd_time = time.time()
                return {"ok": True, "output": "".join(chunks)}
            except Exception as e:
                self._close_socket_locked()
                self._netcon_error = str(e)
                return {"ok": False, "output": "", "error": str(e)}

    def handle_gsi_payload(self, payload: Dict[str, Any]):
        now = time.time()
        map_info = payload.get("map") or {}
        round_info = payload.get("round") or {}
        player_info = payload.get("player") or {}

        parsed = {
            "map_name": map_info.get("name", ""),
            "round": map_info.get("round", 0) + 1 if isinstance(map_info.get("round"), int) else 0,
            "round_phase": round_info.get("phase", ""),
            "observed_steamid": str(player_info.get("steamid", "")),
            "observed_name": player_info.get("name", ""),
            "observed_team": player_info.get("team", ""),
            "observer_slot": player_info.get("observer_slot"),
            "ts": now,
        }

        # Build exact steamid -> observer_slot map from GSI allplayers
        allplayers = payload.get("allplayers") or {}
        slot_by_sid: Dict[str, int] = {}
        slot_by_name: Dict[str, int] = {}
        if isinstance(allplayers, dict):
            for sid, pinfo in allplayers.items():
                if not isinstance(pinfo, dict):
                    continue
                oslot = pinfo.get("observer_slot")
                if isinstance(oslot, int):
                    slot_by_sid[str(sid)] = oslot
                    pname = str(pinfo.get("name", ""))
                    if pname:
                        slot_by_name[pname] = oslot

        with self._lock:
            self._gsi_last_seen = now
            self._gsi_state = parsed
            if slot_by_sid:
                self._slot_by_steamid = slot_by_sid
                self._slot_by_name = slot_by_name

        if self.sync_mode in ("cs_to_web", "both"):
            self._broadcast("gsi", parsed)

    def resolve_spec_target(self, steamid: str = "", player_name: str = "") -> str:
        """Resolve CS2 spectator slot number (1..10) from GSI if available; fallback to quoted name."""
        with self._lock:
            oslot = None
            if steamid and steamid in self._slot_by_steamid:
                oslot = self._slot_by_steamid[steamid]
            elif player_name and player_name in self._slot_by_name:
                oslot = self._slot_by_name[player_name]
        if oslot is not None:
            # In CS2, spec_player accepts observer_slot directly (1..9, and 0 for 10th player)
            return str(oslot)
        safe_name = str(player_name or "").replace('"', "").strip()
        return f'"{safe_name}"' if safe_name else ""

    def switch_to_first_person(self, steamid: str = "", player_name: str = "", force: bool = True, retries: int = 3) -> Dict[str, Any]:
        """
        Cleanly lock CS2 camera onto target player's first-person POV without erratic jumping:
          1. Pause demo first (caller may resume after lock) so camera doesn't drift during switch
          2. Turn off autodirector & overview map
          3. Try direct GSI observer_slot once, then check GSI observed_steamid
          4. If GSI is alive and target doesn't match yet, step cleanly with `spec_next` (up to 10 steps)
             stopping immediately once GSI confirms observed_steamid == target steamid!
          5. Only send `spec_mode 1` once after target is confirmed.
        """
        def _is_matched() -> Optional[bool]:
            with self._lock:
                gsi_alive = (time.time() - self._gsi_last_seen) < 10.0
                if not gsi_alive:
                    return None
                obs_sid = str(self._gsi_state.get("observed_steamid", ""))
                obs_name = str(self._gsi_state.get("observed_name", ""))
            if steamid and obs_sid == str(steamid):
                return True
            if player_name and obs_name == player_name:
                return True
            return False

        # Step 1: Disable autodirector & close overview map
        self.send_commands(["spec_autodirector 0", "spec_overview_mode 0"], force=force)
        time.sleep(0.12)

        # Already watching the exact target?
        matched = _is_matched()
        if matched is True:
            return {"ok": True, "matched": True}

        # Step 2: Single clean attempt with GSI slot (or quoted name if ASCII); spec_mode 5 = First-Person POV in CS2!
        target = self.resolve_spec_target(steamid, player_name)
        last_res: Dict[str, Any] = {"ok": False}
        if target:
            last_res = self.send_commands(["spec_mode 5", f"spec_player {target}"], force=force)
            time.sleep(0.25)

        matched = _is_matched()
        if matched is None or matched is True:
            return {"ok": True, "matched": bool(matched)}

        # Step 3: Fast fallback step with spec_next only if slot didn't match directly
        for _ in range(10):
            self.send_command("spec_next", force=force)
            time.sleep(0.10)
            if _is_matched() is True:
                self.send_command("spec_mode 5", force=force)
                return {"ok": True, "matched": True, "via": "spec_next"}

        return last_res

    def goto_tick_and_spec(
        self,
        tick: int,
        steamid: str = "",
        player_name: str = "",
        timescale: Optional[float] = None,
        pause: Optional[bool] = None,
        settle_sec: float = 1.2,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Jump to demo tick FIRST, wait for CS2 to finish async seek, THEN lock first-person POV."""
        if not force and self.sync_mode not in ("web_to_cs", "both"):
            return {"ok": False, "skipped": True, "reason": f"sync_mode is {self.sync_mode}"}

        pre_cmds = [f"demo_gototick {max(0, int(tick))}"]
        if timescale is not None:
            pre_cmds.append(f"demo_timescale {float(timescale):.2f}")
        pre_cmds.append("demo_resume")
        res = self.send_commands(pre_cmds, force=force)
        if not res.get("ok"):
            return res

        time.sleep(max(0.4, settle_sec))
        if steamid or player_name:
            self.switch_to_first_person(steamid=steamid, player_name=player_name, force=force)
        if pause is True:
            self.send_command("demo_pause", force=force)
        return {"ok": True}

    def get_status(self) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            gsi_alive = (now - self._gsi_last_seen) < 12.0 if self._gsi_last_seen > 0 else False
            return {
                "sync_mode": self.sync_mode,
                "netcon_host": self.netcon_host,
                "netcon_port": self.netcon_port,
                "netcon_connected": self._netcon_connected,
                "netcon_error": self._netcon_error,
                "gsi_connected": gsi_alive,
                "gsi_state": self._gsi_state if gsi_alive else {},
                "launch_option": f"-netconport {self.netcon_port}",
                "gsi_cfg_filename": "gamestate_integration_tactical_scout.cfg",
            }

    def get_gsi_cfg_content(self) -> str:
        return GSI_CFG_TEMPLATE.format(http_port=self.http_port)

    @staticmethod
    def find_steam_and_cs2() -> Dict[str, str]:
        """Locate Steam & CS2 directories automatically via Windows Registry + libraryfolders.vdf."""
        import re
        steam_dir = ""
        libs: List[Path] = []
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
            sp, _ = winreg.QueryValueEx(key, "SteamPath")
            if sp:
                steam_dir = str(Path(sp))
                libs.append(Path(sp))
                vdf = Path(sp) / "steamapps" / "libraryfolders.vdf"
                if vdf.exists():
                    txt = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.findall(r'"path"\s+"([^"]+)"', txt):
                        p = Path(m.replace("\\\\", "\\"))
                        if p not in libs:
                            libs.append(p)
        except Exception:
            pass

        for fallback in (
            r"C:\Steam", r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam",
            r"D:\Steam", r"D:\SteamLibrary", r"E:\Steam", r"E:\SteamLibrary", r"F:\SteamLibrary",
        ):
            p = Path(fallback)
            if p.exists() and p not in libs:
                libs.append(p)

        for lib in libs:
            csgo_dir = lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo"
            cs2_exe = lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "bin" / "win64" / "cs2.exe"
            if csgo_dir.exists():
                steam_exe = Path(steam_dir) / "steam.exe" if steam_dir else Path("")
                return {
                    "steam_exe": str(steam_exe) if steam_exe.exists() else "",
                    "cs2_exe": str(cs2_exe) if cs2_exe.exists() else "",
                    "csgo_dir": str(csgo_dir),
                    "cfg_dir": str(csgo_dir / "cfg"),
                }
        return {"steam_exe": "", "cs2_exe": "", "csgo_dir": "", "cfg_dir": ""}

    @staticmethod
    def find_cs2_cfg_dirs() -> List[str]:
        info = CS2SyncBridge.find_steam_and_cs2()
        if info.get("cfg_dir") and Path(info["cfg_dir"]).exists():
            return [info["cfg_dir"]]
        return []

    def is_cs2_running(self) -> bool:
        import subprocess
        try:
            out = subprocess.check_output(["tasklist", "/FI", "IMAGENAME eq cs2.exe"], text=True, stderr=subprocess.DEVNULL, timeout=3)
            return "cs2.exe" in out.lower()
        except Exception:
            return False

    def set_hlae_path(self, path: str):
        self._custom_hlae_path = str(path or "").strip()

    def find_hlae(self) -> Dict[str, str]:
        """Locate HLAE.exe and x64/AfxHookSource2.dll on the local machine."""
        candidates: List[Path] = []
        if self._custom_hlae_path:
            p = Path(self._custom_hlae_path)
            candidates.append(p if p.is_file() else (p / "HLAE.exe"))
        for root in (
            r"C:\HLAE", r"D:\HLAE", r"E:\HLAE", r"F:\HLAE", r"F:\hlae_latest",
            r"C:\Program Files\HLAE", r"C:\Program Files (x86)\HLAE",
            r"D:\Tools\HLAE", r"E:\Tools\HLAE", r"F:\Tools\HLAE",
            str(Path.home() / "Desktop" / "HLAE"),
            str(Path.home() / "Downloads" / "HLAE"),
        ):
            candidates.append(Path(root) / "HLAE.exe")

        for exe in candidates:
            if exe.is_file():
                base = exe.parent
                hook_dll = base / "x64" / "AfxHookSource2.dll"
                if not hook_dll.is_file():
                    hook_dll = base / "AfxHookSource2.dll"
                return {
                    "found": True,
                    "hlae_exe": str(exe),
                    "hook_dll": str(hook_dll) if hook_dll.is_file() else "",
                }
        return {"found": False, "hlae_exe": "", "hook_dll": ""}

    def launch_cs2_via_hlae(self) -> Dict[str, Any]:
        """Launch CS2 through HLAE Custom Loader with AfxHookSource2.dll and -netconport."""
        import subprocess
        hlae = self.find_hlae()
        info = self.find_steam_and_cs2()
        if not hlae.get("found") or not hlae.get("hook_dll"):
            return {"ok": False, "error": "未检测到 HLAE.exe 或 x64/AfxHookSource2.dll"}
        cs2_exe = info.get("cs2_exe")
        if not cs2_exe:
            return {"ok": False, "error": "未能自动找到 cs2.exe"}

        cs2_cmdline = (
            f"-steam -insecure +sv_lan 1 -console -condebug "
            f"-netconport {self.netcon_port} -windowed -noborder -w 1920 -h 1080 -novid"
        )
        cmd = [
            hlae["hlae_exe"],
            "-customLoader", "-autoStart",
            "-hookDllPath", hlae["hook_dll"],
            "-programPath", cs2_exe,
            "-cmdLine", cs2_cmdline,
        ]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "via": "hlae", "cmd": " ".join(cmd)}

    def launch_cs2_with_netcon(self) -> Dict[str, Any]:
        import subprocess
        info = self.find_steam_and_cs2()
        steam_exe = info.get("steam_exe")
        cs2_exe = info.get("cs2_exe")
        if steam_exe:
            cmd = [
                steam_exe, "-applaunch", "730",
                "-netconport", str(self.netcon_port),
                "-windowed", "-noborder", "-w", "1920", "-h", "1080",
                "-novid", "-insecure", "-condebug",
            ]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "via": "steam", "cmd": " ".join(cmd)}
        if cs2_exe:
            cmd = [
                cs2_exe, "-steam",
                "-netconport", str(self.netcon_port),
                "-windowed", "-noborder", "-w", "1920", "-h", "1080",
                "-novid", "-insecure", "-condebug",
            ]
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "via": "cs2_exe", "cmd": " ".join(cmd)}
        return {"ok": False, "error": "未能自动找到 Steam 或 cs2.exe"}

    def stage_demo_for_playdemo(self, demo_path: str) -> str:
        """Link or copy demo into game/csgo/_scout_rec.dem so playdemo works even with Chinese paths."""
        import shutil
        src = Path(demo_path)
        info = self.find_steam_and_cs2()
        csgo_dir = info.get("csgo_dir")
        if not csgo_dir or not src.exists():
            return str(src).replace("\\", "/")
        dst = Path(csgo_dir) / "_scout_rec.dem"
        try:
            if dst.exists():
                dst.unlink()
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
            return "_scout_rec"
        except Exception:
            return str(src).replace("\\", "/")

    def install_gsi_cfg(self, target_cfg_dir: Optional[str] = None) -> Dict[str, Any]:
        if target_cfg_dir:
            cfg_path = Path(target_cfg_dir)
        else:
            dirs = self.find_cs2_cfg_dirs()
            if not dirs:
                return {"ok": False, "error": "未自动检测到 CS2 cfg 目录，请手动输入 CS2 的 game\\csgo\\cfg 路径"}
            cfg_path = Path(dirs[0])

        if not cfg_path.exists():
            return {"ok": False, "error": f"目录不存在: {cfg_path}"}

        out_file = cfg_path / "gamestate_integration_tactical_scout.cfg"
        out_file.write_text(self.get_gsi_cfg_content(), encoding="utf-8")
        return {"ok": True, "path": str(out_file)}
