"""Films the 3D worlds of a scene in Blender. The scene itself only ever runs in the locked browser: Blender gets numbers that were checked here."""
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import subprocess

import numpy
from PIL import Image

from . import cut,scenes,screen

THINGS=800        # Things in one moment.
HEAVY=40_000_000  # Bytes of one shape, about 400,000 triangles.
FAR=10_000        # No number of a place may be larger.
START,EACH=90,9   # Seconds Blender may take to begin and for each picture.
ROOM=8*1024**3    # Bytes that must be free before a scene is filmed.
NAME=re.compile(r'[a-z0-9]{1,40}')
STUFF=re.compile(r'[a-z0-9_]{0,30}')
SURE=dict(shine=(.25,1),metal=(0,1),glow=(0,20),rough=(0,1),alpha=(1,1),glass=(0,1),cloth=(0,1))    # The usual value and the highest.


class Unfit(screen.Broken):
    """This scene cannot be filmed in Blender. The message says why."""


def number(value,usual=None,low=-FAR,high=FAR):
    """A finite number inside the limits."""
    if value is None and usual is not None:
        return usual
    if type(value) is bool:
        value=int(value)
    if type(value) not in (int,float) or not math.isfinite(value):
        raise Unfit('a number of the 3D world is missing or wrong')
    return max(low,min(high,value))


def several(values,count,**limits):
    if not isinstance(values,list) or len(values)!=count or any(type(v) in (int,float) and abs(v)>FAR for v in values):
        raise Unfit('a place, turn or colour of the 3D world is wrong')
    return [number(value,**limits) for value in values]


def checked(shot,props=()):
    """One world with known fields only, each inside its limits. props are the names of the materials and lights it may use."""
    if not isinstance(shot,dict) or not isinstance(shot.get('things'),list) or not isinstance(shot.get('light'),dict):
        raise Unfit('the 3D world has the wrong form')
    if len(shot['things'])>THINGS:
        raise Unfit(f'there are more than {THINGS} things in one moment')
    colour=lambda value:several(value,3,low=0,high=1)
    known=lambda name:name if isinstance(name,str) and STUFF.fullmatch(name) and name in props else ''
    light,things=shot['light'],[]
    for thing in shot['things']:
        if not isinstance(thing,dict) or not NAME.fullmatch(str(thing.get('shape'))) or thing.get('picture') and not NAME.fullmatch(str(thing['picture'])):
            raise Unfit('a thing in the 3D world has the wrong form')
        things.append(dict(path=re.sub(r'[^0-9.]','',str(thing.get('path')))[:60],shape=thing['shape'],picture=thing.get('picture') or '',stuff=known(thing.get('stuff')),tile=number(thing.get('tile'),1,.02,50),m=several(thing.get('m'),16),color=colour(thing.get('color')),
                           soft=thing.get('soft') is True,shadow=thing.get('shadow') is not False,**{key:number(thing.get(key),usual,0,most) for key,(usual,most) in SURE.items()}))
    lamps=light.get('lamps') if isinstance(light.get('lamps'),list) else []
    return dict(eye=several(shot.get('from'),3),to=several(shot.get('to'),3),wide=number(shot.get('wide'),38,1,170),roll=number(shot.get('roll'),0),
                focus=several(shot['focus'],3) if shot.get('focus') else None,blur=number(shot.get('blur'),0,0,1),things=things,
                light=dict(back=colour(light['back']) if light.get('back') else None,sun=several(light.get('sun'),3),bright=number(light.get('bright'),1,0,20),ambient=number(light.get('ambient'),1,0,20),
                           far=number(light.get('far'),0,0),soft=number(light.get('soft'),1,0,20),shadow=bool(light.get('shadow')),place=known(light.get('place')),spin=number(light.get('spin'),0),seen=light.get('seen') is True,**{key:colour(light.get(key)) for key in ('sunColor','sky','ground','fog')},
                           lamps=[dict(at=several(lamp.get('at'),3),color=colour(lamp.get('color')),power=number(lamp.get('power'),6,0,2000)) for lamp in lamps[:4] if isinstance(lamp,dict)]))


