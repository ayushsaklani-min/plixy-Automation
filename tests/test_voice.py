import base64
import json
import subprocess
import wave
import httpx
import numpy
import pytest
from crew import program,voice


def tone(path,seconds=1.0,rate=24000,level=6000):
    """A sound file that stands in for a spoken line."""
    with wave.open(str(path),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(rate)
        out.writeframes(b''.join(int(level*(1 if n//60%2 else -1)).to_bytes(2,'little',signed=True) for n in range(int(seconds*rate))))


def test_sentences_keep_every_word():
    text='Dr. Lee found 3.5 miles of wire. "Who did it?" Nobody at the U.S. office knew… Then silence'
    parts=voice.sentences(text)
    assert parts==['Dr. Lee found 3.5 miles of wire.','"Who did it?"','Nobody at the U.S. office knew…','Then silence']
    assert ' '.join(parts)==text


KEY='sk_'+'a1'*20
LINE='In the middle, a group.'


@pytest.fixture
def owner(monkeypatch,tmp_path):
    monkeypatch.setattr(voice,'KEYS',tmp_path/'keys.txt')
    (tmp_path/'keys.txt').write_text('other\n'+KEY+'\n')
    return tmp_path


@pytest.fixture(scope='module')
def mp3(tmp_path_factory):
    path=tmp_path_factory.mktemp('sound')/'a.mp3'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','sine=300:duration=2.3',str(path)],check=True)
    return path.read_bytes()


class Service:
    """Stands in for ElevenLabs. Every letter takes a tenth of a second."""
    def __init__(self,mp3,left=1000,tier='free',refuse=None):
        self.mp3,self.left,self.tier,self.refuse,self.said,self.voices=mp3,left,tier,refuse,[],[]
        self.client=httpx.Client(transport=httpx.MockTransport(self.answer))

    def answer(self,request):
        assert request.url.host=='api.elevenlabs.io' and request.headers['xi-api-key']==KEY and KEY not in str(request.url)
        if request.url.path.endswith('/subscription'):
            return httpx.Response(200,json=dict(tier=self.tier,character_count=10_000-self.left,character_limit=10_000))
        body=json.loads(request.content)
        self.voices.append(request.url.path.split('/')[-2])
        if self.refuse and len(self.voices)-1==self.refuse[0]:
            return httpx.Response(self.refuse[1],json=dict(detail=dict(status=self.refuse[2],message='secret '+KEY)))
        self.said.append(body)
        n=len(body['text'])
        return httpx.Response(200,json=dict(audio_base64=base64.b64encode(self.mp3).decode(),alignment=dict(
            characters=list(body['text']),character_start_times_seconds=[i/10 for i in range(n)],character_end_times_seconds=[(i+1)/10 for i in range(n)])))

    def run(self,module,request,seconds):
        assert module=='crew.voice' and KEY not in json.dumps(request)
        return voice.work(json.loads(json.dumps(request)),self.client)


def test_daniel_speaks_everything_in_one_go(owner,mp3):
    """Sentences spoken one by one jump in pace and pitch, and leave holes between them."""
    service=Service(mp3)
    made=voice.speak(['One.',LINE,'Three.'],owner/'v',run=service.run)
    assert service.voices==['onwK4e9ZLuTAKqWW03F9']
    assert [b['text'] for b in service.said]==['One. '+LINE+' Three.'] and len(made)==3 and len({path for path,_ in made})==3


def test_the_same_words_are_paid_for_once(owner,mp3):
    service=Service(mp3)
    first=voice.speak(['One.','Two.'],owner/'v',run=service.run)
    assert voice.speak(['One.','Two.'],owner/'v',run=service.run)==first and len(service.said)==1
    voice.speak(['One.','Three.'],owner/'v',run=service.run)
    assert [b['text'] for b in service.said]==['One. Two.','One. Three.']


def take(folder,pieces,rate=48000):
    """A take as (seconds, loud or not), as an MP3 file."""
    folder.mkdir(exist_ok=True)
    with wave.open(str(folder/'take.wav'),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(rate)
        for seconds,loud in pieces:
            out.writeframes(b''.join(int((9000 if loud else 3)*(1 if n//80%2 else -1)).to_bytes(2,'little',signed=True) for n in range(int(seconds*rate))))
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-i',str(folder/'take.wav'),str(folder/'take.mp3')],check=True)
    return (folder/'take.mp3').read_bytes()


def said_at(words,times):
    """What the service reports when these words start at these times."""
    letters,starts=[],[]
    for word,at in zip(words,times):
        if letters:
            letters.append(' ');starts.append(at-.01)
        for n,letter in enumerate(word):
            letters.append(letter);starts.append(at+n*.02)
    return dict(characters=letters,character_start_times_seconds=starts)


def one_take(owner,pieces,alignment,lines,speed='faster'):    # As fast as the recording
    service=Service(take(owner/'t',pieces))
    answer=service.answer
    def reply(request):
        found=answer(request)
        return found if request.url.path.endswith('/subscription') else httpx.Response(200,json=found.json()|dict(alignment=alignment))
    service.client=httpx.Client(transport=httpx.MockTransport(reply))
    return voice.speak(lines,owner/'v',speed,run=service.run)


def test_the_take_is_split_in_the_quiet_between_sentences(owner):
    first,second=one_take(owner,[(1,1),(.3,0),(1,1),(.2,0)],said_at(['One.','Two','three.'],[0,1.3,1.8]),['One.','Two three.'])
    assert first[1]==pytest.approx(1.2,abs=.12) and first[1]+second[1]==pytest.approx(2.5,abs=.1)
    assert first[1]+voice.starts(second[0])[0]==pytest.approx(1.3,abs=.03) and voice.starts(second[0])[1]-voice.starts(second[0])[0]==pytest.approx(.5)


def test_a_long_hole_between_sentences_is_shortened(owner):
    first,second=one_take(owner,[(1,1),(1.5,0),(1,1)],said_at(['One.','Two.'],[0,2.5]),['One.','Two.'])
    hole=first[1]-1+voice.starts(second[0])[0]
    assert .3<hole<=voice.HOLE+.05


def test_a_recording_keeps_the_pauses_of_its_speaker(tmp_path):
    lines=['One.','Two.']
    take=tmp_path/'own-1.json'
    with wave.open(str(take.with_suffix('.wav')),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(48000)
        tone=(numpy.sin(numpy.arange(48000)*.05)*9000).astype('<i2')
        out.writeframes(numpy.concatenate([tone,numpy.zeros(48000,'<i2'),tone]).tobytes())
    take.write_text(json.dumps(dict(text='One. Two.',starts=[0,2],plan='own',voice='')),'utf8')
    (tmp_path/'own-1-0-100.wav').write_bytes(b'old')    # Cut before pauses were kept, so it is not used again.
    (tmp_path/'own-1-1-100.wav').write_bytes(b'old')
    first,second=voice.own(lines,take)
    assert first[1]+second[1]==pytest.approx(3,abs=.06) and first[1]+voice.starts(second[0])[0]==pytest.approx(2,abs=.06)


def test_a_take_without_word_times_is_split_at_its_pauses(owner):
    first,second=one_take(owner,[(1.4,1),(.3,0),(.8,1)],None,['One two three.','Four five.'])
    assert first[1]==pytest.approx(1.55,abs=.2) and voice.starts(first[0])==[]


def test_another_speed_is_free_and_moves_the_word_times(owner,mp3):
    service=Service(mp3)
    (normal,long),=voice.speak([LINE],owner/'v',run=service.run)
    (slow,longer),=voice.speak([LINE],owner/'v','slower',run=service.run)
    assert len(service.said)==1 and normal!=slow
    usual,slower=voice.SPEED['normal'],voice.SPEED['slower']
    assert usual==.92 and slower<usual<voice.SPEED['faster']<=1.05    # The owner found the full speed too fast.
    assert long==pytest.approx(2.3/usual,abs=.1) and longer==pytest.approx(2.3/slower,abs=.1)
    assert voice.starts(normal)==pytest.approx([t/usual for t in (0,.3,.7,1.5,1.7)])
    assert voice.starts(slow)==pytest.approx([t/slower for t in (0,.3,.7,1.5,1.7)])


def test_sound_that_was_cut_at_another_speed_is_never_used_again(owner,mp3):
    """Normal was once faster. Old files must not get the new times."""
    service=Service(mp3)
    (path,_),=voice.speak([LINE],owner/'v',run=service.run)
    old=path.with_name(path.name.replace('-92.','-normal.'))
    assert old!=path
    old.write_bytes(b'old')
    assert voice.speak([LINE],owner/'v',run=service.run)[0][0]==path and len(service.said)==1


def test_sentences_end_in_hindi_too():
    assert voice.sentences('यह सच है। कौन जानता है? "कोई नहीं।" बस')==['यह सच है।','कौन जानता है?','"कोई नहीं।"','बस']


HINDI=['यह सच है।','कौन जानता है?']


def test_every_language_has_its_voice_and_tells_the_service(owner,mp3):
    for code,names in ((None,['Daniel']),('en',['Daniel']),('hi',['Bunty','George']),('es',['George'])):
        service=Service(mp3,tier='starter')
        (path,_),_=voice.speak(HINDI,owner/str(code),code=code,run=service.run)
        assert [name for name,_ in voice.voices(code)]==names and service.voices==[voice.voices(code)[0][1]]
        assert service.said[0].get('language_code')==code and voice.speaker(path)==(names[0],'')
        assert len(voice.starts(path))==3


def test_a_voice_that_needs_a_paid_plan_gets_a_stand_in(owner,mp3):
    service=Service(mp3,refuse=(0,402,'paid_plan_required'))
    lines=voice.speak(HINDI,owner/'v',code='hi',run=service.run)
    bunty,george=[number for _,number in voice.voices('hi')]
    assert service.voices==[bunty,george] and len(service.said)==1 and voice.speaker(lines[0][0])==('George','Bunty')
    again=Service(mp3,refuse=(0,402,'paid_plan_required'))
    assert voice.speak(HINDI,owner/'v',code='hi',run=again.run)==lines
    assert again.voices==[bunty] and not again.said    # Asking costs nothing, and George is not paid for twice.


def test_the_real_voice_takes_over_once_the_plan_is_paid(owner,mp3):
    first=voice.speak(HINDI,owner/'v',code='hi',run=Service(mp3,refuse=(0,402,'paid_plan_required')).run)
    first[0][0].write_bytes(b'old')
    service=Service(mp3,tier='starter')
    lines=voice.speak(HINDI,owner/'v',code='hi',run=service.run)
    assert len(service.said)==1 and voice.speaker(lines[0][0])==('Bunty','') and lines[0][0].read_bytes()!=b'old'
    voice.speak(HINDI,owner/'v',code='hi',run=service.run)
    assert len(service.said)==1


def test_a_stand_in_is_kept_when_the_service_cannot_be_reached(owner,mp3):
    lines=voice.speak(HINDI,owner/'v',code='hi',run=Service(mp3,refuse=(0,402,'paid_plan_required')).run)
    def down(*args):
        raise program.Failed('ElevenLabs could not be reached')
    assert voice.speak(HINDI,owner/'v',code='hi',run=down)==lines


def test_a_voice_without_a_stand_in_still_says_why(owner,mp3):
    with pytest.raises(program.Failed,match='needs a paid ElevenLabs plan'):
        voice.speak(['One.'],owner/'v',run=Service(mp3,refuse=(0,402,'paid_plan_required')).run)


def test_the_paid_plan_is_also_recognised_by_its_code(owner,mp3):
    """The real answer has the reason in code, and only half of it in status."""
    service=Service(mp3)
    answer=service.answer
    def reply(request):
        if voice.voices('hi')[0][1] in request.url.path:
            return httpx.Response(402,json=dict(detail=dict(type='payment_required',code='paid_plan_required',status='payment_required',message='x')))
        return answer(request)
    service.client=httpx.Client(transport=httpx.MockTransport(reply))
    lines=voice.speak(HINDI,owner/'v',code='hi',run=service.run)
    assert voice.speaker(lines[0][0])==('George','Bunty')


def test_too_few_credits_are_noticed_before_any_are_used(owner,mp3):
    service=Service(mp3,left=7)
    with pytest.raises(program.Failed,match='needs 9 ElevenLabs credits and 7 are left') as problem:
        voice.speak(['One.','Two.'],owner/'v',run=service.run)
    assert not service.said and problem.value.again is False


@pytest.mark.parametrize('code,status,words,again',[(401,'invalid_api_key','key',False),(401,'quota_exceeded','credits',False),(402,'paid_plan_required','plan',False),
    (429,'too_many_concurrent_requests','busy',True),(503,'x','503',True)])
def test_refusals_are_plain_and_never_show_the_key(owner,mp3,code,status,words,again):
    with pytest.raises(program.Failed,match=words) as problem:
        voice.speak(['One.'],owner/'v',run=Service(mp3,refuse=(0,code,status)).run)
    assert problem.value.again is again and KEY not in str(problem.value) and 'secret' not in str(problem.value)


def test_it_is_remembered_which_plan_paid(owner,mp3):
    (path,_),=voice.speak(['One.'],owner/'v',run=Service(mp3,tier='starter').run)
    assert voice.plan(path)=='starter'


@pytest.mark.parametrize('text,good',[(KEY,True),('ELEVENLABS_API_KEY='+KEY,True),('sk_'+'b2'*20+'\nELEVENLABS_API_KEY = "'+KEY+'"',True),('sk_'+'b2'*20+'\n'+KEY,False),('',False)])
def test_a_named_key_wins_and_two_loose_keys_are_refused(owner,text,good):
    voice.KEYS.write_text(text)
    if good:
        assert voice.key()==KEY
    else:
        with pytest.raises(program.Failed,match='ELEVENLABS_API_KEY=') as problem:
            voice.key()
        assert problem.value.again is False


def test_without_usable_times_there_are_none(owner,mp3):
    (path,_),=voice.speak(['One two.'],owner/'v',run=Service(mp3).run)
    note=path.with_name(path.stem.rpartition('-')[0]+'.json')
    note.write_text(json.dumps(json.loads(note.read_text())|dict(starts=[0])))
    assert voice.starts(path)==[]


def helper(monkeypatch,tmp_path,code):
    """Run a small real program in place of a worker."""
    (tmp_path/'crew').mkdir()
    monkeypatch.setattr(program,'__file__',str(tmp_path/'crew'/'program.py'))
    (tmp_path/'odd.py').write_text(code)


@pytest.mark.parametrize('code,words',[
    ('import time;time.sleep(20)','too long'),('raise SystemExit(3)','stopped unexpectedly'),('print("noise")','stopped unexpectedly'),
    ('print(\'{"problem":"no","again":false}\')','^no$')])
def test_a_program_that_fails_never_takes_the_team_down(monkeypatch,tmp_path,code,words):
    helper(monkeypatch,tmp_path,code)
    with pytest.raises(program.Failed,match=words):
        program.run('odd',{},2 if words=='too long' else 20)    # A busy laptop needs more than two seconds to start a program.


def test_noise_before_the_answer_is_ignored(monkeypatch,tmp_path):
    helper(monkeypatch,tmp_path,'print("loading");print(\'{"found":[1]}\')')
    assert program.run('odd',{},10)==[1]
