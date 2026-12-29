"""Turns shots, cards, words and sound into one vertical video with FFmpeg, and checks the result."""
import functools
import json
import math
from pathlib import Path
import re
import subprocess
import unicodedata
import wave

import numpy
from PIL import Image,ImageDraw,ImageFont,features

from crew import letters

W,H,RATE=1080,1920,30
SOUND=48000
FONT='C:/Windows/Fonts/segoeuib.ttf'
SERIF='C:/Windows/Fonts/georgiab.ttf'    # Titles
# Files, the place of the bold letters in them, and their name. The first one that has every letter of a text is used.
FACES=((FONT,0,'Segoe UI'),('C:/Windows/Fonts/Nirmala.ttc',1,'Nirmala UI'),('C:/Windows/Fonts/malgunbd.ttf',0,'Malgun Gothic'),('C:/Windows/Fonts/ebrimabd.ttf',0,'Ebrima'))
WIDEST=880                              # Keeps words clear of the buttons on the right.
PLACE=dict(low=1400,middle=1010)        # The middle of the caption. Both leave the bottom quarter free.
SIZE=dict(normal=80,larger=96)
LOUD=-15                                # Loudness of the finished sound, as the video apps play it.
# How one scene may lead into the next, and FFmpeg's name for it.
CHANGES=dict(cut='',melt='fade',push='slideleft',back='slideright',up='slideup',down='slidedown',zoom='zoomin',circle='circleopen',close='circleclose',wipe='smoothleft',tear='diagtl',doors='horzopen',flash='fadewhite',pixels='pixelize',clock='radial')
BLEND=6                                 # Frames in which one picture melts into the next.
SLOWEST=20                              # A clip with fewer frames a second cannot look smooth.
MOST=5                                  # Words in one caption
TITLE_ENDS=2.05
BED=dict(off=0,quiet=-44,normal=-37)    # Loudness of our own background sound, in decibels. The voice is at -20.
X264=['-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-r',str(RATE)]
LOCAL=['-protocol_whitelist','file']    # A downloaded file may not make FFmpeg open anything else.


class Unusable(Exception):
    """This picture cannot be shown. Another one may work."""


class CutError(Exception):
    """The video could not be made. The message is safe to show."""


def ffmpeg(arguments,folder,seconds=300):
    """Run FFmpeg and return what it reported."""
    try:
        done=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-y',*map(str,arguments)],cwd=folder,capture_output=True,timeout=seconds,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError,subprocess.TimeoutExpired):
        raise CutError('FFmpeg stopped or took too long') from None
    if done.returncode:
        raise CutError('FFmpeg could not finish a step')
    return done.stderr.decode('utf8','replace')


