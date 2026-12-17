import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _look_angles(cam: Tuple[float, float, float], target: Tuple[float, float, float]) -> Tuple[float, float]:
    """Compute CS2 Source 2 (pitch, yaw) in degrees looking from cam -> target."""
    dx = target[0] - cam[0]
    dy = target[1] - cam[1]
    dz = target[2] - cam[2]
    horiz = max(1e-4, math.hypot(dx, dy))
    yaw = math.degrees(math.atan2(dy, dx))
    # In Source 2, positive pitch looks DOWN, negative pitch looks UP
    pitch = -math.degrees(math.atan2(dz, horiz))
    return round(_clamp(pitch, -85.0, 85.0), 2), round(yaw, 2)


def _euler_to_quat_source(pitch_deg: float, yaw_deg: float, roll_deg: float = 0.0) -> Tuple[float, float, float, float]:
    """Convert Source engine (pitch=Y, yaw=Z, roll=X) Euler angles to quaternion (w, x, y, z) for HLAE campath."""
    p = math.radians(pitch_deg) * 0.5
    y = math.radians(yaw_deg) * 0.5
    r = math.radians(roll_deg) * 0.5
    cp, sp = math.cos(p), math.sin(p)
    cy, sy = math.cos(y), math.sin(y)
    cr, sr = math.cos(r), math.sin(r)
    qw = cr * cp * cy + sr * sp * sy
    qx = sr * cp * cy - cr * sp * sy
    qy = cr * sp * cy + sr * cp * sy
    qz = cr * cp * sy - sr * sp * cy
    return (round(qw, 6), round(qx, 6), round(qy, 6), round(qz, 6))


