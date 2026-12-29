"""Fixtures shared by the workflow, web and rendering tests."""
import json
from pathlib import Path

import pytest
from PIL import Image
from starlette.testclient import TestClient

from crew import cut,film,screen
from crew.door import Door
from crew.store import Store


class Clock:
    now=1_000_000.0
    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path,clock):
    return Store(tmp_path/'crew.sqlite',clock)


@pytest.fixture
def clip(tmp_path):
    path=tmp_path/'clip.mp4'
    path.write_bytes(b'approved picture')
    return path


@pytest.fixture
def door(store):
    return Door(store)


@pytest.fixture
def web(door):
    return TestClient(door.app,base_url='https://team.test',follow_redirects=True)


@pytest.fixture
def inside(store,web):
    """Instinct after logging in."""
    assert 'Log in' in web.get('/').text
    assert 'Waiting for a decision' in web.post('/login',data=dict(key=store.new_key())).text
    return web


@pytest.fixture(scope='session')
def reel(tmp_path_factory):
    """Real files that stand in for downloads."""
    from test_cut import film as make_video

    folder=tmp_path_factory.mktemp('reel')
    make_video(folder/'good.mp4',3)
    make_video(folder/'black.mp4',3,look='black')
    Image.effect_noise((500,900),60).convert('RGB').save(folder/'photo.jpg')
    return folder


def fake_scene(studio,folder):
    if studio.broken:
        raise studio.broken
    folder.mkdir(parents=True,exist_ok=True)
    (folder/'scene.mp4').write_bytes(b'3d')
    return folder/'scene.mp4'


@pytest.fixture
def real(store,reel):
    from test_maker import Studio

    return Studio(store,reel)


@pytest.fixture
def studio(real,monkeypatch):
    """The same studio without the slow drawing, for tests about decisions."""
    def shot(source,kind,count,out,turn=0):
        if Path(source).read_bytes()==(real.shelf.reel/'black.mp4').read_bytes():
            raise cut.Unusable
        out.write_bytes(b'shot')
    monkeypatch.setattr(real,'render',lambda filled,folder:real.built.append(filled) or fake_scene(real,folder))
    real.maker.render=real.render
    def join(shots,seconds,folder,changes=()):
        for name in ('full.mp4','phone.mp4'):(folder/name).write_bytes(b'video')
        return folder/'full.mp4',folder/'phone.mp4'
    monkeypatch.setattr(cut,'shot',shot)
    monkeypatch.setattr(cut,'join',join)
    monkeypatch.setattr(cut,'card',lambda lines,out:out.write_bytes(b'card'))
    monkeypatch.setattr(cut,'check',lambda *_:None)
    monkeypatch.setattr(cut,'unbroken',lambda *_:None)
    return real


@pytest.fixture
def easel(store,reel):
    from test_artist import Easel

    return Easel(store,reel)


@pytest.fixture
def quick(easel,monkeypatch):
    """Without the slow drawing, for tests about decisions. Code with 'broken' in it does not run."""
    def draw(html,assets,times,out,scale=1,first=0,words=False):
        if 'broken' in html:
            raise screen.Broken('it is broken')
        out.mkdir(parents=True,exist_ok=True)
        for n in range(len(times)):Image.new('RGB',(27,48),(n*20%255,50,90)).save(out/f'{n:04}.jpg')
        said=' '.join(w['w'] for w in json.loads(html.split('window.SAY=')[1].split(';window.LONG')[0]))
        return dict(frames=len(times),errors=[],sizes=[{'tiny note':12+n,'grows':10+n*20} if 'tiny' in html else {} for n in range(len(times))],words=['' if 'silent' in html else said+(' \nABOUT 40 TONS' if 'claims' in html else '')]*len(times))
    def clip(html,assets,count,path):
        if 'stuck' in html:
            raise screen.Broken('nothing moves')
        path.write_bytes(html.encode())
    def join(shots,seconds,folder,changes=()):
        easel.changes=list(changes)
        for name in ('full.mp4','phone.mp4'):(folder/name).write_bytes(b'video')
        return folder/'full.mp4',folder/'phone.mp4'
    monkeypatch.setattr(screen,'draw',draw)
    monkeypatch.setattr(film,'draw',lambda *_,**__:easel.filmed.append('draw'))
    monkeypatch.setattr(film,'clip',lambda page,assets,count,path,keep,**_:(easel.filmed.append('clip'),path.write_bytes(b'filmed')))
    easel.filmed=[]
    monkeypatch.setattr(screen,'filled',lambda files:(.8,.8))
    monkeypatch.setattr(screen,'like',lambda one,other:0)
    monkeypatch.setattr(screen,'clip',clip)
    monkeypatch.setattr(cut,'join',join)
    monkeypatch.setattr(cut,'check',lambda *_:None)
    monkeypatch.setattr(cut,'unbroken',lambda *_:None)
    return easel
