import json
from pathlib import Path
import shutil
import threading
import pytest
from crew import __main__ as app
from crew import cut,program,runner,scenes
from crew.runner import Worker,WorkerError
from crew.store import CAPTION_LIMIT,Result,file_sha,units
from crew.workers import maker,practice
from crew.workers.maker import Maker
from test_cut import film
from test_decisions import tap
from test_voice import tone

SCRIPT=dict(title='The box under the seat',beats=[
    dict(say='A mechanic found a box under the seat.',show='A wired box',find='car garage'),
    dict(say='Its counter read 17,569. The car had done 29,000 miles.',show='Two numbers'),
    dict(say='Nobody knew who put it there.',show='Empty road at night',find='night road')])


class Shelf:
    def __init__(self,reel):
        self.reel,self.asked,self.saved,self.problem,self.bad=reel,[],[],None,{}

    def item(self,label,kind='video'):
        number=label.replace('.','')
        return dict(id=f'pixabay-{kind}-{number}',library='Pixabay',kind=kind,number=number,page=f'https://pixabay.com/{number}',maker='Ann',about='car',
                    licence='Pixabay Content License',thumb='',file=label,label=label)

    def search(self,scenes,skip,folder):
        if self.problem:
            raise self.problem
        self.asked.append((scenes,skip))
        for name in scenes:
            (folder/f'scene-{name}.jpg').write_bytes(b'sheet')
        return {name:[self.item(f'{name}.{n}','photo' if n==3 else 'video') for n in (1,2,3)] for name in scenes}

    def save(self,item,path):
        self.saved.append(item['file'])
        bad=self.bad.get(item['file'])
        if bad=='gone':
            raise program.Failed('a picture could not be downloaded')
        shutil.copy(self.reel/(bad or ('photo.jpg' if item['kind']=='photo' else 'good.mp4')),path)
        return file_sha(path)


class Studio:
    """A store with one card whose script is approved, and a Maker with pretend helpers."""
    def __init__(self,store,reel):
        self.store,self.shelf,self.asked=store,Shelf(reel),[]
        self.answers,self.spoken,self.codes,self.built,self.broken=[],[],[],[],None
        self.maker=Maker(self.ask,self.shelf,store,self.speak,self.render)
        store.new_card('The box')
        for kind in ('idea','script'):
            if kind=='script':
                with store.tx() as db:db.execute("UPDATE cards SET state='writing'");store._queue(db,1,'script')
            store.finish(store.claim(),Result(kind,'x',data=json.dumps(SCRIPT)))
            tap(store,'approve')

    def ask(self,what,card,instructions,prompt,pictures=(),folder=None):
        assert all(Path(p).parent==folder for p in pictures)
        self.store.spend(what,card)
        self.asked.append((instructions,json.loads(prompt),[Path(p).name for p in pictures]))
        answer=self.answers.pop(0)
        if isinstance(answer,BaseException):
            raise answer
        return answer

    def speak(self,lines,folder,speed,code=None):
        self.spoken.append((list(lines),speed))
        self.codes.append(code)
        folder.mkdir(parents=True,exist_ok=True)
        made=[]
        for n,line in enumerate(lines):
            path=folder/f'line{n}-{dict(slower=92,normal=100,faster=110)[speed]}.wav'
            if not path.exists():
                tone(path,self.length(line))
            words=line.split()
            path.with_name(f'line{n}.json').write_text(json.dumps(dict(text=line,starts=[(self.length(line)-.24)*i/len(words) for i in range(len(words))],plan='free')),'utf8')
            made.append((path,self.length(line)))
        return made

    long=1.44   # Seconds each sentence takes, with the pause after it.

    def length(self,line):
        return self.long

    def render(self,filled,folder):
        """Stands in for Blender."""
        self.built.append(filled)
        if self.broken:
            raise self.broken
        folder.mkdir(parents=True,exist_ok=True)
        film(folder/'raw.mp4',filled['seconds'])
        cut.shot(folder/'raw.mp4','video',cut.frames(filled['seconds']),folder/'scene.mp4')
        return folder/'scene.mp4'

    def go(self,*answers):
        self.answers+=answers
        while runner.step(self.store,{(False,'video'):Worker(self.maker.video,False,careful=True)}):pass
        return self.store.card(1),self.store.latest(1,'video')

    def change(self,note):
        tap(self.store,'change')
        self.store.sent(self.store.row("SELECT * FROM outbox WHERE kind='ask' ORDER BY id DESC LIMIT 1")['id'],900+len(self.asked))
        self.store.reply(900+len(self.asked),note)