class MapWallMask:
    """
    2D/2.5D walkable & open-air mask for wall-occlusion raycasting.
    Uses bundled `*_utility_mask.png` (white = open walkable space, black = solid wall/void).
    Falls back to generating an approximate mask from the radar PNG if no explicit mask exists.
    """

    def __init__(self, map_name: str, static_dir: Path, map_cfg: Dict[str, Any], use_lower: bool = False):
        self.map_name = map_name
        self.cfg = map_cfg
        self.size = 1024
        self.pixels = None
        self.source = "none"

        masks_dir = static_dir / "maps" / "masks"
        suffix = "_lower" if use_lower else ""
        mask_path = masks_dir / f"{map_name}{suffix}_utility_mask.png"
        if not mask_path.is_file() and use_lower:
            mask_path = masks_dir / f"{map_name}_utility_mask.png"

        if mask_path.is_file():
            img = Image.open(mask_path).convert("L").resize((self.size, self.size), Image.Resampling.NEAREST)
            self.pixels = img.load()
            self.source = mask_path.name
            return

        # Fallback: derive approximate open-space mask from radar PNG alpha & luminance
        radar_path = static_dir / "maps" / f"{map_name}{suffix}.png"
        if not radar_path.is_file():
            radar_path = static_dir / "maps" / f"{map_name}.png"
        if radar_path.is_file():
            rgba = Image.open(radar_path).convert("RGBA").resize((self.size, self.size), Image.Resampling.BILINEAR)
            r_px = rgba.load()
            derived = Image.new("L", (self.size, self.size), 0)
            d_px = derived.load()
            for y in range(self.size):
                for x in range(self.size):
                    r, g, b, a = r_px[x, y]
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    # Playable corridors in CS2 radars have non-zero alpha and mid-bright floor luminance
                    d_px[x, y] = 255 if (a > 120 and lum > 38) else 0
            self.pixels = derived.load()
            self.source = f"derived:{radar_path.name}"

    def world_to_px(self, wx: float, wy: float) -> Tuple[int, int]:
        px = int(round((wx - self.cfg["pos_x"]) / self.cfg["scale"]))
        py = int(round((self.cfg["pos_y"] - wy) / self.cfg["scale"]))
        return px, py

    def px_to_world(self, px: float, py: float) -> Tuple[float, float]:
        wx = self.cfg["pos_x"] + px * self.cfg["scale"]
        wy = self.cfg["pos_y"] - py * self.cfg["scale"]
        return wx, wy

    def is_open_px(self, px: int, py: int) -> bool:
        if self.pixels is None:
            return True
        if px < 0 or py < 0 or px >= self.size or py >= self.size:
            return False
        return self.pixels[px, py] >= 128

    def is_open_world(self, wx: float, wy: float) -> bool:
        px, py = self.world_to_px(wx, wy)
        return self.is_open_px(px, py)

    def wall_clearance_units(self, wx: float, wy: float, max_check_units: float = 160.0) -> float:
        """Estimate distance (in CS2 units) from (wx, wy) to the nearest solid wall pixel."""
        if self.pixels is None:
            return max_check_units
        cx, cy = self.world_to_px(wx, wy)
        if not self.is_open_px(cx, cy):
            return 0.0
        scale = float(self.cfg["scale"])
        max_px = max(2, int(max_check_units / scale))
        min_hit_px = max_px
        # Probe 16 evenly spaced directions around the camera
        for k in range(16):
            ang = (k * math.pi * 2.0) / 16.0
            dx = math.cos(ang)
            dy = math.sin(ang)
            for step in range(1, min_hit_px + 1):
                tx = int(round(cx + dx * step))
                ty = int(round(cy + dy * step))
                if not self.is_open_px(tx, ty):
                    if step < min_hit_px:
                        min_hit_px = step
                    break
        return round(min_hit_px * scale, 1)

    def raycast_los(
        self,
        cam: Tuple[float, float, float],
        target: Tuple[float, float, float],
        margin_units: float = 14.0,
        high_arc_exempt: bool = False,
    ) -> Dict[str, Any]:
        """
        Trace a 2.5D line-of-sight ray from camera -> target against the wall mask.
        Ignores `margin_units` at both endpoints so players hugging walls don't false-positive.
        """
        if self.pixels is None:
            return {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}

        x0, y0 = self.world_to_px(cam[0], cam[1])
        x1, y1 = self.world_to_px(target[0], target[1])
        dist_px = math.hypot(x1 - x0, y1 - y0)
        scale = float(self.cfg["scale"])
        if dist_px < 2.0:
            return {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}

        margin_px = margin_units / scale
        steps = max(4, int(math.ceil(dist_px * 1.5)))
        checked = 0
        blocked = 0
        cur_run = 0
        max_run = 0
        first_hit_px = None

        for i in range(steps + 1):
            t = i / steps
            d_here = t * dist_px
            if d_here < margin_px or (dist_px - d_here) < margin_px:
                continue
            px = int(round(x0 + (x1 - x0) * t))
            py = int(round(y0 + (y1 - y0) * t))
            checked += 1
            if not self.is_open_px(px, py):
                blocked += 1
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
                if first_hit_px is None:
                    first_hit_px = (px, py)
            else:
                cur_run = 0

        if checked == 0:
            return {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}

        blocked_ratio = blocked / checked
        step_units = (dist_px / steps) * scale
        max_wall_run_u = round(max_run * step_units, 1)

        # In open-sky high-altitude rays (e.g. camera looking over low courtyard walls to a smoke landing),
        # thin cover < 45 units can be seen over when camera is significantly elevated.
        wall_thresh = 55.0 if (high_arc_exempt and cam[2] > target[2] + 120.0) else 22.0
        is_clear = (max_wall_run_u <= wall_thresh and blocked_ratio <= (0.18 if high_arc_exempt else 0.06))
        hit_world = list(map(lambda v: round(v, 1), self.px_to_world(*first_hit_px))) if first_hit_px else None

        return {
            "clear": is_clear,
            "blocked_ratio": round(blocked_ratio, 3),
            "max_wall_run_u": max_wall_run_u,
            "hit_world": hit_world,
        }


