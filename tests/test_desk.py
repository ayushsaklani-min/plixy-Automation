from datetime import datetime
from pathlib import Path
import pytest
from crew import chat,runner
from crew.desk import Desk
from crew.store import Result
from crew.telegram import Offline,Refused,Tap,Text
from crew.workers.practice import WORKERS
from test_batches import idea


class Phone:
    """Stands in for Telegram and remembers what the owner would see."""
    def __init__(self):
        self.seen=[]
        self.toasts=[]
        self.cleared=[]
        self.typed=0
        self.problem=None

    def send(self,text,buttons=(),prompt=False,video=None):
        if self.problem:
            raise self.problem
        if video:
            open(video,'rb').close()
        self.seen.append(dict(text=text,buttons=dict(buttons),prompt=prompt,video=video))
        return len(self.seen)

    def answer(self,tap,text):
        self.toasts.append(text)

    def clear(self,message):
        self.cleared.append(message)

    def typing(self):
        self.typed+=1

    def goodbye(self,text):
        self.toasts.append(text)


class Owner:
    def __init__(self,store):
        self.store=store
        self.phone=Phone()
        self.unpaired=[]
        self.desk=Desk(store,self.phone,lambda:self.unpaired.append(True))

    def say(self,text,reply_to=None):
        going=self.desk.handle(Text(text,reply_to,len(self.phone.seen)+1))
        self.settle()
        return going

    def tap(self,label):
        number,code=next((n,code) for n,m in reversed(list(enumerate(self.phone.seen,1)))
                         for name,code in m['buttons'].items() if label in name)
        self.desk.handle(Tap('q',code,number))
        self.settle()

    def settle(self):
        while runner.step(self.store,WORKERS):pass
        self.desk.flush()

    @property
    def last(self):
        return self.phone.seen[-1]


@pytest.fixture
def owner(store):
    return Owner(store)


def test_a_practice_card_from_start_to_finish(owner):
    owner.say('/test')
    assert 'TEST IDEA' in owner.last['text'] and len(owner.last['buttons'])==3
    owner.tap('Approve')
    assert 'TEST SCRIPT' in owner.last['text']
    owner.tap('Change')
    assert owner.last['prompt'] and 'script v1' in owner.last['text']
    owner.say('Make it scarier',reply_to=len(owner.phone.seen))
    assert any('Make it scarier' in m['text'] and 'Script v2' in m['text'] for m in owner.phone.seen[-2:])
    owner.tap('Approve')
    assert 'TEST VIDEO' in owner.last['text'] and owner.last['video'].endswith('phone.mp4')
    owner.tap('Approve')
    owner.tap('Approve')
    assert 'nothing will be posted' in owner.last['text']
    owner.tap('Yes, approve')
    assert 'Practice complete, nothing was posted' in owner.last['text']
    assert owner.store.card(1)['state']=='done' and len(owner.phone.cleared)==6


def test_offline_messages_wait_and_arrive_in_order(owner):
    owner.phone.problem=Offline()
    owner.desk.handle(Text('/test',None))
    runner.step(owner.store,WORKERS)
    with pytest.raises(Offline):
        owner.desk.flush()
    owner.phone.problem=None
    owner.desk.flush()
    assert ['started' in m['text'] for m in owner.phone.seen]==[True,False]


def test_one_refused_message_does_not_block_the_rest(owner):
    owner.phone.problem=Refused('Bad Request')
    owner.say('/help')
    owner.phone.problem=None
    owner.say('/help')
    assert len(owner.phone.seen)==1


def test_ordinary_text_is_never_treated_as_a_decision(owner):
    owner.say('/test')
    for number,text in enumerate(('approve','yes','reject it'),50):
        owner.desk.handle(Text(text,None,number))
    owner.desk.handle(Text('looks good',2,60))
    assert [t['text'] for t in owner.store.rows('SELECT * FROM talk')]==['approve','yes','reject it','looks good']
    assert owner.store.card(1)['state']=='idea_review' and not owner.store.rows('SELECT * FROM decisions')


def test_a_photo_shows_what_is_waiting(owner):
    owner.say('/test')
    owner.say('')
    assert 'Waiting for you' in owner.last['text'] and not owner.store.rows('SELECT * FROM talk')


def test_plain_text_goes_to_chat(owner):
    owner.desk.handle(Text('C1 is good',7,9))
    row=owner.store.row('SELECT * FROM talk')
    assert (row['text'],row['reply_to'],row['message'],row['state'])==('C1 is good',7,9,'waiting') and not owner.store.rows('SELECT * FROM turns')


