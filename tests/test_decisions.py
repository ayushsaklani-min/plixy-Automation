import pytest
from crew.store import Result,Store
from test_store import work


def newest(store):
    return store.row('SELECT max(id) AS id FROM versions')['id']


def tap(store,action,version=None):
    """Tap the newest button with this action."""
    row=store.row('SELECT * FROM buttons WHERE action=? AND version IS ? ORDER BY rowid DESC LIMIT 1',
                  action,version or newest(store))
    return store.press(row['code'])


def ask(store,message=900):
    """Tap Change and pretend Telegram delivered the prompt."""
    tap(store,'change')
    store.sent(store.row("SELECT * FROM outbox WHERE kind='ask' ORDER BY id DESC LIMIT 1")['id'],message)


@pytest.fixture
def number(store):
    number=store.new_card('The signal',practice=True)
    work(store,'An idea')
    return number


def to_video(store,clip):
    tap(store,'approve')
    work(store,'A script')
    tap(store,'approve')
    work(store,'A video',file=clip,preview=clip)


def test_the_whole_line(store,number,clip):
    to_video(store,clip)
    assert store.card(number)['state']=='video_review'
    tap(store,'approve')
    assert work(store,'A post plan').source['body']=='A video'
    text,clear=tap(store,'approve')
    assert 'confirm' in text and not clear and store.card(number)['state']=='post_review'
    text,clear=tap(store,'sure_approve')
    assert 'Practice complete' in text and clear and store.card(number)['state']=='done'
    assert [d['action'] for d in store.rows('SELECT * FROM decisions')]==['approve']*4
    assert 'nothing was posted' in store.rows('SELECT * FROM outbox')[-1]['text']
    assert store.claim() is None


def test_change_makes_a_new_version_and_retires_the_old_buttons(store,number):
    ask(store)
    assert store.card(number)['state']=='idea_review'
    assert store.reply(901,'hello') is None
    assert 'Scout' in store.reply(900,'  Make it darker ')
    job=work(store,'A darker idea')
    assert (job.note,job.number,job.previous['body'])==('Make it darker',2,'An idea')
    assert 'already sent back' in tap(store,'approve',version=1)[0]
    assert store.reply(900,'And shorter')=="Scout: On it. I'll send you Idea 1 v3 to check."    # A second answer to the same question counts too.
    job=work(store,'A dark, short idea')
    assert (job.note,job.number)==('And shorter',3) and 'already sent back' in tap(store,'approve',version=2)[0]
    assert store.card(number)['state']=='idea_review' and 'Writer is next' in tap(store,'approve',version=3)[0]


def test_the_owner_can_approve_after_opening_change(store,number):
    ask(store)
    assert 'Writer is next' in tap(store,'approve')[0]


@pytest.mark.parametrize('note',['','   ','x'*1001])
def test_unusable_notes_change_nothing(store,number,note):
    ask(store)
    assert '1,000' in store.reply(900,note)
    assert store.card(number)['state']=='idea_review'


def test_a_second_tap_reports_the_first(store,number):
    tap(store,'approve')
    assert 'already approved' in tap(store,'approve')[0]
    assert len(store.rows('SELECT * FROM decisions'))==1
    assert len(store.rows("SELECT * FROM jobs WHERE kind='script'"))==1


def test_reject_needs_a_second_tap(store,number):
    assert 'confirm' in tap(store,'reject')[0]
    assert store.card(number)['state']=='idea_review'
    assert 'rejected' in tap(store,'sure_reject')[0]
    assert store.card(number)['state']=='rejected' and store.claim() is None


def test_an_old_confirmation_cannot_reject_a_new_version(store,number):
    tap(store,'reject')
    ask(store)
    store.reply(900,'Shorter')
    work(store,'Shorter idea')
    tap(store,'sure_reject',version=1)
    assert store.card(number)['state']=='idea_review'


def test_unknown_button(store):
    assert 'do not recognise' in store.press('nope')[0]


def test_file_changed_before_approval_is_not_approved(store,number,clip):
    to_video(store,clip)
    clip.write_bytes(b'someone else')
    assert 'changed' in tap(store,'approve')[0]
    assert store.card(number)['state']=='making'
    assert not store.rows("SELECT * FROM decisions JOIN versions ON versions.id=version WHERE kind='video'")
    assert 'out of date' in tap(store,'approve')[0]


@pytest.mark.parametrize('damage',[lambda p:p.write_bytes(b'edited'),lambda p:p.unlink()])
def test_file_changed_after_approval_returns_to_review(store,number,clip,damage):
    to_video(store,clip)
    tap(store,'approve')
    damage(clip)
    assert store.claim() is None
    assert store.card(number)['state']=='making'
    clip.write_bytes(b'new picture')
    assert work(store,'A new video',file=clip,preview=clip).number==2
    assert store.card(number)['state']=='video_review'


def test_post_approval_checks_the_video_again(store,number,clip):
    to_video(store,clip)
    tap(store,'approve')
    work(store,'A post plan')
    tap(store,'approve')
    clip.write_bytes(b'swapped')
    assert 'changed' in tap(store,'sure_approve')[0]
    assert store.card(number)['state']=='making'


