import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont


MACRO_SITES: Tuple[str, ...] = ("A区", "中路", "B区")
ECON_TYPES: Tuple[str, ...] = ("all", "pistol", "force", "full", "eco")

ECON_LABELS: Dict[str, str] = {
    "all": "全部回合",
    "pistol": "手枪局",
    "force": "强起/半起",
    "full": "长枪局",
    "eco": "ECO局",
}

MAP_CN: Dict[str, str] = {
    "de_mirage": "荒漠迷城",
    "de_inferno": "炼狱小镇",
    "de_dust2": "炙热沙城 II",
    "de_ancient": "远古遗迹",
    "de_anubis": "阿努比斯",
    "de_nuke": "核子危机",
    "de_overpass": "死亡游乐园",
    "de_vertigo": "殒命大厦",
    "de_train": "列车停放站",
    "de_cache": "死城之谜",
}

# Tactical callout zones calibrated in normalized [0..1, 0..1] radar coordinates:
#   rx = (wx - pos_x) / scale / 1024.0
#   ry = (pos_y - wy) / scale / 1024.0
# Optional fields:
#   z_min / z_max: world Z bounds for multi-level separation (e.g., Mirage Underpass vs Short, Nuke A vs B)
#   is_spawn: spawn/staging area excluded from 5-man team hit voting
#   site_anchor: preferred macro center on radar overlay
MAP_ZONES: Dict[str, List[Dict[str, Any]]] = {
    "de_mirage": [
        # B区 (B Apps upper floor z ~ -80..-120; Underpass below is z ~ -368..-220)
        {"macro": "B区", "name": "B包点", "cx": 0.22, "cy": 0.25, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "B区", "name": "B小/猫道", "cx": 0.42, "cy": 0.33, "rx": 0.09, "ry": 0.06, "ct_push": False, "z_min": -205.0},
        {"macro": "B区", "name": "超市/B门", "cx": 0.23, "cy": 0.41, "rx": 0.08, "ry": 0.08, "ct_push": False},
        {"macro": "B区", "name": "B二楼", "cx": 0.49, "cy": 0.20, "rx": 0.11, "ry": 0.06, "ct_push": True, "z_min": -185.0},
        {"macro": "B区", "name": "B二楼外/侧道", "cx": 0.69, "cy": 0.16, "rx": 0.09, "ry": 0.055, "ct_push": True, "z_min": -220.0},
        # 中路 (Underpass z ~ -368..-220; Connector z ~ -168..-240, below A Stairs z ~ -60..-100)
        {"macro": "中路", "name": "中路/VIP", "cx": 0.39, "cy": 0.46, "rx": 0.06, "ry": 0.06, "ct_push": False},
        {"macro": "中路", "name": "中路/下中", "cx": 0.48, "cy": 0.47, "rx": 0.05, "ry": 0.05, "ct_push": False, "z_max": -200.0},
        {"macro": "中路", "name": "中路/连接", "cx": 0.49, "cy": 0.56, "rx": 0.05, "ry": 0.06, "ct_push": False, "z_max": -125.0},
        {"macro": "中路", "name": "中路/梯子房", "cx": 0.39, "cy": 0.56, "rx": 0.05, "ry": 0.06, "ct_push": False},
        {"macro": "中路", "name": "中路/下水道", "cx": 0.45, "cy": 0.33, "rx": 0.07, "ry": 0.11, "ct_push": True, "z_max": -205.0},
        {"macro": "中路", "name": "中路/中远", "cx": 0.60, "cy": 0.45, "rx": 0.08, "ry": 0.07, "ct_push": True},
        {"macro": "中路", "name": "中路/匪口", "cx": 0.71, "cy": 0.41, "rx": 0.09, "ry": 0.11, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.87, "cy": 0.36, "rx": 0.06, "ry": 0.10, "ct_push": False, "is_spawn": True},
        # A区 (A Stairs & Palace upper z ~ -40..-100; Under Palace ground z ~ -168)
        {"macro": "A区", "name": "A跳台/楼梯", "cx": 0.54, "cy": 0.62, "rx": 0.055, "ry": 0.055, "ct_push": False, "z_min": -125.0},
        {"macro": "A区", "name": "拱门/警家", "cx": 0.43, "cy": 0.63, "rx": 0.07, "ry": 0.06, "ct_push": False},
        {"macro": "A区", "name": "警家/CT出生", "cx": 0.30, "cy": 0.70, "rx": 0.06, "ry": 0.09, "ct_push": False, "is_spawn": True},
        {"macro": "A区", "name": "警家/票亭", "cx": 0.42, "cy": 0.78, "rx": 0.07, "ry": 0.06, "ct_push": False},
        {"macro": "A区", "name": "A包点", "cx": 0.54, "cy": 0.74, "rx": 0.08, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "A包点/二楼下", "cx": 0.64, "cy": 0.74, "rx": 0.05, "ry": 0.05, "ct_push": False, "z_max": -120.0},
        {"macro": "A区", "name": "A包点/阳台", "cx": 0.63, "cy": 0.75, "rx": 0.045, "ry": 0.05, "ct_push": False, "z_min": -120.0},
        {"macro": "A区", "name": "A1/跳台口", "cx": 0.61, "cy": 0.66, "rx": 0.06, "ry": 0.05, "ct_push": False},
        {"macro": "A区", "name": "A1/A坡", "cx": 0.71, "cy": 0.63, "rx": 0.07, "ry": 0.06, "ct_push": True},
        {"macro": "A区", "name": "A2/二楼", "cx": 0.76, "cy": 0.76, "rx": 0.09, "ry": 0.06, "ct_push": True, "z_min": -120.0},
        {"macro": "A区", "name": "A2外/T坡", "cx": 0.84, "cy": 0.56, "rx": 0.06, "ry": 0.12, "ct_push": True},
    ],
    "de_inferno": [
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.49, "cy": 0.21, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "B区", "name": "棺材/警家B", "cx": 0.62, "cy": 0.16, "rx": 0.10, "ry": 0.07, "ct_push": False},
        {"macro": "B区", "name": "警家/B回防", "cx": 0.81, "cy": 0.26, "rx": 0.10, "ry": 0.10, "ct_push": False},
        {"macro": "B区", "name": "香蕉道", "cx": 0.42, "cy": 0.42, "rx": 0.08, "ry": 0.11, "ct_push": True},
        {"macro": "B区", "name": "香蕉道口/树位", "cx": 0.35, "cy": 0.56, "rx": 0.08, "ry": 0.08, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "匪口/T坡", "cx": 0.24, "cy": 0.68, "rx": 0.08, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.09, "cy": 0.69, "rx": 0.07, "ry": 0.10, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "中路/假中", "cx": 0.50, "cy": 0.69, "rx": 0.10, "ry": 0.07, "ct_push": True},
        {"macro": "中路", "name": "侧道/二楼口", "cx": 0.46, "cy": 0.80, "rx": 0.11, "ry": 0.07, "ct_push": True},
        {"macro": "中路", "name": "拱门/连接", "cx": 0.66, "cy": 0.58, "rx": 0.08, "ry": 0.09, "ct_push": False},
        # A区
        {"macro": "A区", "name": "A包点/大坑", "cx": 0.80, "cy": 0.68, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "A1/草车", "cx": 0.69, "cy": 0.69, "rx": 0.06, "ry": 0.07, "ct_push": False},
        {"macro": "A区", "name": "A二楼", "cx": 0.71, "cy": 0.79, "rx": 0.10, "ry": 0.06, "ct_push": True},
        {"macro": "A区", "name": "书房/警家A", "cx": 0.88, "cy": 0.50, "rx": 0.08, "ry": 0.12, "ct_push": False},
        {"macro": "A区", "name": "警家/CT出生", "cx": 0.90, "cy": 0.36, "rx": 0.06, "ry": 0.08, "ct_push": False, "is_spawn": True},
    ],
    "de_dust2": [
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.19, "cy": 0.14, "rx": 0.10, "ry": 0.10, "ct_push": False},
        {"macro": "B区", "name": "B洞/B1", "cx": 0.16, "cy": 0.36, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "B区", "name": "B外/小黑屋", "cx": 0.19, "cy": 0.54, "rx": 0.10, "ry": 0.10, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "中路/中门", "cx": 0.45, "cy": 0.28, "rx": 0.09, "ry": 0.10, "ct_push": False},
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.56, "cy": 0.21, "rx": 0.08, "ry": 0.08, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "中路/中远", "cx": 0.45, "cy": 0.50, "rx": 0.08, "ry": 0.11, "ct_push": True},
        {"macro": "中路", "name": "暗道/匪中", "cx": 0.36, "cy": 0.67, "rx": 0.09, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.40, "cy": 0.85, "rx": 0.12, "ry": 0.08, "ct_push": False, "is_spawn": True},
        # A区
        {"macro": "A区", "name": "A小/小道", "cx": 0.60, "cy": 0.34, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "A转中/斜坡", "cx": 0.68, "cy": 0.22, "rx": 0.07, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "A包点/平台", "cx": 0.80, "cy": 0.17, "rx": 0.10, "ry": 0.10, "ct_push": False},
        {"macro": "A区", "name": "A门/A大", "cx": 0.76, "cy": 0.43, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "A区", "name": "A大坑/匪A大", "cx": 0.84, "cy": 0.56, "rx": 0.09, "ry": 0.10, "ct_push": True},
    ],
    "de_ancient": [
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.31, "cy": 0.27, "rx": 0.10, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B小/洞穴", "cx": 0.21, "cy": 0.39, "rx": 0.07, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B坡/黑屋", "cx": 0.33, "cy": 0.47, "rx": 0.08, "ry": 0.09, "ct_push": True},
        {"macro": "B区", "name": "B外/水下", "cx": 0.26, "cy": 0.64, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "B区", "name": "警家/B转A", "cx": 0.40, "cy": 0.16, "rx": 0.08, "ry": 0.08, "ct_push": False},
        # 中路
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.51, "cy": 0.10, "rx": 0.09, "ry": 0.07, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "红屋/中后", "cx": 0.50, "cy": 0.30, "rx": 0.07, "ry": 0.08, "ct_push": False},
        {"macro": "中路", "name": "中路/甜甜圈", "cx": 0.59, "cy": 0.34, "rx": 0.07, "ry": 0.08, "ct_push": False},
        {"macro": "中路", "name": "中路/中门", "cx": 0.50, "cy": 0.46, "rx": 0.09, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "中路/中厅", "cx": 0.48, "cy": 0.62, "rx": 0.10, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.49, "cy": 0.86, "rx": 0.10, "ry": 0.08, "ct_push": False, "is_spawn": True},
        # A区
        {"macro": "A区", "name": "A包点", "cx": 0.73, "cy": 0.42, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "A小/神庙", "cx": 0.80, "cy": 0.28, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "A大厅/A主", "cx": 0.77, "cy": 0.59, "rx": 0.09, "ry": 0.10, "ct_push": True},
    ],
    "de_anubis": [
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.32, "cy": 0.49, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "小黑屋/连接", "cx": 0.42, "cy": 0.53, "rx": 0.07, "ry": 0.07, "ct_push": False},
        {"macro": "B区", "name": "B主/B坡", "cx": 0.32, "cy": 0.66, "rx": 0.09, "ry": 0.09, "ct_push": True},
        {"macro": "B区", "name": "B外/废墟", "cx": 0.26, "cy": 0.78, "rx": 0.10, "ry": 0.09, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.46, "cy": 0.17, "rx": 0.10, "ry": 0.08, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "警家/中后", "cx": 0.47, "cy": 0.29, "rx": 0.09, "ry": 0.07, "ct_push": False},
        {"macro": "中路", "name": "中路/中桥", "cx": 0.49, "cy": 0.42, "rx": 0.08, "ry": 0.08, "ct_push": False},
        {"macro": "中路", "name": "水下/运河", "cx": 0.62, "cy": 0.57, "rx": 0.08, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "中厅/匪中", "cx": 0.49, "cy": 0.66, "rx": 0.09, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.48, "cy": 0.89, "rx": 0.12, "ry": 0.07, "ct_push": False, "is_spawn": True},
        # A区
        {"macro": "A区", "name": "A包点", "cx": 0.78, "cy": 0.26, "rx": 0.09, "ry": 0.10, "ct_push": False},
        {"macro": "A区", "name": "天堂/警家A", "cx": 0.64, "cy": 0.21, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "A主/A大", "cx": 0.79, "cy": 0.47, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "A区", "name": "A船/水路", "cx": 0.70, "cy": 0.60, "rx": 0.08, "ry": 0.09, "ct_push": True},
    ],
    "de_nuke": [
        # Upper layer (A区 & 外场/中路)
        {"macro": "A区", "name": "A包点", "cx": 0.56, "cy": 0.50, "rx": 0.08, "ry": 0.08, "ct_push": False, "z_min": -495.0},
        {"macro": "A区", "name": "铁门/黄房", "cx": 0.46, "cy": 0.50, "rx": 0.07, "ry": 0.08, "ct_push": True, "z_min": -495.0},
        {"macro": "A区", "name": "天台/铁板", "cx": 0.56, "cy": 0.34, "rx": 0.09, "ry": 0.09, "ct_push": False, "z_min": -495.0},
        {"macro": "A区", "name": "警家/库房", "cx": 0.72, "cy": 0.48, "rx": 0.08, "ry": 0.09, "ct_push": False, "z_min": -495.0},
        {"macro": "A区", "name": "警家/CT出生", "cx": 0.82, "cy": 0.48, "rx": 0.07, "ry": 0.08, "ct_push": False, "z_min": -495.0, "is_spawn": True},
        {"macro": "中路", "name": "外场/蓝箱", "cx": 0.48, "cy": 0.63, "rx": 0.10, "ry": 0.07, "ct_push": True, "z_min": -495.0},
        {"macro": "中路", "name": "正门/红箱", "cx": 0.63, "cy": 0.62, "rx": 0.09, "ry": 0.07, "ct_push": False, "z_min": -495.0},
        {"macro": "中路", "name": "匪外/大厅", "cx": 0.34, "cy": 0.55, "rx": 0.09, "ry": 0.09, "ct_push": True, "z_min": -495.0},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.16, "cy": 0.54, "rx": 0.08, "ry": 0.08, "ct_push": False, "z_min": -495.0, "is_spawn": True},
        # Lower layer (B区)
        {"macro": "B区", "name": "B包点", "cx": 0.56, "cy": 0.52, "rx": 0.09, "ry": 0.09, "ct_push": False, "z_max": -495.0},
        {"macro": "B区", "name": "地下/斜坡", "cx": 0.45, "cy": 0.52, "rx": 0.08, "ry": 0.09, "ct_push": False, "z_max": -495.0},
        {"macro": "B区", "name": "管道/K1", "cx": 0.64, "cy": 0.55, "rx": 0.08, "ry": 0.08, "ct_push": False, "z_max": -495.0},
        {"macro": "B区", "name": "暗道/外场下", "cx": 0.50, "cy": 0.65, "rx": 0.10, "ry": 0.08, "ct_push": True, "z_max": -495.0},
    ],
    "de_overpass": [
        # A区
        {"macro": "A区", "name": "A包点", "cx": 0.47, "cy": 0.18, "rx": 0.10, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "警家/CT出生", "cx": 0.45, "cy": 0.10, "rx": 0.09, "ry": 0.07, "ct_push": False, "is_spawn": True},
        {"macro": "A区", "name": "厕所/A小", "cx": 0.38, "cy": 0.36, "rx": 0.09, "ry": 0.10, "ct_push": False},
        {"macro": "A区", "name": "喷泉/A大", "cx": 0.26, "cy": 0.58, "rx": 0.09, "ry": 0.12, "ct_push": True},
        {"macro": "A区", "name": "游乐园/匪口", "cx": 0.42, "cy": 0.72, "rx": 0.11, "ry": 0.09, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "下水道/连接", "cx": 0.55, "cy": 0.46, "rx": 0.08, "ry": 0.11, "ct_push": False},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.68, "cy": 0.87, "rx": 0.10, "ry": 0.08, "ct_push": False, "is_spawn": True},
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.72, "cy": 0.31, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "天桥/银行", "cx": 0.60, "cy": 0.25, "rx": 0.08, "ry": 0.08, "ct_push": False},
        {"macro": "B区", "name": "工地/B坡", "cx": 0.72, "cy": 0.48, "rx": 0.08, "ry": 0.10, "ct_push": True},
        {"macro": "B区", "name": "短管/水下", "cx": 0.64, "cy": 0.56, "rx": 0.07, "ry": 0.10, "ct_push": True},
        {"macro": "B区", "name": "B长/管道", "cx": 0.84, "cy": 0.54, "rx": 0.08, "ry": 0.12, "ct_push": True},
    ],
    "de_vertigo": [
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.22, "cy": 0.18, "rx": 0.10, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B后/警家", "cx": 0.39, "cy": 0.20, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "B区", "name": "B楼梯/B坡", "cx": 0.20, "cy": 0.43, "rx": 0.09, "ry": 0.11, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.55, "cy": 0.18, "rx": 0.08, "ry": 0.08, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "中路/电梯", "cx": 0.47, "cy": 0.36, "rx": 0.08, "ry": 0.10, "ct_push": False},
        {"macro": "中路", "name": "匪中/连接", "cx": 0.36, "cy": 0.48, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.38, "cy": 0.72, "rx": 0.12, "ry": 0.09, "ct_push": False, "is_spawn": True},
        # A区
        {"macro": "A区", "name": "A包点", "cx": 0.72, "cy": 0.57, "rx": 0.09, "ry": 0.10, "ct_push": False},
        {"macro": "A区", "name": "大厅/警家A", "cx": 0.58, "cy": 0.32, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "沙袋/A侧道", "cx": 0.58, "cy": 0.60, "rx": 0.08, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "A坡/斜坡", "cx": 0.76, "cy": 0.42, "rx": 0.08, "ry": 0.09, "ct_push": True},
        {"macro": "A区", "name": "匪A/吊车", "cx": 0.62, "cy": 0.72, "rx": 0.10, "ry": 0.08, "ct_push": True},
    ],
    "de_train": [
        # A区
        {"macro": "A区", "name": "A包点/红绿车", "cx": 0.55, "cy": 0.45, "rx": 0.11, "ry": 0.11, "ct_push": False},
        {"macro": "A区", "name": "白房/A小", "cx": 0.62, "cy": 0.22, "rx": 0.11, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "警家/红楼", "cx": 0.77, "cy": 0.45, "rx": 0.09, "ry": 0.11, "ct_push": False},
        {"macro": "A区", "name": "绿通/连接", "cx": 0.67, "cy": 0.61, "rx": 0.08, "ry": 0.09, "ct_push": False},
        {"macro": "A区", "name": "匪中/红房", "cx": 0.39, "cy": 0.32, "rx": 0.09, "ry": 0.09, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "匪家/待命", "cx": 0.15, "cy": 0.16, "rx": 0.10, "ry": 0.08, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "匪口/高台", "cx": 0.34, "cy": 0.46, "rx": 0.08, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "中路/电箱", "cx": 0.44, "cy": 0.56, "rx": 0.08, "ry": 0.09, "ct_push": False},
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.88, "cy": 0.76, "rx": 0.08, "ry": 0.10, "ct_push": False, "is_spawn": True},
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.56, "cy": 0.79, "rx": 0.12, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B后/黑房", "cx": 0.78, "cy": 0.80, "rx": 0.09, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B坡/B外", "cx": 0.33, "cy": 0.75, "rx": 0.09, "ry": 0.10, "ct_push": True},
        {"macro": "B区", "name": "B一楼/二楼", "cx": 0.36, "cy": 0.62, "rx": 0.08, "ry": 0.09, "ct_push": True},
    ],
    "de_cache": [
        # A区
        {"macro": "A区", "name": "A包点/红箱", "cx": 0.33, "cy": 0.29, "rx": 0.09, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "叉车/黄门", "cx": 0.43, "cy": 0.37, "rx": 0.07, "ry": 0.07, "ct_push": False},
        {"macro": "A区", "name": "警家/A后", "cx": 0.23, "cy": 0.32, "rx": 0.08, "ry": 0.08, "ct_push": False},
        {"macro": "A区", "name": "A厅/A主", "cx": 0.55, "cy": 0.25, "rx": 0.09, "ry": 0.08, "ct_push": True},
        {"macro": "A区", "name": "A小/门厅", "cx": 0.53, "cy": 0.35, "rx": 0.08, "ry": 0.07, "ct_push": True},
        # 中路
        {"macro": "中路", "name": "警家/CT出生", "cx": 0.10, "cy": 0.44, "rx": 0.07, "ry": 0.08, "ct_push": False, "is_spawn": True},
        {"macro": "中路", "name": "警家/Z字", "cx": 0.24, "cy": 0.50, "rx": 0.07, "ry": 0.06, "ct_push": False},
        {"macro": "中路", "name": "中路/白房", "cx": 0.42, "cy": 0.50, "rx": 0.08, "ry": 0.07, "ct_push": False},
        {"macro": "中路", "name": "通风管/连接", "cx": 0.39, "cy": 0.59, "rx": 0.05, "ry": 0.045, "ct_push": False},
        {"macro": "中路", "name": "中路/匪中", "cx": 0.62, "cy": 0.52, "rx": 0.10, "ry": 0.09, "ct_push": True},
        {"macro": "中路", "name": "匪家/待命", "cx": 0.89, "cy": 0.58, "rx": 0.08, "ry": 0.10, "ct_push": False, "is_spawn": True},
        # B区
        {"macro": "B区", "name": "B包点", "cx": 0.34, "cy": 0.74, "rx": 0.10, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "树位/警家B", "cx": 0.22, "cy": 0.70, "rx": 0.08, "ry": 0.09, "ct_push": False},
        {"macro": "B区", "name": "B厅/B主", "cx": 0.54, "cy": 0.75, "rx": 0.09, "ry": 0.08, "ct_push": True},
        {"macro": "B区", "name": "B外/二楼", "cx": 0.68, "cy": 0.72, "rx": 0.09, "ry": 0.09, "ct_push": True},
    ],
}

