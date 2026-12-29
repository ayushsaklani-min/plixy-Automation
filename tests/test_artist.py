import json
from pathlib import Path
import pytest
from PIL import Image
from crew import cut,film,plus,runner,screen
from crew.program import Failed
from crew.runner import Worker,WorkerError
from crew.store import CAPTION_LIMIT,units
from crew.workers import artist
from crew.workers.artist import Artist
from test_decisions import tap
from test_maker import Studio

CODE='<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.back(c,"#102040","#05060c");K.light(c,300+t*200,1000,400,"#ffcc44");K.say(c,t)}</script>'
DESIGN=dict(look='Ink on old paper.',colors=dict(back='#112233',accent='red'),font='Georgia',music=dict(mood='tense',tempo=110),
            drawings=[dict(name='garage',kind='scene',shows='A garage at night'),dict(name='box',kind='object',shows='A wired box'),dict(name='../bad',shows='x')],
            scenes=[dict(scene=1,idea='A box under a seat',motion='It slides in',bright=['box'],drawings=['garage','box','ghost']),dict(scene=2,idea='The counter runs',motion='x'),dict(scene=3,idea='An empty road',motion='x')])


def coded(*numbers,html=CODE,**more):
    return dict(scenes=[dict(scene=n,html=html+f'<!--{n}-->',sounds=[dict(at=.5,kind='boom'),dict(at=99,kind='pop'),dict(at=1,kind='gun')],**more) for n in numbers])


def scored(*scores,first=1):
    return dict(scenes=[dict(scene=n,score=s,problems=['Make it bigger']) for n,s in enumerate(scores,first)])


KINDS=dict(DESIGN='Design the whole video',CODE='Now animate the scenes',LOOK='strictest art director',REPAIR='were not good enough',CHANGE='wants a change',CHOOSE='You chose these real things')


class Easel(Studio):
    """The Maker of the other tests, with an artist and a pretend ChatGPT. Each answer belongs to one kind of request."""
    def __init__(self,store,reel):
        super().__init__(store,reel)
        self.kinds,self.drawn=[],[]
        self.maker.artist=Artist(self.think,self.paint,store)

    def think(self,what,card,instructions,prompt,pictures=(),folder=None,effort='low',read=None):
        kind=next(name for name,words in KINDS.items() if words in instructions)
        assert all(Path(p).parent==folder and Path(p).stat().st_size<1_000_000 for p in pictures) and '{sounds}' not in instructions and '{form}' not in instructions and (read is artist.written)==(kind in ('CODE','REPAIR'))
        self.store.spend(what,card)
        self.kinds.append(kind)
        self.asked.append((instructions,json.loads(prompt),[Path(p).name for p in pictures]))
        answer=self.answers.pop(0)
        if isinstance(answer,BaseException):
            raise answer
        return answer

    def paint(self,what,card,instructions,task,names,folder,pictures=()):
        plus.allowed(pictures,folder)    # The real rule: only pictures from this folder leave the laptop.
        self.store.spend(what,card)
        self.kinds.append('DRAW')
        self.drawn.append(task)
        for name in names:
            Image.new('RGB',(600,900),(0,255,0) if name=='box' else (90,60,30)).save(folder/f'{name}.png')
            if name=='box':
                picture=Image.open(folder/'box.png');picture.paste((200,40,40),(200,300,400,600));picture.save(folder/'box.png')
        return {name:folder/f'{name}.png' for name in names}


def test_a_whole_video_is_drawn(easel,monkeypatch):
    monkeypatch.setattr(screen,'filled',lambda files:(.8,.8))    # These small scenes are emptier than real ones.
    card,video=easel.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert card['state']=='video_review',card['reason']
    seconds=float(cut.facts(video['file'])['format']['duration'])
    cut.check(video['file'],seconds)
    assert easel.kinds==['DESIGN','DRAW','CODE','LOOK'] and easel.store.spent()==4
    said=easel.asked[1][1]['scenes'][1]['SAY']
    assert said[0]['w']=='Its' and 0<=said[0]['at']<.2 and said[-1]['end']<=easel.asked[1][1]['scenes'][1]['seconds']
    data=json.loads(video['data'])
    assert data['scenes'][0]['sounds']==[dict(at=.5,kind='boom')] and data['scenes'][0]['shown']==1 and data['scenes'][0]['moves']>1
    assert data['files']==dict(garage='1-garage.jpg',box='1-box.png') and Image.open(Path(video['file']).parent.parent/'drawings'/'1-box.png').size==(200,300)
    assert easel.asked[1][2]==['see-garage.jpg','see-box.jpg'] and easel.asked[2][2]==['sheet-1.jpg','sheet-2.jpg','sheet-3.jpg']
    line=json.loads((Path(video['file']).parent/'timeline.json').read_text('utf8'))
    assert [c['kind'] for c in line['clips']]==['drawn']*3 and line['clips'][-1]['end']==line['seconds'] and all(a['end']==b['start'] for a,b in zip(line['clips'],line['clips'][1:]))
    assert '1. A box under a seat' in video['body'] and 'AI drawings' in video['body'] and not easel.shelf.asked


def test_the_design_is_checked(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    art=json.loads(quick.store.latest(1,'video')['data'])['art']
    assert art['colors']==dict(back='#112233',ink='#ffffff',main='#5b7dff',accent='#ffd23f') and art['font']=='Georgia' and art['music']==dict(mood='tense',tempo=110)
    assert [d['name'] for d in art['drawings']]==['garage','box'] and art['scenes'][0]['drawings']==['garage','box']


def test_the_weakest_scenes_are_repaired_and_a_worse_repair_is_thrown_away(quick):
    better,worse=CODE.replace('ffcc44','ff0000'),CODE.replace('ffcc44','00ff00')
    card,video=quick.go(DESIGN,coded(1,2,3),scored(6,9,5),dict(scenes=[coded(1,html=better)['scenes'][0],coded(3,html=worse)['scenes'][0]]),
                        dict(scenes=[dict(scene=1,score=9,problems=[]),dict(scene=3,score=3,problems=['worse'])]),dict(scenes=[]))
    assert quick.kinds==['DESIGN','DRAW','CODE','LOOK','REPAIR','LOOK','REPAIR'],card['reason']
    first,third=(json.loads(video['data'])['scenes'][n] for n in (0,2))
    assert 'ff0000' in first['html'] and 'ffcc44' in third['html'] and third['score']==5 and 'before' not in first
    sent=quick.asked[3][1]
    assert [s['scene'] for s in sent['scenes']]==[1,3] and sent['scenes'][0]['problems']==['Make it bigger'] and sent['scenes'][0]['html'].startswith('<script>')
    assert quick.asked[4][2]==['sheet-1.jpg','sheet-3.jpg']


def test_code_that_does_not_run_is_repaired_or_becomes_a_simple_scene(quick):
    broken=dict(scenes=[*coded(1,2)['scenes'],dict(scene=3,html='broken')])
    card,video=quick.go(DESIGN,broken,scored(9,9),dict(scenes=[dict(scene=3,html='broken again')]),dict(scenes=[dict(scene=3,html='still broken')]))
    assert card['state']=='video_review',card['reason']
    assert quick.asked[3][1]['scenes'][0]['error']=='it is broken' and 'Simpler than planned: scene 3' in video['body']


def test_a_scene_that_fails_only_when_filmed_becomes_a_simple_one(quick):
    card,video=quick.go(DESIGN,dict(scenes=[*coded(1,2)['scenes'],*coded(3,html=CODE+'stuck')['scenes']]),scored(9,9,9))
    assert card['state']=='video_review' and 'Simpler than planned: scene 3' in video['body']


def test_a_repair_that_does_not_run_never_replaces_a_working_scene(quick):
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,6),*[dict(scenes=[dict(scene=3,html='broken')])]*2,scored(6,first=3),dict(scenes=[]),dict(scenes=[]))
    assert 'ffcc44' in json.loads(video['data'])['scenes'][2]['html'] and 'Simpler' not in video['body']
    assert any('did not run: it is broken' in p for p in quick.asked[-1][1]['scenes'][0]['problems'])