def tape(page,assets,times,folder,props=()):
    """What the camera would see at these seconds: for each one a list of worlds."""
    folder.mkdir(parents=True,exist_ok=True)
    try:
        screen.draw(page,assets,times,folder,tape=folder)
    except screen.Broken as problem:
        if 'FILM:' in str(problem):
            raise Unfit(re.sub(r'.*?FILM: ?','',str(problem).splitlines()[0])) from None
        raise
    found=[]
    for n in range(len(times)):
        shots=json.loads((folder/f'tape-{n:04d}.json').read_text('utf8'))
        found.append([checked(shot,props) for shot in shots[:2]] if isinstance(shots,list) else [])
    for path in folder.glob('shape-*.bin'):
        size=path.stat().st_size
        if size>HEAVY or size%96 or not numpy.isfinite(numpy.fromfile(path,'<f4')).all():
            raise Unfit('a shape is too heavy or broken')
    for path in folder.glob('picture-*.png'):
        try:
            with Image.open(path) as picture:
                clean=picture.convert('RGBA')
        except (OSError,ValueError,Image.DecompressionBombError):
            raise Unfit('a picture in the 3D world is broken') from None
        clean.thumbnail((2048,2048))
        clean.save(path,compress_level=1)
    lost={f'shape-{t["shape"]}.bin' for shots in found for shot in shots for t in shot['things']}|{f'picture-{t["picture"]}.png' for shots in found for shot in shots for t in shot['things'] if t['picture']}
    if any(not (folder/name).is_file() for name in lost):
        raise Unfit('a shape or picture of the 3D world is missing')
    return found


def shots(page,assets,times,folder,percent=100,blur=False,props=None):
    """The finished pictures of the worlds, for each second a list. What is already there is not filmed again. blur is for seconds that follow each other as frames."""
    folder=folder.resolve()
    if (folder/'world.json').exists():
        found=json.loads((folder/'world.json').read_text('utf8'))
    else:
        shutil.rmtree(folder,ignore_errors=True)
        found=tape(page,assets,times,folder,props or ())
        part=folder/'world.part'
        part.write_text(json.dumps(found),'utf8')
        part.replace(folder/'world.json')
    paths=[[folder/f'shot-{n:04d}-{k}.{"jpg" if shot["light"]["back"] or shot["light"]["place"] and shot["light"]["seen"] else "png"}' for k,shot in enumerate(some)] for n,some in enumerate(found)]
    missing=lambda:[[n,k,str(path)] for n,some in enumerate(paths) for k,path in enumerate(some) if not path.exists() or not path.stat().st_size]
    while todo:=missing():
        request=folder/'request.json'
        request.write_text(json.dumps(dict(token=secrets.token_hex(8),folder=str(folder),todo=todo,percent=percent,blur=blur,rate=cut.RATE,props=props or {})),'utf8')
        try:
            done=subprocess.run([str(scenes.program()),'--background','--factory-startup','--disable-autoexec','--offline-mode','--python-exit-code','1','--python',str(Path(__file__).parent/'blender'/'film.py'),'--',str(request)],
                                capture_output=True,timeout=START+EACH*len(todo),creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            (folder/'said.txt').write_bytes(done.stdout[-6000:]+done.stderr[-6000:])
        except (OSError,subprocess.TimeoutExpired):
            pass
        finally:
            request.unlink(missing_ok=True)
        if len(missing())==len(todo):    # A laptop that slept may run out of time, but then it did get further.
            raise cut.CutError('Blender could not film a scene')
    return paths


def clip(page,assets,count,path,keep,props=None):
    """Like screen.clip, with the 3D worlds filmed. keep holds the finished pictures until the clip is there, so a stop loses nothing."""
    if shutil.disk_usage(keep.parent).free<ROOM:
        raise cut.CutError('There is not enough room to film')
    pictures=shots(page,assets,[n/cut.RATE for n in range(count)],keep,blur=True,props=props)
    screen.clip(page,assets,count,path,film=pictures)
    shutil.rmtree(keep,ignore_errors=True)


def draw(page,assets,times,out,scale=1,props=None,**more):
    """Like screen.draw, but the 3D worlds come from Blender."""
    place=out.parent/f'{out.name}-film'
    shutil.rmtree(place,ignore_errors=True)
    try:
        return screen.draw(page,assets,times,out,scale=scale,film=shots(page,assets,times,place,percent=max(5,round(scale*100)),props=props),**more)
    finally:
        shutil.rmtree(place,ignore_errors=True)
