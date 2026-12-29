"""The owner sends a recorded voice, and Maker builds the video around it."""
import json
import threading
import wave
import httpx
import numpy
import pytest
import crew.__main__ as app
from crew import chat,listen,program,rules,sounds,store as storage,voice
from crew.desk import Desk
from crew.runner import WorkerError
from crew.store import Result,Store
from crew.telegram import Offline,Sound,Text
from test_chat import run,talk,wants
from test_talk import notes
from test_telegram import connect,message

HINDI=['चवालीस बदलाव छूटे।','फिर ज़ीरो।','नए ने सारे बदलाव सही किए।']


def heard(text,each=.4,gap=0):
    """Words as the listener hears them, one after the other."""
    return [(word,n*(each+gap),n*(each+gap)+each) for n,word in enumerate(text.split())]


# Telegram

def sound(kind='document',**more):
    return message(**{kind:dict(dict(file_id='F1',file_name='voice.wav',mime_type='audio/x-wav',file_size=1000),**more)})


def test_a_sound_file_is_read_also_when_it_is_forwarded():
    read=connect(httpx.Response(200))[0].read
    assert read(sound())==Sound('F1','voice.wav',1000,'hello',5)
    forwarded=sound('audio')
    forwarded['message']['forward_origin']=dict(type='user')
    assert read(forwarded)==Sound('F1','voice.wav',1000,'hello',5)
    assert read(sound('voice',file_name=None,mime_type='audio/ogg')).name=='voice'
    assert read(sound(mime_type='application/octet-stream',file_name='A.MP3')).name=='A.MP3'
    assert read(sound(mime_type='application/pdf',file_name='a.pdf'))==Text('hello',None,5)


@pytest.mark.parametrize('extra',[dict(user=1),dict(chat=-5,kind='group')])
def test_nobody_else_can_send_a_sound(extra):
    assert connect(httpx.Response(200))[0].read(message(audio=dict(file_id='F'),**extra)) is None


def test_a_file_is_fetched_without_showing_the_token(tmp_path):
    def reply(request):
        if request.url.path.endswith('/getFile'):
            return httpx.Response(200,json=dict(ok=True,result=dict(file_path='documents/a b.wav')))
        assert request.url.path=='/file/botSECRET/documents/a b.wav'
        return httpx.Response(200,content=b'x'*50)
    telegram,_=connect(reply)
    telegram.fetch('F1',tmp_path/'a',100)
    assert (tmp_path/'a').read_bytes()==b'x'*50
    with pytest.raises(ValueError):
        telegram.fetch('F1',tmp_path/'b',10)
    assert not (tmp_path/'b').exists()
    with pytest.raises(Offline) as problem:
        connect(lambda r:httpx.Response(500))[0].fetch('F1',tmp_path/'c',10)
    assert 'SECRET' not in repr(problem.value)


# Listening

def test_every_word_gets_its_time_although_it_is_spelled_differently():
    found=listen.match(HINDI,heard('चवालीस बडलाओ छुटे फेर जीरो नए ने सारे बडलाव सही किये'),numbers=())
    assert not found['problems'] and len(found['starts'])==11
    assert found['starts']==sorted(found['starts']) and found['starts'][5]==pytest.approx(2.0,abs=.15)


def test_a_name_in_other_letters_gets_a_time_between_its_neighbours():
    found=listen.match(['Anthropic ने नया Opus दिखाया।'],heard('अन्त्रोपिक ने नया अपस दिखाया'),numbers=())
    assert not found['problems'] and found['starts'][3]==pytest.approx(1.2,abs=.25)


def test_a_number_may_be_heard_as_digits():
    found=listen.match(['Forty-four.','They missed them all.'],heard('44 they missed them all'),numbers=[dict(said='forty-four',shown='44')])
    assert not found['problems'] and found['starts'][1]==pytest.approx(.4,abs=.15)


