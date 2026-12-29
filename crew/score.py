"""Music and sounds for one video. Every sample is made here, so nobody else has rights to it."""
import re

import numpy

from crew import cut

R=cut.SOUND
A4=440.0
# Each mood: chords as steps from its root note, how the notes are played, and how hard the beat is.
MOODS=dict(
    wonder=dict(root=45,chords=((0,7,12,16,19),(-4,3,8,12,20),(3,10,15,19,22),(-2,5,10,14,21)),notes='rise',beat=.10,bright=.9),
    tense=dict(root=43,chords=((0,7,12,15),(0,8,12,15),(-2,5,10,13),(1,8,13,16)),notes='pulse',beat=.30,bright=.35),
    bright=dict(root=48,chords=((0,7,12,16),(7,14,19,23),(9,16,21,24),(5,12,17,21)),notes='pluck',beat=.22,bright=1.0),
    calm=dict(root=41,chords=((0,7,12,16),(5,12,16,21),(-3,4,9,16),(2,9,14,17)),notes='slow',beat=0,bright=.5),
    drive=dict(root=45,chords=((0,7,12,15),(-4,3,8,12),(-2,5,10,14),(-5,2,7,11)),notes='pluck',beat=.38,bright=.8))
# What Maker may choose for each video. A chord name such as F#m7 is read by our own code.
LEADS=('pluck','piano','bells','marimba','strings','organ','synth','flute')
NOTES=('rise','fall','pulse','pluck','slow','none')
PADS=('warm','glass','deep','none')
BEATS=dict(none=('','',''),soft=('x...x...x...x...','','..x...x...x...x.'),heart=('x..x............','',''),four=('x...x...x...x...','....x.......x...','..x...x...x...x.'),
           broken=('x.....x...x.....','....x.......x..x','x.x.x.x.x.x.x.x.'),march=('x.......x.......','x..xx.x.x..xx.xx',''),swing=('x.....x.x.......','....x.......x...','x..xx..xx..xx..x'),clock=('','','x...x...x...x...'))
USUAL=dict(wonder=('pluck','soft','warm'),tense=('synth','soft','warm'),bright=('pluck','soft','warm'),calm=('pluck','none','warm'),drive=('pluck','four','warm'))
CHORD=re.compile(r'([A-G])([#b]?)((?:maj|min|dim|aug|sus|add|m|M|[0-9#b+()-]){0,12})(?:/[A-G][#b]?)?\Z')
STEPS={'':(0,4,7),'m':(0,3,7),'maj7':(0,4,7,11),'maj9':(0,4,7,11,14),'m7':(0,3,7,10),'m9':(0,3,7,10,14),'dim':(0,3,6),'aug':(0,4,8),'sus2':(0,2,7),'sus4':(0,5,7),'add9':(0,4,7,14),'7':(0,4,7,10),'9':(0,4,7,10,14),'6':(0,4,7,9),'m6':(0,3,7,9),'m7b5':(0,3,6,10),'7sus4':(0,5,7,10),'madd9':(0,3,7,14),'maj':(0,4,7),'5':(0,7)}
SOUNDS=('whoosh','pop','tick','boom','bell','rise','glitch','shimmer')
MOST=60    # Sounds in one video


def tune(wish,old=None):
    """The music Maker asked for, checked. What is missing or wrong stays as it was, or follows the mood."""
    wish=wish if isinstance(wish,dict) else {}
    good=dict(old or dict(mood='wonder',tempo=96))
    if wish.get('mood') in MOODS:
        good['mood']=wish['mood']
    tempo=wish.get('tempo')
    tempo=int(tempo) if isinstance(tempo,str) and re.fullmatch(r'[0-9]{2,3}',tempo) else tempo
    if type(tempo) in (int,float) and 60<=tempo<=150:
        good['tempo']=tempo
    chords=wish.get('chords')
    chords=[c for c in chords if isinstance(c,str) and CHORD.match(c)][:8] if isinstance(chords,list) else []
    if len(chords)>1:
        good['chords']=chords
    for key,allowed in (('lead',LEADS),('notes',NOTES),('beat',BEATS),('pad',PADS)):
        if isinstance(wish.get(key),str) and wish[key] in allowed:
            good[key]=wish[key]
    return good


def chord(name):
    """The notes of a chord name, from low to high."""
    letter,sign,kind=CHORD.match(name).groups()
    root=(dict(C=0,D=2,E=4,F=5,G=7,A=9,B=11)[letter]+dict(zip(('#','b',''),(1,-1,0)))[sign]-5)%12+41
    kind=re.sub(r'[()]','',kind).replace('min','m').replace('M','maj')
    steps=next(STEPS[kind[:n]] for n in range(len(kind),-1,-1) if kind[:n] in STEPS)    # An unusual chord becomes its nearest simple one.
    return [root,*(root+12+step for step in steps),*([root+24] if len(steps)<4 else [])]