GOOD=dict(scenes=[dict(scene=1,shots=['1.1'],spare=['1.2']),dict(scene=2,card=['17,569','29,000 miles'],shots=['2.1']),dict(scene=3,shots=['3.3'])])


def test_a_video_from_an_approved_script(real):
    card,video=real.go(GOOD)
    assert card['state']=='video_review',card['reason']
    cut.check(video['file'],float(cut.facts(video['file'])['format']['duration']))
    assert real.spoken[0][0]==['A mechanic found a box under the seat.','Its counter read 17,569.','The car had done 29,000 miles.','Nobody knew who put it there.']
    assert '2. Card 17,569 / 29,000 miles' in video['body'] and '1. Pixabay video 11 (Ann)' in video['body']
    rights=real.store.pictures(video['id'])
    assert [(p['scene'],p['page'],p['licence'],len(p['sha'])) for p in rights]==[
        (1,'https://pixabay.com/11','Pixabay Content License',64),(2,'https://pixabay.com/21','Pixabay Content License',64),(3,'https://pixabay.com/33','Pixabay Content License',64)]
    assert real.store.spent()==1 and real.asked[0][2]==['scene-1.jpg','scene-2.jpg','scene-3.jpg']
    assert real.shelf.asked[0][0]=={'1':'car garage','2':'Two numbers','3':'night road'}
    line=json.loads((Path(video['file']).parent/'timeline.json').read_text('utf8'))
    assert [(c['kind'],c['scene']) for c in line['clips']]==[('video',1),('card',2),('video',2),('photo',3)] and line['clips'][0]['start']==0
    assert all(a['end']==b['start'] for a,b in zip(line['clips'],line['clips'][1:])) and line['clips'][-1]['end']==line['seconds']
    assert line['clips'][0]['credit']==dict(maker='Ann',page='https://pixabay.com/11',licence='Pixabay Content License')
    assert [v['words'] for v in line['voice']]==real.spoken[0][0] and all((Path(video['file']).parent/part['file']).exists() for part in [*line['clips'],*line['voice'],*line['sound'],*line['captions']])
    assert 'free ElevenLabs plan' in video['body']


def test_a_broken_picture_is_replaced_then_becomes_a_card(studio):
    studio.shelf.bad={'1.1':'black.mp4','3.3':'gone'}
    card,video=studio.go(GOOD)
    plan=json.loads(video['data'])['scenes']
    assert card['state']=='video_review' and plan[0]['shots'][0]['label']=='1.2' and plan[2]=={'card':['Nobody knew who put it there']}


def test_the_phone_video_never_reaches_the_owner_with_missing_sound(studio,monkeypatch):
    def unbroken(path,seconds):
        if path.name=='phone.mp4':
            raise cut.CutError('The finished video has a part without sound')
    monkeypatch.setattr(cut,'unbroken',unbroken)
    card,video=studio.go(GOOD)
    assert card['state']!='video_review' and video is None


LONG='OpenAI blamed mistakes in the test setup and said the operator let the plans play out.'


@pytest.mark.parametrize('say,card',[
    (LONG,['OpenAI blamed mistakes in','the test setup']),
    ('They put the engineering work off until after the virtual wedding.',['They put the engineering','work off until after the','virtual wedding']),
    ('What had they made? Nobody knew.',['What had they made?']),
    ('Its counter read 17,569. The car had done 29,000 miles.',['Its counter read 17,569']),
    ('The agents invited an employee of the company, who said yes.',['The agents invited an','employee of the company, who','said yes'])])
def test_a_plain_card_never_stops_in_the_middle_of_a_thought(say,card):
    assert maker.plain_card(say)==card


