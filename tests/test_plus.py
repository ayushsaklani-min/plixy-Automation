import json
import subprocess
import threading
import time
import pytest
from PIL import Image
from crew import codex,plus,signin
from crew.runner import WorkerError
from crew.store import Result


def scripted(monkeypatch,answer='{"ok":true}',problem=None,before=None):
    """Pretend ChatGPT. problem is raised after the request is sent, before raises earlier."""
    seen=[]
    def run(prompt,instructions,sending,seconds,ceiling,pictures=(),web=False):
        if before:
            raise before
        sending()
        seen.append((prompt,instructions,*pictures,*(['searched the web'] if web else [])))
        if problem:
            raise problem
        return answer,1234
    monkeypatch.setattr(signin,'renew',lambda:None)
    monkeypatch.setattr(codex,'run',run)
    return seen


def test_one_request_is_recorded_and_its_answer_read(store,monkeypatch):
    seen=scripted(monkeypatch,'```json\n{"ok":true}\n```')
    number=store.new_card('A')
    assert plus.Plus(store).ask('script',number,'Be brief','Go')=={'ok':True}
    assert seen==[('Go','Be brief')]
    assert [(t['what'],t['card'],t['tokens']) for t in store.rows('SELECT * FROM turns')]==[('script',number,1234)]


def test_a_request_that_was_sent_counts_even_if_it_fails(store,monkeypatch):
    scripted(monkeypatch,problem=codex.Unavailable('Inference failed or was rerouted'))
    with pytest.raises(WorkerError,match='Inference failed'):
        plus.Plus(store).ask('script',None,'','')
    assert store.spent()==1


def test_chat_waits_shorter_and_everything_may_use_the_whole_allowance(store,monkeypatch):
    scripted(monkeypatch)
    limits=[]
    monkeypatch.setattr(codex,'run',lambda prompt,instructions,sending,seconds,ceiling,pictures,web:(sending(),limits.append((seconds,ceiling)),('{}',1))[2])
    for what in ('chat','answer','script'):
        plus.Plus(store).ask(what,None,'','')
    assert limits==[(90,100),(90,100),(240,100)]


def test_a_full_account_is_explained_and_costs_nothing(store,monkeypatch):
    scripted(monkeypatch,before=codex.Full('x'))
    with pytest.raises(WorkerError,match='the ChatGPT allowance is used up. It is back on '):
        plus.Plus(store).ask('chat',None,'','')
    assert not store.rows('SELECT * FROM turns')


def test_only_one_thread_renews_the_sign_in(store,monkeypatch):
    scripted(monkeypatch)
    inside,leave,second=threading.Event(),threading.Event(),threading.Event()
    calls=[]
    def renew():
        calls.append(1)
        (second if len(calls)>1 else inside).set()
        leave.wait(5)
    monkeypatch.setattr(signin,'renew',renew)
    threads=[threading.Thread(target=plus.Plus(store).ask,args=('chat',None,'','')) for _ in range(2)]
    threads[0].start()
    assert inside.wait(5)
    threads[1].start()
    assert not second.wait(.3)
    leave.set()
    for thread in threads:thread.join(5)
    assert len(calls)==2


def test_an_expired_sign_in_costs_nothing_and_says_what_to_do(store,monkeypatch):
    scripted(monkeypatch,before=codex.Expired('x'))
    with pytest.raises(WorkerError,match='SIGN-IN.cmd'):
        plus.Plus(store).ask('script',None,'','')
    assert store.spent()==0


def test_unknown_problems_do_not_show_details(store,monkeypatch):
    scripted(monkeypatch,before=OSError('secret path'))
    with pytest.raises(WorkerError) as problem:
        plus.Plus(store).ask('script',None,'','')
    assert 'secret' not in str(problem.value)


@pytest.mark.parametrize('answer',['Sorry, no','[1]','{"a":'])
def test_answers_in_the_wrong_form_are_refused(store,monkeypatch,answer):
    scripted(monkeypatch,answer)
    with pytest.raises(WorkerError,match='agreed form'):
        plus.Plus(store).ask('script',None,'','')


def test_a_worker_can_bring_its_own_instruction_and_the_director_keeps_its_own(monkeypatch):
    client=codex.Client(None)
    asked=[]
    def request(method,**params):
        asked.append((method,params))
        if method=='turn/start':
            raise codex.Unavailable('stop here')
        return dict(model='m',modelProvider='openai',thread=dict(id='t'))
    monkeypatch.setattr(client,'request',request)
    sent=[]
    for extra in ({},dict(instructions='Scout rules',pictures=['C:/a.jpg'],sending=lambda:sent.append(len(asked)))):
        with pytest.raises(codex.Unavailable):
            client.generate('m','hello',**extra)
    starts=[p['baseInstructions'] for m,p in asked if m=='thread/start']
    assert [p['input'] for m,p in asked if m=='turn/start']==[[dict(type='text',text='hello')],[dict(type='text',text='hello'),dict(type='localImage',path='C:/a.jpg')]]
    assert 'cinematic science editing' in starts[0] and starts[1]=='Scout rules' and sent==[3]


