import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.android.collectors.cpu import (
    CPUCollector,
    classify_thread,
    parse_cpufreq,
    parse_pid_stat_line,
    parse_proc_stat,
)
from core.android.collectors.fps import (
    FPSCollector,
    fps_from_window,
    parse_latency,
    parse_latency_records,
)
from core.android.collectors.gpu import (
    GPUCollector,
    lookup_nominal_max_mhz,
    parse_freq_mhz,
    parse_gpu_usage,
    parse_kgsl_helper_output,
)
from core.android.collectors.memory import MemoryCollector, parse_meminfo
from core.bottleneck import BottleneckAnalyzer
import storage.db as db_mod


class _FakeADB:
    def __init__(self, handler, push_ok: bool = True):
        self._handler = handler
        self._push_ok = push_ok
        self.calls: list[str] = []
        self.pushed: list[tuple[str, str]] = []

    def shell(self, cmd: str, timeout: int = 5) -> str:
        self.calls.append(cmd)
        return self._handler(cmd)

    def push(self, local_path: str, remote_path: str, timeout: int = 15) -> bool:
        self.pushed.append((local_path, remote_path))
        return self._push_ok


class TestGPUCollector(unittest.TestCase):
    def test_parse_gpu_usage_variants(self):
        self.assertEqual(parse_gpu_usage(" 32 %", "pct"), 32.0)
        self.assertEqual(parse_gpu_usage("450", "pct"), 45.0)
        self.assertEqual(parse_gpu_usage("78 0 0", "pct"), 78.0)
        self.assertEqual(parse_gpu_usage("88,12,0", "pct"), 88.0)
        self.assertEqual(parse_gpu_usage(" 450000 1000000", "ratio"), 45.0)
        self.assertEqual(parse_gpu_usage("0 0", "ratio"), 0.0)
        self.assertEqual(parse_gpu_usage("63@500000000", "devfreq_load"), 63.0)
        self.assertEqual(parse_gpu_usage("Permission denied", "pct"), -1.0)
        self.assertEqual(parse_gpu_usage("", "ratio"), -1.0)

    def test_parse_freq_mhz(self):
        self.assertEqual(parse_freq_mhz("585000000"), 585.0)
        self.assertEqual(parse_freq_mhz("800000"), 800.0)
        self.assertEqual(parse_freq_mhz("585"), 585.0)
        self.assertEqual(parse_freq_mhz("63@500000000"), 500.0)
        self.assertEqual(parse_freq_mhz("freq(kHz)=720000"), 720.0)
        self.assertEqual(parse_freq_mhz("No such file"), -1.0)
        self.assertEqual(parse_freq_mhz("0"), -1.0)

    def test_probe_and_collect_single_call(self):
        tick = {"i": 0}

        def handler(cmd: str) -> str:
            if "_rd()" in cmd:
                return "\n".join([
                    "U|ratio|/sys/class/kgsl/kgsl-3d0/gpubusy| 400000 1000000",
                    "FC|/sys/class/kgsl/kgsl-3d0/gpuclk|585000000",
                    "FM|/sys/class/kgsl/kgsl-3d0/max_gpuclk|585000000",
                ])
            tick["i"] += 1
            return "U= 880000 1000000\nFC=585000000\n"

        adb = _FakeADB(handler)
        col = GPUCollector(adb)
        snap = col.collect()

        self.assertEqual(len(adb.calls), 2)  # 1 probe + 1 collect
        self.assertEqual(col.source, "kgsl/gpubusy")
        self.assertEqual(snap["gpu_usage"], 88.0)
        self.assertEqual(snap["gpu_freq_mhz"], 585.0)
        self.assertEqual(snap["gpu_max_mhz"], 585.0)
        self.assertEqual(snap["gpu_freq_pct"], 100.0)

    def test_probe_unavailable(self):
        adb = _FakeADB(lambda _cmd: "")
        col = GPUCollector(adb)
        snap = col.collect()
        self.assertEqual(col.source, "unavailable")
        self.assertEqual(snap["gpu_usage"], -1.0)
        self.assertEqual(snap["gpu_freq_mhz"], -1.0)
        self.assertEqual(snap["gpu_freq_pct"], -1.0)

    def test_parse_kgsl_helper_output(self):
        ok_line = (
            "KGSL_OK chip_id=0x4010800 gpu=Adreno418 mode=rbbm_pipe elapsed_ms=250.40 "
            "usage=85.6 active_mhz=180.0 max_mhz=180.0 freq_pct=100.0"
        )
        parsed = parse_kgsl_helper_output(ok_line)
        self.assertEqual(parsed, {
            "gpu_usage": 85.6,
            "gpu_freq_mhz": 180.0,
            "gpu_max_mhz": 180.0,
            "gpu_freq_pct": 100.0,
            "gpu_name": "Adreno418",
        })
        gmu_line = (
            "KGSL_OK chip_id=0x6040001 gpu=Adreno640 mode=gmu_xoclk elapsed_ms=250.10 "
            "usage=41.2 active_mhz=442.8 max_mhz=-1.0 freq_pct=-1.0"
        )
        self.assertEqual(parse_kgsl_helper_output(gmu_line), {
            "gpu_usage": 41.2,
            "gpu_freq_mhz": 442.8,
            "gpu_max_mhz": -1.0,
            "gpu_freq_pct": -1.0,
            "gpu_name": "Adreno640",
        })
        self.assertIsNone(parse_kgsl_helper_output("KGSL_ERR reason=no_counters"))
        self.assertIsNone(parse_kgsl_helper_output(""))

    def test_kgsl_helper_fallback_when_sysfs_empty(self):
        def handler(cmd: str) -> str:
            if "_rd()" in cmd:
                return "DEV|kgsl|arm64-v8a"
            if "wc -c" in cmd:
                return ""  # missing remotely -> triggers push
            if "--once" in cmd:
                return (
                    "KGSL_OK chip_id=0x4010800 gpu=Adreno418 mode=rbbm_pipe elapsed_ms=250.10 "
                    "usage=81.2 active_mhz=180.0 max_mhz=180.0 freq_pct=100.0"
                )
            return ""

        adb = _FakeADB(handler)
        col = GPUCollector(adb)
        snap = col.collect()

        self.assertEqual(len(adb.pushed), 1)
        self.assertTrue(adb.pushed[0][0].endswith(os.path.join("arm64-v8a", "pm_kgsl_gpu")))
        self.assertEqual(col.source, "kgsl-ioctl (Adreno418)")
        self.assertEqual(snap["gpu_usage"], 81.2)
        self.assertEqual(snap["gpu_freq_mhz"], 180.0)
        self.assertEqual(snap["gpu_freq_pct"], 100.0)

    def test_kgsl_helper_unknown_max_freq(self):
        bin_size = (ROOT / "bin" / "android" / "arm64-v8a" / "pm_kgsl_gpu").stat().st_size

        def handler(cmd: str) -> str:
            if "_rd()" in cmd:
                return "DEV|kgsl|arm64-v8a"
            if "wc -c" in cmd:
                return f"{bin_size} /data/local/tmp/pm_kgsl_gpu"
            if "--once" in cmd:
                return (
                    "KGSL_OK chip_id=0x9090900 gpu=Adreno999 mode=gmu_xoclk elapsed_ms=250.20 "
                    "usage=41.2 active_mhz=442.8 max_mhz=-1.0 freq_pct=-1.0"
                )
            return ""

        adb = _FakeADB(handler)
        col = GPUCollector(adb)
        snap = col.collect()

        self.assertEqual(col.source, "kgsl-ioctl (Adreno999)")
        self.assertEqual(snap["gpu_usage"], 41.2)
        self.assertEqual(snap["gpu_freq_mhz"], 442.8)
        self.assertEqual(snap["gpu_max_mhz"], -1.0)
        self.assertEqual(snap["gpu_freq_pct"], -1.0)

    def test_kgsl_helper_nominal_max_freq_adreno640(self):
        bin_size = (ROOT / "bin" / "android" / "arm64-v8a" / "pm_kgsl_gpu").stat().st_size
        freqs = [415.0, 415.0, 675.0]

        def handler(cmd: str) -> str:
            if "_rd()" in cmd:
                return "DEV|kgsl|arm64-v8a"
            if "wc -c" in cmd:
                return f"{bin_size} /data/local/tmp/pm_kgsl_gpu"
            if "--once" in cmd:
                mhz = freqs.pop(0) if freqs else 415.0
                return (
                    "KGSL_OK chip_id=0x6040001 gpu=Adreno640 mode=gmu_xoclk elapsed_ms=250.20 "
                    f"usage=75.0 active_mhz={mhz:.1f} max_mhz=-1.0 freq_pct=-1.0"
                )
            return ""

        self.assertEqual(lookup_nominal_max_mhz("Adreno 640"), 585.0)
        self.assertEqual(lookup_nominal_max_mhz("Adreno999"), -1.0)

        adb = _FakeADB(handler)
        col = GPUCollector(adb)
        snap1 = col.collect()
        self.assertEqual(col.source, "kgsl-ioctl (Adreno640)")
        self.assertEqual(snap1["gpu_max_mhz"], 585.0)
        self.assertEqual(snap1["gpu_freq_mhz"], 415.0)
        self.assertEqual(snap1["gpu_freq_pct"], 70.9)

        # Higher clocked Plus variant automatically lifts max MHz above nominal
        snap2 = col.collect()
        self.assertEqual(snap2["gpu_max_mhz"], 675.0)
        self.assertEqual(snap2["gpu_freq_pct"], 100.0)


