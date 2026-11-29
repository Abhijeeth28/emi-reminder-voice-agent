"""Small local call widget: live levels, agent state and an End call button.

Serves one page on 127.0.0.1 from a daemon thread. It shows what the audio
devices report; it does not prove audio quality. No call data, transcript or
borrower detail is exposed: only a state label and audio levels.
"""

import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .observability import event

LABELS = {"connecting": "Connecting", "listening": "Listening", "user": "You are speaking",
          "thinking": "Thinking", "speaking": "Agent speaking", "ended": "Call ended"}

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Lumen call</title><style>
:root{--bg:#f6f7f9;--fg:#15171a;--mut:#6b7280;--you:#2563eb;--bot:#059669;--end:#dc2626;--card:#fff;--line:#e5e7eb}
@media (prefers-color-scheme:dark){:root{--bg:#14161a;--fg:#eef0f3;--mut:#9aa1ad;--card:#1d2026;--line:#2a2e36}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px -apple-system,system-ui,sans-serif;display:flex;
justify-content:center;padding:16px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:16px;width:100%;max-width:340px}.top{display:flex;align-items:center;gap:8px;margin-bottom:12px}
.dot{width:10px;height:10px;border-radius:50%;background:var(--mut)}.dot.speaking{background:var(--bot)}
.dot.user{background:var(--you)}.dot.ended{background:var(--end)}#status{font-weight:600}
.row{color:var(--mut);font-size:12px;margin:8px 0 2px}canvas{width:100%;height:56px;display:block}
button{margin-top:14px;width:100%;padding:10px;border:0;border-radius:8px;background:var(--end);color:#fff;
font:600 15px inherit;cursor:pointer}button:disabled{opacity:.4;cursor:default}
</style></head><body><div class="card"><div class="top"><span id="dot" class="dot"></span>
<span id="status">Connecting</span></div>
<div class="row">You (microphone)</div><canvas id="you"></canvas>
<div class="row">Agent (speaker)</div><canvas id="bot"></canvas>
<button id="end">End call</button><div id="note" class="row"></div></div>
<script>
const TOKEN="__TOKEN__",hist=Array(48).fill(0);let last={state:"connecting",mic:[],bot:null,label:"Connecting"};
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n);
function setup(c){const r=devicePixelRatio||1;c.width=c.clientWidth*r;c.height=c.clientHeight*r;return c.getContext("2d")}
function bars(c,vals,color,mirror){const g=setup(c),w=c.width,h=c.height,n=vals.length||1,bw=w/n;
g.clearRect(0,0,w,h);g.fillStyle=color;
vals.forEach((v,i)=>{const bh=Math.max(2,Math.min(1,v)*h*.95);g.fillRect(i*bw+bw*.15,(h-bh)/2,bw*.7,bh)})}
function draw(){const you=css("--you"),bot=css("--bot");
bars(document.getElementById("you"),last.mic.length?last.mic:Array(14).fill(0),you);
bars(document.getElementById("bot"),hist,bot);requestAnimationFrame(draw)}
let over=false;
function finish(){if(over)return;over=true;last.mic=[];hist.fill(0);
document.getElementById("status").textContent="Call ended";document.getElementById("dot").className="dot ended";
document.getElementById("end").disabled=true;document.getElementById("note").textContent="Closing this window...";
setTimeout(()=>{window.close();setTimeout(()=>{document.getElementById("note").textContent="You can close this window."},400)},1200)}
async function poll(){if(over)return;try{const r=await fetch("/state",{cache:"no-store"});last=await r.json();
if(last.state==="ended")return finish();
hist.push(last.bot||0);hist.shift();
document.getElementById("status").textContent=last.label;
document.getElementById("dot").className="dot "+(last.state==="speaking"?"speaking":last.state==="user"?"user":"");
document.getElementById("end").disabled=false}
catch(e){return finish()}
setTimeout(poll,80)}
document.getElementById("end").onclick=async()=>{document.getElementById("end").disabled=true;
await fetch("/end",{method:"POST",headers:{"X-Widget-Token":TOKEN}}).catch(()=>{})};
poll();draw();
</script></body></html>"""


class CallWidget:
    def __init__(self, on_end, levels=None, port=8765):
        self.on_end, self.levels, self.port = on_end, levels, port
        self.token = secrets.token_hex(16)
        self._lock = threading.Lock()
        self._agent, self._user, self._ended, self._connected = "initializing", "listening", False, False
        self.server, self.url = None, None

    def update(self, *, agent=None, user=None, connected=None):
        with self._lock:
            if agent is not None:
                self._agent = agent
            if user is not None:
                self._user = user
            if connected is not None:
                self._connected = connected

    def snapshot(self):
        with self._lock:
            agent, user, ended, connected = self._agent, self._user, self._ended, self._connected
        state = ("ended" if ended else "connecting" if not connected else "speaking" if agent == "speaking" else
                 "user" if user == "speaking" else "thinking" if agent == "thinking" else "listening")
        mic, bot = self.levels() if self.levels else ([], None)
        return {"state": state, "label": LABELS[state], "mic": mic,
                "bot": bot if state == "speaking" else 0.0 if bot is not None else None}

    def start(self, *, open_window=True):
        widget = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def local_host(self):
                # Rejects DNS-rebinding requests that carry another Host header.
                return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

            def send(self, code, body, kind="application/json"):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", kind + "; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if not self.local_host():
                    return self.send(403, "{}")
                if self.path == "/state":
                    return self.send(200, json.dumps(widget.snapshot()))
                if self.path in ("/", "/index.html"):
                    return self.send(200, PAGE.replace("__TOKEN__", widget.token), "text/html")
                self.send(404, "{}")

            def do_POST(self):
                if (self.path != "/end" or not self.local_host()
                        or not secrets.compare_digest(self.headers.get("X-Widget-Token", ""), widget.token)):
                    return self.send(403, "{}")
                widget.end()
                self.send(200, "{}")

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError:
            self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d/" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, name="call-widget", daemon=True).start()
        event("voice", "widget.started", port=self.server.server_address[1])
        print("Call widget: " + self.url, file=sys.stderr)
        if open_window:
            self.open()
        return self.url

    def open(self):
        chrome = "/Applications/Google Chrome.app"
        try:
            if sys.platform == "darwin" and os.path.isdir(chrome):
                subprocess.Popen(["open", "-na", "Google Chrome", "--args", "--app=" + self.url,
                                  "--window-size=380,330"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                webbrowser.open(self.url)
        except OSError:
            event("voice", "widget.open_failed", level=logging.WARNING)

    def end(self):
        with self._lock:
            if self._ended:
                return
            self._ended = True
        event("voice", "widget.end_requested")
        self.on_end()

    def mark_ended(self):
        with self._lock:
            self._ended = True

    def stop(self, delay=4.0):
        """Keep the 'Call ended' state visible briefly, then close the server."""
        self.mark_ended()
        if self.server is not None:
            server, self.server = self.server, None
            timer = threading.Timer(delay, lambda: (server.shutdown(), server.server_close()))
            timer.daemon = True
            timer.start()