def test_words_that_are_not_shown_get_captions_and_new_claims_are_told(quick):
    html=CODE+'claims'
    card,video=quick.go(DESIGN,dict(scenes=[*coded(1)['scenes'],*coded(2,html=CODE+'silent')['scenes'],*coded(3,html=html)['scenes']]),scored(9,9,9))
    lines=(Path(video['file']).parent/'parts'/'words.ass').read_text('utf8')
    assert 'counter' in lines and 'mechanic' not in lines
    assert 'On screen but not in the script: ABOUT 40 TONS' in video['body'] and quick.asked[2][1]['scenes'][2]['words_not_spoken']==['ABOUT 40 TONS']


def test_drawings_and_a_critic_that_fail_do_not_stop_the_video(quick,monkeypatch):
    def nothing(*_,**__):
        quick.store.spend('video',1);raise WorkerError('ChatGPT Plus did not finish')
    quick.maker.artist.draw=nothing
    card,video=quick.go(DESIGN,coded(1,2,3),WorkerError('x'),dict(scenes=[]))
    assert card['state']=='video_review' and json.loads(video['data'])['files']=={}


def test_what_was_paid_for_is_never_asked_again(quick):
    card,_=quick.go(DESIGN,WorkerError('ChatGPT Plus did not finish'))
    assert card['state']=='stuck' and quick.kinds==['DESIGN','DRAW','CODE']
    quick.store.press(quick.store.row("SELECT code FROM buttons WHERE action='retry'")['code'])
    card,_=quick.go(coded(1,2,3),scored(9,9,9))
    assert card['state']=='video_review' and quick.kinds==['DESIGN','DRAW','CODE','CODE','LOOK']


def test_a_stop_during_a_request_is_explained_and_counted(quick):
    with pytest.raises(KeyboardInterrupt):
        quick.go(KeyboardInterrupt())
    workers={(False,'video'):Worker(quick.maker.video,False,careful=True)}
    runner.recover(quick.store,workers)
    card,_=quick.go()
    assert card['state']=='stuck' and 'stopped while ChatGPT was working' in card['reason'] and quick.maker.artist.used()==1


def test_one_video_never_uses_more_than_its_share(quick,monkeypatch):
    monkeypatch.setattr(artist,'MOST',6)
    card,_=quick.go(DESIGN,coded(1,2,3),scored(5,5,5),coded(1,2,3),scored(5,5,5))
    assert card['state']=='video_review' and quick.store.spent()==6 and quick.kinds[-1]=='LOOK'


def test_a_change_touches_only_what_was_asked(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('make the road blue and the music quieter')
    blue=CODE.replace('ffcc44','0000ff')
    card,video=quick.go(dict(scenes=[dict(scene=3,problems=['A blue road'])],sound='quiet'),coded(3,html=blue),scored(9,first=3))
    assert card['state']=='video_review' and quick.kinds[4:]==['CHANGE','REPAIR','LOOK']
    data=json.loads(video['data'])
    assert 'ffcc44' in data['scenes'][0]['html'] and '0000ff' in data['scenes'][2]['html'] and data['sound']=='quiet'
    assert quick.asked[-2][1]['scenes'][0]['problems'][0]=='The owner asked: make the road blue and the music quieter'
    assert (Path(video['file']).parent/'parts'/'s1.mp4').exists()


def test_a_change_can_bring_a_new_drawing(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('show a dog on the road')
    card,video=quick.go(dict(drawings=[dict(name='dog',kind='object',shows='A dog',scenes=[3]),dict(name='box',shows='again')]),coded(3,html=CODE+'dog'),scored(9,first=3))
    data=json.loads(video['data'])
    assert quick.kinds[4:]==['CHANGE','DRAW','REPAIR','LOOK'] and data['art']['scenes'][2]['drawings']==['dog'] and data['files']['dog'].startswith('2-dog')


def test_other_words_are_for_writer_and_a_change_that_fails_is_told(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('say it shorter')
    card,video=quick.go(dict(words='say it shorter'))
    assert card['state']=='video_review' and video['number']==1
    quick.change('bigger box')
    card,_=quick.go(dict(scenes=[dict(scene=1,problems=['Bigger'])]),dict(scenes=[dict(scene=1,html='broken')]),dict(scenes=[dict(scene=1,html='broken')]))
    assert card['state']=='stuck' and 'could not make the change work' in card['reason']


def test_a_lost_video_is_made_again_for_free(quick):
    _,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    Path(video['file']).unlink()
    tap(quick.store,'approve')
    card,_=quick.go()
    assert card['state']=='video_review' and quick.store.spent()==4


def test_maker_learns_from_approved_videos_and_looks_for_something_new(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,10,9))
    assert quick.store.liked()==[] and [(l['look'],l['font'],l['colors']['back']) for l in quick.store.looks()]==[('Ink on old paper.','Georgia','#112233')]
    tap(quick.store,'approve')
    assert quick.store.liked()==[CODE+'<!--2-->']


def noted(plain=(),paid='own',**more):
    from crew.workers.maker import described
    scenes=[dict(html='x',sounds=[],extra=['CASE FILE',f'{2*n:02}',f'{2*n+1:02}']) for n in range(9)]
    return described(74,dict(scenes=scenes,art=dict(style='Paper',scenes=[dict(idea='An idea that is quite long')]*9),**more),list(plain),paid)


def test_a_recorded_video_says_so_and_a_counter_does_not_fill_the_note():
    body=noted(plain=[5],unchanged=[9],script_notes=['w'*150])
    assert body.startswith('74 seconds, spoken by your recording, AI drawings') and 'AI voice' not in body
    assert 'Simpler than planned: scene 5' in body and 'Still as before: scene 9' in body and 'I did not check my last work on scene 9' not in body
    assert 'CASE FILE, numbers from 00 to 17' in body and '01, 02' not in body
    assert noted(paid='free').startswith('74 seconds, AI voice, AI drawings')


def test_a_single_wrong_number_on_screen_is_still_told():
    from crew.workers.maker import described
    plan=dict(scenes=[dict(html='x',sounds=[],extra=['97','EFF'])],art=dict(scenes=[dict(idea='i')]))
    assert 'On screen but not in the script: 97, EFF' in described(9,plan,[],'own')


@pytest.mark.parametrize('ordered',[True,False])
def test_a_name_from_the_order_may_be_written_large(quick,monkeypatch,ordered):
    """The script or the owner asked to see it, so it is no second narration."""
    draw=screen.draw
    monkeypatch.setattr(screen,'draw',lambda *a,**k:dict(draw(*a,**k),own=[{'Cover Your Tracks':90}]))
    if ordered:
        monkeypatch.setattr(quick.store,'said',lambda card,pictures=False,who=None:['End on Cover Your Tracks, large and calm'])
    broken=dict(scenes=[])
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,9) if ordered else broken,*[broken]*6)
    assert card['state']=='video_review',card['reason']
    assert ('Simpler than planned' in video['body'])==(not ordered)


