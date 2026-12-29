"""What the owner asks for while somebody is working is kept and done afterwards."""
import sqlite3
import pytest
from crew import store as storage
from crew.desk import Desk
from crew.store import Result,Store,Wish
from test_store import work
from test_talk import approve,decisions,deliver,notes,tell


def waiting(store):
    return [(r['card'],r['action'],r['note'],r['state']) for r in store.rows('SELECT * FROM later ORDER BY id')]


def filming(store,tmp_path):
    """Maker is busy with the video of a card. Returns its number, the job and the finished files."""
    number=store.new_card('The signal')
    work(store)
    with store.tx() as db:
        db.execute("UPDATE cards SET state='writing'")
        store._queue(db,number,'script')
        version=store._latest(db,number,'idea')
        db.execute("INSERT INTO decisions(version,action,note,fingerprint,at) VALUES(?,'approve','',?,0)",(version['id'],version['fingerprint']))
    work(store,'A script')
    tell(store,'go',approve(number))
    clip=tmp_path/'clip.mp4'
    clip.write_bytes(b'film')
    return number,store.claim(),dict(file=clip,preview=clip)


def test_other_words_during_the_video_go_to_writer_when_it_is_done(store,tmp_path):
    """"Idea 23 use hindi audio" was thrown away, because Maker was busy."""
    number,job,files=filming(store,tmp_path)
    tell(store,'Idea 1 use hindi audio',Wish('words',number,'use hindi audio'))
    assert notes(store)[-1]=='Team: Saved. Your wish starts as soon as Maker is done with Idea 1.'
    assert waiting(store)==[(number,'words','use hindi audio','waiting')] and store.card(number)['state']=='making'
    assert store.finish(job,Result('video','40 seconds',**files))
    assert decisions(store)[-1]==(1,'video',1,'words','use hindi audio') and store.card(number)['state']=='writing'
    assert waiting(store)[0][3]=='done'
    after=store.claim()
    assert (after.kind,after.note,after.previous['number'])==('script','use hindi audio',1)
    assert notes(store)[-1]=="Maker: Idea 1 video v1 is done. You wanted something else meanwhile, so that starts now: “use hindi audio”. I'll send you Idea 1 script v2 to approve."


