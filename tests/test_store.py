from contextlib import closing
import sqlite3
import time
import pytest
from crew import rules
from crew.store import Result


def work(store,body='Something to review',**files):
    """Finish the next queued job the way a worker would."""
    job=store.claim()
    assert job, 'No job was queued'
    assert store.finish(job,Result(job.kind,body,**files))
    return job


def test_somebody_who_reads_the_records_never_stops_the_team(store):
    """A slow reader once kept a save from finishing, and the whole team ended."""
    number=store.new_card('Wires')
    with closing(sqlite3.connect(store.path)) as reader:
        reading=reader.execute('SELECT id FROM cards UNION ALL SELECT id FROM jobs')
        assert next(reading)
        began=time.monotonic()
        store.seen()
        assert time.monotonic()-began<5 and store.card(number)['id']==number


def test_a_new_card_queues_an_idea_and_asks_the_owner(store):
    number=store.new_card('The signal',practice=True)
    assert store.card(number)['state']=='thinking'
    job=work(store,'An idea')
    assert (job.kind,job.number,job.source,job.previous)==('idea',1,None,None)
    assert store.card(number)['state']=='idea_review'
    version=store.latest(number,'idea')
    assert version['body']=='An idea' and len(version['fingerprint'])==64
    assert {b['action'] for b in store.rows('SELECT * FROM buttons')}=={'approve','change','reject'}
    assert store.row('SELECT * FROM outbox')['kind']=='review'


def test_one_job_at_a_time_in_order(store):
    first,second=store.new_card('A'),store.new_card('B')
    job=store.claim()
    assert job.card['id']==first and store.claim() is None
    store.finish(job,Result('idea','x'))
    assert store.claim().card['id']==second


def test_local_failures_get_three_tries_then_stop(store):
    number=store.new_card('A')
    for _ in range(3):
        assert store.card(number)['state']=='thinking'
        store.fail(store.claim().id,'Disk full',retry=True)
    card=store.card(number)
    assert (card['state'],card['reason'])==('stuck','Disk full') and store.claim() is None
    assert store.row('SELECT * FROM outbox')['kind']=='stuck'


def test_costly_failures_are_never_repeated(store):
    number=store.new_card('A')
    store.fail(store.claim().id,'Plus unavailable',retry=False)
    assert store.card(number)['state']=='stuck' and store.claim() is None


def test_a_crash_while_saving_leaves_nothing_half_done(store,monkeypatch):
    number=store.new_card('A')
    job=store.claim()
    def crash(*args,**kwargs):
        raise RuntimeError('power cut')
    monkeypatch.setattr(store,'_say',crash)
    with pytest.raises(RuntimeError):
        store.finish(job,Result('idea','x'))
    assert store.card(number)['state']=='thinking'
    assert store.latest(number,'idea') is None and not store.rows('SELECT * FROM buttons')
    assert [j['id'] for j in store.running()]==[job.id]


def test_results_that_cannot_be_shown_in_full_are_refused(store,tmp_path):
    store.new_card('A')
    job=store.claim()
    clip=tmp_path/'clip.mp4'
    clip.write_bytes(b'x')
    for bad in (Result('script','x'),Result('idea','  '),Result('idea','x'*3801),Result('idea','🚀'*1901),
                Result('idea','x',file=clip),Result('idea','x'*801,file=clip,preview=clip)):
        with pytest.raises(ValueError):
            store.finish(job,bad)
    assert store.finish(job,Result('idea','x'*3800))


def test_work_cannot_start_without_an_approved_source(store):
    number=store.new_card('A')
    work(store)
    with store.tx() as db:
        store._queue(db,number,'script')
    with pytest.raises(rules.Forbidden):
        store.claim()


def test_decisions_are_permanent(store):
    store.new_card('A')
    work(store)
    with store.tx() as db:
        db.execute("INSERT INTO decisions(version,action,note,fingerprint,at) VALUES(1,'approve','','x',0)")
    for sql in ("UPDATE decisions SET action='reject'",'DELETE FROM decisions'):
        with pytest.raises(sqlite3.IntegrityError):
            store.rows(sql)


@pytest.mark.parametrize('title',['','  ','x'*81])
def test_unusable_titles_are_refused(store,title):
    with pytest.raises(ValueError):
        store.new_card(title)
    assert not store.rows('SELECT * FROM cards')