class TestMemoryCollector(unittest.TestCase):
    _SAMPLE_SUMMARY = """
Applications Memory Usage (in Kilobytes):
** MEMINFO in pid 437 [com.demo.game] **

 App Summary
                       Pss(KB)                        Rss(KB)
                        ------                         ------
           Java Heap:    10416                          26684
         Native Heap:    37660                          39224
               Stack:     2140                           2144
            Graphics:   127964                         127964
           TOTAL PSS:   700636            TOTAL RSS:   799868
"""

    def test_parse_meminfo_summary_and_legacy(self):
        parsed = parse_meminfo(self._SAMPLE_SUMMARY)
        self.assertEqual(parsed, {
            "mem_pss_kb": 700636,
            "mem_java_kb": 10416,
            "mem_native_kb": 37660,
            "mem_graphics_kb": 127964,
            "mem_stack_kb": 2140,
        })
        legacy = parse_meminfo("        TOTAL   451234    380000     12000\n")
        self.assertEqual(legacy["mem_pss_kb"], 451234)

    def test_local_summary_default(self):
        adb = _FakeADB(lambda _cmd: self._SAMPLE_SUMMARY)
        col = MemoryCollector(adb, "com.demo.game")

        s1 = col.collect()
        s2 = col.collect()
        self.assertEqual(col.source, "meminfo-local")
        self.assertEqual(adb.calls, [
            "dumpsys meminfo -s --local com.demo.game",
            "dumpsys meminfo -s --local com.demo.game",
        ])
        self.assertEqual(s1["mem_pss_kb"], 700636)
        self.assertEqual(s2["mem_graphics_kb"], 127964)

    def test_fallback_to_local_and_throttled_remote(self):
        # Fallback to plain --local when -s --local is unsupported
        def local_only(cmd: str) -> str:
            if "-s --local" in cmd:
                return "Unknown option: -s"
            if "--local" in cmd:
                return self._SAMPLE_SUMMARY
            return ""

        adb_local = _FakeADB(local_only)
        col_local = MemoryCollector(adb_local, "com.demo.game")
        r1 = col_local.collect()
        r2 = col_local.collect()
        self.assertEqual(col_local.source, "meminfo-local")
        self.assertEqual(r1["mem_pss_kb"], 700636)
        self.assertEqual(r2["mem_pss_kb"], 700636)
        self.assertEqual(adb_local.calls, [
            "dumpsys meminfo -s --local com.demo.game",
            "dumpsys meminfo --local com.demo.game",
            "dumpsys meminfo --local com.demo.game",
        ])

        # Fallback to throttled remote (every 5 ticks) when --local is unsupported
        remote_calls = {"n": 0}

        def remote_only(cmd: str) -> str:
            if "--local" in cmd:
                return "Unknown option: --local"
            remote_calls["n"] += 1
            pss = 500000 if remote_calls["n"] == 1 else 512000
            return f"           TOTAL PSS:   {pss}\n            Graphics:   100000\n"

        adb_rem = _FakeADB(remote_only)
        col_rem = MemoryCollector(adb_rem, "com.demo.game")
        vals = [col_rem.collect()["mem_pss_kb"] for _ in range(6)]
        self.assertEqual(col_rem.source, "meminfo-remote(5s)")
        self.assertEqual(vals, [500000, 500000, 500000, 500000, 500000, 512000])
        self.assertEqual(len(adb_rem.calls), 4)

    def test_no_process_found_does_not_downgrade(self):
        responses = [
            "No process found for: com.demo.game",
            self._SAMPLE_SUMMARY,
        ]
        adb = _FakeADB(lambda _cmd: responses.pop(0))
        col = MemoryCollector(adb, "com.demo.game")

        miss = col.collect()
        self.assertEqual(miss["mem_pss_kb"], 0)
        self.assertEqual(len(adb.calls), 1)
        self.assertFalse(col._probed)
        self.assertEqual(col._mode, "local_summary")

        hit = col.collect()
        self.assertTrue(col._probed)
        self.assertEqual(col.source, "meminfo-local")
        self.assertEqual(hit["mem_pss_kb"], 700636)