@pytest.mark.parametrize('text,seen',[('TODAY','Nothing is waiting'),('status?','Nothing is waiting'),('help','Just write to me'),
    ('Pause!','Paused'),('resume.','Working again')])
def test_single_words_are_free(owner,text,seen):
    owner.say(text)
    assert seen in owner.last['text'] and not owner.store.rows('SELECT * FROM talk')


def test_a_message_that_is_too_long_is_explained(owner):
    owner.say('x'*2001)
    assert owner.last['text']=='Team: That message is too long for me. Please keep it under 2,000 characters.'
    assert not owner.store.rows('SELECT * FROM talk')


def test_the_owner_sees_typing_while_chat_works(owner):
    owner.say('/help')
    assert owner.phone.typed==0
    owner.say('hello')
    assert owner.phone.typed==1


def test_from_idea_to_approved_script_without_buttons(owner,monkeypatch):
    monkeypatch.setattr(owner.store,'press',lambda code:pytest.fail('A button was used'))
    def wish(do,said='',ask=''):
        return dict(wishes=[dict(do=do,card=1,said=said,ask=ask)])
    def talk(text,*answers):
        answers=list(answers)
        owner.say(text)
        assert chat.step(owner.store,lambda *asked:answers.pop(0),owner.desk.today)
        owner.settle()
    owner.say('/test')
    talk('make it darker',wish('change','make it darker'))
    talk('why this one?',wish('question'),dict(who='Scout',text='It is a practice card.'))
    assert owner.last['text']=='Scout: It is a practice card.'
    talk('good, go ahead',wish('approve','go ahead'))
    assert 'TEST SCRIPT' in owner.last['text']
    talk('good, go ahead',wish('approve','go ahead'))
    done=owner.store.rows('SELECT kind,number,action FROM decisions JOIN versions ON versions.id=version ORDER BY decisions.id')
    assert [tuple(d.values()) for d in done]==[('idea',1,'change'),('idea',2,'approve'),('script',1,'approve')]


def test_today_when_empty_busy_and_paused(owner):
    owner.say('/today')
    assert 'Nothing is waiting' in owner.last['text']
    owner.say('/pause')
    owner.say('/test')
    owner.say('/today')
    assert 'Paused' in owner.last['text'] and 'waiting to start' in owner.last['text'] and 'Scout is on' not in owner.last['text']
    owner.say('/resume')
    owner.say('/today')
    assert 'Waiting for you\nIdea 1 · Practice card · idea' in owner.last['text'] and 'Paused' not in owner.last['text']


def test_today_stays_short_with_many_cards(owner):
    for _ in range(14):
        owner.store.new_card('A card with a fairly long title',practice=True)
    owner.settle()
    owner.say('/today')
    assert 'and 4 more' in owner.last['text'] and len(owner.last['text'])<1500


def test_card_shows_history_and_buttons_again(owner):
    owner.say('/test')
    owner.tap('Approve')
    owner.say('/card C1')
    assert 'Idea v1 approved' in owner.phone.seen[-2]['text'] and len(owner.last['buttons'])==3
    for bad in ('/card','/card x','/card 1 2'):
        owner.say(bad)
        assert 'like /card 12' in owner.last['text']
    owner.say('/card 77')
    assert 'no Idea 77' in owner.last['text']


def test_stuck_card_can_be_tried_again(owner):
    number=owner.store.new_card('Broken',practice=True)
    owner.store.fail(owner.store.claim().id,'Disk full',retry=False)
    owner.desk.flush()
    assert 'Disk full' in owner.last['text']
    owner.tap('Try again')
    assert owner.store.card(number)['state']=='idea_review'


def test_waiting_cards_are_sent_again_after_a_day_away(owner,clock):
    owner.store.seen()
    owner.say('/test')
    count=len(owner.phone.seen)
    clock.now+=3600
    owner.store.seen()
    owner.desk.flush()
    assert len(owner.phone.seen)==count
    clock.now+=90000
    owner.store.seen()
    owner.desk.flush()
    assert len(owner.phone.seen)==count+1 and len(owner.last['buttons'])==3


def test_deadline_is_shown(owner):
    owner.store.new_card('Fast',lane='fast',practice=True)
    owner.settle()
    assert 'Expires in about 48 h' in owner.last['text']


