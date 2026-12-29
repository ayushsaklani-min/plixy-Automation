"""Hands queued jobs to the workers. Each of them does one at a time, side by side with the others."""
from dataclasses import dataclass
from typing import Callable

from crew import rules
from crew.store import BadResult,Stopped


class WorkerError(Exception):
    """A failure whose message is safe to show the owner. free means nothing was spent, so it may be tried again alone."""
    def __init__(self,message,free=False):
        super().__init__(message)
        self.free=free


class Declined(Exception):
    """The worker made nothing because the request belongs somewhere else. The message tells the owner where."""


class Resting(Exception):
    """The ChatGPT allowance is used up. Nothing failed: the same work goes on when it is back."""


class Asks(Exception):
    """The worker cannot go on without one answer from the owner. The message is the question."""


@dataclass(frozen=True)
class Worker:
    run:Callable
    local:bool    # True only if running it again costs nothing and publishes nothing
    careful:bool=False    # Remembers what it already paid for, so it may run again after a crash


def recover(store,workers):
    """After a crash, repeat free local work and stop anything that may have cost money."""
    for job in store.running():
        worker=workers.get((bool(job['practice']),job['kind']))
        store.fail(job['id'],'The laptop stopped during this step',retry=bool(worker and (worker.local or worker.careful)))
    store.recover_batch()


def lines(workers):
    """What each member of the team does, so that Writer never waits for a video that takes 40 minutes."""
    found={}
    for key,worker in workers.items():
        found.setdefault('Scout' if key=='batch' else rules.WORKER[key[1]],{})[key]=worker
    return found


def step(store,workers):
    """Do one job. Returns False when there is nothing to do."""
    job=store.claim(workers.keys(),[key for key,worker in workers.items() if not worker.local])
    if not job:
        return batch(store,workers)
    worker=workers[bool(job.card['practice']),job.kind]
    try:
        store.finish(job,worker.run(job))
    except Asks as question:
        store.asked(job,str(question))
    except Declined as problem:
        store.decline(job,str(problem))
    except Resting:
        store.rest(job.id)
    except Stopped:
        pass    # The owner does not want this work any more.
    except (WorkerError,BadResult) as problem:
        store.fail(job.id,str(problem),retry=worker.local or getattr(problem,'free',False))
    except Exception as problem:
        store.fail(job.id,'Unexpected problem: '+type(problem).__name__,retry=worker.local)
    return True


def batch(store,workers):
    """Let Scout look for new ideas. Returns False when nobody asked."""
    number=store.claim_batch() if 'batch' in workers else None
    if not number:
        return False
    try:
        store.finish_batch(number,workers['batch'].run(*store.used(),store.topic(number)))
    except Resting:
        store.rest_batch(number)
    except (WorkerError,BadResult) as problem:
        store.fail_batch(number,str(problem))
    except Exception as problem:
        store.fail_batch(number,'Unexpected problem: '+type(problem).__name__)
    return True


def loop(store,workers,stop):
    while not stop.is_set():
        if not step(store,workers):
            stop.wait(.5)