def pitch(step):
    return A4*2**((step-69)/12)


def clock(seconds):
    return numpy.arange(max(1,int(seconds*R)))/R


def tone(frequency,seconds,fade):
    t=clock(seconds)
    return (numpy.sin(2*numpy.pi*frequency*t)+.3*numpy.sin(4*numpy.pi*frequency*t)+.1*numpy.sin(6*numpy.pi*frequency*t))*numpy.exp(-t/fade)*numpy.clip(t/.004,0,1)


def played(lead,step,seconds,luck):
    """One note on an instrument."""
    f,t=pitch(step),clock(seconds)
    if lead=='piano':
        return sum(a*numpy.sin(2*numpy.pi*f*n*t)*numpy.exp(-t*n/.6) for n,a in ((1,1),(2,.5),(3,.22),(4,.12),(6,.05)))*numpy.clip(t/.003,0,1)
    if lead=='bells':
        return sum(a*numpy.sin(2*numpy.pi*f*n*t)*numpy.exp(-t*n/1.1) for n,a in ((1,.8),(2.76,.4),(5.4,.2)))*numpy.clip(t/.002,0,1)
    if lead=='marimba':
        return (numpy.sin(2*numpy.pi*f*t)*numpy.exp(-t/.16)+.4*numpy.sin(2*numpy.pi*f*3.93*t)*numpy.exp(-t/.04))*numpy.clip(t/.002,0,1)
    held=numpy.clip(t/.09,0,1)*numpy.clip((seconds-t)/.12,0,1)
    if lead=='strings':
        wave=2*numpy.pi*f*t+.012*f/5*numpy.sin(2*numpy.pi*5*t)
        return .6*sum(numpy.sin(n*wave)/n**1.4 for n in range(1,7))*held
    if lead=='organ':
        return .5*sum(a*numpy.sin(2*numpy.pi*f*n*t) for n,a in ((1,1),(2,.6),(3,.3),(4,.25)))*held
    if lead=='flute':
        return (numpy.sin(2*numpy.pi*f*t+.12*numpy.sin(2*numpy.pi*5.2*t))+.12*numpy.sin(4*numpy.pi*f*t)+.03*air(luck,seconds,f,f*4)[:len(t)])*held
    if lead=='synth':
        return .7*sum(numpy.sin(2*numpy.pi*f*n*t)/n for n in (1,3,5,7))*numpy.exp(-t/.16)*numpy.clip(t/.004,0,1)
    return tone(f,seconds,.22)


def air(luck,seconds,low,high):
    size=int(seconds*R)
    waves=numpy.fft.rfft(luck.normal(size=size))
    height=numpy.fft.rfftfreq(size,1/R)
    waves*=numpy.exp(-(numpy.log(numpy.maximum(height,1)/numpy.sqrt(low*high))/numpy.log(high/low)*2)**2)
    sound=numpy.fft.irfft(waves,size)
    return sound/numpy.abs(sound).max()


def thud(seconds,frequency,drop,fade):
    t=clock(seconds)
    return numpy.sin(2*numpy.pi*(frequency*t+drop*(1-numpy.exp(-t*18))))*numpy.exp(-t/fade)*numpy.clip(t/.002,0,1)


def effect(kind,luck,root):
    """One sound and how many seconds before its moment it begins."""
    if kind=='whoosh':
        t=numpy.linspace(0,1,int(.55*R))
        return .3*air(luck,.55,350,3600)*numpy.sin(numpy.pi*t**1.5)**2,.33
    if kind=='pop':
        return .16*tone(luck.uniform(560,900),.16,.035),0
    if kind=='tick':
        return .1*air(luck,.05,2500,8000)*numpy.exp(-clock(.05)/.012),0
    if kind=='boom':
        return .6*thud(1.6,44,5.5,.42),0
    if kind=='bell':
        return sum(.09*tone(pitch(root+36+n),1.6,.45) for n in (0,7,12)),0
    if kind=='rise':
        t=numpy.linspace(0,1,int(1.4*R))
        return .2*(air(luck,1.4,900,7000)*.6+.35*numpy.sin(2*numpy.pi*(180*t*1.4+190*(t*1.4)**2)))*t**2.4*numpy.clip((1-t)/.02,0,1),1.4
    if kind=='glitch':
        t=clock(.28)
        return .1*numpy.sign(numpy.sin(2*numpy.pi*(150-90*t)*t))*(numpy.sin(2*numpy.pi*31*t)>0)*numpy.exp(-t/.1),0
    notes=numpy.zeros(int(1.9*R))    # shimmer
    for n,step in enumerate((0,4,7,12,16)):
        one=.07*tone(pitch(root+36+step),1.4,.4)
        begin=int(n*.06*R)
        notes[begin:begin+len(one)]+=one
    return notes,0


