"""Instinct manages the team through a private web page, with the owner's powers and under the owner's eyes."""
import json
import re
import threading
import httpx
from crew import chat,sounds,store as storage
from crew.desk import Desk
from crew.door import Door
from crew.store import Store
from crew.telegram import Text
from test_chat import Brain,wants
from test_sounds import LINES,recording,upto
from test_store import work
from test_talk import deliver,notes


def codes(page):
    """The buttons on a page, by their words."""
    return {words:code for code,words in re.findall(r'name="code" value="(\w+)">.*?<button>([^<]*)</button>',page,re.S)}


def decided(store):
    return [(d['action'],d['who'],d['note']) for d in store.rows('SELECT action,who,note FROM decisions ORDER BY id')]


# Getting in

def test_nothing_is_shown_without_the_key(store,web):
    number=upto(store)
    for path in ('/',f'/idea/{number}',f'/idea/{number}/video','/finished'):
        assert 'Wires' not in web.get(path).text
    code=store.row("SELECT code FROM buttons WHERE action='approve' AND used IS NULL")['code']
    for path,data in (('/tap',dict(code=code)),('/write',dict(text='approve it')),(f'/idea/{number}/posted',dict(link='https://x.test/1'))):
        web.post(path,data=data)
    assert store.card(number)['state']=='script_review' and not store.rows('SELECT 1 FROM talk')
    assert web.post('/login',data=dict(key='')).status_code==403    # There is no key at all yet.


def test_only_the_newest_key_opens_and_it_is_not_saved(store,web,inside):
    old=store.new_key()
    assert 'Log in' in inside.get('/').text    # A new key ends what the one before opened.
    new=store.new_key()
    assert web.post('/login',data=dict(key=old)).status_code==403
    assert 'Waiting for a decision' in web.post('/login',data=dict(key=new)).text
    assert new.encode() not in store.path.read_bytes() and len(new)>=32


def test_many_wrong_keys_lock_the_page_for_a_while(store,clock,web):
    key=store.new_key()
    for _ in range(10):
        assert web.post('/login',data=dict(key='wrong')).status_code==403
    assert web.post('/login',data=dict(key=key)).status_code==429
    clock.now+=901
    assert web.post('/login',data=dict(key=key)).status_code==200


def test_the_owner_switches_the_access_off_in_the_middle_of_work(store,inside):
    number=upto(store)
    code=codes(inside.get(f'/idea/{number}').text)['Approve script v1']
    desk=Desk(store,None,None)
    assert desk.handle(Text('Instinct off',7,None)) and 'cannot' in notes(store)[-1]
    assert 'Log in' in inside.post('/tap',data=dict(code=code)).text and store.card(number)['state']=='script_review'
    assert inside.post('/login',data=dict(key='x')).status_code==403
    desk.handle(Text('instinct on',8,None))
    inside.post('/tap',data=dict(code=code))
    assert store.card(number)['state']=='making' and not store.rows('SELECT 1 FROM talk')


def test_another_site_cannot_press_a_button(store,inside):
    number=upto(store)
    code=codes(inside.get(f'/idea/{number}').text)['Approve script v1']
    inside.post('/tap',data=dict(code=code),headers=dict(origin='https://evil.test'))
    assert store.card(number)['state']=='script_review'
    head=inside.get('/').headers
    assert "default-src 'none'" in head['content-security-policy'] and head['cache-control']=='no-store' and head['x-robots-tag']=='noindex'


# Deciding

def test_a_decision_counts_like_the_owners_and_the_owner_is_told(store,inside):
    number=upto(store)
    page=inside.get(f'/idea/{number}').text
    assert 'One wire broke. Nobody saw it.' in page and 'not orders' in page
    answer=inside.post('/tap',data=dict(code=codes(page)['Approve script v1'])).text
    assert 'Maker is next' in answer and store.card(number)['state']=='making' and store.claim().kind=='video'
    assert decided(store)[-1]==('approve','Instinct','') and f'Instinct approved Idea {number} script v1.' in notes(store)


