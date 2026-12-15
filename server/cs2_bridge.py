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

        with self._lock:
            self._gsi_last_seen = now
            self._gsi_state = parsed

        if self.sync_mode in ("cs_to_web", "both"):
            self._broadcast("gsi", parsed)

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
    def find_cs2_cfg_dirs() -> List[str]:
        candidates = [
            r"C:\Program Files (x86)\Steam",
            r"C:\Program Files\Steam",
            r"D:\Steam",
            r"D:\SteamLibrary",
            r"E:\Steam",
            r"E:\SteamLibrary",
            r"F:\Steam",
            r"F:\SteamLibrary",
        ]
        found = []
        for root in candidates:
            cfg_dir = Path(root) / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "csgo" / "cfg"
            if cfg_dir.exists() and cfg_dir.is_dir():
                found.append(str(cfg_dir))
        return found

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