@pytest.mark.parametrize('say',[LONG,'word '*60,'x'*90,'The very long and winding road that leads to your door will never disappear and it always leads me here again'])
def test_a_plain_card_always_fits(say):
    card=maker.plain_card(say)
    assert 1<=len(card)<=maker.CARD[0] and all(0<len(line)<=maker.CARD[1] for line in card)


def long_scene(studio,monkeypatch,seconds,scene):
    """What is shown for the first scene when its sentence takes this long."""
    seen,draw=[],cut.shot
    monkeypatch.setattr(cut,'shot',lambda s,k,count,o,t=0:seen.append((Path(s).stem,t)) or draw(s,k,count,o,t))
    slow=studio.maker.speak
    monkeypatch.setattr(studio.maker,'speak',lambda lines,folder,speed,code:[(path,seconds if n==0 else 1.44) for n,(path,_) in enumerate(slow(lines,folder,speed))])
    monkeypatch.setattr(cut,'narration',lambda *a,**k:a[-1].write_bytes(b'x'))
    studio.go(dict(scenes=[dict(scene=1,**scene),dict(scene=2,shots=['2.1']),dict(scene=3,shots=['3.1'])]))
    return seen[:-2]


def test_a_long_scene_uses_its_spare_pictures_before_it_repeats_one(studio,monkeypatch):
    seen=long_scene(studio,monkeypatch,12.0,dict(shots=['1.1'],spare=['1.2','1.3']))
    assert seen==[('pixabay-video-11',0),('pixabay-video-12',0),('pixabay-photo-13',0)]


def test_a_short_scene_leaves_its_spare_pictures_alone(studio,monkeypatch):
    assert seen_names(long_scene(studio,monkeypatch,4.0,dict(shots=['1.1'],spare=['1.2'])))==['pixabay-video-11']


def seen_names(seen):
    return [name for name,_ in seen]


def test_chatgpt_is_told_about_faces_and_cards(studio):
    studio.go({})
    told=studio.asked[0][0]
    assert 'Use nobody whose face can be recognised' in told and 'Never use only a card for a scene longer than 4 seconds' in told


def test_nothing_stays_on_screen_for_long(studio,monkeypatch):
    counts=[]
    draw=cut.shot
    monkeypatch.setattr(cut,'shot',lambda s,k,count,o,t=0:counts.append((k,count)) or draw(s,k,count,o,t))
    slow=studio.maker.speak
    def speak(lines,folder,speed,code):return [(path,6.0) for path,_ in slow(lines,folder,speed)]
    studio.maker.speak=speak
    monkeypatch.setattr(cut,'narration',lambda *a,**k:a[-1].write_bytes(b'x'))
    card,video=studio.go(dict(scenes=[dict(scene=2,card=['17,569']),dict(scene=3,card=['Nobody knew'],shots=['3.1'])]))
    assert card['state']=='video_review' and max(count for _,count in counts)<=maker.LONGEST*cut.RATE+cut.BLEND
    assert [kind for kind,_ in counts[-2:]]==['card','video']
    assert json.loads(video['data'])['scenes'][1]=={'card':['17,569']}


def test_words_on_a_card_are_not_shown_again_as_a_caption(studio,monkeypatch):
    seen=[]
    monkeypatch.setattr(cut,'titles',lambda lines,*rest,**more:seen.extend(line[2] for line in lines))
    studio.go(dict(scenes=[dict(scene=1,shots=['1.1']),dict(scene=2,card=['17,569']),dict(scene=3,card=['Nobody knew who','put it there'])]))
    assert seen==['A mechanic found a box under the seat.','Its counter read 17,569.','The car had done 29,000 miles.']


def test_the_label_is_only_on_pictures(studio,monkeypatch):
    seen=[]
    monkeypatch.setattr(cut,'titles',lambda lines,labels,*rest,**more:seen.extend(labels))
    studio.go(dict(scenes=[dict(scene=2,card=['17,569'],shots=['2.1'])]))
    assert len(seen)==1 and seen[0][2]=='Illustration'
    assert seen[0][0]>1.5    # After the first scene and after the card.