def test_a_missing_sentence_is_named():
    found=listen.match(HINDI,heard('चवालीस बदलाव छूटे फिर ज़ीरो'),numbers=())
    assert found['problems']==['I do not hear: “नए ने सारे बदलाव सही किए।”']


def test_other_words_and_added_words_are_named():
    lines=['The heart is a strong muscle in your chest.','It beats all day and all night.']
    other=listen.match(lines,heard('The heart is a strong muscle in your chest zebra pumpkin window ladder uncle'),numbers=())
    assert len(other['problems'])==1 and 'It beats all day' in other['problems'][0]
    more=listen.match(lines,heard('Sure my friend here comes your brand new voice over '+' '.join(lines)),numbers=())
    assert len(more['problems'])==1 and more['problems'][0].startswith('There are other words')


def test_the_idea_is_found_by_its_words():
    options=[dict(card=1,lines=HINDI),dict(card=2,lines=['एक आम तरीका है सही जवाब दिखाकर सिखाना।'])]
    assert listen.which(options,heard('एक आम तरीका है सही जवाप दिखाकर सिखाना'))['card']==2
    assert listen.which(options,heard('something else entirely about the weather today')) is None


def test_sentences_start_where_the_sound_starts():
    """The listener is up to half a second early after a pause, and then the cut would fall into the sentence before."""
    rate=16000
    samples=numpy.zeros(rate*4,'float32')
    tone=numpy.sin(numpy.arange(rate)*.2)*.4
    samples[:rate]=tone
    samples[rate*2:rate*3]=tone
    starts=listen.settle(['One two.','Three four.'],[0,.4,1.3,2.5],samples,rate)
    assert starts[2]==pytest.approx(2,abs=.03) and starts==sorted(starts) and starts[3]==2.5


def test_real_files_are_checked_before_listening(tmp_path):
    (tmp_path/'a').write_bytes(b'<html>not a sound')
    with pytest.raises(program.Failed) as problem:
        listen.work(dict(sound=str(tmp_path/'a'),options=[],out=str(tmp_path/'take')))
    assert 'not a sound' in str(problem.value) and problem.value.again is False


# The recording and the video

