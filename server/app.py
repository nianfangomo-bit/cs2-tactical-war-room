import json
import mimetypes
import os
import queue
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
CACHE_DIR = BASE_DIR / "cache"
UPLOAD_DIR = BASE_DIR / "uploads"
EXPORTS_DIR = BASE_DIR / "exports"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_manager import CS2ConfigManager
from cs2_bridge import CS2SyncBridge
from demo_service import parse_demo_file, scan_local_demos
from tactic_exporter import FFmpegBatchRecorder, generate_practice_cfg

HTTP_PORT = int(os.environ.get("CS2_SCOUT_PORT", "18765"))
BRIDGE = CS2SyncBridge(netcon_port=2121, http_port=HTTP_PORT)
CFG_MGR = CS2ConfigManager(BASE_DIR, BRIDGE)
RECORDER = FFmpegBatchRecorder(BRIDGE, EXPORTS_DIR, STATIC_DIR, CACHE_DIR, cfg_manager=CFG_MGR)


class ScoutHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args):
        # Keep console clean; silence noisy GSI/SSE polling
        if args and isinstance(args[0], str) and ("/api/gsi" in args[0] or "/maps/" in args[0]):
            return
        sys.stdout.write(f"[Scout] {self.address_string()} - {format % args}\n")

    def _send_json(self, data, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/local-demos":
            extra = qs.get("dir", [])
            demos = scan_local_demos(extra_dirs=extra if extra else None)
            self._send_json({"demos": demos})
            return

        if path == "/api/cs2/status":
            st = BRIDGE.get_status()
            st["detected_cfg_dirs"] = BRIDGE.find_cs2_cfg_dirs()
            self._send_json(st)
            return

        if path == "/api/cs2/gsi-cfg":
            self._send_json({
                "filename": "gamestate_integration_tactical_scout.cfg",
                "content": BRIDGE.get_gsi_cfg_content(),
                "detected_cfg_dirs": BRIDGE.find_cs2_cfg_dirs(),
            })
            return

        if path == "/api/tactics/record-status":
            self._send_json(RECORDER.get_status())
            return

        if path == "/api/cfg/status":
            self._send_json(CFG_MGR.get_status())
            return

        if path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            sub_q = BRIDGE.subscribe()
            try:
                init_msg = json.dumps({"type": "status", "data": BRIDGE.get_status()}, ensure_ascii=False)
                self.wfile.write(f"data: {init_msg}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = sub_q.get(timeout=15.0)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                BRIDGE.unsubscribe(sub_q)
            return

        # Serve static files
        rel_path = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (STATIC_DIR / rel_path).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.exists() or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"

        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if rel_path.startswith("maps/") and rel_path.endswith(".png"):
            self.send_header("Cache-Control", "public, max-age=86400")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # CS2 Game State Integration webhook
        if path == "/api/gsi":
            try:
                body = self._read_json_body()
                BRIDGE.handle_gsi_payload(body)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/parse-local":
            try:
                body = self._read_json_body()
                demo_path = body.get("path", "")
                force = bool(body.get("force", False))
                result = parse_demo_file(demo_path, str(CACHE_DIR), force=force)
                self._send_json({"ok": True, "demo": result})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/upload-demo":
            try:
                filename = urllib.parse.unquote(self.headers.get("X-Demo-Filename", "uploaded.dem"))
                filename = Path(filename).name
                if not filename.lower().endswith(".dem"):
                    filename += ".dem"
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    self._send_json({"ok": False, "error": "文件内容为空"}, status=400)
                    return
                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                dest = UPLOAD_DIR / filename
                remaining = length
                with dest.open("wb") as f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                result = parse_demo_file(str(dest), str(CACHE_DIR))
                self._send_json({"ok": True, "demo": result})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cs2/mode":
            try:
                body = self._read_json_body()
                mode = body.get("mode", "off")
                st = BRIDGE.set_sync_mode(mode)
                self._send_json({"ok": True, "status": st})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cs2/connect":
            try:
                body = self._read_json_body()
                if "port" in body and body["port"]:
                    BRIDGE.set_netcon_port(int(body["port"]))
                st = BRIDGE.connect_netcon()
                self._send_json({"ok": st["netcon_connected"], "status": st})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cs2/install-gsi":
            try:
                body = self._read_json_body()
                res = BRIDGE.install_gsi_cfg(body.get("cfg_dir") or None)
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/practice-cfg":
            try:
                body = self._read_json_body()
                cfg = generate_practice_cfg(
                    map_name=str(body.get("map_name", "de_mirage")),
                    round_num=int(body.get("round_num", 1)),
                    lineups=body.get("lineups") or [],
                    team_filter=str(body.get("team_filter", "ALL")),
                )
                written_path = ""
                if body.get("write_to_cs2"):
                    target_dir = body.get("cfg_dir") or ""
                    if not target_dir:
                        dirs = BRIDGE.find_cs2_cfg_dirs()
                        if dirs:
                            target_dir = dirs[0]
                    if target_dir and Path(target_dir).exists():
                        out_p = Path(target_dir) / cfg["filename"]
                        out_p.write_text(cfg["content"], encoding="utf-8")
                        written_path = str(out_p)
                    else:
                        # Save to local exports folder as fallback
                        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
                        out_p = EXPORTS_DIR / cfg["filename"]
                        out_p.write_text(cfg["content"], encoding="utf-8")
                        written_path = str(out_p)
                self._send_json({"ok": True, **cfg, "written_path": written_path})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/record-start":
            try:
                body = self._read_json_body()
                res = RECORDER.start_batch(
                    map_name=str(body.get("map_name", "de_mirage")),
                    round_num=int(body.get("round_num", 1)),
                    clips_spec=body.get("clips") or [],
                    record_mode=str(body.get("record_mode", "radar2d")),
                    demo_id=str(body.get("demo_id", "")),
                    demo_filepath=str(body.get("demo_filepath", "")),
                    window_title=str(body.get("window_title", "Counter-Strike 2")),
                    fps=int(body.get("fps", 60)),
                    timescale=float(body.get("timescale", 1.0)),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/open-dir":
            try:
                body = self._read_json_body()
                target_path = Path(str(body.get("path", "")))
                if target_path.exists():
                    if target_path.is_file():
                        import subprocess
                        subprocess.Popen(["explorer", "/select,", str(target_path)])
                    else:
                        os.startfile(str(target_path))
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "目录不存在"}, status=404)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/record-stop":
            RECORDER.stop()
            self._send_json({"ok": True, "status": RECORDER.get_status()})
            return

        if path == "/api/cfg/backup":
            try:
                body = self._read_json_body()
                res = CFG_MGR.backup_player_cfg(force=bool(body.get("force", True)))
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cfg/restore":
            try:
                res = CFG_MGR.restore_player_cfg()
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cfg/recording":
            try:
                body = self._read_json_body()
                res = CFG_MGR.save_recording_cfg(
                    content=str(body.get("content", "")),
                    sync_to_cs2=bool(body.get("sync_to_cs2", True)),
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/cs2/control":
            try:
                body = self._read_json_body()
                action = body.get("action", "")
                force_flag = bool(body.get("force", False))
                if action == "goto_tick":
                    res = BRIDGE.goto_tick_and_spec(
                        tick=int(body.get("tick", 0)),
                        steamid=str(body.get("steamid", "")),
                        player_name=str(body.get("player_name", "")),
                        timescale=float(body["timescale"]) if body.get("timescale") is not None else None,
                        pause=body.get("pause"),
                        settle_sec=1.0,
                        force=force_flag,
                    )
                    self._send_json(res)
                    return
                if action == "spec_player":
                    res = BRIDGE.switch_to_first_person(
                        steamid=str(body.get("steamid", "")),
                        player_name=str(body.get("player_name", "")),
                        force=force_flag,
                        retries=2,
                    )
                    self._send_json(res)
                    return

                cmds = []
                if action == "pause":
                    cmds.append("demo_pause")
                elif action == "resume":
                    cmds.append("demo_resume")
                elif action == "timescale":
                    cmds.append(f"demo_timescale {float(body.get('timescale', 1.0)):.2f}")
                elif action == "playdemo":
                    demo_path = str(body.get("path", ""))
                    if demo_path:
                        staged = BRIDGE.stage_demo_for_playdemo(demo_path)
                        cmds.append(f'playdemo "{staged}"')
                        cmds.append("spec_autodirector 0")
                        cmds.append("spec_overview_mode 0")
                elif action == "raw":
                    cmds.append(str(body.get("cmd", "")))
                else:
                    self._send_json({"ok": False, "error": f"Unknown action: {action}"}, status=400)
                    return

                res = BRIDGE.send_commands(cmds, force=force_flag)
                self._send_json(res)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")


def main():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), ScoutHandler)
    print(f"======================================================")
    print(f" CS2 手枪局战术与路线复盘工作台已启动")
    print(f" 打开浏览器访问: http://127.0.0.1:{HTTP_PORT}")
    print(f" CS2 GSI 接收端口: http://127.0.0.1:{HTTP_PORT}/api/gsi")
    print(f" 按 Ctrl+C 停止服务")
    print(f"======================================================")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
