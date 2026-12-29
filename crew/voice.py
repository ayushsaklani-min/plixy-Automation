"""Speaks approved words with ElevenLabs. Words go in, sound files, their lengths and the time of every word come out."""
import base64
import hashlib
import json
from pathlib import Path
import re
import wave

import httpx
import numpy

from crew import cut,program
from crew.settings import KEYS

NAMED=re.compile(r'(?m)^\s*ELEVENLABS_API_KEY\s*=\s*["\']?(sk_[\w-]{29,})["\']?\s*$')
LOOSE=re.compile(r'(?m)^\s*(sk_[\w-]{29,})\s*$')
API='https://api.elevenlabs.io/v1/'
DANIEL,GEORGE,BUNTY=('Daniel','onwK4e9ZLuTAKqWW03F9'),('George','JBFqnCBsd6RMkjVDRZzb'),('Bunty','FZkK3TvQ0pjyDmT8fzIW')
VOICES=dict(en=(DANIEL,),hi=(BUNTY,GEORGE))    # Chosen by the owner. The first one speaks, and the next one stands in while that one needs a paid plan.
MODEL='eleven_v4'
SETTINGS=dict(stability=.5,similarity_boost=.75)
SPEED=dict(slower=.85,normal=.92,faster=1.0)    # Of the recording. Changed on this laptop, so it costs nothing.
OWN=dict(slower=.92,normal=1.0,faster=1.08)    # A recording was made at the speed the owner likes.
SHORT=re.compile(r'(?:\b(?:Mr|Mrs|Ms|Dr|St|vs|No|Inc|Jr|Sr)|\b[A-Z]\.[A-Z])\.$')    # These dots do not end a sentence.
HOLE,PAUSE=.35,1.5    # The longest silence between two sentences, in seconds. Somebody who records for us sets the pauses, so those stay, and the p in the file name says so.
REFUSED=dict(invalid_api_key='the ElevenLabs key was not accepted',quota_exceeded='the ElevenLabs credits are used up',
             paid_plan_required='this voice needs a paid ElevenLabs plan')


def sentences(text):
    found=[]
    for part in re.findall(r'\S.*?[.!?…।॥]+["”’)]*(?=\s|$)|\S.*$',' '.join(text.split())):
        if found and SHORT.search(found[-1]):
            found[-1]+=' '+part
        else:
            found.append(part)
    return found


def length(path):
    with wave.open(str(path),'rb') as sound:
        return sound.getnframes()/sound.getframerate()


def voices(code=None):
    """Who speaks this language, as (name, number at ElevenLabs), the best one first."""
    return VOICES.get(code or 'en',(GEORGE,))


def speak(lines,folder,speed='normal',code=None,run=program.run):
    """One sound file for each line, all cut from one take, so the voice never jumps between sentences.
    The same words are paid for once, however often or fast they are used. code is the language, or None for English."""
    folder.mkdir(parents=True,exist_ok=True)
    take=folder/(hashlib.sha256(repr((tuple(lines),voices(code)[0][1],MODEL)+((code,) if code else ())).encode()).hexdigest()[:20]+'.json')
    old=take.read_bytes() if take.exists() else b''
    if not old or json.loads(old).get('instead_of'):    # A stand-in only stays until the real voice can be used.
        try:
            run('crew.voice',dict(todo={str(take):dict(text=' '.join(lines))},voices=voices(code),code=code),300)
        except program.Failed:
            if not old:
                raise
        if old and take.read_bytes()!=old:
            for path in folder.glob(f'{take.stem}-*'):
                path.unlink()
    paths=[folder/f'{take.stem}-{n}-{round(SPEED[speed]*100)}.wav' for n in range(len(lines))]
    if not all(path.exists() for path in paths):
        split(take,lines,speed,paths)
    return [(path,length(path)) for path in paths]


def own(lines,take,speed='normal'):
    """The same from a recording the owner sent. It costs nothing."""
    paths=[take.with_name(f'{take.stem}-{n}p-{round(OWN[speed]*100)}.wav') for n in range(len(lines))]
    if not all(path.exists() for path in paths):
        split(take,lines,speed,paths,OWN,'.wav',PAUSE)
    return [(path,length(path)) for path in paths]