def add(track,at,sound,strength=1):
    begin=int(at*R)
    if begin<0:
        sound,begin=sound[-begin:],0
    sound=sound[:max(0,len(track)-begin)]
    track[begin:begin+len(sound)]+=strength*sound


def music(seconds,wish,luck,energy=()):
    """Chords, an instrument on top and a beat, as the story needs them. energy is (second, how full 0 to 1) for each scene."""
    size=round(seconds*R)
    track,look=numpy.zeros(size),MOODS[wish['mood']]
    usual=dict(zip(('lead','beat','pad'),USUAL[wish['mood']]))|dict(notes=look['notes'])
    lead,beat_kind,pad_kind,notes=(wish.get(key,usual[key]) for key in ('lead','beat','pad','notes'))
    beat=60/wish['tempo']
    bar,root,first=4*beat,look['root']+int(luck.integers(-2,3)),int(luck.integers(0,2))*2
    chords=[chord(name) for name in wish['chords']] if wish.get('chords') else [[root+step for step in look['chords'][(n+first)%4]] for n in range(4)]
    order=luck.permutation(4)
    kick,snare,hat=BEATS[beat_kind]
    def full(at):    # How full the music is at this moment
        now=[level for begin,level in energy if begin<=at+.01]
        return now[-1] if now else .5+.3*min(1,at/max(1,seconds*.7))
    for number in range(int(seconds/bar)+1):
        at,notes_now=number*bar,chords[number%len(chords)]
        t=clock(bar+.6)
        soft=numpy.minimum(1,numpy.minimum(t/.5,(t[-1]-t)/.6))
        if pad_kind!='none':
            up=dict(warm=0,glass=12,deep=-12)[pad_kind]
            pad=sum(numpy.sin(2*numpy.pi*pitch(step+up)*(1+d)*t+n)/(1+n*.35) for n,step in enumerate(notes_now) for d in (-.0014,.0016))
            pad*=1+.35*numpy.sin(2*numpy.pi*t/beat) if pad_kind=='glass' else 1
            add(track,at,pad*soft,.05*(.5+.6*full(at)))
        each=dict(rise=beat/2,fall=beat/2,pulse=beat/4,pluck=beat/2,slow=beat*2,none=bar)[notes]
        upper=[step for step in notes_now[1:]] or notes_now
        for n in range(0 if notes=='none' else round(bar/each)):
            now=full(at+n*each)
            if now<.35 and n%2:
                continue    # A quiet scene has fewer notes.
            step=notes_now[0]+12 if notes=='pulse' else upper[n%len(upper)] if notes=='rise' else upper[-1-n%len(upper)] if notes=='fall' else upper[order[n%4]%len(upper)]
            add(track,at+n*each,played(lead,step+(12 if step<62 else 0)*(notes!='pulse'),max(.25,min(1.8,each*1.8)),luck),.06*look['bright']**.5*(1.3 if n%4==0 else .9)*(.4+.8*now))
        if number:    # The first bar has no beat, so that the first words are clear.
            for n in range(16):
                now=full(at+n*beat/4)
                if now<.2:
                    continue
                if kick[n:n+1]=='x':
                    add(track,at+n*beat/4,thud(.22,50,3,.07),.32*now)
                if snare[n:n+1]=='x' and now>=.4:
                    add(track,at+n*beat/4,air(luck,.14,900,5200)*numpy.exp(-clock(.14)/.04),.075*now)
                if hat[n:n+1]=='x':
                    add(track,at+n*beat/4,air(luck,.05,4000,11000)*numpy.exp(-clock(.05)/.014),.03*now)
    return track


def write(seconds,wish,sounds,decibels,out,seed=0,energy=()):
    """Save the background of the video. decibels is how loud the music is, or 0 for silence. energy says how full it is from which second. sounds are (second, kind)."""
    luck=numpy.random.default_rng(seed)
    wish=tune(wish)
    size=round(seconds*R)
    track=cut.level(music(seconds,wish,luck,energy),decibels) if decibels else numpy.zeros(size)
    good=[(at,kind) for at,kind in sounds if type(at) in (int,float) and 0<=at<seconds and kind in SOUNDS][:MOST]
    for at,kind in good:
        sound,before=effect(kind,luck,chord(wish['chords'][0])[0] if wish.get('chords') else MOODS[wish['mood']]['root'])
        add(track,at-before,sound,.8)
    t=numpy.arange(size)/R
    track*=numpy.minimum(1,numpy.minimum(t/.05,(seconds-t)/.7))
    most=numpy.abs(track).max()
    cut.save(out,track*min(1,.9/most) if most else track,R)