# Renewal runs the real oauth.mjs against a pretend OpenClaw folder.

LIBRARY='''
export async function loginOpenAICodex({onAuth}) { onAuth({url:"https://example.com"}); return FRESH; }
export async function refreshOpenAICodexToken(old) { if (old!=="old-refresh") throw Error("bad"); return FRESH; }
const FRESH={access:"new-access",refresh:"new-refresh",expires:9999999999999,accountId:"ACCOUNT"};
'''
SAVER='''
import fs from "node:fs"; import path from "node:path";
async function writeOAuthCredentials(provider,creds,dir) {
  fs.writeFileSync(path.join(dir,"auth-profiles.json"),JSON.stringify({profiles:{[provider+":default"]:{type:"oauth",provider,...creds}}})); }
export {writeOAuthCredentials as Ct};
'''


@pytest.fixture
def login(tmp_path,monkeypatch):
    """A private profile whose sign-in ends after the given number of hours."""
    root=tmp_path/'openclaw'
    library=root/'node_modules/@mariozechner/pi-ai/dist/utils/oauth/openai-codex.js'
    saver=root/'dist/auth-token-xKTlRWep.js'
    for path in (library,saver):
        path.parent.mkdir(parents=True)
    (root/'package.json').write_text('{"type":"module"}')
    saver.write_text(SAVER)
    base=tmp_path/'profile'
    for name,value in dict(BASE=base,STATE=base/'state',CONFIG=base/'state/openclaw.json',WORK=base/'workspace',CLI=root/'openclaw.mjs').items():
        monkeypatch.setattr(signin,name,value)
    monkeypatch.setattr(signin,'environment',lambda real=signin.environment:real(base))
    monkeypatch.setattr(signin,'prepare',lambda:signin.WORK.mkdir(parents=True,exist_ok=True))
    file=signin.STATE/'agents/main/agent/auth-profiles.json'
    file.parent.mkdir(parents=True)
    def make(hours,account='ACCOUNT'):
        library.write_text(LIBRARY.replace('ACCOUNT',account))
        file.write_text(json.dumps(dict(profiles={'openai-codex:default':dict(type='oauth',provider='openai-codex',access='old-access',
            refresh='old-refresh',expires=int((time.time()+hours*3600)*1000),accountId='ACCOUNT')})))
        return lambda:json.loads(file.read_text())['profiles']['openai-codex:default']['access']
    return make


def test_a_sign_in_about_to_end_is_renewed(login):
    access=login(12)
    signin.renew()
    assert access()=='new-access'


def test_a_fresh_sign_in_is_left_alone(login):
    access=login(100)
    signin.renew()
    assert access()=='old-access'


def test_a_renewal_for_another_account_is_not_saved(login):
    access=login(1,account='SOMEONE-ELSE')
    with pytest.raises(RuntimeError):
        signin.renew()
    assert access()=='old-access'


def test_only_an_ended_sign_in_can_be_replaced(login,monkeypatch):
    monkeypatch.setattr(signin.os,'startfile',lambda url:None)
    monkeypatch.setattr(signin.socket,'socket',lambda:pytest.fail('It tried to sign in'))
    access=login(5)
    with pytest.raises(RuntimeError,match='Existing'):
        signin.oauth('login')
    assert access()=='old-access'


def test_signing_in_again_after_the_old_one_ended(login,monkeypatch):
    class Free:
        __enter__=lambda self:self
        __exit__=lambda self,*_:None
        bind=lambda self,place:None
    monkeypatch.setattr(signin.socket,'socket',Free)
    access=login(-1)
    signin.oauth('login')
    assert access()=='new-access'


def test_a_slow_renewal_does_not_stop_the_request(store,monkeypatch):
    scripted(monkeypatch)
    def slow():
        raise subprocess.TimeoutExpired('node',15)
    monkeypatch.setattr(signin,'renew',slow)
    assert plus.Plus(store).ask('script',None,'','')=={'ok':True}


