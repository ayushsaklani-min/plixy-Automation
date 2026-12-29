import json
from pathlib import Path
import subprocess
import time
import numpy
import pytest
from PIL import Image,ImageStat
from crew import cut,scenes

SCRIPT=dict(title='The box under the seat',beats=[dict(say='A group of AI agents made something they called their daughter.'),dict(say='What had they made?')])
GOOD=dict(scene='chip',words='daughter',camera='fly_in',light='cold',seconds=6.2,moment=3.1)


def test_a_good_scene_is_kept_and_extra_things_are_dropped():
    assert scenes.check(dict(GOOD,words=' daughter ',code='import os',file='C:/x.blend'),SCRIPT)==GOOD


@pytest.mark.parametrize('wrong',[dict(scene='../evil'),dict(scene=['chip']),dict(scene='castle'),dict(camera='drone'),dict(light='disco'),dict(light=None),
    dict(words='son'),dict(words='daugh'),dict(words=''),dict(words=5),dict(words='something they called their daughter'),dict(words='daughter. What had'),
    dict(seconds=1.9),dict(seconds=8.1),dict(seconds='6'),dict(seconds=True),dict(seconds=float('nan')),dict(moment=float('nan')),dict(moment=None)])
def test_anything_else_is_refused(wrong):
    with pytest.raises(cut.Unusable):
        scenes.check(dict(GOOD,**wrong),SCRIPT)


@pytest.mark.parametrize('asked,used',[(0,1.0),(9,5.4),(3.1,3.1)])
def test_a_moment_outside_the_scene_is_moved_inside(asked,used):
    assert scenes.check(dict(GOOD,moment=asked),SCRIPT)['moment']==pytest.approx(used)


class Fake:
    """Stands in for Blender: draws plain frames, or stops after a few."""
    def __init__(self,monkeypatch):
        self.asked,self.limits,self.commands,self.stop=[],[],[],None
        self.real=subprocess.run
        monkeypatch.setattr(scenes.subprocess,'run',self.run)

    def run(self,command,**more):
        if '--background' not in command:
            return self.real(command,**more)
        request=json.loads(Path(command[-1]).read_text('utf8'))
        self.asked.append([n for n,_ in request['todo']])
        self.limits.append(more['timeout'])
        self.commands.append(command)
        for n,path in request['todo'][:self.stop]:
            Image.new('RGB',(108,192),(n%200,90,60)).save(path)
        return subprocess.CompletedProcess(command,0 if self.stop is None else 1,b'',b'')


@pytest.fixture
def blender(monkeypatch):
    return Fake(monkeypatch)


SHORT=dict(GOOD,seconds=2,moment=1)


def test_a_scene_becomes_a_clip_of_the_exact_length_and_is_made_once(blender,tmp_path):
    clip=scenes.render(SHORT,tmp_path)
    assert int(cut.facts(clip)['streams'][0]['nb_frames'])==60 and blender.asked==[list(range(60))] and blender.limits==[60+4*60]
    assert [path.name for path in tmp_path.iterdir()]==[clip.name]    # The single frames are gone.
    assert scenes.render(SHORT,tmp_path)==clip and len(blender.asked)==1
    assert scenes.render(dict(SHORT,light='warm'),tmp_path)!=clip and len(blender.asked)==2


def test_blender_starts_without_anything_that_could_run_or_go_online(blender,tmp_path):
    scenes.stills(SHORT,[0],tmp_path)
    command=blender.commands[0]
    assert {'--background','--factory-startup','--disable-autoexec','--offline-mode'}<=set(command) and command[command.index('--python-exit-code')+1]=='1'


def test_finished_frames_are_kept_and_empty_ones_are_drawn_again(blender,tmp_path):
    blender.stop=5
    with pytest.raises(cut.CutError,match='Blender'):
        scenes.stills(SHORT,range(10),tmp_path)
    (tmp_path/'0002.jpg').write_bytes(b'')
    blender.stop=None
    scenes.stills(SHORT,range(10),tmp_path)
    assert blender.asked[1]==[2,*range(5,10)]


def test_a_render_goes_on_after_the_laptop_slept_but_not_for_ever(blender,tmp_path):
    blender.stop=25
    assert scenes.render(SHORT,tmp_path).exists() and [len(asked) for asked in blender.asked]==[60,35,10]
    blender.asked.clear()
    blender.stop=0
    with pytest.raises(cut.CutError,match='Blender'):
        scenes.render(dict(SHORT,light='warm'),tmp_path)
    assert len(blender.asked)==1    # No progress, so trying again would not help.


def test_a_missing_or_stuck_blender_is_explained(tmp_path,monkeypatch):
    for problem in (FileNotFoundError(),subprocess.TimeoutExpired('blender',1)):
        def run(*args,**more):raise problem
        monkeypatch.setattr(scenes.subprocess,'run',run)
        with pytest.raises(cut.CutError,match='Blender'):
            scenes.stills(SHORT,[0],tmp_path)


def test_a_forgotten_blender_stops_when_somebody_else_takes_over(tmp_path):
    """If the team is killed, its Blender lives on. The next one must not have to share its files."""
    def replaced(command,**more):
        request=Path(command[-1])
        lost=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(1200):    # A busy laptop needs long to start Blender.
            if (tmp_path/'0000.jpg').exists():
                break
            time.sleep(.05)
        request.write_text(json.dumps(dict(token='another')),'utf8')
        assert lost.wait(30)==0
        return subprocess.CompletedProcess(command,0,b'',b'')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scenes.subprocess,'run',replaced)
        with pytest.raises(cut.CutError):
            scenes.stills(SHORT,range(60),tmp_path,percent=20)
    done=len(list(tmp_path.glob('0???.jpg')))
    assert 1<=done<60 and not list(tmp_path.glob('*.jpg.*'))


def test_the_real_chip_lights_up_at_its_moment(tmp_path):
    before,after=scenes.stills(SHORT,[20,42],tmp_path,percent=10)
    seen=[Image.open(path).convert('RGB') for path in (before,after)]
    amber=[sum(r>120 and r>b*1.5 for r,_,b in numpy.asarray(picture.crop((20,55,90,100))).reshape(-1,3).astype(int)) for picture in seen]
    assert seen[1].size==(108,192) and sum(ImageStat.Stat(seen[0]).mean)>15
    assert amber[1]>amber[0]+40    # The word glows.