# Clean anchor points for drawing macro probability rings & arrows on radar
MACRO_ANCHORS: Dict[str, Dict[str, Tuple[float, float]]] = {
    "de_mirage": {"A区": (0.56, 0.73), "中路": (0.52, 0.45), "B区": (0.25, 0.26), "T_SPAWN": (0.86, 0.36), "CT_SPAWN": (0.30, 0.70)},
    "de_inferno": {"A区": (0.78, 0.69), "中路": (0.50, 0.69), "B区": (0.49, 0.22), "T_SPAWN": (0.10, 0.69), "CT_SPAWN": (0.89, 0.36)},
    "de_dust2": {"A区": (0.79, 0.19), "中路": (0.45, 0.36), "B区": (0.19, 0.15), "T_SPAWN": (0.40, 0.85), "CT_SPAWN": (0.56, 0.21)},
    "de_ancient": {"A区": (0.73, 0.42), "中路": (0.50, 0.46), "B区": (0.31, 0.27), "T_SPAWN": (0.49, 0.86), "CT_SPAWN": (0.51, 0.10)},
    "de_anubis": {"A区": (0.78, 0.26), "中路": (0.49, 0.48), "B区": (0.32, 0.49), "T_SPAWN": (0.48, 0.88), "CT_SPAWN": (0.46, 0.17)},
    "de_nuke": {"A区": (0.56, 0.46), "中路": (0.49, 0.63), "B区": (0.56, 0.56), "T_SPAWN": (0.16, 0.54), "CT_SPAWN": (0.82, 0.48)},
    "de_overpass": {"A区": (0.44, 0.22), "中路": (0.55, 0.46), "B区": (0.72, 0.33), "T_SPAWN": (0.68, 0.87), "CT_SPAWN": (0.45, 0.10)},
    "de_vertigo": {"A区": (0.72, 0.56), "中路": (0.46, 0.38), "B区": (0.22, 0.20), "T_SPAWN": (0.38, 0.72), "CT_SPAWN": (0.55, 0.18)},
    "de_train": {"A区": (0.56, 0.44), "中路": (0.44, 0.55), "B区": (0.56, 0.79), "T_SPAWN": (0.15, 0.16), "CT_SPAWN": (0.88, 0.76)},
    "de_cache": {"A区": (0.35, 0.25), "中路": (0.44, 0.52), "B区": (0.35, 0.79), "T_SPAWN": (0.89, 0.58), "CT_SPAWN": (0.10, 0.44)},
}

# Palette for consistent Radar + Bar chart visuals
SITE_COLORS: Dict[str, Tuple[int, int, int]] = {
    "A区": (56, 189, 248),   # Sky blue
    "中路": (167, 139, 250), # Violet
    "B区": (245, 158, 11),   # Amber
}

ECON_COLORS: Dict[str, Tuple[int, int, int]] = {
    "pistol": (244, 114, 182), # Pink/Magenta
    "force": (251, 146, 60),   # Orange
    "full": (34, 211, 238),    # Cyan
    "eco": (148, 163, 184),    # Slate
}


def _blend_rgb(fg: Tuple[int, int, int], bg: Tuple[int, int, int], alpha: float) -> Tuple[int, int, int]:
    a = max(0.0, min(1.0, float(alpha)))
    return (
        int(round(fg[0] * a + bg[0] * (1.0 - a))),
        int(round(fg[1] * a + bg[1] * (1.0 - a))),
        int(round(fg[2] * a + bg[2] * (1.0 - a))),
    )


def _rects_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float], pad: float = 4.0) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def _safe_filename_part(name: str, max_len: int = 32) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name or "player")).strip(" ._")
    cleaned = re.sub(r"\s+", "_", cleaned)
    return (cleaned[:max_len] or "player").strip("._")


def _largest_remainder_pct(counts: Dict[str, int], keys: Tuple[str, ...] = MACRO_SITES) -> Dict[str, int]:
    """Convert raw integer counts into integer percentages that sum cleanly to 100 (or 0 if total == 0)."""
    total = sum(counts.get(k, 0) for k in keys)
    if total <= 0:
        return {k: 0 for k in keys}
    raw = {k: counts.get(k, 0) * 100.0 / total for k in keys}
    floored = {k: int(math.floor(raw[k])) for k in keys}
    remainder = 100 - sum(floored.values())
    order = sorted(keys, key=lambda k: (raw[k] - floored[k], counts.get(k, 0)), reverse=True)
    for i in range(remainder):
        floored[order[i % len(order)]] += 1
    return floored


def _confidence_label(n: int, top_pct: int) -> str:
    if n >= 10 or (n >= 8 and top_pct >= 60):
        return "高"
    if n >= 4:
        return "中"
    return "低"


def _sample_pts_window(points: List[List[float]], t_min: float, t_max: float) -> List[List[float]]:
    return [pt for pt in points if len(pt) >= 4 and t_min <= float(pt[3]) <= t_max]


def _interp_pt(points: List[List[float]], target_sec: float) -> Optional[List[float]]:
    """Interpolate [x, y, z, sec, yaw] at target_sec if player was alive."""
    if not points:
        return None
    if target_sec < float(points[0][3]) - 0.5:
        return None
    if target_sec > float(points[-1][3]) + 0.5:
        return None
    if target_sec <= float(points[0][3]):
        return points[0]
    if target_sec >= float(points[-1][3]):
        return points[-1]
    for i in range(len(points) - 1):
        p0, p1 = points[i], points[i + 1]
        t0, t1 = float(p0[3]), float(p1[3])
        if t0 <= target_sec <= t1:
            span = max(1e-4, t1 - t0)
            u = (target_sec - t0) / span
            return [
                p0[0] + (p1[0] - p0[0]) * u,
                p0[1] + (p1[1] - p0[1]) * u,
                p0[2] + (p1[2] - p0[2]) * u,
                target_sec,
                p0[4] if len(p0) > 4 else 0.0,
            ]
    return points[-1]


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyh.ttc"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyhbd.ttc"]
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> float:
    try:
        return float(draw.textlength(text, font=font))
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


def _truncate_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: float) -> str:
    if _text_width(draw, text, font) <= max_w:
        return text
    s = text
    while s and _text_width(draw, s + "…", font) > max_w:
        s = s[:-1]
    return (s + "…") if s else ""


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: float, max_lines: int = 2) -> List[str]:
    """CJK-aware greedy pixel-width text wrapper."""
    if not text:
        return []
    lines: List[str] = []
    cur = ""
    for ch in str(text):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            if len(lines) >= max_lines:
                break
            continue
        test = cur + ch
        if _text_width(draw, test, font) <= max_w:
            cur = test
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines - 1:
                # Last allowed line will absorb & truncate remainder below
                idx = text.find(ch, len("".join(lines)))
                rem = text[idx:] if idx >= 0 else ch
                lines.append(_truncate_text(draw, rem, font, max_w))
                return lines[:max_lines]
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


