# PerfMonitor

Android 手机应用性能实时监控工具，支持任意 App（Unity 游戏、UE 游戏、原生应用均可），无需 Root。

---

## 环境要求

| 依赖 | 说明 |
|------|------|
| Python 3.10+ | 需要支持 `X \| Y` 类型注解语法 |
| Android SDK Platform Tools | 提供 `adb` 命令行工具 |
| USB 调试已开启 | 手机开发者选项 → USB 调试 |

### 安装 ADB

1. 下载 [Android SDK Platform Tools](https://developer.android.com/studio/releases/platform-tools)
2. 解压到任意目录，例如 `C:\platform-tools`
3. 将该目录添加到系统 PATH 环境变量
4. 验证安装：

```bash
adb version
```

---

## 安装与启动

```bash
# 1. 进入项目目录
cd D:\GitHub\PerfMonitor

# 2. 安装 Python 依赖
python -m pip install -r requirements.txt

# 3. 连接 Android 设备（USB），首次连接需在手机上点击「允许 USB 调试」

# 4. 验证设备已识别
adb devices

# 5. 双击 启动PerfMonitor.bat，或命令行启动：
启动PerfMonitor.bat
# 也可直接执行：python main.py
```

---

## 界面说明

```
┌──────────────────────────────────────────────────────────────────┐
│  Device: [Pixel 7  [serial] ▼]  [↻]                             │
│  App:    [com.example.game   ▼]  [↻ Apps]  [⊙ Foreground]  [▶ Start] │
├──────────────────────────────────────────────────────────────────┤
│   FPS      CPU App   CPU Sys    Memory     GPU       Battery     │
│  60.0      12.3%     45.1%     234 MB      N/A        85%       │
├──────────────────────────────────────────────────────────────────┤
│  FPS 折线图   (滚动 120 秒窗口)                                   │
│  CPU 折线图   (蓝=App进程, 红=系统总体)                           │
│  Memory 折线图 (Y 轴自动缩放)                                     │
│  GPU 折线图                                                      │
└──────────────────────────────────────────────────────────────────┘
```

### 工具栏按钮

| 按钮 | 功能 |
|------|------|
| `↻`（设备旁）| 重新扫描已连接的 Android 设备 |
| `↻ Apps` | 刷新设备上的运行进程列表 |
| `⊙ Foreground` | 自动检测当前前台 App，免于手动输入包名 |
| App 输入框 | 可直接手动输入包名（如列表中未出现目标 App）|
| `▶ Start` | 开始采集，按钮变为 `■ Stop` |
| `■ Stop` | 停止采集并保存本次会话数据 |

---

## 采集指标说明

| 指标 | 采集方式 | 需要 Root |
|------|----------|----------|
| FPS | 优先 `dumpsys SurfaceFlinger --latency <layer>`，按 App 自己的 Surface 层统计每帧 present 时间戳（游戏 / SurfaceView 唯一可用的路径）；找不到层时退回 `dumpsys gfxinfo framestats`（HWUI 应用） | 否 |
| Jank 帧数 | 同上，帧间隔 > 2× 屏幕刷新周期判定为 Jank | 否 |
| CPU App | `/proc/stat` + `/proc/<pid>/stat` 两次采样差值 | 否 |
| CPU System | `/proc/stat` 全局两次采样差值 | 否 |
| Memory (PSS) | `dumpsys meminfo`，含 Java/Native/Graphics 分项 | 否 |
| GPU | 探测厂商 sysfs 路径（高通 Adreno / ARM Mali / MediaTek）| 部分机型需要 |
| Battery | `dumpsys battery` + `current_now` sysfs 节点 | 否 |

> GPU 显示 `N/A` 说明当前机型的 sysfs 路径未被识别，通常见于非主流 SoC 或权限不足。

---

## 数据存储

每次会话的数据自动写入本地 SQLite 数据库：

```
~/.perfmonitor/data.db
```

包含两张表：

- `sessions`：会话基本信息（设备、包名、开始/结束时间）
- `metrics`：每秒采样数据（FPS、CPU、内存、GPU、电池等全部字段）

---

## 项目结构

```
PerfMonitor/
├── 启动PerfMonitor.bat               # Windows 双击启动入口
├── main.py                          # 入口
├── requirements.txt
├── core/
│   ├── device_manager.py            # ADB 设备发现
│   ├── session.py                   # 采集线程（QThread）
│   └── android/
│       ├── adb.py                   # ADB 命令封装
│       └── collectors/
│           ├── fps.py               # FPS & Jank
│           ├── cpu.py               # CPU 使用率
│           ├── memory.py            # 内存（PSS 分项）
│           ├── gpu.py               # GPU 使用率
│           └── battery.py           # 电量 & 温度 & 电流
├── storage/
│   └── db.py                        # SQLite 录制
└── ui/
    ├── main_window.py               # 主窗口
    └── widgets/
        ├── stats_bar.py             # 顶部数字卡片
        └── chart_panel.py           # 实时折线图（pyqtgraph）
```
