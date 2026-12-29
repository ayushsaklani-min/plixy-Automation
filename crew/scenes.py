"""Our own 3D scenes. ChatGPT names a scene and fills in a few blanks. Everything else is code we wrote."""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import subprocess

from crew import cut,letters,voice

BLENDER=Path('C:/Program Files/Blender Foundation')
SHORTEST,LONGEST=2,8       # Seconds one scene may last.
LEAD,REST=1,.8             # Seconds a scene needs before and after its moment.
START,EACH=60,4            # Seconds Blender may take to begin, and for each frame.
# A little light spills over the bright parts, then the colours are finished. The same for every scene.
FINISH=("format=gbrp,split[a][b];[b]curves=all='0/0 0.55/0 1/1',scale=270:480,gblur=sigma=11,scale=1080:1920:flags=bicubic,"
        "colorchannelmixer=rr=1:gg=.62:bb=.28[g];[a]scale=1080:1920[a2];[a2][g]blend=all_mode=screen:all_opacity=.85,format=yuv420p,"
        "eq=gamma=1.16:contrast=1.05:saturation=1.08,vignette=PI/7,setsar=1,format=yuv420p")


@dataclass(frozen=True)
class Scene:
    shows:str          # for ChatGPT
    letters:int        # the longest text that is still easy to read
    cameras:tuple
    lights:tuple


LIBRARY=dict(chip=Scene('A dark circuit board. Light runs along the tracks into one chip, and at the moment a word lights up on it. For computers, AI, code, hacking, secrets inside a machine.',
                        14,('fly_in','above','around'),('cold','warm')))


def token(text):
    return re.findall(rf'[\w{letters.MARKS}]+(?:[.,]\d+)*',text.casefold().translate(letters.JOINERS))


def said(line,script):
    """True if this line is copied from one approved sentence, with nothing left out."""
    part,whole=token(line),token(script['title'])+['\n']+[w for beat in script['beats'] for part in voice.sentences(beat['say']) for w in [*token(part),'\n']]
    return bool(part) and any(whole[n:n+len(part)]==part for n in range(len(whole)))


def check(filled,script):
    """Return the scene with only what it may contain, or refuse it."""
    name,words=filled.get('scene'),filled.get('words')
    scene=LIBRARY.get(name) if isinstance(name,str) else None
    if not scene or filled.get('camera') not in scene.cameras or filled.get('light') not in scene.lights:
        raise cut.Unusable
    words=' '.join(words.split()) if isinstance(words,str) else ''
    if len(words)>scene.letters or not said(words,script):
        raise cut.Unusable
    seconds,moment=filled.get('seconds'),filled.get('moment')
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in (seconds,moment)) or not SHORTEST<=seconds<=LONGEST:
        raise cut.Unusable
    return dict(scene=name,words=words,camera=filled['camera'],light=filled['light'],seconds=seconds,
                moment=round(max(LEAD,min(moment,seconds-REST)),3))


def program():
    found=sorted(BLENDER.glob('Blender */blender.exe'))
    if not found:
        raise cut.CutError('Blender is not installed on this laptop')
    return found[-1]


def stills(filled,frames,folder,percent=100):
    """Draw these frames of a scene. Frames that are already there are kept, so a stop never loses finished work."""
    folder=folder.resolve()    # Blender would read a short path from its own folder.
    folder.mkdir(parents=True,exist_ok=True)
    paths=[folder/f'{n:04d}.jpg' for n in frames]
    todo=[(n,str(path)) for n,path in zip(frames,paths) if not path.exists() or not path.stat().st_size]
    if not todo:
        return paths
    request=folder/'request.json'
    request.write_text(json.dumps(dict(token=secrets.token_hex(8),filled=filled,todo=todo,percent=percent,rate=cut.RATE)),'utf8')
    try:
        done=subprocess.run([str(program()),'--background','--factory-startup','--disable-autoexec','--offline-mode','--python-exit-code','1',
                             '--python',str(Path(__file__).parent/'blender'/'draw.py'),'--',str(request)],
                            capture_output=True,timeout=START+EACH*len(todo),creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    except (OSError,subprocess.TimeoutExpired):
        raise cut.CutError('Blender stopped or took too long') from None
    finally:
        request.unlink(missing_ok=True)
    if done.returncode or any(not path.exists() or not path.stat().st_size for path in paths):
        raise cut.CutError('Blender could not finish a scene')
    return paths


def render(filled,folder):
    """The whole scene as one clip. The same scene is never drawn twice."""
    count=cut.frames(filled['seconds'])
    name='scene-'+hashlib.sha256(json.dumps(filled,sort_keys=True).encode()).hexdigest()[:20]
    clip,frames=folder/f'{name}.mp4',folder/name
    if clip.exists():
        return clip
    ready=lambda:sum(path.stat().st_size>0 for path in frames.glob('[0-9][0-9][0-9][0-9].jpg'))
    while True:
        before=ready()
        try:
            stills(filled,range(count),frames)
            break
        except cut.CutError:
            if ready()==before:    # A laptop that slept ran out of time, but it did get further.
                raise
    part=folder/f'{name}.part.mp4'
    cut.ffmpeg(['-framerate',cut.RATE,'-start_number',0,'-i',f'{name}/%04d.jpg','-vf',FINISH,'-frames:v',count,'-an',*cut.X264,'-crf','16',part.name],folder)
    part.replace(clip)
    shutil.rmtree(frames,ignore_errors=True)
    return clip
