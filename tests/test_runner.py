import json
import subprocess
import pytest
from crew import runner
from crew.runner import Declined,Worker,WorkerError
from crew.store import Result
from crew.workers.practice import WORKERS
from test_decisions import ask,tap


def simple(job):
    return Result(job.kind,'ok')


def fails(error):
    def run(job):
        raise error
    return run


def test_nothing_to_do(store):
    assert runner.step(store,WORKERS) is False


def test_worker_problem_is_shown_and_unknown_details_are_hidden(store):
    first,second=store.new_card('A'),store.new_card('B')
    runner.step(store,{(False,'idea'):Worker(fails(WorkerError('No sources found')),False)})
    runner.step(store,{(False,'idea'):Worker(fails(RuntimeError('secret path')),False)})
    assert store.card(first)['reason']=='No sources found'
    assert store.card(second)['reason']=='Unexpected problem: RuntimeError'


def test_only_local_work_is_repeated(store):
    calls=[]
    def run(job):
        calls.append(job.id)
        raise WorkerError('x')
    store.new_card('A')
    while runner.step(store,{(False,'idea'):Worker(run,True)}):pass
    assert len(calls)==3
    store.new_card('B')
    while runner.step(store,{(False,'idea'):Worker(run,False)}):pass
    assert len(calls)==4


def test_a_step_that_is_not_built_yet_waits(store):
    number=store.new_card('A')
    assert runner.step(store,WORKERS) is False
    assert store.card(number)['state']=='thinking'


@pytest.mark.parametrize('local,state',[(True,'thinking'),(False,'stuck')])
def test_recovery_after_a_crash(store,local,state):
    number=store.new_card('A')
    store.claim()
    runner.recover(store,{(False,'idea'):Worker(simple,local)})
    assert store.card(number)['state']==state
    assert (store.claim() is not None)==local


def test_practice_card_with_a_real_video(store):
    number=store.new_card('Practice',practice=True)
    for _ in range(2):
        runner.step(store,WORKERS)
        assert 'TEST' in store.next_message()['version']['body']
        tap(store,'approve')
    runner.step(store,WORKERS)
    first=store.latest(number,'video')
    streams=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',first['preview']]))['streams']
    assert [(s['codec_name'],s.get('width'),s.get('height')) for s in streams]==[('h264',540,960),('aac',None,None)]
    ask(store)
    store.reply(900,'Try another colour')
    runner.step(store,WORKERS)
    second=store.latest(number,'video')
    assert 'Try another colour' in second['body'] and second['file_sha']!=first['file_sha']
    tap(store,'approve')
    runner.step(store,WORKERS)
    tap(store,'approve')
    tap(store,'sure_approve')
    assert store.card(number)['state']=='done'


def test_a_free_failure_is_repeated_even_when_the_allowance_is_used_up(store):
    calls=[]
    def run(job):
        calls.append(job.id)
        store.full(store.clock()+3600)
        raise WorkerError('FFmpeg could not finish a step',free=True)
    number=store.new_card('A')
    while runner.step(store,{(False,'idea'):Worker(run,False)}):pass
    assert len(calls)==3 and store.card(number)['state']=='stuck'


def test_careful_work_runs_again_after_a_crash(store):
    number=store.new_card('A')
    store.claim()
    runner.recover(store,{(False,'idea'):Worker(simple,False,careful=True)})
    assert store.card(number)['state']=='thinking' and store.claim()


def test_a_declined_change_gives_the_old_version_back(store):
    number=store.new_card('A',practice=True)
    runner.step(store,WORKERS)
    ask(store)
    store.reply(900,'Something else')
    runner.step(store,{(True,'idea'):Worker(fails(Declined('Wrong button.')),True)})
    assert store.card(number)['state']=='idea_review' and store.latest(number,'idea')['number']==1
    assert any('Wrong button.' in row['text'] for row in store.rows('SELECT * FROM outbox'))
    assert 'Writer is next' in tap(store,'approve')[0]