CHIP=dict(scene='chip',words='box',camera='fly_in',light='cold')


def test_our_own_scene_is_shown_at_the_moment_its_word_is_said(real):
    real.long=3.24
    card,video=real.go(dict(scenes=[dict(scene=1,built=CHIP,shots=['1.1']),dict(scene=2,card=['17,569']),dict(scene=3,shots=['3.1'])]))
    assert card['state']=='video_review',card['reason']
    said=3.0*4/8    # "box" is the fifth of eight words.
    assert real.built==[dict(CHIP,seconds=round(3.24*30)/30,moment=pytest.approx(said,abs=.05))]
    assert '1. Our scene: chip, "box"' in video['body'] and [p['scene'] for p in real.store.pictures(video['id'])]==[3]
    assert json.loads(video['data'])['scenes'][0]==dict(built=CHIP)


@pytest.mark.parametrize('whole',[2.0,3.3,6.0,8.0,8.4,9.0,9.3,12.0,16.0,30.0])
@pytest.mark.parametrize('limit',[8,5.5,2.0])
def test_a_scene_never_leaves_a_splinter_and_holds_its_moment(whole,limit):
    for n in range(int(whole*10)):
        moment=n/10
        start,seconds=maker.place(whole,moment,limit)
        after=whole-start-seconds
        assert scenes.SHORTEST-1e-6<=seconds<=limit+1e-6 and start>=0 and after>=-1e-6
        assert all(rest<1e-6 or rest>=maker.SHORTEST-1e-6 for rest in (start,after)),(moment,start,seconds)
        assert start-1e-6<=moment<=start+seconds+1e-6
    assert maker.place(1.5,1,8) is None and maker.place(whole,1,1.9) is None


@pytest.mark.parametrize('built',[dict(CHIP,scene='castle'),dict(CHIP,words='bomb'),dict(CHIP,words='counter'),dict(CHIP,camera=1),'chip',['chip'],None])
def test_a_scene_that_is_not_allowed_is_left_out(studio,built):
    _,video=studio.go(dict(scenes=[dict(scene=1,built=built,shots=['1.1'])]))
    assert not studio.built and json.loads(video['data'])['scenes'][0]['shots'][0]['label']=='1.1'


def test_a_failed_scene_becomes_footage_then_a_card(studio):
    studio.long,studio.broken=3.0,cut.CutError('Blender could not finish a scene')
    card,video=studio.go(dict(scenes=[dict(scene=1,built=CHIP,shots=['1.1'])]))
    assert card['state']=='video_review' and json.loads(video['data'])['scenes'][0]['shots'][0]['label']=='1.1'
    assert '3D did not work in scene 1\n' in video['body'] and len(studio.built)==1
    studio.change('Only the chip please')
    _,video=studio.go(dict(scenes=[dict(scene=1,built=CHIP)]))
    assert list(json.loads(video['data'])['scenes'][0])==['card']


def test_at_most_18_seconds_of_3d_and_no_scene_twice(studio,monkeypatch):
    chip=scenes.LIBRARY['chip']
    monkeypatch.setattr(scenes,'LIBRARY',dict(chip=chip,one=chip,two=chip))
    studio.long=9.24
    monkeypatch.setattr(cut,'narration',lambda *a,**k:a[-1].write_bytes(b'x'))
    studio.go(dict(scenes=[dict(scene=1,built=CHIP),dict(scene=2,built=dict(CHIP,scene='one',words='miles')),dict(scene=3,built=dict(CHIP,scene='two',words='who'))]))
    assert all(s['seconds']>7.5 for s in studio.built[:2]) and 15<sum(s['seconds'] for s in studio.built)<=18
    studio.built.clear()
    studio.change('The chip everywhere')
    _,video=studio.go(dict(scenes=[dict(scene=2,built=dict(CHIP,words='miles')),dict(scene=3,built=dict(CHIP,scene='two',words='who'))]))
    assert [s['scene'] for s in studio.built].count('chip')==1