class TestCPUCollector(unittest.TestCase):
    def test_parse_pid_stat_line_with_spaces_and_parens(self):
        line = "1234 (AsyncTask #1 (io)) S 100 100 0 0 -1 4194304 10 0 0 0 35 15 0 0 20 0 8 0 1000"
        parsed = parse_pid_stat_line(line)
        self.assertEqual(parsed, (1234, "AsyncTask #1 (io)", 50))

    def test_parse_cpufreq_picks_biggest_cluster(self):
        raw = (
            "/sys/devices/system/cpu/cpufreq/policy0 1400000 1804800\n"
            "/sys/devices/system/cpu/cpufreq/policy4 1800000 2419200\n"
            "/sys/devices/system/cpu/cpufreq/policy7 2841600 2841600\n"
        )
        cur, max_mhz, pct = parse_cpufreq(raw)
        self.assertEqual(cur, 2841.6)
        self.assertEqual(max_mhz, 2841.6)
        self.assertEqual(pct, 100.0)

        # Kernel 3.10 fallback path (/sys/devices/system/cpu/cpu[0-9]*/cpufreq)
        raw_k310 = (
            "/sys/devices/system/cpu/cpu0/cpufreq 960000 1440000\n"
            "/sys/devices/system/cpu/cpu1/cpufreq 960000 1440000\n"
        )
        cur2, max2, pct2 = parse_cpufreq(raw_k310)
        self.assertEqual(cur2, 960.0)
        self.assertEqual(max2, 1440.0)
        self.assertEqual(pct2, 66.7)

    def test_classify_thread(self):
        self.assertEqual(classify_thread(200, 100, "UnityMain"), "main_engine")
        self.assertEqual(classify_thread(201, 100, "UnityGfxDeviceW"), "render")
        self.assertEqual(classify_thread(202, 100, "RenderThread"), "render")
        self.assertEqual(classify_thread(100, 100, "com.example.game"), "main_pid")
        self.assertIsNone(classify_thread(203, 100, "Binder:100_1"))

    def test_single_core_normalization_and_hotplug(self):
        # 8 cores, each advances by 100 ticks -> d_total=800, per_core=100.
        # UnityMain advances by 100 ticks -> 100% single-core while cpu_app is ~12.5%!
        frame1 = "\n".join([
            "cpu  1000 0 0 1000 0 0 0 0",
            *[f"cpu{i} 100 0 0 100 0 0 0 0" for i in range(8)],
            "===PROC===",
            "100 (com.demo.game) S 1 1 0 0 -1 0 0 0 0 0 10 0 0 0 20 0 4 0 100",
            "===THREADS===",
            "100 (com.demo.game) S 1 1 0 0 -1 0 0 0 0 0 10 0 0 0 20 0 4 0 100",
            "101 (UnityMain) S 1 1 0 0 -1 0 0 0 0 0 50 0 0 0 20 0 4 0 100",
            "102 (UnityGfxDeviceW) S 1 1 0 0 -1 0 0 0 0 0 20 0 0 0 20 0 4 0 100",
            "===CPUFREQ===",
            "/sys/devices/system/cpu/cpufreq/policy7 2400000 3000000",
        ])
        # Core 6 offlined in frame 2 (hotplug test)
        frame2 = "\n".join([
            "cpu  1400 0 0 1400 0 0 0 0",
            *[f"cpu{i} 150 0 0 150 0 0 0 0" for i in range(8) if i != 6],
            "===PROC===",
            "100 (com.demo.game) S 1 1 0 0 -1 0 0 0 0 0 110 0 0 0 20 0 4 0 100",
            "===THREADS===",
            "100 (com.demo.game) S 1 1 0 0 -1 0 0 0 0 0 15 0 0 0 20 0 4 0 100",
            "101 (UnityMain) S 1 1 0 0 -1 0 0 0 0 0 150 0 0 0 20 0 4 0 100",
            "102 (UnityGfxDeviceW) S 1 1 0 0 -1 0 0 0 0 0 50 0 0 0 20 0 4 0 100",
            "===CPUFREQ===",
            "/sys/devices/system/cpu/cpufreq/policy7 2400000 3000000",
        ])
        responses = [frame1, frame2]
        adb = _FakeADB(lambda _cmd: responses.pop(0))
        col = CPUCollector(adb, 100)

        s1 = col.collect()
        self.assertEqual(s1["cpu_top_thread_pct"], -1.0)
        self.assertEqual(s1["cpu_big_freq_pct"], 80.0)

        s2 = col.collect()
        self.assertEqual(len(adb.calls), 2)
        self.assertEqual(s2["cpu_app"], 12.5)
        self.assertEqual(s2["cpu_top_thread_pct"], 100.0)
        self.assertEqual(s2["cpu_top_thread_name"], "UnityMain")
        self.assertEqual(s2["cpu_main_pct"], 100.0)
        self.assertEqual(s2["cpu_render_pct"], 30.0)
        self.assertEqual(s2["cpu_render_name"], "UnityGfxDeviceW")