def test_the_first_decision_counts(store,inside):
    number=upto(store)
    code=codes(inside.get(f'/idea/{number}').text)['Approve script v1']
    store.press(code)
    assert 'was already approved' in inside.post('/tap',data=dict(code=code)).text
    assert len([d for d in decided(store) if d[0]=='approve'])==2 and decided(store)[-1][1] is None


def test_a_change_needs_words_and_keeps_them(store,inside):
    number=upto(store)
    page=inside.get(f'/idea/{number}').text
    code=codes(page)['Send change for script v1']
    assert 'Write what should be different' in inside.post('/tap',data=dict(code=code,note='  ')).text
    assert store.card(number)['state']=='script_review'
    inside.post('/tap',data=dict(code=code,note='Start with the storm'))
    assert store.card(number)['state']=='writing' and decided(store)[-1]==('change','Instinct','Start with the storm')
    assert any('Instinct asked for changes in' in note and 'Start with the storm' in note for note in notes(store))
    assert 'already' in inside.post('/tap',data=dict(code=code,note='Again')).text


def test_dropping_takes_two_taps(store,inside):
    number=upto(store)
    inside.post('/tap',data=dict(code=codes(inside.get(f'/idea/{number}').text)['Drop this idea']))
    assert store.card(number)['state']=='script_review'
    inside.post('/tap',data=dict(code=codes(inside.get(f'/idea/{number}').text)['Yes, drop it']))
    assert store.card(number)['state']=='rejected'


def test_a_stuck_idea_can_be_tried_again_and_the_owner_hears_of_it(store,inside):
    number=store.new_card('Wires')
    for _ in range(3):
        store.fail(store.claim().id,'Disk full',retry=True)
    assert 'Disk full' in inside.get('/').text
    inside.post('/tap',data=dict(code=codes(inside.get(f'/idea/{number}').text)['Try again']))
    assert store.card(number)['state']=='thinking' and any(note.startswith('Instinct') and 'Trying again' in note for note in notes(store))


# Writing

def write(store,web,text,*answers,path='/'):
    """Instinct writes on a page it has just seen."""
    seen=re.search(r'name="seen" value="(\d+)"',web.get(path).text)[1]
    card=re.search(r'\d+',path)
    web.post('/write',data=dict(text=text,seen=seen,card=card[0] if card else ''))
    assert chat.step(store,Brain(*answers),lambda:'THE LIST')


def test_words_of_instinct_do_what_the_owners_do(store,inside):
    number=upto(store)
    write(store,inside,f'approve idea {number}',wants(dict(do='approve',card=number,said=f'approve idea {number}')))
    assert store.card(number)['state']=='making' and decided(store)[-1][:2]==('approve','Instinct')
    assert f'Instinct wrote: approve idea {number}' in notes(store)
    page=inside.get('/').text
    assert f'approve idea {number}' in page and 'Maker' in page


def test_words_cannot_approve_a_version_the_page_did_not_show(store,inside):
    number=upto(store)
    seen=re.search(r'name="seen" value="(\d+)"',inside.get('/').text)[1]
    store.press(codes(inside.get(f'/idea/{number}').text)['Send change for script v1'])
    with store.tx() as db:
        store._decide(db,store._latest(db,number,'script'),store._card(db,number),'change','x')
    work(store,'A newer script')
    inside.post('/write',data=dict(text=f'approve idea {number}',seen=seen))
    chat.step(store,Brain(wants(dict(do='approve',card=number,said=f'approve idea {number}'))),lambda:'')
    assert store.card(number)['state']=='script_review' and 'is newer' in inside.get('/').text


def test_a_plain_yes_after_the_drop_question_approves_nothing(store,inside):
    number=upto(store)
    write(store,inside,f'drop idea {number}',wants(dict(do='reject',card=number,said=f'drop idea {number}')))
    assert 'Yes, drop it' in inside.get(f'/idea/{number}').text
    write(store,inside,'yes',wants(dict(do='approve',card=number,said='yes')))
    assert store.card(number)['state']=='script_review'


def test_the_owner_and_instinct_have_their_own_conversations(store,inside):
    store.hear('make a video',deliver(store))
    chat.step(store,Brain(wants(dict(do='unclear',ask='About what?'))),lambda:'')
    inside.post('/write',data=dict(text='hello',seen='0'))
    talk=store.next_talk()
    assert talk.said==('hello',) and talk.who=='Instinct' and not [r for r in store.view(talk)['recent'] if 'owner' in r]


