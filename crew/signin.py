"""The private ChatGPT sign-in of the team, apart from every other profile on this laptop. SIGN-IN.cmd runs it."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import socket
import threading
import time
from urllib.parse import urlsplit

BASE = Path(os.environ["LOCALAPPDATA"]) / "ORCHESTRA" / "phase2"
STATE = BASE / "state"
CONFIG = STATE / "openclaw.json"
WORK = BASE / "workspace"
CLI = Path(os.environ["APPDATA"]) / "npm/node_modules/openclaw/openclaw.mjs"
MODEL = "openai-codex/gpt-6.2-sol"
CATALOG = {"mode":"merge","providers":{"openai-codex":{
    "baseUrl":"https://chatgpt.com/backend-api","api":"openai-codex-responses","auth":"oauth",
    "models":[{"id":MODEL.split("/")[1],"name":"GPT-6.2 Sol","reasoning":True,
               "input":["text"],"contextWindow":128000,"maxTokens":4096}]
}}}


def environment(base=BASE):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                                      "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS") if k in os.environ}
    system = Path(os.environ["SYSTEMROOT"])
    node = Path(shutil.which("node.exe"))
    env["PATH"] = os.pathsep.join(map(str, [node.parent, system / "System32", system]))
    paths = dict(HOME=base, USERPROFILE=base, APPDATA=base/"roaming", LOCALAPPDATA=base/"local",
                 TEMP=base/"tmp", TMP=base/"tmp", CODEX_HOME=base/"codex",
                 OPENCLAW_HOME=base, OPENCLAW_STATE_DIR=base/"state",
                 OPENCLAW_CONFIG_PATH=base/"state/openclaw.json", OPENCLAW_OAUTH_DIR=base/"state/oauth")
    env.update({k:str(v) for k,v in paths.items()})
    env.update(OPENCLAW_PROFILE="orchestra", OPENCLAW_SKIP_CHANNELS="1", NO_COLOR="1")
    return env


def prepare():
    for folder in (BASE, STATE, WORK, BASE/"tmp", BASE/"local", BASE/"roaming", BASE/"codex"):
        if folder.is_symlink() or folder.is_junction():
            raise RuntimeError("Linked profile paths are not allowed")
        folder.mkdir(parents=True, exist_ok=True)
    if not CONFIG.exists():
        settings = {"agents":{"defaults":{"workspace":str(WORK), "skipBootstrap":True,
                                           "model":{"primary":MODEL,"fallbacks":[]}}},
                    "models":CATALOG,"tools":{"deny":["*"]}, "channels":{"telegram":{"enabled":False}},
                    "gateway":{"mode":"local","bind":"loopback","port":19864}}
        with CONFIG.open("x", encoding="utf8") as file:
            json.dump(settings, file, indent=2)
    if CONFIG.is_symlink():
        raise RuntimeError("Unexpected configuration link")
    config = json.loads(CONFIG.read_text(encoding="utf8"))
    defaults = config["agents"]["defaults"]
    if (config.get("models") != CATALOG or defaults["workspace"] != str(WORK) or defaults["model"]["primary"] != MODEL
            or defaults["model"].get("fallbacks") or config["tools"]["deny"] != ["*"]
            or config["channels"]["telegram"]["enabled"] is not False):
        raise RuntimeError("Isolated profile policy mismatch")


def call(args, interactive=False):
    prepare()
    command = [shutil.which("node.exe"), str(CLI), "--profile", "orchestra", *args]
    result = subprocess.run(command, cwd=WORK, env=environment(), capture_output=not interactive,
                            timeout=None if interactive else 100,
                            text=True, encoding="utf8", errors="replace")
    if result.returncode:
        raise RuntimeError("ORCHESTRA profile command failed. No fallback attempted.")
    return result.stdout


def check():
    active = call(["config", "file"]).strip().splitlines()[-1]
    if active.startswith("$OPENCLAW_HOME"):
        active = str(BASE) + active[len("$OPENCLAW_HOME"):]
    if active.startswith("~"):
        active = str(BASE) + active[1:]
    if Path(active).resolve() != CONFIG.resolve():
        raise RuntimeError("OpenClaw resolved a different profile")
    if not json.loads(call(["config", "validate", "--json"]))["valid"]:
        raise RuntimeError("Profile validation failed")


def hours_left():
    """Hours until the saved sign-in ends, or None if it cannot be read."""
    try:
        profiles = json.loads((STATE/"agents/main/agent/auth-profiles.json").read_text(encoding="utf8"))["profiles"]
        return min(p["expires"] for p in profiles.values() if p["provider"]=="openai-codex")/3_600_000 - time.time()/3600
    except (OSError,ValueError,KeyError,TypeError):
        return None


def renew():
    """Extend a sign-in that ends within a day. Uses no Plus request."""
    left = hours_left()
    if left is not None and left < 24:
        oauth("refresh")


def sign_in():
    """The owner's sign-in. Replacing one that still has time left needs a clear yes."""
    left = hours_left()
    if left is not None and left > 0:
        print(f"Your saved sign-in should still work for about {left:.0f} hours.")
        if input("Type YES to sign in again anyway, or press Enter to keep it: ").strip().upper() != "YES":
            print("Nothing was changed.")
            return
    print("Your browser will open. Finish signing in within one minute.")
    try:
        oauth("login" if left is None else "again")
    except (RuntimeError,OSError,subprocess.TimeoutExpired):
        raise SystemExit("The sign-in did not finish. Close that browser page and open SIGN-IN.cmd again.") from None
    print("Signed in. You can close this window.")


def oauth(mode):
    prepare()
    folder = STATE
    for name in ("agents","main","agent","auth-profiles.json"):
        folder = folder / name
        if folder.is_symlink() or folder.is_junction():
            raise RuntimeError("Linked auth path refused")
    if mode == "login" and folder.exists():
        left = hours_left()
        if left is None or left > 0:
            raise RuntimeError("Existing ORCHESTRA login store. Check status before signing in again.")
        mode = "again"
    if mode in ("login","again"):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1",1455))
    command = [shutil.which("node.exe"),str(Path(__file__).with_name("oauth.mjs")),str(CLI.parent),mode]
    with subprocess.Popen(command,cwd=WORK,env=environment(),stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,text=True,encoding="utf8") as proc:
        timer = threading.Timer(60,proc.kill)
        if mode not in ("login","again"):
            timer.start()
        try:
            for line in proc.stdout:
                value = line.strip()
                if value == "saved" and proc.wait(timeout=15)==0:
                    return
                parsed = urlsplit(value)
                if mode in ("login","again") and (parsed.scheme,parsed.netloc,parsed.path)==("https","auth.openai.com","/oauth/authorize"):
                    os.startfile(value)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    raise RuntimeError("Isolated OAuth did not complete. Check the browser and local callback.")


if __name__ == "__main__":
    check()
    sign_in()
