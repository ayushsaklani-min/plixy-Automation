// Draws frames of a page written by ChatGPT. The page has no address, no internet, no files and no keys.
// Reads one request as JSON: browser, home, html, assets {name: data address}, times, out, scale, first, seconds.
// With tape, the 3D worlds are written there as numbers instead of drawing pictures. With film, the finished pictures of them, one list for each time, are put in their place.
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
const ask=JSON.parse(fs.readFileSync(0,'utf8')),read=name=>fs.readFileSync(path.join(import.meta.dirname,name),'utf8');
const deep=ask.html.includes('SPACE')?['--use-gl=angle','--use-angle=d3d11','--enable-gpu','--ignore-gpu-blocklist']:[];    // 3D is twice as fast on the graphics card.
const kit=read('kit.js')+(deep.length?read('space.js'):'');    // The 3D world only where it is used.
const env={SystemRoot:process.env.SystemRoot,TEMP:ask.home,TMP:ask.home,USERPROFILE:ask.home,LOCALAPPDATA:ask.home,APPDATA:ask.home};
const browser=spawn(ask.browser,[...deep,'--remote-debugging-pipe','--user-data-dir='+ask.home,'--no-first-run','--no-default-browser-check','--disable-extensions','--disable-background-networking',
  '--disable-component-update','--disable-sync','--disable-default-apps','--block-new-web-contents','--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=127.0.0.1:9','--proxy-bypass-list=<-loopback>',
  '--force-webrtc-ip-handling-policy=disable_non_proxied_udp','--force-color-profile=srgb','--hide-scrollbars','--mute-audio'],{env,stdio:['ignore','ignore','ignore','pipe','pipe'],windowsHide:true});
let over=false;
const end=async answer=>{if(over)return;over=true;const gone=new Promise(done=>browser.once('exit',done));try{browser.stdio[3].write(JSON.stringify({id:999999,method:'Browser.close'})+'\0')}catch{}
  await Promise.race([gone,new Promise(done=>setTimeout(done,1500))]);browser.kill();fs.writeSync(1,'\n'+JSON.stringify(answer)+'\n');process.exit(0)};
setTimeout(()=>end({problem:'It took too long to draw'}),ask.seconds*1000);
browser.on('error',()=>end({problem:'The browser did not start'}));browser.on('exit',()=>end({problem:'The browser stopped'}));
let number=0,rest='',session;const waiting=new Map(),errors=[];
browser.stdio[4].setEncoding('utf8').on('data',data=>{rest+=data;let i;while((i=rest.indexOf('\0'))>=0){const m=JSON.parse(rest.slice(0,i));rest=rest.slice(i+1);
  if(m.id&&waiting.has(m.id)){const [good,bad]=waiting.get(m.id);waiting.delete(m.id);m.error?bad(new Error(m.error.message)):good(m.result)}
  else if(m.method==='Runtime.exceptionThrown'){const e=m.params.exceptionDetails;errors.push(String(e.exception?.description||e.text).slice(0,300))}
  else if(m.method==='Log.entryAdded'&&m.params.entry.level==='error')errors.push(m.params.entry.text.slice(0,200))}});
