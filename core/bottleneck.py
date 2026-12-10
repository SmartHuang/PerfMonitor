from collections import deque


class BottleneckAnalyzer:
    """
    Smooths recent 1 Hz snapshots and classifies the primary runtime bottleneck
    into an actionable PerfDog-style verdict:
      IDLE / BOTH / CPU_MAIN / CPU_RENDER / CPU_THREAD / GPU / GPU_LIKELY / OK
    """

    def __init__(self, window_size: int = 3):
        self._buf: deque[dict] = deque(maxlen=max(1, window_size))

    def _avg_valid(self, key: str, min_val: float = 0.0) -> float:
        vals = [
            float(s[key])
            for s in self._buf
            if key in s and s[key] is not None and float(s[key]) >= min_val
        ]
        return sum(vals) / len(vals) if vals else -1.0

    def _latest_name(self, key: str) -> str:
        for s in reversed(self._buf):
            val = s.get(key, "")
            if val:
                return str(val)
        return ""

    def update(self, snap: dict) -> dict:
        self._buf.append(snap)

        avg_fps = self._avg_valid("fps", 0.0)
        avg_main = self._avg_valid("cpu_main_pct", 0.0)
        avg_render = self._avg_valid("cpu_render_pct", 0.0)
        avg_top = self._avg_valid("cpu_top_thread_pct", 0.0)
        avg_cpu_app = self._avg_valid("cpu_app", 0.0)
        avg_gpu = self._avg_valid("gpu_usage", 0.0)
        avg_gpu_freq_pct = self._avg_valid("gpu_freq_pct", 0.0)
        avg_gpu_mhz = self._avg_valid("gpu_freq_mhz", 0.0)
        avg_cpu_freq_pct = self._avg_valid("cpu_big_freq_pct", 0.0)
        avg_temp = self._avg_valid("battery_temp", 0.0)
        refresh_hz = self._avg_valid("refresh_hz", 1.0)
        if refresh_hz <= 0:
            refresh_hz = 60.0
        avg_margin = self._avg_valid("gpu_ready_margin_ms", 0.0)

        max_jank = max(int(s.get("jank_count", 0) or 0) for s in self._buf)
        main_name = self._latest_name("cpu_main_name") or "Main"
        render_name = self._latest_name("cpu_render_name") or "Render"
        top_name = self._latest_name("cpu_top_thread_name") or "TopThread"

        thermal_throttled = avg_temp >= 41.0 and (
            (0.0 < avg_cpu_freq_pct < 72.0) or (0.0 < avg_gpu_freq_pct < 68.0)
        )

        def _gpu_desc() -> str:
            if avg_gpu >= 0:
                if avg_gpu_mhz > 0 and avg_gpu_freq_pct > 0:
                    return f"GPU {avg_gpu:.0f}%@{avg_gpu_mhz:.0f}MHz({avg_gpu_freq_pct:.0f}%)"
                if avg_gpu_mhz > 0:
                    return f"GPU {avg_gpu:.0f}%@{avg_gpu_mhz:.0f}MHz"
                return f"GPU {avg_gpu:.0f}%"
            if avg_gpu_mhz > 0 and avg_gpu_freq_pct > 0:
                return f"GPU频 {avg_gpu_mhz:.0f}MHz({avg_gpu_freq_pct:.0f}%)"
            if avg_gpu_mhz > 0:
                return f"GPU频 {avg_gpu_mhz:.0f}MHz"
            if avg_margin >= 0:
                return f"Ready余量 {avg_margin:.1f}ms"
            return "GPU 无节点"

        if avg_fps < 2.0:
            return {
                "bottleneck_code": "IDLE",
                "bottleneck_label": "画面静止",
                "bottleneck_color": "#8b949e",
                "bottleneck_reason": f"FPS {max(0.0, avg_fps):.1f}，应用静止或等待同步",
                "thermal_throttled": thermal_throttled,
            }

        caps = {30.0, 45.0, 60.0, 90.0, 120.0, refresh_hz}
        if refresh_hz >= 80.0:
            caps.add(round(refresh_hz / 2.0, 1))
        cleanly_capped = any(abs(avg_fps - c) <= 1.5 for c in caps) and max_jank <= 1

        cpu_main_high = avg_main >= 80.0
        cpu_render_high = avg_render >= 80.0
        cpu_top_high = avg_top >= 82.0
        cpu_bound = cpu_main_high or cpu_render_high or cpu_top_high or (avg_cpu_app >= 75.0)

        cpu_core_cands = [v for v in (avg_main, avg_render, avg_top) if v >= 0]
        best_cpu_core = max(cpu_core_cands) if cpu_core_cands else avg_cpu_app
        eff_gpu = (
            (avg_gpu * avg_gpu_freq_pct / 100.0)
            if (avg_gpu >= 0 and avg_gpu_freq_pct > 0)
            else -1.0
        )
        gpu_clock_loaded = (
            avg_gpu_freq_pct < 0
            or avg_gpu_freq_pct >= 80.0
            or eff_gpu >= 68.0
            or (thermal_throttled and avg_gpu_freq_pct >= 45.0)
        )
        gpu_dominant = (
            (not cleanly_capped)
            and (avg_gpu >= 70.0)
            and gpu_clock_loaded
            and (best_cpu_core < 60.0)
            and ((avg_gpu - best_cpu_core) >= 15.0)
        )
        gpu_direct_high = (
            (avg_gpu >= 82.0 and gpu_clock_loaded and not cleanly_capped)
            or (avg_gpu >= 75.0 and avg_gpu_freq_pct >= 90.0 and not cleanly_capped)
            or gpu_dominant
            or (
                avg_gpu >= 92.0
                and (avg_gpu_freq_pct < 0 or avg_gpu_freq_pct >= 70.0 or thermal_throttled)
            )
        )

        code = "OK"
        label = "稳定 / 无明显瓶颈"
        color = "#58d68d"
        reason = ""

        if cpu_bound and gpu_direct_high:
            code = "BOTH"
            label = "CPU+GPU 双瓶颈"
            color = "#f85149"
            peak_cpu = max(avg_main, avg_render, avg_top, avg_cpu_app)
            reason = f"CPU 单核 {peak_cpu:.0f}% 与 {_gpu_desc()} 同时打满"
        elif cpu_main_high and (avg_main >= avg_render - 5.0):
            code = "CPU_MAIN"
            label = "CPU 主线程瓶颈"
            color = "#f0883e"
            reason = f"{main_name} 单核 {avg_main:.0f}%（{_gpu_desc()}）"
        elif cpu_render_high:
            code = "CPU_RENDER"
            label = "CPU 渲染线程瓶颈"
            color = "#f0883e"
            reason = f"{render_name} 单核 {avg_render:.0f}%，DrawCall/渲染提交偏重（{_gpu_desc()}）"
        elif cpu_bound:
            code = "CPU_THREAD"
            label = "CPU 瓶颈"
            color = "#f0883e"
            if avg_top >= 82.0:
                reason = f"热点线程 {top_name} 单核 {avg_top:.0f}%（{_gpu_desc()}）"
            else:
                reason = f"整机占比 CPU App {avg_cpu_app:.0f}% 偏高（{_gpu_desc()}）"
        elif gpu_direct_high:
            code = "GPU"
            label = "GPU 瓶颈"
            color = "#bc8cff"
            cpu_ref = max(avg_main, avg_render, avg_top)
            cpu_txt = f"CPU峰值 {cpu_ref:.0f}%" if cpu_ref >= 0 else f"CPU App {avg_cpu_app:.0f}%"
            if avg_gpu >= 82.0:
                reason = f"{_gpu_desc()} 满载，{cpu_txt}"
            else:
                reason = f"{_gpu_desc()} 主导（FPS {avg_fps:.1f}，{cpu_txt}）"
        else:
            if avg_gpu < 0:
                cpu_cands = [v for v in (avg_main, avg_render, avg_top, avg_cpu_app) if v >= 0]
                best_cpu = max(cpu_cands) if cpu_cands else 0.0

                if best_cpu < 68.0 and (
                    avg_gpu_freq_pct >= 85.0
                    or (not cleanly_capped and avg_fps < min(refresh_hz, 60.0) - 3.0)
                    or max_jank >= 2
                ):
                    code = "GPU_LIKELY"
                    label = "疑似 GPU 瓶颈"
                    color = "#d2a8ff"
                    hints = [f"CPU单核仅 {best_cpu:.0f}%"]
                    if avg_gpu_freq_pct >= 85.0:
                        hints.append(_gpu_desc())
                    if not cleanly_capped and avg_fps < min(refresh_hz, 60.0) - 3.0:
                        hints.append(f"掉帧至 {avg_fps:.1f}fps")
                    if max_jank >= 2:
                        hints.append(f"Jank {max_jank}")
                    if avg_margin >= 0:
                        hints.append(f"Ready余量 {avg_margin:.1f}ms")
                    reason = "GPU% 无权限，" + "，".join(hints)

            if code == "OK":
                cpu_ref = max(avg_main, avg_render, avg_top)
                cpu_txt = f"CPU单核 {cpu_ref:.0f}%" if cpu_ref >= 0 else f"CPU App {avg_cpu_app:.0f}%"
                reason = f"FPS {avg_fps:.1f}/{refresh_hz:.0f}Hz，{cpu_txt}，{_gpu_desc()}"

        if thermal_throttled:
            reason += " [温控降频]"

        return {
            "bottleneck_code": code,
            "bottleneck_label": label,
            "bottleneck_color": color,
            "bottleneck_reason": reason,
            "thermal_throttled": thermal_throttled,
        }