def test_a_change_renders_only_the_part_that_was_named(studio):
    studio.long=3.0
    studio.go(dict(scenes=[dict(scene=1,built=CHIP),dict(scene=2,shots=['2.1']),dict(scene=3,shots=['3.1'])]))
    studio.change('Another picture for the end')
    _,video=studio.go(dict(scenes=[dict(scene=3,shots=['3.2'])]))
    new=json.loads(video['data'])['scenes']
    assert new[0]==dict(built=CHIP) and new[2]['shots'][0]['label']=='3.2'
    assert studio.built[1:]==studio.built[:1]    # Asked for the very same scene, which is kept on disk.
    assert studio.asked[1][1]['scenes'][0]['now']['built']==CHIP


def test_what_the_owner_said_about_earlier_videos_is_sent(studio):
    studio.go(GOOD)
    studio.change('Too bright, I like it dark')
    studio.go(dict(scenes=[]))
    assert studio.asked[0][1]['owner_remarks']==[] and studio.asked[1][1]['owner_remarks']==['Too bright, I like it dark']
    with studio.store.tx() as db:
        studio.store._queue(db,1,'video','No faces please')    # What the owner said while the first video was in line.
        db.execute("UPDATE cards SET state='making' WHERE id=1")
    studio.go(dict(scenes=[dict(scene=n,shots=[f'{n}.1']) for n in (1,2,3)]))
    assert studio.asked[2][1]['owner_remarks']==['Too bright, I like it dark','No faces please'] and 'owner_request' not in studio.asked[2][1]
    assert 'castle' not in studio.asked[0][0] and scenes.LIBRARY['chip'].shows in studio.asked[0][0]


def test_the_owner_can_ask_how_far_the_video_is(studio,monkeypatch):
    seen=[]
    step=studio.store.step
    monkeypatch.setattr(studio.store,'step',lambda card,words=None:(step(card,words),seen.append(studio.store.now(studio.store.card(1)))))
    studio.go(GOOD)
    assert seen==['Maker is on the video: recording the voice','Maker is on the video: choosing pictures',*(f'Maker is on the video: making part {n} of 3' for n in (1,2,3)),
                  'Maker is on the video: putting it together','the video is waiting for Maker to start'] and studio.store.steps=={}


def test_a_failure_does_not_leave_an_old_progress_message(studio):
    studio.shelf.problem=program.Failed('a picture library did not answer',False)
    studio.go()
    assert studio.store.steps=={}


STOPS=[('speak','voice',1),('search','search',1),('chosen','after the answer',0),('render','3d',0),('shot','drawing',0),('titles','captions',0),('join','joining',0),('check','checking',0)]


@pytest.mark.parametrize('where,name,left',STOPS)
def test_a_stop_at_every_step_never_asks_twice(studio,monkeypatch,where,name,left):
    """left is how many answers the second try still needs, because nothing was asked before the stop."""
    class PowerCut(BaseException):pass
    studio.long=3.0
    owner,attribute=dict(speak=(studio.maker,'speak'),search=(studio.shelf,'search'),chosen=(studio.maker,'build'),render=(studio.maker,'render')).get(where) or (cut,where)
    real,done=getattr(owner,attribute),[]
    def once(*args,**more):
        if not done:
            done.append(1)
            raise PowerCut
        return real(*args,**more)
    monkeypatch.setattr(owner,attribute,once)
    answer=dict(scenes=[dict(scene=1,built=CHIP),dict(scene=2,shots=['2.1']),dict(scene=3,shots=['3.1'])])
    with pytest.raises(PowerCut):
        studio.go(answer)
    assert len(studio.answers)==left
    runner.recover(studio.store,{(False,'video'):Worker(studio.maker.video,False,careful=True)})
    card,video=studio.go()
    assert card['state']=='video_review' and studio.store.spent()==1 and len(studio.asked)==1
    assert json.loads(video['data'])['scenes'][0]==dict(built=CHIP)


