"""Whatever state an idea is in, an order of the owner starts something, or the answer says exactly what to write."""
import re
import threading
import pytest
from crew import __main__ as app,rules,runner,store as storage
from crew.desk import Desk
from crew.runner import Resting,Worker
from crew.store import Result,Wish
from crew.workers.artist import Artist
from test_talk import decisions,deliver,hear,notes,tell

SATURDAY=1_000_000.0+5*86400    # No day is left in this week.
PLACES=('thinking','searching','idea_review','backlog','writing','scripting','script_review','in line','filming','video_review','approved',
        'stuck idea','stuck script','stuck change','stuck video','stuck new video','asked','dropped idea','dropped script','dropped video','expired')


def finish(store,**files):
    job=store.claim()
    kind=job.kind
    assert store.finish(job,Result(kind,f'{kind} {job.number}',**(files if kind=='video' else {})))
    return job


def tap(store,action):
    """The owner has everything on the phone and taps the newest button with this action."""
    deliver(store)
    code=store.row('SELECT code FROM buttons WHERE action=? AND used IS NULL ORDER BY rowid DESC LIMIT 1',action)['code']
    words,_=store.press(code)
    deliver(store)
    return words


def change(store,note):
    """Tap Change and answer the question."""
    tap(store,'change')
    return store.reply(store.row("SELECT message FROM outbox WHERE kind='ask' ORDER BY id DESC LIMIT 1")['message'],note)


def reach(store,place,folder):
    """A real idea that came to this place in the normal way. The owner has seen everything so far."""
    clip=folder/'clip.mp4'
    clip.write_bytes(b'film')
    film=dict(file=clip,preview=clip)
    number=store.new_card('The signal')
    stuck=lambda:store.fail(store.claim().id,'It broke',retry=False)
    def steps():
        yield 'thinking'
        if place=='searching':
            store.claim()
            yield place
        if place in ('stuck idea','asked'):
            job=store.claim()
            store.asked(job,'One video or a series?') if place=='asked' else store.fail(job.id,'It broke',retry=False)
            yield place
        finish(store)
        yield 'idea_review'
        if place=='expired':
            deliver(store)
            with store.tx() as db:
                db.execute("UPDATE cards SET lane='fast',deadline=?",(store.clock()+60,))
            store.clock.now+=61
            store.expire()
            yield place
        if place=='dropped idea':
            tap(store,'reject')
            tap(store,'sure_reject')
            yield place
        if place=='backlog':
            store.clock.now=SATURDAY
        tap(store,'approve')
        yield store.card(number)['state']
        if place=='scripting':
            store.claim()
            yield place
        if place=='stuck script':
            stuck()
            yield place
        finish(store)
        yield 'script_review'
        if place=='stuck change':
            change(store,'shorter')
            stuck()
            yield place
        if place=='dropped script':
            tap(store,'reject')
            tap(store,'sure_reject')
            yield place
        tap(store,'approve')
        yield 'in line'
        if place in ('filming','stuck video'):
            job=store.claim()
            if place=='stuck video':
                store.fail(job.id,'It broke',retry=False)
            yield place
        finish(store,**film)
        yield 'video_review'
        if place=='stuck new video':
            change(store,'brighter')
            stuck()
            yield place
        if place=='dropped video':
            tap(store,'reject')
            tap(store,'sure_reject')
            yield place
        tap(store,'approve')
        yield 'approved'
    for now in steps():
        if now==place:
            break
    else:
        raise AssertionError(place)
    deliver(store)
    return number


def outcome(store,number,before):
    """What an order led to, in one word."""
    jobs=store.rows("SELECT kind FROM jobs WHERE card=? AND state='queued' AND id>? ORDER BY id",number,before)
    if jobs:
        return jobs[-1]['kind']
    if store.rows("SELECT 1 FROM later WHERE card=? AND state='waiting'",number):
        return 'saved'
    waiting=[r['kind'] for r in store.rows("SELECT kind FROM outbox WHERE card=? AND state='waiting' AND kind!='note' ORDER BY id",number)]
    return dict(confirm='tap',look='shown',review='shown').get(waiting[-1],waiting[-1]) if waiting else 'told'


TABLE={    # what starts after: start, approve, change, words, drop
    'thinking':       'told   told   told   told   tap',
    'searching':      'told   told   saved  saved  tap',
    'idea_review':    'script script idea   idea   tap',
    'backlog':        'script told   told   told   tap',
    'writing':        'told   told   told   told   tap',
    'scripting':      'told   told   saved  saved  tap',
    'script_review':  'video  video  script script tap',
    'in line':        'told   told   told   script tap',
    'filming':        'told   told   saved  saved  tap',
    'video_review':   'shown  post   video  script tap',
    'approved':       'shown  told   video  script tap',
    'stuck idea':     'idea   idea   idea   idea   tap',
    'stuck script':   'script script script script tap',
    'stuck change':   'script script script script tap',
    'stuck video':    'video  video  video  script tap',
    'stuck new video':'video  video  video  script tap',
    'asked':          'idea   idea   idea   idea   tap',
    'dropped idea':   'script script idea   idea   told',
    'dropped script': 'video  video  script script told',
    'dropped video':  'shown  post   video  script told',
    'expired':        'script script idea   idea   told'}