class TestFPSCollector(unittest.TestCase):
    def test_parse_latency_and_ready_margin(self):
        refresh_ns = 16_666_667
        rows = [str(refresh_ns)]
        base = 1_000_000_000
        for i in range(60):
            desired = base + i * refresh_ns
            actual = desired
            ready = actual - 3_500_000  # 3.5 ms ready margin
            rows.append(f"{desired}\t{actual}\t{ready}")
        dump = "\n".join(rows)

        parsed_old = parse_latency(dump)
        self.assertIsNotNone(parsed_old)
        self.assertEqual(len(parsed_old[1]), 60)

        parsed_rec = parse_latency_records(dump)
        self.assertIsNotNone(parsed_rec)
        self.assertEqual(len(parsed_rec[1]), 60)

        def handler(cmd: str) -> str:
            if "--list" in cmd:
                return "SurfaceView[com.demo.game/Activity](BLAST)#0\n"
            return dump

        col = FPSCollector(_FakeADB(handler), "com.demo.game")
        res = col.collect()
        self.assertAlmostEqual(res["fps"], 60.0, delta=0.5)
        self.assertAlmostEqual(res["refresh_hz"], 60.0, delta=0.2)
        self.assertAlmostEqual(res["gpu_ready_margin_ms"], 3.5, delta=0.1)

    def test_adaptive_jank_90hz_30fps_steady(self):
        # 90 Hz refresh (~11.11ms); steady 30 fps (~33.33ms/frame) -> 0 janks
        refresh_ns = 11_111_111
        frame_ns = 33_333_333
        steady_win = [1_000_000_000 + i * frame_ns for i in range(31)]
        steady = fps_from_window(steady_win, refresh_ns)
        self.assertAlmostEqual(steady["fps"], 30.0, delta=0.2)
        self.assertEqual(steady["jank_count"], 0)

        # Insert one 66.7ms hitch among 33.3ms frames -> 1 jank
        hitch_win = list(steady_win[:15])
        for j in range(15, 31):
            offset = frame_ns if j == 15 else 0
            hitch_win.append(steady_win[j] + offset)
        hitched = fps_from_window(hitch_win, refresh_ns)
        self.assertEqual(hitched["jank_count"], 1)

    def test_adaptive_jank_90hz_45fps_phase_slip_vs_real_hitch(self):
        # 90 Hz (~11.11ms); targetFrameRate=45 (~22.22ms = 2 vsyncs) with
        # paired 3-vsync + 1-vsync phase slip (33.48ms + 11.15ms) -> 0 janks
        refresh_ns = 11_111_111
        dts = [22_222_222] * 30
        dts[8] = 33_480_000
        dts[9] = 11_150_000
        dts[18] = 33_480_000
        dts[19] = 11_150_000
        win = [1_000_000_000]
        for dt in dts:
            win.append(win[-1] + dt)
        res = fps_from_window(win, refresh_ns)
        self.assertAlmostEqual(res["fps"], 45.0, delta=0.5)
        self.assertEqual(res["jank_count"], 0)

        # Adding a true 4-vsync hitch (44.64ms) should be counted as 1 jank
        dts_hitch = list(dts)
        dts_hitch[24] = 44_640_000
        win_hitch = [1_000_000_000]
        for dt in dts_hitch:
            win_hitch.append(win_hitch[-1] + dt)
        res_hitch = fps_from_window(win_hitch, refresh_ns)
        self.assertEqual(res_hitch["jank_count"], 1)