def test_chat_answers_while_a_video_is_made(studio):
    busy,go_on,answered,stop=threading.Event(),threading.Event(),threading.Event(),threading.Event()
    speak=studio.maker.speak
    def slow(*args):
        busy.set()
        go_on.wait(20)
        return speak(*args)
    studio.maker.speak=slow
    studio.answers=[GOOD]
    def brain(what,card,instructions,prompt):
        return dict(wishes=[dict(do='chat',ask='Hello! Maker is on it.')])
    threads,alive=app.start(studio.store,{**practice.WORKERS,(False,'video'):Worker(studio.maker.video,False,careful=True)},brain,lambda *a:'',stop)
    try:
        assert busy.wait(10)
        studio.store.hear('hi',5000)
        for _ in range(100):
            if studio.store.rows("SELECT * FROM talk WHERE state='done'"):
                answered.set()
                break
            stop.wait(.1)
        assert answered.is_set() and studio.store.card(1)['state']=='making'
    finally:
        go_on.set()
        stop.set()
        for thread in threads:thread.join(20)


def test_a_change_touches_only_what_was_asked(studio):
    _,first=studio.go(GOOD)
    studio.change('Another opening shot, and speak faster')
    card,second=studio.go(dict(scenes=[dict(scene=1,shots=['0.1'])],speed='faster',captions='huge'))
    old,new=json.loads(first['data']),json.loads(second['data'])
    assert card['state']=='video_review' and second['number']==2 and studio.store.spent()==2
    assert new['scenes'][0]['shots'][0]['label']=='0.1' and new['scenes'][1:]==old['scenes'][1:]
    assert (new['speed'],new['captions'],studio.spoken[-1][1])==('faster','normal','faster')
    words,skip=studio.shelf.asked[1]
    assert words['0'].startswith('Another opening') and 'https://pixabay.com/11' in skip
    assert studio.asked[1][1]['scenes'][0]['now']['pictures'][0]['label']=='now 1a'
    assert studio.shelf.saved.count('3.3')==1    # The kept picture is not downloaded again.


def test_asking_for_other_words_makes_nothing_and_keeps_the_video(studio):
    studio.go(GOOD)
    studio.change('Say it was a dog')
    card,video=studio.go(dict(words=True))
    assert card['state']=='video_review' and video['number']==1
    assert any('Change words' in r['text'] and 'length' in r['text'] for r in studio.store.rows('SELECT * FROM outbox'))
    assert 'longer or shorter video' in maker.rules(maker.AGAIN)
    assert tap(studio.store,'approve')[0]=='Approved.' and studio.store.card(1)['state']=='planning'


@pytest.mark.parametrize('card,good',[(['17,569'],True),(['Its counter read 17,569'],True),(['The box under the seat'],True),(['17,570'],False),(['17'],False),
    (['mechanic put it there'],False),(['17,569 The car had done'],False),(['x'*29],False),([],False),(['a']*4,False),(['...'],False),('17,569',False),([5],False)])
def test_cards_show_only_approved_words(card,good):
    made=maker.scene(dict(card=card),SCRIPT['beats'][1],SCRIPT,{})
    assert made==(dict(card=card) if good else dict(card=['Its counter read 17,569']))


@pytest.mark.parametrize('answer',[{},dict(scenes='no'),dict(scenes=[dict(scene=1,shots=['9.9',3]),dict(scene='2'),5]),dict(scenes=[dict(scene=1,shots='1.1')])])
def test_a_useless_answer_still_gives_a_video_and_is_not_repeated(studio,answer):
    card,video=studio.go(answer)
    assert card['state']=='video_review' and studio.store.spent()==1
    assert all('card' in s for s in json.loads(video['data'])['scenes'])


def test_the_choice_is_paid_for_once_when_ffmpeg_fails(studio,monkeypatch):
    real,calls=cut.join,[]
    def join(*args):
        calls.append(1)
        if len(calls)<3:
            raise cut.CutError('FFmpeg could not finish a step')
        return real(*args)
    monkeypatch.setattr(cut,'join',join)
    card,_=studio.go(GOOD)
    assert card['state']=='video_review' and len(calls)==3 and studio.store.spent()==1