ORDERS=('start','approve','change','words','reject')


def test_the_table_has_every_place():
    assert tuple(TABLE)==PLACES
    assert {state for state in rules.STATES}-{'planning','making','stuck','rejected','expired','done','post_review','scheduled','live'}<={*PLACES}


@pytest.mark.parametrize('place',PLACES)
@pytest.mark.parametrize('do',ORDERS)
def test_every_order_leads_to_something(store,tmp_path,place,do):
    number=reach(store,place,tmp_path)
    before=store.row('SELECT max(id) AS n FROM jobs')['n']
    tell(store,f'Idea {number} darker',Wish(do,number,'darker'))
    assert outcome(store,number,before)==TABLE[place].split()[ORDERS.index(do)]
    said=(notes(store) or [''])[-1]
    assert store.row('SELECT state FROM talk ORDER BY id DESC LIMIT 1')['state']=='done' and "the owner's" not in said and 'C1' not in said


@pytest.mark.parametrize('place',PLACES)
def test_an_order_never_ends_in_a_wish_nobody_will_do(store,tmp_path,place):
    """A saved wish must belong to work that is really going on."""
    number=reach(store,place,tmp_path)
    for do in ('change','words'):
        tell(store,f'Idea {number} darker',Wish(do,number,'darker'))
        kinds={r['kind'] for r in store.rows("SELECT kind FROM later WHERE state='waiting'")}
        assert kinds<={r['kind'] for r in store.rows("SELECT kind FROM jobs WHERE state IN ('queued','running') AND kind!='post'")}


# Work that is in line or going on

@pytest.mark.parametrize('place,words',[('thinking',"Scout: Got it. I'll use that for Idea 1."),('writing',"Writer: Got it. I'll use that for the script of Idea 1.")])
def test_a_wish_for_work_nobody_has_begun_goes_into_it(store,tmp_path,place,words):
    number=reach(store,place,tmp_path)
    tell(store,'simpler',Wish('change',number,'simpler'))
    assert notes(store)[-1]==words and 'simpler' in (store.claim().note,*store.said(number)) and store.claim() is None


def test_a_second_wish_joins_a_change_nobody_has_begun(store,tmp_path):
    number=reach(store,'script_review',tmp_path)
    change(store,'shorter')
    tell(store,'and funnier',Wish('change',number,'and funnier'))
    job=store.claim()
    assert (job.kind,job.note,job.previous['number'])==('script','shorter\nand funnier',1) and store.said(number)==['shorter','and funnier']