class TestBottleneckAnalyzer(unittest.TestCase):
    def test_verdict_categories(self):
        # IDLE
        a = BottleneckAnalyzer(window_size=1)
        self.assertEqual(a.update({"fps": 0.5})["bottleneck_code"], "IDLE")

        # CPU_MAIN
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({"fps": 42.0, "cpu_main_pct": 91.0, "cpu_render_pct": 30.0, "gpu_usage": 45.0})
        self.assertEqual(r["bottleneck_code"], "CPU_MAIN")

        # CPU_RENDER
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({"fps": 40.0, "cpu_main_pct": 40.0, "cpu_render_pct": 88.0, "gpu_usage": 50.0})
        self.assertEqual(r["bottleneck_code"], "CPU_RENDER")

        # CPU_THREAD
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 38.0,
            "cpu_main_pct": 30.0,
            "cpu_render_pct": 25.0,
            "cpu_top_thread_pct": 92.0,
            "cpu_top_thread_name": "WorkerThread",
            "gpu_usage": 40.0,
        })
        self.assertEqual(r["bottleneck_code"], "CPU_THREAD")

        # GPU
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 35.0,
            "cpu_main_pct": 45.0,
            "cpu_render_pct": 30.0,
            "gpu_usage": 95.0,
            "gpu_freq_pct": 100.0,
        })
        self.assertEqual(r["bottleneck_code"], "GPU")

        # Low-clock GPU (85% at 30% freq) should NOT trigger GPU bottleneck
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 60.0,
            "refresh_hz": 60.0,
            "cpu_main_pct": 35.0,
            "gpu_usage": 85.0,
            "gpu_freq_pct": 30.0,
        })
        self.assertEqual(r["bottleneck_code"], "OK")

        # GPU_LIKELY when gpu_usage is -1 (SELinux)
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 41.0,
            "refresh_hz": 60.0,
            "jank_count": 3,
            "cpu_main_pct": 42.0,
            "cpu_render_pct": 35.0,
            "gpu_usage": -1.0,
            "gpu_freq_pct": 96.0,
        })
        self.assertEqual(r["bottleneck_code"], "GPU_LIKELY")

        # Hardware pipeline 79% @ 100% freq while uncapped low FPS + hot -> GPU + thermal_throttled
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 6.9,
            "refresh_hz": 60.0,
            "jank_count": 11,
            "cpu_main_pct": 25.0,
            "cpu_render_pct": 21.1,
            "cpu_big_freq_pct": 66.7,
            "gpu_usage": 79.0,
            "gpu_freq_mhz": 180.0,
            "gpu_freq_pct": 100.0,
            "battery_temp": 41.2,
        })
        self.assertEqual(r["bottleneck_code"], "GPU")
        self.assertTrue(r["thermal_throttled"])
        self.assertIn("温控降频", r["bottleneck_reason"])

        # 1) 90Hz capped at 45fps with mid-clock power-save DVFS (77%@416MHz=71%) -> OK
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 44.2,
            "refresh_hz": 90.0,
            "jank_count": 0,
            "cpu_main_pct": 36.0,
            "cpu_render_pct": 16.5,
            "gpu_usage": 77.0,
            "gpu_freq_mhz": 416.0,
            "gpu_freq_pct": 71.1,
            "battery_temp": 29.0,
        })
        self.assertEqual(r["bottleneck_code"], "OK")

        # 2) 90Hz slight dip (42.5fps) while DVFS still stays in mid-clock power-save and cool -> OK
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 42.5,
            "refresh_hz": 90.0,
            "jank_count": 1,
            "cpu_main_pct": 36.0,
            "cpu_render_pct": 16.5,
            "gpu_usage": 77.0,
            "gpu_freq_mhz": 416.0,
            "gpu_freq_pct": 71.1,
            "battery_temp": 29.0,
        })
        self.assertEqual(r["bottleneck_code"], "OK")

        # 3a) Uncapped high-clock GPU bottleneck (38fps, GPU 78% @ 545MHz = 93.2%) -> GPU
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 38.0,
            "refresh_hz": 90.0,
            "jank_count": 2,
            "cpu_main_pct": 38.0,
            "cpu_render_pct": 18.0,
            "gpu_usage": 78.0,
            "gpu_freq_mhz": 545.0,
            "gpu_freq_pct": 93.2,
        })
        self.assertEqual(r["bottleneck_code"], "GPU")
        self.assertIn("545MHz", r["bottleneck_reason"])

        # 3b) Unknown max-clock chip dropping frames at 77% GPU -> GPU
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 36.0,
            "refresh_hz": 60.0,
            "jank_count": 2,
            "cpu_main_pct": 38.0,
            "cpu_render_pct": 18.0,
            "gpu_usage": 77.0,
            "gpu_freq_mhz": 420.0,
            "gpu_freq_pct": -1.0,
        })
        self.assertEqual(r["bottleneck_code"], "GPU")
        self.assertIn("420MHz", r["bottleneck_reason"])

        # 4) Thermal-throttled mid-clock saturation (86% @ 345MHz = 59%, 42.5C) -> GPU + thermal_throttled
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 32.0,
            "refresh_hz": 90.0,
            "jank_count": 3,
            "cpu_main_pct": 35.0,
            "cpu_render_pct": 16.0,
            "gpu_usage": 86.0,
            "gpu_freq_mhz": 345.0,
            "gpu_freq_pct": 59.0,
            "battery_temp": 42.5,
        })
        self.assertEqual(r["bottleneck_code"], "GPU")
        self.assertTrue(r["thermal_throttled"])
        self.assertIn("温控降频", r["bottleneck_reason"])

        # Contrast: cleanly locked 60fps with 75% GPU should stay OK
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 59.8,
            "refresh_hz": 60.0,
            "jank_count": 0,
            "cpu_main_pct": 35.0,
            "gpu_usage": 75.0,
            "gpu_freq_pct": -1.0,
        })
        self.assertEqual(r["bottleneck_code"], "OK")

        # BOTH
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({"fps": 22.0, "cpu_main_pct": 93.0, "gpu_usage": 94.0, "gpu_freq_pct": 100.0})
        self.assertEqual(r["bottleneck_code"], "BOTH")

        # OK (cleanly capped at 60fps, no gpu_usage) + thermal throttle test
        a = BottleneckAnalyzer(window_size=1)
        r = a.update({
            "fps": 59.5,
            "refresh_hz": 60.0,
            "jank_count": 0,
            "cpu_main_pct": 45.0,
            "gpu_usage": -1.0,
            "battery_temp": 43.2,
            "cpu_big_freq_pct": 60.0,
        })
        self.assertEqual(r["bottleneck_code"], "OK")
        self.assertTrue(r["thermal_throttled"])
        self.assertIn("温控降频", r["bottleneck_reason"])

    def test_three_sample_smoothing(self):
        a = BottleneckAnalyzer(window_size=3)
        a.update({"fps": 60.0, "cpu_main_pct": 30.0, "gpu_usage": 40.0})
        a.update({"fps": 60.0, "cpu_main_pct": 30.0, "gpu_usage": 40.0})
        # Single transient spike should be smoothed below threshold: avg = (30+30+95)/3 = 51.7
        r = a.update({"fps": 60.0, "cpu_main_pct": 95.0, "gpu_usage": 40.0})
        self.assertEqual(r["bottleneck_code"], "OK")


