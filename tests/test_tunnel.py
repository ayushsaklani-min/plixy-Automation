"""The page for Instinct gets a web address by itself, and the owner gets it to pass on."""
import sys
import threading
import time
import psutil
import pytest
from crew.tunnel import ADDRESS,Tunnel
from test_talk import notes

SAYS='''import sys,time
print("INF |  https://{name}.trycloudflare.com  |",file=sys.stderr,flush=True)
print("INF Registered tunnel connection",file=sys.stderr,flush=True)
time.sleep({long})'''


def pretend(name='blue-sky',long=60):
    return [sys.executable,'-c',SAYS.format(name=name,long=long)]


@pytest.fixture
def running(store):
    """Run a tunnel until the test ends."""
    stop,threads=threading.Event(),[]
    def start(command,works=lambda address:True,**more):
        tunnel=Tunnel(store,command,works,**dict(dict(settle=0,pause=.1,often=.1),**more))
        threads.append(threading.Thread(target=tunnel.loop,args=(stop,),daemon=True))
        threads[-1].start()
        return tunnel
    yield start
    stop.set()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()


def until(what,seconds=15):
    end=time.time()+seconds
    while time.time()<end:
        if what():
            return True
        time.sleep(.05)
    return False


def test_the_address_is_sent_to_the_owner_without_the_key(store,running):
    key=store.new_key()
    running(pretend())
    assert until(lambda:any('https://blue-sky.trycloudflare.com' in note for note in notes(store)))
    first,second=notes(store)[-2:]
    assert 'Forward' in first and 'https://blue-sky.trycloudflare.com' in second and not any(key in note for note in notes(store))
    time.sleep(.5)
    assert sum('blue-sky' in note for note in notes(store))==1


def test_without_a_key_or_when_it_is_off_there_is_no_address(store,running):
    tunnel=running(pretend())
    time.sleep(.5)
    assert not tunnel.process and not notes(store)
    store.new_key()
    assert until(lambda:tunnel.process and any('blue-sky' in note for note in notes(store)))
    process=psutil.Process(tunnel.process.pid)
    store.door_open(False)
    assert until(lambda:not process.is_running())


def test_an_address_that_does_not_work_is_never_sent(store,running):
    store.new_key()
    asked=[]
    running(pretend(),lambda address:asked.append(address),patience=30)
    assert until(lambda:len(asked)>3) and not notes(store)


def test_a_new_address_is_sent_when_the_old_one_stops_working(store,running):
    store.new_key()
    good=[True]
    tunnel=running(pretend(),lambda address:good[0])
    assert until(lambda:notes(store))
    first=tunnel.process.pid
    good[0]=False
    assert until(lambda:tunnel.process and tunnel.process.pid!=first)
    good[0]=True
    assert until(lambda:len(notes(store))==4)


def test_a_missing_program_is_said_once_and_the_team_goes_on(store,running):
    store.new_key()
    running(['no-such-program-anywhere'])
    assert until(lambda:notes(store))
    time.sleep(.5)
    assert len(notes(store))==1 and 'web address' in notes(store)[0]


def test_only_a_cloudflare_address_counts():
    assert ADDRESS.search('x https://a-b-1.trycloudflare.com |')[0]=='https://a-b-1.trycloudflare.com'
    assert not ADDRESS.search('https://api.trycloudflare.com') and not ADDRESS.search('https://a.example.com')