def test_try_again_after_three_failures_is_free(studio,monkeypatch):
    with monkeypatch.context() as patch:
        def fail(*args):raise cut.CutError('FFmpeg could not finish a step')
        patch.setattr(cut,'join',fail)
        assert studio.go(GOOD)[0]['state']=='stuck'
    studio.store.press(studio.store.row("SELECT code FROM buttons WHERE action='retry'")['code'])
    assert studio.go()[0]['state']=='video_review' and studio.store.spent()==1


def test_a_stop_while_choosing_is_never_repeated_alone(studio):
    class PowerCut(BaseException):pass
    with pytest.raises(PowerCut):
        studio.go(PowerCut())
    workers={(False,'video'):Worker(studio.maker.video,False,careful=True)}
    runner.recover(studio.store,workers)
    card,_=studio.go()
    assert card['state']=='stuck' and 'choosing pictures' in card['reason'] and studio.store.spent()==1
    studio.store.press(studio.store.row("SELECT code FROM buttons WHERE action='retry'")['code'])
    assert studio.go(GOOD)[0]['state']=='video_review' and studio.store.spent()==2


@pytest.mark.parametrize('again,tries',[(True,3),(False,1)])
def test_a_library_that_is_down_costs_nothing(studio,again,tries):
    calls=[]
    def search(*args):
        calls.append(1)
        raise program.Failed('a picture library did not answer',again)
    studio.shelf.search=search
    card,_=studio.go()
    assert card['state']=='stuck' and 'did not answer' in card['reason'] and len(calls)==tries and studio.store.spent()==0


def test_a_missing_voice_is_explained_and_the_choice_is_kept(studio):
    def speak(*args):raise program.Failed('the voice is not installed on this laptop',again=False)
    studio.maker.speak=speak
    card,_=studio.go(GOOD)
    assert card['state']=='stuck' and 'not installed' in card['reason']


def test_a_failed_request_is_not_repeated(studio):
    card,_=studio.go(WorkerError('ChatGPT Plus did not finish: x'))
    assert card['state']=='stuck' and studio.store.spent()==1


def test_a_lost_video_is_made_again_from_the_same_choice(studio):
    _,first=studio.go(GOOD)
    Path(first['file']).unlink()
    assert 'on its way' in tap(studio.store,'approve')[0]
    card,second=studio.go()
    assert card['state']=='video_review' and second['number']==2 and second['data']==first['data'] and studio.store.spent()==1


def test_a_full_disk_stops_before_anything_is_spent(studio,monkeypatch):
    monkeypatch.setattr(maker,'ROOM',10**18)
    card,_=studio.go()
    assert card['state']=='stuck' and '5 GB' in card['reason'] and not studio.shelf.asked


def test_pictures_rest_before_another_card_uses_them(studio,clock):
    studio.go(GOOD)
    assert studio.store.resting(1)==set() and 'https://pixabay.com/11' in studio.store.resting(2)
    clock.now+=61*86400
    assert studio.store.resting(2)==set()


def test_downloads_go_two_weeks_after_a_card_closes_and_the_video_stays(studio,clock):
    _,video=studio.go(GOOD)
    clips=studio.store.media/'C1'/'clips'
    tap(studio.store,'reject')
    tap(studio.store,'sure_reject')
    studio.maker.tidy()
    assert clips.exists() and (Path(video['file']).parent/'parts').exists()
    clock.now+=15*86400
    studio.maker.tidy()
    assert not clips.exists() and not (Path(video['file']).parent/'parts').exists() and Path(video['file']).exists()


def test_the_longest_review_fits_under_a_video():
    item=dict(library='Pixabay',kind='photo',number='9'*24,maker='W'*40)
    built=dict(CHIP,words='W'*14)
    assert units(maker.body(75,[dict(built=built,shots=[item,item])]*8,'free',[1,2]))<=CAPTION_LIMIT
    assert units(maker.body(75,[dict(shots=[item,item])]*8,'free',[1,2]))<=CAPTION_LIMIT
    assert units(maker.body(75,[dict(shots=[item]*4)]*8,'free',[1,2]))<=CAPTION_LIMIT and '1. Pixabay photo 9999999999 (WWWWWWWW), and 3 more' in maker.body(9,[dict(shots=[item]*4)])
    for shots in ({},dict(shots=[item]),dict(shots=[item]*3)):
        assert units(maker.body(75,[dict(card=['W'*28]*3,**shots)]*8,'free',[1,2]))<=CAPTION_LIMIT


