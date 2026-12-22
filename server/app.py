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
DATA_DIR = BASE_DIR / "data"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from camera_planner import ThirdPersonCameraPlanner
from config_manager import CS2ConfigManager
from cs2_bridge import CS2SyncBridge
from demo_service import parse_demo_file, scan_local_demos
from dojo_manager import DojoPracticeManager
from platform_importer import PlatformImportManager
from review_manager import ReviewQueueManager
from scouting_engine import OpponentScoutingEngine
from tactic_cloner import build_round_team_blueprint, cluster_opening_defaults
from tactic_exporter import FFmpegBatchRecorder, generate_practice_cfg

HTTP_PORT = int(os.environ.get("CS2_SCOUT_PORT", "18765"))
BRIDGE = CS2SyncBridge(netcon_port=2121, http_port=HTTP_PORT)
CFG_MGR = CS2ConfigManager(BASE_DIR, BRIDGE)
CAM_PLANNER = ThirdPersonCameraPlanner(STATIC_DIR)
REVIEW_MGR = ReviewQueueManager(DATA_DIR)
DOJO = DojoPracticeManager(DATA_DIR, BRIDGE, cfg_manager=CFG_MGR)
IMPORTER = PlatformImportManager(
    BASE_DIR,
    DATA_DIR,
    CACHE_DIR,
    UPLOAD_DIR,
    on_demo_ingested=lambda info: BRIDGE._broadcast("demo_ingested", info),
)
SCOUT = OpponentScoutingEngine(CACHE_DIR, STATIC_DIR, EXPORTS_DIR)
RECORDER = FFmpegBatchRecorder(
    BRIDGE,
    EXPORTS_DIR,
    STATIC_DIR,
    CACHE_DIR,
    cfg_manager=CFG_MGR,
    camera_planner=CAM_PLANNER,
    review_manager=REVIEW_MGR,
)

