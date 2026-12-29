import subprocess
import sys
import threading
import pytest
from crew import __main__ as app
from crew import store as storage
from crew.store import Store
from crew.telegram import Offline,Refused,Text
from test_store import work


class Line:
    """A scripted Telegram: each item is a batch of updates or a problem."""
    def __init__(self,stop,*script):
        self.stop=stop
        self.script=list(script)
        self.offsets=[]

    def poll(self,offset):
        self.offsets.append(offset)
        if not self.script:
            self.stop.set()
            return []
        item=self.script.pop(0)
        if isinstance(item,Exception):
            raise item
        return [dict(update_id=n) for n in item]

    def read(self,update):
        return Text(str(update['update_id']),None)


class Desk:
    def __init__(self,answers=()):
        self.handled=[]
        self.answers=dict(answers)

    def flush(self):pass
    def handle(self,event):
        self.handled.append(event.text)
        answer=self.answers.get(event.text,True)
        if isinstance(answer,Exception):
            raise answer
        return answer


def run(store,script,answers=(),alive=lambda:True,trusted=lambda:True):
    stop=threading.Event()
    stop.wait=lambda seconds:None
    line,desk,reports=Line(stop,*script),Desk(answers),[]
    reason=app.serve(line,store,desk,stop,reports.append,alive,trusted)
    return reason,line,desk,reports


def test_waiting_cards_start_by_themselves(store,monkeypatch):
    calls=[]
    monkeypatch.setattr(store,'plan',lambda:calls.append('plan'))
    run(store,[[]])
    assert calls==['plan']*2


def test_every_kind_of_work_has_the_right_worker(store):
    workers=app.team(store,None)
    assert {key for key,worker in workers.items() if not worker.local}=={(False,'idea'),(False,'script'),(False,'video'),'batch'}
    assert [key for key,worker in workers.items() if worker.careful]==[(False,'video')]
    assert {key for key in workers if key!='batch' and key[0]}=={(True,kind) for kind in ('idea','script','video','post')}


def test_updates_are_confirmed_then_forgotten(store):
    reason,line,desk,_=run(store,[[5,6],[],[2]])
    assert desk.handled==['5','6','2'] and line.offsets==[0,7,0,3] and reason=='Stopped.'


def test_offline_recovers(store):
    _,_,desk,reports=run(store,[Offline(),[1]])
    assert reports[:2]==['offline','polling'] and desk.handled==['1']


def test_one_bad_message_does_not_stop_the_team(store):
    _,_,desk,_=run(store,[[1,2]],{'1':RuntimeError('x')})
    assert desk.handled==['1','2']
    assert 'Nothing was approved' in store.row('SELECT * FROM outbox')['text']


@pytest.mark.parametrize('options,reason',[
    (dict(script=[Refused('Conflict: terminated by other getUpdates request')]),'Conflict'),
    (dict(script=[[1]],answers={'1':False}),'Unpaired'),
    (dict(script=[],alive=lambda:False),'work loop'),
    (dict(script=[],trusted=lambda:False),'pairing was removed')])
def test_reasons_to_stop(store,options,reason):
    assert reason in run(store,**options)[0]


def test_backups_are_made_and_limited(tmp_path):
    for _ in range(17):
        app.open_store(tmp_path)
    assert len(list((tmp_path/'backups').glob('*.sqlite')))==14


def test_backup_can_be_opened(tmp_path):
    app.open_store(tmp_path).new_card('Keep me')
    app.open_store(tmp_path)
    copy=next((tmp_path/'backups').glob('*.sqlite'))
    assert Store(copy).card(1)['title']=='Keep me'


def test_damaged_database_is_refused_and_left_alone(tmp_path):
    app.open_store(tmp_path)
    app.open_store(tmp_path)
    path=tmp_path/'crew.sqlite'
    path.write_bytes(b'not a database'*500)
    before=path.read_bytes()
    with pytest.raises(SystemExit,match='Latest good backup'):
        app.open_store(tmp_path)
    assert path.read_bytes()==before and len(list((tmp_path/'backups').glob('*.sqlite')))==1