@pytest.mark.parametrize('answer,expected',[('yes','new-access'),('','old-access')])
def test_signing_in_early_needs_a_clear_yes(login,monkeypatch,answer,expected):
    class Free:
        __enter__=lambda self:self
        __exit__=lambda self,*_:None
        bind=lambda self,place:None
    monkeypatch.setattr(signin.socket,'socket',Free)
    monkeypatch.setattr('builtins.input',lambda question:answer)
    access=login(100)
    signin.sign_in()
    assert access()==expected


def test_a_failed_sign_in_is_explained(login,monkeypatch):
    def fail(mode):
        raise RuntimeError('raw')
    monkeypatch.setattr(signin,'oauth',fail)
    login(-1)
    with pytest.raises(SystemExit,match='open SIGN-IN.cmd again'):
        signin.sign_in()


HOME='C:\\Program Files\\WindowsApps\\OpenAI.Codex_26.1.0.0_x64__2p2nqsd0c76g0'


def installed(monkeypatch,place,on_path=None):
    monkeypatch.setattr(codex.shutil,'which',lambda name:on_path)
    monkeypatch.setattr(codex.subprocess,'run',lambda *a,**k:subprocess.CompletedProcess(a,0,place+'\r\n'))
    monkeypatch.setattr(codex.Path,'is_file',lambda self:True)


def test_codex_is_found_when_it_is_not_on_the_search_path(monkeypatch):
    installed(monkeypatch,HOME)
    assert codex.codex()==HOME+'\\app\\resources\\codex.exe'


def test_codex_on_the_search_path_is_used_as_before(monkeypatch):
    installed(monkeypatch,'',HOME+'\\app\\resources\\codex.exe')
    assert codex.codex()==HOME+'\\app\\resources\\codex.exe'


@pytest.mark.parametrize('place',['','C:\\Temp\\OpenAI.Codex_1_x64__2p2nqsd0c76g0',HOME.replace('2p2nqsd0c76g0','someoneelse'),
    'C:\\Program Files\\WindowsApps\\..\\OpenAI.Codex_1_x64__2p2nqsd0c76g0'])
def test_only_the_installed_store_app_is_used(monkeypatch,place):
    installed(monkeypatch,place)
    with pytest.raises(codex.Unavailable,match='installed Codex app'):
        codex.codex()


def picture(path,size=(90,160)):
    Image.new('RGB',size,'navy').save(path)
    return path


def test_pictures_go_along_with_the_request(store,monkeypatch,tmp_path):
    seen=scripted(monkeypatch)
    files=[picture(tmp_path/'a.jpg'),picture(tmp_path/'b.png')]
    plus.Plus(store).ask('video',None,'Look','Go',files,tmp_path)
    assert seen==[('Go','Look',*map(str,files))]


@pytest.mark.parametrize('kind',['outside','missing','many','large','not a picture','no folder'])
def test_wrong_pictures_are_refused_before_anything_is_spent(store,monkeypatch,tmp_path,kind):
    seen=scripted(monkeypatch)
    folder=tmp_path/'job'
    folder.mkdir()
    good=picture(folder/'a.jpg')
    files=dict(outside=[picture(tmp_path/'b.jpg')],missing=[folder/'none.jpg'],many=[good]*13,large=[folder/'big.jpg'],no_folder=[good]).get(kind.replace(' ','_'),[folder/'text.jpg'])
    (folder/'big.jpg').write_bytes(good.read_bytes()+b'0'*1_000_000)
    (folder/'text.jpg').write_text('secret words')
    with pytest.raises(WorkerError,match='picture') as problem:
        plus.Plus(store).ask('video',None,'Look','Go',files,None if kind=='no folder' else folder)
    assert not seen and not store.rows('SELECT * FROM turns') and str(tmp_path) not in str(problem.value)


def test_a_way_out_of_the_folder_is_refused(store,monkeypatch,tmp_path):
    scripted(monkeypatch)
    (tmp_path/'job').mkdir()
    picture(tmp_path/'b.jpg')
    with pytest.raises(WorkerError,match='picture'):
        plus.Plus(store).ask('video',None,'Look','Go',[tmp_path/'job'/'..'/'b.jpg'],tmp_path/'job')


# Searching the web for sources

def test_the_web_is_searched_only_when_asked():
    closed,opened=(' '.join(codex.command('codex.exe',web)) for web in (False,True))
    assert 'web_search="disabled"' in closed and 'web_search="live"' in opened
    assert closed.replace('disabled','live')==opened and '--disable shell_tool' in opened


