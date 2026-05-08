import re
from typing import Optional


class FPSCollector:
    """
    Primary: dumpsys gfxinfo <pkg> framestats  (Android 6+, no root needed)
      → parses per-frame IntendedVsync timestamps to compute FPS and jank.
    Fallback: total frame count delta via plain dumpsys gfxinfo.
    """

    def __init__(self, adb, package: str):
        self.adb = adb
        self.package = package
        self._use_framestats = True
        self._prev_total: Optional[int] = None

    def collect(self) -> dict:
        if self._use_framestats:
            result = self._framestats()
            if result is not None:
                return result
            self._use_framestats = False
        return self._simple()

    # ------------------------------------------------------------------ #

    def _framestats(self) -> Optional[dict]:
        raw = self.adb.shell(
            f"dumpsys gfxinfo {self.package} framestats", timeout=6
        )
        if "---PROFILEDATA---" not in raw:
            return None

        vsyncs: list[int] = []
        frame_durations: list[float] = []
        in_data = False

        for line in raw.splitlines():
            if "---PROFILEDATA---" in line:
                in_data = not in_data
                continue
            if not in_data or line.startswith("Flags"):
                continue
            parts = line.split(",")
            if len(parts) < 14:
                continue
            try:
                if int(parts[0]) != 0:      # skip dropped / incomplete frames
                    continue
                intended = int(parts[1])    # IntendedVsync  (ns)
                completed = int(parts[13])  # FrameCompleted (ns)
                vsyncs.append(intended)
                frame_durations.append((completed - intended) / 1e6)  # → ms
            except (ValueError, IndexError):
                continue

        if len(vsyncs) < 2:
            return {"fps": 0.0, "jank_count": 0, "avg_frame_ms": 0.0}

        vsyncs.sort()
        duration_ns = vsyncs[-1] - vsyncs[0]
        if duration_ns <= 0:
            return {"fps": 0.0, "jank_count": 0, "avg_frame_ms": 0.0}

        fps = (len(vsyncs) - 1) / (duration_ns / 1e9)

        vsync_period_ns = 16_666_667   # 60 Hz baseline
        jank_count = sum(
            1 for i in range(1, len(vsyncs))
            if (vsyncs[i] - vsyncs[i - 1]) > vsync_period_ns * 2.0
        )
        avg_ms = sum(frame_durations) / len(frame_durations) if frame_durations else 0.0

        return {
            "fps":         round(min(fps, 999.0), 1),
            "jank_count":  jank_count,
            "avg_frame_ms": round(avg_ms, 2),
        }

    def _simple(self) -> dict:
        raw = self.adb.shell(f"dumpsys gfxinfo {self.package}", timeout=4)
        m = re.search(r"Total frames rendered:\s+(\d+)", raw)
        if not m:
            return {"fps": 0.0, "jank_count": 0, "avg_frame_ms": 0.0}

        total = int(m.group(1))
        fps = 0.0
        if self._prev_total is not None:
            fps = float(max(0, total - self._prev_total))
        self._prev_total = total

        m2 = re.search(r"Janky frames:\s+(\d+)", raw)
        jank = int(m2.group(1)) if m2 else 0

        return {"fps": fps, "jank_count": jank, "avg_frame_ms": 0.0}