def test_refuses_to_start_twice(monkeypatch,tmp_path):
    monkeypatch.setattr(app.pairing,'PATH',tmp_path/'owner')
    monkeypatch.setattr(app.pairing,'setup',lambda *a,**k:pytest.fail('It tried to connect'))
    other=app.pairing.exclusive()
    try:
        with pytest.raises(SystemExit,match='already open'):
            app.main([])
    finally:
        other.close()


CRASH='''
import os,sqlite3,sys
db=sqlite3.connect(sys.argv[1],isolation_level=None)
db.execute('PRAGMA cache_size=1')
db.execute('BEGIN IMMEDIATE')
db.execute("UPDATE cards SET title='Half saved'")
for _ in range(200):
    db.execute("INSERT INTO events(what,detail) VALUES('x',?)",('x'*4000,))
os._exit(1)
'''


def test_a_write_cut_off_by_a_crash_is_undone_and_the_team_starts(tmp_path):
    app.open_store(tmp_path).new_card('Keep me')
    subprocess.run([sys.executable,'-c',CRASH,str(tmp_path/'crew.sqlite')])
    assert (tmp_path/'crew.sqlite-wal').stat().st_size
    store=app.open_store(tmp_path)
    assert store.card(1)['title']=='Keep me' and not store.rows("SELECT * FROM events WHERE what='x'")


def test_a_first_start_cut_off_halfway_can_start_again(tmp_path,monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(storage,'SCHEMA',storage.SCHEMA.replace('PRAGMA user_version=1;','cut off;'))
        with pytest.raises(storage.sqlite3.Error):
            app.open_store(tmp_path)
    assert app.open_store(tmp_path).new_card('First')==1


def test_an_emptied_database_with_backups_is_refused(tmp_path):
    app.open_store(tmp_path)
    app.open_store(tmp_path)
    (tmp_path/'crew.sqlite').write_bytes(b'')
    with pytest.raises(SystemExit,match='Latest good backup'):
        app.open_store(tmp_path)


def test_waiting_cards_are_sent_again_after_the_laptop_sleeps_for_days(store,clock):
    store.new_card('Waiting')
    work(store)
    naps=iter([0,60,2*86400])
    def nap():
        clock.now+=next(naps)
        return True
    run(store,[[],[]],trusted=nap)
    assert len(store.rows("SELECT * FROM outbox WHERE kind='review'"))==2


@pytest.mark.parametrize('broken',['chat','Writer','Maker'])
def test_one_line_of_work_ending_stops_the_team(store,monkeypatch,broken):
    ended=threading.Event()
    for name in ('chat','runner'):
        monkeypatch.setattr(getattr(app,name),'loop',lambda *a:ended.set() if threading.current_thread().name==broken else a[-1].wait(5))
    stop=threading.Event()
    threads,alive=app.start(store,dict.fromkeys([(False,'script'),(False,'video')]),None,None,stop)
    assert ended.wait(5)
    next(t for t in threads if t.name==broken).join(5)
    assert not alive()
    stop.set()
    for thread in threads:thread.join(5)


def test_all_lines_of_work_run_and_an_unfinished_message_is_explained(store,monkeypatch):
    store.hear('half done',1)
    store.next_talk()
    stop=threading.Event()
    for name in ('chat','runner'):
        monkeypatch.setattr(getattr(app,name),'loop',lambda *a:a[-1].wait(5))
    threads,alive=app.start(store,dict.fromkeys([(False,'script'),(False,'video')]),None,None,stop)
    assert alive() and [t.name for t in threads]==['Writer','Maker','chat'] and store.row('SELECT state FROM talk')['state']=='failed'
    stop.set()
    for thread in threads:thread.join(5)