def test_unpair(owner):
    assert owner.say('/unpair') is False
    assert owner.unpaired and 'Disconnected' in owner.phone.toasts[-1]


def test_a_reply_changes_only_the_card_it_answers(owner):
    owner.say('/test')
    owner.tap('Change')
    first=len(owner.phone.seen)
    owner.say('/test')
    owner.tap('Change')
    owner.say('For the first card',reply_to=first)
    assert owner.store.latest(1,'idea')['number']==2 and owner.store.latest(2,'idea')['number']==1
    assert not owner.store.rows('SELECT * FROM talk')


def test_longest_request_still_fits_in_one_message(owner):
    owner.say('/test')
    for _ in range(2):
        owner.tap('Approve')
    owner.tap('Change')
    owner.say('🚀'*1000,reply_to=len(owner.phone.seen))
    assert 'Video v2' in owner.last['text']
    assert len(owner.last['text'].encode('utf-16-le'))//2<=1024


def test_a_photo_is_not_a_change_request(owner):
    owner.say('/test')
    owner.tap('Change')
    owner.say('',reply_to=len(owner.phone.seen))
    assert '1,000 characters of text' in owner.last['text'] and owner.store.latest(1,'idea')['number']==1


@pytest.mark.parametrize('damage',[lambda p:p.unlink(),lambda p:p.write_bytes(b'different')])
def test_a_video_damaged_before_sending_is_made_again(owner,damage):
    owner.say('/test')
    owner.tap('Approve')
    owner.desk.handle(Tap('q',owner.last['buttons']['✅ Approve'],1))
    runner.step(owner.store,WORKERS)
    damage(Path(owner.store.latest(1,'video')['preview']))
    owner.desk.flush()
    assert owner.store.card(1)['state']=='making'
    assert 'new one is being made' in owner.last['text'] and not owner.last['buttons']
    owner.settle()
    assert 'Video v2' in owner.last['text'] and len(owner.last['buttons'])==4


def test_owner_is_told_when_a_review_cannot_be_sent(owner,monkeypatch):
    send=owner.phone.send
    def picky(text,buttons=(),**rest):
        if buttons:
            raise Refused('Bad Request: wrong file')
        return send(text,buttons,**rest)
    monkeypatch.setattr(owner.phone,'send',picky)
    owner.say('/test')
    assert 'Idea 1' in owner.last['text'] and 'wrong file' in owner.last['text'] and '/card 1' in owner.last['text']
    monkeypatch.undo()
    owner.say('/card 1')
    assert len(owner.last['buttons'])==3


# Real ideas

def news(owner,lane='slow',title='The signal'):
    """Put one real idea in front of the owner, the way Scout's batch does."""
    owner.store.want_ideas()
    owner.store.finish_batch(owner.store.claim_batch(),[idea(title,lane)])
    owner.desk.flush()


def test_asking_for_ideas(owner):
    owner.say('/ideas')
    assert 'Scout is looking' in owner.last['text'] and 'uses 1 Plus request' in owner.last['text']
    owner.say('/ideas')
    assert 'already' in owner.last['text']


@pytest.mark.parametrize('text',['/idea','/idea   ','/idea '+'x'*1001])
def test_an_empty_or_huge_idea_is_explained(owner,text):
    owner.say(text)
    assert 'Write your idea after' in owner.last['text'] and not owner.store.rows('SELECT * FROM cards')


def test_the_owners_own_idea_becomes_a_card(owner):
    owner.say('/idea Why do numbers stations still exist? '+'It is odd. '*20)
    card=owner.store.card(1)
    assert card['practice']==0 and card['title'].startswith('Why do numbers stations') and len(card['title'])<=80
    assert owner.store.row('SELECT note FROM jobs')['note'].endswith('It is odd.')
    assert 'Idea 1' in owner.last['text']


def test_today_shows_slots_waiting_scripts_and_plus_use(owner,clock):
    clock.now=datetime(2026,12,21,12).timestamp()
    owner.store.spend('ideas',None)
    news(owner)
    owner.tap('Approve')
    owner.say('/today')
    assert 'Idea 1 · The signal · Writer is on the script · Tue 22 Dec' in owner.last['text'] and 'Plus requests this week: 1' in owner.last['text']
    owner.store.finish(owner.store.claim(),Result('script','A script'))
    owner.desk.flush()
    owner.tap('Approve')
    assert 'Maker is next' in owner.phone.toasts[-1]
    owner.say('/today')
    assert 'the video is waiting for Maker to start' in owner.last['text']


