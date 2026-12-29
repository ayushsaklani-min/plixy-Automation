// Use this installed OpenClaw build's onboarding helpers without running gateway setup.
import {pathToFileURL} from "node:url";
import path from "node:path";
import fs from "node:fs";
const [root, mode] = process.argv.slice(2);
const load = relative => import(pathToFileURL(path.join(root,relative)).href);
const send = value => process.stdout.write(value + "\n");
console.log = console.warn = console.error = () => {};
try {
  const {loginOpenAICodex,refreshOpenAICodexToken} = await load("node_modules/@mariozechner/pi-ai/dist/utils/oauth/openai-codex.js");
  const {Ct:save} = await load("dist/auth-token-xKTlRWep.js");
  if (typeof loginOpenAICodex !== "function" || save?.name !== "writeOAuthCredentials") throw Error();
  const dir = path.join(process.env.OPENCLAW_STATE_DIR,"agents","main","agent");
  const file = path.join(dir,"auth-profiles.json");
  if (mode === "refresh") {
    const [[id,old],...others] = Object.entries(JSON.parse(fs.readFileSync(file,"utf8")).profiles);
    if (others.length || id !== "openai-codex:default") throw Error();
    const creds = await refreshOpenAICodexToken(old.refresh);
    if (!creds?.access || !creds.refresh || creds.accountId !== old.accountId) throw Error();
    await save("openai-codex",creds,dir,{syncSiblingAgents:false});
    send("saved");
  }
  else if (mode === "again" || (mode === "login" && !fs.existsSync(file))) {
    const creds = await loginOpenAICodex({
      onAuth: ({url}) => send(url),
      onPrompt: async () => {throw Error("Callback timed out")}
    });
    if (!creds?.access || !creds.refresh || !creds.accountId) throw Error();
    await save("openai-codex",creds,dir,{syncSiblingAgents:false});
    if (!fs.existsSync(file)) throw Error();
    send("saved");
  } else throw Error();
} catch {
  process.exitCode=1;
}