def test_a_web_address_on_screen_is_no_sentence():
    orders=['End on Cover Your Tracks and its address']
    assert artist.named('coveryourtracks.eff.org',orders) and artist.named('Cover Your Tracks https://coveryourtracks.eff.org/',orders)
    assert not artist.named('Buy it now at shop.example.com',orders) and not artist.named('',orders)


def manager_sends(quick,wish='One consistent flat-vector style, quiet'):
    """The card of this studio came from the manager with a finished script."""
    with quick.store.tx() as db:
        db.execute("INSERT INTO plans(wish,data,created) VALUES(?,?,0)",(wish,json.dumps(dict(want='w',parts=['a'],given=dict(who='Instinct')))))
    old=quick.maker.artist.begin
    def begin(job):
        with quick.store.tx() as db:db.execute('UPDATE cards SET plan=1,part=1')
        old(job)
    quick.maker.artist.begin=begin


FLAT=dict(DESIGN,scenes=[dict(s,made='code') for s in DESIGN['scenes']])
DEEP=dict(DESIGN,look='Clay under a lamp.',scenes=[dict(s,made='3d') for s in DESIGN['scenes']])


def test_a_technique_named_by_the_manager_is_only_a_suggestion(quick):
    manager_sends(quick)
    quick.go(dict(FLAT,flat_because='The order says so'),DEEP,coded(1,2,3),scored(9,9,9))
    assert quick.kinds[:3]==['DESIGN','DESIGN','DRAW'] and quick.asked[0][1]['wish']['from_manager'] is True
    assert 'flat' in quick.asked[1][1]['problem'] and [s['made'] for s in json.loads(quick.store.latest(1,'video')['data'])['art']['scenes']]==['3d']*3


def test_a_flat_video_needs_a_reason_and_is_asked_only_once(quick):
    quick.go(FLAT,FLAT,coded(1,2,3),scored(9,9,9))
    assert quick.kinds.count('DESIGN')==2 and quick.store.card(1)['state']=='video_review'


def test_the_owner_may_have_a_flat_video(quick):
    quick.go(dict(FLAT,flat_because='The owner wants flat paper'),coded(1,2,3),scored(9,9,9))
    assert quick.kinds.count('DESIGN')==1 and 'from_manager' not in quick.asked[0][1].get('wish',{})


def deep_scene():
    answer=coded(1,2,3)
    answer['scenes'][0]['html']+='<!--SPACE-->'
    return answer


def test_a_3d_scene_is_filmed_in_blender_and_judged_from_there(quick):
    quick.go(DESIGN,deep_scene(),scored(9,9,9))
    assert quick.filmed==['draw','clip']


@pytest.mark.parametrize('problem',[cut.CutError('no Blender'),film.Unfit('too many')])
def test_without_blender_the_preview_is_used(quick,monkeypatch,problem):
    def broken(*_,**__):raise problem
    monkeypatch.setattr(film,'clip',broken)
    quick.go(DESIGN,deep_scene(),scored(9,9,9))
    assert quick.store.card(1)['state']=='video_review' and not list((quick.maker.artist.home/'drawn').glob('*-film'))


def test_maker_is_told_why_a_scene_cannot_be_filmed(quick,monkeypatch):
    def broken(*_,**__):raise film.Unfit('there are more than 800 things')
    monkeypatch.setattr(film,'draw',broken)
    quick.go(DESIGN,deep_scene(),scored(9,9,9),dict(scenes=[]))
    assert quick.kinds[4]=='REPAIR' and any('800 things' in p for p in quick.asked[3][1]['scenes'][0]['problems'])


class Shop:
    """A library with one desk and one light."""
    def __init__(self):self.looked,self.fetched=[],[]
    def look(self,wishes,sheet):
        self.looked.append(wishes);Image.new('RGB',(50,50)).save(sheet)
        return {w['name']:[dict(id='a',kind=w['kind'],title='first'),dict(id='b',kind=w['kind'],title='second')] if w['name']!='ghost' else [] for w in wishes}
    def fetch(self,item):
        self.fetched.append(item['id'])
        if item['kind']=='light':raise Failed('no')
        return dict(kind='model',size=[1,.5,.3],parts=[])
    def there(self,prop):return True
    def browser(self,props):return {'prop_desk_0':Path(__file__)},{name:dict(kind='model',parts=[]) for name in props}
    def film(self,props):return {name+'_0':{} for name in props}


REAL=dict(DEEP,props=[dict(name='desk',kind='model',shows='old desk'),dict(name='room',kind='light',shows='attic'),dict(name='ghost',kind='material',shows='x y'),dict(name='bad',kind='car',shows='car')],
          scenes=[dict(s,props=['desk','room','ghost','bad']) if s['scene']==1 else s for s in DEEP['scenes']])


