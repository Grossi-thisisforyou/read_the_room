"""What the Pi is doing, for the backstage engine page (GET /machine).

Reads only small kernel files (/proc, /sys, the systemd cgroups), never runs a
program except `vcgencmd get_throttled` once every 30 s. Called only when the
page asks (every 3 s while it is open and visible), and an answer is reused for
1.5 s, so two open pages cost the same as one. Nothing is measured while nobody
looks.

Where the time goes is split into Baby's seven aspects:

  dream world      wall network, background painter, footage clips, drawing the wall
  ears             microphone capture, speech to text
  eyes             camera, face finder and face cover
  mouth            the sound process (voice + music), the speaking voice
  subconscious     the language model (Qwen) and the threads that wait on it
  personalization  the guest's face network
  interaction      the show's logic, the TV screen, the control page and phone link
  system           the operating system, the watchdog, the volume helper,
                   and anything that cannot be told apart

Percent is of the whole Pi: 100% = all four cores busy.
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
import threading
import time

ASPECTS = [
    ("dream", "Dream world"), ("ears", "Ears"), ("eyes", "Eyes"), ("mouth", "Mouth"),
    ("subconscious", "Subconscious"), ("personal", "Personalization"),
    ("interaction", "Interaction"), ("system", "System"),
]

# systemd services: unit, label on the page, aspect (None = split further below)
SERVICES = [
    ("infinite-jest.service", "show engine", None),
    ("ij-room.service", "room: mic + camera", None),
    ("ij-words.service", "words (Qwen)", "subconscious"),
    ("llama-server.service", "words (Qwen, old unit)", "subconscious"),
    ("ij-paint.service", "painter (SD-Turbo)", "dream"),
    ("ij-watchdog.service", "watchdog", "system"),
    ("ij-extras.service", "volume + temperature", "system"),
]

# threads inside the show engine, by their Python name
THREADS = {
    "ij-dream": ("dream", "wall dream (thread)"),
    "ij-dream-wall": ("dream", "wall net link"),
    "ij-dream-face": ("personal", "face net link"),
    "ij-material": ("dream", "collage material"),
    "ij-photos": ("dream", "collage material"),
    "ij-glitch": ("dream", "footage clips"),
    "ij-hear": ("ears", "speech to text"),
    "ij-hear-load": ("ears", "speech to text"),
    "ij-cover": ("eyes", "face cover"),
    "ij-words": ("subconscious", "waiting on Qwen"),
    "ij-speech": ("mouth", "voice"),
    "ij-audio-watchdog": ("mouth", "sound link"),
}
# child processes of the show engine (multiprocessing names)
CHILDREN = {
    "ij-dream-wall": ("dream", "wall network"),
    "ij-dream-face": ("personal", "guest face network"),
    "ij-audio": ("mouth", "sound: voice + music"),
}
# other programs in a service, by command name
COMMANDS = {
    "aplay": ("mouth", "sound out"), "espeak-ng": ("mouth", "voice"), "espeak": ("mouth", "voice"),
    "piper": ("mouth", "voice"), "ffmpeg": ("dream", "footage clips"), "ffprobe": ("dream", "footage clips"),
    "arecord": ("ears", "microphone"), "pw-cat": ("mouth", "music to the speaker"),
}

CG = "/sys/fs/cgroup/system.slice"
HZ = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
NCPU = os.cpu_count() or 4
PROFILE = re.compile(r"logic (\d+) ms, tv (\d+) ms, wall (\d+) ms")


def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _int(path: str) -> int | None:
    try:
        return int(_read(path).split()[0])
    except (ValueError, IndexError):
        return None


def _ticks(stat_path: str) -> tuple[int, int, str] | None:
    """(user+system ticks, parent pid, command) of a process or thread."""
    s = _read(stat_path)
    if not s:
        return None
    r = s.rfind(")")
    comm = s[s.find("(") + 1:r]
    f = s[r + 2:].split()
    try:
        return int(f[11]) + int(f[12]), int(f[1]), comm
    except (ValueError, IndexError):
        return None


def _rss_mb(pid: int) -> float:
    try:
        return int(_read(f"/proc/{pid}/statm").split()[1]) * PAGE / 1048576
    except (ValueError, IndexError):
        return 0.0


class Machine:
    def __init__(self) -> None:
        self.show = None                 # the Duet, set by the app: its profile splits the picture loop
        self.fps_tv = None               # callables set by the app: the TV's loop rate, and pictures shown on the wall
        self.shown_wall = None
        self._lock = threading.Lock()
        self._prev: dict | None = None
        self._cache: tuple[float, dict] | None = None
        self._throttle: tuple[float, str] = (0.0, "unknown")
        self.ever_throttled = False

    # ------------------------------------------------------------ raw counters
    def _counters(self) -> dict:
        c: dict = {"t": time.monotonic()}
        cores = []
        for line in _read("/proc/stat").splitlines():
            if line.startswith("cpu"):
                f = line.split()
                v = [int(x) for x in f[1:9]]
                idle = v[3] + v[4]
                cores.append((f[0], sum(v) - idle, sum(v)))
        c["cpu"] = cores
        units = {}
        for unit, _label, _a in SERVICES:
            base = f"{CG}/{unit}"
            if not os.path.isdir(base):
                continue
            usage = 0
            for line in _read(base + "/cpu.stat").splitlines():
                if line.startswith("usage_usec"):
                    usage = int(line.split()[1])
            pids = [int(p) for p in _read(base + "/cgroup.procs").split() if p.isdigit()]
            units[unit] = {"usec": usage, "mem": (_int(base + "/memory.current") or 0) / 1048576, "pids": pids}
        c["units"] = units
        procs = {}
        for u in units.values():
            for pid in u["pids"]:
                t = _ticks(f"/proc/{pid}/stat")
                if t:
                    procs[pid] = t
        c["procs"] = procs
        me = os.getpid()
        tasks = {}
        for d in glob.glob(f"/proc/{me}/task/*"):
            t = _ticks(d + "/stat")
            if t:
                tasks[int(d.rsplit("/", 1)[1])] = t[0]
        c["tasks"] = tasks
        dio = {}
        for line in _read("/proc/diskstats").splitlines():
            f = line.split()
            if len(f) > 9 and re.fullmatch(r"mmcblk\d|nvme\dn\d|sd[a-z]", f[2]):
                dio[f[2]] = (int(f[5]), int(f[9]))
        c["disk"] = dio
        net = {}
        for line in _read("/proc/net/dev").splitlines()[2:]:
            name, _, rest = line.partition(":")
            name = name.strip()
            if name != "lo":
                f = rest.split()
                net[name] = (int(f[0]), int(f[8]))
        c["net"] = net
        return c

    def _throttled(self) -> str:
        t, val = self._throttle
        if time.monotonic() - t < 30:
            return val
        try:
            out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2).stdout
            bits = int(out.strip().split("=")[1], 16)
            now = []
            if bits & 0x1:
                now.append("low voltage")
            if bits & 0x4:
                now.append("throttled")
            if bits & 0x2:
                now.append("speed capped")
            if bits & 0x8:
                now.append("soft heat limit")
            if bits & 0x50000:
                self.ever_throttled = True
            val = ", ".join(now) or "ok"
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            val = "unknown"
        self._throttle = (time.monotonic(), val)
        return val

    # ------------------------------------------------------------- the answer
    def sample(self) -> dict:
        with self._lock:
            now = time.monotonic()
            if self._cache and now - self._cache[0] < 1.5:
                return self._cache[1]
            cur = self._counters()
            out = self._build(self._prev, cur)
            self._prev = cur
            self._cache = (now, out)
            return out

    def _build(self, prev: dict | None, cur: dict) -> dict:
        out: dict = {"cores_n": NCPU}
        dt = (cur["t"] - prev["t"]) if prev else 0.0
        fresh = prev is not None and dt > 0.2

        # ---- processor
        cpu = {"pct": None, "cores": []}
        if fresh:
            p = {n: (b, t) for n, b, t in prev["cpu"]}
            for n, b, t in cur["cpu"]:
                if n in p and t > p[n][1]:
                    pct = round(100.0 * (b - p[n][0]) / (t - p[n][1]), 1)
                    if n == "cpu":
                        cpu["pct"] = pct
                    else:
                        cpu["cores"].append(pct)
        mhz = []
        for i in range(NCPU):
            v = _int(f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_cur_freq")
            if v:
                mhz.append(round(v / 1000))
        cpu["mhz"] = mhz
        cpu["max_mhz"] = round((_int("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq") or 0) / 1000) or None
        la = _read("/proc/loadavg").split()
        cpu["load"] = [float(x) for x in la[:3]] if len(la) >= 3 else []
        t = _int("/sys/class/thermal/thermal_zone0/temp")
        cpu["temp_c"] = round(t / 1000, 1) if t else None
        fan = None
        for f in glob.glob("/sys/devices/platform/cooling_fan/hwmon/*/fan1_input") + glob.glob("/sys/class/hwmon/*/fan1_input"):
            fan = _int(f)
            if fan is not None:
                break
        cpu["fan_rpm"] = fan
        cpu["throttle"] = self._throttled()
        cpu["throttled_since_boot"] = self.ever_throttled
        out["cpu"] = cpu

        # ---- memory
        mi = {}
        for line in _read("/proc/meminfo").splitlines():
            k, _, v = line.partition(":")
            try:
                mi[k] = int(v.split()[0]) / 1024
            except (ValueError, IndexError):
                pass
        if mi:
            out["mem"] = {"total_mb": round(mi.get("MemTotal", 0)), "avail_mb": round(mi.get("MemAvailable", 0)),
                          "used_mb": round(mi.get("MemTotal", 0) - mi.get("MemAvailable", 0)),
                          "cache_mb": round(mi.get("Cached", 0) + mi.get("Buffers", 0)),
                          "swap_used_mb": round(mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)),
                          "swap_total_mb": round(mi.get("SwapTotal", 0))}

        # ---- flash
        try:
            st = os.statvfs("/")
            tot = st.f_blocks * st.f_frsize / 1e9
            out["disk"] = {"total_gb": round(tot, 1), "used_gb": round(tot - st.f_bavail * st.f_frsize / 1e9, 1)}
        except OSError:
            out["disk"] = {}
        if fresh:
            r = w = 0
            for k, (a, b) in cur["disk"].items():
                if k in prev["disk"]:
                    r += a - prev["disk"][k][0]
                    w += b - prev["disk"][k][1]
            out["disk"]["read_kbs"] = round(r * 512 / 1024 / dt)
            out["disk"]["write_kbs"] = round(w * 512 / 1024 / dt)
            rx = tx = 0
            for k, (a, b) in cur["net"].items():
                if k in prev["net"]:
                    rx += a - prev["net"][k][0]
                    tx += b - prev["net"][k][1]
            out["net"] = {"rx_kbs": round(rx / 1024 / dt, 1), "tx_kbs": round(tx / 1024 / dt, 1)}
        up = _read("/proc/uptime").split()
        out["uptime_s"] = int(float(up[0])) if up else None

        # ---- Bluetooth speaker: the kernel lists each live link as /sys/class/bluetooth/hciN:<handle>;
        # the music goes to it through a pw-cat process in the show (audio_music_device = "pw:...")
        links = [n for n in os.listdir("/sys/class/bluetooth") if ":" in n] if os.path.isdir("/sys/class/bluetooth") else []
        music = any(p[2] == "pw-cat" for p in cur["procs"].values())
        out["bluetooth"] = {"connected": bool(links), "links": len(links), "music": music,
                            "radio": os.path.isdir("/sys/class/bluetooth/hci0")}

        # ---- the two screens: HDMI 0 (next to power) = TV, HDMI 1 = wall projector; the kernel's hotplug status
        scr = []
        for i, name in ((1, "tv"), (2, "projector")):
            st = ""
            for f in glob.glob(f"/sys/class/drm/card*-HDMI-A-{i}/status"):
                st = _read(f).strip() or st
            scr.append({"name": name, "port": i - 1, "connected": st == "connected" if st else None})
        def call(f):
            try:
                return f() if f is not None else None
            except Exception:
                return None
        tv = call(self.fps_tv)
        scr[0]["fps"] = round(tv, 1) if tv is not None else None
        shown = call(self.shown_wall)
        cur["shown_wall"] = shown
        if fresh and shown is not None and prev.get("shown_wall") is not None:
            scr[1]["fps"] = round(max(0, shown - prev["shown_wall"]) / dt, 1)
        else:
            scr[1]["fps"] = None
        out["screens"] = scr

        # ---- services and aspects
        out["services"], out["aspects"] = self._aspects(prev if fresh else None, cur, dt, cpu.get("pct"))
        return out

    def _aspects(self, prev: dict | None, cur: dict, dt: float, total_pct) -> tuple[list, list]:
        whole = dt * NCPU                                 # cpu-seconds the whole Pi had in this window
        pct_of = (lambda sec: 100.0 * sec / whole) if prev else (lambda sec: 0.0)
        parts: dict[str, dict[str, float]] = {k: {} for k, _ in ASPECTS}
        mem: dict[str, float] = {k: 0.0 for k, _ in ASPECTS}

        def add(aspect: str, label: str, sec: float) -> None:
            if sec > 0:
                parts[aspect][label] = parts[aspect].get(label, 0.0) + sec

        services = []
        attributed = 0.0
        for unit, label, aspect in SERVICES:
            u = cur["units"].get(unit)
            if u is None:
                continue
            sec = 0.0
            if prev and unit in prev["units"]:
                sec = max(0.0, (u["usec"] - prev["units"][unit]["usec"]) / 1e6)
            attributed += sec
            services.append({"unit": unit.replace(".service", ""), "label": label, "running": bool(u["pids"]),
                             "pct": round(pct_of(sec), 1), "mem_mb": round(u["mem"])})
            if aspect:
                add(aspect, label, sec)
                mem[aspect] += u["mem"]
            elif unit == "infinite-jest.service":
                self._split_show(prev, cur, u, sec, add, mem)
            else:
                self._split_room(prev, cur, u, sec, add, mem)
        if total_pct is not None and prev:
            rest = max(0.0, total_pct / 100.0 * whole - attributed)
            add("system", "operating system + other", rest)
        aspects = []
        for key, name in ASPECTS:
            sec = sum(parts[key].values())
            aspects.append({"key": key, "name": name, "pct": round(pct_of(sec), 1), "mem_mb": round(mem[key]),
                            "parts": sorted(([lbl, round(pct_of(s), 1)] for lbl, s in parts[key].items()),
                                            key=lambda x: -x[1])})
        return services, aspects

    def _child_sec(self, prev: dict | None, cur: dict, pid: int) -> float:
        if not prev or pid not in prev["procs"] or pid not in cur["procs"]:
            return 0.0
        return max(0, cur["procs"][pid][0] - prev["procs"][pid][0]) / HZ

    def _split_show(self, prev, cur, u, total: float, add, mem) -> None:
        """The engine process: threads by name, children by name, the picture loop by its profile."""
        import multiprocessing as mp
        me = os.getpid()
        known = 0.0
        kids = {}
        try:
            for ch in mp.active_children():
                if ch.pid:
                    kids[ch.pid] = CHILDREN.get(ch.name)
        except Exception:
            pass
        for pid in u["pids"]:
            if pid == me:
                continue
            tag = kids.get(pid)
            if tag is None and pid in cur["procs"]:
                tag = COMMANDS.get(cur["procs"][pid][2])
            aspect, label = tag or ("system", "show helpers")
            sec = self._child_sec(prev, cur, pid)
            known += sec
            add(aspect, label, sec)
            mem[aspect] += _rss_mb(pid)
        names = {}
        main_tid = me
        for th in threading.enumerate():
            tid = getattr(th, "native_id", None)
            if tid:
                names[tid] = th.name
                if th is threading.main_thread():
                    main_tid = tid
        main_sec = 0.0
        if prev:
            for tid, ticks in cur["tasks"].items():
                sec = max(0, ticks - prev["tasks"].get(tid, ticks)) / HZ
                if tid == main_tid:
                    main_sec = sec
                    continue
                tag = THREADS.get(names.get(tid, ""))
                if tag is None:
                    n = names.get(tid, "")
                    tag = THREADS.get(n.rsplit("-", 1)[0]) if n.startswith("ij-") else None
                aspect, label = tag or ("interaction", "engine: other threads")
                add(aspect, label, sec)
                known += sec
        # the picture loop: logic and TV are the interaction, drawing the wall is the dream
        split = None
        line = getattr(self.show, "profile_line", "") if self.show is not None else ""
        m = PROFILE.search(line or "")
        if m:
            lg, tv, wall = (float(x) for x in m.groups())
            if lg + tv + wall > 0:
                split = (lg, tv, wall)
        if split:
            s = sum(split)
            add("interaction", "show logic", main_sec * split[0] / s)
            add("interaction", "TV screen", main_sec * split[1] / s)
            add("dream", "drawing the wall", main_sec * split[2] / s)
        else:
            add("interaction", "picture loop", main_sec)
        known += main_sec
        add("system", "short jobs (voice, clips)", max(0.0, total - known))   # programs that ended inside the window
        mem["interaction"] += _rss_mb(me)

    def _split_room(self, prev, cur, u, total: float, add, mem) -> None:
        """ij-room: arecord is the ears; the Python process does the camera (JPEG) and a little sound math."""
        known = 0.0
        for pid in u["pids"]:
            info = cur["procs"].get(pid)
            if not info:
                continue
            aspect, label = COMMANDS.get(info[2]) or ("eyes", "camera")
            sec = self._child_sec(prev, cur, pid)
            known += sec
            add(aspect, label, sec)
            mem[aspect] += _rss_mb(pid)
        add("eyes", "camera", max(0.0, total - known))
