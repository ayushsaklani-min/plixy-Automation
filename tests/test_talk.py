import json
import sqlite3
import pytest
from crew import __main__ as app
from crew import store as storage
from crew.store import DAY,Acted,Result,Wish
from test_batches import PAGE
from test_store import work


def version_two(path):
    """A database exactly as stage 2 left it."""
    db=sqlite3.connect(path)
    db.executescript(storage.SCHEMA)
    db.executescript(storage.UPGRADE)
    db.execute("INSERT INTO cards(title,series,lane,practice,state) VALUES('Old card','','slow',1,'done')")
    db.commit()
    db.close()


def notes(store):
    return [row['text'] for row in store.rows("SELECT text FROM outbox WHERE kind='note' ORDER BY id")]


def deliver(store):
    """Send everything waiting, the way Telegram numbers it. Returns the next free number."""
    number=store.row('SELECT max(coalesce((SELECT max(message) FROM outbox),0),coalesce((SELECT max(message) FROM talk),0)) AS n')['n']
    while row:=store.next_message():
        number+=1
        store.sent(row['id'],number)
    return number+1


def hear(store,text,reply_to=None):
    """The owner sees everything sent so far, then writes."""
    assert store.hear(text,deliver(store),reply_to)
    return store.next_talk()


def set_talk(store,number,**values):
    with store.tx() as db:
        for name,value in values.items():
            db.execute(f'UPDATE talk SET {name}=? WHERE id=?',(value,number))


def test_a_stage_two_database_keeps_its_cards(tmp_path):
    version_two(tmp_path/'crew.sqlite')
    store=app.open_store(tmp_path)
    assert store.card(1)['title']=='Old card' and store.row('PRAGMA user_version')['user_version']==storage.VERSION


def test_an_upgrade_to_version_three_cut_off_changes_nothing(tmp_path,monkeypatch):
    version_two(tmp_path/'crew.sqlite')
    with monkeypatch.context() as patch:
        patch.setattr(storage,'CHAT_UPGRADE',storage.CHAT_UPGRADE.replace('PRAGMA user_version=3;','cut off;'))
        with pytest.raises(sqlite3.Error):
            app.open_store(tmp_path)
    db=sqlite3.connect(tmp_path/'crew.sqlite')
    assert db.execute('PRAGMA user_version').fetchone()==(2,)
    db.close()
    assert app.open_store(tmp_path).card(1)['title']=='Old card'


def test_the_same_message_is_only_heard_once(store):
    assert store.hear('hi',5) is True and store.hear('hi',5) is False
    assert len(store.rows('SELECT * FROM talk'))==1


def test_messages_are_taken_in_order_one_at_a_time(store):
    store.hear('first',1)
    store.hear('second',2)
    talk=store.next_talk()
    assert talk.text=='first' and store.next_talk() is None and store.talking()
    store.talk_failed(talk.id,'x')
    second=store.next_talk()
    assert second.text=='second'
    store.talk_failed(second.id,'x')
    assert store.next_talk() is None and not store.talking()


def test_a_pause_does_not_stop_chat(store):
    store.pause(True)
    store.hear('start again please',1)
    assert store.next_talk().text=='start again please'


@pytest.mark.parametrize('state,said',[('done',('the second one',)),('failed',('the second one',)),('asked',('make it darker','the second one'))])
def test_words_from_an_older_message_do_not_count(store,state,said):
    first=hear(store,'make it darker')
    set_talk(store,first.id,state=state)
    assert hear(store,'the second one').said==said


def test_the_view_never_holds_web_text(store):
    store.new_card('The signal')
    page=storage.Source(**{**vars(PAGE),'text':'SECRET PAGE'})
    job=store.claim()
    store.finish(job,Result('idea','SECRET BODY',sources=(page,)))
    first=hear(store,'why this one?')
    set_talk(store,first.id,state='done',reply='Answered a question.',answer='SECRET ANSWER')
    seen=json.dumps(store.view(hear(store,'ok')))
    assert 'SECRET' not in seen and 'Answered a question.' in seen and 'The signal' in seen


def test_the_view_describes_cards_and_recent_talk(store,clock):
    number=store.new_card('The signal')
    work(store)
    old=hear(store,'long ago')
    set_talk(store,old.id,state='done')
    clock.now+=2*DAY
    view=store.view(hear(store,'hello'))
    assert view==dict(cards=[dict(card=number,title='The signal',state='idea_review',now="the idea is waiting for the owner's OK, so nobody is working on it yet",kind='idea',version=1,slot=None)],recent=[],replying_to=None)


def test_the_view_knows_which_message_was_answered(store):
    number=store.new_card('The signal')
    work(store)
    deliver(store)
    shown=store.row("SELECT message FROM outbox WHERE kind='review'")['message']
    assert store.view(hear(store,'good',shown))['replying_to']==dict(card=number,kind='idea',version=1,message='review')
    assert store.view(storage.Talk(9,'good',99,98765,('good',),(99,)))['replying_to'] is None


def test_chat_and_work_are_counted_apart(store,clock):
    for _ in range(100):    # Talking has no daily limit.
        store.spend('chat',None)
        store.spend('answer',None)
    assert store.spent()==0
    for _ in range(100):    # Work may use the whole allowance too.
        store.spend('script',None)
    assert store.spent()==100


