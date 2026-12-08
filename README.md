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
┌────────────────────────────────────────────────────────────────────────────┐
│  Device: [Pixel 4 XL [serial] ▼]  [↻]                                      │
│  App:    [com.example.game    ▼]  [↻ Apps]  [⊙ Foreground]  [▶ Start]      │
├────────────────────────────────────────────────────────────────────────────┤
│  [● CPU 主线程瓶颈]  UnityMain 单核 91%（GPU 45%@585MHz）   GPU源: kgsl/... │
├────────────────────────────────────────────────────────────────────────────┤
│   FPS      CPU App    CPU 单核     Memory       GPU         Battery        │
│  42.0       13.2%      91.0%       420 MB      45.0%         85%           │
│  60Hz      Sys 45%   UnityMain    Gfx 120M   585MHz(100%)   37.5°C         │
├────────────────────────────────────────────────────────────────────────────┤
│  FPS 折线图   (滚动 120 秒窗口)                                             │
│  CPU 折线图   (橙=Top Thread单核, 蓝=App整机, 红=系统总体, 85%虚线)        │
│  Memory 折线图 (Y 轴自动缩放)                                               │
│  GPU 折线图   (紫=GPU利用率, 青虚线=GPU频率%, 85%虚线)                     │
└────────────────────────────────────────────────────────────────────────────┘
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
| FPS & Ready余量 | 优先 `dumpsys SurfaceFlinger --latency <layer>`，按 App 自己的 Surface 层统计每帧 present 时间戳与 `frameReady` 余量（游戏 / SurfaceView 唯一可用的路径）；找不到层时退回 `dumpsys gfxinfo framestats`（HWUI 应用） | 否 |
| Jank 帧数 | 同上，帧间隔 > 2× 屏幕刷新周期判定为 Jank | 否 |
| CPU App / System | `/proc/stat` + `/proc/<pid>/stat` 两次采样差值（整机核数口径） | 否 |
| CPU 单核热点 & 大核频率 | 单次批处理读取 `/proc/stat` 分核 + `/proc/<pid>/task/*/stat` + `cpufreq/policy*`，识别 `UnityMain`、`UnityGfxDeviceW` 等引擎线程单核占比（避免 8 核均摊误判） | 否 |
| Memory (PSS) | `dumpsys meminfo`，含 Java/Native/Graphics 分项 | 否 |
| GPU 利用率 & 频率 | 探测多厂商 sysfs/devfreq（Adreno `gpu_busy_percentage`/`gpubusy`/`gpuclk`、Mali `utilization`/`devfreq`、MediaTek `ged/gpu_loading`）；若 Adreno sysfs 被 SELinux 锁住，自动推送免 Root 助手 `pm_kgsl_gpu` 经 `/dev/kgsl-3d0` 读取硬件计数器与实际频率（Adreno 6xx+ 走 GMU XOCLK 墙上时间忙比 `PWR_1 / ALWAYSON`，Adreno 4xx/5xx 走 RBBM 流水线忙比） | 否（部分无权限机型自动走 ioctl 兜底） |
| 瓶颈判定 | 3 秒滑动窗口联合 `FPS`、`CPU 单核线程`、`GPU 利用率/频率`、`温控降频` 自动归类为 `CPU 主线程瓶颈` / `CPU 渲染线程瓶颈` / `GPU 瓶颈` / `疑似 GPU 瓶颈` / `CPU+GPU 双瓶颈` | 否 |
| Battery | `dumpsys battery` + `current_now` sysfs 节点 | 否 |

> 部分机型受 SELinux 限制既无法读 sysfs 也未命中 `/dev/kgsl-3d0` 时，工具会优先退回展示 GPU 频率，并结合单核 CPU 负载与掉帧情况在顶部横幅提示「疑似 GPU 瓶颈」。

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
│   ├── bottleneck.py                # CPU/GPU 瓶颈实时判定
│   ├── device_manager.py            # ADB 设备发现
│   ├── session.py                   # 采集线程（QThread）
│   └── android/
│       ├── adb.py                   # ADB 命令封装
│       └── collectors/
│           ├── fps.py               # FPS & Jank & Ready余量
│           ├── cpu.py               # CPU 整机/单核热点线程/大核频率
│           ├── memory.py            # 内存（PSS 分项）
│           ├── gpu.py               # GPU 利用率 & 频率
│           └── battery.py           # 电量 & 温度 & 电流
├── bin/android/                     # 预编译免 Root KGSL GPU 采集助手 (arm64/armv7a)
├── native/kgsl_gpu/                 # /dev/kgsl-3d0 硬件计数器助手源码
├── storage/
│   └── db.py                        # SQLite 录制（含列迁移）
├── tests/
│   └── test_collectors_and_bottleneck.py
└── ui/
    ├── main_window.py               # 主窗口
    └── widgets/
        ├── stats_bar.py             # 瓶颈横幅 + 顶部数字卡片
        └── chart_panel.py           # 实时折线图（pyqtgraph）
```