def split(take,lines,speed,paths,rates=SPEED,kind='.mp3',hole=HOLE):
    """Cut a take into its lines, in the quiet between them."""
    rate=rates[speed]
    whole=take.with_name(f'part-{take.stem}.wav')
    cut.ffmpeg(['-i',take.with_suffix(kind).name,'-af',f'atempo={rate}','-ac','1','-ar',str(cut.SOUND),'-c:a','pcm_s16le',whole.name],take.parent)
    with wave.open(str(whole),'rb') as sound:
        samples=numpy.frombuffer(sound.readframes(sound.getnframes()),'<i2')
    whole.unlink()
    told=json.loads(take.read_text(encoding='utf8'))
    spoken=[line.split() for line in lines]
    known=len(told['starts'])==sum(map(len,spoken))
    times=[t/rate for t in told['starts']] if known else [at for at,_ in cut.spoken(' '.join(lines).split(),0,len(samples)/cut.SOUND,sum(map(cut.weight,' '.join(lines).split())))]
    step=cut.SOUND//100    # Loudness is looked at in hundredths of a second.
    loud=numpy.sqrt(numpy.mean((samples[:len(samples)//step*step].reshape(-1,step)/32768)**2,axis=1))
    silent=loud<10**(-45/20)
    first,edges=0,[0]
    for words in spoken[:-1]:
        first+=len(words)
        edges.append(quiet(loud,edges[-1],round(times[first]*100),(35,3) if known else (80,80)))
    edges.append(len(loud))
    first=0
    for words,path,start,end in zip(spoken,paths,edges,edges[1:]):
        last=end
        while last>start and silent[last-1]:
            last-=1
        if end<len(loud):    # The pause goes on in the next line, so both sides count.
            after=end
            while after<len(loud) and silent[after]:
                after+=1
            end=min(end,max(last+1,round(last+hole*100-(after-end))))
        found=[max(0,t-start/100)*rate for t in times[first:first+len(words)]] if known else []
        first+=len(words)
        path.with_name(path.stem.rpartition('-')[0]+'.json').write_text(json.dumps(dict(text=' '.join(words),starts=found,**{key:told[key] for key in ('plan','voice','instead_of') if key in told})),encoding='utf8')
        part=path.with_name('part-'+path.name)
        with wave.open(str(part),'wb') as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(cut.SOUND)
            out.writeframes(samples[start*step:end*step].tobytes())
        part.replace(path)


def quiet(loud,since,about,reach):
    """The middle of the quietest tenth of a second near this moment."""
    low,high=min(max(since+10,about-reach[0]),len(loud)-1),min(len(loud)-10,about+reach[1])    # Times beyond the end cannot be right.
    spots=range(low,max(low+1,high))
    return min(spots,key=lambda at:(round(float(numpy.mean(loud[max(0,at-5):at+5])),3),abs(at-about)))


def note(path):
    return json.loads(path.with_name(path.stem.rpartition('-')[0]+'.json').read_text(encoding='utf8'))


def starts(path):
    """When each word of a spoken line starts, in seconds, or nothing if the service did not say."""
    found=note(path)
    times=[t*100/int(path.stem.rpartition('-')[2]) for t in found['starts']]
    return times if len(times)==len(found['text'].split()) else []


def plan(path):
    """The plan that paid for this line. Sound from the free plan may not earn money."""
    return note(path)['plan']


def speaker(path):
    """Who speaks this line, and for whom if it is a stand-in."""
    found=note(path)
    return found.get('voice',DANIEL[0]),found.get('instead_of','')


# In its own program

def key():
    """The owner's key. It is never saved, shown or passed on. A key with its name wins over one without."""
    if KEYS is None:
        raise program.Failed('Set key_file in .env.local.json first.',again=False)
    try:
        text=KEYS.read_text(encoding='utf-8-sig')
    except OSError:
        text=''
    found=set(NAMED.findall(text)) or set(LOOSE.findall(text))
    if len(found)!=1:
        raise program.Failed('I cannot tell which ElevenLabs key to use. Add a line with ELEVENLABS_API_KEY= to your configured key file',again=False)
    return found.pop()


def answer(reply):
    if reply.status_code==200:
        return reply.json()
    try:
        detail=reply.json()['detail']
        status=next((detail[key] for key in ('code','status') if detail.get(key) in REFUSED),'')
    except (ValueError,KeyError,TypeError,AttributeError):
        status=''
    if status in REFUSED or reply.status_code in (401,402,403):
        raise program.Failed(REFUSED.get(status,f'ElevenLabs refused the request ({reply.status_code})'),again=False)
    raise program.Failed('ElevenLabs is busy' if reply.status_code==429 else f'ElevenLabs did not answer properly ({reply.status_code})')


def words(line,alignment):
    """The start of every word, from the start of every letter."""
    if not alignment or ''.join(alignment['characters'])!=line:
        return []
    return [alignment['character_start_times_seconds'][found.start()] for found in re.finditer(r'\S+',line)]


def work(request,client=None):
    """Runs in its own program, so a slow answer never holds up the chat."""
    client=client or httpx.Client(timeout=90,trust_env=False)
    head={'xi-api-key':key()}
    try:
        account=answer(client.get(API+'user/subscription',headers=head))
        needed=sum(len(item['text']) for item in request['todo'].values())
        left=account['character_limit']-account['character_count']
        if needed>left:
            raise program.Failed(f'this needs {needed} ElevenLabs credits and {left} are left',again=False)
        for path,item in request['todo'].items():
            path,found=Path(path),None
            for name,number in request['voices']:
                if name!=request['voices'][0][0] and path.exists():
                    break    # This stand-in has spoken already.
                try:
                    found=answer(client.post(f'{API}text-to-speech/{number}/with-timestamps',headers=head,params=dict(output_format='mp3_44100_128'),
                                             json=item|dict(model_id=MODEL,voice_settings=SETTINGS)|(dict(language_code=request['code']) if request['code'] else {})))
                    break
                except program.Failed as problem:
                    if str(problem)!=REFUSED['paid_plan_required'] or name==request['voices'][-1][0]:
                        raise
            if not found:
                continue
            path.with_suffix('.mp3').write_bytes(base64.b64decode(found['audio_base64']))
            part=path.with_suffix('.part')    # The note comes last: without it the line counts as not spoken.
            part.write_text(json.dumps(dict(text=item['text'],starts=words(item['text'],found.get('alignment')),plan=account['tier'],voice=name,
                                           instead_of='' if name==request['voices'][0][0] else request['voices'][0][0])),encoding='utf8')
            part.replace(path)
    except httpx.HTTPError:
        raise program.Failed('ElevenLabs could not be reached') from None
    return True


if __name__=='__main__':
    program.serve(work)