def recording(folder,lines,seconds=6.0):
    """A finished take as the listener leaves it."""
    folder.mkdir(parents=True,exist_ok=True)
    take=folder/'own-abc.json'
    count=sum(len(line.split()) for line in lines)
    with wave.open(str(take.with_suffix('.wav')),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(48000)
        out.writeframes((numpy.sin(numpy.arange(int(seconds*48000))*.05)*9000).astype('<i2').tobytes())
    take.write_text(json.dumps(dict(text=' '.join(lines),starts=[n*seconds/count for n in range(count)],plan='own',voice='')),'utf8')
    return take


def test_a_recording_is_cut_like_any_other_voice_at_its_own_speed(tmp_path):
    lines=['One two three.','Four five six.']
    made=voice.own(lines,recording(tmp_path/'v',lines),'normal')
    assert sum(seconds for _,seconds in made)==pytest.approx(6,abs=.1) and len(voice.starts(made[1][0]))==3
    assert voice.plan(made[0][0])=='own'
    assert sum(seconds for _,seconds in voice.own(lines,recording(tmp_path/'v',lines),'slower'))>6.3


def upto(store,kind='script_review'):
    """A real card whose script waits for the owner, or is approved."""
    number=store.new_card('Wires')
    data=json.dumps(dict(title='Wires',beats=[dict(say='One wire broke. Nobody saw it.',show='x')],numbers=[],language=None))
    for step in ('idea','script'):
        with store.tx() as db:
            db.execute("UPDATE jobs SET state='done' WHERE card=?",(number,))
            db.execute('UPDATE cards SET state=? WHERE id=?',(rules.WORKING[step],number))
            job=store._queue(db,number,step)
            store._save(db,store._card(db,number),job,1,Result(step,step,data=data if step=='script' else ''))
        if step=='idea':
            with store.tx() as db:
                store._record(db,store._latest(db,number,'idea'),'approve')
    if kind!='script_review':
        with store.tx() as db:
            store._decide(db,store._latest(db,number,'script'),store._card(db,number),'approve')
    return number


LINES=['One wire broke.','Nobody saw it.']


def sent(store,found,file='F1',card=None):
    """The owner sends a file and the listener hears this."""
    store.sound_came(file,'voice.wav',1000,int(file[1:]),card)
    seen=[]
    def listener(module,request,seconds):
        seen.append(request)
        if isinstance(found,Exception):
            raise found
        if found.get('card'):
            made=recording(store.media/'x',LINES)
            for part in ('.wav','.json'):
                made.with_suffix(part).replace(request['out']+part)
        return found
    assert sounds.step(store,lambda file,path,most:path.write_bytes(b'RIFF'),listener)
    return seen


def test_a_recording_for_a_waiting_script_is_kept_and_nothing_is_approved(store):
    number=upto(store)
    seen=sent(store,dict(card=number,seconds=6.0,problems=[],note=''))
    assert seen[0]['options']==[dict(card=number,lines=LINES,code='en',language='English',numbers=[])]
    assert store.card(number)['state']=='script_review' and store.recording(number,LINES)
    assert 'approve script v1' in notes(store)[-1].lower() and '6 seconds' in notes(store)[-1]


def test_a_recording_that_does_not_fit_is_explained_and_not_used(store):
    number=upto(store,'making')
    sent(store,dict(card=number,seconds=6.0,problems=['I do not hear: “Nobody saw it.”'],note=''))
    assert store.recording(number,LINES) is None and 'I do not hear: “Nobody saw it.”' in notes(store)[-1]
    sent(store,dict(card=None),'F2')
    assert 'does not fit any script' in notes(store)[-1]
    sent(store,program.Failed('that file is not a sound',again=False),'F3')
    assert 'That file is not a sound' in notes(store)[-1]


def test_other_words_need_a_new_recording_and_never_get_another_voice_by_surprise(store):
    number=upto(store,'making')
    sent(store,dict(card=number,seconds=6.0,problems=[],note=''))
    assert store.recording(number,LINES) and store.recording(number,['Other words.']) is None
    assert store.card(number)['speaker']=='own'


def test_with_the_setting_the_video_waits_for_the_recording_and_the_words_are_sent(store):
    run(store,'Instinct speaks from now on',wants(dict(do='speaker',by='recording')))
    number=upto(store,'making')
    assert store.claim() is None
    text='\n'.join(notes(store))
    assert 'One wire broke. Nobody saw it.' in notes(store)[-1] and 'English' in notes(store)[-1] and 'Instinct' in text
    assert 'recording' in store.now(store.card(number))
    sent(store,dict(card=number,seconds=6.0,problems=[],note=''))
    assert store.claim().kind=='video'


def test_one_idea_can_go_back_to_elevenlabs(store):
    run(store,'Instinct speaks from now on',wants(dict(do='speaker',by='recording')))
    number=upto(store,'making')
    run(store,f'use elevenlabs for idea {number}',wants(dict(do='speaker',by='elevenlabs',card=number)))
    assert store.claim().kind=='video' and store.recording(number,LINES) is None


def test_a_card_that_waits_for_its_voice_does_not_hold_up_the_others(store):
    first=upto(store,'making')
    run(store,f'I record idea {first} myself',wants(dict(do='speaker',by='recording',card=first)))
    second=upto(store,'making')
    assert store.claim().card['id']==second


def test_a_recording_for_a_finished_video_makes_a_new_one(store,monkeypatch):
    number=upto(store,'making')
    with store.tx() as db:
        job=store._work(db,number)
        store._save(db,store._card(db,number),job['id'],1,Result('video','v'))
        store._decide(db,store._latest(db,number,'video'),store._card(db,number),'approve')
    sent(store,dict(card=number,seconds=6.0,problems=[],note=''))
    assert store.card(number)['state']=='making' and 'video v2' in notes(store)[-1]


def test_a_card_that_is_stuck_at_its_script_keeps_the_recording_for_later(store):
    number=upto(store)
    with store.tx() as db:
        db.execute("UPDATE cards SET state='stuck',reason='x' WHERE id=?",(number,))
    sent(store,dict(card=number,seconds=6.0,problems=[],note=''))
    assert store.card(number)['state']=='stuck' and store.recording(number,LINES) and 'as soon as' in notes(store)[-1]


def test_a_stop_while_listening_only_starts_it_again(store):
    upto(store)
    store.sound_came('F1','a.wav',1000,7,None)
    store.sound_came('F1','a.wav',1000,7,None)    # Telegram may deliver it twice.
    assert store.next_sound()['file']=='F1' and store.next_sound() is None
    store.recover_talk()
    assert store.next_sound()['file']=='F1'


def test_offline_tries_again_without_a_message(store):
    upto(store)
    store.sound_came('F1','a.wav',1000,7,None)
    before=len(notes(store))
    def offline(*args):
        raise Offline
    assert not sounds.step(store,offline,None) and len(notes(store))==before and store.next_sound()


def test_too_large_or_without_a_script_is_said_at_once(store):
    store.sound_came('F1','a.wav',30_000_000,7,None)
    assert '20 MB' in notes(store)[-1] and store.next_sound() is None
    store.sound_came('F2','a.wav',1000,8,None)
    assert 'no script' in notes(store)[-1] and store.next_sound() is None


def test_desk_passes_a_sound_on(store):
    number=upto(store)
    desk=Desk(store,None,None)
    assert desk.handle(Sound('F1','a.wav',1000,f'idea {number}',7))
    assert store.next_sound()['card']==number and 'listening' in notes(store)[-1]


def test_maker_uses_the_recording_and_says_so(studio):
    studio.answers=[dict(scenes=[dict(scene=1,shots=['1.1']),dict(scene=2,shots=['2.1']),dict(scene=3,shots=['3.3'])])]
    job=studio.store.claim()
    script=json.loads(job.source['data'])
    lines=[line for beat in script['beats'] for line in voice.sentences(beat['say'])]
    studio.store.recording=lambda card,said:recording(job.folder.parent/'voice',lines,40.0) if said==lines else None
    def never(*args):
        raise AssertionError('ElevenLabs is not needed')
    studio.maker.speak=never
    body=studio.maker.video(job).body
    assert 'spoken by your recording' in body and 'AI voice' not in body


def test_the_wish_is_read_and_a_wrong_one_refused():
    wish,=chat.check(wants(dict(do='speaker',by='recording')),talk('instinct speaks'))
    assert (wish.do,wish.card,wish.by)==('speaker',None,'recording')
    for bad in (dict(by='daniel'),dict(by=None),dict(by=5)):
        with pytest.raises(WorkerError):
            chat.check(wants(dict(dict(do='speaker'),**bad)),talk('x'))
    assert '- speaker:' in chat.WISHES and 'recording' in chat.TEAM_NOW


def test_an_old_database_gets_the_new_tables(tmp_path,monkeypatch):
    old=storage.SOUND_UPGRADE,storage.DOOR_UPGRADE
    monkeypatch.setattr(storage,'SOUND_UPGRADE','')
    monkeypatch.setattr(storage,'DOOR_UPGRADE','')
    before=Store(tmp_path/'a.sqlite')
    number=before.new_card('A')
    monkeypatch.setattr(storage,'SOUND_UPGRADE',old[0])
    monkeypatch.setattr(storage,'DOOR_UPGRADE',old[1])
    after=Store(tmp_path/'a.sqlite')
    assert after.row('PRAGMA user_version')['user_version']==storage.VERSION and after.card(number)['speaker'] is None


def test_listening_runs_beside_everything_else(store):
    stop=threading.Event()
    threads,alive=app.start(store,{},None,None,stop,lambda *a:None)
    assert 'sounds' in [t.name for t in threads] and alive()
    stop.set()
    for t in threads:
        t.join(5)
