# CS2 战术复盘台（CS2 Tactical War Room）

[English](README.md) | **简体中文**

> **本地优先、纯统计无 AI 幻觉** 的 CS2 桌面风战术复盘与赛前侦察工作台。
> 集 **2D 战术雷达回放**、**经济局路线与宫格对比**、**CS2 客户端按需双向同步**、**赛前对手侦察 + 一键复制给 DeepSeek/AI 分析**、**手枪局 5 人独立第一视角视频库** 及 **游戏内免切屏道具练习台** 于一体。

🎥 **实机演示视频**：[横屏完整版 (43s)](https://youtu.be/7F8omboyu-U) · [竖屏速览版 (33s)](https://youtube.com/shorts/HidrEBZ6irM)

![2D 战术雷达实时动态预览](docs/screenshots/demo_preview.gif)

---

## 界面预览

### 1. 2D 战术雷达回放与实时交火切片
![2D 战术雷达回放](docs/screenshots/01_radar_replay.png)

### 2. 分经济路线叠加与同步起跑对比
![分经济路线叠加](docs/screenshots/02_route_overlay.png)

### 3. 赛前对手侦察（去过拟合纯统计 + 关键回合直跳 2D + 复制给 DS/AI）
![赛前对手侦察](docs/screenshots/03_scouting_dashboard.png)

### 4. 五人独立第一视角战术视频库（按 Demo / 战术分文件夹管理）
![1P 战术视频库](docs/screenshots/04_tactic_library.png)

---

## 核心功能一览

- **🗺️ 2D 战术雷达分析**：
  - 本地高速解析 `.dem`（兼容完美 / 5E / FACEIT / 官匹），60 FPS 平滑渲染 10 人走位、血量环、真实枪口朝向与视野扇区、烟/火/雷/闪弹道与爆点。
  - 自动按双方装备总值区分 **手枪局 / ECO / 强起半起 / 长枪局**，支持多场同图路线叠加、一屏多回合宫格对比、`▶ 同步起跑`、专注大屏（快捷键 `F`）与纯净小地图 HUD（OBS 叠层）。
- **🎯 赛前对手侦察与关键回合速查（纯几何与概率统计，0 AI 幻觉）**：
  - **零配置后台监听**：自动监听本机完美（`csgodemocache`）、5E（`5EDemocache`）、Valve（`replays`）与自定义目录，客户端下载回放后自动后台解析入库；另支持 FACEIT 官方 API v4 与直链批量导入。
  - **最近场次必看关键回合 → 一键直跳 2D**：自动挑出对手最近 1~3 场最具价值的回合（R1/R13 手枪局、首个长枪局、CT 前压回合），点击直接载入并跳进 2D 雷达该回合具体复盘。
  - **去过拟合基础统计**：输出原始局数 `x/n`、长枪第一时间击杀 Timing 分布（`<15s / 15~25s / 25~40s / >40s`）、不绑死地图位置的 **香农熵规律度与数学习惯画像**，支持一键导出 `1440×920` 进攻端 T + 防守端 CT 双面简报图发队友。
  - **一键「复制给 DS / AI」深度战术分析（零 API 费）**：点击按钮即可把上述全部客观硬数据（含样本量 `x/n`、首杀 Timing、香农熵规律度、最近关键回合）打包成**带防过拟合约束的教练级提示词**，直接粘贴进你自己的 **DeepSeek / ChatGPT / Kimi / Claude** 做深度指挥反推！
- **🎬 手枪局 & 默认战术 5 人独立 1P 视频库**：
  - 在 2D 雷达工具栏点击 **「录本回合 5人1P」**，按 `exports/tactic_packs/<Demo名称>/<战术文件夹>/` 分别保存 `01~05` 五名选手纯净第一视角 `.mp4`，支持 `0.25x / 0.5x / 1x` 慢放与一键定位文件单发队友。
- **🏋️ 个人道具库与游戏内免切屏互动练习台**：
  - 支持从复盘/侦察一键收藏道具；启动 `-insecure` 跑图服后自动切图带练（引导锁准星 → 盲瞄 `getpos` 实时误差校准），全程通过游戏内热键（`F6` 归位 / `F7` 切换引导与盲瞄 / `F8` 下一颗 / `F9` 上一颗 / `F10` 计完成 / `N` 重放）免切屏练完。
- **🔗 CS2 客户端按需同步（官方接口，零 VAC 风险）**：
  - 顶部同步胶囊支持 `纯 2D` / `控 CS2` / `跟 CS2` / `双向` 四档切换，基于官方 `-netconport` 与 GSI 协议，不注入游戏进程。

---

## 零基础 3 步安装与使用教程

### 第 1 步：准备环境（Windows 推荐）
1. 安装 **Python 3.10+**（官网：https://www.python.org/downloads/），安装界面**务必勾选 `Add Python to PATH`**。
2. 从右侧 [**Releases**](https://github.com/nianfangomo-bit/cs2-tactical-war-room/releases) 下载最新压缩包解压，或克隆本仓库：
   ```powershell
   git clone https://github.com/nianfangomo-bit/cs2-tactical-war-room.git
   cd cs2-tactical-war-room
   ```
3. **FFmpeg 已内置零配置**：`requirements.txt` 已包含 `imageio-ffmpeg`，首次安装依赖后自动具备 `.mp4` 录屏能力，无需手动配置环境变量。

### 第 2 步：一键启动工作台
- **方式 A（推荐）**：直接双击根目录的 **`启动工作台.bat`**（英文系统可双击 **`start_warroom.bat`**），脚本会自动检测 Python 与依赖包（首次运行自动 `pip install -r requirements.txt`），随后自动打开浏览器 `http://127.0.0.1:18765`（右上角支持 **`EN / 中`** 一键切换中英文界面、深/浅色主题切换）。
- **方式 B（命令行）**：
  ```powershell
  pip install -r requirements.txt
  python server/app.py
  ```

### 第 3 步：连接 CS2 客户端（可选）
在 Steam 右键 **Counter-Strike 2 → 属性 → 启动选项** 加入 `-netconport 2121`，随后在工作台右上角点击 **`● 纯 2D ▾` → CS2 连接与端口配置 → 一键写入 CS2 cfg** 即可。

---

## 常见问题（FAQ）

- **Q：依赖安装慢怎么办？**
  - 国内网络可用清华源一键安装：`pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`
- **Q：会被 VAC 封禁吗？**
  - 不会。纯读取本地 `.dem` + Valve 官方 `-netconport` / GSI 接口，**零内存读写、零进程注入**；互动跑图练习默认在 `-insecure` 本地单机房运行。
- **Q：需要配任何 AI 的 API Key 吗？**
  - 完全不需要。所有统计与渲染均在本地免费运行；如需让大模型帮做战术推演，点击侦察页的 **「复制给 DS / AI」** 直接粘进网页版 DeepSeek 即可。

## 本地数据与隐私说明

`uploads/`、`cache/`、`exports/`、`data/`、`cfg_profiles/` 及 `*.dem` / `*.mp4` 均已加入 `.gitignore`，个人录像、导出视频与 CFG 仅保留在本地硬盘。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
