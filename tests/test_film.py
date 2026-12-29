"""A 3D scene is written down in the locked browser, filmed in Blender and put back into the scene."""
import numpy
import pytest
from PIL import Image
from crew import cut,film,screen

BOX='<script>const c=K.canvas(),S=SPACE,a=S.box(1,1,1,.1),b=S.ball(.5);window.frame=t=>{K.clear(c);const spot=S.show(c,{from:[0,1,6],to:[0,0,0]},[{shape:a,at:[t,0,0],color:"#ff2010"},{at:[0,-1,0],parts:[{shape:b,color:"#20ff40",metal:1}]}],{back:"#102040",lamps:[{at:[1,2,3],power:4}]});const [x,y]=spot([0,0,0]);c.fillStyle="#ffffff";c.fillRect(x-20,40,40,40)}</script>'
WIDE=lambda path:numpy.asarray(Image.open(path).convert('RGB').resize((108,192)),float)


def frame(**more):
    thing=dict(path='0',shape='abc',m=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],color=[.5,.5,.5])
    return dict({'from':[0,0,5],'to':[0,0,0],'wide':38,'roll':0,'light':dict(sun=[4,7,5],sunColor=[1,1,1],sky=[1,1,1],ground=[0,0,0],fog=[0,0,0]),'things':[dict(thing,**more)]})


def test_a_scene_is_written_down_as_plain_numbers(tmp_path):
    frames=film.tape(BOX,{},[0,1],tmp_path)
    first,second=(shots[0] for shots in frames)
    assert [t['path'] for t in first['things']]==['0','1.0'] and first['things'][0]['shape']==second['things'][0]['shape']
    assert first['things'][0]['m'][12]==0 and second['things'][0]['m'][12]==1 and first['things'][1]['m'][13]==-1
    assert first['things'][0]['color'][0]==1 and first['things'][1]['metal']==1 and first['light']['lamps'][0]['power']==4
    shape=numpy.fromfile(tmp_path/f"shape-{first['things'][0]['shape']}.bin",'<f4')
    assert len(shape)%24==0 and abs(shape.reshape(-1,8)[:,:3]).max()==pytest.approx(.5)


def test_a_drawing_on_a_card_is_handed_over_once(tmp_path):
    page='<script>const c=K.canvas(),d=document.createElement("canvas"),s=SPACE.card(1,1);d.width=d.height=8;const p=d.getContext("2d");p.fillStyle="#ff0000";p.fillRect(0,0,8,8);window.frame=t=>{K.clear(c);SPACE.show(c,{},[{shape:s,picture:d},{shape:s,at:[1,0,0],picture:d}])}</script>'
    shots=film.tape(page,{},[0,1],tmp_path)
    names={t['picture'] for (shot,) in shots for t in shot['things']}
    assert len(names)==1 and Image.open(tmp_path/f'picture-{names.pop()}.png').getpixel((4,4))[:3]==(255,0,0)


@pytest.mark.parametrize('page,why',[('SPACE.show(c,{},[]);SPACE.show(c,{},[]);SPACE.show(c,{},[])','at most 2'),('SPACE.show(c,{},[],{steps:3})','drawn look')])
def test_what_blender_cannot_film_is_said(tmp_path,page,why):
    with pytest.raises(film.Unfit,match=why):
        film.tape(f'<script>const c=K.canvas();window.frame=t=>{{{page}}}</script>',{},[0],tmp_path)


def test_a_page_cannot_choose_where_files_go(tmp_path):
    page='<script>const c=K.canvas();window.frame=t=>{TAPE.shapes["../../evil"]="AAAA";TAPE.pictures["../evil"]="data:image/png;base64,AAAA"}</script>'
    film.tape(page,{},[0],tmp_path/'in')
    assert not [p for p in tmp_path.rglob('*') if 'evil' in p.name]


@pytest.mark.parametrize('bad',[dict(m=[0]*15),dict(m=[float('nan')]*16),dict(m=[1e9]*16),dict(shape='../x'),dict(color='red')])
def test_a_wrong_thing_is_refused(bad):
    with pytest.raises(film.Unfit):
        film.checked(frame(**bad))


