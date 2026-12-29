"""Instinct sends a finished script with its voice in one form, and only the facts are checked before Maker starts."""
import json
import pytest
from crew import runner,sounds
from crew.runner import Worker
from crew.sources import Unreadable
from crew.workers import writer
from test_door import codes
from test_sounds import recording
from test_talk import notes
from test_writers import OLD,Plus,Web

SAYS=['Every night a radio station buzzes, and nobody knows who is behind it.','It has buzzed since 1982, all day and all night, without one single day of rest.',
      'Listeners from many countries sit by their radios and write down every sound they hear.','Nobody has claimed the station, so the only thing you can do is listen to it tonight.']
SCRIPT=f'1. {SAYS[0]}\n[An old radio in a dark room]\n\n{SAYS[1]}\n{SAYS[2]}\n{SAYS[3]}\n'
QUOTES=[dict(text='It has buzzed since 1982',mark='confirmed',evidence=[dict(source=1,quote='It has buzzed since 1982.')]),
        dict(text='Nobody has claimed the station',mark='confirmed',evidence=[dict(source=1,quote='Nobody has claimed the station')])]


def sent(**change):
    return dict(title='The buzzer',caption='Listen tonight.',script=SCRIPT,sources=OLD.url,style='Dark and quiet, like a night watch')|change


def checked(*claims,**change):
    return dict(claims=list(claims or QUOTES),beats=[dict(beat=n,show=f'Picture {n}',find='old radio') for n in range(1,5)],numbers=[],language=dict(name='English',code='en'))|change


def write(store,plus,web=None):
    job=Worker(writer.Writer(plus.ask,web or Web((OLD,)),store).script,False)
    while runner.step(store,{(False,'script'):job}):pass


def test_a_finished_script_goes_straight_to_maker(store,inside):
    page=inside.post('/new',data=sent(),files=dict(file=('voice.wav',b'RIFF1234'))).text
    assert 'Idea 1' in page and store.card(1)['state']=='writing' and not store.next_sound()    # The recording waits for the checked script.
    plus=Plus(checked())
    write(store,plus)
    script=json.loads(store.latest(1,'script')['data'])
    assert plus.whats==['facts'] and not plus.viewed and not plus.fits    # One request, and nobody writes it again.
    assert [b['say'] for b in script['beats']]==SAYS and script['title']=='The buzzer' and script['caption']=='Listen tonight.'
    assert [b['show'] for b in script['beats']]==['An old radio in a dark room','Picture 2','Picture 3','Picture 4'] and [c['mark'] for c in script['claims']]==['One source']*2
    assert store.card(1)['state']=='making' and [(d['action'],d['who'],d['note']) for d in store.rows('SELECT * FROM decisions')]==[('approve','Instinct','')]*2
    assert store.plan_of(1)['wish']=='Dark and quiet, like a night watch'
    assert not any('need a voice recording' in note for note in notes(store)) and any('Every fact' in note for note in notes(store))
    def listener(module,request,seconds):
        assert [' '.join(o['lines']) for o in request['options']]==[' '.join(SAYS)]
        made=recording(store.media/'x',request['options'][0]['lines'])
        for part in ('.wav','.json'):made.with_suffix(part).replace(request['out']+part)
        return dict(card=1,seconds=20,problems=[],note='')
    assert store.mute(1) and sounds.step(store,None,listener) and not store.mute(1)
    assert store.claim([(False,'video')]).card['id']==1


@pytest.mark.parametrize('claim',[dict(QUOTES[1],mark='unknown',evidence=[]),dict(QUOTES[1],mark='disputed')])
def test_a_fact_without_a_source_waits_for_a_decision(store,inside,claim):
    inside.post('/new',data=sent())
    write(store,Plus(checked(QUOTES[0],claim)))
    assert store.card(1)['state']=='script_review'
    page=inside.get('/idea/1').text
    assert 'Maker has not started' in page and 'Approve script v1' in codes(page)
    inside.post('/tap',data=dict(card=1,code=codes(page)['Approve script v1']))
    assert store.card(1)['state']=='making' and any('need a voice recording' in note for note in notes(store))


def test_a_quote_that_is_not_on_the_page_gets_one_more_try_and_never_counts(store,inside):
    inside.post('/new',data=sent())
    wrong=dict(QUOTES[1],evidence=[dict(source=1,quote='The army runs the station')])
    plus=Plus(checked(QUOTES[0],wrong),checked(QUOTES[0],wrong))
    write(store,plus)
    assert plus.whats==['facts']*2 and 'Nobody has claimed' in json.loads(plus.asked[1])['problem'] and store.card(1)['state']=='script_review'
    assert [c['mark'] for c in json.loads(store.latest(1,'script')['data'])['claims']]==['One source','Unknown']