# The pictures follow the voice

WORDS=[(74,0),(82,2),(87,2),(92,2),(101,2),(104,2),(120,2),(129,2),(134,2),(156,2),(161,2),(170,2),(203,2),(225,0),(235,2),(247,2),(254,2),(259,2),(269,2),(296,2),(320,2)]


def test_cuts_fall_on_the_start_of_a_sentence():
    """The real times of the video whose pictures changed 1.6 seconds away from the sentences."""
    assert maker.timed(364,3,WORDS)[1]==[0,74,225,364]
    assert maker.timed(223,2,[(60,0),(65,2),(132,0),(140,2)])[1]==[0,132,223]


def test_a_long_sentence_is_cut_at_a_word():
    assert maker.timed(240,2,[(40,2),(113,2),(200,2)])[1]==[0,113,240]
    assert maker.timed(240,2,[(113,2),(126,1)])[1]==[0,126,240]    # After a comma is better.


def test_cuts_work_without_any_words():
    assert maker.timed(240,2,[])[1]==[0,120,240] and maker.timed(30,1,[])[1]==[0,30]


def test_no_cut_makes_a_piece_too_short_or_too_long():
    edges=maker.timed(290,2,[(20,0),(280,0),(148,2)])[1]
    assert edges==[0,148,290]


def test_only_whole_sentences_may_stay_a_little_longer():
    assert maker.timed(310,2,[(151,0),(140,2)])[1]==[0,151,310]
    edges=maker.timed(310,3,[(160,2),(100,2),(210,2)])[1]
    assert max(b-a for a,b in zip(edges,edges[1:]))<=150


def lengths(real,**longs):
    real.length=lambda line:next((v for k,v in longs.items() if k in line),1.2)


def timeline(video):
    return json.loads((Path(video['file']).parent/'timeline.json').read_text('utf8'))


STORY=dict(title='The books',beats=[dict(say='The books would go through a scanner. But what was meant to happen after the scan was strange. It was only a plan.',show='x'),
    dict(say='Nobody knew.',show='y')])


def test_pictures_change_when_a_sentence_starts_and_a_card_shows_what_is_said(real,monkeypatch):
    with real.store.tx() as db:
        db.execute("UPDATE versions SET data=? WHERE kind='script'",(json.dumps(STORY),))
    lengths(real,scanner=2.2,after=4.4,only=3)
    _,video=real.go(dict(scenes=[dict(scene=1,card=['after the scan','a plan'],shots=['1.1','1.2']),dict(scene=2,shots=['2.1'])]))
    line=timeline(video)
    assert [c['kind'] for c in line['clips']]==['video','card','video','video']
    said={round(v['start']*30) for v in line['voice']}
    assert {round(c['start']*30) for c in line['clips']}<=said
    card,sentence=line['clips'][1],line['voice'][1]
    assert abs(card['start']-sentence['start'])<.04 and card['end']>=sentence['end']-.001


def test_our_own_scene_starts_and_ends_with_the_words():
    marks=[(2.4,0),(3,2),(6.5,2),(7.4,0),(9,2)]
    ends=lambda moment:(lambda start,long:(start,round(start+long,3)))(*maker.place(12,moment,18,marks))
    assert ends(5)==(0,7.4) and ends(8.5)==(7.4,12)
    assert maker.place(5,2,18,marks)==maker.place(5,2,18)==(0,5)


def test_chatgpt_hears_that_pictures_follow_the_sentences(real):
    real.go(dict(scenes=[]))
    instructions,task,_=real.asked[0]
    assert 'in the order the words are said' in instructions
    assert [s['words'] for s in task['scenes'][1]['sentences']]==['Its counter read 17,569.','The car had done 29,000 miles.'] and task['scenes'][1]['sentences'][0]['seconds']==1.4