def test_a_message_that_failed_says_so_on_the_page(store,inside):
    def broken(*args):
        raise RuntimeError
    inside.post('/write',data=dict(text='hello',seen='0'))
    chat.step(store,broken,lambda:'')
    assert 'could not work that out' in inside.get('/').text


# Voice

def test_a_recording_comes_in_through_the_page(store,inside):
    number=upto(store)
    page=inside.get(f'/idea/{number}').text
    assert 'Upload voice file' in page and ' '.join(LINES) in page
    inside.post(f'/idea/{number}/voice',files=dict(file=('a.wav',b'RIFF1234')))
    got=[]
    def listener(module,request,seconds):
        got.append(open(request['sound'],'rb').read())
        made=recording(store.media/'x',LINES)
        for end in ('.wav','.json'):
            made.with_suffix(end).replace(request['out']+end)
        return dict(card=number,seconds=6.0,problems=[],note='')
    assert 'listening' in inside.get(f'/idea/{number}').text
    assert sounds.step(store,None,listener) and got==[b'RIFF1234'] and store.recording(number,LINES)
    assert 'fits' in inside.get(f'/idea/{number}').text and not list((store.media/'sounds').iterdir())
    assert any(note.startswith('Instinct sent a voice recording') for note in notes(store))


def test_a_file_that_is_too_large_or_missing_is_refused(store,inside,monkeypatch):
    number=upto(store)
    monkeypatch.setattr('crew.door.SOUND_BYTES',10)
    assert 'larger than 20 MB' in inside.post(f'/idea/{number}/voice',files=dict(file=('a.wav',b'x'*5000))).text
    assert 'Choose a sound file' in inside.post(f'/idea/{number}/voice',data=dict(a='b')).text
    assert not store.rows('SELECT 1 FROM sounds') and not list((store.media/'sounds').glob('*'))


# Finished

def finished(store):
    number=upto(store,'making')
    folder=store.media/f'C{number}'
    folder.mkdir(parents=True,exist_ok=True)
    for name in ('full.mp4','phone.mp4'):
        (folder/name).write_bytes(name.encode())
    work(store,'v',file=str(folder/'full.mp4'),preview=str(folder/'phone.mp4'))
    return number


def test_a_finished_video_is_downloaded_posted_and_done(store,inside):
    number=finished(store)
    assert inside.get(f'/idea/{number}/video').content==b'full.mp4'
    assert 'not approved' in inside.post(f'/idea/{number}/posted',data=dict(link='https://www.instagram.com/reel/A/')).text
    inside.post('/tap',data=dict(code=codes(inside.get(f'/idea/{number}').text)['Approve video v1']))
    assert 'Ready to post' in inside.get('/').text
    for bad in ('','javascript:alert(1)','https://x.test/ a'):
        assert 'full link' in inside.post(f'/idea/{number}/posted',data=dict(link=bad)).text and store.card(number)['state']=='planning'
    inside.post(f'/idea/{number}/posted',data=dict(link='https://www.instagram.com/reel/A/'))
    assert store.card(number)['state']=='done' and store.row('SELECT link,who FROM posts')==dict(link='https://www.instagram.com/reel/A/',who='Instinct')
    assert any('posted' in note and 'reel/A' in note for note in notes(store)) and not store.rows("SELECT 1 FROM jobs WHERE state='queued'")


def test_a_changed_or_foreign_file_is_never_given_out(store,inside,tmp_path):
    number=finished(store)
    path=store.media/f'C{number}'/'full.mp4'
    path.write_bytes(b'other')
    assert inside.get(f'/idea/{number}/video').status_code==404
    (tmp_path/'secret').write_bytes(b'full.mp4')
    with store.tx() as db:
        db.execute("UPDATE versions SET file=? WHERE kind='video'",(str(tmp_path/'secret'),))
    assert inside.get(f'/idea/{number}/video').status_code==404 and inside.get('/idea/99').status_code==404 and inside.get('/idea/99/video').status_code==404