def test_a_source_that_cannot_be_read_is_named(store,inside):
    inside.post('/new',data=sent(sources='https://shut.example.com/a'))
    write(store,Plus(checked(*(dict(c,evidence=[],mark='unknown') for c in QUOTES))),Web())
    assert store.card(1)['state']=='script_review' and 'https://shut.example.com/a' in store.latest(1,'script')['body']


def test_a_script_without_any_fact_waits_and_a_made_up_one_does_not(store,inside):
    inside.post('/new',data=sent())
    write(store,Plus(checked(claims=[])))
    assert store.card(1)['state']=='script_review'
    inside.post('/new',data=sent(title='A made up night',sources='',invented='yes'))
    write(store,Plus(checked(claims=[])))
    assert store.card(2)['state']=='making' and 'Made up' in store.latest(2,'script')['body']


@pytest.mark.parametrize('change,words',[(dict(script=''),'script'),(dict(script='Too short.'),'seconds'),(dict(script='word '*110+'\n'+'word '*110+'\n'+'word '*110),'seconds'),
    (dict(script='\n'.join(['One two three four five six seven.']*10)),'scenes'),(dict(title=''),'title'),(dict(caption=''),'caption'),(dict(sources=''),'source'),(dict(sources='http://a.com/x'),'https'),
    (dict(sources='\n'.join(f'https://a.com/{n}' for n in range(6))),'5'),
    (dict(script=SCRIPT.replace('An old radio','radio '*60)),'picture'),(dict(style='Dark and quiet, like a night watch '*50),'style')])
def test_a_mistake_in_the_form_is_explained_and_nothing_is_lost(store,inside,change,words):
    page=inside.post('/new',data=sent(**change)).text
    assert not store.rows('SELECT 1 FROM cards') and words in page and 'Dark and quiet, like a night watch' in page
    assert 'Dark and quiet' not in inside.get('/').text    # Only once.


def test_what_a_scene_shows_reaches_maker_in_full(store,inside):
    """The message shows only the start of it, so that everything fits."""
    long='An old radio in a dark room, a hand slowly turns the dial, and the last light in the window behind it goes out'
    inside.post('/new',data=sent(script=SCRIPT.replace('An old radio in a dark room',long)))
    write(store,Plus(checked()))
    script=store.latest(1,'script')
    assert json.loads(script['data'])['beats'][0]['show']==long and '[An old radio in a dark room, a hand' in script['body'] and long not in script['body']


def test_a_page_that_cannot_be_read_is_named_with_the_reason(store,inside):
    class Shut(Web):
        def read(self,url):
            raise Unreadable('The site answered 403')
    inside.post('/new',data=sent())
    write(store,Plus(checked(claims=[dict(QUOTES[0],mark='unknown',evidence=[])])),Shut(()))
    body=store.latest(1,'script')['body']
    assert body.index(f'I could not read: {OLD.url} (The site answered 403)')<body.index('Maker has not started')


def test_the_same_form_twice_makes_one_video(store,inside):
    inside.post('/new',data=sent())
    assert 'already' in inside.post('/new',data=sent()).text and len(store.rows('SELECT 1 FROM cards'))==1


def test_a_full_week_does_not_hold_up_a_finished_script(store,inside):
    for n in range(8):
        inside.post('/new',data=sent(title=f'Video {n}'))
    assert {row['state'] for row in store.rows('SELECT state FROM cards')}=={'writing'} and len({row['slot'] for row in store.rows('SELECT slot FROM cards')})==8


def test_only_somebody_inside_can_send_a_script(store,web):
    web.post('/new',data=sent())
    assert not store.rows('SELECT 1 FROM cards')


def test_other_words_can_still_be_ordered_later(store,inside):
    """A change goes to Writer like every other change, with the plan it needs."""
    inside.post('/new',data=sent())
    write(store,Plus(checked(QUOTES[0],dict(QUOTES[1],mark='unknown',evidence=[]))))
    code=codes(inside.get('/idea/1').text)['Send change for script v1']
    inside.post('/tap',data=dict(card=1,code=code,note='A calmer ending'))
    beats=[dict(say=say,show='x',find='radio') for say in SAYS]
    plus=Plus(dict(beats=beats,title='The buzzer',caption='c',claims=QUOTES,openings=[]))
    write(store,plus)
    assert '25 seconds' in json.loads(plus.asked[0])['length']    # It stays as long as it was, whatever other videos have.
    assert store.card(1)['state']=='script_review' and store.latest(1,'script')['number']==2


def test_a_recording_for_a_dropped_card_is_put_away(store,inside):
    inside.post('/new',data=sent(),files=dict(file=('voice.wav',b'RIFF1234')))
    with store.tx() as db:
        store._drop(db,store._card(db,1))
    assert not store.next_sound() and store.row('SELECT state FROM sounds')['state']=='failed'
