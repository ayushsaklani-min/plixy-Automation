from datetime import datetime
import pytest
from test_batches import idea
from test_store import work
from test_decisions import ask,tap
from test_talk import deliver,notes,tell
from crew import rules
from crew.store import Result,Wish


@pytest.fixture
def monday(clock):
    clock.now=datetime(2026,12,21,12).timestamp()
    return clock


def approve(store,title,lane='slow'):
    """Make one idea and approve it. Returns its card and what the owner was told."""
    number=store.new_card(title)
    store.finish(store.claim({(False,'idea')}),idea(title,lane))
    code=store.row("SELECT code FROM buttons WHERE card=? AND action='approve'",number)['code']
    return number,store.press(code)[0]


def slots(store):
    return [c['slot'] and c['slot'][5:] for c in store.rows('SELECT slot FROM cards ORDER BY id')]


def test_three_ideas_start_and_the_fourth_waits_for_sunday(store,monday):
    words=[approve(store,t)[1] for t in 'ABCD']
    assert words[0]=='Approved for Tue 22 Dec. Writer is next.' and 'Waiting for a slot' in words[3]
    assert slots(store)==['12-22','12-24','12-26',None]
    assert [c['state'] for c in store.rows('SELECT state FROM cards')]==['writing']*3+['backlog']
    monday.now+=6*86400
    store.plan()
    assert slots(store)[3]=='12-29' and store.card(4)['state']=='writing'


def test_a_rejected_card_gives_its_slot_to_the_oldest_waiting_idea(store,monday):
    for title in 'ABCDE':
        approve(store,title)
    work(store,'A script')
    tap(store,'reject')
    tap(store,'sure_reject')
    store.plan()
    assert store.card(4)['slot']=='2026-12-22' and store.card(5)['state']=='backlog'


def test_an_urgent_idea_can_take_a_planned_slot(store,monday):
    for title in 'ABC':
        approve(store,title)
    fast,words=approve(store,'Urgent','fast')
    assert 'which card to move' in words
    question=[m for m in store.rows('SELECT * FROM outbox') if m['kind']=='swap']
    assert len(question)==1
    buttons=store.rows("SELECT * FROM buttons WHERE action LIKE 'swap:%'")
    assert [b['action'] for b in buttons]==['swap:1','swap:2','swap:3']
    words,clear=store.press(buttons[1]['code'])
    assert 'Idea 4 takes Thu 24 Dec. Idea 2 moves to Tue 29 Dec.'==words and clear
    assert store.card(fast)['state']=='writing' and store.card(2)['state']=='writing'
    assert 'out of date' in store.press(buttons[0]['code'])[0]
    assert slots(store)==['12-22','12-29','12-26','12-24']


def test_a_slot_that_has_passed_cannot_be_taken(store,monday):
    for title in 'ABC':
        approve(store,title)
    fast,_=approve(store,'Urgent','fast')
    monday.now+=86400
    code=store.row("SELECT code FROM buttons WHERE action='swap:1'")['code']
    assert 'can no longer move' in store.press(code)[0]
    assert store.card(fast)['state']=='backlog' and store.card(1)['slot']=='2026-12-22'


def test_the_swap_question_is_sent_again_when_asked(store,monday):
    for title in 'ABC':
        approve(store,title)
    fast,_=approve(store,'Urgent','fast')
    while row:=store.next_message():
        store.sent(row['id'],row['id'])
    assert store.show(fast)
    row=store.next_message()
    assert row['kind']=='swap' and [c['id'] for c in row['planned']]==[1,2,3] and len(row['buttons'])==3


def test_an_approved_fast_idea_has_no_deadline_until_posting_exists(store,monday):
    number,_=approve(store,'Urgent','fast')
    assert store.card(number)['deadline'] is None


def test_late_taps_replies_and_results_do_not_count(store,monday):
    store.new_card('A')
    store.finish(store.claim(),idea('A','fast'))
    ask(store)
    monday.now+=48*3600
    assert 'expired' in tap(store,'approve')[0]
    assert store.card(1)['state']=='expired' and not store.rows('SELECT * FROM decisions')
    store.new_card('B')
    store.finish(store.claim(),idea('B','fast'))
    ask(store,901)
    monday.now+=48*3600
    assert store.reply(901,'Different idea')=="Team: Idea 2 had run out of time, so I brought it back.\nScout: On it. I'll send you Idea 2 v2 to check."
    job=store.claim()
    assert job.note=='Different idea' and store.card(2)['deadline'] is None and store.finish(job,idea('B2'))
    store.new_card('C',lane='fast')
    job=store.claim()
    assert job.card['id']==3
    monday.now+=48*3600
    assert store.finish(job,idea('C','fast')) is False and store.card(3)['state']=='expired'