class OpponentScoutingEngine:
    """
    Pure geometry & empirical statistics scouting engine for CS2 cached demos.
    Zero LLM / AI / network calls.
    """

    def __init__(self, cache_dir: Path, static_dir: Path, exports_dir: Path):
        self.cache_dir = Path(cache_dir)
        self.static_dir = Path(static_dir)
        self.exports_dir = Path(exports_dir)
        self.cards_dir = self.exports_dir / "scouting_cards"
        self.map_data_path = self.static_dir / "maps" / "map-data.json"
        self.map_data: Dict[str, Dict[str, Any]] = self._load_map_data()
        # Lightweight cache keyed by filename -> (mtime_ns, size, has_traj, data)
        self._demo_cache: Dict[str, Tuple[int, int, int, Dict[str, Any]]] = {}
        self._fallback_bounds: Dict[str, Tuple[float, float, float, float]] = {}

    def _load_map_data(self) -> Dict[str, Dict[str, Any]]:
        if not self.map_data_path.is_file():
            return {}
        try:
            data = json.loads(self.map_data_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _ensure_fallback_bounds(self, map_name: str, demos: List[Dict[str, Any]]) -> Tuple[float, float, float, float]:
        if map_name in self._fallback_bounds:
            return self._fallback_bounds[map_name]
        min_x = min_y = float("inf")
        max_x = max_y = float("-inf")
        for d in demos:
            if d.get("map_name") != map_name:
                continue
            for r in d.get("rounds", []):
                for pts in (r.get("opening_paths") or {}).values():
                    for pt in pts:
                        if len(pt) >= 2:
                            x, y = float(pt[0]), float(pt[1])
                            if x < min_x:
                                min_x = x
                            if x > max_x:
                                max_x = x
                            if y < min_y:
                                min_y = y
                            if y > max_y:
                                max_y = y
        if not math.isfinite(min_x) or max_x <= min_x or max_y <= min_y:
            bounds = (-2500.0, 2500.0, -2500.0, 2500.0)
        else:
            pad_x = (max_x - min_x) * 0.08
            pad_y = (max_y - min_y) * 0.08
            bounds = (min_x - pad_x, max_x + pad_x, min_y - pad_y, max_y + pad_y)
        self._fallback_bounds[map_name] = bounds
        return bounds

    def world_to_norm(self, map_name: str, wx: float, wy: float) -> Tuple[float, float]:
        meta = self.map_data.get(map_name)
        if meta and meta.get("scale"):
            scale = float(meta["scale"])
            rx = (float(wx) - float(meta["pos_x"])) / scale / 1024.0
            ry = (float(meta["pos_y"]) - float(wy)) / scale / 1024.0
            return (max(0.0, min(1.0, rx)), max(0.0, min(1.0, ry)))
        bounds = self._fallback_bounds.get(map_name, (-2500.0, 2500.0, -2500.0, 2500.0))
        min_x, max_x, min_y, max_y = bounds
        rx = (float(wx) - min_x) / max(1.0, max_x - min_x)
        ry = (max_y - float(wy)) / max(1.0, max_y - min_y)
        return (max(0.0, min(1.0, rx)), max(0.0, min(1.0, ry)))

    def classify_zone(
        self,
        map_name: str,
        wx: float,
        wy: float,
        wz: Optional[float] = None,
    ) -> Dict[str, Any]:
        nx, ny = self.world_to_norm(map_name, wx, wy)
        return self.classify_norm_zone(map_name, nx, ny, wz)

    def classify_norm_zone(
        self,
        map_name: str,
        nx: float,
        ny: float,
        wz: Optional[float] = None,
    ) -> Dict[str, Any]:
        zones = MAP_ZONES.get(map_name)
        if not zones:
            # Smart generic fallback for unknown workshop maps: spatial thirds across X axis
            if nx < 0.36:
                return {"macro": "B区", "name": "左侧通道/B侧", "cx": 0.22, "cy": 0.50, "rx": 0.16, "ry": 0.35, "ct_push": False, "is_spawn": False}
            if nx > 0.64:
                return {"macro": "A区", "name": "右侧通道/A侧", "cx": 0.78, "cy": 0.50, "rx": 0.16, "ry": 0.35, "ct_push": False, "is_spawn": False}
            return {"macro": "中路", "name": "中央区域/中路", "cx": 0.50, "cy": 0.50, "rx": 0.16, "ry": 0.35, "ct_push": False, "is_spawn": False}

        # Filter by Z bounds when available (critical for Nuke A/B overlap and Mirage Short/Underpass)
        candidates = []
        if wz is not None:
            for z in zones:
                zmin = z.get("z_min")
                zmax = z.get("z_max")
                if zmin is not None and float(wz) < float(zmin):
                    continue
                if zmax is not None and float(wz) > float(zmax):
                    continue
                candidates.append(z)
        if not candidates:
            candidates = zones

        best_z = candidates[0]
        best_d = float("inf")
        for z in candidates:
            dx = (nx - float(z["cx"])) / max(0.01, float(z["rx"]))
            dy = (ny - float(z["cy"])) / max(0.01, float(z["ry"]))
            d = math.hypot(dx, dy)
            if d < best_d:
                best_d = d
                best_z = z
        return best_z

    def _has_v7_trajectory(self, data: Dict[str, Any]) -> int:
        for r in data.get("rounds", [])[:6]:
            for lu in r.get("lineups", []):
                if lu.get("trajectory"):
                    return 1
        return 0

    def _load_dedup_matches(self) -> List[Dict[str, Any]]:
        """
        Load all cached JSON demos and strictly deduplicate identical matches by:
          (map_name, len(rounds), rounds[0]["freeze_end_tick"], sorted player steamids)
        keeping the newest v7 cache file.
        """
        if not self.cache_dir.is_dir():
            return []

        entries_by_sig: Dict[Tuple[Any, ...], Tuple[Tuple[int, int, int], Dict[str, Any]]] = {}

        for p in sorted(self.cache_dir.glob("*.json")):
            try:
                st = p.stat()
            except OSError:
                continue

            cached = self._demo_cache.get(p.name)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                has_traj = cached[2]
                data = cached[3]
            else:
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                has_traj = self._has_v7_trajectory(data)
                self._demo_cache[p.name] = (st.st_mtime_ns, st.st_size, has_traj, data)

            rounds = data.get("rounds") or []
            if not rounds:
                continue
            r0 = rounds[0]
            r0_players = r0.get("players") or []
            if not r0_players:
                continue
            map_name = str(data.get("map_name") or "unknown").lower()
            sids = tuple(sorted(str(pl.get("steamid", "")) for pl in r0_players if pl.get("steamid")))
            if not sids:
                continue
            sig = (map_name, len(rounds), int(r0.get("freeze_end_tick") or 0), sids)

            demo_id = str(data.get("id") or p.stem)
            wrapped = {
                "demo_id": demo_id,
                "filename": str(data.get("filename") or p.name),
                "cache_file": p.name,
                "map_name": map_name,
                "data": data,
            }
            rank = (has_traj, int(st.st_mtime_ns), int(st.st_size))
            prev = entries_by_sig.get(sig)
            if prev is None or rank > prev[0]:
                entries_by_sig[sig] = (rank, wrapped)

        # Newest first for deterministic presentation
        items = sorted(entries_by_sig.values(), key=lambda x: x[0][1], reverse=True)
        return [it[1] for it in items]

    def _collect_match_players(self, match_data: Dict[str, Any]) -> List[Dict[str, str]]:
        seen: Dict[str, str] = {}
        for p in match_data.get("players") or []:
            sid = str(p.get("steamid") or "").strip()
            if sid and sid != "0":
                seen[sid] = str(p.get("name") or sid)
        if not seen:
            for r in match_data.get("rounds") or []:
                for p in r.get("players") or []:
                    sid = str(p.get("steamid") or "").strip()
                    if sid and sid != "0":
                        seen[sid] = str(p.get("name") or sid)
        return [{"steamid": sid, "name": name} for sid, name in seen.items()]

    def list_scoutable_players(self, map_name: str = "ALL") -> Dict[str, Any]:
        matches = self._load_dedup_matches()
        map_counts: Counter = Counter()
        for m in matches:
            map_counts[m["map_name"]] += 1

        all_maps = sorted(map_counts.keys(), key=lambda mn: (-map_counts[mn], mn))
        filter_map = (map_name or "ALL").strip()
        is_all = filter_map.upper() == "ALL"
        filter_lower = filter_map.lower()

        filtered_matches = [m for m in matches if is_all or m["map_name"] == filter_lower]

        matches_out: List[Dict[str, Any]] = []
        player_agg: Dict[str, Dict[str, Any]] = {}

        for m in filtered_matches:
            d = m["data"]
            rounds = d.get("rounds") or []
            p_list = self._collect_match_players(d)
            matches_out.append({
                "demo_id": m["demo_id"],
                "filename": m["filename"],
                "map_name": m["map_name"],
                "map_cn": MAP_CN.get(m["map_name"], m["map_name"]),
                "rounds": len(rounds),
                "final_score": d.get("final_score", {"ct": 0, "t": 0}),
                "players": p_list,
            })
            for p in p_list:
                sid = p["steamid"]
                rec = player_agg.get(sid)
                if rec is None:
                    rec = {
                        "steamid": sid,
                        "name": p["name"],
                        "maps": defaultdict(int),
                        "total_matches": 0,
                        "total_rounds": 0,
                    }
                    player_agg[sid] = rec
                rec["maps"][m["map_name"]] += 1
                rec["total_matches"] += 1
                rec["total_rounds"] += len(rounds)

        players_out = []
        for rec in player_agg.values():
            players_out.append({
                "steamid": rec["steamid"],
                "name": rec["name"],
                "maps": dict(rec["maps"]),
                "total_matches": rec["total_matches"],
                "total_rounds": rec["total_rounds"],
            })
        players_out.sort(key=lambda x: (-x["total_matches"], -x["total_rounds"], x["name"].lower()))

        return {
            "maps": all_maps,
            "map_counts": dict(map_counts),
            "matches": matches_out,
            "players": players_out,
        }

    def _resolve_target(
        self,
        matches: List[Dict[str, Any]],
        map_name: str,
        target_query: str,
        demo_ids: Optional[List[str]] = None,
    ) -> Tuple[Optional[str], Optional[str], str, List[Dict[str, Any]]]:
        q = str(target_query or "").strip()
        if not q:
            return (None, None, map_name, [])
        q_lower = q.lower()
        allowed_ids = {str(x).strip() for x in demo_ids if str(x).strip()} if demo_ids else None

        req_map = (map_name or "ALL").strip().lower()
        pool = [
            m for m in matches
            if (allowed_ids is None or m["demo_id"] in allowed_ids)
            and (req_map == "all" or m["map_name"] == req_map)
        ]
        if not pool:
            return (None, None, req_map, [])

        # Gather matching (sid, name) -> list of matches
        cand_matches: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        cand_name: Dict[str, str] = {}
        exact_sid_match = None
        exact_name_sids: set = set()

        for m in pool:
            for p in self._collect_match_players(m["data"]):
                sid, name = p["steamid"], p["name"]
                if sid == q:
                    exact_sid_match = sid
                    cand_name[sid] = name
                    cand_matches[sid].append(m)
                elif q_lower in name.lower():
                    cand_name[sid] = name
                    cand_matches[sid].append(m)
                    if name.lower() == q_lower:
                        exact_name_sids.add(sid)

        if not cand_matches:
            return (None, None, req_map, [])

        if exact_sid_match:
            chosen_sid = exact_sid_match
        else:
            chosen_sid = max(
                cand_matches.keys(),
                key=lambda s: (
                    1 if s in exact_name_sids else 0,
                    len(cand_matches[s]),
                    sum(len(m["data"].get("rounds") or []) for m in cand_matches[s]),
                ),
            )

        selected = cand_matches[chosen_sid]
        if req_map == "all":
            mc = Counter(m["map_name"] for m in selected)
            req_map = mc.most_common(1)[0][0]
            selected = [m for m in selected if m["map_name"] == req_map]

        return (chosen_sid, cand_name[chosen_sid], req_map, selected)

    def _classify_player_primary_zone(
        self,
        map_name: str,
        pts: List[List[float]],
        t_min: float = 12.0,
        t_max: float = 20.0,
        side: str = "T",
    ) -> Optional[Dict[str, Any]]:
        if not pts:
            return None
        win_pts = _sample_pts_window(pts, t_min, t_max)
        if not win_pts:
            # Player died early or path ended before window: use latest alive points
            win_pts = pts[-min(3, len(pts)):]

        zone_weights: Dict[Tuple[str, str], float] = defaultdict(float)
        zone_ref: Dict[Tuple[str, str], Dict[str, Any]] = {}
        spawn_pt = pts[0]

        for pt in win_pts:
            if len(pt) < 4:
                continue
            wx, wy = float(pt[0]), float(pt[1])
            wz = float(pt[2]) if len(pt) >= 3 else None
            sec = float(pt[3])
            z = self.classify_zone(map_name, wx, wy, wz)
            # Slightly prioritize mid-window stability (14..18s)
            w = 1.5 if (t_min + 2.0 <= sec <= t_max - 2.0) else 1.0
            key = (z["macro"], z["name"])
            zone_weights[key] += w
            zone_ref[key] = z

        if not zone_weights:
            return None

        best_key = max(zone_weights.keys(), key=lambda k: zone_weights[k])
        best_z = zone_ref[best_key]
        last_pt = win_pts[-1]
        disp = math.hypot(float(last_pt[0]) - float(spawn_pt[0]), float(last_pt[1]) - float(spawn_pt[1]))
        return {
            "macro": best_z["macro"],
            "name": best_z["name"],
            "ct_push": bool(best_z.get("ct_push", False)),
            "is_spawn": bool(best_z.get("is_spawn", False)) and disp < 300.0,
            "x": float(last_pt[0]),
            "y": float(last_pt[1]),
            "z": float(last_pt[2]) if len(last_pt) >= 3 else 0.0,
            "sec": float(last_pt[3]),
            "disp_from_spawn": disp,
            "side": side,
        }

    def _round_econ_type(self, r: Dict[str, Any], side: str) -> str:
        ec = (r.get("economy") or {}).get(side) or {}
        et = str(ec.get("type") or "").lower()
        if et in ("pistol", "eco", "force", "full"):
            return et
        if r.get("is_pistol"):
            return "pistol"
        avg = float(ec.get("avg") or 0.0)
        if avg <= 0:
            return "full"
        if avg < 1600:
            return "eco"
        if avg < 3600:
            return "force"
        return "full"

    def _format_lane_shape(self, counts: Dict[str, int], side: str) -> str:
        a = counts.get("A区", 0)
        m = counts.get("中路", 0)
        b = counts.get("B区", 0)
        if side == "CT":
            tag = f"{a}A-{m}中-{b}B"
            if b >= 3:
                return f"{tag} (重B)"
            if a >= 3:
                return f"{tag} (重A)"
            if m >= 2 and a >= 1 and b >= 1:
                return f"{tag} (抢中)"
            return tag
        # T side
        mx_k = max(("A区", "中路", "B区"), key=lambda k: counts.get(k, 0))
        mx_v = counts.get(mx_k, 0)
        if mx_v >= 4:
            return f"{mx_v}人抱团{mx_k}"
        if mx_v == 3:
            return f"3人主攻{mx_k}"
        return f"{a}A-{m}中-{b}B 默认"

    def _sample_team_frame_zones(
        self,
        resolved_map: str,
        r: Dict[str, Any],
        slot_to_sid: Dict[int, str],
        tick_rate: float,
        t_min: float,
        t_max: float,
    ) -> Dict[str, List[Tuple[str, str, float]]]:
        """Sample alive players from full-round `frames` between [t_min, t_max] sec after freeze_end_tick."""
        frames = r.get("frames") or []
        freeze_tick = int(r.get("freeze_end_tick") or 0)
        if not frames or freeze_tick <= 0 or not slot_to_sid:
            return {}
        min_tick = freeze_tick + int(t_min * tick_rate)
        max_tick = freeze_tick + int(t_max * tick_rate)
        per_sid: Dict[str, List[Tuple[str, str, float]]] = defaultdict(list)
        # Step through frames coarsely (~every 0.5s) to stay fast across 20+ matches
        last_used_tick = -10**9
        step_ticks = max(1, int(0.5 * tick_rate))
        for fr in frames:
            if not isinstance(fr, (list, tuple)) or len(fr) < 2:
                continue
            tk = int(fr[0])
            if tk < min_tick:
                continue
            if tk > max_tick:
                break
            if tk - last_used_tick < step_ticks:
                continue
            last_used_tick = tk
            sec = (tk - freeze_tick) / tick_rate
            for pl in fr[1]:
                if not isinstance(pl, (list, tuple)) or len(pl) < 7:
                    continue
                slot = int(pl[0])
                sid = slot_to_sid.get(slot)
                if not sid:
                    continue
                hp = float(pl[5])
                alive = int(pl[6])
                if alive == 0 or hp <= 0:
                    continue
                z = self.classify_zone(resolved_map, float(pl[1]), float(pl[2]), float(pl[3]))
                if z.get("is_spawn"):
                    continue
                per_sid[sid].append((z["macro"], z["name"], sec))
        return per_sid

    def _build_prediction_cell(
        self,
        recs: List[Dict[str, Any]],
        side: str,
        econ: str,
    ) -> Dict[str, Any]:
        n = len(recs)
        if n == 0:
            return {
                "side": side,
                "econ": econ,
                "econ_label": ECON_LABELS.get(econ, econ),
                "n": 0,
                "wins": 0,
                "win_rate_pct": 0.0,
                "macro_probs": {"A区": 0, "中路": 0, "B区": 0},
                "counts": {"A区": 0, "中路": 0, "B区": 0},
                "avg_defenders": {"A区": 0.0, "中路": 0.0, "B区": 0.0},
                "via_mid_count": 0,
                "target_macro_probs": {"A区": 0, "中路": 0, "B区": 0},
                "target_counts": {"A区": 0, "中路": 0, "B区": 0},
                "plant_counts": {"A区": 0, "B区": 0},
                "subzone_counts": [],
                "top_zone": "-",
                "top_subzone": "-",
                "avg_shape": "-",
                "ct_balanced": False,
                "prediction_headline": f"暂无{ECON_LABELS.get(econ, econ)}样本",
                "confidence": "低",
            }

        wins = sum(1 for x in recs if x["is_win"])
        macro_counts = {k: 0 for k in MACRO_SITES}
        ct_manpower_sum = {k: 0 for k in MACRO_SITES}
        target_macro_counts = {k: 0 for k in MACRO_SITES}
        subzone_counter: Counter = Counter()
        subzone_macro: Dict[str, str] = {}
        shape_counter: Counter = Counter()
        plant_counts = {"A区": 0, "B区": 0}
        via_mid_count = 0

        for x in recs:
            if x["team_macro"] in macro_counts:
                macro_counts[x["team_macro"]] += 1
            lc = x.get("lane_counts") or {}
            for k in MACRO_SITES:
                ct_manpower_sum[k] += int(lc.get(k, 0))
            if x.get("via_mid"):
                via_mid_count += 1
            if x["target_macro"] in target_macro_counts:
                target_macro_counts[x["target_macro"]] += 1
            if x["target_subzone"]:
                subzone_counter[x["target_subzone"]] += 1
                subzone_macro[x["target_subzone"]] = x["target_macro"]
            if x["lane_shape"]:
                shape_counter[x["lane_shape"]] += 1
            if x.get("bomb_site") in plant_counts:
                plant_counts[x["bomb_site"]] += 1

        avg_defenders = {k: round(ct_manpower_sum[k] / float(n), 1) for k in MACRO_SITES}
        if side == "CT" and sum(ct_manpower_sum.values()) > 0:
            # CT side: true 5-man pre-contact defender manpower share (zero A==B tie bias!)
            macro_probs = _largest_remainder_pct(ct_manpower_sum)
            display_counts = ct_manpower_sum
        else:
            macro_probs = _largest_remainder_pct(macro_counts)
            display_counts = macro_counts

        target_macro_probs = _largest_remainder_pct(target_macro_counts)
        top_zone = max(MACRO_SITES, key=lambda k: (macro_probs[k], display_counts[k]))
        top_subzone = subzone_counter.most_common(1)[0][0] if subzone_counter else "-"
        top_pct = macro_probs[top_zone]
        confidence = _confidence_label(n, top_pct)

        subzone_list = [
            {
                "name": name,
                "macro": subzone_macro.get(name, ""),
                "count": cnt,
                "pct": round(cnt * 100.0 / n, 1),
            }
            for name, cnt in subzone_counter.most_common(5)
        ]

        avg_shape = shape_counter.most_common(1)[0][0] if shape_counter else "-"
        sample_note = f" · 样本较少(n={n})" if n <= 2 else ""
        ct_balanced = False
        if side == "T":
            mid_tag = f"，含{via_mid_count}局中夹" if (via_mid_count > 0 and top_zone != "中路") else ""
            headline = f"主攻 {top_zone} ({top_pct}%{mid_tag}) · 本人常走 {top_subzone}{sample_note}"
        else:
            pa, pm, pb = macro_probs["A区"], macro_probs["中路"], macro_probs["B区"]
            if abs(pa - pb) <= 6 and pm <= 30:
                ct_balanced = True
                headline = f"均衡默认 ({avg_shape}) · 本人常守 {top_subzone}{sample_note}"
            elif pm >= 32 and pm >= max(pa, pb) - 4:
                headline = f"偏重抢中 ({avg_shape}) · 本人常守 {top_subzone}{sample_note}"
            else:
                heavy = "B区" if pb > pa else "A区"
                headline = f"偏重 {heavy} 布防 ({avg_shape}) · 本人常守 {top_subzone}{sample_note}"

        pistol_details: List[Dict[str, Any]] = []
        if econ == "pistol":
            for x in recs:
                pistol_details.append({
                    "demo_id": x["demo_id"][:6],
                    "round_num": x["round_num"],
                    "team_macro": x["team_macro"],
                    "bomb_site": x.get("bomb_site") or "",
                    "via_mid": bool(x.get("via_mid")),
                    "lane_shape": x.get("lane_shape") or "",
                    "target_subzone": x.get("target_subzone") or "",
                    "is_win": bool(x.get("is_win")),
                })

        return {
            "side": side,
            "econ": econ,
            "econ_label": ECON_LABELS.get(econ, econ),
            "n": n,
            "wins": wins,
            "win_rate_pct": round(wins * 100.0 / n, 1),
            "macro_probs": macro_probs,
            "counts": macro_counts,
            "avg_defenders": avg_defenders,
            "via_mid_count": via_mid_count,
            "target_macro_probs": target_macro_probs,
            "target_counts": target_macro_counts,
            "plant_counts": plant_counts,
            "subzone_counts": subzone_list,
            "top_zone": top_zone,
            "top_subzone": top_subzone,
            "avg_shape": avg_shape,
            "ct_balanced": ct_balanced,
            "pistol_details": pistol_details,
            "prediction_headline": headline,
            "confidence": confidence,
        }

    def build_dossier(
        self,
        map_name: str,
        target_query: str,
        demo_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        matches = self._load_dedup_matches()
        if not matches:
            return {"ok": False, "error": "cache 目录中没有可用的已解析 Demo。"}

        target_sid, target_name, resolved_map, selected_matches = self._resolve_target(
            matches, map_name, target_query, demo_ids
        )
        if not target_sid or not selected_matches:
            return {"ok": False, "error": f"未在地图 {map_name} 的去重对局中找到选手：{target_query}"}

        if resolved_map not in MAP_ZONES:
            self._ensure_fallback_bounds(resolved_map, [m["data"] for m in selected_matches])

        # Track per-round records, stack teammates, CT pushes, opening pace, and opening utilities
        round_records: List[Dict[str, Any]] = []
        mate_stats: Dict[str, Dict[str, Any]] = {}
        ct_push_events: List[Dict[str, Any]] = []
        ct_push_by_econ: Dict[str, List[int]] = defaultdict(lambda: [0, 0])  # [target_push, total]
        ct_team_push_by_econ: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        ct_push_zones_target: Counter = Counter()
        ct_push_zones_team: Counter = Counter()
        ct_push_players: Counter = Counter()
        opening_pace_raw: Dict[str, Dict[str, List[float]]] = {
            "T": {"fk": [], "depth": [], "spread": [], "fast": []},
            "CT": {"fk": [], "depth": [], "spread": [], "fast": []},
        }
        raw_utils: List[Dict[str, Any]] = []
        match_summaries: List[Dict[str, Any]] = []

        total_wins = 0
        total_rounds = 0

        for m in selected_matches:
            d = m["data"]
            demo_id = m["demo_id"]
            m_wins = 0
            m_rounds = 0
            m_team_mates: set = set()

            for r in d.get("rounds") or []:
                r_players = r.get("players") or []
                target_entry = next((p for p in r_players if str(p.get("steamid")) == target_sid), None)
                if not target_entry:
                    continue

                side = str(target_entry.get("team") or "").upper()
                if side not in ("T", "CT"):
                    continue

                rnum = int(r.get("round") or 0)
                econ = self._round_econ_type(r, side)
                winner = str(r.get("winner") or "").upper()
                is_win = (winner == side)
                total_rounds += 1
                m_rounds += 1
                if is_win:
                    total_wins += 1
                    m_wins += 1

                team_players = [p for p in r_players if str(p.get("team") or "").upper() == side]
                mate_entries = [p for p in team_players if str(p.get("steamid")) != target_sid]
                op_paths = r.get("opening_paths") or {}

                # --- Opening pace & contact timing (computed first so CT/T windows stay accurate!) ---
                kills_list = r.get("kills") or []
                valid_kills = [float(k["sec"]) for k in kills_list if k.get("sec") is not None and 0.0 <= float(k["sec"]) <= 65.0]
                fk_sec = min(valid_kills) if valid_kills else None

                # --- Target primary zone (CT pre-contact 7..13s; T opening role 11..19s) ---
                target_pts = op_paths.get(target_sid) or []
                if side == "CT":
                    ct_win_end = min(13.5, max(9.0, (fk_sec - 1.5) if fk_sec else 13.0))
                    t_zone = self._classify_player_primary_zone(resolved_map, target_pts, 7.0, ct_win_end, side="CT")
                else:
                    ct_win_end = 13.0
                    t_zone = self._classify_player_primary_zone(resolved_map, target_pts, 11.0, 19.0, side="T")
                if t_zone is None:
                    t_zone = {"macro": "中路", "name": "未知点位", "ct_push": False, "is_spawn": True, "disp_from_spawn": 0.0, "x": 0.0, "y": 0.0, "z": 0.0, "sec": 0.0}

                # --- Bomb plant site ---
                bomb_site: Optional[str] = None
                bomb_plant_sec: Optional[float] = None
                bomb_plant_norm: Optional[List[float]] = None
                freeze_tick = int(r.get("freeze_end_tick") or 0)
                tick_rate = float(d.get("tick_rate") or 64.0)
                if side == "T":
                    for b in r.get("bomb") or []:
                        if b.get("type") == "planted":
                            bx_w = float(b.get("x") or 0.0)
                            by_w = float(b.get("y") or 0.0)
                            bz = self.classify_zone(resolved_map, bx_w, by_w)
                            if bz["macro"] in ("A区", "B区"):
                                bomb_site = bz["macro"]
                                bnx, bny = self.world_to_norm(resolved_map, bx_w, by_w)
                                bomb_plant_norm = [round(bnx, 3), round(bny, 3)]
                                bt = int(b.get("tick") or 0)
                                if freeze_tick > 0 and bt >= freeze_tick:
                                    bomb_plant_sec = round((bt - freeze_tick) / tick_rate, 1)
                                break

                # --- 5-man team direction / pre-contact CT defense setup ---
                macro_votes: Dict[str, float] = {k: 0.0 for k in MACRO_SITES}
                lane_counts: Dict[str, int] = {k: 0 for k in MACRO_SITES}
                pts_15s: List[Tuple[float, float]] = []
                via_mid = False
                mid_opening_players = 0

                for tp in team_players:
                    psid = str(tp.get("steamid"))
                    p_pts = op_paths.get(psid) or []
                    if not p_pts:
                        continue
                    p_15 = _interp_pt(p_pts, 15.0)
                    if p_15 is not None:
                        pts_15s.append((float(p_15[0]), float(p_15[1])))

                    if side == "CT":
                        # Pre-rotation defensive setup: t = 7.0 .. ct_win_end (<= 13.5s)
                        pz = self._classify_player_primary_zone(resolved_map, p_pts, 7.0, ct_win_end, side="CT")
                    else:
                        pz_open = self._classify_player_primary_zone(resolved_map, p_pts, 10.0, 20.0, side="T")
                        if pz_open and not pz_open.get("is_spawn") and pz_open["macro"] == "中路":
                            mid_opening_players += 1
                        pz = self._classify_player_primary_zone(resolved_map, p_pts, 16.0, 24.0, side="T")
                    if pz is None:
                        continue
                    if side == "T" and pz.get("is_spawn"):
                        continue
                    lane_counts[pz["macro"]] = lane_counts.get(pz["macro"], 0) + 1
                    if side == "CT" and pz.get("is_spawn"):
                        macro_votes[pz["macro"]] += 0.35
                    else:
                        macro_votes[pz["macro"]] += 1.0

                if side == "T":
                    via_mid = (mid_opening_players >= 2)
                    if bomb_site in ("A区", "B区"):
                        # Ground truth: when C4 is planted on A or B, that IS the executed attack site!
                        team_macro = bomb_site
                    else:
                        # No bomb plant: inspect full-round commit frames & kill cluster around contact
                        slot_to_sid = {int(p["slot"]): str(p["steamid"]) for p in team_players if "slot" in p}
                        c_start = max(14.0, (fk_sec - 3.0)) if fk_sec is not None else 16.0
                        c_end = min(62.0, (fk_sec + 14.0)) if fk_sec is not None else 36.0
                        frame_zones = self._sample_team_frame_zones(resolved_map, r, slot_to_sid, tick_rate, c_start, c_end)
                        commit_votes: Dict[str, float] = {k: 0.0 for k in MACRO_SITES}
                        for samples in frame_zones.values():
                            if not samples:
                                continue
                            # Weight each player's late-window/site presence
                            p_cnt = Counter(s[0] for s in samples)
                            # Prefer explicit site hit (A/B) if player reached site during execute
                            if p_cnt["A区"] >= 2 and p_cnt["A区"] >= p_cnt["B区"]:
                                commit_votes["A区"] += 1.25
                            elif p_cnt["B区"] >= 2 and p_cnt["B区"] > p_cnt["A区"]:
                                commit_votes["B区"] += 1.25
                            else:
                                top_m = p_cnt.most_common(1)[0][0]
                                commit_votes[top_m] += 1.0

                        # Add T-player death coordinates during main engagement window (avoid counting CT jungle/stairs deaths from Mid duels as T-side A hits!)
                        k_end = (fk_sec + 22.0) if fk_sec is not None else 55.0
                        for k in kills_list:
                            ksec = float(k.get("sec") or 999.0)
                            if ksec > k_end or k.get("vx") is None or k.get("vy") is None:
                                continue
                            if str(k.get("victim_team") or "").upper() != "T":
                                continue
                            kz = self.classify_zone(resolved_map, float(k["vx"]), float(k["vy"]))
                            km = kz["macro"]
                            commit_votes[km] += 1.25 if km in ("A区", "B区") else 0.65

                        if sum(commit_votes.values()) > 0:
                            # Symmetric A/B site commitment check over transitional Mid
                            if commit_votes["A区"] >= 2.5 and commit_votes["A区"] > commit_votes["B区"] * 1.15 and commit_votes["A区"] >= commit_votes["中路"] * 0.85:
                                team_macro = "A区"
                            elif commit_votes["B区"] >= 2.5 and commit_votes["B区"] > commit_votes["A区"] * 1.15 and commit_votes["B区"] >= commit_votes["中路"] * 0.85:
                                team_macro = "B区"
                            else:
                                team_macro = max(MACRO_SITES, key=lambda k: (commit_votes[k], macro_votes[k]))
                        elif sum(macro_votes.values()) > 0:
                            team_macro = max(MACRO_SITES, key=lambda k: (macro_votes[k], lane_counts[k]))
                        else:
                            team_macro = t_zone["macro"]
                else:
                    # CT side: determine heavier defensive wing without artificial A-first bias on 2A-1M-2B
                    la, lm, lb = lane_counts["A区"], lane_counts["中路"], lane_counts["B区"]
                    if lb > la and lb >= lm:
                        team_macro = "B区"
                    elif la > lb and la >= lm:
                        team_macro = "A区"
                    elif lm >= 2:
                        team_macro = "中路"
                    elif sum(macro_votes.values()) > 0:
                        team_macro = max(MACRO_SITES, key=lambda k: (macro_votes[k], lane_counts[k]))
                    else:
                        team_macro = t_zone["macro"]

                lane_shape = self._format_lane_shape(lane_counts, side)

                # --- Opening pace metrics ---
                if fk_sec is not None:
                    opening_pace_raw[side]["fk"].append(fk_sec)
                is_fast = (fk_sec is not None and fk_sec < 16.0) or (bomb_plant_sec is not None and bomb_plant_sec < 40.0)
                opening_pace_raw[side]["fast"].append(1.0 if is_fast else 0.0)

                if target_pts:
                    p_15t = _interp_pt(target_pts, 15.0) or target_pts[-1]
                    depth = math.hypot(float(p_15t[0]) - float(target_pts[0][0]), float(p_15t[1]) - float(target_pts[0][1]))
                    opening_pace_raw[side]["depth"].append(depth)

                if len(pts_15s) >= 2:
                    dists = []
                    for i in range(len(pts_15s)):
                        for j in range(i + 1, len(pts_15s)):
                            dists.append(math.hypot(pts_15s[i][0] - pts_15s[j][0], pts_15s[i][1] - pts_15s[j][1]))
                    if dists:
                        opening_pace_raw[side]["spread"].append(sum(dists) / len(dists))

                # --- CT Aggression / Push before t=14s ---
                target_pushed = False
                if side == "CT":
                    ct_push_by_econ[econ][1] += 1
                    ct_team_push_by_econ[econ][1] += 1
                    team_pushed_any = False

                    for tp in team_players:
                        psid = str(tp.get("steamid"))
                        pname = str(tp.get("name") or psid)
                        p_pts = op_paths.get(psid) or []
                        first_push: Optional[Tuple[float, str]] = None
                        for pt in p_pts:
                            sec = float(pt[3])
                            if sec < 2.0 or sec > 14.0:
                                continue
                            wz = float(pt[2]) if len(pt) >= 3 else None
                            zz = self.classify_zone(resolved_map, float(pt[0]), float(pt[1]), wz)
                            if zz.get("ct_push"):
                                first_push = (round(sec, 1), zz["name"])
                                break
                        if first_push is not None:
                            sec_p, z_name = first_push
                            team_pushed_any = True
                            ct_push_zones_team[z_name] += 1
                            ct_push_players[pname] += 1
                            if psid == target_sid:
                                target_pushed = True
                                ct_push_zones_target[z_name] += 1
                            ct_push_events.append({
                                "demo_id": demo_id,
                                "round_num": rnum,
                                "sec": sec_p,
                                "player": pname,
                                "steamid": psid,
                                "is_target": (psid == target_sid),
                                "zone": z_name,
                                "econ": econ,
                                "econ_label": ECON_LABELS.get(econ, econ),
                            })

                    if target_pushed:
                        ct_push_by_econ[econ][0] += 1
                    if team_pushed_any:
                        ct_team_push_by_econ[econ][0] += 1

                # --- Teammate stack tracking ---
                for mp in mate_entries:
                    msid = str(mp.get("steamid"))
                    mname = str(mp.get("name") or msid)
                    m_team_mates.add(msid)
                    st = mate_stats.get(msid)
                    if st is None:
                        st = {
                            "steamid": msid,
                            "name": mname,
                            "matches": set(),
                            "shared_rounds": 0,
                            "sync_eligible": 0,
                            "sync_rounds": 0,
                            "t_zones": Counter(),
                            "t_macros": Counter(),
                            "ct_zones": Counter(),
                            "ct_macros": Counter(),
                            "ct_rounds": 0,
                            "ct_pushes": 0,
                        }
                        mate_stats[msid] = st
                    st["name"] = mname
                    st["matches"].add(demo_id)
                    st["shared_rounds"] += 1

                    m_pts = op_paths.get(msid) or []
                    if m_pts and target_pts:
                        sync_dists = []
                        for ts in (6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0):
                            pa = _interp_pt(target_pts, ts)
                            pb = _interp_pt(m_pts, ts)
                            if pa is not None and pb is not None:
                                sync_dists.append(math.hypot(float(pa[0]) - float(pb[0]), float(pa[1]) - float(pb[1])))
                        if sync_dists:
                            st["sync_eligible"] += 1
                            if (sum(sync_dists) / len(sync_dists)) <= 480.0:
                                st["sync_rounds"] += 1

                    if side == "T":
                        mz = self._classify_player_primary_zone(resolved_map, m_pts, 11.0, 19.0, side="T")
                    else:
                        mz = self._classify_player_primary_zone(resolved_map, m_pts, 7.0, ct_win_end, side="CT")
                    if mz is not None:
                        if side == "T":
                            st["t_zones"][mz["name"]] += 1
                            st["t_macros"][mz["macro"]] += 1
                        else:
                            st["ct_zones"][mz["name"]] += 1
                            st["ct_macros"][mz["macro"]] += 1
                            st["ct_rounds"] += 1
                            for pt in m_pts:
                                sec = float(pt[3])
                                if 2.0 <= sec <= 14.0:
                                    wz = float(pt[2]) if len(pt) >= 3 else None
                                    if self.classify_zone(resolved_map, float(pt[0]), float(pt[1]), wz).get("ct_push"):
                                        st["ct_pushes"] += 1
                                        break

                # --- Opening utilities (first 28s by target's team) ---
                team_sids = {str(p.get("steamid")) for p in team_players}
                first_util_sec: Optional[float] = None
                for lu in r.get("lineups") or []:
                    lu_sec = float(lu.get("sec") or 999.0)
                    lu_sid = str(lu.get("steamid") or "")
                    if lu_sec > 28.0 or lu_sid not in team_sids:
                        continue
                    if first_util_sec is None or lu_sec < first_util_sec:
                        first_util_sec = round(lu_sec, 1)
                    raw_utils.append({
                        "demo_id": demo_id,
                        "round_num": rnum,
                        "sec": round(lu_sec, 1),
                        "kind": str(lu.get("kind") or "smoke"),
                        "kind_cn": str(lu.get("kind_cn") or "道具"),
                        "style": str(lu.get("style") or "站投"),
                        "thrower": str(lu.get("thrower") or ""),
                        "steamid": lu_sid,
                        "team": side,
                        "x": float(lu.get("x") or 0.0),
                        "y": float(lu.get("y") or 0.0),
                        "z": float(lu.get("z") or 0.0),
                        "pitch": float(lu.get("pitch") or 0.0),
                        "yaw": float(lu.get("yaw") or 0.0),
                        "det_x": float(lu.get("det_x")) if lu.get("det_x") is not None else None,
                        "det_y": float(lu.get("det_y")) if lu.get("det_y") is not None else None,
                        "det_z": float(lu.get("det_z")) if lu.get("det_z") is not None else None,
                    })

                # Downsample clean pre-rotation opening path for radar overlay (CT: 0..13s, T: 0..18s)
                path_cutoff = 13.0 if side == "CT" else 18.0
                norm_path = []
                clipped_pts = [pt for pt in target_pts if len(pt) >= 4 and float(pt[3]) <= path_cutoff]
                for idx_pt, pt in enumerate(clipped_pts):
                    if idx_pt % 2 == 0 or idx_pt == len(clipped_pts) - 1:
                        nx, ny = self.world_to_norm(resolved_map, float(pt[0]), float(pt[1]))
                        norm_path.append([round(nx, 3), round(ny, 3), round(float(pt[3]), 1)])

                # For pistol rounds, capture ALL 5 teammates' routes so Pistol Focus radar shows full 5-man play!
                team_paths: List[Dict[str, Any]] = []
                if econ == "pistol":
                    p_cut = 13.0 if side == "CT" else 20.0
                    for tp in team_players:
                        psid = str(tp.get("steamid") or "")
                        ppts = [pt for pt in (op_paths.get(psid) or []) if len(pt) >= 4 and float(pt[3]) <= p_cut]
                        npts = []
                        for idx_pt, pt in enumerate(ppts):
                            if idx_pt % 2 == 0 or idx_pt == len(ppts) - 1:
                                nx, ny = self.world_to_norm(resolved_map, float(pt[0]), float(pt[1]))
                                npts.append([round(nx, 3), round(ny, 3), round(float(pt[3]), 1)])
                        if len(npts) >= 2:
                            team_paths.append({
                                "steamid": psid,
                                "name": str(tp.get("name") or psid),
                                "is_target": (psid == target_sid),
                                "pts": npts,
                            })

                round_records.append({
                    "demo_id": demo_id,
                    "round_num": rnum,
                    "side": side,
                    "econ": econ,
                    "is_pistol": bool(r.get("is_pistol")),
                    "winner": winner,
                    "is_win": is_win,
                    "team_macro": team_macro,
                    "lane_shape": lane_shape,
                    "lane_counts": dict(lane_counts),
                    "via_mid": via_mid,
                    "target_macro": t_zone["macro"],
                    "target_subzone": t_zone["name"],
                    "target_norm": list(self.world_to_norm(resolved_map, t_zone["x"], t_zone["y"])),
                    "target_pushed": target_pushed,
                    "bomb_site": bomb_site,
                    "bomb_plant_sec": bomb_plant_sec,
                    "bomb_plant_norm": bomb_plant_norm,
                    "first_util_sec": first_util_sec,
                    "fk_sec": fk_sec,
                    "norm_path": norm_path,
                    "team_paths": team_paths,
                })

            match_summaries.append({
                "demo_id": demo_id,
                "filename": m["filename"],
                "map_name": m["map_name"],
                "rounds_played": m_rounds,
                "team_wins": m_wins,
                "team_losses": max(0, m_rounds - m_wins),
                "total_demo_rounds": len(d.get("rounds") or []),
            })

        # --- Finalize recurring stack teammates ---
        stack_teammates: List[Dict[str, Any]] = []
        for st in mate_stats.values():
            sm = len(st["matches"])
            duo_sync_pct = round(100.0 * st["sync_rounds"] / max(1, st["sync_eligible"]), 1)
            t_pref_zone = st["t_zones"].most_common(1)[0][0] if st["t_zones"] else "-"
            t_pref_macro = st["t_macros"].most_common(1)[0][0] if st["t_macros"] else "-"
            ct_pref_zone = st["ct_zones"].most_common(1)[0][0] if st["ct_zones"] else "-"
            ct_pref_macro = st["ct_macros"].most_common(1)[0][0] if st["ct_macros"] else "-"
            ct_push_pct = round(100.0 * st["ct_pushes"] / max(1, st["ct_rounds"]), 1) if st["ct_rounds"] else 0.0
            stack_teammates.append({
                "steamid": st["steamid"],
                "name": st["name"],
                "shared_matches": sm,
                "shared_rounds": st["shared_rounds"],
                "is_stack": sm >= 2,
                "duo_sync_pct": duo_sync_pct,
                "t_pref_zone": t_pref_zone,
                "t_pref_macro": t_pref_macro,
                "ct_pref_zone": ct_pref_zone,
                "ct_pref_macro": ct_pref_macro,
                "ct_push_pct": ct_push_pct,
            })
        stack_teammates.sort(key=lambda x: (-x["shared_matches"], -x["shared_rounds"], -x["duo_sync_pct"], x["name"]))
        stack_sids = {t["steamid"] for t in stack_teammates if t["is_stack"]}
        priority_sids = stack_sids | {target_sid}

        # --- Economy × Side Prediction Matrix ---
        predictions: Dict[str, Dict[str, Dict[str, Any]]] = {"T": {}, "CT": {}}
        for side in ("T", "CT"):
            side_recs = [x for x in round_records if x["side"] == side]
            for econ in ECON_TYPES:
                subset = side_recs if econ == "all" else [x for x in side_recs if x["econ"] == econ]
                predictions[side][econ] = self._build_prediction_cell(subset, side, econ)

        # --- Opening Pace Summary ---
        opening_pace: Dict[str, Dict[str, Any]] = {}
        for side in ("T", "CT"):
            raw = opening_pace_raw[side]
            avg_fk = round(sum(raw["fk"]) / len(raw["fk"]), 1) if raw["fk"] else 0.0
            avg_depth = round(sum(raw["depth"]) / len(raw["depth"]), 0) if raw["depth"] else 0.0
            avg_spread = round(sum(raw["spread"]) / len(raw["spread"]), 0) if raw["spread"] else 0.0
            fast_pct = round(100.0 * sum(raw["fast"]) / len(raw["fast"]), 1) if raw["fast"] else 0.0

            if avg_fk > 0 and avg_fk <= 17.5 and (avg_depth >= 1450 or fast_pct >= 45.0):
                style_tag = "极速提速型"
            elif avg_fk >= 23.0 or (avg_depth > 0 and avg_depth < 1100 and fast_pct < 25.0):
                style_tag = "慢摸断后型"
            else:
                style_tag = "标准控图型"

            side_cn = "进攻端(T)" if side == "T" else "防守端(CT)"
            opening_pace[side] = {
                "avg_first_kill_sec": avg_fk,
                "avg_opening_depth": int(avg_depth),
                "avg_team_spread_15s": int(avg_spread),
                "fast_round_pct": fast_pct,
                "style_tag": style_tag,
                "summary": f"{side_cn} 首杀均时 {avg_fk}s · 15s前压深度 {int(avg_depth)}u · 队友均值间距 {int(avg_spread)}u（{style_tag}）",
            }

        # --- CT Aggression Summary ---
        ct_rounds_total = sum(1 for x in round_records if x["side"] == "CT")
        target_push_total = sum(v[0] for v in ct_push_by_econ.values())
        team_push_total = sum(v[0] for v in ct_team_push_by_econ.values())

        econ_push_breakdown = {}
        for ec in ("pistol", "force", "full", "eco"):
            t_p, tot = ct_push_by_econ[ec]
            tm_p, _ = ct_team_push_by_econ[ec]
            econ_push_breakdown[ec] = {
                "label": ECON_LABELS[ec],
                "rounds": tot,
                "target_pushes": t_p,
                "target_push_pct": round(100.0 * t_p / tot, 1) if tot else 0.0,
                "team_pushes": tm_p,
                "team_push_pct": round(100.0 * tm_p / tot, 1) if tot else 0.0,
            }

        ct_aggression = {
            "ct_rounds": ct_rounds_total,
            "target_pushes": target_push_total,
            "target_push_pct": round(100.0 * target_push_total / ct_rounds_total, 1) if ct_rounds_total else 0.0,
            "team_pushes": team_push_total,
            "team_push_pct": round(100.0 * team_push_total / ct_rounds_total, 1) if ct_rounds_total else 0.0,
            "favorite_target_zone": ct_push_zones_target.most_common(1)[0][0] if ct_push_zones_target else "-",
            "favorite_team_zone": ct_push_zones_team.most_common(1)[0][0] if ct_push_zones_team else "-",
            "top_push_zones": [
                {"name": name, "count": cnt}
                for name, cnt in ct_push_zones_team.most_common(4)
            ],
            "top_pushers": [
                {"name": name, "count": cnt}
                for name, cnt in ct_push_players.most_common(3)
            ],
            "by_econ": econ_push_breakdown,
            "sample_events": sorted(ct_push_events, key=lambda e: (0 if e["is_target"] else 1, e["sec"]))[:12],
        }

        # --- Deduplicated Signature Opening Utilities (Top 4, prefer verified detonations!) ---
        util_buckets: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        det_utils = [u for u in raw_utils if u["det_x"] is not None and u["det_y"] is not None]
        source_utils = det_utils if det_utils else raw_utils
        for u in source_utils:
            is_prio = u["steamid"] in priority_sids
            tx, ty = self.world_to_norm(resolved_map, u["x"], u["y"])
            throw_z = self.classify_norm_zone(resolved_map, tx, ty, u["z"])["name"]
            if u["det_x"] is not None and u["det_y"] is not None:
                dx, dy = self.world_to_norm(resolved_map, u["det_x"], u["det_y"])
                land_z = self.classify_norm_zone(resolved_map, dx, dy, u["det_z"])["name"]
                # Skip bogus spawn-self-drop bounces when real detonations exist
                if det_utils and land_z == throw_z and self.classify_norm_zone(resolved_map, dx, dy, u["det_z"]).get("is_spawn"):
                    continue
                bucket_key = (u["team"], u["kind"], throw_z, round(dx / 0.06), round(dy / 0.06), u["style"])
            else:
                land_z = throw_z
                bucket_key = (u["team"], u["kind"], throw_z, -1, -1, u["style"])

            b = util_buckets.get(bucket_key)
            if b is None:
                b = {
                    "count": 0,
                    "has_priority": False,
                    "is_target": False,
                    "throw_zone": throw_z,
                    "zone": land_z,
                    "rep": u,
                    "throwers": Counter(),
                }
                util_buckets[bucket_key] = b
            b["count"] += 1
            b["throwers"][u["thrower"]] += 1
            if is_prio:
                b["has_priority"] = True
            if u["steamid"] == target_sid:
                b["is_target"] = True
                b["rep"] = u

        def _util_sort_key(item: Dict[str, Any]) -> Tuple[int, int, int, int, float]:
            kind_score = 2 if item["rep"]["kind"] in ("smoke", "molotov") else 1
            return (
                1 if item["has_priority"] else 0,
                item["count"],
                1 if item["is_target"] else 0,
                kind_score,
                -float(item["rep"]["sec"]),
            )

        sorted_utils = sorted(util_buckets.values(), key=_util_sort_key, reverse=True)
        signature_utilities: List[Dict[str, Any]] = []
        for b in sorted_utils[:4]:
            rep = b["rep"]
            signature_utilities.append({
                "demo_id": rep["demo_id"],
                "round_num": rep["round_num"],
                "sec": rep["sec"],
                "kind": rep["kind"],
                "kind_cn": rep["kind_cn"],
                "style": rep["style"],
                "thrower": b["throwers"].most_common(1)[0][0],
                "steamid": rep["steamid"],
                "team": rep["team"],
                "throw_zone": b["throw_zone"],
                "zone": b["zone"],
                "use_count": b["count"],
                "x": round(rep["x"], 1),
                "y": round(rep["y"], 1),
                "z": round(rep["z"], 1),
                "pitch": round(rep["pitch"], 2),
                "yaw": round(rep["yaw"], 2),
                "det_x": round(rep["det_x"], 1) if rep["det_x"] is not None else None,
                "det_y": round(rep["det_y"], 1) if rep["det_y"] is not None else None,
                "det_z": round(rep["det_z"], 1) if rep["det_z"] is not None else None,
            })

        # --- Actionable Early Snowball Playbook ("前 3~4 分针对方案") ---
        snowball_playbook = self._generate_snowball_playbook(
            target_name=target_name,
            predictions=predictions,
            opening_pace=opening_pace,
            ct_aggression=ct_aggression,
            stack_teammates=stack_teammates,
            signature_utilities=signature_utilities,
            focus_side="ALL",
        )
        snowball_by_side = {
            "T": self._generate_snowball_playbook(
                target_name=target_name,
                predictions=predictions,
                opening_pace=opening_pace,
                ct_aggression=ct_aggression,
                stack_teammates=stack_teammates,
                signature_utilities=signature_utilities,
                focus_side="T",
            ),
            "CT": self._generate_snowball_playbook(
                target_name=target_name,
                predictions=predictions,
                opening_pace=opening_pace,
                ct_aggression=ct_aggression,
                stack_teammates=stack_teammates,
                signature_utilities=signature_utilities,
                focus_side="CT",
            ),
        }

        # --- Gun-Round Timing Breakdown (T execute phases & CT aggression timing) ---
        gun_timing = self._build_gun_timing(round_records, ct_push_events)

        # --- Radar Overlay Data ---
        radar_overlay = self._build_radar_overlay(resolved_map, round_records)

        stack_size = 1 + sum(1 for t in stack_teammates if t["is_stack"])
        dossier = {
            "ok": True,
            "map_name": resolved_map,
            "map_cn": MAP_CN.get(resolved_map, resolved_map),
            "target": {
                "steamid": target_sid,
                "name": target_name,
                "stack_size": stack_size,
                "matches_count": len(selected_matches),
                "total_rounds": total_rounds,
                "t_rounds": predictions["T"]["all"]["n"],
                "ct_rounds": predictions["CT"]["all"]["n"],
                "wins": total_wins,
                "win_rate_pct": round(100.0 * total_wins / max(1, total_rounds), 1),
            },
            "matches": match_summaries,
            "stack_teammates": stack_teammates[:6],
            "predictions": predictions,
            "details": {
                "opening_pace": opening_pace,
                "ct_aggression": ct_aggression,
                "gun_timing": gun_timing,
                "snowball_playbook": snowball_playbook,
                "snowball_by_side": snowball_by_side,
                "signature_utilities": signature_utilities,
            },
            "radar_overlay": radar_overlay,
        }
        return dossier

    def _build_gun_timing(
        self,
        round_records: List[Dict[str, Any]],
        ct_push_events: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Compute CS2 gun-round timing windows (opening control, first contact, execute/plant phases)."""
        out: Dict[str, Any] = {}

        # --- T-side Gun Rounds ---
        t_full = [x for x in round_records if x["side"] == "T" and x["econ"] == "full"]
        tn = len(t_full)
        t_utils = [x["first_util_sec"] for x in t_full if x.get("first_util_sec") is not None]
        t_fks = [x["fk_sec"] for x in t_full if x.get("fk_sec") is not None]
        t_plants = [x["bomb_plant_sec"] for x in t_full if x.get("bomb_plant_sec") is not None]
        mid_ctrl_n = sum(1 for x in t_full if x.get("via_mid"))
        t_open_sum = {k: sum(int((x.get("lane_counts") or {}).get(k, 0)) for x in t_full) for k in MACRO_SITES}
        t_open_avg = {k: round(t_open_sum[k] / float(max(1, tn)), 1) for k in MACRO_SITES}

        buckets_def = [
            ("fast", "快攻提速 (<32s)", lambda sec: sec < 32.0),
            ("mid", "中期控图执行 (32~58s)", lambda sec: 32.0 <= sec <= 58.0),
            ("late", "后期压哨爆弹 (>58s)", lambda sec: sec > 58.0),
        ]
        phase_items: Dict[str, List[Dict[str, Any]]] = {"fast": [], "mid": [], "late": []}
        for x in t_full:
            if x.get("bomb_plant_sec") is not None:
                ref_sec = float(x["bomb_plant_sec"])
            elif x.get("fk_sec") is not None:
                # Estimate execute timing relative to first contact when no plant occurred
                ref_sec = float(x["fk_sec"]) + 16.0
            else:
                ref_sec = 42.0
            if ref_sec < 32.0:
                phase_items["fast"].append(x)
            elif ref_sec <= 58.0:
                phase_items["mid"].append(x)
            else:
                phase_items["late"].append(x)

        phases_out = []
        for pk, plabel, _ in buckets_def:
            sub = phase_items[pk]
            cnt = len(sub)
            sc = Counter(x["team_macro"] for x in sub)
            top_s = sc.most_common(1)[0][0] if sc else "-"
            wins = sum(1 for x in sub if x["is_win"])
            phases_out.append({
                "key": pk,
                "label": plabel,
                "count": cnt,
                "pct": round(100.0 * cnt / tn) if tn else 0,
                "top_site": top_s,
                "site_counts": {k: sc.get(k, 0) for k in MACRO_SITES},
                "win_rate_pct": round(100.0 * wins / cnt, 1) if cnt else 0.0,
            })

        avg_u_t = round(sum(t_utils) / len(t_utils), 1) if t_utils else 0.0
        avg_fk_t = round(sum(t_fks) / len(t_fks), 1) if t_fks else 0.0
        avg_pl_t = round(sum(t_plants) / len(t_plants), 1) if t_plants else 0.0
        mid_ctrl_pct = round(100.0 * mid_ctrl_n / tn) if tn else 0

        t_lines: List[str] = []
        if tn > 0:
            t_lines.append(
                f"开局抢图(0-15s)：{mid_ctrl_pct}% 长枪局先控中(均{t_open_avg['中路']}人)，首颗道具均时 {avg_u_t}s · 首杀均时 {avg_fk_t}s"
                + (f" · 下包均时 {avg_pl_t}s" if avg_pl_t > 0 else "")
            )
            dom_ph = max(phases_out, key=lambda p: p["count"])
            t_lines.append(
                f"爆弹时间分布：以「{dom_ph['label']}」为主({dom_ph['pct']}%，偏打{dom_ph['top_site']}，胜率{dom_ph['win_rate_pct']:.0f}%)；"
                f"快攻(<32s) {phases_out[0]['pct']}%({phases_out[0]['top_site']}) / 压哨(>58s) {phases_out[2]['pct']}%({phases_out[2]['top_site']})"
            )

        out["T"] = {
            "n": tn,
            "mid_control_pct": mid_ctrl_pct,
            "opening_shape_avg": t_open_avg,
            "avg_first_util_sec": avg_u_t,
            "avg_first_kill_sec": avg_fk_t,
            "avg_plant_sec": avg_pl_t,
            "phases": phases_out,
            "summary_lines": t_lines,
        }

        # --- CT-side Gun Rounds ---
        ct_full = [x for x in round_records if x["side"] == "CT" and x["econ"] == "full"]
        cn = len(ct_full)
        ct_utils = [x["first_util_sec"] for x in ct_full if x.get("first_util_sec") is not None]
        ct_fks = [x["fk_sec"] for x in ct_full if x.get("fk_sec") is not None]
        ct_pushes = [e for e in ct_push_events if e.get("econ") == "full"]
        ct_push_secs = sorted(float(e["sec"]) for e in ct_pushes)
        ct_push_zones = Counter(e["zone"] for e in ct_pushes)
        ct_open_sum = {k: sum(int((x.get("lane_counts") or {}).get(k, 0)) for x in ct_full) for k in MACRO_SITES}
        ct_open_avg = {k: round(ct_open_sum[k] / float(max(1, cn)), 1) for k in MACRO_SITES}
        ct_push_rounds = len({(e["demo_id"], e["round_num"]) for e in ct_pushes})
        ct_push_pct = round(100.0 * ct_push_rounds / cn) if cn else 0
        avg_u_ct = round(sum(ct_utils) / len(ct_utils), 1) if ct_utils else 0.0
        avg_fk_ct = round(sum(ct_fks) / len(ct_fks), 1) if ct_fks else 0.0
        push_window = f"{ct_push_secs[0]:.1f}s~{ct_push_secs[-1]:.1f}s" if ct_push_secs else "-"
        top_pz = ct_push_zones.most_common(1)[0][0] if ct_push_zones else "-"

        ct_lines: List[str] = []
        if cn > 0:
            ct_lines.append(
                f"开局布防(7-13s)：均兵力 {ct_open_avg['A区']}A - {ct_open_avg['中路']}中 - {ct_open_avg['B区']}B；"
                f"首颗反制道具均时 {avg_u_ct}s · 首杀均时 {avg_fk_ct}s"
            )
            ct_lines.append(
                f"长枪前压 Timing：{ct_push_pct}% 长枪局有前压({ct_push_rounds}/{cn}局)，集中时间窗 {push_window}，高频点 {top_pz}"
            )

        out["CT"] = {
            "n": cn,
            "opening_shape_avg": ct_open_avg,
            "avg_first_util_sec": avg_u_ct,
            "avg_first_kill_sec": avg_fk_ct,
            "early_push_pct": ct_push_pct,
            "push_window": push_window,
            "top_push_zone": top_pz,
            "summary_lines": ct_lines,
        }
        return out

    def _generate_snowball_playbook(
        self,
        target_name: str,
        predictions: Dict[str, Dict[str, Dict[str, Any]]],
        opening_pace: Dict[str, Dict[str, Any]],
        ct_aggression: Dict[str, Any],
        stack_teammates: List[Dict[str, Any]],
        signature_utilities: List[Dict[str, Any]],
        focus_side: str = "ALL",
    ) -> List[str]:
        tips: List[str] = []

        t_pistol = predictions["T"]["pistol"]
        ct_pistol = predictions["CT"]["pistol"]
        t_full = predictions["T"]["full"]
        ct_full = predictions["CT"]["full"]
        t_force = predictions["T"]["force"]
        ct_force = predictions["CT"]["force"]

        # 1. R1 Pistol round counter (prioritize requested side)
        if focus_side == "CT" and ct_pistol["n"] > 0:
            cz = ct_pistol["top_zone"]
            cp = ct_pistol["macro_probs"][cz]
            shape = ct_pistol.get("avg_shape") or "-"
            if ct_pistol.get("ct_balanced"):
                tips.append(
                    f"R1 手枪局(对CT)：对手开局多为均衡默认 {shape} (n={ct_pistol['n']})，{target_name} 常守 {ct_pistol['top_subzone']}；"
                    f"建议用抱团爆弹或中夹撕开单人/双人薄弱防区。"
                )
            else:
                tips.append(
                    f"R1 手枪局(对CT)：对手防线偏重 {cz}（兵力占 {cp}%，常见 {shape}，n={ct_pistol['n']}），{target_name} 常守 {ct_pistol['top_subzone']}；"
                    f"建议避开重防区，集中火力冲击另一侧薄弱点。"
                )
        elif t_pistol["n"] > 0:
            tz = t_pistol["top_zone"]
            tp = t_pistol["macro_probs"][tz]
            sub = t_pistol["top_subzone"]
            vm = int(t_pistol.get("via_mid_count") or 0)
            mid_hint = f"，其中{vm}局走中夹" if (vm > 0 and tz != "中路") else ""
            sample_tag = f"n={t_pistol['n']}" + ("，小样本供参考" if t_pistol["n"] <= 3 else "")
            tips.append(
                f"R1 手枪局(对T)：对手落点 {tz} 占 {tp}% ({sample_tag}{mid_hint})，{target_name} 常出现在 {sub}；"
                f"我方CT可前置道具阻断 {sub} 首波接敌，优先防 {tz} 主攻。"
            )
        elif ct_pistol["n"] > 0:
            cz = ct_pistol["top_zone"]
            cp = ct_pistol["macro_probs"][cz]
            tips.append(
                f"R1 手枪局(对CT)：对手防守偏重 {cz} ({cp}%, n={ct_pistol['n']})，建议避开主防区或用集合提速打另一侧薄弱点。"
            )

        # 2. R2/R3 Anti-force & CT Push check
        ct_push_pct = ct_aggression["team_push_pct"]
        fav_push = ct_aggression["favorite_team_zone"]
        force_ct_push = ct_aggression["by_econ"]["force"]["team_push_pct"]
        if ct_aggression["ct_rounds"] > 0 and ct_push_pct >= 20.0 and fav_push != "-":
            top_pusher = ct_aggression["top_pushers"][0]["name"] if ct_aggression["top_pushers"] else target_name
            tips.append(
                f"R2/R3 防前压：CT有 {ct_push_pct}% 回合(<14s)前压(强起 {force_ct_push}%)，高频点 {fav_push}({top_pusher})；赢R1后先架 {fav_push} 防翻盘。"
            )
        elif focus_side == "CT" and ct_force["n"] > 0:
            cz = ct_force["top_zone"]
            cp = ct_force["macro_probs"][cz]
            tips.append(
                f"R2/R3 破强起(对CT)：对手强起布防偏重 {cz} ({cp}%, n={ct_force['n']})，可先控外围逼道具再转点。"
            )
        elif t_force["n"] > 0:
            fz = t_force["top_zone"]
            fp = t_force["macro_probs"][fz]
            tips.append(
                f"R2/R3 反强起(对T)：对手强起/半起主攻 {fz} ({fp}%, n={t_force['n']})，我方起冲锋枪/步枪时优先双架 {t_force['top_subzone']} 收割。"
            )

        # 3. R3/R4 First gun-round read
        if focus_side == "CT" and ct_full["n"] >= 3:
            cz = ct_full["top_zone"]
            cp = ct_full["macro_probs"][cz]
            tips.append(
                f"R3/R4 首个长枪局(对CT)：对手长枪布防偏重 {cz} ({cp}%, n={ct_full['n']})，首杀均时 {opening_pace['CT']['avg_first_kill_sec']}s({opening_pace['CT']['style_tag']})；"
                f"建议先抢中/控图逼出 {target_name}({ct_full['top_subzone']}) 轮转再爆弹。"
            )
        elif t_full["n"] >= 3:
            fz = t_full["top_zone"]
            fp = t_full["macro_probs"][fz]
            pace_t = opening_pace["T"]
            other = "B区" if fz == "A区" else "A区"
            tips.append(
                f"R3/R4 首个长枪局(对T)：对手长枪主攻 {fz} ({fp}%, n={t_full['n']})，首杀均时 {pace_t['avg_first_kill_sec']}s({pace_t['style_tag']})；"
                f"建议在 {t_full['top_subzone']} 保留反制燃烧瓶/闪光，{other} 保持单人信息位随时回防。"
            )
        elif ct_full["n"] >= 3:
            cz = ct_full["top_zone"]
            cp = ct_full["macro_probs"][cz]
            tips.append(
                f"R3/R4 首个长枪局(对CT)：对手长枪布防偏重 {cz} ({cp}%, n={ct_full['n']})，开局 {opening_pace['CT']['avg_first_kill_sec']}s 左右接敌，建议先控中路逼出回防再爆弹。"
            )

        # 4. Recurring stack duo vulnerability
        if stack_teammates:
            duo = stack_teammates[0]
            if duo["shared_matches"] >= 2:
                tips.append(
                    f"拆解常驻车队联动：{target_name} 与 {duo['name']} 同队 {duo['shared_matches']} 场，"
                    f"开局同步率 {duo['duo_sync_pct']}%（T常走 {duo['t_pref_zone']} / CT常守 {duo['ct_pref_zone']}）；"
                    f"开局给一颗隔断烟/闪光拆散双人补枪，更容易打出人数优势拿满 3-0/4-0。"
                )

        # 5. Signature opening utility counter
        if signature_utilities:
            u0 = signature_utilities[0]
            if u0["use_count"] >= 2 or len(tips) < 4:
                tips.append(
                    f"反制招牌开局道具：{u0['thrower']} 在 {u0['sec']}s 高频使用 {u0['zone']} {u0['kind_cn']}({u0['style']}，共{u0['use_count']}次)；"
                    f"开局前 {max(2, int(u0['sec']))}s 切忌干拉该点，可用瞬爆闪或反烟雾抢回视野。"
                )

        return tips[:5]

    def _build_radar_overlay(
        self,
        map_name: str,
        round_records: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        anchors = MACRO_ANCHORS.get(map_name, {
            "A区": (0.76, 0.50), "中路": (0.50, 0.50), "B区": (0.24, 0.50),
            "T_SPAWN": (0.86, 0.50), "CT_SPAWN": (0.14, 0.50),
        })

        zone_bubbles: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"T": {}, "CT": {}}
        paths: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"T": {}, "CT": {}}
        pistol_team_paths: Dict[str, List[Dict[str, Any]]] = {"T": [], "CT": []}
        pistol_plants: Dict[str, List[Dict[str, Any]]] = {"T": [], "CT": []}

        for side in ("T", "CT"):
            side_recs = [x for x in round_records if x["side"] == side]
            for econ in ECON_TYPES:
                subset = side_recs if econ == "all" else [x for x in side_recs if x["econ"] == econ]
                z_agg: Dict[str, Dict[str, Any]] = {}
                for x in subset:
                    zn = x["target_subzone"]
                    nx, ny = x["target_norm"]
                    entry = z_agg.get(zn)
                    if entry is None:
                        entry = {"name": zn, "macro": x["target_macro"], "xs": [], "ys": [], "count": 0}
                        z_agg[zn] = entry
                    entry["xs"].append(nx)
                    entry["ys"].append(ny)
                    entry["count"] += 1
                bubbles = []
                tot = max(1, len(subset))
                for e in sorted(z_agg.values(), key=lambda i: -i["count"]):
                    bubbles.append({
                        "name": e["name"],
                        "macro": e["macro"],
                        "cx": round(sum(e["xs"]) / len(e["xs"]), 3),
                        "cy": round(sum(e["ys"]) / len(e["ys"]), 3),
                        "count": e["count"],
                        "pct": round(100.0 * e["count"] / tot, 1),
                    })
                zone_bubbles[side][econ] = bubbles[:8]

            # All pistol rounds: store full 5-player routes & C4 plant markers for Pistol Focus radar!
            for x in side_recs:
                if x["econ"] == "pistol":
                    if x.get("team_paths"):
                        pistol_team_paths[side].append({
                            "demo_id": x["demo_id"][:6],
                            "round_num": x["round_num"],
                            "macro": x["team_macro"],
                            "via_mid": bool(x.get("via_mid")),
                            "is_win": x["is_win"],
                            "players": x["team_paths"],
                        })
                    if x.get("bomb_plant_norm"):
                        pistol_plants[side].append({
                            "demo_id": x["demo_id"][:6],
                            "round_num": x["round_num"],
                            "site": x.get("bomb_site") or "",
                            "pt": x["bomb_plant_norm"],
                        })

            # Representative single-player paths per econ bucket (up to 12 per econ, 16 for 'all')
            chosen_all: List[Dict[str, Any]] = []
            for ec in ("pistol", "force", "full", "eco"):
                ec_recs = [x for x in side_recs if x["econ"] == ec and x["norm_path"]]
                cap = 4 if ec in ("pistol", "eco") else 6
                chosen_all.extend(ec_recs[:cap])
            chosen_all = chosen_all[:16]

            for ec in ECON_TYPES:
                ec_list = chosen_all if ec == "all" else [x for x in side_recs if x["econ"] == ec and x["norm_path"]][:12]
                paths[side][ec] = [
                    {
                        "demo_id": x["demo_id"],
                        "round_num": x["round_num"],
                        "econ": x["econ"],
                        "macro": x["team_macro"],
                        "subzone": x["target_subzone"],
                        "winner": x["winner"],
                        "is_win": x["is_win"],
                        "pts": x["norm_path"],
                    }
                    for x in ec_list
                ]

        return {
            "site_anchors": {k: [round(v[0], 3), round(v[1], 3)] for k, v in anchors.items()},
            "zone_bubbles": zone_bubbles,
            "paths": paths,
            "pistol_team_paths": pistol_team_paths,
            "pistol_plants": pistol_plants,
        }

    # ------------------------------------------------------------------
    # Shareable Broadcast Briefing Card PNG (1440 x 920)
    # ------------------------------------------------------------------
    def _draw_arrow(
        self,
        draw: ImageDraw.ImageDraw,
        p0: Tuple[float, float],
        p1: Tuple[float, float],
        color: Tuple[int, int, int, int],
        width: int = 4,
        head_len: float = 16.0,
    ) -> None:
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        dist = math.hypot(dx, dy)
        if dist < 24:
            return
        ux, uy = dx / dist, dy / dist
        # Trim arrow slightly so it stops cleanly at edge of target probability ring
        sx, sy = p0[0] + ux * 18.0, p0[1] + uy * 18.0
        ex, ey = p1[0] - ux * 36.0, p1[1] - uy * 36.0
        if math.hypot(ex - sx, ey - sy) < 12:
            return
        draw.line([(sx, sy), (ex, ey)], fill=color, width=width)
        px, py = -uy, ux
        tip = (ex + ux * 6.0, ey + uy * 6.0)
        left = (ex - ux * head_len + px * (head_len * 0.55), ey - uy * head_len + py * (head_len * 0.55))
        right = (ex - ux * head_len - px * (head_len * 0.55), ey - uy * head_len - py * (head_len * 0.55))
        draw.polygon([tip, left, right], fill=color)

    def _resample_path_2d(self, pts: List[List[float]], n_samples: int = 20) -> List[Tuple[float, float]]:
        """Resample a normalized 2D polyline into `n_samples` uniform arc-length points."""
        coords = [(float(p[0]), float(p[1])) for p in pts if len(p) >= 2]
        if len(coords) < 2:
            return coords
        cum = [0.0]
        for i in range(1, len(coords)):
            cum.append(cum[-1] + math.hypot(coords[i][0] - coords[i - 1][0], coords[i][1] - coords[i - 1][1]))
        total = cum[-1]
        if total < 1e-4:
            return [coords[0]] * n_samples
        out: List[Tuple[float, float]] = []
        seg = 0
        for k in range(n_samples):
            target = total * k / max(1, n_samples - 1)
            while seg < len(cum) - 2 and cum[seg + 1] < target:
                seg += 1
            span = max(1e-6, cum[seg + 1] - cum[seg])
            u = max(0.0, min(1.0, (target - cum[seg]) / span))
            x = coords[seg][0] + (coords[seg + 1][0] - coords[seg][0]) * u
            y = coords[seg][1] + (coords[seg + 1][1] - coords[seg][1]) * u
            out.append((x, y))
        return out

    def _chaikin_smooth(self, pts: List[Tuple[float, float]], passes: int = 2) -> List[Tuple[float, float]]:
        """Chaikin corner-cutting smoother to turn jagged tick paths into clean broadcast curves."""
        cur = list(pts)
        for _ in range(passes):
            if len(cur) < 3:
                break
            nxt = [cur[0]]
            for i in range(len(cur) - 1):
                p0, p1 = cur[i], cur[i + 1]
                nxt.append((0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]))
                nxt.append((0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]))
            nxt.append(cur[-1])
            cur = nxt
        return cur

    def _bundle_flow_corridors(
        self,
        map_name: str,
        raw_paths: List[List[List[float]]],
        max_corridors: int = 4,
    ) -> List[Dict[str, Any]]:
        """
        Cluster raw jagged paths into at most `max_corridors` clean medoid corridor ribbons.
        Using the true medoid path (smoothed via Chaikin) ensures corridors follow real CS2 hallways
        and never cut through walls!
        """
        resampled: List[Tuple[List[Tuple[float, float]], str]] = []
        for pts in raw_paths:
            rp = self._resample_path_2d(pts, 18)
            if len(rp) < 4:
                continue
            # Ignore tiny stationary jiggles near spawn
            if math.hypot(rp[-1][0] - rp[0][0], rp[-1][1] - rp[0][1]) < 0.09:
                continue
            end_z = self.classify_norm_zone(map_name, rp[-1][0], rp[-1][1])
            resampled.append((rp, end_z["macro"]))

        if not resampled:
            return []

        def _path_dist(a: List[Tuple[float, float]], b: List[Tuple[float, float]]) -> float:
            # Focus on mid-to-end trajectory similarity
            s = 0.0
            for i in range(3, len(a)):
                s += math.hypot(a[i][0] - b[i][0], a[i][1] - b[i][1])
            return s / max(1, len(a) - 3)

        clusters: List[Dict[str, Any]] = []
        for rp, macro in resampled:
            best_c = None
            best_d = float("inf")
            for cl in clusters:
                if cl["macro"] != macro:
                    continue
                d = _path_dist(rp, cl["rep"])
                if d < best_d:
                    best_d = d
                    best_c = cl
            if best_c is not None and best_d <= 0.115:
                best_c["items"].append(rp)
            else:
                clusters.append({"macro": macro, "rep": rp, "items": [rp]})

        clusters.sort(key=lambda c: len(c["items"]), reverse=True)
        total = len(resampled)
        out: List[Dict[str, Any]] = []
        for cl in clusters[:max_corridors]:
            items = cl["items"]
            # Drop single-player stray noise if we already have strong main corridors
            if len(items) == 1 and total >= 8 and len(out) >= 2:
                continue
            # Pick true medoid path (minimizes sum of distances to cluster members -> stays inside hallways!)
            medoid = min(items, key=lambda cand: sum(_path_dist(cand, other) for other in items))
            # Downsample slightly before Chaikin to iron out micro-wiggles cleanly
            coarse = [medoid[i] for i in range(0, len(medoid), 2)]
            if coarse[-1] != medoid[-1]:
                coarse.append(medoid[-1])
            smooth = self._chaikin_smooth(coarse, passes=2)
            out.append({
                "macro": cl["macro"],
                "count": len(items),
                "share": len(items) / float(max(1, total)),
                "pts": smooth,
            })
        return out

    def _draw_flow_ribbon(
        self,
        draw: ImageDraw.ImageDraw,
        px_pts: List[Tuple[float, float]],
        color_rgb: Tuple[int, int, int],
        width: int = 5,
        alpha: int = 205,
    ) -> None:
        """Draw a smooth translucent glowing tactical corridor curve with a crisp arrowhead tip."""
        if len(px_pts) < 3:
            return
        # Soft outer glow halo
        draw.line(px_pts, fill=(*color_rgb, max(28, alpha // 5)), width=width + 8, joint="curve")
        draw.line(px_pts, fill=(*color_rgb, max(55, alpha // 3)), width=width + 3, joint="curve")
        # Core clean ribbon
        draw.line(px_pts, fill=(*color_rgb, alpha), width=width, joint="curve")
        # Crisp directional arrowhead aligned with real hallway tangent at the end
        ex, ey = px_pts[-1]
        bx, by = px_pts[max(0, len(px_pts) - 5)]
        dx, dy = ex - bx, ey - by
        dist = math.hypot(dx, dy)
        if dist >= 4.0:
            ux, uy = dx / dist, dy / dist
            px, py = -uy, ux
            hlen = 11.0 + width * 1.15
            tip = (ex + ux * 5.0, ey + uy * 5.0)
            left = (ex - ux * hlen + px * (hlen * 0.52), ey - uy * hlen + py * (hlen * 0.52))
            right = (ex - ux * hlen - px * (hlen * 0.52), ey - uy * hlen - py * (hlen * 0.52))
            draw.polygon([tip, left, right], fill=(*color_rgb, min(245, alpha + 30)))

    def render_briefing_card_png(
        self,
        dossier: Dict[str, Any],
        side: str = "T",
        econ_focus: str = "pistol",
        route_style: str = "clean",
    ) -> Path:
        if not dossier or not dossier.get("ok", True):
            raise ValueError(dossier.get("error", "无效的情报简报数据") if isinstance(dossier, dict) else "无效的情报简报数据")

        side_u = "CT" if str(side).upper() == "CT" else "T"
        focus = str(econ_focus or "pistol").lower()
        if focus not in ("pistol", "force", "full", "all"):
            focus = "pistol"
        rstyle = str(route_style or "clean").lower()
        if rstyle not in ("clean", "minimal", "raw"):
            rstyle = "clean"
        # Graceful fallback if chosen focus has 0 rounds
        preds = dossier.get("predictions", {}).get(side_u, {})
        if focus != "all" and int((preds.get(focus) or {}).get("n") or 0) <= 0:
            focus = "all"

        map_name = str(dossier.get("map_name") or "de_mirage")
        map_cn = str(dossier.get("map_cn") or MAP_CN.get(map_name, map_name))
        target = dossier.get("target") or {}
        t_name = str(target.get("name") or "Unknown")
        safe_name = _safe_filename_part(t_name)

        focus_tag_map = {"pistol": "手枪局", "force": "强起局", "full": "长枪Timing", "all": "全局"}
        focus_cn = focus_tag_map.get(focus, "手枪局")

        self.cards_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.cards_dir / f"{map_name}_{safe_name}_{side_u}_{focus_cn}_赛前简报.png"

        W, H = 1440, 920
        accent = (245, 158, 11) if side_u == "T" else (56, 189, 248)
        accent_soft = (245, 158, 11, 55) if side_u == "T" else (56, 189, 248, 55)

        canvas = Image.new("RGBA", (W, H), (11, 18, 32, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")

        # Fonts
        f_title = _load_font(28, bold=True)
        f_sub = _load_font(15, bold=False)
        f_sec = _load_font(17, bold=True)
        f_bold15 = _load_font(15, bold=True)
        f_bold14 = _load_font(14, bold=True)
        f_bold13 = _load_font(13, bold=True)
        f_reg13 = _load_font(13, bold=False)
        f_reg12 = _load_font(12, bold=False)
        f_ring = _load_font(16, bold=True)
        f_ring_sub = _load_font(12, bold=True)

        # Subtle background tactical grid lines
        for gx in range(0, W, 60):
            draw.line([(gx, 0), (gx, H)], fill=(148, 163, 184, 12), width=1)
        for gy in range(0, H, 60):
            draw.line([(0, gy), (W, gy)], fill=(148, 163, 184, 12), width=1)

        # ---------------- Header Bar (y: 0..108) ----------------
        draw.rectangle([(0, 0), (W, 108)], fill=(15, 23, 42, 245))
        draw.rectangle([(0, 0), (W, 4)], fill=(*accent, 255))
        draw.line([(0, 108), (W, 108)], fill=(51, 65, 85, 220), width=1)

        # Side badge pill (use pre-blended RGB so Pillow 13 never clobbers alpha!)
        badge_text = "进攻端 T 研判" if side_u == "T" else "防守端 CT 研判"
        badge_bg = _blend_rgb(accent, (15, 23, 42), 0.20)
        draw.rounded_rectangle([(32, 22), (178, 56)], radius=8, fill=(*badge_bg, 255), outline=(*accent, 255), width=2)
        bw = _text_width(draw, badge_text, f_bold15)
        draw.text((32 + (146 - bw) / 2, 27), badge_text, font=f_bold15, fill=(*accent, 255))

        # Map badge
        map_badge = f"{map_cn} · {map_name.upper()}"
        mb_w = _text_width(draw, map_badge, f_bold14) + 28
        draw.rounded_rectangle([(190, 22), (190 + mb_w, 56)], radius=8, fill=(30, 41, 59, 255), outline=(71, 85, 105, 255), width=1)
        draw.text((204, 29), map_badge, font=f_bold14, fill=(226, 232, 240, 255))

        # Target headline
        stack_size = int(target.get("stack_size") or 1)
        matches_cnt = int(target.get("matches_count") or 0)
        tot_rounds = int(target.get("total_rounds") or 0)
        stack_str = f"{stack_size}人车队" if stack_size >= 2 else "单排/未知车队"
        title_str = _truncate_text(draw, f"赛前对手简报：{t_name}", f_title, 760)
        draw.text((32, 62), title_str, font=f_title, fill=(248, 250, 252, 255))

        meta_x = 204 + mb_w + 18
        meta_str = f"样本：{matches_cnt} 场去重对局 / {tot_rounds} 回合  ·  {stack_str}"
        draw.text((meta_x, 30), _truncate_text(draw, meta_str, f_sub, 560), font=f_sub, fill=(148, 163, 184, 255))

        # Top-right KPI pills
        all_pred = preds.get("all", {})
        focus_pred = preds.get(focus, all_pred)
        pace = dossier.get("details", {}).get("opening_pace", {}).get(side_u, {})
        ct_agg = dossier.get("details", {}).get("ct_aggression", {})
        gun_t = (dossier.get("details", {}).get("gun_timing") or {}).get(side_u, {})
        if focus == "full" and gun_t.get("n", 0) > 0:
            if side_u == "T":
                kpi_items = [
                    ("长枪胜率", f"{focus_pred.get('win_rate_pct', 0):.0f}%", (52, 211, 153)),
                    ("先抢中率", f"{gun_t.get('mid_control_pct', 0)}%", (167, 139, 250)),
                    ("首杀均时", f"{gun_t.get('avg_first_kill_sec', 0):.1f}s", (248, 250, 252)),
                    ("下包均时", f"{gun_t.get('avg_plant_sec', 0):.0f}s" if gun_t.get("avg_plant_sec") else "-", accent),
                ]
            else:
                kpi_items = [
                    ("长枪胜率", f"{focus_pred.get('win_rate_pct', 0):.0f}%", (52, 211, 153)),
                    ("首杀均时", f"{gun_t.get('avg_first_kill_sec', 0):.1f}s", (248, 250, 252)),
                    ("首道具", f"{gun_t.get('avg_first_util_sec', 0):.1f}s", accent),
                    ("长枪前压", f"{gun_t.get('early_push_pct', 0)}%", (248, 113, 113)),
                ]
        elif focus == "pistol" and focus_pred.get("n", 0) > 0:
            kpi_items = [
                ("手枪胜率", f"{focus_pred.get('win_rate_pct', 0):.0f}%", (52, 211, 153)),
                ("手枪样本", f"{focus_pred.get('n', 0)}局", (244, 114, 182)),
                ("主倾向", str(focus_pred.get("top_zone", "-")), accent),
                ("CT前压率", f"{ct_agg.get('team_push_pct', 0):.0f}%", (248, 113, 113)),
            ]
        else:
            kpi_items = [
                ("胜率", f"{all_pred.get('win_rate_pct', 0):.0f}%", (52, 211, 153)),
                ("首杀均时", f"{pace.get('avg_first_kill_sec', 0):.1f}s", (248, 250, 252)),
                ("节奏", str(pace.get("style_tag", "-")), accent),
                ("CT前压率", f"{ct_agg.get('team_push_pct', 0):.0f}%", (248, 113, 113)),
            ]
        kx = W - 32
        for k_label, k_val, k_col in reversed(kpi_items):
            kw = max(96, int(max(_text_width(draw, k_val, f_bold15), _text_width(draw, k_label, f_reg12)) + 28))
            kx -= kw
            draw.rounded_rectangle([(kx, 22), (kx + kw, 76)], radius=10, fill=(30, 41, 59, 220), outline=(51, 65, 85, 220), width=1)
            lw = _text_width(draw, k_label, f_reg12)
            vw = _text_width(draw, k_val, f_bold15)
            draw.text((kx + (kw - lw) / 2, 28), k_label, font=f_reg12, fill=(148, 163, 184, 255))
            draw.text((kx + (kw - vw) / 2, 48), k_val, font=f_bold15, fill=(*k_col, 255))
            kx -= 10

        draw.text(
            (W - 32 - _text_width(draw, "纯几何统计 · 无AI幻觉 | CS战术解析", f_reg12), 84),
            "纯几何统计 · 无AI幻觉 | CS战术解析",
            font=f_reg12,
            fill=(100, 116, 139, 255),
        )

        # ---------------- Left Panel: 700x700 Calibrated Radar ----------------
        rx0, ry0, rsize = 32, 130, 700
        radar_bg = Image.new("RGBA", (rsize, rsize), (13, 21, 38, 255))
        r_draw = ImageDraw.Draw(radar_bg, "RGBA")

        # Subtle polar/grid backdrop
        for i in range(1, 7):
            p = int(rsize * i / 7)
            r_draw.line([(p, 0), (p, rsize)], fill=(71, 85, 105, 36), width=1)
            r_draw.line([(0, p), (rsize, p)], fill=(71, 85, 105, 36), width=1)

        map_png = self.static_dir / "maps" / f"{map_name}.png"
        if map_png.is_file():
            try:
                m_img = Image.open(map_png).convert("RGBA").resize((rsize, rsize), Image.Resampling.LANCZOS)
                # Slightly dim radar so probability rings & arrows pop crisply
                r_ch, g_ch, b_ch, a_ch = m_img.split()
                a_ch = a_ch.point(lambda v: int(v * 0.88))
                m_img = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
                radar_bg.alpha_composite(m_img)
            except Exception:
                pass

        overlay_layer = Image.new("RGBA", (rsize, rsize), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay_layer, "RGBA")

        ro = dossier.get("radar_overlay") or {}
        anchors = ro.get("site_anchors") or {}
        spawn_key = "T_SPAWN" if side_u == "T" else "CT_SPAWN"
        sp_norm = anchors.get(spawn_key, [0.5, 0.5])
        sp_px = (float(sp_norm[0]) * rsize, float(sp_norm[1]) * rsize)
        macro_probs = focus_pred.get("macro_probs", {"A区": 0, "中路": 0, "B区": 0})

        # 1) Draw routes according to route_style:
        #    - "clean" (default): smooth bundled medoid hallway flow ribbons (zero spaghetti, no wall-cutting arrows!)
        #    - "minimal": zero route lines — only clean macro arrows & rings
        #    - "raw": full individual trajectories
        corridors_drawn = 0
        if rstyle == "clean":
            raw_pool: List[List[List[float]]] = []
            if focus == "pistol":
                for pr in ((ro.get("pistol_team_paths") or {}).get(side_u) or [])[:10]:
                    for pl in pr.get("players") or []:
                        if len(pl.get("pts") or []) >= 2:
                            raw_pool.append(pl["pts"])
            else:
                for p_rec in (ro.get("paths") or {}).get(side_u, {}).get(focus, []):
                    if len(p_rec.get("pts") or []) >= 2:
                        raw_pool.append(p_rec["pts"])

            corridors = self._bundle_flow_corridors(map_name, raw_pool, max_corridors=4)
            # Draw thinner corridors first, boldest main corridor on top
            for corr in reversed(corridors):
                c_col = SITE_COLORS.get(corr["macro"], accent)
                px_pts = [(pt[0] * rsize, pt[1] * rsize) for pt in corr["pts"]]
                w_rib = max(3, min(8, int(round(3 + corr["share"] * 7.5))))
                a_rib = max(145, min(225, int(round(135 + corr["share"] * 100))))
                self._draw_flow_ribbon(od, px_pts, c_col, width=w_rib, alpha=a_rib)
                corridors_drawn += 1

        elif rstyle == "raw":
            if focus == "pistol":
                p_rounds = (ro.get("pistol_team_paths") or {}).get(side_u) or []
                mate_col = (56, 189, 248) if side_u == "CT" else (251, 191, 36)
                for pr in p_rounds[:8]:
                    for pl in pr.get("players") or []:
                        if pl.get("is_target"):
                            continue
                        pts = pl.get("pts") or []
                        if len(pts) < 2:
                            continue
                        px_pts = [(float(pt[0]) * rsize, float(pt[1]) * rsize) for pt in pts]
                        od.line(px_pts, fill=(*mate_col, 80), width=2)
                for pr in p_rounds[:8]:
                    for pl in pr.get("players") or []:
                        if not pl.get("is_target"):
                            continue
                        pts = pl.get("pts") or []
                        if len(pts) < 2:
                            continue
                        px_pts = [(float(pt[0]) * rsize, float(pt[1]) * rsize) for pt in pts]
                        od.line(px_pts, fill=(244, 114, 182, 200), width=3)
            else:
                side_paths = (ro.get("paths") or {}).get(side_u, {}).get(focus, [])
                for p_rec in side_paths:
                    pts = p_rec.get("pts") or []
                    if len(pts) < 2:
                        continue
                    ecol = ECON_COLORS.get(p_rec.get("econ", "full"), (148, 163, 184))
                    px_pts = [(float(pt[0]) * rsize, float(pt[1]) * rsize) for pt in pts]
                    od.line(px_pts, fill=(*ecol, 115), width=2)

        # Draw crisp C4 bomb plant diamonds for T pistol rounds
        if focus == "pistol" and side_u == "T":
            for bp in (ro.get("pistol_plants") or {}).get("T") or []:
                bpt = bp.get("pt") or []
                if len(bpt) >= 2:
                    bx, by = float(bpt[0]) * rsize, float(bpt[1]) * rsize
                    od.polygon([(bx, by - 7), (bx + 7, by), (bx, by + 7), (bx - 7, by)], fill=(239, 68, 68, 240), outline=(255, 255, 255, 235))

        # 2) Draw straight macro arrows ONLY in "minimal" mode (or fallback if no corridors were drawn)
        if rstyle == "minimal" or (rstyle == "clean" and corridors_drawn == 0):
            for site in MACRO_SITES:
                anc = anchors.get(site, [0.5, 0.5])
                ax, ay = float(anc[0]) * rsize, float(anc[1]) * rsize
                pct = int(macro_probs.get(site, 0))
                if pct <= 0:
                    continue
                sc = SITE_COLORS[site]
                arrow_w = 2 + int(round(pct / 16.0))
                arrow_a = min(225, 85 + int(pct * 2.0))
                self._draw_arrow(od, sp_px, (ax, ay), (*sc, arrow_a), width=arrow_w, head_len=14 + arrow_w)

        # Spawn marker dot
        od.ellipse([(sp_px[0] - 8, sp_px[1] - 8), (sp_px[0] + 8, sp_px[1] + 8)], fill=(*accent, 235), outline=(255, 255, 255, 235), width=2)
        sp_lbl = "T起点" if side_u == "T" else "CT起点"
        od.text((max(8, min(rsize - 48, sp_px[0] - 18)), max(8, min(rsize - 22, sp_px[1] + 10))), sp_lbl, font=f_ring_sub, fill=(248, 250, 252, 235))

        # 3) Translucent zone probability rings (SKIP 0% zones to keep radar clutter-free!)
        top_bubbles = (ro.get("zone_bubbles") or {}).get(side_u, {}).get(focus, [])
        ring_label_specs = []
        for site in MACRO_SITES:
            pct = int(macro_probs.get(site, 0))
            if pct <= 0:
                continue
            anc = anchors.get(site, [0.5, 0.5])
            ax, ay = float(anc[0]) * rsize, float(anc[1]) * rsize
            cnt = int(focus_pred.get("counts", {}).get(site, 0))
            sc = SITE_COLORS[site]
            rad = 26 + int(pct * 0.55)
            fill_a = 26 + int(pct * 0.85)
            od.ellipse([(ax - rad, ay - rad), (ax + rad, ay + rad)], fill=(*sc, min(110, fill_a)), outline=(*sc, 230), width=3)
            inner_r = max(14, rad - 8)
            od.ellipse([(ax - inner_r, ay - inner_r), (ax + inner_r, ay + inner_r)], outline=(*sc, 105), width=1)
            ring_label_specs.append((site, ax, ay, pct, cnt, sc))

        if top_bubbles:
            tb0 = top_bubbles[0]
            bx0, by0 = float(tb0["cx"]) * rsize, float(tb0["cy"]) * rsize
            od.ellipse([(bx0 - 6, by0 - 6), (bx0 + 6, by0 + 6)], fill=(255, 255, 255, 235), outline=(15, 23, 42, 255), width=2)

        label_rects: List[Tuple[float, float, float, float]] = []
        for site, ax, ay, pct, cnt, sc in ring_label_specs:
            # Label pill centered at ring (clamped inside radar)
            lbl_main = f"{site} {pct}%"
            if side_u == "CT":
                avg_d = float((focus_pred.get("avg_defenders") or {}).get(site, 0.0))
                lbl_sub = f"均{avg_d:.1f}人"
            else:
                lbl_sub = f"{cnt}回合"
            lw = max(_text_width(od, lbl_main, f_ring), _text_width(od, lbl_sub, f_ring_sub)) + 20
            lh = 40
            lx = max(8, min(rsize - lw - 8, ax - lw / 2))
            ly = max(8, min(rsize - lh - 8, ay - lh / 2))
            od.rounded_rectangle([(lx, ly), (lx + lw, ly + lh)], radius=8, fill=(11, 18, 32, 235), outline=(*sc, 235), width=2)
            mw = _text_width(od, lbl_main, f_ring)
            sw = _text_width(od, lbl_sub, f_ring_sub)
            od.text((lx + (lw - mw) / 2, ly + 3), lbl_main, font=f_ring, fill=(248, 250, 252, 255))
            od.text((lx + (lw - sw) / 2, ly + 22), lbl_sub, font=f_ring_sub, fill=(*sc, 255))
            label_rects.append((lx, ly, lx + lw, ly + lh))

        # 4) Non-overlapping smart callout tag for target's #1 subzone centroid
        if top_bubbles:
            tb = top_bubbles[0]
            bx, by = float(tb["cx"]) * rsize, float(tb["cy"]) * rsize
            tag = f"常驻:{tb['name']} ({tb['pct']:.0f}%)"
            tw = _text_width(od, tag, f_ring_sub) + 14
            th = 22
            cand_offsets = [
                (bx - tw / 2, by - 78),
                (bx - tw / 2, by + 56),
                (bx + 18, by - 58),
                (bx + 18, by + 36),
                (bx - tw - 18, by - 58),
                (bx - tw - 18, by + 36),
                (bx - tw / 2, by - 108),
                (bx - tw / 2, by + 84),
            ]
            chosen_tx, chosen_ty = max(8, min(rsize - tw - 8, bx - tw / 2)), max(50, min(rsize - th - 8, by + 58))
            for ox, oy in cand_offsets:
                cx_t = max(8, min(rsize - tw - 8, ox))
                cy_t = max(50, min(rsize - th - 8, oy))
                rect = (cx_t, cy_t, cx_t + tw, cy_t + th)
                if not any(_rects_overlap(rect, lr, pad=6.0) for lr in label_rects):
                    chosen_tx, chosen_ty = cx_t, cy_t
                    break
            # Leader line stopping at outer edge of tag
            od.line([(bx, by), (chosen_tx + tw / 2, chosen_ty + th / 2)], fill=(248, 250, 252, 130), width=1)
            od.rounded_rectangle([(chosen_tx, chosen_ty), (chosen_tx + tw, chosen_ty + th)], radius=6, fill=(15, 23, 42, 238), outline=(248, 250, 252, 210), width=1)
            od.text((chosen_tx + 7, chosen_ty + 3), tag, font=f_ring_sub, fill=(248, 250, 252, 255))

        radar_bg.alpha_composite(overlay_layer)

        # Rounded border frame around radar
        draw.rounded_rectangle([(rx0 - 1, ry0 - 1), (rx0 + rsize + 1, ry0 + rsize + 1)], radius=14, outline=(51, 65, 85, 255), width=2)
        canvas.paste(radar_bg, (rx0, ry0))

        # Radar corner overlay title (explicitly shows Pistol 5-man vs Gun Timing vs All!)
        fn_val = int(focus_pred.get("n") or 0)
        if focus == "pistol":
            if side_u == "CT":
                r_title = f"手枪局专项 · 全队5人开局布防(7-13s · {fn_val}局)"
            else:
                r_title = f"手枪局专项 · 全队5人走位与落点({fn_val}局)"
        elif focus == "full":
            if side_u == "CT":
                r_title = f"长枪局布防兵力(大圆) + 本人前13s路线({fn_val}回合)"
            else:
                r_title = f"长枪局落点概率(大圆) + 本人前18s路线({fn_val}回合)"
        elif focus == "force":
            r_title = f"强起局专项 · 全队倾向与本人路线({fn_val}回合)"
        else:
            if side_u == "CT":
                r_title = f"全局布防兵力(大圆) + 本人前13s路线({fn_val}回合)"
            else:
                r_title = f"全局落点概率(大圆) + 本人前18s路线({fn_val}回合)"
        rtw = _text_width(draw, r_title, f_bold14) + 22
        draw.rounded_rectangle([(rx0 + 12, ry0 + 12), (rx0 + 12 + rtw, ry0 + 42)], radius=7, fill=(11, 18, 32, 220), outline=(71, 85, 105, 190), width=1)
        draw.text((rx0 + 23, ry0 + 19), r_title, font=f_bold14, fill=(226, 232, 240, 255))

        # Radar bottom legend strip (y: 842..888)
        draw.rounded_rectangle([(rx0, 842), (rx0 + rsize, 888)], radius=10, fill=(15, 23, 42, 240), outline=(51, 65, 85, 200), width=1)
        lg_x = rx0 + 14
        if rstyle == "clean":
            draw.text((lg_x, 857), "主干流向(粗细=频次):", font=f_reg12, fill=(148, 163, 184, 255))
            lg_x += 128
            for site in MACRO_SITES:
                sc = SITE_COLORS[site]
                draw.line([(lg_x, 865), (lg_x + 18, 865)], fill=(*sc, 235), width=4)
                draw.text((lg_x + 22, 857), site, font=f_reg12, fill=(203, 213, 225, 255))
                lg_x += 56
            if focus == "pistol" and side_u == "T":
                draw.polygon([(lg_x + 6, 859), (lg_x + 12, 865), (lg_x + 6, 871), (lg_x, 865)], fill=(239, 68, 68, 240), outline=(255, 255, 255, 220))
                draw.text((lg_x + 18, 857), "下包点", font=f_reg12, fill=(248, 113, 113, 255))
        elif rstyle == "minimal":
            draw.text((lg_x, 857), "极简模式: 仅展示大方向概率箭头与常驻点位", font=f_reg12, fill=(203, 213, 225, 255))
        elif focus == "pistol":
            mate_col = (56, 189, 248) if side_u == "CT" else (251, 191, 36)
            draw.line([(lg_x, 865), (lg_x + 20, 865)], fill=(244, 114, 182, 245), width=3)
            draw.text((lg_x + 25, 857), "目标本人", font=f_reg12, fill=(244, 114, 182, 255))
            lg_x += 92
            draw.line([(lg_x, 865), (lg_x + 20, 865)], fill=(*mate_col, 210), width=2)
            draw.text((lg_x + 25, 857), "其余4名队友", font=f_reg12, fill=(203, 213, 225, 255))
            lg_x += 108
            if side_u == "T":
                draw.polygon([(lg_x + 6, 859), (lg_x + 12, 865), (lg_x + 6, 871), (lg_x, 865)], fill=(239, 68, 68, 240), outline=(255, 255, 255, 220))
                draw.text((lg_x + 18, 857), "手枪下包点", font=f_reg12, fill=(248, 113, 113, 255))
        else:
            draw.text((lg_x, 857), "细线=本人:", font=f_reg12, fill=(148, 163, 184, 255))
            lg_x += 66
            for lbl, col in [("手枪", ECON_COLORS["pistol"]), ("强起", ECON_COLORS["force"]), ("长枪", ECON_COLORS["full"]), ("ECO", ECON_COLORS["eco"])]:
                draw.line([(lg_x, 865), (lg_x + 18, 865)], fill=(*col, 230), width=3)
                draw.text((lg_x + 23, 857), lbl, font=f_reg12, fill=(203, 213, 225, 255))
                lg_x += 60
        match_ids = " / ".join(m["demo_id"][:6] for m in (dossier.get("matches") or [])[:3])
        m_txt = f"去重源: {match_ids}"
        draw.text((rx0 + rsize - _text_width(draw, m_txt, f_reg12) - 16, 857), m_txt, font=f_reg12, fill=(100, 116, 139, 255))

        # ---------------- Right Column: Structured Tactical Cards ----------------
        cx0, cw = 760, 648

        # Card 1: Economy-Split Direction Predictor (y: 130..404, h=274)
        c1y0, c1y1 = 130, 404
        draw.rounded_rectangle([(cx0, c1y0), (cx0 + cw, c1y1)], radius=14, fill=(15, 23, 42, 240), outline=(51, 65, 85, 220), width=1)
        draw.rectangle([(cx0 + 16, c1y0 + 16), (cx0 + 21, c1y0 + 36)], fill=(*accent, 255))
        c1_title = "经济局方向预测" + ("（进攻端 T）" if side_u == "T" else "（防守端 CT）")
        draw.text((cx0 + 30, c1y0 + 15), c1_title, font=f_sec, fill=(248, 250, 252, 255))

        # Legend dots for stacked bar
        lx_bar = cx0 + cw - 196
        for site in MACRO_SITES:
            sc = SITE_COLORS[site]
            draw.ellipse([(lx_bar, c1y0 + 21), (lx_bar + 10, c1y0 + 31)], fill=(*sc, 255))
            draw.text((lx_bar + 14, c1y0 + 18), site, font=f_reg12, fill=(203, 213, 225, 255))
            lx_bar += 62

        row_specs = [
            ("pistol", "手枪局预测"),
            ("force", "强起局预测"),
            ("full", "长枪局预测"),
        ]
        ry = c1y0 + 52
        for ec_key, ec_title in row_specs:
            cell = preds.get(ec_key, {})
            n_val = int(cell.get("n") or 0)
            conf = str(cell.get("confidence") or "低")
            conf_col = (52, 211, 153) if conf == "高" else ((251, 191, 36) if conf == "中" else (148, 163, 184))

            is_hi = (ec_key == focus)
            draw.rounded_rectangle(
                [(cx0 + 16, ry), (cx0 + cw - 16, ry + 66)],
                radius=10,
                fill=(28, 40, 62, 245) if is_hi else (23, 33, 52, 235),
                outline=(*accent, 235) if is_hi else (51, 65, 85, 160),
                width=2 if is_hi else 1,
            )
            draw.text((cx0 + 28, ry + 8), f"{ec_title}  (n={n_val})", font=f_bold14, fill=(241, 245, 249, 255))

            # Confidence pill (pre-blended RGB so Pillow 13 renders text cleanly)
            cp_txt = f"置信度:{conf}"
            cp_w = _text_width(draw, cp_txt, f_reg12) + 16
            cp_bg = _blend_rgb(conf_col, (23, 33, 52), 0.18)
            draw.rounded_rectangle([(cx0 + cw - 28 - cp_w, ry + 7), (cx0 + cw - 28, ry + 27)], radius=5, fill=(*cp_bg, 255), outline=(*conf_col, 255), width=1)
            draw.text((cx0 + cw - 20 - cp_w, ry + 9), cp_txt, font=f_reg12, fill=(*conf_col, 255))

            # Headline subzone text right beside title
            sub_info = _truncate_text(draw, f"本人常走: {cell.get('top_subzone', '-')}", f_reg12, 250)
            draw.text((cx0 + 215, ry + 10), sub_info, font=f_reg12, fill=(148, 163, 184, 255))

            # Stacked horizontal probability bar
            bx0, by0, bw_tot, bh = cx0 + 28, ry + 34, cw - 56, 22
            draw.rounded_rectangle([(bx0, by0), (bx0 + bw_tot, by0 + bh)], radius=6, fill=(15, 23, 42, 255))
            if n_val > 0:
                mp = cell.get("macro_probs", {})
                cur_x = bx0
                for idx_s, site in enumerate(MACRO_SITES):
                    pct = int(mp.get(site, 0))
                    if pct <= 0:
                        continue
                    seg_w = (bx0 + bw_tot - cur_x) if idx_s == 2 else int(round(bw_tot * pct / 100.0))
                    if seg_w <= 0:
                        continue
                    sc = SITE_COLORS[site]
                    draw.rectangle([(cur_x, by0), (cur_x + seg_w, by0 + bh)], fill=(*sc, 235))
                    seg_txt = f"{site} {pct}%"
                    if seg_w >= _text_width(draw, seg_txt, f_bold13) + 8:
                        st_w = _text_width(draw, seg_txt, f_bold13)
                        draw.text((cur_x + (seg_w - st_w) / 2, by0 + 3), seg_txt, font=f_bold13, fill=(11, 18, 32, 255))
                    cur_x += seg_w
            else:
                nt = "暂无该经济局样本"
                ntw = _text_width(draw, nt, f_reg12)
                draw.text((bx0 + (bw_tot - ntw) / 2, by0 + 4), nt, font=f_reg12, fill=(100, 116, 139, 255))

            ry += 74

        # Card 2: Key Habits & Early Snowball Playbook (y: 420..688, h=268)
        c2y0, c2y1 = 420, 688
        draw.rounded_rectangle([(cx0, c2y0), (cx0 + cw, c2y1)], radius=14, fill=(15, 23, 42, 240), outline=(51, 65, 85, 220), width=1)
        draw.rectangle([(cx0 + 16, c2y0 + 16), (cx0 + 21, c2y0 + 36)], fill=(52, 211, 153, 255))
        draw.text((cx0 + 30, c2y0 + 15), "关键习惯细节 & 前 4 分针对建议 (3:0 / 4:0)", font=f_sec, fill=(248, 250, 252, 255))

        # Mini stat banner inside Card 2 (show Gun Timing when full/T, or Pistol/CT focus)
        if focus == "full" and gun_t.get("n", 0) > 0:
            if side_u == "T":
                phs = gun_t.get("phases") or []
                short_lbls = {"fast": "快攻<32s", "mid": "中控32-58s", "late": "压哨>58s"}
                ph_txt = " | ".join(f"{short_lbls.get(p['key'], p['key'])} {p['pct']}%({p['top_site'].replace('区','')})" for p in phs)
                pl_s = f"{gun_t.get('avg_plant_sec', 0):.0f}s" if gun_t.get("avg_plant_sec") else "-"
                mini_line = f"Timing: {ph_txt} | 首道具{gun_t.get('avg_first_util_sec', 0)}s / 下包{pl_s}"
            else:
                mini_line = f"长枪Timing: 首道具 {gun_t.get('avg_first_util_sec', 0)}s | 前压 {gun_t.get('early_push_pct', 0)}% ({gun_t.get('push_window', '-')}, {gun_t.get('top_push_zone', '-')})"
        elif side_u == "T":
            pc = all_pred.get("plant_counts", {"A区": 0, "B区": 0})
            mini_line = f"节奏: {pace.get('style_tag', '-')} | 首杀 {pace.get('avg_first_kill_sec', 0)}s | 下包均时 {gun_t.get('avg_plant_sec', 0)}s | 下包 A:{pc.get('A区',0)} / B:{pc.get('B区',0)}"
        else:
            mini_line = f"CT前压率: 全队{ct_agg.get('team_push_pct',0):.0f}% / 本人{ct_agg.get('target_push_pct',0):.0f}% | 高频前压点: {ct_agg.get('favorite_team_zone', '-')} | 阵型: {all_pred.get('avg_shape', '-')}"
        draw.rounded_rectangle([(cx0 + 16, c2y0 + 48), (cx0 + cw - 16, c2y0 + 76)], radius=7, fill=(30, 41, 59, 230))
        draw.text((cx0 + 26, c2y0 + 54), _truncate_text(draw, mini_line, f_reg12, cw - 52), font=f_reg12, fill=(203, 213, 225, 255))

        details = dossier.get("details", {})
        playbook = ((details.get("snowball_by_side") or {}).get(side_u) or details.get("snowball_playbook") or [])[:4]
        py = c2y0 + 88
        bullet_bg = _blend_rgb(accent, (15, 23, 42), 0.22)
        for idx_p, tip in enumerate(playbook, start=1):
            wrapped = _wrap_text(draw, tip, f_reg13, cw - 72, max_lines=2)
            # Bullet badge (pre-blended RGB)
            draw.ellipse([(cx0 + 18, py + 2), (cx0 + 38, py + 22)], fill=(*bullet_bg, 255), outline=(*accent, 255), width=1)
            nw = _text_width(draw, str(idx_p), f_reg12)
            draw.text((cx0 + 28 - nw / 2, py + 4), str(idx_p), font=f_reg12, fill=(*accent, 255))
            for li, ltxt in enumerate(wrapped):
                draw.text((cx0 + 46, py + li * 19), ltxt, font=f_reg13, fill=(226, 232, 240, 255))
            py += 44 if len(wrapped) >= 2 else 30

        # Card 3: Recurring Stack Teammates & Signature Utilities (y: 700..888, h=188)
        c3y0, c3y1 = 700, 888
        draw.rounded_rectangle([(cx0, c3y0), (cx0 + cw, c3y1)], radius=14, fill=(15, 23, 42, 240), outline=(51, 65, 85, 220), width=1)
        mid_x = cx0 + 344
        draw.line([(mid_x, c3y0 + 16), (mid_x, c3y1 - 16)], fill=(51, 65, 85, 200), width=1)

        draw.rectangle([(cx0 + 16, c3y0 + 15), (cx0 + 21, c3y0 + 33)], fill=(167, 139, 250, 255))
        draw.text((cx0 + 30, c3y0 + 13), "常驻队友联动 & 习惯", font=f_bold15, fill=(248, 250, 252, 255))

        mates = (dossier.get("stack_teammates") or [])[:3]
        my = c3y0 + 44
        for mate in mates:
            tag = f"{mate['shared_matches']}场·同步{mate['duo_sync_pct']:.0f}%"
            tw = _text_width(draw, tag, f_reg12)
            mname = _truncate_text(draw, mate["name"], f_bold13, (mid_x - cx0 - 48) - tw)
            draw.rounded_rectangle([(cx0 + 16, my), (mid_x - 12, my + 42)], radius=7, fill=(23, 33, 52, 255))
            draw.text((cx0 + 24, my + 4), mname, font=f_bold13, fill=(241, 245, 249, 255))
            draw.text((mid_x - 20 - tw, my + 5), tag, font=f_reg12, fill=(167, 139, 250, 255))
            pref_txt = _truncate_text(draw, f"T:{mate['t_pref_zone']}  |  CT:{mate['ct_pref_zone']}", f_reg12, mid_x - cx0 - 44)
            draw.text((cx0 + 24, my + 22), pref_txt, font=f_reg12, fill=(148, 163, 184, 255))
            my += 47

        # Right side of Card 3: Signature Opening Utilities
        ux0 = mid_x + 14
        draw.rectangle([(ux0, c3y0 + 15), (ux0 + 5, c3y0 + 33)], fill=(251, 146, 60, 255))
        draw.text((ux0 + 14, c3y0 + 13), "招牌开局道具 Top 3", font=f_bold15, fill=(248, 250, 252, 255))

        utils = (details.get("signature_utilities") or [])[:3]
        uy = c3y0 + 44
        if not utils:
            draw.text((ux0 + 4, uy + 10), "暂未检测到高频开局道具", font=f_reg12, fill=(100, 116, 139, 255))
        for u in utils:
            u_col = (56, 189, 248) if u["kind"] == "smoke" else ((251, 146, 60) if u["kind"] == "molotov" else (250, 204, 21))
            draw.rounded_rectangle([(ux0, uy), (cx0 + cw - 16, uy + 42)], radius=7, fill=(23, 33, 52, 255))
            line1 = _truncate_text(draw, f"R{u['round_num']} {u['sec']:.1f}s · {u['zone']}{u['kind_cn']} ({u['style']})", f_bold13, (cx0 + cw - 16) - ux0 - 18)
            draw.text((ux0 + 10, uy + 4), line1, font=f_bold13, fill=(*u_col, 255))
            line2 = _truncate_text(draw, f"{u['team']} {u['thrower']} · 出现{u['use_count']}次", f_reg12, (cx0 + cw - 16) - ux0 - 18)
            draw.text((ux0 + 10, uy + 22), line2, font=f_reg12, fill=(148, 163, 184, 255))
            uy += 47

        canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
        return out_path