def test_a_stop_before_understanding_asks_to_send_it_again(store):
    store.hear('first',1)
    store.hear('second',2)
    talk=store.next_talk()
    store.recover_talk()
    assert store.row('SELECT state FROM talk WHERE id=?',talk.id)['state']=='failed'
    assert 'nothing was done' in notes(store)[-1] and 'send it again' in notes(store)[-1]
    assert store.next_talk().text=='second'


def test_a_finished_message_cannot_fail_later(store):
    talk=hear(store,'hi')
    set_talk(store,talk.id,state='done')
    store.talk_failed(talk.id,'late')
    assert store.row('SELECT state FROM talk')['state']=='done' and notes(store)==[]


# Doing what the owner asked


def tell(store,text,*wishes,reply_to=None):
    """The owner writes and ChatGPT understood these wishes."""
    talk=hear(store,text,reply_to)
    return store.act(talk.id,wishes)


def approve(card):
    return Wish('approve',card,'go ahead')


@pytest.fixture
def number(store):
    """A practice idea waiting for review. Approving it goes straight to the script."""
    number=store.new_card('The signal',practice=True)
    work(store,'An idea')
    return number


def decisions(store):
    return [(d['card'],d['kind'],d['number'],d['action'],d['note']) for d in store.rows(
        'SELECT card,kind,number,action,note FROM decisions JOIN versions ON versions.id=version ORDER BY decisions.id')]


def test_approving_by_words_is_the_same_as_the_button(store,number):
    assert tell(store,'C1 is good, go ahead',approve(number))==Acted(False,(),False)
    assert store.card(number)['state']=='writing' and decisions(store)==[(1,'idea',1,'approve','')]
    assert store.row('SELECT fingerprint FROM decisions')['fingerprint']==store.latest(number,'idea')['fingerprint']
    assert not store.rows('SELECT * FROM buttons WHERE used IS NULL')
    assert notes(store)==['Team: Idea 1 v1: Approved. Writer is next.']
    assert store.row('SELECT state,reply FROM talk')==dict(state='done',reply=notes(store)[0])


def test_a_version_that_arrived_after_the_message_is_not_approved(store,number):
    deliver(store)
    tell(store,'darker',Wish('change',number,'darker'))
    store.hear('C1 is good',50)
    work(store,'A darker idea')
    while row:=store.next_message():
        store.sent(row['id'],51)
    talk=store.next_talk()
    store.act(talk.id,[approve(number)])
    assert [d[3] for d in decisions(store)]==['change'] and store.card(number)['state']=='idea_review'
    assert 'Team: Idea 1 v2 is newer, and you had not seen it yet. Please check it first.' in notes(store)
    assert store.row("SELECT * FROM outbox WHERE state='waiting' AND kind='review'")


def test_a_version_that_was_never_sent_is_not_approved(store,number):
    store.hear('C1 is good',50)
    store.act(store.next_talk().id,[approve(number)])
    assert not decisions(store)


def test_a_reply_to_an_old_version_does_not_approve_the_new_one(store,number):
    deliver(store)
    old=store.row("SELECT message FROM outbox WHERE kind='review'")['message']
    tell(store,'darker',Wish('change',number,'darker'))
    work(store,'A darker idea')
    tell(store,'this one, go ahead',approve(number),reply_to=old)
    assert [d[3] for d in decisions(store)]==['change'] and 'Idea 1 v2 is newer' in notes(store)[-1]


def test_a_file_changed_after_it_was_shown_is_made_again(store,number,tmp_path):
    clip=tmp_path/'clip.mp4'
    clip.write_bytes(b'shown')
    tell(store,'go ahead',approve(number))
    work(store,'A script')
    tell(store,'go ahead',approve(number))
    work(store,'A video',file=clip,preview=clip)
    deliver(store)
    clip.write_bytes(b'different')
    tell(store,'go ahead',approve(number))
    assert len(decisions(store))==2 and store.card(number)['state']=='making'
    assert any('changed after you saw it' in note for note in notes(store))


