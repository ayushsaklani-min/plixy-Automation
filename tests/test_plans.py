import json
import sqlite3
import pytest
from crew import chat,store as storage
from crew.runner import WorkerError
from crew.store import Result,Store,Talk,Wish
from test_decisions import tap
from test_store import work

PLAN=dict(want='How AI works',kind='Lesson',must=['starts with a line'],must_not=['news'],where=['web'],searches=['linear equation'],
          parts=['A straight line','Being wrong','Learning','Deep learning'],look='Moving graph',tone='Simple',fast=False)


def planned(store,**change):
    number=store.new_card('How AI works',note='explain ai')
    store.save_plan(number,'explain ai',PLAN|change)
    return number


def test_an_old_database_gets_plans_and_keeps_its_cards(tmp_path,monkeypatch):
    path=tmp_path/'crew.sqlite'
    with monkeypatch.context() as old:
        old.setattr(storage,'PLAN_UPGRADE','')
        old.setattr(storage,'LENGTH_UPGRADE','')
        old.setattr(storage,'FULL_UPGRADE','')
        old.setattr(storage,'LANGUAGE_UPGRADE','')
        old.setattr(storage,'ALWAYS_UPGRADE','')
        old.setattr(storage,'SOUND_UPGRADE','')
        old.setattr(storage,'DOOR_UPGRADE','')
        before=Store(path)
        before.rows('PRAGMA user_version')
        db=sqlite3.connect(path)
        assert db.execute('PRAGMA user_version').fetchone()[0]==5
        db.execute("INSERT INTO cards(title,series,lane,practice,state) VALUES('Old','Unexplained','slow',0,'idea_review')")
        db.commit()
        db.close()
    new=Store(path)
    assert new.row('PRAGMA user_version')['user_version']==storage.VERSION
    assert (new.card(1)['title'],new.card(1)['state'],new.card(1)['series'])==('Old','idea_review','Unexplained') and new.plan_of(1) is None


def test_a_plan_is_saved_and_read_back(store):
    plan=store.plan_of(planned(store))
    assert {key:plan[key] for key in PLAN}==PLAN and (plan['wish'],plan['state'],plan['part'],plan['earlier'])==('explain ai','active',1,[])


def test_two_open_cards_cannot_be_the_same_part(store):
    first=planned(store)
    second=store.new_card('Copy')
    join=lambda:store.rows('UPDATE cards SET plan=1,part=1 WHERE id=?',second)
    with pytest.raises(sqlite3.IntegrityError):
        join()
    store.rows("UPDATE cards SET state='rejected' WHERE id=?",first)
    join()
    assert store.plan_of(second)['part']==1


def test_changing_the_parts_keeps_the_names_of_other_cards(store):
    planned(store)
    second=store.new_card('Being wrong')
    store.rows('UPDATE cards SET plan=1,part=2 WHERE id=?',second)
    store.change_parts(second,['x','y','z'])
    assert store.plan_of(second)['parts']==['A straight line','y','z']
    store.change_parts(1,['x'])
    assert store.plan_of(1)['parts']==['x','y']


def test_a_part_knows_the_approved_words_of_the_earlier_ones(store):
    planned(store)
    work(store)
    tap(store,'approve')
    job=store.claim()
    store.finish(job,Result('script','Script',data=json.dumps(dict(beats=[dict(say='A taxi costs 3.'),dict(say='Then 2 each.')]))))
    second=store.new_card('Being wrong')
    store.rows('UPDATE cards SET plan=1,part=2 WHERE id=?',second)
    assert store.plan_of(second)['earlier']==[]
    tap(store,'approve')
    assert store.plan_of(second)['earlier']==[dict(part=1,title='A straight line',say='A taxi costs 3. Then 2 each.')]


# One part after the other

CAN={(False,kind) for kind in ('idea','script','video')}    # Posting comes later, so nobody takes that work yet.


def through(store,number,*bodies):
    """Finish and approve these steps of a card. Nobody else has work meanwhile."""
    for body in bodies:
        job=store.claim(CAN)
        assert job.card['id']==number
        data=json.dumps(dict(beats=[dict(say=body)])) if job.kind=='script' else ''
        assert store.finish(job,Result(job.kind,body,data=data))
        tap(store,'approve')


def cards(store):
    return [(c['plan'],c['part'],c['state']) for c in store.rows('SELECT * FROM cards ORDER BY id')]


def finished(store,**change):
    number=planned(store,**change)
    through(store,number,'An idea','A script','A video')
    return number


