from statistics import median
import re
from typing import Optional

# SurfaceFlinger reports INT64_MAX for frames that have not been presented yet.
_PENDING_TS = 9223372036854775807
_DEFAULT_REFRESH_NS = 16_666_667   # 60 Hz baseline


class FPSCollector:
    """
    Primary:  dumpsys SurfaceFlinger --latency "<layer>"   (Android 5+, no root)
      → per-frame present timestamps of the app's own surface. This is the only
        path that sees SurfaceView / EGL frames (Unity, UE, video players…);
        HWUI-based gfxinfo never counts those, so it used to report FPS = 0
        for every game.
    Fallback: dumpsys gfxinfo <pkg> framestats  (HWUI / View apps)
    Last resort: total frame count delta via plain dumpsys gfxinfo.
    """

    # Re-run layer discovery after this many consecutive empty latency dumps
    # (layer destroyed on scene switch / activity recreate).
    _LAYER_MISS_LIMIT = 3

    def __init__(self, adb, package: str):
        self.adb = adb
        self.package = package

        # SurfaceFlinger path state
        self._layer: Optional[str] = None
        self._layer_miss = 0
        self._last_present_ns: Optional[int] = None
        self._refresh_ns = _DEFAULT_REFRESH_NS

        # gfxinfo path state
        self._use_framestats = True
        self._prev_total: Optional[int] = None

    # ------------------------------------------------------------------ #
    # public
    # ------------------------------------------------------------------ #

    def collect(self) -> dict:
        result = self._surfaceflinger()
        if result is not None:
            return result

        if self._use_framestats:
            result = self._framestats()
            if result is not None:
                result.setdefault("refresh_hz", round(1e9 / self._refresh_ns, 1))
                result.setdefault("gpu_ready_margin_ms", -1.0)
                return result
            self._use_framestats = False
        result = self._simple()
        result.setdefault("refresh_hz", round(1e9 / self._refresh_ns, 1))
        result.setdefault("gpu_ready_margin_ms", -1.0)
        return result

    @property
    def source(self) -> str:
        """Which backend produced the last sample (for status / debugging)."""
        if self._layer:
            return "surfaceflinger"
        return "gfxinfo-framestats" if self._use_framestats else "gfxinfo-total"

    # ------------------------------------------------------------------ #
    # SurfaceFlinger --latency
    # ------------------------------------------------------------------ #

    def _find_layer(self) -> Optional[str]:
        out = self.adb.shell("dumpsys SurfaceFlinger --list", timeout=6)
        if not out:
            return None
        return pick_layer(out.splitlines(), self.package)

    def _surfaceflinger(self) -> Optional[dict]:
        if self._layer is None:
            self._layer = self._find_layer()
            self._last_present_ns = None
            if self._layer is None:
                return None

        raw = self.adb.shell(
            f'dumpsys SurfaceFlinger --latency "{self._layer}"', timeout=6
        )
        parsed = parse_latency_records(raw)
        if parsed is None or not parsed[1]:
            # Not a latency dump, or a dump with no presented frames: either
            # the layer was destroyed (scene switch / activity recreate) or it
            # has not drawn yet. After a few misses, re-discover the layer; if
            # it is really gone the caller falls through to gfxinfo.
            self._layer_miss += 1
            if self._layer_miss >= self._LAYER_MISS_LIMIT:
                self._layer = None
                self._layer_miss = 0
            if parsed is None:
                return None
            return {
                "fps": 0.0,
                "jank_count": 0,
                "avg_frame_ms": 0.0,
                "refresh_hz": round(1e9 / self._refresh_ns, 1),
                "gpu_ready_margin_ms": -1.0,
            }
        self._layer_miss = 0

        refresh_ns, records = parsed
        if refresh_ns > 0:
            self._refresh_ns = refresh_ns

        present = [actual for _desired, actual, _ready in records]
        if self._last_present_ns is None:
            # First sample: use whatever history the ring buffer holds.
            window = present
            new_records = records
        else:
            window = [self._last_present_ns] + [
                t for t in present if t > self._last_present_ns
            ]
            new_records = [r for r in records if r[1] > self._last_present_ns]

        self._last_present_ns = present[-1]
        metrics = fps_from_window(window, self._refresh_ns)
        metrics["refresh_hz"] = round(1e9 / self._refresh_ns, 1)

        margins = [
            (actual - ready) / 1e6
            for _desired, actual, ready in new_records
            if ready > 0 and ready != _PENDING_TS and 0 <= (actual - ready) < 200_000_000
        ]
        metrics["gpu_ready_margin_ms"] = round(median(margins), 2) if margins else -1.0
        return metrics

    # ------------------------------------------------------------------ #
    # gfxinfo framestats (HWUI apps)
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
            # PROFILEDATA present but empty: typical for SurfaceView apps,
            # let the caller fall through to the next backend.
            return None

        vsyncs.sort()
        duration_ns = vsyncs[-1] - vsyncs[0]
        if duration_ns <= 0:
            return None

        fps = (len(vsyncs) - 1) / (duration_ns / 1e9)

        jank_count = sum(
            1 for i in range(1, len(vsyncs))
            if (vsyncs[i] - vsyncs[i - 1]) > self._refresh_ns * 2.0
        )
        avg_ms = sum(frame_durations) / len(frame_durations) if frame_durations else 0.0

        return {
            "fps":         round(min(fps, 999.0), 1),
            "jank_count":  jank_count,
            "avg_frame_ms": round(avg_ms, 2),
        }

    # ------------------------------------------------------------------ #
    # gfxinfo total frame delta (last resort)
    # ------------------------------------------------------------------ #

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