def test_buttons_leave_every_message_about_a_decided_version(store,monday):
    approve_card=store.new_card('A')
    store.finish(store.claim(),idea('A'))
    store.show(approve_card)
    for number in (1,2):
        store.sent(store.next_message()['id'],100+number)
    assert store.spent_messages()==[]
    tap(store,'approve')
    assert store.spent_messages()==[101,102]
    store.closed(101)
    store.closed(102)
    assert store.spent_messages()==[]


def test_buttons_leave_an_expired_card(store,monday):
    store.new_card('A')
    store.finish(store.claim(),idea('A','fast'))
    store.sent(store.next_message()['id'],101)
    monday.now+=48*3600
    store.expire()
    assert store.spent_messages()==[101]


def test_a_stale_choice_is_replaced_by_the_cards_that_can_still_move(store,monday):
    for title in 'ABC':
        approve(store,title)
    approve(store,'Urgent','fast')
    second,_=approve(store,'Urgent too','fast')
    code=lambda action:store.row('SELECT code FROM buttons WHERE card=? AND action=? ORDER BY rowid DESC LIMIT 1',second,action)['code']
    store.press(store.row("SELECT code FROM buttons WHERE card=4 AND action='swap:1'")['code'])
    assert 'can no longer move' in store.press(code('swap:1'))[0]
    live=[b['action'] for b in store.rows("SELECT action FROM buttons WHERE card=? AND used IS NULL AND action LIKE 'swap:%'",second)]
    assert sorted(live)==['swap:2','swap:3','swap:4']
    assert 'Idea 5 takes' in store.press(code('swap:2'))[0]


def test_a_fast_idea_does_not_expire_while_scout_rewrites_it(store,monday):
    store.new_card('A')
    store.finish(store.claim(),idea('A','fast'))
    ask(store)
    monday.now+=47*3600
    store.reply(900,'Different angle')
    job=store.claim()
    monday.now+=2*3600
    assert store.finish(job,idea('B','fast'))
    assert store.card(1)['deadline']==monday.now+48*3600


def test_a_stuck_card_can_be_closed_and_gives_its_slot_back(store,monday):
    approve(store,'A')
    store.fail(store.claim().id,'No answer',retry=False)
    while row:=store.next_message():
        store.sent(row['id'],row['id'])
        last=row
    assert [a for a,_ in last['buttons']]==['retry','close']
    assert 'confirm' in store.press(dict(last['buttons'])['close'])[0]
    row=store.next_message()
    assert row['kind']=='confirm' and [a for a,_ in row['buttons']]==['sure_close']
    store.sent(row['id'],row['id'])
    assert 'closed' in store.press(row['buttons'][0][1])[0] and store.card(1)['state']=='rejected'
    assert {last['id'],row['id']}<=set(store.spent_messages())
    assert 'out of date' in store.press(dict(last['buttons'])['retry'])[0]
    approve(store,'B')
    assert store.card(2)['slot']=='2026-12-22'


def test_an_old_close_question_does_nothing_after_trying_again(store,monday):
    store.new_card('A')
    store.fail(store.claim().id,'x',retry=False)
    buttons=dict(store.next_message()['buttons'])
    store.press(buttons['close'])
    sure=store.row("SELECT code FROM buttons WHERE action='sure_close'")['code']
    store.press(buttons['retry'])
    assert 'out of date' in store.press(sure)[0] and store.card(1)['state']=='thinking'


def test_a_waiting_idea_starts_at_once_when_the_owner_says_so(store,monday):
    for title in 'ABCDE':
        approve(store,title)
    tell(store,'start idea 5 now',Wish('start',5,'start idea 5 now'))
    assert notes(store)[-1]==('Team: On it. Writer starts the script of Idea 5 now. This week is full, so its day is Tue 29 Dec. No other idea had to move. '
        'Maker makes the video as soon as you approve the script.')
    assert slots(store)==['12-22','12-24','12-26',None,'12-29'] and store.card(5)['state']=='writing'
    assert store.row("SELECT count(*) AS n FROM jobs WHERE card=5 AND kind='script' AND state='queued'")['n']==1
    monday.now+=6*86400
    store.plan()
    assert slots(store)[3]=='12-31'


