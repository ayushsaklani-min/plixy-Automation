"""Draws scenes that ChatGPT wrote. Its code runs in a browser of its own, without internet, files or keys."""
import base64
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy
from PIL import Image,ImageFilter

from crew import cut

BROWSER=Path(os.environ['LOCALAPPDATA'])/'ORCHESTRA'/'stage'/'chrome-headless-shell.exe'    # Google's small Chrome for programs. The normal one starts too slowly.
STAGE=Path(__file__).parent/'stage'/'stage.mjs'
LONGEST=80_000    # Characters of code in one scene.
SIDE=3            # Browsers at the same time.
PATTERN,BACKDROP=8,40    # How much brightness must differ in a small block, or its colour from the backdrop, before something is there.
HOLD,STILL=4,.8    # Seconds a scene may stand still at once, and the part of it in all.
START,EACH,DEEP=25,.7,3    # Seconds a browser may take to begin, for each frame, and for each frame in 3D.


class Broken(Exception):
    """The code of a scene does not work. The message helps ChatGPT to correct it."""


def tools():
    """The browser and Node, or None if this laptop cannot draw scenes."""
    node=shutil.which('node') or 'C:/Program Files/nodejs/node.exe'
    return (node,str(BROWSER)) if BROWSER.is_file() and Path(node).is_file() else None


def address(path):
    raw=Path(path).read_bytes()
    if Path(path).suffix=='.bin':
        return 'data:application/octet-stream;base64,'+base64.b64encode(raw).decode()
    return f"data:image/{'png' if raw.startswith(bytes([137])+b'PNG') else 'jpeg'};base64,"+base64.b64encode(raw).decode()


SLOW='It took too long to draw'


