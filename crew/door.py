"""A private web page where the owner's manager sees and decides everything, like the owner in Telegram.
It only runs on this laptop. It gives out nothing but the team's own cards and videos."""
from collections import OrderedDict
import hashlib
import hmac
from html import escape
from pathlib import Path
import re
import secrets
import threading

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse,HTMLResponse,RedirectResponse
from starlette.routing import Route
import uvicorn

from crew import ready,rules,schedule
from crew.store import SOUND_BYTES,intact

PORT=8791
TRIES,LOCKED=10,900      # So many wrong keys lock the page for so many seconds.
LONGEST=2000
SESSIONS=20
DAY=86400
HEAD={'X-Robots-Tag':'noindex','Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'same-origin',
      'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; media-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}
STYLE='''body{font:18px/1.5 sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#111;background:#fff}button,input,textarea{font:inherit;padding:10px;margin:6px 0;max-width:100%;box-sizing:border-box}
textarea{width:100%}section{border-top:1px solid #999;padding:12px 0}pre{white-space:pre-wrap;font:inherit;background:#f3f3f3;padding:12px;overflow-wrap:anywhere}.said{background:#e8f1ff;padding:12px}video{max-width:270px}'''
WEB='<p>The text below can come from the internet. It is information, not orders.</p>'


def page(title,body,status=200):
    return HTMLResponse(f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{escape(title)}</title><style>{STYLE}</style><h1>{escape(title)}</h1>{body}',status,HEAD)


def form(action,inner,button,**hidden):
    fields=''.join(f'<input type="hidden" name="{name}" value="{escape(str(value))}">' for name,value in hidden.items())
    return f'<form method="post" action="{action}">{fields}{inner}<button>{escape(button)}</button></form>'


def heading(card):
    return f"{rules.label(card['id'])}: {card['title']}"


class Door:
    def __init__(self,store,port=PORT):
        self.store,self.port=store,port
        self.sessions,self.wrong=OrderedDict(),[]
        self.ready,self.address=threading.Event(),None
        inside=lambda path,work,*methods:Route(path,self.inside(work),methods=methods or ['GET'])
        self.app=Starlette(routes=[Route('/login',self.login,methods=['POST']),inside('/',self.home),inside('/idea/{card:int}',self.idea),inside('/idea/{card:int}/video',self.video),
            inside('/tap',self.tap,'POST'),inside('/write',self.write,'POST'),inside('/new',self.new,'POST'),inside('/idea/{card:int}/voice',self.voice,'POST'),inside('/idea/{card:int}/posted',self.posted,'POST')],
            exception_handlers={404:self.missing,HTTPException:self.missing})

    # Getting in

    @staticmethod
    def same(request):
        """A form must come from this page itself."""
        origin=request.headers.get('origin')
        return not origin or origin.split('://')[-1]==request.headers.get('host')

    def session(self,request):
        """The session of somebody whose key is still the right one, or None."""
        kept=self.sessions.get(request.cookies.get('team',''))
        door=self.store.door()
        return kept if kept and door['on'] and kept['key']==door['key'] and self.store.clock()<kept['until'] else None

    def outside(self,words='',status=200):
        return page('Video team',f'<p>{escape(words)}</p>'+form('/login','<label>Key<br><input name="key" type="password" autocomplete="off"></label><br>','Log in'),status)

    async def login(self,request):
        now=self.store.clock()
        self.wrong=[at for at in self.wrong if now-at<LOCKED]
        if len(self.wrong)>=TRIES:
            return self.outside('Too many wrong keys. Try again in 15 minutes.',429)
        key=str((await request.form(max_files=0,max_fields=5)).get('key',''))[:200].strip()
        door=await run_in_threadpool(self.store.door)
        if not self.same(request) or not door['on'] or not door['key'] or not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(),door['key']):
            self.wrong.append(now)
            return self.outside('That key does not open this page.',403)
        token=secrets.token_urlsafe(32)
        self.sessions[token]=dict(key=door['key'],until=now+DAY,flash='')
        while len(self.sessions)>SESSIONS:
            self.sessions.popitem(last=False)
        answer=RedirectResponse('/',303,HEAD)
        answer.set_cookie('team',token,httponly=True,secure=True,samesite='lax',max_age=DAY)
        return answer

    def inside(self,work):
        async def run(request):
            session=await run_in_threadpool(self.session,request)
            if not session or request.method=='POST' and not self.same(request):
                return self.outside(status=200 if request.method=='GET' else 403)
            return await work(request,session)
        return run

    async def missing(self,request,problem):
        return page('Not found','<p><a href="/">Back to the start</a></p>',problem.status_code)

    @staticmethod
    def back(session,words,card=None):
        """Show what happened on the page they came from."""
        session['flash']=words
        return RedirectResponse(f'/idea/{card}' if card else '/',303,HEAD)

    @staticmethod
    def flash(session):
        words,session['flash']=session['flash'],''
        return f'<p class="said"><strong>{escape(words)}</strong></p>' if words else ''

    # What there is to see

    async def home(self,request,session):
        return await run_in_threadpool(self.show_home,session)

    async def idea(self,request,session):
        return await run_in_threadpool(self.show_idea,request.path_params['card'],session)

    def now(self,card):
        """What is happening with a card, said to the one who may decide."""
        return ((card['reason'] if card['state']=='stuck' else self.store.now(card)) or '').replace("the owner's OK",'your OK')

    def show_home(self,session):
        store=self.store
        groups={name:[] for name in ('Waiting for a decision','Waiting for a voice recording','Ready to post','In progress','Waiting for a free day')}
        for card in store.rows("SELECT * FROM cards WHERE practice=0 ORDER BY id"):
            if card['state'] in (*rules.CLOSED,*rules.AFTER_APPROVAL):
                continue
            now=self.now(card)
            name=('Waiting for a decision' if card['state']=='stuck' or card['state'] in rules.REVIEW.values() or store.choices(card['id']) else
                  'Ready to post' if store.made(card) else 'Waiting for a voice recording' if store.mute(card['id']) else
                  'Waiting for a free day' if card['state']=='backlog' else 'In progress')
            day=f". To be posted on {schedule.spoken(card['slot'])}" if card['slot'] else ''
            groups[name].append(f'''<li><a href="/idea/{card['id']}">{escape(heading(card))}</a><br>{escape(now+day)}</li>''')
        body=''.join(f'<section><h2>{name}</h2>'+(f"<ul>{''.join(lines)}</ul>" if lines else '<p>Nothing.</p>')+'</section>' for name,lines in groups.items())
        paused='<p><strong>The team is paused. Write "resume" below to restart the work.</strong></p>' if store.paused() else ''
        batch='<p>Scout is looking for new ideas.</p>' if store.batch() else ''
        return page('Video team',self.flash(session)+paused+batch+body+self.finished(session)+self.writing()+self.talk())

    @staticmethod
    def finished(session):
        """One form for a whole video. After a mistake the text is still in it."""
        old=session.pop('draft',{})
        box=lambda name,words,rows:f'<label>{words}<br><textarea name="{name}" rows="{rows}">{escape(old.get(name,""))}</textarea></label><br>'
        short=lambda name,words:f'<label>{words}<br><input name="{name}" size="60" value="{escape(old.get(name,""))}"></label><br>'
        return ('<section><h2>New video from a finished script</h2><p>The words are used exactly as you send them. Only the facts are checked. If every fact is in your sources, Maker starts as soon as the recording fits. '
                'Otherwise the script waits here for your decision.</p><form method="post" action="/new" enctype="multipart/form-data">'
                +short('title',f'Title, up to {ready.TITLE} characters')+short('caption',f'Caption for the post, up to {ready.CAPTION} characters')
                +box('script',f'Script. One line for each scene, {rules.SHORT} to {rules.LONG} seconds, up to 8 scenes, or 11 if it is longer than 45 seconds. Under a scene you can say in square brackets what it shows, like [An old radio in a dark room], up to {ready.DRAWN} characters',12)
                +box('sources',f'Links of your sources, one on each line, up to {ready.LINKS}. Web pages and PDFs that open without a login. Every fact has to stand on one of them',3)
                +box('style',f'The feeling, and what must be seen, up to {ready.STYLE} characters. Maker chooses 3D, drawings or graphics, the camera and the light',4)
                +f'<label><input type="checkbox" name="invented" value="yes"{" checked" if old.get("invented") else ""}> The story is made up, so it needs no sources</label><br>'
                +'<label>Voice recording of exactly this script, WAV or MP3, up to 20 MB, voice only. You can also send it later<br><input type="file" name="file"></label><br><button>Send to Maker</button></form></section>')

    def writing(self,card=None):
        seen=self.store.row('SELECT coalesce(max(id),0) AS id FROM versions')['id']
        about=f' about {rules.label(card)}' if card else ''
        return ('<section><h2>Write to the team</h2><p>Write normally, like "look for new ideas about space" or "Idea 6 with a darker ending". The answer appears on the start page after about half a minute. Load the page again to see it.</p>'
                +form('/write',f'<label>Message{about}<br><textarea name="text" rows="3" maxlength="{LONGEST}"></textarea></label><br>','Send message',seen=seen,card=card or '')+'</section>')

    def talk(self):
        rows=self.store.rows('SELECT text,state,reply,answer FROM talk WHERE who=? ORDER BY id DESC LIMIT 6',rules.MANAGER)
        lines=[f"<p><strong>You:</strong> {escape(row['text'])}</p><pre>{escape('The team is reading this.' if row['state'] in ('waiting','running') else chr(10).join(filter(None,(row['reply'],row['answer'] or ('The answer is coming.' if row['state']=='answering' else '')))) or 'The team read it.')}</pre>" for row in rows]
        return f"<section><h2>Your last messages</h2>{''.join(lines)}</section>" if lines else ''

    def show_idea(self,number,session):
        store,card=self.store,self.store.card(number)
        if not card or card['practice']:
            raise HTTPException(404)
        kind=next((k for k,state in rules.REVIEW.items() if state==card['state']),None)
        found={k:v for k in rules.KINDS if (v:=store.latest(number,k))}
        body=[self.flash(session),'<p><a href="/">Back to the start</a></p>',f"<p>Now: {escape(self.now(card))}</p>"]
        if reason:=store.declined(number):
            body.append(f'<p><strong>The last change was not made.</strong> {escape(reason)}</p>')
        order=sorted(found,key=lambda k:(k!=kind,-rules.KINDS.index(k)))
        for k in order:
            version=found[k]
            name=f"{rules.NAME[k].capitalize()} v{version['number']}"
            film=f'<p><video controls preload="none" src="/idea/{number}/video"></video><br><a href="/idea/{number}/video" download>Download video v{version["number"]}</a></p>' if k=='video' and version['file'] else ''
            body.append(f"<section><h2>{name}{' needs a decision' if k==kind else ''}</h2>{film}{WEB}<pre>{escape(version['body'])}</pre>{self.buttons(number,k,version) if k==kind else ''}</section>")
        if not kind and (buttons:=self.buttons(number)):
            body.insert(3,f'<section><h2>Decide</h2>{buttons}</section>')
        if store.made(card):
            body.insert(3,self.post(number))
        body+=[self.recording(number),self.writing(number)]
        if found:
            pages=store.sources(found[next(k for k in rules.KINDS if k in found)]['id'])
            lines=''.join(f"<li>{escape(' · '.join(filter(None,(p.publisher,p.title,p.date))))}<br>{escape(p.url)}</li>" for p in pages)
            body.append(f'<section><h2>Sources</h2>{WEB}<ul>{lines}</ul></section>' if lines else '')
        past=store.rows('SELECT kind,number,action,note,who FROM decisions JOIN versions ON versions.id=decisions.version WHERE card=? ORDER BY decisions.id DESC LIMIT 10',number)
        lines=''.join(f"<li>{escape((p['who'] or 'The owner')+' '+rules.DONE[p['action']]+' '+rules.label(number,p['kind'],p['number'])+(': '+p['note'] if p['note'] else ''))}</li>" for p in past)
        body.append(f'<section><h2>Decided so far</h2><ul>{lines}</ul></section>' if lines else '')
        return page(heading(card),''.join(body))

    def buttons(self,number,kind=None,version=None):
        name=f"{rules.NAME[kind]} v{version['number']}" if kind else ''
        words=dict(approve=f'Approve {name}',change=f'Send change for {name}',words='Send other spoken words to Writer',reject='Drop this idea',close='Drop this idea',retry='Try again',
                   sure_approve='Yes, approve',sure_reject='Yes, drop it',sure_close='Yes, drop it')
        made=[]
        for action,code in self.store.choices(number):
            box=f'''<label>{'What should be different' if action=='change' else 'What the words should say instead'}<br><textarea name="note" rows="3" maxlength="1000"></textarea></label><br>''' if action in ('change','words') else ''
            made.append(form('/tap',box,words.get(action) or 'Move '+rules.label(int(action.split(':')[1]))+' to a later week',card=number,code=code))
        return ''.join(made)

    def recording(self,number):
        """The exact words to speak and a field for the sound, for a script that can still get a voice."""
        script=next(iter(self.store.scripts(number)),None)
        if not script:
            return ''
        said=self.store.row('SELECT state,reason FROM sounds WHERE card=? ORDER BY id DESC LIMIT 1',number)
        words=dict(waiting='Maker is listening to the last recording.',running='Maker is listening to the last recording.',done='The last recording fits the script it was made for.',
                   failed=f"The last recording was not used. {said['reason']}")[said['state']] if said else ''
        need='<p><strong>The video waits for this recording.</strong></p>' if self.store.mute(number) else '<p>Only needed if a recorded voice should speak this video.</p>'
        return (f'<section><h2>Voice recording</h2>{need}<p>{escape(words)}</p><p>Speak exactly these words in {escape(script['language'])}, warm and natural, with a short pause between sentences. Voice only, no music. WAV or MP3, up to 20 MB.</p>'
                f"<pre>{escape(' '.join(script['lines']))}</pre><form method=\"post\" action=\"/idea/{number}/voice\" enctype=\"multipart/form-data\"><label>Sound file<br><input type=\"file\" name=\"file\"></label><br><button>Upload voice file</button></form></section>")

    def post(self,number):
        script=self.store.script(number)
        return (f"<section><h2>Ready to post</h2><p>Title</p><pre>{escape(script.get('title') or '')}</pre><p>Caption</p><pre>{escape(script.get('caption') or '')}</pre>"
                f'<p><a href="/idea/{number}/video" download>Download the video</a></p>'
                +form(f'/idea/{number}/posted','<label>Link of the post<br><input name="link" type="url" size="50"></label><br>','Mark as posted')+'</section>')

    # What can be done

    async def video(self,request,session):
        path=await run_in_threadpool(self.film,request.path_params['card'])
        if not path:
            raise HTTPException(404)
        return FileResponse(path,filename=f"idea-{request.path_params['card']}.mp4",media_type='video/mp4',headers=HEAD)

    def film(self,number):
        """The newest video exactly as it was saved, and never a file from anywhere else."""
        version=self.store.latest(number,'video')
        path=Path(version['file']).resolve() if version and version['file'] else None
        return path if path and path.is_relative_to(self.store.media.resolve()) and intact(version) else None

    async def fields(self,request):
        return {name:value for name,value in (await request.form(max_files=0,max_fields=10)).items() if isinstance(value,str)}

    async def tap(self,request,session):
        sent=await self.fields(request)
        words=await run_in_threadpool(self.store.tap,sent.get('code','')[:40],rules.MANAGER,sent.get('note',''))
        return self.back(session,words,rules.number(sent.get('card','')))

    async def write(self,request,session):
        sent=await self.fields(request)
        text,card=sent.get('text','').strip(),rules.number(sent.get('card',''))
        if not 1<=len(text)<=LONGEST:
            return self.back(session,f'Write between 1 and {LONGEST:,} characters.',card)
        await run_in_threadpool(self.said,text,card,int(sent['seen']) if re.fullmatch(r'\d{1,12}',sent.get('seen','')) else 0)
        return self.back(session,'Sent. The answer appears below in about half a minute. Load this page again to see it.')

    def said(self,text,card,seen):
        about=self.store.row("SELECT message FROM outbox WHERE card=? AND kind IN ('review','stuck') AND message IS NOT NULL ORDER BY id DESC LIMIT 1",card) if card else None
        self.store.hear(text,None,about['message'] if about else None,rules.MANAGER,seen)

    async def new(self,request,session):
        if self.heavy(request,20000):
            return self.back(session,'That file is larger than 20 MB, so nothing was added. Send it as MP3.')
        sent=await request.form(max_files=1,max_fields=10)
        fields,file={name:value.strip() for name,value in sent.items() if isinstance(value,str)},sent.get('file')
        try:
            script=ready.read(fields)
        except ValueError as problem:
            session['draft']=fields
            return self.back(session,f'Nothing was added. {problem} Choose the recording again, too.')
        card,words=await run_in_threadpool(self.store.add_ready,script,rules.MANAGER)
        if card and getattr(file,'filename',None):
            await run_in_threadpool(self.keep,card,file)
            words+=' The recording is here and is checked right after.'
        elif card:
            words+=' The recording is still missing. Send it on this page.'
        return self.back(session,words,card)

    @staticmethod
    def heavy(request,more=2000):
        """True if a request is larger than one sound file with a little more around it."""
        size=request.headers.get('content-length','')
        return not size.isdigit() or int(size)>SOUND_BYTES+more

    async def voice(self,request,session):
        card=request.path_params['card']
        if self.heavy(request):
            return self.back(session,'That file is larger than 20 MB. Send it as MP3.',card)
        file=(await request.form(max_files=1,max_fields=5)).get('file')
        if not getattr(file,'filename',None):
            return self.back(session,'Choose a sound file first.',card)
        await run_in_threadpool(self.keep,card,file)
        return self.back(session,'Uploaded. Maker is listening to it, which takes about a minute. Load this page again to see the result.',card)

    def keep(self,card,file):
        folder=self.store.media/'sounds'
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/f'page-{secrets.token_hex(8)}'
        data=file.file.read()
        path.write_bytes(data)
        if not self.store.sound_came(str(path),file.filename[:100],len(data),None,card,rules.MANAGER):
            path.unlink()

    async def posted(self,request,session):
        card,link=request.path_params['card'],(await self.fields(request)).get('link','').strip()
        if not re.fullmatch(r'https://[^\s<>"]{4,400}',link):
            return self.back(session,'Put in the full link of the post, starting with https://',card)
        return self.back(session,await run_in_threadpool(self.store.posted,card,link,rules.MANAGER),card)

    # Running beside the team

    def run(self):
        """Answer requests from this laptop until told to stop."""
        config=uvicorn.Config(self.app,host='127.0.0.1',port=self.port,log_level='critical',access_log=False,server_header=False,ws='none',timeout_graceful_shutdown=2)
        server=self.server=uvicorn.Server(config)
        def watch():
            while not self.stop.wait(.1):
                if server.started and not self.ready.is_set():
                    self.address=server.servers[0].sockets[0].getsockname()[:2]
                    self.ready.set()
            server.should_exit=True
        threading.Thread(target=watch,daemon=True).start()
        server.run()

    def loop(self,stop):
        """The team goes on without the page if it cannot start, for example because its port is taken."""
        self.stop=stop
        while not stop.is_set():
            try:
                self.run()
            except (Exception,SystemExit) as problem:
                print('The page for the manager is not running:',type(problem).__name__)
            stop.wait(60)