def test_try_again(store):
    number=store.new_card('A')
    store.fail(store.claim().id,'Disk full',retry=False)
    code=store.row("SELECT code FROM buttons WHERE action='retry'")['code']
    assert store.press(code)==('Trying again.',True)
    assert store.card(number)['state']=='thinking' and store.card(number)['reason'] is None
    assert 'out of date' in store.press(code)[0]
    work(store)
    assert store.card(number)['state']=='idea_review'


def test_fast_cards_expire_and_slow_cards_do_not(store,clock):
    fast,slow=store.new_card('Fast',lane='fast'),store.new_card('Slow')
    work(store)
    clock.now+=48*3600-1
    store.expire()
    assert store.card(fast)['state']=='idea_review'
    clock.now+=1
    store.expire()
    store.expire()
    assert store.card(fast)['state']=='expired' and store.card(slow)['state']=='thinking'
    assert len(store.rows("SELECT * FROM outbox WHERE kind='note'"))==1
    assert 'expired' in tap(store,'approve',version=1)[0]


def test_approving_a_fast_idea_starts_the_24_hour_clock(store,clock):
    number=store.new_card('Fast',lane='fast',practice=True)
    work(store)
    tap(store,'approve')
    assert store.card(number)['deadline']==clock.now+24*3600


def test_work_that_finishes_after_expiry_is_discarded(store,clock):
    number=store.new_card('Fast',lane='fast')
    job=store.claim()
    clock.now+=49*3600
    store.expire()
    assert store.finish(job,Result('idea','Too late')) is False
    assert store.card(number)['state']=='expired'


def test_pause_stops_work_but_keeps_decisions(store,number):
    store.pause(True)
    assert 'Approved' in tap(store,'approve')[0]
    assert store.paused() and store.claim() is None
    store.pause(False)
    assert store.claim().kind=='script'


def test_messages_wait_in_order_and_outdated_ones_are_skipped(store,number):
    first=store.next_message()
    assert first['kind']=='review' and [a for a,_ in first['buttons']]==['approve','change','reject']
    assert store.next_message()['id']==first['id']
    tap(store,'approve')
    assert store.next_message() is None


def test_show_sends_the_same_working_buttons_again(store,number):
    first=store.next_message()
    store.sent(first['id'],1)
    assert store.show(number)
    assert store.next_message()['buttons']==first['buttons']
    tap(store,'approve')
    assert not store.show(number) and not store.show(99)


def test_everything_survives_a_restart(store,number,clock):
    again=Store(store.path,clock)
    assert 'Writer is next' in tap(again,'approve')[0]
    assert again.claim().kind=='script'


def test_a_remade_video_keeps_what_the_owner_asked_for(store,number,clip):
    to_video(store,clip)
    ask(store)
    store.reply(900,'Make it blue')
    work(store,'A blue video',file=clip,preview=clip)
    clip.write_bytes(b'someone else')
    tap(store,'approve')
    job=store.claim()
    assert (job.number,job.note,job.previous['number'])==(3,'Make it blue',1)


def test_a_file_that_keeps_changing_is_made_again_only_once(store,number,clip):
    to_video(store,clip)
    clip.write_bytes(b'changed')
    assert 'new version is on its way' in tap(store,'approve')[0]
    job=store.claim()
    assert job.again['number']==1 and store.finish(job,Result('video','A video',file=clip,preview=clip))
    clip.write_bytes(b'changed again')
    assert 'stuck' in tap(store,'approve')[0]
    card=store.card(number)
    assert (card['state'],card['reason'])==('stuck','The video file changed or went missing twice') and store.claim() is None
    button=store.row("SELECT code FROM buttons WHERE action='retry' AND used IS NULL")
    store.press(button['code'])
    assert store.claim().again['number']==2


def test_files_are_never_read_while_the_database_is_locked(store,number,clip,monkeypatch):
    import sqlite3
    from crew import store as storage
    real,free=storage.intact,[]
    def intact(version):
        other=sqlite3.connect(store.path,timeout=0,isolation_level=None)
        other.execute('BEGIN IMMEDIATE')    # Fails if anyone holds the database.
        other.execute('ROLLBACK')
        other.close()
        free.append(version['id'])
        return real(version)
    monkeypatch.setattr(storage,'intact',intact)
    to_video(store,clip)
    while row:=store.next_message():store.sent(row['id'],row['id'])
    tap(store,'approve')
    assert store.claim().kind=='post' and len(free)>=3


def test_words_change_the_script_and_need_a_new_approval(store,number,clip):
    to_video(store,clip)
    tap(store,'words')
    store.sent(store.row("SELECT * FROM outbox WHERE kind='ask' ORDER BY id DESC LIMIT 1")['id'],900)
    assert 'Writer' in store.reply(900,'Say it is not her real name')
    job=store.claim()
    assert (job.kind,job.note,job.previous['body'],job.number)==('script','Say it is not her real name','A script',2)
    store.finish(job,Result('script','A better script'))
    assert store.claim() is None and 'already sent back to Writer' in tap(store,'approve',version=3)[0]
    tap(store,'approve')
    job=store.claim()
    assert (job.kind,job.number,job.previous,job.source['body'])==('video',2,None,'A better script')