def test_a_search_returns_only_good_links(store,monkeypatch):
    good=['https://www.mathsisfun.com/algebra/linear-equations.html','https://example.org/a']
    bad=['http://example.com/a','file:///c:/x','https://127.0.0.1/x','https://localhost/x','https://user:pass@example.com/','https://example.com/'+'x'*200,5,None]
    seen=scripted(monkeypatch,json.dumps(dict(links=[good[0],*bad,good[0],good[1]])))
    number=store.new_card('A')
    assert plus.Plus(store).search(number,('linear equation','slope'))==tuple(good)
    assert json.loads(seen[0][0])==dict(subjects=['linear equation','slope']) and seen[0][-1]=='searched the web'
    assert store.row('SELECT what,card FROM turns')==dict(what='search',card=number) and store.spent()==1


@pytest.mark.parametrize('answer',['{}','{"links":"x"}','{"links":[]}'])
def test_a_search_without_links_finds_nothing(store,monkeypatch,answer):
    scripted(monkeypatch,answer)
    assert plus.Plus(store).search(None,('x',))==()


def test_other_requests_cannot_search(store,monkeypatch):
    seen=scripted(monkeypatch)
    plus.Plus(store).ask('idea',None,'','')
    assert 'searched the web' not in seen[0]


def painted(monkeypatch,names,pictures):
    """Pretend ChatGPT that makes pictures."""
    seen=[]
    def run(prompt,instructions,sending,seconds,ceiling,sent=(),web=False,effort='low',drawn=None):
        sending()
        seen.append((json.loads(prompt),effort,seconds))
        drawn.extend(pictures)
        return json.dumps(dict(made=names)),900
    monkeypatch.setattr(signin,'renew',lambda:None)
    monkeypatch.setattr(codex,'run',run)
    return seen


def paint(color,size=(60,90)):
    import io
    out=io.BytesIO()
    Image.new('RGB',size,color).save(out,'PNG')
    return out.getvalue()


def test_drawings_are_saved_under_the_names_they_were_made_for(store,monkeypatch,tmp_path):
    seen=painted(monkeypatch,['tower','sky'],[paint('red'),paint('blue')])
    found=plus.Plus(store).draw('video',None,'Draw',dict(style='ink'),['sky','tower'],tmp_path)
    assert {name:Image.open(path).convert('RGB').getpixel((5,5)) for name,path in found.items()}==dict(sky=(0,0,255),tower=(255,0,0))
    assert store.spent()==1 and seen[0][0]==dict(style='ink')


def test_drawings_without_clear_names_follow_the_order_they_were_asked_in(store,monkeypatch,tmp_path):
    painted(monkeypatch,['x'],[paint('red'),b'not a picture',paint('blue')])
    assert sorted(plus.Plus(store).draw('video',None,'Draw',{},['a','b','c'],tmp_path))==['a','c']


def test_only_requests_for_drawings_may_draw():
    plain,drawing=codex.command('codex.exe'),codex.command('codex.exe',draw=True)
    assert plain[plain.index('image_generation')-1]=='--disable' and 'image_generation' not in drawing


def test_an_answer_in_another_form_and_one_nobody_can_read(store,monkeypatch,tmp_path):
    scripted(monkeypatch,'=== a')
    assert plus.Plus(store).ask('video',None,'','',folder=tmp_path,read=lambda text:dict(found=text))==dict(found='=== a')
    with pytest.raises(WorkerError,match='agreed form'):
        plus.Plus(store).ask('video',None,'','',folder=tmp_path)
    assert (tmp_path/'unreadable.txt').read_text('utf8')=='=== a'


def test_work_waits_for_the_allowance_and_goes_on_by_itself(store,monkeypatch):
    """A video that runs out of requests is neither stuck nor sent half finished."""
    from crew import runner
    number=store.new_card('A')
    worker={(False,'idea'):runner.Worker(lambda job:plus.Plus(store).ask('idea',number,'','') and Result('idea','Fine'),False)}
    scripted(monkeypatch,before=codex.Full('x',store.clock()+3600))
    assert runner.step(store,worker) is True and runner.step(store,worker) is False
    assert store.card(number)['state']=='thinking' and not store.rows('SELECT * FROM turns')
    assert 'goes on by itself on' in store.row('SELECT text FROM outbox ORDER BY id DESC')['text']
    scripted(monkeypatch)
    now=store.clock()
    monkeypatch.setattr(store,'clock',lambda:now+4000)
    assert runner.step(store,worker) is True and store.card(number)['state']=='idea_review'


def test_existing_profile_preserved(tmp_path,monkeypatch):
    monkeypatch.setattr(signin,"prepare",lambda:None)
    monkeypatch.setattr(signin,"STATE",tmp_path)
    path=tmp_path/"agents/main/agent/auth-profiles.json"
    path.parent.mkdir(parents=True)
    path.write_text("fixture")
    with pytest.raises(RuntimeError,match="Existing"):
        signin.oauth("login")
    assert path.read_text()=="fixture"