# ---------------------------------------------------------------------- #
# pure helpers (module-level so they can be unit-tested without a device)
# ---------------------------------------------------------------------- #

def pick_layer(lines: list[str], package: str) -> Optional[str]:
    """
    Choose the layer whose frames represent the app's visible output.

    Layer naming across Android versions:
      5–11 : "SurfaceView - <pkg>/<Activity>#0"      (game / video surface)
             "<pkg>/<Activity>#0"                    (Activity window, HWUI)
      12+  : "SurfaceView[<pkg>/<Activity>](BLAST)#0" (buffer layer)
             "SurfaceView[<pkg>/<Activity>]#0"        (container, no buffers)
             "<pkg>/<Activity>#0"
    Dim / background helper layers ("Background for - SurfaceView …") never
    carry frames and are excluded.
    """
    cands = []
    for line in lines:
        name = line.strip()
        if not name or package not in name:
            continue
        if name.startswith("Background for"):
            continue
        cands.append(name)
    if not cands:
        return None

    def rank(name: str) -> tuple:
        is_sv = "SurfaceView" in name
        is_blast = "(BLAST)" in name
        # Prefer: SurfaceView with BLAST > SurfaceView > plain activity layer;
        # among equals, the lowest "#n" instance (oldest, usually the real one).
        m = re.search(r"#(\d+)$", name)
        idx = int(m.group(1)) if m else 0
        return (not is_sv, not is_blast, idx)

    cands.sort(key=rank)
    return cands[0]


def parse_latency_records(
    raw: str,
) -> Optional[tuple[int, list[tuple[int, int, int]]]]:
    """
    Parse `dumpsys SurfaceFlinger --latency <layer>` output.

      <refresh period ns>
      <desiredPresent> <actualPresent> <frameReady>   × up to 128 frames

    Returns (refresh_ns, sorted unique (desired_ns, actual_ns, ready_ns) records)
    keyed by actual_ns, or None when output is not a latency dump.
    """
    if not raw:
        return None
    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    if not lines:
        return None
    try:
        refresh_ns = int(lines[0])
    except ValueError:
        return None

    by_actual: dict[int, tuple[int, int, int]] = {}
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            desired = int(parts[0])
            actual = int(parts[1])
            ready = int(parts[2])
        except ValueError:
            continue
        if actual <= 0 or actual == _PENDING_TS:
            continue
        by_actual.setdefault(actual, (desired, actual, ready))

    records = [by_actual[t] for t in sorted(by_actual)]
    return refresh_ns, records


def parse_latency(raw: str) -> Optional[tuple[int, list[int]]]:
    """
    Parse `dumpsys SurfaceFlinger --latency <layer>` output.

      <refresh period ns>
      <desiredPresent> <actualPresent> <frameReady>   × up to 128 frames

    Returns (refresh_ns, sorted unique actualPresent timestamps) or None when
    the output is not a latency dump (layer gone / unsupported).
    """
    parsed = parse_latency_records(raw)
    if parsed is None:
        return None
    refresh_ns, records = parsed
    return refresh_ns, [actual for _desired, actual, _ready in records]


def fps_from_window(window: list[int], refresh_ns: int) -> dict:
    """
    `window` is a sorted list of present timestamps whose first entry is the
    anchor frame (last frame of the previous sample, or the oldest frame in
    the ring buffer on the first sample). Frames counted = len(window) - 1.
    """
    frames = len(window) - 1
    if frames <= 0:
        # No new frame since last sample → the app is static (or stalled).
        return {"fps": 0.0, "jank_count": 0, "avg_frame_ms": 0.0}

    duration_ns = window[-1] - window[0]
    if duration_ns <= 0:
        return {"fps": 0.0, "jank_count": 0, "avg_frame_ms": 0.0}

    fps = frames / (duration_ns / 1e9)
    dts = [window[i] - window[i - 1] for i in range(1, len(window))]
    med_dt = median(dts)
    # 2 ms tolerance keeps single-vsync phase jitter at fractional caps (e.g. 45 fps on 90 Hz) out of jank counts.
    jank_threshold = min(max(refresh_ns * 2.0, med_dt * 1.5) + 2_000_000.0, 83_333_333.0)
    jank_count = sum(1 for dt in dts if dt > jank_threshold)
    avg_ms = duration_ns / frames / 1e6

    return {
        "fps":          round(min(fps, 999.0), 1),
        "jank_count":   jank_count,
        "avg_frame_ms": round(avg_ms, 2),
    }