def facts(path):
    try:
        done=subprocess.run(['ffprobe','-v','error',*LOCAL,'-show_streams','-show_format','-of','json',str(path)],capture_output=True,timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
        return json.loads(done.stdout)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        return {}


# Pictures

def frames(seconds):
    return round(seconds*RATE)


def move(count,zoom,out=False):
    """A slow push in or pull out. Working at twice the size keeps it from shaking."""
    progress=f'(1-on/{count})' if out else f'on/{count}'
    return f"scale={W*2}:{H*2},zoompan=z='1+{zoom}*{progress}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={count}:s={W}x{H}:fps={RATE}"


def inside(source,start,seconds):
    """A crop that leaves out black bars inside a clip, or nothing. A picture that is mostly dark stays as it is."""
    seen=ffmpeg(['-ss',f'{start:.2f}','-t',f'{seconds:.2f}',*LOCAL,'-f','mp4','-i',source,'-an','-vf','fps=2,scale=640:360,cropdetect=limit=20:round=2:reset=0','-f','null','-'],Path(source).parent)
    found=re.findall(r'crop=(\d+):(\d+):(\d+):(\d+)',seen)    # Negative sizes, from a clip that is all black, do not fit.
    if not found:
        return ''
    wide,high,left,top=map(int,found[-1])
    if (wide,high)==(640,360) or wide<640*.65 or high<360*.65:
        return ''
    right,below=left+wide,top+high
    left,top=(edge+2 if edge else 0 for edge in (left,top))    # The edge of a bar is soft.
    right,below=right-2*(right<640),below-2*(below<360)
    return f'crop=iw*{(right-left)/640:.4f}:ih*{(below-top)/360:.4f}:iw*{left/640:.4f}:ih*{top/360:.4f},'


def shot(source,kind,count,out,turn=0):
    """One piece of exactly count frames. A later turn shows another part of the same picture."""
    if kind=='video':
        try:
            found=facts(source)
            lasts=float(found['format']['duration'])
            above,below=map(int,next(s for s in found['streams'] if s['codec_type']=='video')['avg_frame_rate'].split('/'))
            pace=RATE*math.ceil(above/below/RATE-.01)/(above/below)    # A little faster, so that every frame is a new one.
        except (KeyError,ValueError,StopIteration,ZeroDivisionError):
            raise Unusable from None
        if above/below<SLOWEST:
            raise Unusable
        seconds,big=count/RATE*pace,1+.12*(turn%2)
        start=max(0,min(turn*seconds,lasts-seconds-.2))
        given=['-ss',f'{start:.2f}',*LOCAL,'-stream_loop','-1','-f','mp4','-i',source]
        try:
            clean=inside(source,start,min(seconds,lasts))
        except CutError:
            raise Unusable from None
        look=f'{clean}settb=1/90000,setpts=PTS/{pace:.6f},fps={RATE},scale={round(W*big/2)*2}:{round(H*big/2)*2}:force_original_aspect_ratio=increase,crop={W}:{H}'
    else:
        given=[*LOCAL,'-i',source]
        look=(f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},' if kind=='photo' else '')+move(count,.09 if kind=='photo' else .03,turn%2)
    try:
        ffmpeg([*given,'-an','-vf',look+',setsar=1,format=yuv420p','-frames:v',count,*X264,'-crf','16',out],out.parent)
        found=ffmpeg(['-i',out,'-vf','blackdetect=d=0.6:pix_th=0.06:pic_th=0.98,freezedetect=n=-60dB:d=1.4','-an','-f','null','-'],out.parent)
        made=int(facts(out)['streams'][0]['nb_frames'])
    except (CutError,KeyError,IndexError,ValueError):
        raise Unusable from None
    if made!=count or 'black_start' in found or 'freeze_start' in found:
        raise Unusable


def font(size,face=FONT):
    return ImageFont.truetype(face,size,next((place for path,place,_ in FACES if path==face),0))


@functools.lru_cache(4000)
def has(face,sign):
    """True if a font can draw this sign and not only an empty box."""
    drawn=lambda c:(found:=font(40,face).getmask(c)).size+(bytes(found),)
    return drawn(sign)!=drawn('\U0010ffff')


def face(text,wanted=FONT):
    """The font for a text: the wanted one if it has all its letters."""
    signs={c for c in text if letters.ours(c)}
    return next((path for path in (wanted,*(path for path,_,_ in FACES)) if all(has(path,c) for c in signs)),wanted)


def card(lines,out):
    """Our own picture: up to three short lines, the first one in the accent colour."""
    if not features.check('raqm') and any(unicodedata.category(c)[0]=='M' for line in lines for c in line):
        raise Unusable    # Letters that join would come out broken.
    ramp=numpy.linspace(0,1,H)[:,None,None]
    grain=numpy.random.default_rng(7).normal(0,2.2,(H,W,1))
    across,down=numpy.meshgrid(numpy.linspace(-1,1,W),numpy.linspace(-1,1,H))
    light=(1.25-.6*numpy.clip(numpy.hypot(across,down+.1),0,1))[:,:,None]    # Brighter behind the words, like a lamp.
    picture=Image.fromarray(numpy.clip(numpy.array([12,40,47])*(1-ramp)*light+numpy.array([6,19,23])*ramp*light+grain,0,255).astype('uint8'))
    draw,rows=ImageDraw.Draw(picture),[]
    for place,line in enumerate(lines):
        size=170 if place==0 else 96
        look=face(line,SERIF if place==0 else FONT)
        while size>30 and draw.textlength(line,font(size,look))>WIDEST:
            size-=4
        rows.append((line,size,look))
    y=860-sum(size*1.3 for _,size,_ in rows)/2
    for place,(line,size,look) in enumerate(rows):
        draw.text((W/2,y+size*.65),line,font=font(size,look),anchor='mm',fill=(255,166,74) if place==0 else (240,240,240))
        y+=size*1.3
    draw.rectangle((W/2-60,y+20,W/2+60,y+26),fill=(255,166,74))
    picture.save(out)


# Words

AMBER='&H4AA6FF'


def wrap(words,size,look=None):
    """One or two lines that fit, as even as possible, or nothing."""
    letter=font(size,look or face(' '.join(words)))
    wide=lambda part:letter.getlength(' '.join(part))
    if wide(words)<=WIDEST and len(words)<5:
        return [' '.join(words)]
    cuts=[(max(wide(words[:n]),wide(words[n:])),n) for n in range(1,len(words))]
    best=min(cuts,default=(WIDEST+1,0))
    if best[0]<=WIDEST:
        return [' '.join(words[:best[1]]),' '.join(words[best[1]:])]
    return [' '.join(words)] if wide(words)<=WIDEST or len(words)==1 else None


def phrases(sentence,size,look=None):
    """Captions of one or two lines. Together they are exactly the sentence."""
    found,look=[[]],look or face(sentence)
    for word in sentence.split():
        now=found[-1]
        if now and (len(now)>=MOST or not wrap(now+[word],size,look) or len(now)>=2 and now[-1][-1] in ',;:—–'):
            found.append([])
        found[-1].append(word)
    if len(found)>1 and len(found[-1])==1 and len(found[-2])>3:    # Never leave one word alone.
        found[-1].insert(0,found[-2].pop())
    return found


def spoken(part,start,end,total):
    """When each word starts and ends. Long words take longer, and a comma gives the voice time to breathe."""
    times,long=[],end-start
    for word in part:
        after=start+long*weight(word)/total
        times.append((start,after))
        start=after
    return times


def heard(times,start,end):
    """Measured word starts as (start, end), or nothing when they cannot be right."""
    edges=[start,*(start+t for t in times[1:]),end]
    return list(zip(edges,edges[1:])) if times and all(b-a>=.02 for a,b in zip(edges,edges[1:])) else []


def times(sentence,start,end,measured=()):
    """When each word of a sentence is said: measured if we can, or else estimated."""
    words=sentence.split()
    return (heard(measured,start,end) if len(measured)==len(words) else []) or spoken(words,start,end,sum(map(weight,words)))


def read(sentence,start,end,measured,numbers):
    """A sentence as viewers read it, with its numbers in digits, and when each word starts, counted from the start of the sentence."""
    said=[dict(w=w,at=a-start,end=b-start) for w,(a,b) in zip(sentence.split(),times(sentence,start,end,measured))]
    shown=letters.merged(said,numbers)
    return ' '.join(p['w'] for p in shown),[p['at'] for p in shown]


def weight(word):
    return len(word)+2+(3 if word[-1] in ',;:—–' else 0)


def headline(title):
    """The title in one to four lines that fit, and its size."""
    look=face(title,SERIF)
    for size in range(104,20,-6):
        lines=[]
        for word in title.split():
            if lines and font(size,look).getlength(f'{lines[-1]} {word}')<=WIDEST:
                lines[-1]+=' '+word
            else:
                lines.append(word)
        if len(lines)<=4 and all(font(size,look).getlength(line)<=WIDEST for line in lines):
            break
    return lines,size


def stamp(seconds):
    hundredths=round(seconds*100)
    return f'{hundredths//360000}:{hundredths//6000%60:02}:{hundredths//100%60:02}.{hundredths%100:02}'


def ass(color):
    """A #rrggbb colour as the caption file writes it."""
    return f'&H00{color[5:7]}{color[3:5]}{color[1:3]}'.upper()


def titles(lines,labels,out,size='normal',place='low',title='',colors=None):
    """The caption file. lines and labels are (start, end, words). Each word lights up when it is spoken.
    A line may also carry the measured start of each word, counted from the start of the line.
    colors are those of the video, so that captions belong to it."""
    points=SIZE[size]
    ink,lit_up,edge=[ass(colors[key]) for key in ('ink','accent','back')] if colors else ('&H00FFFFFF',AMBER,'&H30100804')
    rows,look=[],face(' '.join(sentence for _,_,sentence,*_ in lines))
    name=lambda path:next(name for file,_,name in (*FACES,(SERIF,0,'Georgia')) if file==path)
    safe=lambda text:text.replace('\\','/').replace('{','(').replace('}',')')
    def add(style,start,end,x,y,words,more=''):
        rows.append(f'Dialogue: 0,{stamp(start)},{stamp(end)},{style},,0,0,0,,{{\\pos({x},{y}){more}}}{words}')
    for start,end,sentence,*measured in lines:
        parts=phrases(sentence,points,look)
        words=times(sentence,start,end,*measured)
        for part in parts:
            lit_at,words=words[:len(part)],words[len(part):]
            shown=wrap(part,points,look) or [' '.join(part)]
            widest=max(font(points,look).getlength(line) for line in shown)
            small=f'\\fs{int(points*WIDEST/widest)}' if widest>WIDEST else ''    # Only a single very long word needs this.
            for lit,(at,after) in enumerate(lit_at):
                count=iter(range(len(part)))
                text=r'\N'.join(' '.join(rf'{{\c{lit_up}&}}{safe(w)}{{\c{ink if colors else '&HFFFFFF'}&}}' if next(count)==lit else safe(w) for w in line.split()) for line in shown)
                add('Caption',at,after,W//2-20,PLACE[place],text,small+(r'\fscx94\fscy94\t(0,110,\fscx100\fscy100)' if lit==0 else ''))
    for start,end,words in labels:
        add('Label',start,end,64,250,safe(words))
    shown,points_=headline(title) if title else ([],0)
    for n,line in enumerate(shown):    # Each line rises into place from behind its own edge.
        y,high,at=330+n*round(points_*1.17),round(points_*1.17),.12+n*.14
        line=safe(line)
        if n==len(shown)-1:
            before,_,last=line.rpartition(' ')
            line=(before+' ' if before else '')+rf'{{\i1\c{AMBER}&}}{last}'
        rows.append(f'Dialogue: 0,{stamp(at)},{stamp(TITLE_ENDS)},Title,,0,0,0,,{{\\clip(0,{y-6},{W},{y+high+4})\\move(96,{y+high},96,{y},0,330)\\fad(0,180)}}{line}')
    out.write_text(f'''[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
ScaledBorderAndShadow: yes
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{name(look)},{points},{ink},&H00FFFFFF,{edge},&H80000000,-1,0,0,0,100,100,0,0,1,4,2,5,0,0,0,1
Style: Title,{name(face(title,SERIF))},{points_ or 104},&H00F4F7F8,&H00FFFFFF,&H40100A06,&H0,-1,0,0,0,100,100,-1,0,1,3,0,7,0,0,0,1
Style: Label,Segoe UI,34,&H20FFFFFF,&H00FFFFFF,&H60000000,&H80000000,0,0,0,0,100,100,1,0,1,2,1,4,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''+'\n'.join(rows)+'\n',encoding='utf8')


# Sound

def level(samples,decibels):
    loud=numpy.sqrt(numpy.mean(samples**2)) if len(samples) else 0
    return samples*(10**(decibels/20)/loud) if loud else samples


def save(path,samples,rate):
    with wave.open(str(path),'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((numpy.clip(samples,-1,1)*32767).astype('<i2').tobytes())


def silence(path):
    """The seconds of silence at the end of a recording."""
    with wave.open(str(path),'rb') as sound:
        line,rate=numpy.abs(numpy.frombuffer(sound.readframes(sound.getnframes()),'<i2')/32768),sound.getframerate()
    loud=numpy.flatnonzero(line>max(.01,line.max(initial=0)*.03))
    return (len(line)-1-loud[-1])/rate if len(loud) else 0


def narration(parts,seconds,out):
    """Lay spoken lines on one track. parts are (start, file)."""
    track,rate=None,0
    for start,path in parts:
        with wave.open(str(path),'rb') as sound:
            rate=sound.getframerate()
            line=numpy.frombuffer(sound.readframes(sound.getnframes()),'<i2')/32768
        if track is None:
            track=numpy.zeros(round(seconds*rate)+rate)
        track[round(start*rate):][:len(line)]+=line[:len(track)-round(start*rate)]
    save(out,level(track[:round(seconds*rate)],-20),rate)


def bed(seconds,seed,decibels,out,moments=()):
    """A low, slowly moving hum, and a deep beat with a soft bell at each moment. Every sample is made here, so nobody else has rights to it."""
    luck=numpy.random.default_rng(seed)
    t=numpy.arange(round(seconds*SOUND))/SOUND
    root=luck.choice([49.0,51.9,55.0,58.3])
    sound=numpy.zeros(len(t))
    for ratio,strength in ((1,1),(1.5,.55),(2,.5),(3,.22),(4.76,.08)):
        for drift in (-.13,.17):
            slow=.6+.4*numpy.sin(2*numpy.pi*luck.uniform(.03,.09)*t+luck.uniform(0,6))
            sound+=strength*slow*numpy.sin(2*numpy.pi*(root*ratio+drift)*t+luck.uniform(0,6))
    fade=numpy.minimum(1,numpy.minimum(t/1.5,(seconds-t)/1.5))
    def hit(at,tone,lasts,drop=0):
        after=numpy.maximum(t-at,0)
        return (t>=at)*numpy.exp(-after/lasts)*numpy.sin(2*numpy.pi*(tone*after+drop*(1-numpy.exp(-after*18))/18))*numpy.clip(after/.004,0,1)
    accents=sum((.30*hit(at,46,.13,60)+.18*hit(at+.24,46,.13,60)+sum(high*hit(at+.02,tone,1.5) for tone,high in ((440,.024),(554.4,.018),(659.3,.016),(880,.008)))
                 for at in moments),numpy.zeros(len(t)))
    save(out,(level(sound,decibels)+accents)*fade if decibels else sound*0,SOUND)


def mix(folder):
    """Voice and background in one file, with one loudness change for all of it. This is never done together with the pictures:
    FFmpeg then loses whole seconds of the voice, and its own loudness filter raises soft words and leaves a small gap near the end."""
    ffmpeg(['-i','voice.wav','-i','bed.wav','-filter_complex',
            f'[0:a]aresample={SOUND},asplit[a][key];[1:a][key]sidechaincompress=threshold=0.02:ratio=4:attack=30:release=500[b];[a][b]amix=inputs=2:normalize=0[s]',
            '-map','[s]','-c:a','pcm_f32le','mixed.wav'],folder)
    loud=loudness(ffmpeg(['-i','mixed.wav','-af','ebur128','-f','null','-'],folder))
    ffmpeg(['-i','mixed.wav','-af',f'volume={LOUD-loud if loud>-60 else 0:.2f}dB,alimiter=limit=0.84:level=0:latency=1','-ar',SOUND,'-c:a','pcm_s16le','sound.wav'],folder)
    (folder/'mixed.wav').unlink()


def loudness(said):
    """What FFmpeg's meter said at the end."""
    found=re.findall(r'I:\s+(-?[\d.]+) LUFS',said)
    return float(found[-1]) if found else -70


# The whole video

def join(shots,seconds,folder,changes=()):
    """Put everything together. shots are (file, frames), and a file may have BLEND frames more for the melt into the next one.
    changes says how each leads into the next, normally by melting. words.ass, voice.wav and bed.wav are already in the folder."""
    count,at,last=len(shots),0,'p0'
    chain=[f'[{n}:v]fps={RATE},settb=1/{RATE},tpad=stop={BLEND}:stop_mode=clone,trim=end_frame={long+BLEND*(n<count-1)},setpts=PTS-STARTPTS[p{n}]' for n,(_,long) in enumerate(shots)]
    for n,(_,long) in enumerate(shots[:-1],1):
        at+=long
        name=CHANGES.get(changes[n-1] if n<=len(changes) else 'melt','')
        chain.append(f'[{last}][p{n}]xfade=transition={name or "fade"}:duration={(BLEND if name else 1)/RATE:.6f}:offset={at/RATE:.6f}[m{n}]')
        last=f'm{n}'
    mix(folder)
    ffmpeg([*(part for path,_ in shots for part in ('-i',path.name)),'-i','sound.wav','-filter_complex',
            ';'.join(chain)+f';[{last}]ass=words.ass,format=yuv420p[v]','-map','[v]','-map',f'{count}:a','-t',f'{seconds:.3f}',
            *X264,'-crf','19','-c:a','aac','-b:a','192k','-ar',SOUND,'-movflags','+faststart','full.mp4'],folder,600)
    ffmpeg(['-i','full.mp4','-vf','scale=720:1280',*X264,'-crf','26','-maxrate','3M','-bufsize','6M','-c:a','aac','-b:a','128k','-movflags','+faststart',
            'phone.mp4'],folder,600)
    return folder/'full.mp4',folder/'phone.mp4'


def check(path,seconds):
    """Refuse a video that is broken, silent, too loud, dark or stuck."""
    found=facts(path)
    kinds={s.get('codec_type'):s for s in found.get('streams',[])}
    picture=kinds.get('video',{})
    if (picture.get('width'),picture.get('height'))!=(W,H) or 'audio' not in kinds:
        raise CutError('The finished video has the wrong size or no sound')
    if abs(float(found['format']['duration'])-seconds)>.3:
        raise CutError('The finished video has the wrong length')
    said=ffmpeg(['-xerror','-i',path,'-vf','blackdetect=d=1:pix_th=0.06:pic_th=0.98,freezedetect=n=-60dB:d=3','-af','ebur128','-f','null','-'],Path(path).parent)
    if 'black_start' in said or 'freeze_start' in said:
        raise CutError('The finished video has a black or frozen part')
    if not -19<=loudness(said)<=-11:
        raise CutError('The finished video is too quiet or too loud')
    unbroken(path,seconds)


def unbroken(path,seconds):
    """Refuse a video in which a part of the sound is missing. A player is silent there, but the length still looks right."""
    try:
        done=subprocess.run(['ffprobe','-v','error',*LOCAL,'-select_streams','a:0','-show_entries','packet=pts_time','-of','csv=p=0',str(path)],
                            capture_output=True,timeout=60,creationflags=subprocess.CREATE_NO_WINDOW)
        times=[float(line.strip(b',')) for line in done.stdout.split()]
    except (OSError,ValueError,subprocess.TimeoutExpired):
        times=[]
    if not times or max(after-before for before,after in zip([0,*times],[*times,seconds]))>.06:    # A piece of sound lasts .02 seconds.
        raise CutError('The finished video has a part without sound')