def test_real_things_are_found_chosen_and_given_to_their_scene(quick):
    quick.maker.artist.shelf=shop=Shop()
    quick.go(REAL,dict(choose=dict(desk=2,room=1)),coded(1,2,3),scored(9,9,9))
    assert [w['name'] for w in shop.looked[0]]==['desk','room','ghost'] and shop.fetched==['b','a']
    assert quick.kinds[:2]==['DESIGN','CHOOSE'] and set(quick.asked[1][1]['wanted'][0]['pictures'])=={'1','2'}
    told=quick.asked[2][1]['scenes']
    assert not any('prop_' in d for d in told[0]['drawings']) and told[0]['props']==[dict(name='desk',kind='model',title='second',sides=[1,.5,.3])] and 'props' not in told[1] and 'SPACE.model' in quick.asked[2][0]
    assert '3D things from Poly Haven' in quick.store.latest(1,'video')['body']


@pytest.mark.parametrize('answer',[dict(choose=dict(desk=0,room=9)),dict(choose=['desk']),dict()])
def test_without_a_fitting_thing_maker_builds_it(quick,answer):
    quick.maker.artist.shelf=shop=Shop()
    quick.go(REAL,answer,coded(1,2,3),scored(9,9,9))
    assert shop.fetched==[] and quick.store.card(1)['state']=='video_review'


def test_a_library_that_does_not_answer_never_stops_a_video(quick):
    quick.maker.artist.shelf=shop=Shop()
    def broken(*_):raise Failed('no internet')
    shop.look=broken
    quick.go(REAL,coded(1,2,3),scored(9,9,9))
    assert 'CHOOSE' not in quick.kinds and quick.store.card(1)['state']=='video_review'


def test_the_lower_of_two_scores_counts(quick):
    rows=[dict(scene=1,explains=9,stops=5,problems=['Dull']),dict(scene=2,explains=9,stops=9,problems=[]),dict(scene=3,score=9,problems=[])]
    quick.go(DESIGN,coded(1,2,3),dict(scenes=rows),dict(scenes=[]),dict(scenes=[]))
    assert quick.kinds[3:5]==['LOOK','REPAIR'] and [s['score'] for s in json.loads(quick.store.latest(1,'video')['data'])['scenes']]==[5,9,9]


def test_the_art_director_can_order_a_flat_scene_in_3d(quick):
    """Then the animator gets the tools for it."""
    rows=[dict(scene=1,explains=8,stops=4,made='3d',problems=['Build a real desk']),dict(scene=2,score=9,made='nonsense'),dict(scene=3,score=9)]
    quick.go(DESIGN,coded(1,2,3),dict(scenes=rows),dict(scenes=[]),dict(scenes=[]))
    assert quick.kinds[4]=='REPAIR' and 'SPACE.box' in quick.asked[3][0] and quick.asked[3][1]['scenes'][0]['made']=='3d'
    assert [s['made'] for s in json.loads(quick.store.latest(1,'video')['data'])['art']['scenes']]==['3d','drawn','drawn']


def test_empty_space_is_measured_and_must_be_used(quick,monkeypatch):
    monkeypatch.setattr(screen,'filled',lambda files:(.2,.05))
    monkeypatch.setattr(screen,'like',lambda one,other:.95)
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9),dict(scenes=[]))
    told=quick.asked[2][1]['scenes'][0]
    assert (told['screen_used'],told['lower_third_used'],told['looks_like_scenes'],told['made'])==(.2,.05,[2,3],'drawn')
    assert quick.kinds[4]=='REPAIR' and any('20%' in p and 'lower third' in p for p in quick.asked[3][1]['scenes'][0]['problems'])


def test_the_message_always_fits():
    from crew.workers.maker import described
    scenes=[dict(html='x',sounds=[],extra=['W'*40]*12) for _ in range(11)]
    plan=dict(scenes=scenes,unchanged=[1,2,3],art=dict(scenes=[dict(idea='i'*90)]*11))
    assert units(described(120,plan,[5,6],'free'))<=CAPTION_LIMIT


@pytest.mark.parametrize('answer',[{},dict(look='x'),dict(look=5,scenes=[{}])])
def test_a_useless_design_stops_before_more_is_spent(quick,answer):
    card,_=quick.go(answer)
    assert card['state']=='stuck' and quick.store.spent()==1


# Found in the first real trial: ChatGPT put code with quotes inside JSON, the JSON was broken, and three better scenes were lost.

def test_code_is_read_without_any_wrapping():
    code='<script>\nconst a="it\'s \\"here\\"";\nwindow.frame=t=>{}\n</script>'
    found=artist.written(f'Here it is:\n```\n=== scene 2 | 1.2 boom | 3 pop\n```html\n{code}\n```\n=== scene 4\n<style>p{{}}</style>{code}\n```')
    assert found==dict(scenes=[dict(scene=2,html=code,sounds=[dict(at=1.2,kind='boom'),dict(at=3.0,kind='pop')]),dict(scene=4,html='<style>p{}</style>'+code,sounds=[])])
    assert artist.written('=== scene 1\n<script>const a=1;') is None and artist.written('sorry') is None


def test_every_weak_scene_is_repaired_the_weakest_first(quick,monkeypatch):
    monkeypatch.setattr(artist,'TOGETHER',2)
    better=CODE.replace('ffcc44','ff0000')
    card,_=quick.go(DESIGN,coded(1,2),coded(3),scored(7,5,6),coded(2,3,html=better),WorkerError('unreadable'),scored(9,9,first=2),coded(1,html=better),scored(9))
    assert quick.kinds==['DESIGN','DRAW','CODE','CODE','LOOK','REPAIR','REPAIR','LOOK','REPAIR','LOOK'],card['reason']
    assert [[s['scene'] for s in quick.asked[n][1]['scenes']] for n in (4,5,6,7)]==[[2,3],[1],[2,3],[1]]
    assert all('ff0000' in s['html'] for s in json.loads(quick.store.latest(1,'video')['data'])['scenes'])


# The owner: every video must fit its own story, and Maker must learn by himself.

def test_the_choices_for_this_story_reach_the_animation_and_the_music(quick,monkeypatch):
    heard={}
    monkeypatch.setattr(artist.score,'write',lambda *a,**k:heard.update(wish=a[1],**k) or a[4].write_bytes(b''))
    design=dict(DESIGN,style='Old ink',facts=['Receipts: 1, 2 and 3 miles',5],places_because='A chase',music=dict(mood='tense',tempo=110,lead='strings',chords=['Dm9','Bbmaj7']),
                scenes=[dict(s,place=f'place {n}',change=c,energy=e) for n,(s,c,e) in enumerate(zip(DESIGN['scenes'],('push','explode','melt'),(.2,1,5)),1)])
    card,video=quick.go(design,coded(1,2,3),scored(9,9,9))
    assert card['state']=='video_review',card['reason']
    sent=quick.asked[1][1]
    assert sent['design']['facts']==['Receipts: 1, 2 and 3 miles'] and sent['scenes'][1]['place']=='place 2'
    assert [(s['arrives'],s['leaves']) for s in sent['scenes']]==[('start of the video','push'),('push','cut'),('cut','end of the video')] and quick.changes==['push','cut']
    assert heard['wish']['lead']=='strings' and [e for _,e in heard['energy']]==[.2,1,1] and 'Style: Old ink' in video['body']