def test_a_change_goes_to_the_right_person_with_the_owners_words(store,number):
    tell(store,'make it darker please',Wish('change',number,'make it darker'))
    assert notes(store)[-1]=="Scout: On it. I'll send you Idea 1 v2 to check."
    assert work(store,'A darker idea').note=='make it darker'
    tell(store,'go ahead',approve(number))
    work(store,'A script')
    tell(store,'say her name was changed',Wish('change',number,'say her name was changed'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to check."


def test_a_change_that_is_too_long_is_explained(store,number):
    tell(store,'x'*1001,Wish('change',number,'x'*1001))
    assert notes(store)[-1]=='Team: That is too long for one change. Please keep it under 1,000 characters.' and not decisions(store)


def test_rejecting_still_needs_a_tap(store,number):
    tell(store,'drop it',Wish('reject',number,'drop it'))
    assert store.card(number)['state']=='idea_review' and not decisions(store) and notes(store)==[]
    message=store.next_message()
    assert message['kind']=='confirm' and message['text']=='reject'
    store.press(message['buttons'][0][1])
    assert store.card(number)['state']=='rejected'


def test_posting_still_needs_a_tap(store,number,tmp_path):
    clip=tmp_path/'clip.mp4'
    clip.write_bytes(b'shown')
    for files in ({},dict(file=clip,preview=clip),{}):
        tell(store,'go ahead',approve(number))
        work(store,**files)
    tell(store,'post it',approve(number))
    assert store.card(number)['state']=='post_review' and len(decisions(store))==3
    message=store.next_message()
    assert message['kind']=='confirm' and message['text']=='approve'
    store.press(message['buttons'][0][1])
    assert store.card(number)['state']=='done'


def test_one_unclear_wish_stops_the_rest(store,number):
    tell(store,'good, and fix the other one',approve(number),Wish('unclear',ask='Which other one?'))
    assert not decisions(store) and notes(store)==['Team: Which other one?']
    assert store.row('SELECT state,reply FROM talk')==dict(state='asked',reply='Team: Which other one?')


def test_several_wishes_are_done_in_order(store,number):
    other=store.new_card('The tracker',practice=True)
    store.finish(store.claim(),Result('idea','Another idea'))
    tell(store,'1 is good, 2 darker',approve(number),Wish('change',other,'2 darker'))
    assert [d[:4] for d in decisions(store)]==[(1,'idea',1,'approve'),(2,'idea',1,'change')]
    assert notes(store)==["Team: Idea 1 v1: Approved. Writer is next.\nScout: On it. I'll send you Idea 2 v2 to check."]


def test_the_same_wish_twice_counts_once(store,number):
    tell(store,'go go',approve(number),approve(number))
    assert len(decisions(store))==1 and notes(store)==['Team: Idea 1 v1: Approved. Writer is next.']


@pytest.mark.parametrize('state,words,wishes',[
    ('thinking','Scout is still working on Idea 1. Tell me again when the new version arrives.',('approve',)),
    ('done','Idea 1 is already finished.',('approve','start','change','words','reject'))])
def test_wishes_that_cannot_be_done_say_why(store,number,state,words,wishes):
    """What every other state does is in test_orders."""
    with store.tx() as db:
        store._queue(db,number,'idea')
    assert store.claim()
    with store.tx() as db:
        db.execute('UPDATE cards SET state=?',(state,))
    for do in wishes:
        tell(store,'C1',Wish(do,number,'C1'))
        assert notes(store)[-1]=='Team: '+words and not decisions(store) and not store.rows('SELECT 1 FROM later')


def test_an_unknown_card_is_named(store):
    tell(store,'C99 go',approve(99))
    assert notes(store)==['Team: There is no Idea 99.']


def test_the_owners_idea_becomes_a_card(store):
    tell(store,'do something on undersea cables',Wish('idea',said='something on undersea cables'))
    assert store.card(1)['title']=='something on undersea cables' and store.claim().note=='something on undersea cables'
    assert notes(store)==["Scout: On it. Yours is Idea 1, and I'm looking for sources."]


def test_new_ideas_pause_and_resume(store):
    tell(store,'new ideas please',Wish('ideas'))
    assert store.batch()=='queued' and notes(store)[-1]=="Scout: On it. I'm looking for new ideas."
    tell(store,'more',Wish('ideas'))
    assert notes(store)[-1]=="Scout: I'm already looking. The new ideas come in a few minutes."
    tell(store,'stop for now',Wish('pause'))
    assert store.paused() and notes(store)[-1]=='Team: Paused. You can still approve things.'
    tell(store,'do cables',Wish('idea',said='cables'))
    assert notes(store)[-1].endswith('Work is paused, so it starts after /resume.')
    tell(store,'go on',Wish('resume'))
    assert not store.paused() and notes(store)[-1]=='Team: Working again. In line: Idea 1 (idea), new ideas (Scout).'


def test_status_is_left_to_the_caller(store):
    assert tell(store,'what is going on',Wish('status'))==Acted(True,(),False) and notes(store)==[]


def test_a_stop_while_answering_repeats_nothing(store,number):
    assert tell(store,'go ahead. why this one?',approve(number),Wish('question',number))==Acted(False,(number,),True)
    assert store.row('SELECT state FROM talk')['state']=='answering' and store.next_talk() is None
    store.recover_talk()
    assert len(decisions(store))==1 and store.row('SELECT state FROM talk')['state']=='failed'
    assert 'could not answer' in notes(store)[-1] and store.next_talk() is None


def test_a_question_is_about_at_most_three_cards_that_exist(store):
    for _ in range(4):
        store.new_card('A')
    acted=tell(store,'compare them',*(Wish('question',n) for n in (99,1,1,2,3,4)))
    assert acted.about==(1,2,3) and acted.question


def test_an_answer_is_sent_and_kept_apart(store,number):
    talk=hear(store,'why?')
    store.act(talk.id,[Wish('question',number)])
    store.answered(talk.id,'Scout','Because it repeats every night.')
    assert notes(store)==['Scout: Because it repeats every night.']
    row=store.row('SELECT * FROM talk')
    assert (row['state'],row['answer'])==('done','Scout: Because it repeats every night.') and 'repeats' not in row['reply']


def test_the_case_file_holds_what_an_answer_needs(store):
    number=store.new_card('The signal')
    page=storage.Source(**{**vars(PAGE),'text':'y'*7000})
    store.finish(store.claim(),Result('idea','First idea',sources=(page,)))
    tell(store,'darker',Wish('change',number,'darker'))
    store.finish(store.claim(),Result('idea','Second idea',sources=(page,)))
    card,=store.case((number,))['cards']
    assert card['title']=='The signal' and card['state']=='idea_review'
    assert card['versions']==[dict(kind='idea',number=2,body='Second idea')]
    assert card['decisions']==[dict(kind='idea',number=1,action='change',note='darker',who='the owner')]
    assert card['sources'][0]['url']==PAGE.url and len(card['sources'][0]['text'])==6000


def test_a_question_about_no_card_gets_the_list(store,number):
    assert [c['title'] for c in store.case(())['cards']]==['The signal']


# Found in review


def test_words_from_an_earlier_message_count_only_for_what_was_seen_then(store,number):
    """Approve, get asked back, and meanwhile the card moves on to a script nobody has commented on."""
    talk=hear(store,'C1 is good go ahead, and the other thing too')
    store.act(talk.id,[Wish('unclear',ask='Which other thing?')])
    store.clock.now+=1
    store.press(store.row("SELECT code FROM buttons WHERE action='approve'")['code'])
    work(store,'A script')
    later=hear(store,'I meant C2')
    for do in ('approve','start','change'):
        with store.tx() as db:
            db.execute("UPDATE talk SET state='running' WHERE id=?",(later.id,))
        store.act(later.id,[Wish(do,number,'go ahead',message=later.numbers[0])])
        assert 'Idea 1 script v1 is newer' in notes(store)[-1]
    assert decisions(store)==[(1,'idea',1,'approve','')] and store.claim() is None


def test_every_question_back_keeps_the_whole_request(store):
    for text in ('make it darker','the signal one'):
        store.act(hear(store,text).id,[Wish('unclear',ask='Which?')])
    talk=hear(store,'C1')
    assert talk.said==('make it darker','the signal one','C1')
    assert len(talk.numbers)==3 and list(talk.numbers)==sorted(talk.numbers) and talk.numbers[-1]==talk.message


def test_a_question_back_is_forgotten_after_a_day(store,clock):
    store.act(hear(store,'make it darker').id,[Wish('unclear',ask='Which?')])
    clock.now+=DAY+1
    assert hear(store,'C1').said==('C1',)


def test_a_yes_to_rejecting_is_never_an_approval(store,number):
    tell(store,'drop C1',Wish('reject',number,'drop C1'))
    talk=hear(store,'yes',reply_to=deliver(store)-1)
    view=store.view(talk)
    assert view['replying_to']==dict(card=number,kind='idea',version=1,message='confirm reject')
    assert view['recent'][-1]['team']=='The team asked for a tap on a button to reject Idea 1.'
    store.act(talk.id,[approve(number)])
    assert not decisions(store) and notes(store)==['Team: I asked whether to drop Idea 1. Tap the button if you want that, or write "go on with Idea 1".']


@pytest.mark.parametrize('others',[('approve','reject'),('change','reject'),('start','change','reject')])
def test_dropping_a_card_and_going_on_with_it_is_asked_about(store,number,others):
    tell(store,'good, but darker',*(Wish(do,number,'darker') for do in others))
    assert not decisions(store) and store.row('SELECT state FROM talk')['state']=='asked'
    assert notes(store)==['Team: Should I drop Idea 1, or go on with it? Nothing is done yet.']


def test_a_go_ahead_with_a_wish_does_both(store,number):
    tell(store,'good, but darker',approve(number),Wish('change',number,'darker'))
    assert decisions(store)==[(1,'idea',1,'approve','darker')] and store.said(number)==['darker']
    assert notes(store)==['Team: Idea 1 v1: Approved. Writer is next. Writer gets your wish too.']


def test_two_changes_to_one_card_go_together(store,number):
    tell(store,'darker and shorter',Wish('change',number,'darker'),Wish('change',number,'shorter'))
    assert decisions(store)==[(1,'idea',1,'change','darker\nshorter')]


@pytest.mark.parametrize('named,done',[((1,),False),((2,),True),((1,2),True),((),True)])
def test_approving_a_version_by_name_must_match_the_newest(store,number,named,done):
    tell(store,'darker',Wish('change',number,'darker'))
    work(store,'A darker idea')
    tell(store,'go',Wish('approve',number,'go',named=named))
    assert ('approve' in [d[3] for d in decisions(store)]) is done
    if not done:
        assert notes(store)[-1]=='Team: The newest is Idea 1 v2, and only that one can be approved. Tell me what to change, or approve v2.'


@pytest.mark.parametrize('text,done',[('good, go ahead',False),('good, and C2 too',True),('and card 2, go ahead',True),('idea 2 is good',True),('Idea #2 is good',True),('idea 20 is good',False),('2 things are good',False)])
def test_a_reply_to_one_card_does_not_decide_another_unless_named(store,number,text,done):
    other=store.new_card('The tracker',practice=True)
    work(store)
    deliver(store)
    first=store.row("SELECT message FROM outbox WHERE kind='review' AND card=1")['message']
    tell(store,text,approve(other),reply_to=first)
    assert bool(decisions(store)) is done
    if not done:
        assert notes(store)==['Team: You replied to Idea 1, so I did nothing with Idea 2. Please name it, like Idea 2.']


def test_a_real_script_waiting_for_videos_is_described_truly(store):
    number=store.new_card('The signal')
    work(store)
    for script in ('A script',None):
        tell(store,'start Idea 1',Wish('start',number,'start Idea 1'))
        if script:
            work(store,script)
    assert store.now(store.card(number))=='the video is waiting for Maker to start'
    assert store.claim().kind=='video'
    tell(store,'go ahead with Idea 1',approve(number))
    assert notes(store)[-1]=='Team: Maker is still working on Idea 1. Tell me again when the new version arrives.'
    assert store.case((number,))['cards'][0]['now']=='the video is waiting for Maker to start'
    store.step(number,'rendering part 3 of 6')
    assert store.case((number,))['cards'][0]['now']=='Maker is on the video: rendering part 3 of 6'
    store.step(number)
    assert store.case((number,))['cards'][0]['now']=='the video is waiting for Maker to start'


def test_a_reply_to_any_message_about_a_card_finds_it(store,number):
    tell(store,'darker',Wish('change',number,'darker'))
    said=deliver(store)-1
    assert store.view(hear(store,'thanks',reply_to=said))['replying_to']==dict(card=number,kind=None,version=None,message='note')
    set_talk(store,2,state='done')
    store.fail(store.claim().id,'It broke',retry=False)
    stuck=deliver(store)-1
    assert store.view(hear(store,'what happened?',reply_to=stuck))['replying_to']==dict(card=number,kind=None,version=None,message='stuck')
    store.act(3,[Wish('question',number)])
    store.answered(3,'Team','It broke.')
    assert store.rows('SELECT card FROM outbox')[-1]['card']==number


def test_a_search_keeps_the_subject_the_owner_named(store):
    tell(store,'search something related to crypto',Wish('ideas',said='crypto'))
    assert notes(store)==["Scout: On it. I'm looking for ideas about crypto."]
    assert store.topic(store.claim_batch())=='crypto'


def test_a_named_subject_is_searched_even_when_many_ideas_wait(store):
    for _ in range(storage.IDEAS):
        store.new_card('An idea')
    assert not store.want_ideas()    # The /ideas command still waits until some are decided.
    tell(store,'crypto and space',Wish('ideas',said='crypto'),Wish('ideas',said='space'))
    assert notes(store)[-1]=="Scout: On it. I'm looking for ideas about crypto.\nScout: I'm already looking. Ask me about space when I'm done."
    assert store.rows('SELECT topic FROM batches')==[dict(topic='crypto')]


def test_a_failed_search_names_its_subject(store):
    store.act(hear(store,'crypto').id,[Wish('ideas',said='crypto')])
    store.fail_batch(store.claim_batch(),'It broke')
    assert notes(store)[-1]=='Scout could not finish looking for ideas about crypto. Reason: It broke. Ask again to retry. That can use 1 Plus request.'


def test_a_search_from_before_subjects_still_works(tmp_path):
    db=sqlite3.connect(tmp_path/'crew.sqlite')
    for script in (storage.SCHEMA,storage.UPGRADE,storage.CHAT_UPGRADE):
        db.executescript(script)
    db.execute("INSERT INTO batches(state,created) VALUES('queued',1)")
    db.commit()
    db.close()
    store=storage.Store(tmp_path/'crew.sqlite')
    assert store.row('PRAGMA user_version')['user_version']==storage.VERSION
    assert store.topic(store.claim_batch())==''


@pytest.mark.parametrize('text',['Idea 6','C6','card 6'])
def test_a_card_number_alone_is_never_a_new_idea(store,text):
    tell(store,text,Wish('idea',said=text))
    assert not store.rows('SELECT * FROM cards') and notes(store)==['Team: What should I do with Idea 6?']


# Found in the owner's first real conversation

def test_liking_a_card_offers_the_approval(store,number):
    tell(store,'Idea 1 I like it',Wish('like',number))
    assert notes(store)==['Team: Glad you like Idea 1! Shall I approve Idea 1 v1? Writer starts as soon as there is a free slot.'] and not decisions(store)
    talk=hear(store,'yes')
    assert store.view(talk)['recent'][-1]['team'].endswith('Writer starts as soon as there is a free slot.')
    store.act(talk.id,[approve(number)])
    assert decisions(store)==[(1,'idea',1,'approve','')]


def test_liking_a_card_nobody_waits_on_says_what_happens(store):
    store.new_card('The signal')
    tell(store,'I like Idea 1',Wish('like',1),Wish('like',9))
    assert notes(store)==['Team: Glad you like Idea 1! Scout is on the idea.\nTeam: There is no Idea 9.']


@pytest.mark.parametrize('do',['approve','change'])
def test_liking_and_deciding_is_only_the_decision(store,number,do):
    tell(store,'I like it, go ahead',Wish('like',number),Wish(do,number,'go ahead'))
    assert [d[3] for d in decisions(store)]==[do] and 'Glad' not in notes(store)[-1]


def test_a_later_go_ahead_works_after_an_unanswered_drop(store,number):
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    old=store.row("SELECT code FROM buttons WHERE action='sure_reject'")['code']
    tell(store,'I like Idea 1',Wish('like',number))
    tell(store,'go ahead with Idea 1',approve(number))
    assert [d[3] for d in decisions(store)]==['approve']
    store.press(old)
    assert [d[3] for d in decisions(store)]==['approve']


def test_a_yes_right_after_the_drop_question_is_never_an_approval(store,number):
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    talk=hear(store,'yes')
    store.act(talk.id,[Wish('unclear',ask='Which one?')])
    later=hear(store,'Idea 1')
    store.act(later.id,[Wish('approve',number,'yes',message=talk.message)])
    assert not decisions(store)


def test_small_talk_is_answered_and_remembered(store):
    tell(store,'Hii',Wish('chat',ask='Hi! What shall we do today?'))
    assert notes(store)==['Team: Hi! What shall we do today?']
    assert store.view(hear(store,'ok'))['recent'][-1]==dict(owner='Hii',team='Team: Hi! What shall we do today?')


def test_atlas_knows_that_scout_answered_but_not_the_words(store,number):
    tell(store,'what is it?',Wish('question',number))
    store.answered(1,'Scout','WORDS FROM A PAGE')
    tell(store,'status',Wish('status'))
    assert [r['team'] for r in store.view(hear(store,'ok'))['recent'] if 'owner' in r]==['Scout answered this question about Idea 1.','The team sent the list of all cards.']


def test_answering_uses_the_whole_conversation(store,number):
    tell(store,'Idea 1 I like it',Wish('like',number))
    tell(store,'Building it?',Wish('unclear',ask='Has work started on Idea 1?'))
    talk=hear(store,'Yes?')
    assert [(c['owner'],c['team'][:13]) for c in store.conversation(talk.id) if 'owner' in c]==[('Idea 1 I like it','Team: Glad yo'),('Building it?','Team: Has wor')]


def test_a_general_question_sees_what_each_idea_is_about(store):
    store.new_card('The signal')
    data=json.dumps(dict(title='The signal',hook='It repeats.',what='Every night.',why='x',show='x'))
    store.finish(store.claim(),Result('idea','A body',sources=(PAGE,),data=data))
    store.pause(True)
    case=store.case(())
    assert case['cards'][0]['hook']=='It repeats.' and case['cards'][0]['what']=='Every night.' and "owner's OK" in case['cards'][0]['now']
    assert set(case['team'].pop('plan'))=={'days_left_this_week','next_free_day'}
    assert case['team']==dict(doing=dict.fromkeys(('Scout','Writer','Maker'),'nothing, free for work'),paused=True,video_seconds='30 to 45',scout_is_searching=False,video_language='English',voice='ElevenLabs',wishes_for_every_script=[],work_requests_this_week=0,chatgpt_allowance_used_up_until=None)
    assert store.case((1,))['team'].items()>=case['team'].items()


def approved_script(store,number):
    """The owner approved the idea and its script, and the video has not been started."""
    for body in ('An idea','A script'):
        if store.card(number)['state']=='thinking':
            work(store,body)
        elif body=='A script':
            work(store,body)
        deliver(store)
        store.press(store.row("SELECT code FROM buttons WHERE action='approve' AND used IS NULL ORDER BY rowid DESC LIMIT 1")['code'])
    assert store.card(number)['state']=='making'


def test_an_approved_script_can_change_until_the_video_starts(store,number):
    approved_script(store,number)
    tell(store,'Make the starting more mysterious',Wish('words',number,'Make the starting more mysterious'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes the video."
    assert store.card(number)['state']=='writing' and decisions(store)[-1]==(1,'script',1,'change','Make the starting more mysterious')
    assert [j['state'] for j in store.rows("SELECT state FROM jobs WHERE kind='video'")]==['cancelled']
    job=store.claim()
    assert (job.kind,job.number,job.note,job.previous['number'])==('script',2,'Make the starting more mysterious',1)
    assert store.finish(job,Result('script','A darker script'))
    assert store.card(number)['state']=='script_review' and store.claim() is None
    tell(store,'go ahead with Idea 1',approve(number))
    video=store.claim()
    assert video.kind=='video' and video.source['number']==2


def test_a_script_is_locked_once_its_video_has_started(store,number):
    approved_script(store,number)
    assert store.claim().kind=='video'
    before=decisions(store)
    tell(store,'less drama',Wish('words',number,'less drama'))
    assert decisions(store)==before and store.card(number)['state']=='making'
    assert notes(store)[-1]=='Team: Saved. Your wish starts as soon as Maker is done with Idea 1.'


def test_only_a_change_reopens_an_approved_script(store,number):
    approved_script(store,number)
    before=decisions(store)
    for do in ('approve','reject','like'):
        tell(store,'Idea 1',Wish(do,number,'Idea 1'))
    assert decisions(store)==before and store.card(number)['state']=='making'
    assert store.row("SELECT state FROM jobs WHERE kind='video'")['state']=='queued'


def version_four(path):
    """A database as the running team left it: a decided idea, a waiting script with buttons, a queued video and a sent message."""
    db=sqlite3.connect(path)
    for script in (storage.SCHEMA,storage.UPGRADE,storage.CHAT_UPGRADE,storage.TOPIC_UPGRADE):
        db.executescript(script)
    db.executescript("""
INSERT INTO cards(title,series,lane,practice,state) VALUES('One','','slow',0,'making'),('Two','','slow',0,'script_review');
INSERT INTO jobs(card,kind,note,state) VALUES(1,'idea','','done'),(1,'script','','done'),(2,'script','darker','done'),(1,'video','','queued'),(2,'idea','','done');
INSERT INTO versions(card,kind,number,body,fingerprint,job) VALUES(1,'idea',1,'An idea','a',1),(1,'script',1,'A script','b',2),(2,'script',1,'Two script','c',3),(2,'idea',1,'Two idea','d',5);
INSERT INTO decisions(version,action,note,fingerprint) VALUES(1,'approve','','a'),(2,'approve','','b'),(4,'approve','','d');
INSERT INTO buttons(code,card,action,version) VALUES('xyz',2,'approve',3);
INSERT INTO outbox(kind,card,version,state,message) VALUES('review',2,3,'sent',77);
""")
    db.commit()
    db.close()


def everything(path):
    db=sqlite3.connect(path)
    db.row_factory=sqlite3.Row
    found={name:[dict(row) for row in db.execute(f'SELECT * FROM {name}')] for name in ('cards','jobs','versions','decisions','buttons','outbox','talk','turns','events')}
    db.close()
    return found


def test_the_running_teams_database_is_kept_row_by_row(tmp_path,monkeypatch):
    path=tmp_path/'crew.sqlite'
    version_four(path)
    before=everything(path)
    with monkeypatch.context() as patch:
        patch.setattr(storage,'MAKER_UPGRADE',storage.MAKER_UPGRADE.replace('PRAGMA user_version=5;','cut off;'))
        with pytest.raises(sqlite3.Error):
            app.open_store(tmp_path)
    assert everything(path)==before
    store=app.open_store(tmp_path)
    after=everything(path)
    assert {row.pop('who') for row in after['decisions']}<={None} and not [row for row in after.get('talk',[]) if row.pop('who') or row.pop('seen')]
    assert {row.pop('again') for row in after['jobs']}=={None}=={row.pop(key) for row in after['cards'] for key in ('plan','part','language','first','speaker')} and after==before
    assert 'Approved' in store.press('xyz')[0] and store.claim().kind=='video'


def video(store,number):
    """The idea and the script are approved and the first video waits for the owner."""
    approved_script(store,number)
    work(store,'A video')
    deliver(store)


def test_new_words_for_a_video_go_to_writer_first(store,number):
    video(store,number)
    tell(store,'say it differently, less drama',Wish('words',number,'say it differently, less drama'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."
    job=store.claim()
    assert (job.kind,job.note,job.previous['body'])==('script','say it differently, less drama','A script')
    store.finish(job,Result('script','A calmer script'))
    assert store.claim() is None
    tell(store,'go ahead with Idea 1',approve(number))
    job=store.claim()
    assert (job.kind,job.number,job.previous,job.source['body'])==('video',2,None,'A calmer script')


def test_new_words_for_a_script_are_an_ordinary_change(store,number):
    approved_script(store,number)
    tell(store,'less drama',Wish('words',number,'less drama'))
    assert decisions(store)[-1]==(1,'script',1,'change','less drama') and "I'll send you Idea 1 script v2 to approve" in notes(store)[-1]


def test_words_and_pictures_at_once_go_through_writer_and_reach_maker(store,number):
    video(store,number)
    tell(store,'less drama and darker pictures',Wish('words',number,'less drama'),Wish('change',number,'darker pictures'))
    assert decisions(store)[-1]==(1,'video',1,'words','less drama\ndarker pictures') and store.said(number,pictures=True)==['less drama\ndarker pictures']
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."


def test_what_the_owner_says_about_videos_is_remembered(store,number,clock):
    tell(store,'a darker idea',Wish('change',number,'a darker idea'))
    work(store,'A darker idea')
    video(store,number)
    assert store.taste()==[]
    tell(store,'I love the chip in Idea 1',Wish('like',number))
    tell(store,'the captions are too small',Wish('change',number,'the captions are too small'))
    assert store.taste()==['I love the chip in Idea 1','the captions are too small']
    assert store.claim().note=='the captions are too small'
    with store.tx() as db:
        for n in range(25):
            store._remember(db,store._latest(db,number,'video'),f'remark {n}')
    assert store.taste()==[f'remark {n}' for n in range(5,25)]


# Found when the first video was made: the owner tapped buttons for Idea 1, and the next question was taken to be about Idea 2.

def test_chatgpt_knows_what_was_sent_and_tapped_between_the_messages(store,clock):
    store.new_card('The wedding')
    second=store.new_card('The island')
    work(store)
    work(store)
    clock.now+=60
    tell(store,'Idea 2 built?',Wish('question',second))
    store.answered(1,'Maker','Not yet.')
    deliver(store)
    clock.now+=60
    store.press(store.row("SELECT code FROM buttons WHERE action='approve' AND version=1")['code'])
    clock.now+=60
    talk=hear(store,'Making it??')
    for said in (store.view(talk)['recent'],store.conversation(talk.id)):
        assert [r.get('event') or r['owner'] for r in said][-2:]==['Idea 2 built?','The owner approved Idea 1 v1.']
        assert dict(event='Scout sent Idea 1 v1 for approval.') in said[:-2]


def test_only_what_the_owner_really_got_counts_as_said(store):
    store.new_card('The wedding')
    work(store)
    assert store.hear('Anything new?',900)    # The review is still on its way.
    assert store.view(store.next_talk())['recent']==[]


def test_nobody_is_said_to_work_while_the_team_is_paused(store,number):
    tell(store,'go',approve(number))
    store.pause(True)
    tell(store,'just make Idea 1 now',Wish('start',number,'just make Idea 1 now'))
    assert notes(store)[-1]=='Team: Idea 1 is next in line. The team is paused, so it starts when you write Resume. Maker makes the video as soon as you approve the script.'
    now=store.case((number,))['cards'][0]['now']
    assert 'paused' in now and 'Writer is on' not in now and store.view(hear(store,'and?'))['cards'][0]['now']==now
    store.pause(False)
    assert store.now(store.card(number))=='Writer is on the script'


def test_work_that_goes_on_during_a_pause_is_not_called_paused(store,number):
    tell(store,'go',approve(number))
    store.claim()
    store.pause(True)
    tell(store,'darker',Wish('change',number,'darker'))
    assert notes(store)[-1]=='Team: Saved. Your wish starts as soon as Writer is done with Idea 1.'
    assert store.now(store.card(number))=='Writer is on the script'


def test_decisions_during_a_pause_say_that_work_waits(store,number):
    store.pause(True)
    tell(store,'go',approve(number))
    assert notes(store)[-1]=='Team: Idea 1 v1: Approved. Writer is next. The team is paused, so it starts when you write Resume.'


def test_resuming_one_card_ends_the_pause_and_names_all_work(store,number):
    store.new_card('The tracker',practice=True)
    store.finish(store.claim(),Result('idea','Another idea'))
    tell(store,'go',approve(number))
    store.pause(True)
    tell(store,'Resume idea 1',Wish('resume',number))
    assert not store.paused() and notes(store)[-1]=='Team: Working again. Next is Idea 1 (script).'
    store.pause(True)
    tell(store,'2 darker',Wish('change',2,'2 darker'))
    tell(store,'work only on idea 2',Wish('resume',2))
    assert not store.paused() and notes(store)[-1]=='Team: Working again. In line: Idea 1 (script), Idea 2 (idea).'


def test_resuming_a_card_that_waits_for_the_owner_says_so(store,number):
    store.pause(True)
    tell(store,'resume 1',Wish('resume',number))
    assert not store.paused() and notes(store)[-1]=="Team: Working again. Idea 1: the idea is waiting for the owner's OK, so nobody is working on it yet.".replace("the owner's","your")
    tell(store,'resume 99',Wish('resume',99))
    assert notes(store)[-1]=='Team: Working again. There is no Idea 99.'


def test_asking_again_searches_although_ideas_wait(store):
    for n in range(storage.IDEAS):
        store.new_card(f'Waiting {n}')
        store.finish(store.claim(),Result('idea','An idea',sources=(PAGE,)))
    tell(store,'find new ideas',Wish('ideas'))
    assert store.batch()=='queued'
    assert notes(store)[-1]=="Scout: On it. I'm looking for new ideas. Ideas 1, 2, 3, 4 and 5 are still waiting for you. Tell me which ones to drop."


def test_a_length_for_one_idea_leaves_other_videos_alone(store):
    tell(store,'cables, 30 seconds',Wish('idea',said='cables',seconds=30))
    assert store.seconds() is None and store.claim().note=='cables\nMake this one about 30 seconds long.'
    assert store.card(1)['title']=='cables'


def test_approving_an_idea_can_carry_a_wish_for_the_script(store):
    store.new_card('Cables')
    store.finish(store.claim(),Result('idea','An idea',sources=(PAGE,)))
    tell(store,'approve it, and say who repairs them',Wish('approve',1,'approve it',also='say who repairs them'))
    assert store.card(1)['state']=='writing' and store.said(1)==['say who repairs them']
    assert notes(store)[-1].endswith('Writer gets your wish too.')


def test_a_wish_with_a_script_approval_is_a_change(store):
    store.new_card('Cables')
    store.finish(store.claim(),Result('idea','An idea',sources=(PAGE,)))
    tell(store,'go',approve(1))
    store.finish(store.claim(),Result('script','A script',sources=(PAGE,)))
    tell(store,'good, but make it shorter',Wish('approve',1,'good',also='make it shorter'))
    assert store.card(1)['state']=='writing' and store.claim().note=='make it shorter'
