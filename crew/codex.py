"""One ChatGPT request through the Codex app on this laptop. Run it alone to see the allowance: py -3.12 -m crew.codex"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from crew import signin


INSTRUCTIONS = "Assist with cinematic science editing, including narration and visual direction. Use no tools. Return only the requested format."


class Unavailable(RuntimeError):
    pass


class Expired(Unavailable):
    pass


class Full(Unavailable):
    """The allowance is used up. until is when it comes back, in seconds since 1970, if we know."""
    def __init__(self, words="", until=None):
        super().__init__(words)
        self.until = until


def credentials():
    path = signin.STATE
    for name in ("agents","main","agent","auth-profiles.json"):
        path = path / name
        if path.is_symlink() or path.is_junction():
            raise Unavailable("Linked profile")
    profiles = json.loads(path.read_text(encoding="utf8"))["profiles"].values()
    profile, = [p for p in profiles if p["type"]=="oauth" and p["provider"]=="openai-codex"]
    if profile["expires"] <= (time.time()+180)*1000:
        raise Expired("Refresh the isolated OpenClaw login before use")
    return dict(type="chatgptAuthTokens", accessToken=profile["access"],chatgptAccountId=profile["accountId"])


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.seq = 0
        self.events = []
        self.used = {}
        self.back = {}

    def receive(self):
        line = self.proc.stdout.readline()
        if not line:
            raise Unavailable("Codex stopped or timed out")
        obj = json.loads(line)
        if "method" in obj and "id" in obj:
            raise Unavailable("Unexpected request from Codex")
        return obj

    def request(self, method, **params):
        msg = dict(method=method,params=params)
        if method!="initialized":
            self.seq += 1
            msg["id"] = self.seq
        self.proc.stdin.write(json.dumps(msg)+"\n")
        self.proc.stdin.flush()
        if "id" not in msg:
            return
        while True:
            obj = self.receive()
            if obj.get("id")==self.seq:
                if "error" in obj:
                    raise Unavailable(method+" failed")
                return obj["result"]
            self.events.append(obj)

    def preflight(self, model, ceiling=100):
        self.request("initialize",clientInfo=dict(name="orchestra",title="ORCHESTRA",version="1.0.0"),
                     capabilities=dict(experimentalApi=True))
        self.request("initialized")
        self.request("account/login/start",**credentials())
        account = self.request("account/read",refreshToken=False)["account"]
        if account.get("planType")!="plus":
            raise Unavailable("Expected ChatGPT Plus")
        models = self.request("model/list",includeHidden=False)["data"]
        if not any(m["model"]==model for m in models):
            raise Unavailable("Model absent from subscription")
        limits = self.request("account/rateLimits/read")["rateLimits"]
        for key in ("primary","secondary"):
            used = (limits.get(key) or {}).get("usedPercent")
            if type(used) not in (float,int) or not 0 <= used <= 100:
                raise Unavailable("Allowance unavailable")
            self.used[key] = used
            again = limits[key].get("resetsAt")
            self.back[key] = again if type(again) in (float,int) else None
        if full:=[key for key,used in self.used.items() if used >= ceiling]:
            raise Full("The allowance is used up",max((self.back[key] or 0 for key in full)) or None)

    def generate(self, model, prompt, instructions=INSTRUCTIONS, sending=None, pictures=(), effort="low", drawn=None):
        """drawn is a list for the pictures ChatGPT makes, if it may make any."""
        self.events.clear()
        thread = self.request("thread/start",model=model,modelProvider="openai",ephemeral=True,
                              approvalPolicy="never",sandbox="read-only",
                              baseInstructions=instructions)
        if thread["model"]!=model or thread["modelProvider"]!="openai":
            raise Unavailable("Route changed")
        if prompt is None:
            return
        tid = thread["thread"]["id"]
        if sending:
            sending()
        turn = self.request("turn/start",threadId=tid,effort=effort,
                            input=[dict(type="text",text=prompt),*(dict(type="localImage",path=path) for path in pictures)])
        turn_id = turn["turn"]["id"]
        tokens = None
        answer = ""
        while True:
            event = self.events.pop(0) if self.events else self.receive()
            method = event.get("method")
            params = event.get("params",{})
            if method=="error" and "usageLimit" in json.dumps(params):    # It ran out just now.
                raise Full("The allowance is used up",self.back.get(max(self.used,key=self.used.get)) if self.used else None)
            if method in ("error","model/rerouted"):
                raise Unavailable("Inference failed or was rerouted")
            if params.get("threadId")!=tid:
                continue
            if method=="thread/tokenUsage/updated":
                tokens = params["tokenUsage"]["last"]["totalTokens"]
            if method=="item/completed" and params.get("turnId")==turn_id:
                item = params["item"]
                if item["type"]=="agentMessage":
                    answer = item["text"].strip()
                if item["type"]=="imageGeneration" and drawn is not None:
                    if item.get("result"):
                        drawn.append(base64.b64decode(item["result"]))
                    elif item.get("savedPath"):
                        drawn.append(Path(item["savedPath"]).read_bytes())
            if method=="turn/completed" and params["turn"]["id"]==turn_id:
                if params["turn"]["status"]!="completed" or not (answer or drawn):
                    raise Unavailable("No completed hook")
                return answer,tokens


def codex():
    """Path of the Codex app from the Microsoft Store. A normal window does not have it on the search path."""
    exe = shutil.which("codex.exe")
    if not exe:
        shell = Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
        try:
            found = subprocess.run([shell,"-NoProfile","-NonInteractive","-Command","(Get-AppxPackage OpenAI.Codex).InstallLocation"],
                                   capture_output=True,text=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip()
        except (OSError,subprocess.TimeoutExpired):
            found = ""
        exe = str(Path(found)/"app"/"resources"/"codex.exe") if found else ""
    # Only Windows itself can write to this folder, and the ending is the Store's ID for OpenAI.
    if not re.match(r"(?i)C:\\Program Files\\WindowsApps\\OpenAI\.Codex_[^\\]+__2p2nqsd0c76g0\\",exe) or ".." in exe or not Path(exe).is_file():
        raise Unavailable("Expected the installed Codex app")
    return exe


def command(exe, web=False, draw=False):
    """How Codex is started. It has no tools, except its own web search when a request is only for finding links, or making pictures when it is only for that."""
    cmd = [exe,"app-server","--listen","stdio://","-c",'cli_auth_credentials_store="file"',
           "-c",f'web_search="{"live" if web else "disabled"}"']
    for flag in ("shell_tool","unified_exec","plugins","multi_agent","enable_mcp_apps",*(() if draw else ("image_generation",))):
        cmd.extend(["--disable",flag])
    return cmd


def run(prompt=None, instructions=INSTRUCTIONS, sending=None, seconds=120, ceiling=100, pictures=(), web=False, effort="low", drawn=None):
    signin.prepare()
    model = signin.MODEL.split("/",1)[1]
    exe = codex()
    with tempfile.TemporaryDirectory(dir=signin.BASE/"codex",ignore_cleanup_errors=True) as tmp:
        env = signin.environment()
        env["CODEX_HOME"] = tmp
        with subprocess.Popen(command(exe,web,drawn is not None),cwd=tmp,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,text=True,encoding="utf8") as proc:
            timer = threading.Timer(seconds,proc.kill)
            timer.start()
            try:
                client = Client(proc)
                client.preflight(model,ceiling)
                answer = client.generate(model,prompt,instructions,sending,pictures,effort,drawn)
                return client.used if prompt is None else answer
            finally:
                timer.cancel()
                proc.kill()


if __name__=="__main__":
    used = run()
    print("Subscription, quota and ephemeral model route verified. No prompt sent.")
    print(f"Allowance used: {used['primary']}% now, {used['secondary']}% this week.")