class ThirdPersonCameraPlanner:
    """
    Computes wall-occlusion-free third-person cinematic camera placements & trajectories
    for CS2 grenade throws, supporting both HLAE (`mirv_campath`) and native CS2 (`spec_goto`).
    """

    def __init__(self, static_dir: Path):
        self.static_dir = static_dir
        self.map_data = json.loads((static_dir / "maps" / "map-data.json").read_text(encoding="utf-8"))
        self._mask_cache: Dict[str, MapWallMask] = {}

    def _get_mask(self, map_name: str, z_ref: float) -> Optional[MapWallMask]:
        cfg = self.map_data.get(map_name)
        if not cfg:
            return None
        use_lower = cfg.get("lower_level_max_units", -1000000.0) > -100000 and z_ref <= cfg["lower_level_max_units"]
        key = f"{map_name}|{'L' if use_lower else 'U'}"
        if key not in self._mask_cache:
            self._mask_cache[key] = MapWallMask(map_name, self.static_dir, cfg, use_lower=use_lower)
        return self._mask_cache[key]

    def _get_trajectory(self, lineup: Dict[str, Any]) -> List[Tuple[int, float, float, float]]:
        """Return 3D grenade trajectory [(tick, x, y, z), ...], falling back to a ballistic arc if absent."""
        raw = lineup.get("trajectory") or []
        if len(raw) >= 3:
            return [(int(pt[0]), float(pt[1]), float(pt[2]), float(pt[3])) for pt in raw]

        t0 = int(lineup.get("tick", 0))
        t1 = int(lineup.get("det_tick", t0 + 110))
        if t1 <= t0 + 8:
            t1 = t0 + 110
        x0, y0, z0 = float(lineup.get("x", 0)), float(lineup.get("y", 0)), float(lineup.get("z", 0)) + 60.0
        if "det_x" in lineup and "det_y" in lineup:
            x1, y1 = float(lineup["det_x"]), float(lineup["det_y"])
            z1 = float(lineup.get("det_z", z0 - 40.0))
        else:
            yaw_r = math.radians(float(lineup.get("yaw", 0)))
            x1 = x0 + math.cos(yaw_r) * 650.0
            y1 = y0 + math.sin(yaw_r) * 650.0
            z1 = z0

        # Synthesize smooth ballistic parabola with apex height
        dist = math.hypot(x1 - x0, y1 - y0)
        arc_h = _clamp(dist * 0.24, 90.0, 320.0)
        pts = []
        n = 16
        for i in range(n + 1):
            u = i / n
            tk = int(round(t0 + (t1 - t0) * u))
            bx = x0 + (x1 - x0) * u
            by = y0 + (y1 - y0) * u
            bz = z0 + (z1 - z0) * u + 4.0 * arc_h * u * (1.0 - u)
            pts.append((tk, bx, by, bz))
        return pts

    def plan_cameras(self, map_name: str, lineup: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate 12 third-person camera presets with wall-occlusion raycasting and return ranked plans."""
        px = float(lineup.get("x", 0.0))
        py = float(lineup.get("y", 0.0))
        pz = float(lineup.get("z", 0.0))
        eye_p = (px, py, pz + 62.0)

        traj = self._get_trajectory(lineup)
        mid_pt = traj[min(len(traj) - 1, max(1, int(len(traj) * 0.35)))]
        mid_xyz = (mid_pt[1], mid_pt[2], mid_pt[3])
        end_pt = traj[-1]
        end_xyz = (end_pt[1], end_pt[2], end_pt[3])

        # Forward unit vector along throw direction
        dx_f = end_xyz[0] - px
        dy_f = end_xyz[1] - py
        norm_f = math.hypot(dx_f, dy_f)
        if norm_f < 10.0:
            yaw_r = math.radians(float(lineup.get("yaw", 0.0)))
            fx, fy = math.cos(yaw_r), math.sin(yaw_r)
        else:
            fx, fy = dx_f / norm_f, dy_f / norm_f
        # Right-hand perpendicular vector
        rx, ry = fy, -fx

        mask = self._get_mask(map_name, pz)
        thrower_clearance = mask.wall_clearance_units(px, py) if mask else 120.0
        tight_indoor_spot = thrower_clearance < 85.0

        # 12 diverse cinematic third-person camera archetypes
        # (id, label, anchor, fwd_offset, right_offset, z_offset, mode)
        archetypes = [
            ("over_shoulder_r", "右后肩电影机位", "thrower", -135, 68, 92, "orbit_track"),
            ("over_shoulder_l", "左后肩电影机位", "thrower", -135, -68, 92, "orbit_track"),
            ("high_wide_r", "右后高位广角", "thrower", -195, 95, 165, "orbit_track"),
            ("high_wide_l", "左后高位广角", "thrower", -195, -95, 165, "orbit_track"),
            ("front_diag_r", "右前45°侧拍", "thrower", 115, 130, 100, "pan_track"),
            ("front_diag_l", "左前45°侧拍", "thrower", 115, -130, 100, "pan_track"),
            ("tight_indoor_r", "室内紧凑右肩位", "thrower", -76, 44, 74, "pan_track"),
            ("tight_indoor_l", "室内紧凑左肩位", "thrower", -76, -44, 74, "pan_track"),
            ("tight_front_r", "室内紧凑前侧位", "thrower", 72, 65, 76, "pan_track"),
            ("tight_front_l", "室内紧凑左前位", "thrower", 72, -65, 76, "pan_track"),
            ("mid_follow_r", "弹道中段右侧跟拍", "mid", -60, 145, 95, "arc_chase"),
            ("landing_back", "落点侧翼回望机位", "end", -165, 95, 145, "landing_watch"),
        ]

        candidates: List[Dict[str, Any]] = []
        for cid, label, anchor, f_off, r_off, z_off, cam_style in archetypes:
            if anchor == "thrower":
                ax, ay, az = px, py, pz
                # Prevent doorway/corridor ceiling clipping when thrower is near walls/arches
                if tight_indoor_spot and z_off > 82:
                    z_off = 80
            elif anchor == "mid":
                ax, ay, az = mid_xyz
            else:
                ax, ay, az = end_xyz

            cx = round(ax + fx * f_off + rx * r_off, 1)
            cy = round(ay + fy * f_off + ry * r_off, 1)
            cz = round(az + z_off, 1)
            cam_pos = (cx, cy, cz)

            # 1. Check if camera itself is inside solid wall
            in_wall = (not mask.is_open_world(cx, cy)) if mask else False
            clearance = mask.wall_clearance_units(cx, cy) if mask else 120.0

            # 2. Multi-ray wall occlusion test: camera -> thrower, camera -> flight mid, camera -> landing
            ray_thrower = mask.raycast_los(cam_pos, eye_p, margin_units=14.0) if mask else {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}
            ray_mid = mask.raycast_los(cam_pos, mid_xyz, margin_units=16.0, high_arc_exempt=True) if mask else {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}
            ray_end = mask.raycast_los(cam_pos, end_xyz, margin_units=18.0, high_arc_exempt=True) if mask else {"clear": True, "blocked_ratio": 0.0, "max_wall_run_u": 0.0, "hit_world": None}

            # 3. Quantitative scoring (0 ~ 100)
            score = 100.0
            reasons: List[str] = []

            if in_wall:
                score -= 78.0
                reasons.append("机位位于墙体内部")
            elif clearance < 22.0:
                score -= 22.0
                reasons.append(f"贴墙较近({clearance:.0f}u)")
            elif clearance < 40.0:
                score -= 8.0

            if not ray_thrower["clear"]:
                pen = min(48.0, 22.0 + ray_thrower["blocked_ratio"] * 60.0)
                score -= pen
                reasons.append(f"投掷者视线穿墙({ray_thrower['max_wall_run_u']:.0f}u)")
            if not ray_mid["clear"]:
                pen = min(24.0, 10.0 + ray_mid["blocked_ratio"] * 30.0)
                score -= pen
                reasons.append("弹道中段部分遮挡")
            if not ray_end["clear"]:
                pen = min(14.0, 6.0 + ray_end["blocked_ratio"] * 18.0)
                score -= pen
                reasons.append("落点方向有建筑遮挡")

            # Framing comfort bonus/penalty (pitch, distance, and doorway-safe shoulder preference)
            pitch0, yaw0 = _look_angles(cam_pos, eye_p)
            dist_thrower = math.hypot(cx - px, cy - py, cz - (pz + 60.0))
            if pitch0 > 46.0 or pitch0 < -35.0:
                score -= 8.0
            if anchor == "thrower" and 90.0 <= dist_thrower <= 230.0:
                score += 4.0
            if anchor == "thrower" and f_off < 0:
                # Over-shoulder / behind-thrower angles frame both the player AND throw direction best
                score += 3.0
            if tight_indoor_spot and cid.startswith("front_diag"):
                score -= 9.0
                reasons.append("门洞附近优先后肩视角防顶棚遮挡")

            score = round(_clamp(score, 0.0, 100.0), 1)
            occluded = in_wall or (not ray_thrower["clear"])

            # 4. Build smooth multi-keyframe camera path (throw setup -> release pan -> flight follow -> landing hold)
            keyframes = self._build_keyframes(cam_pos, eye_p, traj, lineup, cam_style, mask)

            candidates.append({
                "id": cid,
                "label": label,
                "style": cam_style,
                "cam_pos": [cx, cy, cz],
                "initial_angles": [pitch0, yaw0],
                "score": score,
                "occluded": occluded,
                "in_wall": in_wall,
                "clearance_u": clearance,
                "rays": {
                    "thrower": ray_thrower,
                    "mid": ray_mid,
                    "end": ray_end,
                },
                "reasons": reasons,
                "keyframes": keyframes,
            })

        candidates.sort(key=lambda c: (not c["occluded"], c["score"], c["clearance_u"]), reverse=True)
        for rank, c in enumerate(candidates, start=1):
            c["rank"] = rank

        best = candidates[0] if candidates else None
        needs_review = bool(not best or best["occluded"] or best["score"] < 78.0)

        return {
            "map_name": map_name,
            "mask_source": mask.source if mask else "none",
            "thrower_pos": [px, py, pz],
            "mid_pos": [round(v, 1) for v in mid_xyz],
            "end_pos": [round(v, 1) for v in end_xyz],
            "throw_tick": int(lineup.get("tick", 0)),
            "det_tick": int(lineup.get("det_tick", traj[-1][0])),
            "needs_human_review": needs_review,
            "best_id": best["id"] if best else "",
            "best_score": best["score"] if best else 0.0,
            "candidates": candidates,
        }

    def _pick_safe_landing_cam(
        self,
        cam_start: Tuple[float, float, float],
        end_xyz: Tuple[float, float, float],
        fx: float,
        fy: float,
        rx: float,
        ry: float,
        mask: Optional[MapWallMask],
    ) -> Tuple[float, float, float]:
        """Pick an elevated wall-free camera vantage near the grenade landing to showcase smoke bloom / molotov fire."""
        ex, ey, ez = end_xyz
        # Evaluate 6 elevated vantage candidates around the landing spot
        offsets = [
            (-210, 110, 165),
            (-210, -110, 165),
            (-240, 0, 195),
            (180, 120, 165),
            (180, -120, 165),
            (-140, 80, 130),
        ]
        best_pos = None
        best_score = -1e9
        for f_o, r_o, z_o in offsets:
            vx = round(ex + fx * f_o + rx * r_o, 1)
            vy = round(ey + fy * f_o + ry * r_o, 1)
            vz = round(ez + z_o, 1)
            if mask:
                if not mask.is_open_world(vx, vy):
                    continue
                clr = mask.wall_clearance_units(vx, vy)
                los = mask.raycast_los((vx, vy, vz), (ex, ey, ez + 28.0), margin_units=16.0, high_arc_exempt=True)
                sc = (100.0 if los["clear"] else 20.0) + min(100.0, clr)
            else:
                sc = 100.0
            if sc > best_score:
                best_score = sc
                best_pos = (vx, vy, vz)
        if best_pos is not None:
            return best_pos
        return (
            round(cam_start[0] + (ex - cam_start[0]) * 0.25, 1),
            round(cam_start[1] + (ey - cam_start[1]) * 0.25, 1),
            round(cam_start[2] + 45.0, 1),
        )

    def _build_keyframes(
        self,
        cam_start: Tuple[float, float, float],
        eye_p: Tuple[float, float, float],
        traj: List[Tuple[int, float, float, float]],
        lineup: Dict[str, Any],
        cam_style: str,
        mask: Optional[MapWallMask],
    ) -> List[Dict[str, Any]]:
        """Generate 6 smooth cinematic keyframes: thrower setup -> open-sky chase -> clear landing showcase."""
        throw_tick = int(lineup.get("tick", traj[0][0]))
        det_tick = int(lineup.get("det_tick", traj[-1][0]))
        if det_tick <= throw_tick + 12:
            det_tick = throw_tick + 96

        pre_tick = max(0, throw_tick - int(64 * 1.25))
        post_tick = det_tick + int(64 * 2.2)

        idx_40 = min(len(traj) - 1, max(1, int(len(traj) * 0.40)))
        idx_78 = min(len(traj) - 1, max(1, int(len(traj) * 0.78)))
        p40 = (traj[idx_40][1], traj[idx_40][2], traj[idx_40][3])
        p78 = (traj[idx_78][1], traj[idx_78][2], traj[idx_78][3])
        pend = (traj[-1][1], traj[-1][2], traj[-1][3])

        dx_f = pend[0] - eye_p[0]
        dy_f = pend[1] - eye_p[1]
        throw_dist = math.hypot(dx_f, dy_f)
        if throw_dist > 10.0:
            fx, fy = dx_f / throw_dist, dy_f / throw_dist
        else:
            yaw_r = math.radians(float(lineup.get("yaw", 0.0)))
            fx, fy = math.cos(yaw_r), math.sin(yaw_r)
        rx, ry = fy, -fx

        def lerp_pos(a, b, u):
            return (round(a[0] + (b[0] - a[0]) * u, 1), round(a[1] + (b[1] - a[1]) * u, 1), round(a[2] + (b[2] - a[2]) * u, 1))

        # For medium/long throws (> 420u), swoop smoothly from thrower -> open sky -> wall-free landing showcase!
        if throw_dist > 420.0 and cam_style != "landing_watch":
            landing_cam = self._pick_safe_landing_cam(cam_start, pend, fx, fy, rx, ry, mask)
            apex_z = max(pt[3] for pt in traj)
            # Mid-flight sky glide stays safely above rooftops & walls
            mid_cam = (
                round(cam_start[0] + (landing_cam[0] - cam_start[0]) * 0.45, 1),
                round(cam_start[1] + (landing_cam[1] - cam_start[1]) * 0.45, 1),
                round(max(cam_start[2] + 95.0, landing_cam[2] + 65.0, min(apex_z + 60.0, eye_p[2] + 340.0)), 1),
            )
            cam_release = lerp_pos(cam_start, mid_cam, 0.10)
            cam_approach = lerp_pos(mid_cam, landing_cam, 0.78)
            raw_kfs = [
                (pre_tick, cam_start, eye_p, 88.0),
                (throw_tick, cam_release, eye_p, 86.0),
                (traj[idx_40][0], mid_cam, p40, 86.0),
                (traj[idx_78][0], cam_approach, p78, 84.0),
                (det_tick, landing_cam, (pend[0], pend[1], pend[2] + 24.0), 82.0),
                (post_tick, landing_cam, (pend[0], pend[1], pend[2] + 24.0), 80.0),
            ]
        else:
            # Short throws: gentle wall-safe dolly drift keeping both thrower & landing framed
            drift_target = (
                cam_start[0] + (pend[0] - cam_start[0]) * 0.16,
                cam_start[1] + (pend[1] - cam_start[1]) * 0.16,
                cam_start[2] + 16.0,
            )
            if mask and (not mask.is_open_world(drift_target[0], drift_target[1]) or mask.wall_clearance_units(drift_target[0], drift_target[1]) < 24.0):
                drift_target = (cam_start[0], cam_start[1], cam_start[2] + 12.0)

            raw_kfs = [
                (pre_tick, cam_start, eye_p, 88.0),
                (throw_tick, lerp_pos(cam_start, drift_target, 0.25), eye_p, 86.0),
                (traj[idx_40][0], lerp_pos(cam_start, drift_target, 0.60), p40, 84.0),
                (traj[idx_78][0], lerp_pos(cam_start, drift_target, 0.85), p78, 82.0),
                (det_tick, drift_target, pend, 80.0),
                (post_tick, drift_target, pend, 80.0),
            ]

        # Enforce strictly increasing ticks for HLAE mirv_campath
        keyframes = []
        last_tk = -1
        for tk, cpos, look_tgt, fov in raw_kfs:
            if tk <= last_tk:
                tk = last_tk + 8
            last_tk = tk
            pitch, yaw = _look_angles(cpos, look_tgt)
            qw, qx, qy, qz = _euler_to_quat_source(pitch, yaw, 0.0)
            keyframes.append({
                "tick": tk,
                "time_sec": round(tk / 64.0, 4),
                "x": cpos[0],
                "y": cpos[1],
                "z": cpos[2],
                "pitch": pitch,
                "yaw": yaw,
                "roll": 0.0,
                "fov": fov,
                "quat": [qw, qx, qy, qz],
            })
        return keyframes

    @staticmethod
    def export_hlae_campath_xml(keyframes: List[Dict[str, Any]]) -> str:
        """Export standard HLAE `mirv_campath load` XML format with smooth spline interpolation."""
        lines = [
            '<?xml version="1.0" encoding="utf-8"?>',
            "<campath>",
            "  <points>",
        ]
        for kf in keyframes:
            qw, qx, qy, qz = kf["quat"]
            lines.append(
                f'    <p t="{kf["time_sec"]:.6f}" '
                f'x="{kf["x"]:.2f}" y="{kf["y"]:.2f}" z="{kf["z"]:.2f}" '
                f'qx="{qx:.6f}" qy="{qy:.6f}" qz="{qz:.6f}" qw="{qw:.6f}" '
                f'fov="{kf["fov"]:.2f}" />'
            )
        lines.extend([
            "  </points>",
            "</campath>",
        ])
        return "\n".join(lines)

    @staticmethod
    def export_hlae_script_cfg(xml_path: str, keyframes: List[Dict[str, Any]]) -> str:
        """Generate HLAE console CFG that activates mirv_campath for this grenade clip."""
        posix_xml = xml_path.replace("\\", "/")
        start_tk = keyframes[0]["tick"] if keyframes else 0
        end_tk = keyframes[-1]["tick"] if keyframes else 0
        lines = [
            "// Auto-generated HLAE Third-Person Utility Camera Script",
            "sv_cheats 1",
            "cl_demo_freecam 0",
            "demo_ui_mode 0",
            "spec_autodirector 0",
            "spec_overview_mode 0",
            "spec_mode 6",
            "mirv_campath clear",
            f'mirv_campath load "{posix_xml}"',
            "mirv_campath enable 1",
            f"// Active window: tick {start_tk} -> {end_tk}",
        ]
        if keyframes:
            k0 = keyframes[0]
            lines.append(f"spec_goto {k0['x']:.2f} {k0['y']:.2f} {k0['z']:.2f} {k0['pitch']:.2f} {k0['yaw']:.2f}")
        return "\n".join(lines)
