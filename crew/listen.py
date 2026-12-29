"""Listens to a recorded voice: which script is spoken, whether the words are right, and when each one starts. It runs offline and in its own program."""
from collections import Counter
import json
from pathlib import Path
import unicodedata

import numpy

from crew import cut,letters,program

MODEL,RATE='small',16000
LONGEST=240      # Seconds. No video is longer than half of that.
KNOWN=.3         # The share of a script that must be recognised to say that it is this one.
RIGHT=.45        # The share of a sentence. The listener spells names and other languages freely.
FEW=8            # A sentence with fewer letters to compare only has to be there.
MORE=20          # This many letters in a row that nobody wrote are more than a slip of the ear.
PIECE=4


def plain(text):
    """Letters and digits without vowel signs, which the listener often writes differently."""
    return ''.join(c for word in letters.bare(text) for c in unicodedata.normalize('NFD',word) if c.isalnum())


def alphabet(sign):
    return unicodedata.name(sign,'?').split()[0]


def pieces(text):
    return {text[n:n+PIECE] for n in range(len(text)-PIECE+1)}


def which(options,heard):
    """The script that is spoken, or None. The newest one wins if two are the same."""
    said=pieces(plain(' '.join(word for word,_,_ in heard)))
    def share(option):
        wanted=pieces(plain(' '.join(option['lines'])))
        return len(wanted&said)/max(1,len(wanted))
    best=max(options,key=lambda option:(share(option),option['card']),default=None)
    return best if best and share(best)>=KNOWN else None


def pair(wanted,said):
    """Lay two rows of letters side by side. For each wanted letter, the place of the one that was said, or None."""
    wide=len(said)+1
    above,ways=[-n for n in range(wide)],[]
    for a,letter in enumerate(wanted,1):
        row,way=[-a],bytearray(wide)
        for b,other in enumerate(said,1):
            slant,up,left=above[b-1]+(2 if letter==other else -1),above[b]-1,row[b-1]-1
            best=max(slant,up,left)
            row.append(best)
            way[b]=0 if best==slant else 1 if best==up else 2
        above=row
        ways.append(way)
    found,a,b=[None]*len(wanted),len(wanted),len(said)
    while a and b:
        way=ways[a-1][b]
        if way==0:
            found[a-1]=b-1
        a,b=a-(way!=2),b-(way!=1)
    return found


def match(lines,heard,numbers):
    """The start of every word of these sentences, and what is wrong with the recording, if anything."""
    letters_,times,owner=[],[],[]
    for n,(word,start,end) in enumerate(heard):
        for k,sign in enumerate(own:=plain(word)):
            letters_.append(sign)
            times.append(start+(end-start)*k/len(own))
            owner.append(n)
    said=''.join(letters_)
    main=Counter(map(alphabet,filter(str.isalpha,said))).most_common(1)
    main=main[0][0] if main else ''
    digits={word for number in numbers for word in letters.bare(number['said'])}
    words=[word for line in lines for word in line.split()]
    wanted=[plain(word) for word in words]
    found=pair(''.join(wanted),said)
    # Times: letters that were heard give theirs, and the others lie between them.
    known=[(n,times[place]) for n,place in enumerate(found) if place is not None]
    total=len(found)
    every=numpy.interp(range(total+1),[n for n,_ in known],[t for _,t in known]) if known else numpy.zeros(total+1)
    starts,at=[],0
    for word in wanted:
        starts.append(float(every[at]))
        at+=len(word)
    problems,at,n=[],0,0
    for line in lines:
        compared=right=there=0
        for word,text in zip(wanted[n:],line.split()):
            free=bool(set(letters.bare(text))&digits)
            for sign in word:
                place=found[at]
                there+=place is not None
                if not free and alphabet(sign)==main:
                    compared+=1
                    right+=place is not None and said[place]==sign
                at+=1
            n+=1
        if not there or compared>=FEW and there<compared*.4:
            problems.append(f'I do not hear: “{line}”')
        elif compared>=FEW and right<compared*RIGHT:
            problems.append(f'I hear other words instead of: “{line}”')
    if not problems:
        used,run={place for place in found if place is not None},[]
        for place in range(len(said)+1):
            if place<len(said) and place not in used:
                run.append(place)
                continue
            if len(run)>=MORE:
                extra=' '.join(heard[k][0] for k in dict.fromkeys(owner[p] for p in run))
                problems.append(f'There are other words that are not in the script: “{extra[:120]}”')
            run=[]
    return dict(starts=[max(starts[:k+1]) for k in range(len(starts))],problems=problems)