# Load saved custom HLAE path if present
_HLAE_CFG_FILE = DATA_DIR / "hlae_config.json"
if _HLAE_CFG_FILE.is_file():
    try:
        _hc = json.loads(_HLAE_CFG_FILE.read_text(encoding="utf-8"))
        if _hc.get("path"):
            BRIDGE.set_hlae_path(_hc["path"])
    except Exception:
        pass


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

    def _serve_video_file(self, video_path: Path):
        if not video_path.exists() or not video_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Video Not Found")
            return
        file_size = video_path.stat().st_size
        range_hdr = self.headers.get("Range")
        start = 0
        end = file_size - 1
        status = 200
        if range_hdr and range_hdr.startswith("bytes="):
            try:
                spec = range_hdr.replace("bytes=", "").split(",")[0].strip()
                s_str, e_str = spec.split("-", 1)
                if s_str:
                    start = int(s_str)
                if e_str:
                    end = min(file_size - 1, int(e_str))
                if start >= file_size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.end_headers()
                    return
                status = 206
            except Exception:
                start, end, status = 0, file_size - 1, 200

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            with video_path.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(remaining, 256 * 1024))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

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

        if path == "/api/hlae/config":
            info = BRIDGE.find_hlae()
            info["custom_path"] = getattr(BRIDGE, "_custom_hlae_path", "")
            self._send_json(info)
            return

        if path == "/api/review/list":
            st_filter = qs.get("status", ["all"])[0]
            all_items = REVIEW_MGR.list_items("all")
            pending_cnt = sum(1 for x in all_items if x.get("status") == "pending")
            filtered = all_items if st_filter == "all" else [x for x in all_items if x.get("status") == st_filter]
            self._send_json({"items": filtered, "pending_count": pending_cnt, "total_count": len(all_items)})
            return

        if path.startswith("/api/review/video/"):
            item_id = path.split("/api/review/video/", 1)[1].strip("/")
            item = REVIEW_MGR.get_item(item_id)
            if not item or not item.get("video_path"):
                self.send_error(HTTPStatus.NOT_FOUND, "Video Not Found")
                return
            self._serve_video_file(Path(item["video_path"]))
            return

        if path.startswith("/api/dojo/video/"):
            uid = path.split("/api/dojo/video/", 1)[1].strip("/")
            u = DOJO.library.get_item(uid)
            if not u or not u.get("video_path"):
                self.send_error(HTTPStatus.NOT_FOUND, "Video Not Found")
                return
            self._serve_video_file(Path(u["video_path"]))
            return

        if path == "/api/tactics/team-packs":
            def _scan_tactic_dir(d: Path, demo_name: str):
                mp4s = sorted(d.glob("*.mp4"), key=lambda p: p.name)
                if not mp4s:
                    return None
                meta = {}
                meta_f = d / "tactic_meta.json"
                if meta_f.is_file():
                    try:
                        meta = json.loads(meta_f.read_text(encoding="utf-8-sig"))
                    except Exception:
                        meta = {}
                six_v = ""
                radar_v = ""
                povs = []
                for f in mp4s:
                    if "6宫格" in f.name:
                        six_v = str(f)
                    elif "2D雷达" in f.name:
                        radar_v = str(f)
                    elif "_1P.mp4" in f.name:
                        parts = f.stem.split("_")
                        lbl = " ".join(parts[1:-1]) if len(parts) >= 3 else f.stem
                        povs.append({"label": lbl, "filename": f.name, "path": str(f)})
                return {
                    "name": meta.get("tactic_name") or d.name,
                    "tactic_name": meta.get("tactic_name") or d.name,
                    "demo_name": meta.get("demo_name") or demo_name,
                    "map_name": meta.get("map_name", ""),
                    "round_num": meta.get("round_num", 0),
                    "team": meta.get("team", ""),
                    "created_at": meta.get("created_at", ""),
                    "mtime": d.stat().st_mtime,
                    "dir": str(d),
                    "six_grid_video": six_v,
                    "radar_video": radar_v,
                    "pov_videos": povs,
                }

            demos_map = {}
            all_packs = []
            # 1. Clean two-level hierarchy: exports/tactic_packs/<demo>/<tactic>/
            packs_root = EXPORTS_DIR / "tactic_packs"
            if packs_root.exists():
                for demo_dir in sorted(packs_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                    if not demo_dir.is_dir():
                        continue
                    for tac_dir in sorted(demo_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                        if not tac_dir.is_dir():
                            continue
                        item = _scan_tactic_dir(tac_dir, demo_dir.name)
                        if item:
                            all_packs.append(item)
                            demos_map.setdefault(item["demo_name"], []).append(item)
            # 2. Backward compatibility for legacy exports/*_5人战术包_* folders (avoid duplicating migrated ones)
            if EXPORTS_DIR.exists():
                seen_keys = {(p["map_name"], p["round_num"], p["team"], len(p["pov_videos"])) for p in all_packs if p["map_name"]}
                for d in sorted(EXPORTS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                    if not d.is_dir() or "5人战术包" not in d.name:
                        continue
                    item = _scan_tactic_dir(d, "历史战术包")
                    if item:
                        # Skip legacy folder if same tactic already migrated into tactic_packs
                        dup = any(d.name.startswith(f"{k[0]}_R{k[1]}_{k[2]}_") for k in seen_keys)
                        if dup:
                            continue
                        all_packs.append(item)
                        demos_map.setdefault(item["demo_name"], []).append(item)

            demos_tree = [
                {"demo_name": dn, "tactics": sorted(tlist, key=lambda x: x["mtime"], reverse=True)}
                for dn, tlist in demos_map.items()
            ]
            self._send_json({"demos": demos_tree, "packs": all_packs[:30]})
            return

        if path == "/api/platforms/config":
            self._send_json(IMPORTER.get_config(masked=True))
            return

        if path == "/api/platforms/scan":
            map_f = qs.get("map", ["ALL"])[0]
            q_str = qs.get("q", [""])[0]
            items = IMPORTER.scan_all_sources(map_filter=map_f, query=q_str)
            self._send_json({"items": items, "total": len(items)})
            return

        if path == "/api/platforms/import-status":
            self._send_json(IMPORTER.get_job_status())
            return

        if path == "/api/platforms/watch":
            self._send_json(IMPORTER.get_watch_status())
            return

        if path == "/api/scouting/players":
            map_f = qs.get("map", ["ALL"])[0]
            self._send_json(SCOUT.list_scoutable_players(map_name=map_f))
            return

        if path == "/api/scouting/image":
            raw_p = qs.get("path", [""])[0]
            if not raw_p:
                self.send_error(HTTPStatus.NOT_FOUND, "Image Not Found")
                return
            try:
                ip = Path(raw_p).resolve()
                allowed_root = (EXPORTS_DIR / "scouting_cards").resolve()
                if not str(ip).startswith(str(allowed_root)) or not ip.is_file():
                    self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
                    return
                img_bytes = ip.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(img_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(img_bytes)
            except Exception:
                self.send_error(HTTPStatus.NOT_FOUND, "Image Not Found")
            return

        if path == "/api/tactics/preview-video":
            raw_p = qs.get("path", [""])[0]
            if not raw_p:
                self.send_error(HTTPStatus.NOT_FOUND, "Video Not Found")
                return
            try:
                vp = Path(raw_p).resolve()
                if not str(vp).startswith(str(EXPORTS_DIR.resolve())) or not vp.is_file():
                    self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
                    return
                self._serve_video_file(vp)
            except Exception:
                self.send_error(HTTPStatus.NOT_FOUND, "Video Not Found")
            return

        if path == "/api/dojo/library":
            map_f = qs.get("map", ["ALL"])[0]
            group_f = qs.get("group", ["ALL"])[0]
            all_lib = DOJO.library.list_items("ALL", "ALL")
            maps = sorted({x.get("map_name", "") for x in all_lib if x.get("map_name")})
            groups = sorted({x.get("group_tag", "") for x in all_lib if x.get("group_tag")})
            items = DOJO.library.list_items(map_f, group_f)
            self._send_json({"items": items, "maps": maps, "groups": groups, "total": len(all_lib)})
            return

        if path == "/api/dojo/session":
            self._send_json(DOJO.get_session())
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

        if path == "/api/demo/load-cached":
            try:
                body = self._read_json_body()
                demo_id = str(body.get("demo_id") or "").strip()
                if not demo_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in demo_id):
                    self._send_json({"ok": False, "error": "无效的 demo_id"}, status=400)
                    return
                cache_file = CACHE_DIR / f"{demo_id}.json"
                if not cache_file.is_file():
                    self._send_json({"ok": False, "error": "未找到该场次的解析缓存"}, status=404)
                    return
                demo = json.loads(cache_file.read_text(encoding="utf-8"))
                self._send_json({"ok": True, "demo": demo})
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

        if path == "/api/camera/plan":
            try:
                body = self._read_json_body()
                map_name = str(body.get("map_name", "de_mirage"))
                lineup = body.get("lineup") or {}
                plan = CAM_PLANNER.plan_cameras(map_name, lineup)
                best = plan["candidates"][0] if plan.get("candidates") else None
                xml_preview = CAM_PLANNER.export_hlae_campath_xml(best["keyframes"]) if best else ""
                self._send_json({"ok": True, "plan": plan, "hlae_xml_preview": xml_preview})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/hlae/config":
            try:
                body = self._read_json_body()
                hlae_path = str(body.get("path", "")).strip()
                BRIDGE.set_hlae_path(hlae_path)
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                _HLAE_CFG_FILE.write_text(json.dumps({"path": hlae_path}, ensure_ascii=False, indent=2), encoding="utf-8")
                info = BRIDGE.find_hlae()
                info["custom_path"] = hlae_path
                self._send_json({"ok": True, **info})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/review/approve":
            try:
                body = self._read_json_body()
                item_id = str(body.get("id", ""))
                custom_name = str(body.get("name", "")).strip()
                item = REVIEW_MGR.set_status(item_id, "approved", note=custom_name)
                if not item:
                    self._send_json({"ok": False, "error": "审核条目不存在"}, status=404)
                    return
                lu = item.get("lineup") or {}
                util = DOJO.library.add_utility({
                    "name": custom_name or item.get("label", ""),
                    "map_name": item.get("map_name", "de_mirage"),
                    "kind": lu.get("kind", "smoke"),
                    "kind_cn": lu.get("kind_cn", ""),
                    "team": lu.get("team", ""),
                    "style": lu.get("style", "站投"),
                    "thrower": lu.get("thrower", ""),
                    "round_num": item.get("round_num", 1),
                    "x": lu.get("x", 0.0),
                    "y": lu.get("y", 0.0),
                    "z": lu.get("z", 0.0),
                    "pitch": lu.get("pitch", 0.0),
                    "yaw": lu.get("yaw", 0.0),
                    "det_x": lu.get("det_x"),
                    "det_y": lu.get("det_y"),
                    "det_z": lu.get("det_z"),
                    "trajectory": lu.get("trajectory") or [],
                    "video_path": item.get("video_path", ""),
                    "review_id": item["id"],
                })
                self._send_json({"ok": True, "review_item": item, "utility": util})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/review/reject":
            try:
                body = self._read_json_body()
                item_id = str(body.get("id", ""))
                if body.get("remove"):
                    ok = REVIEW_MGR.delete_item(item_id)
                    self._send_json({"ok": ok})
                else:
                    item = REVIEW_MGR.set_status(item_id, "rejected")
                    self._send_json({"ok": bool(item), "review_item": item})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/review/rerecord":
            try:
                body = self._read_json_body()
                res = RECORDER.re_record_review_item(
                    review_id=str(body.get("id", "")),
                    camera_id=str(body.get("camera_id", "")),
                    record_mode=str(body.get("record_mode", "")),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/library/add":
            try:
                body = self._read_json_body()
                util = DOJO.library.add_utility(body)
                self._send_json({"ok": True, "utility": util})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/library/import-pack":
            try:
                body = self._read_json_body()
                map_name = str(body.get("map_name", "de_mirage"))
                round_num = int(body.get("round_num", 1))
                group_tag = str(body.get("group_tag", "")).strip() or f"{map_name.replace('de_', '').upper()} R{round_num} 战术包"
                roles = body.get("roles") or []
                added = []
                for role in roles:
                    rtag = f"{role.get('role_tag', '')} · {role.get('name', '')}".strip(" ·")
                    for lu in (role.get("utilities") or []):
                        u = DOJO.library.add_utility({
                            "name": f"[{role.get('role_tag', '')}] {lu.get('kind_cn', '道具')} ({lu.get('style', '站投')}) · {role.get('name', '')[:8]}",
                            "map_name": map_name,
                            "round_num": round_num,
                            "group_tag": group_tag,
                            "role_tag": rtag,
                            **lu,
                        })
                        added.append(u)
                self._send_json({"ok": True, "count": len(added), "group_tag": group_tag, "items": added})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/cluster-defaults":
            try:
                body = self._read_json_body()
                demo_id = str(body.get("demo_id", ""))
                cache_file = CACHE_DIR / f"{demo_id}.json"
                if not cache_file.is_file():
                    self._send_json({"ok": False, "error": "未找到 Demo 缓存，请先载入 Demo"}, status=404)
                    return
                demo = json.loads(cache_file.read_text(encoding="utf-8"))
                res = cluster_opening_defaults(
                    demo,
                    STATIC_DIR,
                    team=str(body.get("team", "T")),
                    econ_filter=str(body.get("econ_filter", "all")),
                    window_sec=float(body.get("window_sec", 16.0)),
                )
                self._send_json({"ok": True, **res})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/team-blueprint":
            try:
                body = self._read_json_body()
                demo_id = str(body.get("demo_id", ""))
                cache_file = CACHE_DIR / f"{demo_id}.json"
                if not cache_file.is_file():
                    self._send_json({"ok": False, "error": "未找到 Demo 缓存"}, status=404)
                    return
                demo = json.loads(cache_file.read_text(encoding="utf-8"))
                res = build_round_team_blueprint(
                    demo,
                    round_num=int(body.get("round_num", 1)),
                    team=str(body.get("team", "T")),
                    start_sec=float(body.get("start_sec", 0.0)),
                    end_sec=float(body.get("end_sec", 24.0)),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/team-clone-start":
            try:
                body = self._read_json_body()
                res = RECORDER.start_team_clone(
                    map_name=str(body.get("map_name", "de_mirage")),
                    round_num=int(body.get("round_num", 1)),
                    team=str(body.get("team", "T")),
                    roles=body.get("roles") or [],
                    start_sec=float(body.get("start_sec", 0.0)),
                    end_sec=float(body.get("end_sec", 22.0)),
                    freeze_end_tick=int(body.get("freeze_end_tick", 0)),
                    demo_id=str(body.get("demo_id", "")),
                    demo_filepath=str(body.get("demo_filepath", "")),
                    include_6grid=bool(body.get("include_6grid", False)),
                    tactic_name=str(body.get("tactic_name", "")),
                    fps=int(body.get("fps", 30)),
                    timescale=float(body.get("timescale", 1.0)),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/team-packs/rename":
            try:
                body = self._read_json_body()
                dir_p = Path(str(body.get("dir", ""))).resolve()
                new_name = str(body.get("new_name", "")).strip()
                if not new_name or not dir_p.is_dir() or not str(dir_p).startswith(str(EXPORTS_DIR.resolve())):
                    self._send_json({"ok": False, "error": "无效的目录或名称"}, status=400)
                    return
                meta_f = dir_p / "tactic_meta.json"
                meta = json.loads(meta_f.read_text(encoding="utf-8-sig")) if meta_f.is_file() else {}
                meta["tactic_name"] = new_name
                meta_f.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                self._send_json({"ok": True, "tactic_name": new_name})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/tactics/team-packs/delete":
            try:
                import shutil
                body = self._read_json_body()
                dir_p = Path(str(body.get("dir", ""))).resolve()
                exp_root = EXPORTS_DIR.resolve()
                if not dir_p.is_dir() or not str(dir_p).startswith(str(exp_root)) or dir_p == exp_root or dir_p == (exp_root / "tactic_packs"):
                    self._send_json({"ok": False, "error": "无效的战术目录"}, status=400)
                    return
                shutil.rmtree(dir_p)
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/platforms/config":
            try:
                body = self._read_json_body()
                cfg = IMPORTER.save_config(body)
                self._send_json({"ok": True, "config": cfg})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/platforms/query":
            try:
                body = self._read_json_body()
                plat = str(body.get("platform", "pwa")).lower()
                query = str(body.get("query", "")).strip()
                map_f = str(body.get("map_filter", "ALL"))
                limit = int(body.get("limit", 10))
                if plat == "faceit":
                    res = IMPORTER.query_faceit_matches(query, map_filter=map_f, limit=limit)
                else:
                    res = IMPORTER.query_pwa_matches(query, map_filter=map_f, limit=limit)
                self._send_json(res)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/platforms/import-start":
            try:
                body = self._read_json_body()
                res = IMPORTER.start_import_job(body.get("items") or [])
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/platforms/watch":
            try:
                body = self._read_json_body()
                st = IMPORTER.set_auto_watch(bool(body.get("enabled", True)))
                self._send_json({"ok": True, **st})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/platforms/sync-unparsed":
            try:
                body = self._read_json_body()
                res = IMPORTER.sync_all_unparsed(
                    map_filter=str(body.get("map_filter", "ALL")),
                    max_count=int(body.get("max_count", 30)),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/scouting/analyze":
            try:
                body = self._read_json_body()
                map_name = str(body.get("map_name", "de_mirage"))
                target_query = str(body.get("target_query", "")).strip()
                demo_ids = body.get("demo_ids") or None
                dossier = SCOUT.build_dossier(map_name=map_name, target_query=target_query, demo_ids=demo_ids)
                self._send_json(dossier, status=200 if dossier.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/scouting/card":
            try:
                body = self._read_json_body()
                map_name = str(body.get("map_name", "de_mirage"))
                target_query = str(body.get("target_query", "")).strip()
                side = str(body.get("side", "T")).upper()
                econ_focus = str(body.get("econ_focus", "pistol")).lower()
                route_style = str(body.get("route_style", "clean")).lower()
                demo_ids = body.get("demo_ids") or None
                dossier = body.get("dossier") or SCOUT.build_dossier(map_name=map_name, target_query=target_query, demo_ids=demo_ids)
                if not dossier.get("ok"):
                    self._send_json(dossier, status=400)
                    return
                png_path = SCOUT.render_briefing_card_png(dossier, side=side, econ_focus=econ_focus, route_style=route_style)
                url = f"/api/scouting/image?path={urllib.parse.quote(str(png_path))}&t={int(time.time())}"
                self._send_json({"ok": True, "path": str(png_path), "url": url})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/scouting/card-pack":
            try:
                body = self._read_json_body()
                map_name = str(body.get("map_name", "de_mirage"))
                target_query = str(body.get("target_query", "")).strip()
                demo_ids = body.get("demo_ids") or None
                econ_focus = str(body.get("econ_focus", "pistol")).lower()
                route_style = str(body.get("route_style", "clean")).lower()
                dossier = body.get("dossier") or SCOUT.build_dossier(map_name=map_name, target_query=target_query, demo_ids=demo_ids)
                if not dossier.get("ok"):
                    self._send_json(dossier, status=400)
                    return
                t_path = SCOUT.render_briefing_card_png(dossier, side="T", econ_focus=econ_focus, route_style=route_style)
                ct_path = SCOUT.render_briefing_card_png(dossier, side="CT", econ_focus=econ_focus, route_style=route_style)
                ts = int(time.time())
                self._send_json({
                    "ok": True,
                    "paths": [str(t_path), str(ct_path)],
                    "dir": str(Path(t_path).parent),
                    "urls": {
                        "T": f"/api/scouting/image?path={urllib.parse.quote(str(t_path))}&t={ts}",
                        "CT": f"/api/scouting/image?path={urllib.parse.quote(str(ct_path))}&t={ts}",
                    },
                })
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/library/rename":
            try:
                body = self._read_json_body()
                util = DOJO.library.rename_utility(str(body.get("id", "")), str(body.get("name", "")))
                self._send_json({"ok": bool(util), "utility": util})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/library/delete":
            try:
                body = self._read_json_body()
                ok = DOJO.library.delete_utility(str(body.get("id", "")))
                self._send_json({"ok": ok})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/start":
            try:
                body = self._read_json_body()
                res = DOJO.start_session(
                    utility_ids=body.get("utility_ids") or [],
                    guided_target=int(body.get("guided_target", 2)),
                    mastery_target=int(body.get("mastery_target", 3)),
                    auto_launch_cs2=bool(body.get("auto_launch_cs2", True)),
                )
                self._send_json(res, status=200 if res.get("ok") else 400)
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            return

        if path == "/api/dojo/action":
            try:
                body = self._read_json_body()
                res = DOJO.handle_action(str(body.get("action", "")))
                self._send_json(res, status=200 if res.get("ok") else 400)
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
    IMPORTER.start_auto_watch()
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
