"""Private, temporary browser host for APR. No HTTP service in the plugin."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = Path(__file__).resolve().parent / "plugins/apr"
sys.path.insert(0, str(ROOT))
from server import App, URI

HOST = """<!doctype html><html lang="en"><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>APR · Local review</title>
<style>
:root{color-scheme:light dark;font:14px system-ui;background:light-dark(#f5f8fc,#0c131f)}
body{margin:0 auto;box-sizing:border-box;padding:10px;max-width:780px}header{display:flex;align-items:center;justify-content:space-between;padding:12px 4px;gap:10px;flex-wrap:wrap}
iframe{border:0;max-width:100%;width:100%;display:block;height:530px}select{max-width:100%;font:inherit;padding:6px}
</style>
<header><strong id=mode>APR</strong><select id=task aria-label="Review task"></select></header>
<p role=alert id=error hidden></p><div id=stage></div>
<script>
const key=location.hash.slice(1),select=document.getElementById('task');
let frame,initial,widget;
function error(msg){const p=document.getElementById('error');p.hidden=false;p.textContent=msg}
async function call(action,data={}){
  const res=await fetch('/'+action,{method:'POST',headers:{'X-APR':key,'Content-Type':'application/json'},body:JSON.stringify(data)});
  if(!res.ok)throw Error('Session unavailable. Start the local launcher again.');
  return res.json();
}
function openCard(){
  frame=document.createElement('iframe');frame.sandbox='allow-scripts';frame.title='Task review';
  frame.srcdoc=widget;document.getElementById('stage').replaceChildren(frame);
}
new ResizeObserver(()=>{if(frame)frame.contentWindow.postMessage({jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{containerDimensions:{width:frame.clientWidth}}},'*')}).observe(document.getElementById('stage'));
window.addEventListener('message',async e=>{
  if(!frame||e.source!==frame.contentWindow||e.data?.jsonrpc!=='2.0')return;
  const {id,method,params}=e.data;
  const send=msg=>e.source.postMessage({jsonrpc:'2.0',...msg},'*');
  if(method==='ui/initialize')send({id,result:{protocolVersion:'2026-01-26',hostInfo:{name:'APR local preview',version:'1'},hostCapabilities:{serverTools:{}},hostContext:{containerDimensions:{width:frame.clientWidth},theme:matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'}}});
  if(method==='ui/notifications/size-changed'&&Number.isFinite(params.height))frame.style.height=params.height+'px';
  try{
    if(method==='ui/notifications/initialized'){
      const result=await call('show',{task_id:select.value});
      if(result.isError)throw Error(result.content[0].text);
      send({method:'ui/notifications/tool-result',params:result});
    }
    if(method==='tools/call'&&params.name==='submit_review'){
      select.disabled=true;
      try{send({id,result:await call('submit',params.arguments)})}finally{select.disabled=false}
    }
  }catch(err){error(err.message);send({id,error:{code:-32000,message:'Session failed'}})}
});
call('init').then(data=>{
  widget=data.html;
  document.getElementById('mode').textContent=data.label;
  for(const row of data.tasks)select.add(new Option(row.title,row.task_id));
  if(!select.length)return error('No completed tasks. Ask APR to review a task first.');
  select.onchange=openCard;openCard();
}).catch(err=>error(err.message));
</script></html>"""


def run(app, tasks, label, browser):
    token = secrets.token_urlsafe(32)
    allowed = {t["task_id"] for t in tasks}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, mime="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") == address and self.path == "/":
                return self.reply(HOST, "text/html")
            self.send_error(404)

        def do_POST(self):
            if (self.headers.get("Host") != address or self.headers.get("Origin") != origin
                    or not secrets.compare_digest(self.headers.get("X-APR", "").encode(), token.encode())
                    or self.headers.get("Content-Type") != "application/json"):
                return self.send_error(403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length < 8192:
                    raise ValueError
                params = json.loads(self.rfile.read(length))
                if not isinstance(params, dict):
                    raise ValueError
                if self.path == "/init":
                    resource = app.handle("resources/read", {"uri": URI})["contents"][0]
                    return self.reply(dict(html=resource["text"], label=label, tasks=tasks))
                if self.path == "/show" and params.get("task_id") in allowed:
                    return self.reply(app.call("show_review", params))
                if self.path == "/submit":
                    return self.reply(app.call("submit_review", params))
            except (TypeError, ValueError, RecursionError):
                pass
            self.send_error(400)

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        address = "127.0.0.1:" + str(http.server_port)
        origin = "http://" + address
        url = origin + "/#" + token
        print("Private session ends in 20 minutes. Ctrl-C to stop.", flush=True)
        if not browser or not webbrowser.open(url):
            print(url, flush=True)
        http.timeout = 1
        end = time.monotonic() + 1200
        try:
            while time.monotonic() < end:
                http.handle_request()
        except KeyboardInterrupt:
            pass


def demo(app):
    rows = []
    for i, (title, goal, result) in enumerate([
        ("December invoice report", "Group overdue invoices by client and calculate the balance due.",
         "Found 12 overdue invoices for four clients. The remaining balance is $8,420."),
        ("Export the customer list", "Export every active customer with their latest order date.",
         "Exported 42 customers. Three rows still have no order date.")]):
        key = "sample-" + str(i)
        start = app.call("start_task", dict(request_id=key, title=title, category="other",
                         goal=goal, success_criteria=[goal], runtime="Codex", baseline_source="user-stated"))
        task_id = start["structuredContent"]["task_id"]
        finish = app.call("finish_task", dict(task_id=task_id, event_id=key, result=result,
                          interrupted=bool(i), run_details=dict(tools=["Python"],resources=[])))
        if finish.get("isError"):
            raise RuntimeError("Cannot finish sample")
        if not i:
            app.backend.measurements.record(task_id, {
                "source": "codex", "scope": "turn", "models": ["demo-model"], "turns": 1,
                "input_tokens": 1500, "cached_input_tokens": 500, "output_tokens": 200,
                "reasoning_output_tokens": 35, "total_tokens": 1700, "duration_ms": 192000, "completion_ms": 205000, "answer_start_ms": 190000,
                "effort": "medium", "user_messages": 2, "tool_calls": 3,
                "tools": ["spawn_agent", "exec"], "tool_counts": {"spawn_agent": 1, "exec": 2},
                "worker_count": 2, "workers": [
                    dict(provider="codex", name="invoices", model="demo-worker", effort="high",
                         summary="Check overdue totals by client.", reported=True),
                    dict(provider="droid", model="demo-model", effort="medium",
                         summary="Verify the invoice dates.", reported=True)]})
        rows.append(dict(title=title, task_id=task_id))
    return rows


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--task")
    args = parser.parse_args()
    app = App("native" if args.native else "standalone")
    app.inline = True
    with tempfile.TemporaryDirectory() as tmp:
        if args.demo:
            os.environ["APR_INLINE_HOME"] = tmp
            tasks = demo(app)
        elif args.task:
            tasks = [dict(task_id=args.task, title="Selected task")]
        elif args.native:
            parser.error("Use --task ID for a native task or --demo for samples.")
        else:
            from server import open_backend
            app.backend = open_backend(app.mode)
            tasks = [dict(task_id=t["task_id"], title=t["title"]) for t in
                     app.backend.list_tasks() if t["status"] != "in_progress"]
        run(app, tasks, "Sample tasks · temporary data" if args.demo else "APR · My work",
            not args.no_browser)