class TestStorageAndUI(unittest.TestCase):
    def test_sqlite_migration_and_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "data.db"
            # Pre-create legacy 16-column metrics table
            conn = sqlite3.connect(str(db_path))
            conn.executescript("""
                CREATE TABLE sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device TEXT, package TEXT, start_time REAL, end_time REAL
                );
                CREATE TABLE metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER REFERENCES sessions(id),
                    ts REAL, fps REAL, jank_count INTEGER, avg_frame_ms REAL,
                    cpu_app REAL, cpu_system REAL,
                    mem_pss_kb INTEGER, mem_java_kb INTEGER, mem_native_kb INTEGER, mem_graphics_kb INTEGER,
                    gpu_usage REAL, battery_level INTEGER, battery_temp REAL, battery_current_ma REAL
                );
            """)
            conn.commit()
            conn.close()

            with patch.object(db_mod, "_DB_PATH", db_path):
                rec = db_mod.RecordingSession("Pixel 4 XL", "com.demo.game")
                rec.record({
                    "ts": 1.0,
                    "fps": 59.8,
                    "cpu_app": 14.5,
                    "cpu_system": 40.2,
                    "cpu_top_thread_pct": 87.3,
                    "cpu_top_thread_name": "UnityMain",
                    "cpu_main_pct": 87.3,
                    "cpu_render_pct": 32.1,
                    "cpu_big_freq_pct": 95.0,
                    "gpu_usage": 52.0,
                    "gpu_freq_mhz": 585.0,
                    "gpu_freq_pct": 100.0,
                    "bottleneck_code": "CPU_MAIN",
                })
                rec.close()

                verify = sqlite3.connect(str(db_path))
                cols = {r[1] for r in verify.execute("PRAGMA table_info(metrics)").fetchall()}
                for expected_col in (
                    "cpu_top_thread_pct",
                    "cpu_top_thread_name",
                    "cpu_main_pct",
                    "cpu_render_pct",
                    "cpu_big_freq_pct",
                    "gpu_freq_mhz",
                    "gpu_freq_pct",
                    "bottleneck",
                ):
                    self.assertIn(expected_col, cols)
                row = verify.execute(
                    "SELECT cpu_top_thread_name, gpu_freq_mhz, bottleneck FROM metrics"
                ).fetchone()
                verify.close()
                self.assertEqual(row, ("UnityMain", 585.0, "CPU_MAIN"))

    def test_qt_offscreen_ui_smoke(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        with patch("ui.main_window.list_android_devices", return_value=[]):
            win = MainWindow()
            samples = [
                {
                    "fps": 38.0,
                    "refresh_hz": 60.0,
                    "jank_count": 2,
                    "cpu_app": 13.5,
                    "cpu_system": 35.0,
                    "cpu_top_thread_pct": 91.2,
                    "cpu_top_thread_name": "UnityMain",
                    "mem_pss_kb": 420 * 1024,
                    "mem_graphics_kb": 120 * 1024,
                    "gpu_usage": 48.0,
                    "gpu_freq_mhz": 415.0,
                    "gpu_freq_pct": 70.0,
                    "gpu_source": "kgsl/gpubusy",
                    "battery_level": 88,
                    "battery_temp": 37.5,
                    "bottleneck_code": "CPU_MAIN",
                    "bottleneck_label": "CPU 主线程瓶颈",
                    "bottleneck_color": "#f0883e",
                    "bottleneck_reason": "UnityMain 单核 91%",
                },
                {
                    "fps": 29.0,
                    "refresh_hz": 90.0,
                    "jank_count": 4,
                    "cpu_app": 9.0,
                    "cpu_system": 28.0,
                    "cpu_top_thread_pct": 42.0,
                    "cpu_top_thread_name": "UnityMain",
                    "mem_pss_kb": 500 * 1024,
                    "gpu_usage": 96.0,
                    "gpu_freq_mhz": 585.0,
                    "gpu_freq_pct": 100.0,
                    "gpu_source": "kgsl/gpubusy",
                    "battery_level": 87,
                    "battery_temp": 40.0,
                    "bottleneck_code": "GPU",
                    "bottleneck_label": "GPU 瓶颈",
                    "bottleneck_color": "#bc8cff",
                    "bottleneck_reason": "GPU 96% 满载",
                },
                {
                    "fps": 41.0,
                    "refresh_hz": 60.0,
                    "jank_count": 3,
                    "cpu_app": 10.0,
                    "cpu_system": 25.0,
                    "cpu_top_thread_pct": 40.0,
                    "cpu_top_thread_name": "UnityMain",
                    "mem_pss_kb": 300 * 1024,
                    "gpu_usage": -1.0,
                    "gpu_freq_mhz": 585.0,
                    "gpu_freq_pct": 100.0,
                    "gpu_source": "freq-only",
                    "battery_level": 86,
                    "battery_temp": 40.5,
                    "bottleneck_code": "GPU_LIKELY",
                    "bottleneck_label": "疑似 GPU 瓶颈",
                    "bottleneck_color": "#d2a8ff",
                    "bottleneck_reason": "GPU% 无权限，GPU频 585MHz(100%)",
                },
            ]
            for snap in samples:
                win._on_data(snap)
            app.processEvents()
            self.assertIn("疑似 GPU 瓶颈", win._stats._bn_badge.text())
            win._stats.reset()
            win._charts.reset()
            self.assertEqual(win._stats._bn_badge.text(), "● 等待采样")
            win.close()


if __name__ == "__main__":
    unittest.main()