def tell(store,*wishes):
    talk=(store.hear('x',store.row('SELECT count(*) AS n FROM talk')['n']+500),store.next_talk())[1]
    store.act(talk.id,wishes)
    return store.rows("SELECT text FROM outbox WHERE kind='note' ORDER BY id")[-1]['text']


def test_the_next_part_starts_when_the_video_is_approved(store):
    number=planned(store)
    through(store,number,'An idea','A script')
    work(store,'A video')
    tap(store,'approve')
    assert store.rows("SELECT text FROM outbox WHERE kind='note'")[-1]['text'].endswith('You can still ask for changes. Scout is preparing part 2 of 4: Being wrong.')
    assert cards(store)==[(1,1,'planning'),(1,2,'thinking')] and store.card(2)['title']=='Being wrong'
    assert store.plan_of(2)['earlier']==[dict(part=1,title='A straight line',say='A script')]


def test_only_an_approved_video_starts_the_next_part(store):
    through(store,planned(store),'An idea','A script')
    assert len(cards(store))==1


def test_approving_twice_makes_one_part(store):
    finished(store)
    tap(store,'approve')
    with store.tx() as db:
        assert store._next_part(db,store._card(db,1)) is None
    assert len(cards(store))==2


def test_nothing_follows_the_last_part_or_a_single_video(store):
    finished(store,parts=['Only one'])
    assert len(cards(store))==1


def test_a_card_without_a_plan_has_no_next_part(store):
    through(store,store.new_card('Plain'),'An idea','A script','A video')
    assert len(cards(store))==1


def test_stop_keeps_what_is_there(store):
    number=planned(store)
    through(store,number,'An idea','A script')
    assert 'no new part' in tell(store,Wish('stop_series',number))
    through(store,number,'A video')
    assert cards(store)==[(1,1,'planning')]


def test_next_part_goes_on_after_a_stop(store):
    number=planned(store)
    through(store,number,'An idea','A script')
    tell(store,Wish('stop_series',number))
    through(store,number,'A video')
    assert 'part 2 of 4: Being wrong' in tell(store,Wish('next_part',number))
    assert cards(store)[1]==(1,2,'thinking') and store.plan_of(number)['state']=='active'


def test_next_part_waits_for_the_one_before(store):
    number=planned(store)
    work(store,'An idea')
    words=tell(store,Wish('next_part',number))
    assert len(cards(store))==1 and 'Idea 1' in words and 'waiting for your OK' in words


def test_a_dropped_part_is_made_again_only_when_asked(store):
    finished(store)
    store.finish(store.claim(CAN),Result('idea','Second idea'))
    tap(store,'reject')
    words,_=store.press(store.row("SELECT code FROM buttons WHERE action='sure_reject' ORDER BY rowid DESC")['code'])
    assert 'next part' in words and len(cards(store))==2
    tell(store,Wish('next_part',1))
    assert cards(store)[2]==(1,2,'thinking')


def test_all_parts_done_says_so(store):
    finished(store,parts=['a','b'])
    through(store,2,'An idea','A script','A video')
    assert 'All 2 parts' in tell(store,Wish('next_part',2))


def test_series_wishes_about_an_ordinary_card(store):
    number=store.new_card('Plain')
    assert 'not part of a series' in tell(store,Wish('stop_series',number)) and 'not part of a series' in tell(store,Wish('next_part',number))
    assert 'There is no Idea 9' in tell(store,Wish('next_part',9))


def test_an_approved_part_waits_for_a_free_slot_like_any_card(store):
    finished(store)
    before=store.card(1)['slot']
    through(store,2,'Second idea')
    card=store.card(2)
    assert card['slot']!=before and card['state'] in ('backlog','writing')


@pytest.mark.parametrize('do',['stop_series','next_part'])
def test_chat_knows_the_series_wishes(do):
    talk=Talk(1,'go on with the ai series',9,None,('go on with the ai series',),(9,))
    found,=chat.check(dict(wishes=[dict(do=do,card=3,said='',ask='')]),talk)
    assert (found.do,found.card)==(do,3) and do in chat.WISHES
    with pytest.raises(WorkerError):
        chat.check(dict(wishes=[dict(do=do,card=None,said='',ask='')]),talk)


def test_chatgpt_and_the_owner_see_the_parts(store):
    from crew.desk import Desk
    number=planned(store)
    talk=(store.hear('hi',5),store.next_talk())[1]
    card,=store.view(talk)['cards']
    assert card['part']=='1 of 4'
    assert 'part 1 of 4' in Desk(store,None,None).today()
    assert store.case((number,))['cards'][0]['series_parts']==PLAN['parts']
