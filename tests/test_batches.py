from datetime import datetime
import sqlite3
import pytest
from crew import __main__ as app
from crew import store as storage
from crew.store import BadResult,Result,Source

PAGE=Source('Example News','A strange signal','https://example.com/signal','2026-12-18','The signal repeats every night.',False)


def idea(title='The signal',lane='slow',**more):
    return Result('idea','A real idea',title=title,series='Unexplained',lane=lane,sources=(PAGE,),**more)


@pytest.fixture
def sunday(clock):
    clock.now=datetime(2026,12,20,9).timestamp()
    return clock


def version_one(path):
    """A database exactly as stage 1 left it."""
    db=sqlite3.connect(path)
    db.executescript(storage.SCHEMA)
    db.execute("INSERT INTO cards(title,series,lane,practice,state) VALUES('Old card','','slow',1,'done')")
    db.commit()
    db.close()


def test_a_stage_one_database_is_backed_up_then_upgraded(tmp_path):
    version_one(tmp_path/'crew.sqlite')
    store=app.open_store(tmp_path)
    assert store.card(1)['title']=='Old card' and store.row('PRAGMA user_version')['user_version']==storage.VERSION
    copy=sqlite3.connect(next((tmp_path/'backups').glob('*.sqlite')))
    assert copy.execute('PRAGMA user_version').fetchone()==(1,)
    copy.close()
    app.open_store(tmp_path)
    assert len(list((tmp_path/'backups').glob('*.sqlite')))==2


def test_an_upgrade_cut_off_halfway_changes_nothing(tmp_path,monkeypatch):
    version_one(tmp_path/'crew.sqlite')
    with monkeypatch.context() as patch:
        patch.setattr(storage,'UPGRADE',storage.UPGRADE.replace('PRAGMA user_version=2;','cut off;'))
        with pytest.raises(sqlite3.Error):
            app.open_store(tmp_path)
    assert app.open_store(tmp_path).card(1)['title']=='Old card'


def test_a_newer_database_is_refused(tmp_path):
    app.open_store(tmp_path)
    db=sqlite3.connect(tmp_path/'crew.sqlite')
    db.execute(f'PRAGMA user_version={storage.VERSION+1}')
    db.close()
    with pytest.raises(SystemExit,match='newer version'):
        app.open_store(tmp_path)


def test_an_idea_names_its_card_and_keeps_its_sources(store,clock):
    number=store.new_card('my rough thought',note='the whole thought')
    job=store.claim()
    assert job.note=='the whole thought'
    store.finish(job,idea(lane='fast',data='{"x":1}'))
    card=store.card(number)
    assert (card['title'],card['series'],card['lane'],card['deadline'])==('The signal','Unexplained','fast',clock.now+48*3600)
    version=store.latest(number,'idea')
    assert version['data']=='{"x":1}' and store.sources(version['id'])==[PAGE]
    assert store.used()==(['https://example.com/signal'],['The signal'])


def test_different_sources_give_a_different_fingerprint(store):
    prints=set()
    for page in (PAGE,Source(**{**vars(PAGE),'text':'Something else'})):
        store.new_card('A')
        job=store.claim()
        store.finish(job,Result('idea','Same words',sources=(page,)))
        prints.add(store.latest(job.card['id'],'idea')['fingerprint'])
    assert len(prints)==2


@pytest.mark.parametrize('title',['','x'*81])
def test_an_idea_with_an_unusable_title_is_refused(store,title):
    store.new_card('A')
    with pytest.raises(BadResult):
        store.finish(store.claim(),idea(title,'slow') if title else Result('idea','x',lane='slow'))


def test_a_batch_becomes_cards_with_buttons(store):
    assert store.want_ideas()
    batch=store.claim_batch()
    assert batch and store.claim_batch() is None
    store.finish_batch(batch,[idea('One'),idea('Two','fast')])
    assert [(c['title'],c['state'],c['deadline'] is None) for c in store.rows('SELECT * FROM cards')]==[
        ('One','idea_review',True),('Two','idea_review',False)]
    assert len(store.rows('SELECT * FROM buttons'))==6 and store.claim() is None
    assert store.next_message()['version']['body']=='A real idea'