def test_other_words_come_before_a_change_of_the_pictures_nobody_has_begun(store,tmp_path):
    """The new words need a new video, so changing the old one first would be for nothing."""
    number=reach(store,'video_review',tmp_path)
    change(store,'brighter')
    tell(store,'in Hindi',Wish('words',number,'in Hindi'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."
    assert store.claim().note=='in Hindi' and store.claim() is None and store.said(number)==['in Hindi'] and store.said(number,pictures=True)==['brighter','in Hindi']


def test_a_wish_for_the_pictures_of_a_first_video_in_line_goes_to_maker(store,tmp_path):
    """Writer has nothing to do with it, so there is no new script to approve."""
    number=reach(store,'in line',tmp_path)
    tell(store,'use brighter pictures',Wish('change',number,'use brighter pictures'))
    assert notes(store)[-1]=="Maker: Got it. I'll use that for the video of Idea 1." and store.said(number)==[]
    job=store.claim()
    assert (job.kind,job.note,job.previous,job.source['number'])==('video','use brighter pictures',None,1)
    artist=Artist(None,None,store)
    artist.card=number
    assert artist.wish()['wish']['said_later']==['use brighter pictures']


def test_other_words_before_the_first_video_keep_the_wish_for_its_pictures(store,tmp_path):
    number=reach(store,'in line',tmp_path)
    tell(store,'use brighter pictures',Wish('change',number,'use brighter pictures'))
    tell(store,'in Hindi',Wish('words',number,'in Hindi'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes the video."
    assert store.claim().note=='in Hindi' and store.said(number,pictures=True)==['use brighter pictures','in Hindi'] and store.said(number)==['in Hindi']


def test_a_first_video_that_failed_before_anything_was_paid_takes_the_wish_in(store,tmp_path):
    number=reach(store,'filming',tmp_path)
    store.fail(store.row("SELECT id FROM jobs WHERE state='running'")['id'],'The voice did not work',retry=False)
    tell(store,'brighter',Wish('change',number,'brighter'))
    assert notes(store)[-1]=="Maker: On it. I'm trying the video of Idea 1 again, with your wish." and store.claim().note=='brighter'


def test_a_first_video_with_paid_work_is_finished_before_a_wish(store,tmp_path):
    number=reach(store,'filming',tmp_path)
    store.clock.now+=60
    store.spend('video',number)
    store.fail(store.row("SELECT id FROM jobs WHERE state='running'")['id'],'The laptop slept',retry=False)
    for said,words in (('brighter',"Maker: On it. I'm trying the video of Idea 1 again, and your wish comes right after it."),
                       ('and louder','Team: Saved. Your wish starts as soon as Maker is done with Idea 1.')):
        tell(store,said,Wish('change',number,said))
        assert notes(store)[-1]==words
    job,clip=store.claim(),tmp_path/'clip.mp4'
    assert job.note==''
    store.finish(job,Result('video','v1',file=clip,preview=clip))
    assert store.claim().note=='brighter\nand louder'


def test_a_saved_wish_for_other_words_is_never_given_to_maker(store,tmp_path):
    """Maker was busy when the owner wanted Hindi, and then it failed. "Brighter" alone would now lose the Hindi."""
    number=reach(store,'video_review',tmp_path)
    change(store,'calmer')
    job=store.claim()
    tell(store,'in Hindi',Wish('words',number,'in Hindi'))
    store.fail(job.id,'The laptop slept',retry=False)
    tell(store,'brighter',Wish('change',number,'brighter'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."
    assert store.claim().note=='in Hindi\nbrighter' and not store.rows("SELECT 1 FROM later WHERE state='waiting'")


def test_a_wish_for_work_that_rests_comes_after_it(store,tmp_path):
    """The allowance ended in the middle of the video. What is paid for stays."""
    number=reach(store,'in line',tmp_path)
    job=store.claim()
    store.clock.now+=60
    store.spend('video',number)
    store.full(store.clock()+3600)
    store.rest(job.id)
    tell(store,'brighter',Wish('change',number,'brighter'))
    assert re.fullmatch(r'Team: Saved\. Your wish starts as soon as Maker is done with Idea 1\. The ChatGPT allowance is used up, so it starts by itself on \w+day at \d\d:\d\d\.',notes(store)[-1])
    store.full(0)
    assert store.claim().note==''


def test_what_the_owner_wants_now_goes_before_older_work(store):
    """Three scripts are in line, and "now" is for the last one. It also comes first with its video."""
    lane=lambda kind:store.claim({(True,kind)})
    for title in 'ABC':
        store.new_card(title,practice=True)
        store.finish(lane('idea'),Result('idea',title))
        tap(store,'approve')
    tell(store,'I need Idea 3 now',Wish('start',3,'I need Idea 3 now'))
    assert notes(store)[-1]=='Team: Idea 3: Writer is on the script. Maker makes the video as soon as you approve the script.'
    assert store.now(store.card(1))=='the script is waiting to start, because Writer is still on Idea 3'
    assert store.now(store.card(2))=='the script is waiting to start, because Writer does Idea 3 and Idea 1 first'
    jobs=[]
    for _ in 'ABC':
        jobs.append(lane('script'))
        store.finish(jobs[-1],Result('script','s'))
    assert [job.card['id'] for job in jobs]==[3,1,2]
    deliver(store)
    for card in (1,2,3):
        tell(store,f'approve Idea {card}',Wish('approve',card,f'approve Idea {card}'))
    assert lane('video').card['id']==3


def test_make_it_now_while_somebody_works_says_who_and_what_comes_next(store,tmp_path):
    number=reach(store,'scripting',tmp_path)
    store.step(number,'trying out first lines')
    tell(store,'I need that video now',Wish('start',number,'I need that video now'))
    assert notes(store)[-1]=='Team: Idea 1: Writer is on the script: trying out first lines. Maker makes the video as soon as you approve the script.'


# An approved video that is not posted yet

def test_an_approved_video_can_still_be_made_in_another_language(store,tmp_path):
    """"Idea 23 use hindi audio" after the video was approved. Nobody would ever have done it."""
    number=reach(store,'approved',tmp_path)
    day=store.card(number)['slot']
    tell(store,'Idea 1 use hindi audio',Wish('words',number,'use hindi audio'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."
    assert store.card(number)['state']=='writing' and store.card(number)['slot']==day and decisions(store)[-1]==(1,'video',1,'words','use hindi audio')
    assert store.rows("SELECT state FROM jobs WHERE kind='post'")==[dict(state='cancelled')]
    job=finish(store)
    assert (job.kind,job.note,job.previous['number'])==('script','use hindi audio',1)
    tap(store,'approve')
    clip=tmp_path/'clip.mp4'
    video=finish(store,file=clip,preview=clip)
    assert (video.kind,video.number,video.previous)==('video',2,None)
    tap(store,'approve')
    assert store.card(number)['state']=='planning' and len(store.rows("SELECT 1 FROM jobs WHERE kind='post' AND state='queued'"))==1


def test_an_approved_video_can_still_get_other_pictures(store,tmp_path):
    number=reach(store,'approved',tmp_path)
    tell(store,'Idea 1 brighter',Wish('change',number,'brighter'))
    assert notes(store)[-1]=="Maker: On it. I'll send you Idea 1 video v2 to check. It replaces the one you approved, so please approve it again."
    job=store.claim()
    assert (job.kind,job.number,job.note,job.previous['number'])==('video',2,'brighter',1)


def test_make_it_now_shows_a_video_that_is_finished(store,tmp_path):
    number=reach(store,'approved',tmp_path)
    tell(store,'I need the video of Idea 1 now',Wish('start',number,'I need the video of Idea 1 now'))
    assert notes(store)[-1]==('Team: The video of Idea 1 is finished and you approved it, so nobody is working on it. Here it is again. '
        'If you want a new version, write what should be different, such as "Idea 1 in Hindi" or "Idea 1 with brighter pictures".')
    row=store.next_message()
    while row['kind']=='note':
        store.sent(row['id'],700)
        row=store.next_message()
    assert (row['kind'],row['version']['number'],row['buttons'])==('look',1,[]) and store.card(number)['state']=='planning'


def test_make_it_now_shows_a_video_that_waits_for_the_owner(store,tmp_path):
    number=reach(store,'video_review',tmp_path)
    tell(store,'make the video now',Wish('start',number,'make the video now'))
    assert notes(store)[-1]=='Team: The video of Idea 1 is finished and waits for your OK. Here it is again.'
    deliver(store)
    assert store.row("SELECT count(*) AS n FROM outbox WHERE kind='review' AND version=3")['n']==2 and store.card(number)['state']=='video_review'


def test_approving_a_video_with_a_button_says_in_the_chat_what_happens_now(store,tmp_path):
    """The words on a tapped button are gone after three seconds, and the owner thought that Maker was still at work."""
    number=reach(store,'video_review',tmp_path)
    assert tap(store,'approve')=='Approved.' and store.card(number)['state']=='planning'
    assert notes(store)[-1]==('Team: Idea 1 video v1: Approved. This video is finished. Its day is Tue 13 Jan. The team cannot post yet, so please post it yourself. '
        'You can still ask for changes.')
    assert store.rows("SELECT card FROM outbox WHERE kind='note' ORDER BY id DESC LIMIT 1")==[dict(card=number)]


def test_approving_twice_says_that_it_is_approved(store,tmp_path):
    number=reach(store,'approved',tmp_path)
    tell(store,'approve it',Wish('approve',number,'approve it'))
    assert notes(store)[-1].startswith('Team: You already approved the video of Idea 1. Its day is Tue 13 Jan.') and len(decisions(store))==3


def test_a_finished_video_is_never_called_work(store,tmp_path):
    number=reach(store,'approved',tmp_path)
    now=store.now(store.card(number))
    assert now=='the video is finished and approved, so nobody is working on it. It can still be changed until it is posted'
    store.pause(True)
    assert store.now(store.card(number))==now
    today=Desk(store,None,None).today()
    assert 'In progress' not in today and 'Coming up\nIdea 1 · The signal · the video is finished · Tue 13 Jan' in today


def test_dropping_an_approved_video_asks_first(store,tmp_path):
    number=reach(store,'approved',tmp_path)
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    assert 'closed' in tap(store,'sure_close')
    assert store.card(number)['state']=='rejected' and not store.rows("SELECT 1 FROM jobs WHERE state='queued'") and decisions(store)[-1][3]=='reject'


def test_an_answer_to_a_question_from_before_the_approval_still_counts(store,tmp_path):
    """Tap Change words, tap Approve, and only then write what the words should be."""
    reach(store,'video_review',tmp_path)
    tap(store,'words')
    asked=store.row("SELECT message FROM outbox WHERE kind='ask'")['message']
    tap(store,'approve')
    assert store.reply(asked,'in Hindi')=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes a new video."
    assert store.claim().note=='in Hindi'


def test_an_answer_that_comes_while_somebody_works_is_saved(store,tmp_path):
    reach(store,'script_review',tmp_path)
    tap(store,'change')
    asked=store.row("SELECT message FROM outbox WHERE kind='ask'")['message']
    tap(store,'approve')
    store.claim()
    assert store.reply(asked,'funnier')=='Team: Saved. Your wish starts as soon as Maker is done with Idea 1.'


# Orders that say two things at once

@pytest.mark.parametrize('place,first,ends',[('approved','words','script'),('approved','change','video'),('video_review','words','script'),('script_review','change','script'),
    ('idea_review','change','script'),('idea_review','words','script'),('backlog','change','script'),('stuck video','words','script'),('filming','words','saved'),('dropped idea','change','script')])
def test_make_it_now_and_different(store,tmp_path,place,first,ends):
    """"Make the video of Idea 23 now in Hindi" was asked about and not done."""
    number=reach(store,place,tmp_path)
    before=store.row('SELECT max(id) AS n FROM jobs')['n']
    tell(store,'make Idea 1 now in Hindi',Wish('start',number,'make Idea 1 now'),Wish(first,number,'in Hindi'))
    assert outcome(store,number,before)==ends and notes(store)[-1].count('Maker makes')<=1
    if ends=='script':
        assert store.claim().note=='in Hindi' or 'in Hindi' in store.said(number)


def test_the_same_wish_twice_is_saved_once(store,tmp_path):
    number=reach(store,'filming',tmp_path)
    for _ in 'ab':
        tell(store,'Idea 1 in Hindi',Wish('words',number,'in Hindi'))
        assert notes(store)[-1]=='Team: Saved. Your wish starts as soon as Maker is done with Idea 1.'
    assert store.rows('SELECT note FROM later')==[dict(note='in Hindi')]


@pytest.mark.parametrize('go',['approve','start'])
def test_yes_and_a_wish_reaches_writer(store,tmp_path,go):
    number=reach(store,'idea_review',tmp_path)
    tell(store,'go ahead, and tell why it matters',Wish('change',number,'tell why it matters'),Wish(go,number,'go ahead'))
    assert store.card(number)['state']=='writing' and store.said(number)==['tell why it matters'] and 'Writer gets your wish too.' in notes(store)[-1]


def test_yes_and_a_wish_for_a_script_changes_the_script_first(store,tmp_path):
    number=reach(store,'script_review',tmp_path)
    tell(store,'good, but shorter',Wish('approve',number,'good'),Wish('change',number,'shorter'))
    assert store.claim().note=='shorter' and decisions(store)[-1][3]=='change'


def test_words_and_pictures_at_once_are_both_done(store,tmp_path):
    """The new words need a new video anyway, and Maker gets the wish for the pictures with it."""
    number=reach(store,'video_review',tmp_path)
    tell(store,'in Hindi and darker pictures',Wish('change',number,'darker pictures'),Wish('words',number,'in Hindi'))
    assert store.claim().note=='darker pictures\nin Hindi' and store.said(number)==['darker pictures\nin Hindi']


@pytest.mark.parametrize('others',[('approve',),('start',),('change',),('words','approve')])
def test_dropping_and_something_else_is_still_asked_about(store,tmp_path,others):
    number=reach(store,'idea_review',tmp_path)
    before=decisions(store)
    tell(store,'hm',Wish('reject',number,'hm'),*(Wish(do,number,'hm') for do in others))
    assert decisions(store)==before and notes(store)[-1]=='Team: Should I drop Idea 1, or go on with it? Nothing is done yet.'


# An approved idea that waits for a free day

def test_a_wish_for_a_waiting_idea_reaches_writer(store,tmp_path):
    number=reach(store,'backlog',tmp_path)
    tell(store,'make Idea 1 funny',Wish('change',number,'make Idea 1 funny'))
    assert notes(store)[-1]==('Writer: Got it. I will use that for the script of Idea 1, which is waiting for a slot: this week is full, so Writer starts on Sun 18 Jan. '
        'Write "start Idea 1 now" to begin at once.')
    assert store.said(number)==['make Idea 1 funny'] and store.card(number)['state']=='backlog'
    tell(store,'start it now, in Hindi',Wish('start',number,'start it now'),Wish('change',number,'in Hindi'))
    assert store.card(number)['state']=='writing' and store.said(number)==['make Idea 1 funny','in Hindi']
    assert notes(store)[-1]==('Team: On it. Writer starts the script of Idea 1 now. This week is full, so its day is Tue 20 Jan. No other idea had to move. '
        'Writer gets your wish too. Maker makes the video as soon as you approve the script.')


def test_a_waiting_idea_can_be_dropped(store,tmp_path):
    number=reach(store,'backlog',tmp_path)
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    assert store.card(number)['state']=='backlog' and 'closed' in tap(store,'sure_close') and store.card(number)['state']=='rejected'
    store.clock.now+=3*86400
    store.plan()
    assert store.card(number)['state']=='rejected' and not store.claim()


# Stuck ideas

def test_words_do_what_the_try_again_button_does(store,tmp_path):
    number=reach(store,'stuck video',tmp_path)
    tell(store,'try Idea 1 again',Wish('start',number,'try Idea 1 again'))
    assert notes(store)[-1]=="Maker: On it. I'm trying the video of Idea 1 again."
    assert store.claim().kind=='video' and not store.rows("SELECT 1 FROM buttons WHERE action IN ('retry','close') AND used IS NULL")


def test_a_wish_for_a_failed_change_goes_with_the_next_try(store,tmp_path):
    number=reach(store,'stuck new video',tmp_path)
    tell(store,'I mean more light',Wish('change',number,'I mean more light'))
    job=store.claim()
    assert (job.kind,job.previous['number'],job.note)==('video',1,'brighter\nI mean more light') and notes(store)[-1]=="Maker: On it. I'm trying the video of Idea 1 again, with your wish."


def test_other_words_for_a_failed_video_go_to_writer(store,tmp_path):
    number=reach(store,'stuck video',tmp_path)
    tell(store,'Idea 1 in Hindi',Wish('words',number,'in Hindi'))
    assert notes(store)[-1]=="Writer: On it. I'll send you Idea 1 script v2 to approve, and then Maker makes the video."
    assert finish(store).note=='in Hindi' and store.card(number)['state']=='script_review'


def test_a_wish_for_a_first_script_that_failed_reaches_writer(store,tmp_path):
    number=reach(store,'stuck script',tmp_path)
    tell(store,'simpler please',Wish('change',number,'simpler please'))
    assert store.claim().note=='' and store.said(number)==['simpler please']


@pytest.mark.parametrize('said,note',[('it is about the brain','it is about the brain\nmake one like'),
    ('use https://example.com/new','use https://example.com/new\nmake one like')])
def test_a_link_nobody_could_read_is_not_tried_again(store,said,note):
    """"Send the idea again in words" has to work with words."""
    number=store.new_card('A reel',note='make one like https://www.instagram.com/reel/abc/')
    store.fail(store.claim().id,"I can't watch a video from a link yet. Send the idea again in words",retry=False)
    tell(store,said,Wish('change',number,said))
    assert store.claim().note==note


def test_a_stuck_idea_with_new_words_is_planned_again(store):
    number=store.new_card('Cables',note='something about cables')
    job=store.claim()
    store.save_plan(number,job.note,dict(parts=['Cables']))
    store.fail(job.id,'None of the sources could be read',retry=False)
    tell(store,'the ones under the sea',Wish('change',number,'the ones under the sea'))
    assert store.plan_of(number) is None and store.claim().note=='the ones under the sea\nsomething about cables'


def test_trying_again_without_new_words_keeps_the_plan(store):
    number=store.new_card('Cables',note='something about cables')
    job=store.claim()
    store.save_plan(number,job.note,dict(parts=['Cables']))
    store.fail(job.id,'None of the sources could be read',retry=False)
    tell(store,'try again',Wish('start',number,'try again'))
    assert store.plan_of(number)['part']==1 and store.claim().note=='something about cables'


def test_a_new_wish_for_a_later_part_of_a_series_comes_after_it(store):
    """The plan is for the whole series, so one stuck part does not change it."""
    first=store.new_card('How AI works',note='a series')
    store.save_plan(first,'a series',dict(parts=['Lines','Bends']))
    with store.tx() as db:
        db.execute("UPDATE cards SET state='done'")
        db.execute("UPDATE jobs SET state='done'")
        store._part(db,store._plan_of(db,first),2)
    store.fail(store.claim().id,'It broke',retry=False)
    tell(store,'simpler',Wish('change',2,'simpler'))
    assert store.plan_of(2)['part']==2 and store.claim().note=='a series'
    assert [r['note'] for r in store.rows('SELECT note FROM later')]==['simpler']


def test_a_yes_to_closing_never_starts_the_work_again(store,tmp_path):
    number=reach(store,'stuck video',tmp_path)
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    tell(store,'yes',Wish('approve',number,'yes'))
    assert store.card(number)['state']=='stuck' and notes(store)[-1]=='Team: I asked whether to drop Idea 1. Tap the button if you want that, or write "go on with Idea 1".'
    assert 'closed' in tap(store,'sure_close')


# Dropping something somebody works on

def test_dropping_works_at_once_while_somebody_works(store,tmp_path):
    number=reach(store,'in line',tmp_path)
    job=store.claim()
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    assert store.row("SELECT text FROM outbox WHERE kind='confirm'")['text']=='close' and store.card(number)['state']=='making'
    row=store.next_message()
    assert 'Drop this idea? Maker stops working on it.' in Desk(store,None,None).render(row)['text']
    assert tap(store,'sure_close')=='Idea 1 closed.' and store.card(number)['state']=='rejected'
    clip=tmp_path/'clip.mp4'
    with pytest.raises(storage.Stopped):
        store.step(number,'animating scene 2')
    store.step(number)
    assert store.finish(job,Result('video','too late',file=clip,preview=clip)) is False
    store.fail(job.id,'x',retry=False)
    store.rest(job.id)
    assert store.card(number)['state']=='rejected' and store.claim() is None and store.latest(number,'video') is None


def test_the_question_about_dropping_ends_with_another_order(store,tmp_path):
    number=reach(store,'filming',tmp_path)
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    code=store.row("SELECT code FROM buttons WHERE action='sure_close'")['code']
    deliver(store)
    tell(store,'no, make it brighter',Wish('change',number,'make it brighter'))
    assert 'out of date' in store.press(code)[0] and store.card(number)['state']=='making'


def test_a_video_that_arrives_does_not_end_the_question_about_dropping(store,tmp_path):
    number=reach(store,'in line',tmp_path)
    job=store.claim()
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    clip=tmp_path/'clip.mp4'
    store.finish(job,Result('video','v',file=clip,preview=clip))
    assert tap(store,'sure_close')=='Idea 1 closed.' and store.card(number)['state']=='rejected' and decisions(store)[-1]==(1,'video',1,'reject','')


# Ideas that were dropped

def test_a_dropped_idea_comes_back_when_the_owner_wants_it(store,tmp_path):
    number=reach(store,'dropped idea',tmp_path)
    tell(store,'make Idea 1 after all',Wish('start',number,'make Idea 1 after all'))
    assert store.card(number)['state']=='writing' and notes(store)[-1].startswith('Team: You had dropped Idea 1, so I brought it back.\nTeam: Idea 1 v1: ')


def test_an_idea_dropped_after_the_message_stays_dropped(store,tmp_path):
    """The last word counts, and here it was the button."""
    number=reach(store,'idea_review',tmp_path)
    talk=hear(store,'go ahead with Idea 1')
    store.clock.now+=5
    tap(store,'reject')
    tap(store,'sure_reject')
    store.act(talk.id,[Wish('approve',number,'go ahead')])
    assert store.card(number)['state']=='rejected' and notes(store)[-1]=='Team: You dropped Idea 1 after you wrote that, so it stays closed. Write it again if you want it back.'


def test_a_part_of_a_series_with_a_new_card_is_not_opened_twice(store):
    first=store.new_card('How AI works',note='a series')
    store.save_plan(first,'a series',dict(parts=['Lines','Bends']))
    finish(store)
    tap(store,'reject')
    tap(store,'sure_reject')
    tell(store,'next part',Wish('next_part',first))
    tell(store,'bring Idea 1 back',Wish('start',first,'bring Idea 1 back'))
    assert notes(store)[-1]=='Team: Idea 2 took the place of Idea 1 in the series, so tell me what to do with Idea 2.' and store.card(first)['state']=='rejected'


def test_an_idea_that_comes_back_gets_a_day_nobody_else_has(store,tmp_path):
    number=reach(store,'dropped script',tmp_path)
    day=store.card(number)['slot']
    store.new_card('Another')
    finish(store)
    tap(store,'approve')
    assert store.card(2)['slot']==day
    tell(store,'Idea 1 shorter',Wish('change',number,'shorter'))
    assert store.card(number)['state']=='writing' and store.card(number)['slot'] not in (None,day)


def test_an_idea_dropped_before_it_was_found_is_searched_again(store):
    number=store.new_card('Cables',note='cables')
    store.fail(store.claim().id,'x',retry=False)
    tap(store,'close')
    tap(store,'sure_close')
    tell(store,'bring Idea 1 back',Wish('start',number,'bring Idea 1 back'))
    assert store.claim().note=='cables' and notes(store)[-1]=="Team: You had dropped Idea 1, so I brought it back.\nScout: On it. I'm trying Idea 1 again."


# A new version that arrives while the owner writes

def test_a_wish_written_while_the_new_version_arrived_is_done(store,tmp_path):
    """The owner writes "use Hindi" and one second later the finished video arrives. Nobody should have to say it again."""
    number=reach(store,'in line',tmp_path)
    job=store.claim()
    talk=hear(store,'use Hindi')
    clip=tmp_path/'clip.mp4'
    store.finish(job,Result('video','v',file=clip,preview=clip))
    deliver(store)
    store.act(talk.id,[Wish('words',number,'use Hindi')])
    assert store.card(number)['state']=='writing' and store.claim().note=='use Hindi'


# Several people at work

def test_each_worker_has_one_job_at_a_time_and_nobody_waits_for_another(store):
    """Maker needs up to 40 minutes for a video. Writer can write another script meanwhile."""
    lane=lambda kind:store.claim({(False,kind),(True,kind)})
    film=store.new_card('A',practice=True)
    for kind in ('idea','script'):
        store.finish(lane(kind),Result(kind,kind))
        tap(store,'approve')
    other=store.new_card('B',practice=True)
    store.finish(lane('idea'),Result('idea','B'))
    tap(store,'approve')
    video=lane('video')
    assert video.card['id']==film and lane('video') is None
    script=lane('script')
    assert script.card['id']==other
    third=store.new_card('C',practice=True)
    store.finish(lane('idea'),Result('idea','C'))
    tell(store,'start 3',Wish('start',third,'start 3'))
    assert lane('script') is None and store.now(store.card(third))=='the script is waiting to start, because Writer is still on Idea 2'
    assert notes(store)[-1]==('Team: Idea 3 v1: Approved. Writer is next. Writer is still on Idea 2 and starts this right after. '
        'Maker makes the video as soon as you approve the script.')
    store.finish(script,Result('script','B'))
    assert lane('script').card['id']==third and store.claim() is None


def test_everybody_has_a_line_of_work_of_their_own():
    workers=dict.fromkeys([(True,'idea'),(False,'idea'),'batch',(False,'script'),(False,'video'),(True,'post')])
    assert runner.lines(workers)=={'Scout':dict.fromkeys([(True,'idea'),(False,'idea'),'batch']),'Writer':{(False,'script'):None},'Maker':{(False,'video'):None},'Publisher':{(True,'post'):None}}


def test_writer_goes_on_while_maker_makes_a_video(store,tmp_path):
    """The running team, with a video that takes long."""
    film=reach(store,'in line',tmp_path)
    clip=tmp_path/'clip.mp4'
    busy,go_on,stop=threading.Event(),threading.Event(),threading.Event()
    def video(job):
        busy.set()
        assert go_on.wait(20)
        return Result('video','v',file=clip,preview=clip)
    words=lambda job:Result(job.kind,'words')
    threads,alive=app.start(store,{(False,'idea'):Worker(words,True),(False,'script'):Worker(words,True),(False,'video'):Worker(video,False)},None,lambda:'',stop)
    try:
        assert busy.wait(10)
        other=store.new_card('Cables')
        for state,next_ in (('idea_review','approve'),('script_review',None)):
            for _ in range(100):
                if store.card(other)['state']==state:
                    break
                stop.wait(.1)
            assert store.card(other)['state']==state and store.card(film)['state']=='making'
            if next_:
                tap(store,next_)
        assert alive()
    finally:
        go_on.set()
        stop.set()
        for thread in threads:
            thread.join(20)
    assert store.card(film)['state']=='video_review'


def test_a_worker_stops_when_the_owner_drops_the_idea(store,tmp_path):
    """Going on would cost requests for a video nobody wants."""
    number=reach(store,'in line',tmp_path)
    done=[]
    def video(job):
        store.step(number,'designing the video')
        tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
        tap(store,'sure_close')
        store.step(number,'animating scene 1')
        done.append(job)
    workers={(False,'video'):Worker(video,False)}
    assert runner.step(store,workers) is True and done==[]
    assert store.card(number)['state']=='rejected' and not store.rows("SELECT 1 FROM events WHERE what='failed'") and runner.step(store,workers) is False


def test_a_dropped_video_goes_on_from_where_it_was(store,tmp_path):
    number=reach(store,'filming',tmp_path)
    tell(store,'drop Idea 1',Wish('reject',number,'drop Idea 1'))
    tap(store,'sure_close')
    tell(store,'no, make it',Wish('start',number,'no, make it'))
    job=store.claim()
    assert (job.kind,job.number,job.note,job.previous)==('video',1,'',None) and notes(store)[-1]=="Team: You had dropped Idea 1, so I brought it back.\nMaker: On it. I'm trying the video of Idea 1 again."


def test_only_requests_for_this_video_count_as_lost(store,tmp_path):
    """Writer may use a request while one of Maker's never leaves the laptop."""
    artist=Artist(None,None,store)
    artist.card,artist.folder=1,tmp_path
    for card,lost in ((2,0),(1,1)):
        def send():
            store.spend('video',card)
            raise Resting
        with pytest.raises(Resting):
            artist.once('ask-design',send)
        assert artist.used()==lost


def test_a_new_video_gets_what_the_owner_said_about_the_old_pictures(store,tmp_path):
    number=reach(store,'video_review',tmp_path)
    change(store,'show the numbers in the captions')
    tell(store,'in Hindi',Wish('words',number,'in Hindi'))
    artist=Artist(None,None,store)
    artist.card=number
    assert artist.wish()['wish']['said_later']==['show the numbers in the captions','in Hindi']


def test_work_that_waits_for_the_allowance_says_when_it_starts(store,tmp_path):
    reach(store,'script_review',tmp_path)
    store.full(store.clock()+7200)
    assert re.fullmatch(r'Approved\. Maker is next\. The ChatGPT allowance is used up, so it starts by itself on \w+day at \d\d:\d\d\.',tap(store,'approve'))