def test_choosing_which_card_an_urgent_idea_replaces(owner,clock):
    clock.now=datetime(2026,12,24,12).timestamp()
    news(owner,title='Planned')
    owner.tap('Approve')
    news(owner,'fast','Urgent')
    assert 'Expires in about 48 h' in owner.last['text']
    owner.tap('Approve')
    assert 'Idea 1 · Planned · Sat 26 Dec' in owner.last['text'] and list(owner.last['buttons'])==['Move Idea 1']
    owner.tap('Move Idea 1')
    assert owner.last['text']=='Idea 2 takes Sat 26 Dec. Idea 1 moves to Tue 29 Dec.'


def test_a_stuck_real_card_says_what_trying_again_costs(owner):
    owner.store.new_card('Real')
    owner.store.fail(owner.store.claim().id,'No answer',retry=False)
    owner.desk.flush()
    assert 'can use 1 or more Plus requests' in owner.last['text']


def test_old_buttons_disappear_everywhere_after_the_final_yes(owner):
    owner.say('/test')
    for _ in range(4):
        owner.tap('Approve')
    review=len(owner.phone.seen)-1
    owner.tap('Yes, approve')
    assert owner.store.card(1)['state']=='done'
    assert {review,review+1}<=set(owner.phone.cleared) and len(owner.phone.cleared)==len(set(owner.phone.cleared))


@pytest.mark.parametrize('command',['/ideas','/idea a haunted radio'])
def test_waiting_work_says_what_it_is_waiting_for(owner,command):
    owner.store.full(owner.store.clock()+3600)
    owner.say(command)
    assert any('starts by itself on' in m['text'] for m in owner.phone.seen)
    owner.say('/pause')
    owner.say('/idea another')
    assert any('/resume' in m['text'] and 'Idea' in m['text'] for m in owner.phone.seen[-2:])


def test_today_shows_a_batch_on_its_way(owner):
    owner.say('/ideas')
    owner.say('/today')
    assert 'Scout is looking for new ideas' in owner.last['text'] and 'Nothing is waiting' not in owner.last['text']


def test_today_lists_reviews_before_stuck_cards(owner):
    for n in range(11):
        owner.store.new_card(f'Stuck {n}')
        owner.store.fail(owner.store.claim().id,'x',retry=False)
    owner.store.new_card('Look at me')
    owner.store.finish(owner.store.claim(),idea('Look at me'))
    owner.say('/today')
    assert owner.last['text'].startswith('Waiting for you\nIdea 12 · Look at me · idea')


def test_closing_a_stuck_card_from_the_phone(owner):
    owner.store.new_card('Real')
    owner.store.fail(owner.store.claim().id,'No answer',retry=False)
    owner.desk.flush()
    owner.tap('Drop it')
    assert owner.last['text']=='Idea 1 · Real\nDrop this idea? You can bring it back later by asking for it.'
    owner.tap('Yes, drop it')
    assert owner.store.card(1)['state']=='rejected' and owner.phone.toasts[-1]=='Idea 1 closed.'


@pytest.mark.parametrize('command',['/card 1','/card C1','/card idea 1','/card Idea 1','/idea 1','/idea C1','/Idea #1'])
def test_a_card_is_found_by_either_name(owner,command):
    owner.store.new_card('The signal')
    owner.say(command)
    assert any('Idea 1 · The signal' in s['text'] for s in owner.phone.seen) and len(owner.store.rows('SELECT * FROM cards'))==1


def test_change_words_goes_to_writer_and_back(owner):
    owner.say('/test')
    owner.tap('Approve')
    owner.tap('Approve')
    owner.tap('Change words')
    assert owner.last['prompt'] and 'Writer makes a new script' in owner.last['text'] and 'Plus' not in owner.last['text']
    owner.say('Say it is a test',reply_to=len(owner.phone.seen))
    assert 'Script v2' in owner.last['text'] and 'Say it is a test' in owner.last['text']
    owner.tap('Approve')
    assert 'Video v2' in owner.last['text']
    owner.say('/card 1')
    assert any('Video v1 sent to Writer: Say it is a test' in m['text'] for m in owner.phone.seen)


def test_a_paused_card_is_not_shown_as_being_worked_on(owner):
    owner.say('/pause')
    owner.say('/test')
    owner.say('/card 1')
    assert any('Now: ' in m['text'] and 'paused' in m['text'] and 'Scout is on' not in m['text'] for m in owner.phone.seen[-2:])