def test_the_finished_video_can_still_be_watched_but_not_approved(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    tell(store,'brighter',Wish('change',number,'brighter'))
    deliver(store)
    store.finish(job,Result('video','40 seconds',**files))
    store.sent(store.next_message()['id'],500)
    row=store.next_message()
    assert (row['kind'],row['version']['number'],row['buttons'])==('look',1,[])
    shown=Desk(store,None,None).render(row)
    assert shown['video']==str(files['preview']) and 'Video v1, only to look at' in shown['text'] and '40 seconds' in shown['text'] and not shown['buttons']
    deliver(store)
    assert not store.rows("SELECT 1 FROM outbox WHERE kind='review' AND version=? AND state!='skipped'",row['version']['id'])
    again=store.claim()
    assert (again.kind,again.number,again.note)==('video',2,'brighter')
    assert store.taste()==['brighter']


def test_several_saved_wishes_become_one_change(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    tell(store,'brighter',Wish('change',number,'brighter'))
    tell(store,'in hindi',Wish('words',number,'in hindi'))
    store.finish(job,Result('video','40 seconds',**files))
    assert decisions(store)[-1]==(1,'video',1,'words','brighter\nin hindi') and store.claim().kind=='script' and store.claim() is None
    assert store.said(number)==store.said(number,who='owner')==['brighter\nin hindi'] and store.said(number,who='manager')==[]


@pytest.mark.parametrize('do',['change','words'])
def test_a_wish_for_a_script_or_idea_in_work_is_saved_too(store,do):
    number=store.new_card('The signal')
    job=store.claim()
    tell(store,'darker',Wish(do,number,'darker'))
    assert notes(store)[-1]=='Team: Saved. Your wish starts as soon as Scout is done with Idea 1.'
    store.finish(job,Result('idea','An idea'))
    after=store.claim()
    assert (after.kind,after.number,after.note)==('idea',2,'darker') and decisions(store)==[(1,'idea',1,'change','darker')]
    assert not store.rows("SELECT 1 FROM outbox WHERE kind='look'")


def drop(store):
    return store.row("SELECT code FROM buttons WHERE action IN ('sure_close','sure_reject') ORDER BY rowid DESC")['code']


def test_dropping_is_asked_about_at_once_and_still_counts_when_the_work_is_done(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    before=decisions(store)
    tell(store,'drop it',Wish('reject',number,'drop it'))
    assert store.row('SELECT kind FROM outbox ORDER BY id DESC')['kind']=='confirm' and not waiting(store)
    assert store.finish(job,Result('video','40 seconds',**files))
    assert store.card(number)['state']=='video_review' and decisions(store)==before
    store.press(drop(store))
    assert store.card(number)['state']=='rejected' and decisions(store)[-1][:4]==(1,'video',1,'reject') and store.claim() is None


def test_the_last_word_counts_when_a_card_should_go_and_then_stay(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    tell(store,'drop it',Wish('reject',number,'drop it'))
    tell(store,'no, make it brighter',Wish('change',number,'no, make it brighter'))
    assert 'out of date' in store.press(drop(store))[0] and store.card(number)['state']=='making'
    store.finish(job,Result('video','40 seconds',**files))
    assert store.claim().note=='no, make it brighter'


def test_a_saved_wish_waits_for_the_end_of_a_pause_and_of_a_failure(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    store.finish(job,Result('video','40 seconds',**files))
    tell(store,'calmer',Wish('change',number,'calmer'))
    job=store.claim()
    tell(store,'brighter',Wish('change',number,'brighter'))
    store.fail(job.id,'The browser stopped',retry=False)
    assert store.card(number)['state']=='stuck' and waiting(store)[0][3]=='waiting'
    store.press(store.row("SELECT code FROM buttons WHERE action='retry'")['code'])
    store.pause(True)
    tell(store,'and louder',Wish('change',number,'and louder'))
    assert notes(store)[-1]=="Maker: Got it. I'll use that for the video of Idea 1. The team is paused, so it starts when you write Resume."
    store.pause(False)
    assert store.claim().note=='calmer\nbrighter\nand louder' and waiting(store)[0][3]=='done'


def test_a_wish_for_the_video_is_not_lost_when_other_words_come_first(store,tmp_path):
    """After a failure the approved script can be changed again. Maker still hears what was meant for the video."""
    number,job,files=filming(store,tmp_path)
    tell(store,'brighter',Wish('change',number,'brighter'))
    store.fail(job.id,'The browser stopped',retry=False)
    store.press(store.row("SELECT code FROM buttons WHERE action='retry'")['code'])
    tell(store,'more mysterious',Wish('words',number,'more mysterious'))
    work(store,'A darker script')
    assert store.card(number)['state']=='script_review' and waiting(store)[0][3]=='done'
    tell(store,'go',approve(number))
    assert store.finish(store.claim(),Result('video','40 seconds',**files))
    assert store.card(number)['state']=='video_review' and store.said(number,pictures=True)==['brighter\nmore mysterious']


def test_a_saved_wish_also_starts_when_the_work_changed_nothing(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    store.finish(job,Result('video','40 seconds',**files))
    tell(store,'longer',Wish('change',number,'longer'))
    job=store.claim()
    tell(store,'brighter',Wish('change',number,'brighter'))
    store.decline(job,'Maker cannot change approved words.')
    assert store.claim().note=='brighter' and not store.rows("SELECT 1 FROM outbox WHERE kind='look'")


def test_an_approval_is_never_saved(store,tmp_path):
    """Nobody can approve what they have not seen."""
    number,job,files=filming(store,tmp_path)
    tell(store,'good, go ahead',approve(number))
    assert not waiting(store) and notes(store)[-1]=='Team: Maker is still working on Idea 1. Tell me again when the new version arrives.'
    store.finish(job,Result('video','40 seconds',**files))
    assert store.card(number)['state']=='video_review'


def test_atlas_knows_what_is_saved(store,tmp_path):
    number,job,files=filming(store,tmp_path)
    assert 'saved' not in store.case((number,))['cards'][0]
    tell(store,'brighter',Wish('change',number,'brighter'))
    assert store.case((number,))['cards'][0]['saved']==['brighter']
    store.hear('did you save it?',99)
    assert next(c for c in store.view(store.next_talk())['cards'] if c['card']==number)['saved']==['brighter']


def test_an_older_database_can_save_wishes(tmp_path,monkeypatch):
    path=tmp_path/'crew.sqlite'
    with monkeypatch.context() as old:
        old.setattr(storage,'LANGUAGE_UPGRADE','')
        old.setattr(storage,'ALWAYS_UPGRADE','')
        old.setattr(storage,'SOUND_UPGRADE','')
        old.setattr(storage,'DOOR_UPGRADE','')
        Store(path).new_card('Old')
        db=sqlite3.connect(path)
        assert db.execute('PRAGMA user_version').fetchone()[0]==8
        db.close()
    new=Store(path)
    assert new.row('PRAGMA user_version')['user_version']==storage.VERSION and new.card(1)['language'] is None and not waiting(new)