def draw(html,assets,times,out,scale=1,first=0,words=False,patience=1,tape=None,film=None):
    """Draw the frames at these seconds as files. Returns what the browser said. tape is a folder that gets the 3D worlds as numbers instead, film has the finished pictures of them for each time."""
    found=tools()
    if not found:
        raise cut.CutError('The drawing browser or Node is missing on this laptop')
    if not isinstance(html,str) or not html.strip() or len(html)>LONGEST:
        raise Broken('the code is empty or too long')
    out.mkdir(parents=True,exist_ok=True)
    seconds=(START+(DEEP if 'SPACE' in html else EACH)*len(times))*patience
    home=tempfile.mkdtemp(prefix='stage-')
    request=dict(browser=found[1],home=home,html=html,assets={name:address(path) for name,path in assets.items()},times=list(times),
                 out=str(out.resolve()),scale=scale,first=first,seconds=seconds,words=words,tape=tape and str(tape.resolve()),film=film and [[str(path.resolve()) for path in some] for some in film])
    try:
        done=subprocess.run([found[0],str(STAGE)],input=json.dumps(request).encode(),capture_output=True,timeout=seconds+15,cwd=home,
                            env={key:os.environ[key] for key in ('SystemRoot','PATH') if key in os.environ},creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        said=json.loads(done.stdout.decode('utf8','replace').strip().splitlines()[-1])
    except (OSError,ValueError,IndexError,subprocess.TimeoutExpired) as problem:
        if isinstance(problem,subprocess.TimeoutExpired) and patience==1:
            return draw(html,assets,times,out,scale,first,words,3,tape,film)    # The laptop may only be busy.
        raise cut.CutError('The drawing browser stopped') from None
    finally:
        shutil.rmtree(home,ignore_errors=True)
    if said.get('problem')==SLOW and patience==1:
        return draw(html,assets,times,out,scale,first,words,3,tape,film)
    if 'problem' in said:
        raise Broken(said['problem'])
    return said


def movement(files):
    """How much the picture changes from one frame to the next, 0 to 255."""
    small=[numpy.asarray(Image.open(path).convert('L').resize((90,160)),float) for path in files]
    return round(float(numpy.mean([numpy.abs(a-b).mean() for a,b in zip(small,small[1:])])),2) if len(small)>1 else 0


def patterned(path):
    """Which small blocks of a picture have something in them. The largest plain area of one colour is the backdrop and has nothing."""
    blocks=numpy.asarray(Image.open(path).convert('RGB').resize((180,320)),float).reshape(32,10,18,10,3)
    grey,colour=blocks.mean(4),blocks.mean((1,3))
    plain=grey.max((1,3))-grey.min((1,3))<=PATTERN
    if not plain.any():
        return ~plain
    near=numpy.abs(colour[:,:,None]-colour[plain][None,None]).max(3)<=BACKDROP    # Each block next to each plain one
    return ~(plain&near[:,:,near[plain].sum(0).argmax()])


def filled(files):
    """The share of the screen with something in it, and the same for the lower third, in an ordinary moment of a scene."""
    seen=[patterned(path) for path in files]
    return tuple(round(float(numpy.median([part.mean() for part in parts])),2) for parts in (seen,[blocks[21:] for blocks in seen])) if seen else (0,0)


def like(files,others):
    """How alike the layout of two scenes is, 0 to 1: the share of what both have at the same place."""
    if not files or not others:
        return 0
    one,two=(numpy.mean([patterned(path) for path in some],0) for some in (files,others))
    return round(float(numpy.minimum(one,two).sum()/max(numpy.maximum(one,two).sum(),1e-6)),2)


def lively(said,count):
    """Refuse a clip that is black or stands still. A quiet hold is fine, so that a planned pause never costs the whole scene. said is the report of FFmpeg."""
    if 'black_start' in said:
        raise Broken('the picture is black for more than half a second')
    long=count/cut.RATE
    starts,ends=([float(at) for at in re.findall(rf'freeze_{name}: ([\d.]+)',said)] for name in ('start','end'))
    holds=[end-start for start,end in zip_longest(starts,ends,fillvalue=long)]    # A hold up to the last frame has no end.
    if holds and (max(holds)>HOLD or sum(holds)>STILL*long):
        raise Broken(f'nothing moves for {max(holds):.1f} seconds')


def clip(html,assets,count,path,film=None):
    """The whole scene as a clip of exactly count frames. film has the finished pictures of its 3D world for each frame."""
    frames=path.with_suffix('')
    shutil.rmtree(frames,ignore_errors=True)
    size=math.ceil(count/SIDE)
    parts=[range(n,min(n+size,count)) for n in range(0,count,size)]
    try:
        with ThreadPoolExecutor(SIDE) as pool:
            list(pool.map(lambda part:draw(html,assets,[n/cut.RATE for n in part],frames,first=part[0],**(dict(film=film[part[0]:part[-1]+1]) if film else {})),parts))
        cut.ffmpeg(['-framerate',cut.RATE,'-i',f'{frames.name}/%04d.jpg','-frames:v',count,'-vf','setsar=1,format=yuv420p','-an',*cut.X264,'-crf','15',path.name],path.parent)
        said=cut.ffmpeg(['-i',path.name,'-vf','blackdetect=d=0.6:pix_th=0.06:pic_th=0.98,freezedetect=n=-66dB:d=1.4','-an','-f','null','-'],path.parent)
    finally:
        shutil.rmtree(frames,ignore_errors=True)
    lively(said,count)
    if int(cut.facts(path)['streams'][0]['nb_frames'])!=count:
        raise cut.CutError('A drawn scene has the wrong length')


def spread(plane,far):
    """The average of every point and its neighbours up to far away."""
    for _ in (0,1):
        total=numpy.cumsum(numpy.pad(plane,((far+1,far),(0,0)),'edge'),0)
        plane=((total[2*far+1:]-total[:-2*far-1])/(2*far+1)).T
    return plane


def keyed(source):
    """A drawing without its plain green background, as colours and how solid each point is. None if the background was not green."""
    rgb=numpy.asarray(Image.open(source).convert('RGB'),float)
    edge=numpy.concatenate([rgb[:6].reshape(-1,3),rgb[:,:6].reshape(-1,3),rgb[:,-6:].reshape(-1,3)])
    if numpy.mean((edge[:,1]>edge[:,0]+60)&(edge[:,1]>edge[:,2]+60))<.85:
        return None
    back=numpy.median(edge,0)
    spill=(rgb[...,1]-numpy.maximum(rgb[...,0],rgb[...,2]))/(back[1]-max(back[0],back[2]))
    alpha=numpy.clip(1.06-1.12*spill,0,1)
    # Fur and hair are half see-through. If a point is a mix of the background and the solid colour beside it, that mix says how solid it is.
    solid=numpy.asarray(Image.fromarray(((spill<.02)*255).astype('uint8')).filter(ImageFilter.MinFilter(9)),float)/255
    beside,known=numpy.zeros_like(rgb),numpy.zeros(solid.shape,bool)
    for far in (3,9,27,81):
        weight=spread(solid,far)
        new=(weight>.004)&~known
        for n in range(3):
            beside[...,n][new]=spread(rgb[...,n]*solid,far)[new]/weight[new]
        known|=new
    way=beside-back
    mix=numpy.clip(((rgb-back)*way).sum(2)/numpy.maximum((way**2).sum(2),1),0,1)
    fits=numpy.clip(1.5-numpy.linalg.norm(rgb-back-mix[...,None]*way,axis=2)/30,0,1)*known
    alpha=numpy.where(solid>0,1,fits*mix+(1-fits)*alpha)
    alpha[alpha<.06]=0
    own=(rgb-(1-alpha[...,None])*back)/numpy.maximum(alpha[...,None],.06)    # Its colour without the background
    sure=numpy.where(known,numpy.clip(alpha*2.5-1,0,1),1)[...,None]
    colour=(sure*own+(1-sure)*beside).clip(0,255)
    most=numpy.maximum(colour[...,0],colour[...,2])
    rim=(spread((spill>.5)*1.,4)>0)&known    # Next to the background nothing is greener than the colour beside it. White hair stays white.
    hue=beside[...,1]/numpy.maximum(numpy.maximum(beside[...,0],beside[...,2]),1)
    most=numpy.where(rim,numpy.minimum(most,numpy.maximum(most*hue,(colour[...,0]+colour[...,2])/2)),most)
    colour[...,1]=numpy.minimum(colour[...,1],most)
    return numpy.dstack([colour,alpha*255]).round().astype('uint8')


def inside(picture):
    """The part of the picture that is not empty: top, bottom, left, right."""
    rows,columns=numpy.nonzero(picture[...,3]>25)
    return (rows.min(),rows.max()+1,columns.min(),columns.max()+1) if len(rows) else None


def cutout(source,path):
    """Take a drawing off its plain green background. Returns False if the background was not green."""
    picture=keyed(source)
    part=inside(picture) if picture is not None else None
    if not part:
        return False
    Image.fromarray(picture[part[0]:part[1],part[2]:part[3]]).save(path)
    return True


def poses(source,paths):
    """Cut four poses of one character out of a sheet with 2 columns and 2 rows, and lay them exactly over each other.
    Returns False if the sheet is not usable."""
    sheet=keyed(source)
    if sheet is None:
        return False
    def gap(full):    # The emptiest line near the middle
        near=range(int(len(full)*.42),int(len(full)*.58))
        least=min(full[n] for n in near)
        return min((n for n in near if full[n]==least),key=lambda n:abs(n-len(full)/2))
    solid=sheet[...,3]/255
    row,column=gap(solid.sum(1)),gap(solid.sum(0))
    cells=[sheet[:row,:column],sheet[:row,column:],sheet[row:,:column],sheet[row:,column:]]
    if any(inside(cell) is None or (cell[...,3]>25).mean()<.03 for cell in cells):
        return False
    high,wide=(2*max(cell.shape[n] for cell in cells) for n in (0,1))
    laid=[]
    for cell in cells:
        top,bottom,left,right=inside(cell)
        part=cell[top:bottom,left:right]
        page=numpy.zeros((high,wide,4),'uint8')
        y,x=high-high//4-len(part),wide//2-part.shape[1]//2    # Feet on one line
        page[y:y+len(part),x:x+part.shape[1]]=part
        if laid:
            small=[numpy.fft.rfft2(p[::4,::4,3]/255.) for p in (laid[0],page)]
            match=numpy.fft.irfft2(small[0]*small[1].conj(),laid[0][::4,::4,3].shape)
            far=[numpy.minimum(numpy.arange(n),n-numpy.arange(n)) for n in match.shape]
            match[(far[0][:,None]>high/32)|(far[1][None]>wide/32)]=-1    # A pose may differ, so it moves only a little.
            dy,dx=numpy.unravel_index(match.argmax(),match.shape)
            page=numpy.roll(page,[4*(dy-match.shape[0]*(dy>match.shape[0]/2)),4*(dx-match.shape[1]*(dx>match.shape[1]/2))],(0,1))
        laid.append(page)
    top,bottom,left,right=inside(numpy.maximum.reduce(laid))
    for page,path in zip(laid,paths):
        Image.fromarray(page[top:bottom,left:right]).save(path)
    return True


def cut_sides(path):
    """The sides where a cut-out drawing ends in a hard line, because the picture ended there."""
    solid=numpy.asarray(Image.open(path).convert('RGBA'))[...,3]>200
    return [name for name,line in (('top',solid[1]),('bottom',solid[-2]),('left',solid[:,1]),('right',solid[:,-2])) if line.mean()>.35]


EMPTY='#ff00ff'    # Behind a scene while it is checked, so that every place it leaves empty can be seen.


def empty(files):
    """The largest part of the picture that a scene leaves empty, 0 to 1."""
    most=0
    for path in files:
        rgb=numpy.asarray(Image.open(path).convert('RGB'),int)
        most=max(most,float(((rgb[...,0]>190)&(rgb[...,1]<80)&(rgb[...,2]>190)).mean()))
    return round(most,4)