def look(back,main,accent,font,mood,lead):
    return dict(colors=dict(back=back,main=main,accent=accent),font=font,music=dict(mood=mood,lead=lead))


def test_a_design_like_an_earlier_one_is_noticed():
    old=look('#102b2d','#68d6be','#ffb448','Bahnschrift','wonder','bells')
    assert len(artist.alike(look('#0c2233','#60d0c0','#ffd23f','Georgia','calm','piano'),old))==3
    assert artist.alike(look('#f8e3bd','#c43d1c','#2e6b62','Georgia','bright','marimba'),old)==[]


@pytest.mark.parametrize('why,many',[('',2),('It is part 2 of the same series',1)])
def test_a_video_that_looks_like_the_last_one_is_designed_again(quick,monkeypatch,why,many):
    earlier=dict(look='x',places=[],**{k:v for k,v in artist.designed(DESIGN,3).items() if k in ('colors','font','music')})
    monkeypatch.setattr(quick.store,'looks',lambda:[earlier])
    other=dict(DESIGN,look='Cut paper',font='Candara',colors=dict(back='#f8e3bd',ink='#3b2418',main='#c43d1c',accent='#2e6b62'))
    card,video=quick.go(*([dict(DESIGN,same_because=why)] if why else [DESIGN,other]),coded(1,2,3),scored(9,9,9))
    assert quick.kinds.count('DESIGN')==many,card['reason']
    if not why:
        assert 'the same back colour' in quick.asked[1][1]['problem'] and json.loads(video['data'])['art']['look']=='Cut paper'
        assert '#f8e3bd' in quick.asked[2][1]['examples'][0]    # A light video gets the light example.


def test_what_is_wrong_is_repaired_first_and_never_hidden(quick):
    bad=dict(scenes=[dict(scene=1,score=9,problems=[]),dict(scene=2,score=9,wrong=['It shows 0 miles'],problems=[]),dict(scene=3,score=9,problems=[])],lessons=['Carry every number over'])
    still=dict(scenes=[dict(scene=2,score=9,wrong=['It shows 0 miles'],problems=[])])
    card,video=quick.go(DESIGN,coded(1,2,3),bad,coded(2),still,coded(2),still)
    assert quick.kinds==['DESIGN','DRAW','CODE','LOOK','REPAIR','LOOK','REPAIR','LOOK'],card['reason']
    assert quick.asked[3][1]['scenes'][0]['problems'][0]=='This is wrong and must be right: It shows 0 miles' and 'could not fix this: scene 2: It shows 0 miles' in video['body']
    assert quick.store.lessons()==['Carry every number over']


def test_a_right_scene_is_kept_when_the_repair_is_prettier_but_wrong(quick):
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,6),coded(3,html=CODE+'pretty'),dict(scenes=[dict(scene=3,score=10,wrong=['A false number'])]),dict(scenes=[]))
    assert 'pretty' not in json.loads(video['data'])['scenes'][2]['html'] and 'could not fix' not in video['body']


def test_words_too_small_for_a_phone_are_found(quick):
    card,video=quick.go(DESIGN,dict(scenes=[*coded(1,2)['scenes'],*coded(3,html=CODE+'tiny')['scenes']]),scored(9,9,9),coded(3),scored(9,first=3))
    assert quick.asked[2][1]['scenes'][2]['too_small']==['tiny note'] and any('Nobody can read' in p and 'tiny note' in p for p in quick.asked[3][1]['scenes'][0]['problems'])


def test_the_art_director_can_ask_for_another_place(quick):
    first=dict(scored(9,9,6),drawings=[dict(name='street',kind='scene',shows='A wet street',scenes=[3])])
    card,video=quick.go(DESIGN,coded(1,2,3),first,coded(3,html=CODE+'street'),scored(9,first=3))
    assert quick.kinds==['DESIGN','DRAW','CODE','LOOK','DRAW','REPAIR','LOOK'],card['reason']
    assert 'street' in quick.asked[3][1]['scenes'][0]['drawings'] and 'Use the new drawing street.' in quick.asked[3][1]['scenes'][0]['problems']