def test_a_crash_while_saving_a_batch_leaves_no_cards(store):
    store.want_ideas()
    batch=store.claim_batch()
    with pytest.raises(BadResult):
        store.finish_batch(batch,[idea('One'),idea('x'*81)])
    assert not store.rows('SELECT * FROM cards')


def test_no_new_batch_while_one_runs_or_five_ideas_wait(store):
    assert store.want_ideas() and not store.want_ideas()
    store.finish_batch(store.claim_batch(),[idea(str(n)) for n in range(5)])
    assert not store.want_ideas()
    store.new_card('Practice',practice=True)
    store.press(store.row("SELECT code FROM buttons WHERE action='approve'")['code'])
    assert store.want_ideas()


def test_a_failed_batch_tells_the_owner_and_is_not_repeated(store):
    store.want_ideas()
    store.fail_batch(store.claim_batch(),'No sources could be read')
    assert 'No sources could be read' in store.next_message()['text'] and '/ideas' in store.next_message()['text']
    assert store.claim_batch() is None and store.want_ideas()


def test_a_batch_cut_off_by_a_crash_is_not_repeated(store):
    store.want_ideas()
    store.claim_batch()
    store.recover_batch()
    assert store.claim_batch() is None and 'stopped' in store.next_message()['text']


def test_scout_never_searches_on_a_timer(store):
    from crew import __main__ as app
    import inspect
    assert not hasattr(store,'sunday') and 'sunday' not in inspect.getsource(app.serve)


def test_a_used_up_allowance_holds_real_work_and_says_so_once(store,sunday):
    assert store.full(sunday.now+7200).startswith('on ')
    store.new_card('Real')
    practice=store.new_card('Practice',practice=True)
    store.want_ideas()
    costly={(False,'idea')}
    assert store.claim(costly=costly).card['id']==practice
    assert store.claim(costly=costly) is None and store.claim_batch() is None
    assert len(store.rows("SELECT * FROM outbox WHERE text LIKE '%allowance%'"))==1
    store.fail(store.running()[0]['id'],'x',retry=False)
    sunday.now+=7400
    assert store.claim(costly=costly).card['title']=='Real'


def test_work_nobody_can_do_yet_waits_without_blocking_the_rest(store):
    store.new_card('Real')
    practice=store.new_card('Practice',practice=True)
    assert store.claim({(True,'idea')}).card['id']==practice
    assert store.card(1)['state']=='thinking'


def test_pause_stops_a_batch(store):
    store.want_ideas()
    store.pause(True)
    assert store.claim_batch() is None


def version_two(path):
    """A database exactly as stage 2 left it, with a script waiting to become a video."""
    version_one(path)
    db=sqlite3.connect(path)
    db.executescript(storage.UPGRADE)
    db.execute("INSERT INTO cards(title,series,lane,practice,state) VALUES('Waiting','','slow',0,'making')")
    db.execute("INSERT INTO jobs(card,kind,note,state) VALUES(2,'video','','queued')")
    db.commit()
    db.close()


def test_a_stage_two_database_keeps_its_waiting_work(tmp_path,monkeypatch):
    version_two(tmp_path/'crew.sqlite')
    with monkeypatch.context() as patch:
        patch.setattr(storage,'MAKER_UPGRADE',storage.MAKER_UPGRADE.replace('PRAGMA user_version=5;','cut off;'))
        with pytest.raises(sqlite3.Error):
            app.open_store(tmp_path)
    store=app.open_store(tmp_path)
    assert store.row('PRAGMA user_version')['user_version']==storage.VERSION
    assert store.row('SELECT kind,state,again FROM jobs WHERE card=2')==dict(kind='video',state='queued',again=None)
    copies=[sqlite3.connect(path) for path in (tmp_path/'backups').glob('*.sqlite')]
    assert {copy.execute('PRAGMA user_version').fetchone()[0] for copy in copies}=={2,4}
    for copy in copies:copy.close()
