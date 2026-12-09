#!/usr/bin/env python3
"""Infinite Jest extras (lives outside the show code, so updates keep it):
  http://<pi>:8770/            small page: temperature + volume
  GET  /api                    {"temp_c","fan_rpm","throttled","volume"}
  POST /api/volume?v=0..100    TV volume (ALSA softvol "PCM" on the HDMI card: the voice, and the music when no speaker)
  POST /api/speaker?v=0..100   Bluetooth speaker volume (PipeWire sink bluez_output.*; 409 when it is not connected)
  GET /api also has "speaker": {"connected", "volume", "name"}
  ij-extras.py --patch FILE    add the temperature/volume row to the show's control.html (idempotent)
"""
import glob, json, os, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

CARD = os.environ.get("IJ_VOL_CARD", "vc4hdmi0")
CTL = os.environ.get("IJ_VOL_CONTROL", "PCM")
SAVE = "/var/lib/ij-extras/volume"
MARK = "<!-- ij-extras -->"
WIDGET = MARK + """
<div class="row" style="align-items:center;gap:14px">
<span>temp <b id="ijt">–</b> <span id="ijf" style="color:#6b6b6b"></span></span>
<label for="ijv">volume</label><input id="ijv" type="range" min="0" max="100" style="width:min(320px,55vw);accent-color:#e8c547"><b id="ijvv">–</b>
</div>
<script>(()=>{const X=`http://${location.hostname}:8770`;let drag=0,t=0;
const show=d=>{ijt.textContent=d.temp_c==null?'?':d.temp_c.toFixed(1)+'°C';ijt.style.color=d.temp_c>=80?'#c0392b':d.temp_c>=72?'#e8c547':'';
ijf.textContent=(d.fan_rpm?'fan '+d.fan_rpm+' rpm':'')+(d.throttled?' · THROTTLED':'');
if(!drag&&d.volume!=null){ijv.value=d.volume;ijvv.textContent=d.volume+'%'}};
const poll=()=>fetch(X+'/api').then(r=>r.json()).then(show).catch(()=>{ijt.textContent='?'});
const send=()=>fetch(X+'/api/volume?v='+ijv.value,{method:'POST'}).catch(()=>{});
ijv.oninput=()=>{drag=1;ijvv.textContent=ijv.value+'%';clearTimeout(t);t=setTimeout(send,80)};
ijv.onchange=()=>{clearTimeout(t);send();setTimeout(()=>{drag=0},1500)};
poll();setInterval(poll,2000)})();</script>
"""
PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Infinite Jest extras</title><style>body{background:#0a0a0a;color:#e0e0e0;font:15px/1.4 ui-monospace,Menlo,monospace;padding:16px}
.row{display:flex;flex-wrap:wrap;margin:12px 0}a{color:#e8c547}</style></head><body>
<h1 style="font-size:18px;letter-spacing:.2em;color:#c0392b">INFINITE JEST · TEMPERATURE + VOLUME</h1>""" + WIDGET + """
<p><a id="l">control page</a></p><script>l.href=`http://${location.hostname}:8765/`</script></body></html>"""


def patch(path):
    try:
        s = open(path, encoding="utf-8").read()
        if MARK in s:
            return 0
        for anchor in ('<pre id="raw">', "</body>"):
            if anchor in s:
                s = s.replace(anchor, WIDGET + anchor, 1)
                break
        else:
            return 0
        tmp = path + ".ijx"
        open(tmp, "w", encoding="utf-8").write(s)
        os.replace(tmp, path)
    except Exception as e:
        print("ij-extras: patch skipped:", e)
    return 0


def temp():
    try:
        return int(open("/sys/class/thermal/thermal_zone0/temp").read()) / 1000.0
    except Exception:
        return None


def fan():
    for f in glob.glob("/sys/class/hwmon/*/fan1_input"):
        try:
            return int(open(f).read())
        except Exception:
            pass
    return None


def throttled():
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2).stdout
        return bool(int(out.strip().split("=")[1], 16) & 0xF)      # now: undervolt / capped / throttled / soft limit
    except Exception:
        return False


SPEAKER = os.environ.get("IJ_SPEAKER_NODE", "bluez_output.")    # a node name, or the start of one
_spk = {"t": 0.0, "id": None, "name": None}


def _pw_env():
    return dict(os.environ, XDG_RUNTIME_DIR=os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid())


def speaker_node():
    """(id, name) of the Bluetooth speaker's PipeWire sink, or (None, None). Looked up at most every 20 s."""
    if time.monotonic() - _spk["t"] < 20:
        return _spk["id"], _spk["name"]
    nid = name = None
    try:
        out = subprocess.run(["pw-dump", "Node"], capture_output=True, text=True, timeout=4, env=_pw_env()).stdout
        for o in json.loads(out or "[]"):
            props = ((o.get("info") or {}).get("props") or {})
            n = str(props.get("node.name", ""))
            if props.get("media.class") == "Audio/Sink" and (n == SPEAKER or n.startswith(SPEAKER)):
                nid, name = o.get("id"), props.get("node.description") or n
                break
    except Exception:
        pass
    _spk.update(t=time.monotonic(), id=nid, name=name)
    return nid, name


def get_speaker():
    nid, name = speaker_node()
    if nid is None:
        return {"connected": False, "volume": None, "name": None}
    try:
        out = subprocess.run(["wpctl", "get-volume", str(nid)], capture_output=True, text=True, timeout=2, env=_pw_env()).stdout
        m = re.search(r"([\d.]+)", out)
        vol = round(float(m.group(1)) * 100) if m else None
    except Exception:
        vol = None
    if vol is None:
        _spk["t"] = 0.0                       # gone: look again next time
        return {"connected": False, "volume": None, "name": None}
    return {"connected": True, "volume": vol, "name": name, "muted": "MUTED" in out}


def set_speaker(v):
    nid, _ = speaker_node()
    if nid is None:
        return False
    v = max(0, min(100, int(v)))
    r = subprocess.run(["wpctl", "set-volume", str(nid), "%.2f" % (v / 100.0)], capture_output=True, timeout=2, env=_pw_env())
    if r.returncode != 0:
        _spk["t"] = 0.0
    return r.returncode == 0


def get_vol():
    try:
        out = subprocess.run(["amixer", "-M", "-c", CARD, "sget", CTL], capture_output=True, text=True, timeout=2).stdout
        m = re.search(r"\[(\d+)%\]", out)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def set_vol(v, save=True):
    v = max(0, min(100, int(v)))
    r = subprocess.run(["amixer", "-q", "-M", "-c", CARD, "sset", CTL, "%d%%" % v], capture_output=True, timeout=2)
    if r.returncode == 0 and save:
        try:
            os.makedirs(os.path.dirname(SAVE), exist_ok=True)
            open(SAVE, "w").write(str(v))
        except Exception:
            pass
    return r.returncode == 0


def keeper():
    """The softvol control only exists once the show has opened the sound card (and is new after a
    reboot): put the saved volume back whenever it differs. Each time the Bluetooth speaker appears
    (power-on, reconnect) it starts at the speaker default (Baby 2026-12-01: 25%)."""
    spk_seen = None
    while True:
        try:
            want = int(open(SAVE).read().strip())
            if get_vol() not in (None, want):
                set_vol(want, save=False)
        except Exception:
            pass
        try:
            nid, _ = speaker_node()
            if nid is not None and nid != spk_seen and set_speaker(int(os.environ.get("IJ_SPK_DEFAULT", "25"))):
                spk_seen = nid
            elif nid is None:
                spk_seen = None
        except Exception:
            pass
        time.sleep(5)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _api(self):
        self._send(200, json.dumps({"temp_c": temp(), "fan_rpm": fan(), "throttled": throttled(), "volume": get_vol(),
                                     "speaker": get_speaker()}))

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/api":
            self._api()
        elif p == "/":
            self._send(200, PAGE, "text/html")
        else:
            self._send(404, "{}")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/volume":
            try:
                ok = set_vol(float(parse_qs(u.query)["v"][0]))
            except Exception:
                ok = False
            self._api() if ok else self._send(400, '{"error":"volume not set"}')
        elif u.path == "/api/speaker":
            try:
                ok = set_speaker(float(parse_qs(u.query)["v"][0]))
            except Exception:
                ok = False
            self._api() if ok else self._send(409, '{"error":"speaker not connected"}')
        else:
            self._send(404, "{}")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--patch":
        sys.exit(patch(sys.argv[2]))
    # every power-on starts at the default volume (Baby 2026-12-01: TV 75%, speaker 25%); the sliders change it until the next power-on
    try:
        os.makedirs(os.path.dirname(SAVE), exist_ok=True)
        open(SAVE, "w").write(str(max(0, min(100, int(os.environ.get("IJ_VOL_DEFAULT", "75"))))))
    except Exception as e:
        print("ij-extras: default volume not saved:", e)
    threading.Thread(target=keeper, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8770), H).serve_forever()