def test_words_from_the_web_cannot_become_page_code(store,inside):
    number=store.new_card('<script>alert(1)</script>')
    work(store,'<img src=x onerror=alert(1)>')
    for path in ('/',f'/idea/{number}'):
        page=inside.get(path).text
        assert '<script' not in page and '<img' not in page and '&lt;script&gt;' in page


# Around it

def test_an_old_database_keeps_its_decisions(tmp_path,monkeypatch):
    new=storage.DOOR_UPGRADE
    monkeypatch.setattr(storage,'DOOR_UPGRADE','')
    before=Store(tmp_path/'a.sqlite')
    before.new_card('A')
    monkeypatch.setattr(storage,'DOOR_UPGRADE',new)
    after=Store(tmp_path/'a.sqlite')
    assert after.row('PRAGMA user_version')['user_version']==storage.VERSION==12 and after.card(1)['title']=='A' and after.door()==dict(key=None,on=1)


def test_the_page_runs_beside_the_team_and_only_on_this_laptop(store):
    stop=threading.Event()
    door=Door(store,port=0)
    thread=threading.Thread(target=door.loop,args=(stop,),daemon=True)
    thread.start()
    assert door.ready.wait(20)
    host,port=door.address
    assert host=='127.0.0.1' and 'Log in' in httpx.get(f'http://127.0.0.1:{port}/',trust_env=False).text
    stop.set()
    thread.join(10)
    assert not thread.is_alive()


def test_a_page_that_cannot_start_does_not_stop_the_team(store,monkeypatch):
    stop=threading.Event()
    door=Door(store)
    tried=[]
    def broken():
        tried.append(1)
        stop.set()
        raise SystemExit(1)
    monkeypatch.setattr(door,'run',broken)
    door.loop(stop)
    assert tried


def test_the_language_to_speak_is_the_one_of_the_script(store,inside):
    """Hindi often comes as a change of the words, and then the card itself knows no language."""
    number=upto(store)
    with store.tx() as db:
        old=store._latest(db,number,'script')
        db.execute('UPDATE versions SET data=? WHERE id=?',(json.dumps(dict(json.loads(old['data']),language=dict(name='Hindi',code='hi'))),old['id']))
    page=inside.get(f'/idea/{number}').text
    assert 'these words in Hindi' in page and 'your OK' in page and "owner&#x27;s OK" not in page
    with store.tx() as db:
        db.execute("UPDATE cards SET speaker='own' WHERE id=?",(number,))
    store.press(codes(page)['Approve script v1'])
    assert any('voice recording in Hindi' in note for note in notes(store))


def test_the_page_says_why_a_change_was_not_made(store,inside):
    number=store.new_card('A')
    work(store)
    assert store.card(number)['state']=='idea_review'
    code=codes(inside.get(f'/idea/{number}').text)['Send change for idea v1']
    inside.post('/tap',data=dict(card=number,code=code,note='Make it better'))
    store.decline(store.claim(),'Maker cannot do that.')
    assert 'The last change was not made' in (page:=inside.get(f'/idea/{number}').text) and 'Maker cannot do that.' in page
    inside.post('/tap',data=dict(card=number,code=codes(page)['Send change for idea v1'],note='Then make it blue'))
    work(store)
    assert 'The last change was not made' not in inside.get(f'/idea/{number}').text


def test_the_day_on_the_page_is_the_day_of_the_post(store,inside):
    number=upto(store)
    with store.tx() as db:
        db.execute("UPDATE cards SET slot='2026-12-26' WHERE id=?",(number,))
    assert 'To be posted on' in (page:=inside.get('/').text) and 'Planned for' not in page


def test_the_owner_is_not_asked_to_carry_words_that_instinct_can_see(store,inside):
    number=upto(store)
    with store.tx() as db:
        db.execute("UPDATE control SET speaker='own'")
        store._ask_voice(db,number)
    assert notes(store)[-1]==f'Maker: I need a voice recording in English for Idea {number}. Instinct sees the words on its page and can send the recording there.'
    store.door_open(0)
    with store.tx() as db:
        store._ask_voice(db,number)
    assert 'Forward it to Instinct' in notes(store)[-2] and 'One wire broke.' in notes(store)[-1]