def loudness(samples,rate):
    step=rate//100
    return numpy.sqrt(numpy.mean(samples[:len(samples)//step*step].reshape(-1,step)**2,axis=1)+1e-12)


def settle(lines,starts,samples,rate):
    """Move the start of every sentence to where its sound begins. After a pause the listener is often too early, and a cut there would fall into the sentence before."""
    loud=loudness(samples,rate)
    still=loud<max(10**(-50/20),float(numpy.percentile(loud,90))*.04)
    gaps,since=[],None
    for n,quiet in enumerate([*still,False]):
        if quiet and since is None:
            since=n
        elif not quiet and since is not None:
            if n-since>=10 or not since:
                gaps.append((since/100,n/100))
            since=None
    first,places=0,[]
    for line in lines:
        near=[(min(end-begin,.6)-.6*abs(end-starts[first]),end) for begin,end in gaps if abs(end-starts[first])<1 and end>(places[-1][1] if places else -1)+.1]
        places.append((first,max(near)[1] if near else starts[first]))
        first+=len(line.split())
    settled=list(starts)
    for (first,begin),(after,end) in zip(places,[*places[1:],(len(starts),len(samples)/rate)]):
        settled[first]=begin
        for n in range(first+1,after):
            settled[n]=min(max(starts[n],begin),max(begin,end-.02))
    return [max(settled[:n+1]) for n in range(len(settled))]


def model():
    try:
        from faster_whisper import WhisperModel
        return WhisperModel(MODEL,device='cpu',compute_type='int8',cpu_threads=4,local_files_only=True)
    except Exception:
        raise program.Failed('the program that listens to voices is missing on this laptop',again=False) from None


def work(request):
    """Find the script, check the words and leave a take that is cut like one from ElevenLabs."""
    out=Path(request['out'])
    whole,small=out.with_name(out.name+'.wav'),out.with_name(out.name+'.f32')
    try:
        for target,shape in ((whole,['-ar',cut.SOUND,'-c:a','pcm_s16le']),(small,['-ar',RATE,'-f','f32le'])):
            cut.ffmpeg([*cut.LOCAL,'-i',request['sound'],'-t',LONGEST+1,'-vn','-ac',1,*shape,target.name],out.parent)
        samples=numpy.fromfile(small,'<f4')
    except cut.CutError:
        raise program.Failed('that file is not a sound I can open',again=False) from None
    finally:
        small.unlink(missing_ok=True)
    seconds=len(samples)/RATE
    if not 1<=seconds<=LONGEST:
        raise program.Failed('that sound is too short' if seconds<1 else 'that sound is longer than 4 minutes',again=False)
    ear,codes=model(),{option['code'] for option in request['options']}
    code=max((share,code) for code,share in ear.detect_language(samples)[2] if code in codes)[1] if len(codes)>1 else next(iter(codes))
    parts,_=ear.transcribe(samples,language=code,word_timestamps=True,condition_on_previous_text=False)
    heard=[(word.word.strip(),float(word.start),float(word.end)) for part in parts for word in part.words]
    option=which(request['options'],heard)
    if not option:
        return dict(card=None)
    found=match(option['lines'],heard,option['numbers'])
    starts=settle(option['lines'],found['starts'],samples,RATE)
    loud=loudness(samples,RATE)
    music=float(numpy.percentile(loud,3))>float(numpy.percentile(loud,90))*.15
    out.with_name(out.name+'.json').write_text(json.dumps(dict(text=' '.join(option['lines']),starts=starts,plan='own',voice=''),ensure_ascii=False),'utf8')
    return dict(card=option['card'],seconds=seconds,problems=found['problems'],note='I also hear something between the sentences, maybe music.' if music else '')


if __name__=='__main__':
    program.serve(work)
