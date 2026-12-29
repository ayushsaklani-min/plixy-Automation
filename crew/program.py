"""Runs heavy or risky work in a program of its own, so it can be stopped and cannot take the team down."""
import json
from pathlib import Path
import subprocess
import sys


class Failed(Exception):
    """The message is safe to show. again is False when trying again by itself cannot help."""
    def __init__(self,message,again=True):
        super().__init__(message)
        self.again=again


def run(module,request,seconds):
    try:
        done=subprocess.run([sys.executable,'-B','-m',module],input=json.dumps(request).encode(),capture_output=True,timeout=seconds,
                            cwd=Path(__file__).resolve().parent.parent,creationflags=subprocess.CREATE_NO_WINDOW)
        answer=json.loads(done.stdout.splitlines()[-1])
    except subprocess.TimeoutExpired:
        raise Failed('it took too long') from None
    except (OSError,ValueError,IndexError):
        raise Failed('it stopped unexpectedly') from None
    if 'problem' in answer:
        raise Failed(answer['problem'],answer['again'])
    return answer['found']


def serve(work):
    """The other end: read one request, do it, print one answer. Unknown problems never show their details."""
    try:
        answer=dict(found=work(json.load(sys.stdin)))
    except Failed as problem:
        answer=dict(problem=str(problem),again=problem.again)
    except Exception as problem:
        answer=dict(problem='unexpected problem: '+type(problem).__name__,again=True)
    print('\n'+json.dumps(answer))