def test_a_wish_can_change_colours_music_and_how_scenes_change_and_teaches_a_lesson(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('warmer, with a piano')
    card,video=quick.go(dict(colors=dict(back='#552211'),music=dict(lead='piano'),changes=[dict(scene=1,change='zoom')],lesson='Warm stories need warm colours',scenes=[dict(scene=1,problems=['warm'])]),coded(1,html=CODE+'warm'),scored(9))
    art=json.loads(video['data'])['art']
    assert art['colors']['back']=='#552211' and art['music']['lead']=='piano' and art['music']['mood']=='tense' and quick.changes==['zoom','cut'] and quick.store.lessons()==['Warm stories need warm colours']


def test_the_message_fits_with_every_note():
    from crew.workers.maker import described
    scenes=[dict(html='x',sounds=[],score=9,extra=['W'*40]*12,wrong=['f'*300]) for _ in range(11)]
    plan=dict(scenes=scenes,unchanged=[1,2,3],undrawn=['d'*20]*8,script_notes=['n'*200]*2,art=dict(style='s'*50,scenes=[dict(idea='i'*90)]*11))
    assert units(described(120,plan,[5,6],'free'))<=CAPTION_LIMIT


@pytest.mark.parametrize('own,refused',[({'A purr can keep going':110},True),({'as':95,'the':95,'breath changes':95},True),({'A purr can keep going':40},False),({'y':150,'=':150,'m':150,'x':150},False),({'Slope':90,'Fare':90},False)])
def test_own_sentences_are_told_from_labels(own,refused):
    assert bool(artist.sentence(own,'That is why a purr almost never stops.'))==refused


@pytest.mark.parametrize('own,refused',[('But what if',False),('what if nobody tells you the',False),('But what if everybody',True),('nobody tells the prices',True)])
def test_the_approved_words_may_have_his_own_lettering(own,refused):
    assert bool(artist.sentence({word:120 for word in own.split()},'But what if nobody tells you the prices, and you guess?'))==refused


@pytest.mark.parametrize('html,error',[
    ('window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");K.say(c,t)}',''),
    ('window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");K.words(c,t,[{size:130,words:[{w:"A purr can keep going",at:0}]}])}','its own words'),
    ('window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");SAY[4].w="continues";K.say(c,t)}','')])
def test_the_approved_words_cannot_be_changed(tmp_path,html,error):
    worker,plan,scenes=alone(tmp_path)
    found=worker.test(plan,scenes,1,f'<script>const c=K.canvas();{html}</script>')
    assert error in found['error'] if error else found.get('shown')==1 and found['extra']==[] and found['empty']==0


def test_a_scene_that_shows_a_strip_at_the_side_is_weak_and_says_so(tmp_path):
    worker,plan,scenes=alone(tmp_path)
    found=worker.test(plan,scenes,1,'<script>const c=K.canvas();window.frame=t=>{c.clearRect(0,0,1080,1920);c.fillStyle="#445566";c.fillRect(40,0,1040,1920);K.say(c,t)}</script>')
    scene=dict(found,html='x',score=9,problems=[])
    assert .03<found['empty']<.05 and worker.weak(scene) and any('empty' in order for order in worker.orders(scene))


def alone(folder,say='A purr almost never stops'):
    """An artist with one scene and the real browser."""
    worker=Artist(None,None,None)
    worker.home=worker.folder=folder
    plan=dict(art=dict(look='x',colors=dict(back='#112233'),font='Georgia',drawings=[],scenes=[dict(drawings=[],bright=[])]),files={},scenes=[{}])
    return worker,plan,[dict(seconds=2,say=say,words=[dict(w=w,at=.1+n*.3,end=.35+n*.3) for n,w in enumerate(say.split())])]


POSES=dict(name='cat',kind='poses',shows='A red cat',poses=['calm','eyes closed','ears back','looks left'])


def test_poses_need_four_descriptions_and_like_needs_a_known_drawing():
    found=artist.drawings(dict(drawings=[POSES,dict(name='throat',kind='object',shows='Its throat',like='cat'),dict(POSES,name='dog',poses=['calm']),dict(name='hat',kind='object',shows='A hat',like='ghost')]),[],9)
    assert (found['cat']['kind'],len(found['cat']['poses']),found['throat']['like'],found['dog']['kind'])==('poses',4,'cat','object')
    assert 'poses' not in found['dog'] and 'like' not in found['hat']


def test_poses_reach_the_scene_by_name_and_others_are_drawn_to_match(quick):
    shown=[]
    def paint(what,card,instructions,task,names,folder,pictures=()):
        quick.store.spend(what,card);shown.append((names,task.get('references'),[p.name for p in pictures]))
        for name in names:
            picture=Image.new('RGB',(800,800),(0,255,0))
            for x,y in ((100,100),(500,100),(100,500),(500,500)) if name=='cat' else ((250,250),):
                picture.paste((200,60,40),(x,y,x+200,y+200))
            picture.save(folder/f'{name}.png')
        return {name:folder/f'{name}.png' for name in names}
    quick.maker.artist.draw=paint
    design=dict(DESIGN,drawings=[dict(name='throat',kind='object',shows='Its throat',like='cat'),POSES],scenes=[dict(DESIGN['scenes'][0],drawings=['cat','throat']),*DESIGN['scenes'][1:]])
    quick.go(design,coded(1,2,3),scored(9,9,9))
    assert shown[0][0][0]=='cat'
    drawn=next(task for words,task,_ in quick.asked if KINDS['CODE'] in words)['drawings']
    assert [d['name'] for d in drawn if d['name'].startswith('cat')]==['cat_1','cat_2','cat_3','cat_4'] and drawn[1]['pose']=='eyes closed'


def test_what_could_mislead_in_the_script_is_told_to_the_owner(quick):
    quick.go(DESIGN,coded(1,2,3),dict(scored(9,9,9),script=['"Never stops" could mislead. Better: "keeps going".']))
    assert 'About the words' in str(quick.store.latest(1,'video')['body'])


def test_a_name_in_other_letters_is_made_fit_instead_of_dropped():
    found=artist.drawings(dict(drawings=[dict(name='shared_bath_overhead',kind='scene',shows='a',scenes=[2]),dict(name='anchored_fingertip_cutaway_sequence',kind='object',shows='b',like='The bath of scene 1'),
                                         dict(name='Bath',kind='scene',shows='c'),dict(name='../',kind='scene',shows='d')]),['bath'])
    assert list(found)==['sharedbathoverhead','anchoredfingertipcut'] and found['anchoredfingertipcut']['like']=='bath'


def test_a_scene_finds_its_drawings_under_their_own_names(quick):
    quick.go(dict(DESIGN,drawings=[dict(name='night_garage',kind='scene',shows='x'),dict(name='wired_box_for_the_whole_garage',kind='object',shows='y')],
                  scenes=[dict(scene=1,idea='A',motion='x',drawings=['night_garage','wired_box_for_the_whole_garage'])]),coded(1,2,3),scored(9,9,9))
    data=json.loads(quick.store.latest(1,'video')['data'])
    assert data['art']['scenes'][0]['drawings']==['nightgarage','wiredboxforthewholeg'] and set(data['files'])=={'nightgarage','wiredboxforthewholeg'}


def test_a_picture_the_art_director_wants_is_really_drawn_to_match(quick):
    wish=scored(5,9,9)|dict(drawings=[dict(name='garage_from_above',kind='scene',shows='From above',like='garage',scenes=[1])])
    card,video=quick.go(DESIGN,coded(1,2,3),wish,coded(1),scored(9,first=1))
    assert quick.kinds==['DESIGN','DRAW','CODE','LOOK','DRAW','REPAIR','LOOK'],card['reason']
    assert quick.drawn[1]['references']==['garage'] and 'garagefromabove' in json.loads(video['data'])['files']
    assert 'garagefromabove' in quick.asked[3][1]['scenes'][0]['problems'][-1]


def test_a_drawing_that_failed_is_told(quick,monkeypatch):
    def fails(*_):
        raise WorkerError('no')
    monkeypatch.setattr(quick.maker.artist,'draw',fails)
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert 'Not drawn: garage, box' in video['body']


def test_maker_looks_at_a_change_and_repairs_it_until_the_wish_is_met(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('the dog must stand on the road')
    card,video=quick.go(dict(drawings=[dict(name='dog',kind='object',shows='A dog',scenes=[3])],scenes=[dict(scene=3,problems=['Put a dog there'])]),coded(3,html=CODE+'floats'),
                        scored(5,first=3),coded(3,html=CODE+'stands'),scored(9,first=3))
    assert quick.kinds[4:]==['CHANGE','DRAW','REPAIR','LOOK','REPAIR','LOOK'],card['reason']
    first,look,second=(asked[1] for asked in quick.asked[4:7])
    assert first['scenes'][0]['problems'][-1]=='Use the new drawing dog.' and look['owner_request']=='the dog must stand on the road'
    assert [s['scene'] for s in look['scenes']]==[3] and second['scenes'][0]['problems'][:2]==['The owner asked: the dog must stand on the road','Make it bigger']
    data=json.loads(video['data'])
    assert 'stands' in data['scenes'][2]['html'] and data['scenes'][2]['score']==9 and 'asked' not in data


def test_the_owners_wish_reaches_maker(quick):
    """The kind of video and the look the owner asked for were known to Scout and Writer, but not to Maker."""
    with quick.store.tx() as db:
        db.execute("INSERT INTO plans(wish,data,created) VALUES('a dark 3D story, slow and sad',?,0)",(json.dumps(dict(want='w',kind='tale',must=['a lamp'],must_not=[],look='3D clay',tone='sad',parts=['a'],invented=True)),))
    old=quick.maker.artist.begin
    def begin(job):
        with quick.store.tx() as db:db.execute('UPDATE cards SET plan=1,part=1')
        old(job)
    quick.maker.artist.begin=begin
    quick.go(dict(DESIGN,treatment='Long quiet shots.',scenes=[dict(s,made='3d') if s['scene']==1 else s for s in DESIGN['scenes']]),coded(1,2,3),scored(9,9,9))
    wish=quick.asked[0][1]['wish']
    assert (wish['words'],wish['kind'],wish['look'],wish['tone'],wish['made_up'])==('a dark 3D story, slow and sad','tale','3D clay','sad',True)
    code,look=quick.asked[1],quick.asked[2]
    assert code[1]['design']['treatment']=='Long quiet shots.' and [s['made'] for s in code[1]['scenes']]==['3d','drawn','drawn']
    assert 'SPACE.box' in code[0] and 'S=SPACE' in code[1]['examples'][0] and look[1]['wish']==wish


def test_the_3d_kit_is_explained_only_when_a_scene_needs_it(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert 'SPACE.box' not in quick.asked[1][0] and '{space}' not in quick.asked[1][0] and not any('SPACE' in e for e in quick.asked[1][1]['examples'])


def test_a_change_can_turn_a_scene_into_3d(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('scene 2 in real 3D')
    card,video=quick.go(dict(scenes=[dict(scene=2,made='3d',problems=['build it in 3D'])]),coded(2,html=CODE+'new'),scored(9,first=2))
    assert 'SPACE.box' in quick.asked[-2][0] and json.loads(video['data'])['art']['scenes'][1]['made']=='3d'


@pytest.mark.parametrize('name,drawn',[('space',{})])
def test_the_3d_example_runs(tmp_path,name,drawn):
    worker,plan,scenes=alone(tmp_path)
    found=worker.test(plan,scenes,1,(artist.STAGE/'examples'/f'{name}.html').read_text('utf8'))
    assert not found.get('error') and found['shown']==1 and found['empty']==0 and found['moves']>artist.CALM


def test_a_wish_about_pictures_is_never_refused_as_a_wish_about_words(quick):
    """An old remark about the length made Maker refuse a new wish about the pictures."""
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('the fingers must hold the soap')
    card,video=quick.go(dict(words='Increase the duration'),dict(scenes=[dict(scene=2,problems=['hold it'])]),coded(2,html=CODE+'new'),scored(9,first=2))
    assert quick.kinds[4:8]==['CHANGE','CHANGE','REPAIR','LOOK'] and video['number']==2 and 'does not ask for other words' in quick.asked[-3][1]['problem']


def test_a_video_that_is_not_good_yet_says_so(quick):
    """The requests of the week ran out before a repair. The owner got a road without its tyre and no word about it."""
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('the tyre must roll')
    bad=dict(scenes=[dict(scene=2,score=4,problems=['The tyre is missing'])])
    _,video=quick.go(dict(scenes=[dict(scene=2,problems=['roll it'])]),coded(2,html=CODE+'new'),bad,WorkerError('All 35 Plus requests for this week are used'))
    assert 'Not good yet: scene 2: The tyre is missing' in video['body'] and 'I had to stop: All 35 Plus requests' in video['body']


def test_the_owner_can_ask_maker_to_fix_his_own_notes(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('bigger box')
    weak=dict(scenes=[dict(scene=2,score=5,problems=['The box floats'])])
    quick.go(dict(scenes=[dict(scene=2,problems=['Bigger'])]),coded(2,html=CODE+'a'),weak,coded(2,html=CODE+'b'),weak,coded(2,html=CODE+'c'),weak)
    quick.change('fix what you noted')
    quick.go(dict(scenes=[dict(scene=2,problems=['Ground it'])]),coded(2,html=CODE+'d'),scored(9,first=2))
    told=next(task for order,task,*_ in quick.asked if task.get('owner_request')=='fix what you noted' and 'scenes' in task and 'say' in task['scenes'][0])
    assert [s['not_good_yet'] for s in told['scenes']]==[[],['The box floats'],[]]


def test_a_scene_can_use_every_character_of_the_video(quick):
    plan=dict(art=dict(drawings=[dict(name='room'),dict(name='man',poses=['a','b','c','d'])],scenes=[dict(drawings=['man']),dict(drawings=['room'])]))
    assert Artist.wanted(None,plan,1)==['man'] and Artist.wanted(None,plan,2)==['room','man']


def test_maker_goes_on_while_a_scene_gets_better_and_stops_when_it_does_not(quick):
    at=lambda score:dict(scenes=[dict(scene=2,score=score,problems=['Weak'])])
    quick.go(DESIGN,coded(1,2,3),scored(9,5,9),coded(2),at(6),coded(2),at(7),coded(2),at(7.5),coded(2),at(8))
    assert quick.kinds.count('REPAIR')==4 and json.loads(quick.store.latest(1,'video')['data'])['scenes'][1]['score']==8
    quick.change('bigger box')
    before=len(quick.kinds)
    quick.go(dict(scenes=[dict(scene=2,problems=['Bigger'])]),coded(2,html=CODE+'a'),at(5),coded(2,html=CODE+'b'),at(5),coded(2,html=CODE+'c'),at(5))
    assert quick.kinds[before:].count('LOOK')==3 and quick.store.card(1)['state']=='video_review'


def test_every_order_for_a_new_drawing_in_one_version_is_drawn(quick):
    at=lambda score,name:dict(scenes=[dict(scene=3,score=score,problems=['Weak'])],drawings=[dict(name=name,kind='scene',shows='A wet street',scenes=[3])])
    quick.go(DESIGN,coded(1,2,3),dict(at(5,'street'),scenes=[*scored(9,9,5)['scenes']]),coded(3),at(6,'harbour'),coded(3),scored(9,first=3))
    files=json.loads(quick.store.latest(1,'video')['data'])['files']
    assert 'street' in files and 'harbour' in files and quick.kinds.count('DRAW')==3


def test_a_drawing_that_failed_can_be_ordered_again(quick,monkeypatch):
    order=lambda score:dict(scenes=[dict(scene=3,score=score,problems=['Weak'])],drawings=[dict(name='street',kind='scene',shows='A wet street',scenes=[3])])
    paint,failed=quick.maker.artist.draw,[]
    def once(what,card,instructions,task,names,folder,pictures=()):
        if names==['street'] and not failed:
            failed.append(1);raise WorkerError('No picture came')
        return paint(what,card,instructions,task,names,folder,pictures)
    monkeypatch.setattr(quick.maker.artist,'draw',once)
    quick.go(DESIGN,coded(1,2,3),dict(order(5),scenes=scored(9,9,5)['scenes']),coded(3),order(6),coded(3),scored(9,first=3))
    plan=json.loads(quick.store.latest(1,'video')['data'])
    assert 'street' in plan['files'] and [d['name'] for d in plan['art']['drawings']].count('street')==1


def test_two_or_three_poses_are_filled_up_to_four():
    found=artist.drawings(dict(drawings=[dict(POSES,poses=['open','half','closed'])]))['cat']
    assert found['kind']=='poses' and found['poses'][:3]==['open','half','closed'] and len(found['poses'])==4


def test_a_drawing_the_scene_uses_is_never_lost_when_new_ones_come():
    plan=dict(files={f'new{n}':'x' for n in range(6)}|dict(tyre='x',road='x'),scenes=[dict(html='c.drawImage(IMG.tyre,0,0)')],
              art=dict(drawings=[dict(name=f'new{n}') for n in range(6)]+[dict(name='tyre'),dict(name='road')],scenes=[dict(drawings=[f'new{n}' for n in range(6)])]))
    assert 'tyre' in Artist.wanted(None,plan,1) and 'road' not in Artist.wanted(None,plan,1)


def test_nothing_is_drawn_for_a_scene_that_stays_as_it_is(quick):
    at=lambda name:dict(scenes=[dict(scene=3,score=5,problems=['Weak'])],drawings=[dict(name=name,kind='scene',shows='A wet street',scenes=[3])])
    quick.go(DESIGN,coded(1,2,3),dict(at('street'),scenes=scored(9,9,5)['scenes']),coded(3),at('harbour'),coded(3),at('bridge'))
    assert 'bridge' not in json.loads(quick.store.latest(1,'video')['data'])['files'] and quick.kinds[-1]=='LOOK' and quick.kinds.count('DRAW')==3
    assert 'street' in str(quick.asked[-1][1]['drawings_there'])


def test_what_the_owner_asked_for_is_never_replaced_by_the_old_scene(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('show it in stages')
    doubt=dict(scenes=[dict(scene=2,score=5,wrong=['Not clear yet'],problems=['Clearer'])])
    quick.go(dict(scenes=[dict(scene=2,problems=['In stages'])]),coded(2,html=CODE+'stages'),doubt,coded(2,html=CODE+'stages two'),doubt,coded(2,html=CODE+'stages three'),doubt)
    assert 'stages' in json.loads(quick.store.latest(1,'video')['data'])['scenes'][1]['html']


def test_code_that_crashed_is_repaired_itself_and_at_once(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,6),dict(scenes=[dict(scene=3,html='broken idea')]),coded(3,html=CODE+'mended'),scored(9,first=3))
    assert quick.kinds==['DESIGN','DRAW','CODE','LOOK','REPAIR','REPAIR','LOOK']
    assert quick.asked[-2][1]['scenes'][0]['last_try']==dict(html='broken idea',error='it is broken')
    kept=json.loads(quick.store.latest(1,'video')['data'])['scenes'][2]
    assert 'mended' in kept['html'] and 'tried' not in kept


def test_the_critic_knows_what_he_ordered_and_what_a_scene_uses(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,6),coded(3,html=CODE+'<!--IMG.garage-->'),scored(9,first=3))
    looks=[task for order,task,*_ in quick.asked if 'strictest art director' in order]
    assert 'you_said_before' not in looks[0]['scenes'][2] and looks[1]['scenes'][0]['you_said_before']==dict(score=6,problems=['Make it bigger'])
    assert looks[1]['scenes'][0]['uses']==['garage']


MIXED='Five changes, the script stays. 1. Trim the silent tail. 2. Show the box larger. 3. Move the words down.'


def test_one_wish_about_words_never_stops_the_others(quick):
    """Maker took "trim the silent tail" for other words and made none of the five changes."""
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change(MIXED)
    card,video=quick.go(dict(words='Trim the silent tail'),dict(ending='quick',scenes=[dict(scene=1,problems=['Larger'])]),coded(1,html=CODE+'new'),scored(9))
    assert quick.kinds[4:8]==['CHANGE','CHANGE','REPAIR','LOOK'] and video['number']==2 and card['state']=='video_review'
    assert 'Trim the silent tail' in quick.asked[-3][1]['problem'] and 'other words' not in video['body']


def test_what_maker_cannot_do_is_said_under_the_new_video(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('bigger box, and say it shorter')
    _,video=quick.go(dict(words='say it shorter',scenes=[dict(scene=1,problems=['Bigger'])]),coded(1,html=CODE+'new'),scored(9))
    assert video['number']==2 and 'Not changed, only Writer can change words: say it shorter' in video['body']
    quick.change('bigger again')
    _,video=quick.go(dict(scenes=[dict(scene=1,problems=['Bigger'])]),coded(1,html=CODE+'newer'),scored(9))
    assert video['number']==3 and 'Not changed' not in video['body']


def test_the_quiet_moment_at_the_end_can_be_short(quick):
    _,first=quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    quick.change('no silent tail')
    _,short=quick.go(dict(ending='quick'))
    quick.change('bigger box')
    _,later=quick.go(dict(scenes=[dict(scene=1,problems=['Bigger'])]),coded(1,html=CODE+'new'),scored(9))
    long,quickly,still=(json.loads((Path(v['file']).parent/'timeline.json').read_text('utf8'))['seconds'] for v in (first,short,later))
    assert .45<long-quickly<1.5 and still==quickly