const go=(method,params={})=>new Promise((good,bad)=>{waiting.set(++number,[good,bad]);browser.stdio[3].write(JSON.stringify({id:number,method,params,...(session?{sessionId:session}:{})})+'\0')});
const run=async(expression,ms=8000)=>{const r=await go('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,timeout:ms});if(r.exceptionDetails)throw new Error(String(r.exceptionDetails.exception?.description||r.exceptionDetails.text).slice(0,400));return r.result.value};
const policy="default-src 'none';script-src 'unsafe-inline';style-src 'unsafe-inline';img-src data: blob:;font-src data:";
// Remembers which words are written on a canvas, so our own code can compare them with the script.
const watch=`window.SEEN=new Set();window.SIZES={};window.OWN={};window.SAID=new Set();window.SAYING=0;for(const n of ['fillText','strokeText']){const old=CanvasRenderingContext2D.prototype[n];CanvasRenderingContext2D.prototype[n]=function(s,...a){if(this.globalAlpha>.05){SEEN.add(String(s));const m=this.getTransform(),h=(parseFloat((/([\\d.]+)px/.exec(this.font)||[])[1])||10)*Math.sqrt(Math.abs(m.a*m.d-m.b*m.c));if(String(s).trim()){SIZES[s]=Math.max(SIZES[s]||0,Math.round(h));if(SAYING)SAID.add(String(s));else OWN[s]=Math.max(OWN[s]||0,Math.round(h))}}return old.call(this,s,...a)}}`;
try{
  const {targetId}=await go('Target.createTarget',{url:'about:blank'});
  session=(await go('Target.attachToTarget',{targetId,flatten:true})).sessionId;
  for(const domain of ['Runtime','Log','Page','Network'])await go(domain+'.enable');
  await go('Network.setBlockedURLs',{urls:['http://*','https://*','ws://*','wss://*','file://*','ftp://*']});
  await go('Emulation.setDeviceMetricsOverride',{width:1080,height:1920,deviceScaleFactor:ask.scale,mobile:false});
  const frame=(await go('Page.getFrameTree')).frameTree.frame.id;
  await go('Page.setDocumentContent',{frameId:frame,html:`<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><style>html,body{margin:0;width:1080px;height:1920px;overflow:hidden;background:#000}</style><script>${watch}${kit}
window.IMG={};window.LOOKS={};window.DATA={};window.READY=Promise.all(Object.entries(${JSON.stringify(ask.assets)}).map(([name,address])=>{if(address.startsWith('data:application/')){DATA[name]=new Float32Array(Uint8Array.from(atob(address.split(',')[1]),x=>x.charCodeAt(0)).buffer);return 0}const i=new Image();i.src=address;(name.startsWith('prop_')?LOOKS:IMG)[name]=i;return i.decode()}));</script></head><body>${ask.html}</body></html>`});
  await run('READY.then(()=>document.fonts.ready).then(()=>1)',15000);
  if(await run('typeof window.frame')!=='function')throw new Error('window.frame is missing. '+errors.join(' | '));
  const words=[],sizes=[],own=[],said=[];
  const plain=id=>/^[a-z0-9]{1,40}$/.test(id);    // The page never chooses where a file goes.
  for(const [n,t] of ask.times.entries()){
    if(ask.film)await run(`(async()=>{window.FILM={at:0,shots:await Promise.all(${JSON.stringify(ask.film[n].map(file=>`data:image/${file.endsWith('png')?'png':'jpeg'};base64,`+fs.readFileSync(file,'base64')))}.map(async a=>{const i=new Image();i.src=a;await i.decode();return i}))};return 1})()`,15000);
    if(ask.tape){
      await run(`(async()=>{window.TAPE={shows:[],shapes:{},pictures:{}};await window.frame(${t});return 1})()`,15000);
      const tape=JSON.parse(await run('JSON.stringify(TAPE)',15000));
      fs.writeFileSync(path.join(ask.tape,`tape-${String(n).padStart(4,'0')}.json`),JSON.stringify(tape.shows||[]));
      for(const [id,data] of Object.entries(tape.shapes||{}))if(plain(id))fs.writeFileSync(path.join(ask.tape,`shape-${id}.bin`),Buffer.from(String(data),'base64'));
      for(const [id,data] of Object.entries(tape.pictures||{}))if(plain(id))fs.writeFileSync(path.join(ask.tape,`picture-${id}.png`),Buffer.from(String(data).split(',')[1]||'','base64'));
      continue;
    }
    await run(`(async()=>{SEEN.clear();SIZES={};OWN={};SAID.clear();await window.frame(${t});return 1})()`);
    if(ask.words)words.push(await run('[...SEEN,document.body.innerText].join("\\n").slice(0,2000)'));
    if(ask.words)sizes.push(await run('Object.fromEntries(Object.entries(SIZES).slice(0,80))'));
    if(ask.words)own.push(await run('for(const l of document.body.innerText.split("\\n"))if(l.trim().split(/\\s+/).length>2)OWN[l.trim()]=999;Object.fromEntries(Object.entries(OWN).slice(0,80))')),said.push(await run('[...SAID].join("\\n")'));
    const shot=await go('Page.captureScreenshot',{format:'jpeg',quality:93,optimizeForSpeed:true});
    fs.writeFileSync(path.join(ask.out,String(ask.first+n).padStart(4,'0')+'.jpg'),Buffer.from(shot.data,'base64'));
  }
  await end({frames:ask.times.length,errors:[...new Set(errors)].slice(0,5),words,sizes,own,said});
}catch(problem){await end({problem:(String(problem.message)==='Internal error'?'window.frame never ended':String(problem.message)).slice(0,500),errors:errors.slice(0,5)})}