def test_only_known_and_limited_values_reach_blender():
    row=film.checked(dict(frame(shine=99,glow=-3,script='import os'),extra='x'))
    thing=row['things'][0]
    assert thing['shine']==1 and thing['glow']==0 and 'script' not in thing and 'extra' not in row
    with pytest.raises(film.Unfit):
        film.checked(dict(frame(),things=frame()['things']*(film.THINGS+1)))


def test_the_filmed_world_is_put_where_the_preview_was(tmp_path):
    """The words stay on top and the camera sees the same in both."""
    screen.draw(BOX,{},[.4],tmp_path/'preview',scale=.1)
    film.draw(BOX,{},[.4],tmp_path/'real',scale=.1)
    one,two=(WIDE(tmp_path/name/'0000.jpg') for name in ('preview','real'))
    for picture in (one,two):
        assert picture[6,54].min()>200    # The white mark drawn after the 3D.
    red=[numpy.argwhere((p[...,0]>p[...,1]*2)&(p[...,0]>p[...,2]*2)&(p[...,0]>90)).mean(0) for p in (one,two)]
    assert abs(red[0]-red[1]).max()<2.5 and abs(one[180,10]-two[180,10]).max()<20 and abs(one-two).mean()>.5


def test_letters_are_solid_and_keep_their_holes(tmp_path):
    page='<script>const c=K.canvas(),a=SPACE.letters("O",{size:3,depth:.4,font:"Segoe UI Black"});window.frame=t=>{K.clear(c);SPACE.show(c,{from:[0,0,7],to:[0,0,0]},[{shape:a,color:"#ffffff"}],{back:"#000010",sun:[0,0,1]})}</script>'
    film.draw(page,{},[0],tmp_path/'real',scale=.1)
    seen=WIDE(tmp_path/'real'/'0000.jpg').mean(2)
    row=seen[numpy.argwhere(seen.max(1)>120).mean().round().astype(int)]
    assert row[54]<40 and row[:50].max()>120 and row[58:].max()>120 and seen[4].max()<40


def test_glass_focus_and_blur_can_be_filmed(tmp_path):
    page='<script>const c=K.canvas(),b=SPACE.ball(1);window.frame=t=>{K.clear(c);SPACE.show(c,{blur:.5,focus:[0,0,0]},[{shape:b,glass:1},{shape:b,at:[0,0,-6],size:3,color:"#ff2010",cloth:1}],{back:"#102040",far:30,fog:"#102040"})}</script>'
    film.draw(page,{},[0],tmp_path/'real',scale=.1)
    assert WIDE(tmp_path/'real'/'0000.jpg').std()>8


def test_a_whole_clip_is_filmed_with_blur_and_the_pictures_are_cleared(tmp_path):
    film.clip(BOX.replace('at:[t,0,0]','at:[t*9-1,0,0]'),{},6,tmp_path/'now.mp4',tmp_path/'keep')
    assert int(cut.facts(tmp_path/'now.mp4')['streams'][0]['nb_frames'])==6 and not (tmp_path/'keep').exists()


def test_a_full_disk_is_said_before_filming(tmp_path,monkeypatch):
    monkeypatch.setattr(film.shutil,'disk_usage',lambda _:type('Disk',(),dict(free=1)))
    with pytest.raises(cut.CutError,match='room'):
        film.clip(BOX,{},6,tmp_path/'now.mp4',tmp_path/'keep')


def test_finished_frames_are_not_filmed_again(tmp_path,monkeypatch):
    film.shots(BOX,{},[0,.1],tmp_path,percent=5)
    monkeypatch.setattr(film.subprocess,'run',lambda *_,**__:pytest.fail('filmed again'))
    assert len(film.shots(BOX,{},[0,.1],tmp_path,percent=5))==2


def test_a_blender_that_fails_is_said(tmp_path,monkeypatch):
    monkeypatch.setattr(film.scenes,'program',lambda:'C:/Windows/System32/whoami.exe')
    with pytest.raises(cut.CutError,match='Blender'):
        film.shots(BOX,{},[0],tmp_path,percent=5)