def test_starting_early_works_when_no_day_is_left_this_week(store,monday):
    monday.now+=5*86400    # Saturday.
    approve(store,'A')
    assert store.card(1)['state']=='backlog'
    tell(store,'start it',Wish('start',1,'start it'))
    assert store.card(1)['slot']=='2026-12-29' and store.card(1)['state']=='writing'


def test_a_waiting_idea_says_why_it_waits_and_what_to_write(store,monday):
    words=[approve(store,t)[1] for t in 'ABCDE'][4]
    assert words=='Approved. Waiting for a slot: this week is full, so Writer starts on Sun 27 Dec. Write "start Idea 5 now" to begin at once.'
    tell(store,'go ahead with idea 5',Wish('approve',5,'go ahead with idea 5'))
    assert notes(store)[-1]=='Team: Idea 5 is waiting for a slot: this week is full, so Writer starts on Sun 27 Dec. Write "start Idea 5 now" to begin at once.'
    assert store.card(5)['state']=='backlog'


def test_the_day_named_counts_the_ideas_that_wait_longer(store,monday):
    for title in 'ABCDEFG':
        words=approve(store,title)[1]
    assert 'starts on Sun 3 Jan' in words


def test_start_also_approves_an_idea_the_owner_has_seen(store,monday):
    for title in 'ABC':
        approve(store,title)
    store.new_card('Urgent')
    store.finish(store.claim({(False,'idea')}),idea('Urgent','fast'))
    tell(store,'start idea 4 now',Wish('start',4,'start idea 4 now'))
    assert store.card(4)['state']=='writing' and store.card(4)['slot']=='2026-12-29'
    assert not store.rows("SELECT * FROM outbox WHERE kind='swap'")


def test_start_never_approves_a_video_and_says_what_is_happening(store,monday,tmp_path):
    approve(store,'A')
    tell(store,'start idea 1',Wish('start',1,'start idea 1'))
    assert notes(store)[-1]=='Team: Idea 1: Writer is on the script. Maker makes the video as soon as you approve the script.'
    store.finish(store.claim(),Result('script','A script'))
    deliver(store)
    tell(store,'go ahead',Wish('approve',1,'go ahead'))
    film=tmp_path/'clip.mp4'
    film.write_bytes(b'film')
    store.finish(store.claim(),Result('video','v',file=film,preview=film))
    deliver(store)
    tell(store,'start idea 1',Wish('start',1,'start idea 1'))
    assert notes(store)[-1]=='Team: The video of Idea 1 is finished and waits for your OK. Here it is again.' and store.card(1)['state']=='video_review'


def test_start_while_paused_keeps_the_pause(store,monday):
    for title in 'ABCD':
        approve(store,title)
    store.pause(True)
    tell(store,'start idea 4',Wish('start',4,'start idea 4'))
    assert store.paused() and 'paused' in notes(store)[-1] and store.card(4)['state']=='writing'


def test_approve_and_start_together_is_no_contradiction(store,monday):
    for title in 'ABC':
        approve(store,title)
    store.new_card('D')
    store.finish(store.claim({(False,'idea')}),idea('D'))
    tell(store,'approve 4 and start it',Wish('approve',4,'approve 4',also='tell why'),Wish('start',4,'start it'))
    assert store.card(4)['state']=='writing' and 'Writer gets your wish too.' in notes(store)[-1]


def test_atlas_can_see_which_idea_has_which_day(store,monday):
    for title in 'ABCD':
        approve(store,title)
    with store.tx() as db:
        db.execute("UPDATE cards SET state='planning' WHERE id=3")
    plan=store.case((4,))['team']['plan']
    assert plan['days_left_this_week']==[dict(day='Tue 22 Dec',card=1,title='A',now='Writer is on the script'),
        dict(day='Thu 24 Dec',card=2,title='B',now='the script is waiting to start, because Writer is still on Idea 1'),dict(day='Sat 26 Dec',card=3,title='C',now=rules.MADE)]
    assert plan['next_free_day']=='Tue 29 Dec'
