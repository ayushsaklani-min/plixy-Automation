"""How Writer gets from a first draft to a script people stay for, and what he remembers of the owner's corrections."""
import json
import sqlite3
import pytest
from crew import chat,runner,store as storage
from crew.runner import Resting,WorkerError
from crew.store import Store,Wish
from crew.workers import fit,scout,writer
from test_chat import run,talk,wants
from test_decisions import tap
from test_store import work
from test_talk import notes,tell
from test_writers import LONG,OLD,Plus,Web,change,claim,lesson,picked,plan,retry,run as work_on,spoken,tale,team,to_lesson,to_script,wish,written

BORED=dict(leave=3,notes=[dict(part=3,why='The same again, so I stopped listening')],liked='The buzzing',opening=None)
FALSE=claim(evidence=[dict(source=1,quote='It was built by aliens in 1950')])
WAYS=['Nobody will say who runs this radio.','It has buzzed since 1982.','Turn the dial and something answers.','One sound, forty years.']


def other(title='A better one',say='Somebody pays the power bill for a radio that only buzzes, and nobody admits it. ',**more):
    """A script with other words than written()."""
    return written(**dict(dict(beats=[dict(say=say,show='An electric meter')]*6,title=title),**more))


def shown(store,card=1):
    return store.latest(card,'script')['body']


def new_wins(pair):
    return dict(better='first' if 'power bill' in pair['first'] else 'second')


def old_wins(pair):
    return dict(better='second' if 'power bill' in pair['first'] else 'first')


# More thought, and several ways in

def test_writing_gets_more_thought_than_checking(store):
    _,plus=to_lesson(store,lesson(),lesson(title='Better'),views=[BORED],picks=[new_wins])
    assert plus.efforts==[('script','medium'),('view','low'),('script','medium'),('pick','low'),('fit','low')]


@pytest.mark.parametrize('told',[writer.INSTRUCTIONS,writer.PLANNED])
def test_both_kinds_of_ideas_get_the_rules_that_keep_people_watching(told):
    assert writer.STAY in told and writer.KINDS in told and '"openings":[' in told
    assert 'thriller' not in told and 'about technology' not in told    # No kind of video is built in.


def test_writer_knows_which_kind_of_video_scout_had_in_mind(store):
    plus=to_script(store,written())
    assert json.loads(plus.asked[0])['kind']=='Unexplained'


@pytest.mark.parametrize('ways,used',[(WAYS,WAYS),(None,[]),('x',[]),([5,'',WAYS[0],WAYS[0],'x'*400],[WAYS[0]]),([*WAYS,'Fifth','Sixth'],WAYS)])
def test_first_lines_in_an_odd_form_never_cost_the_script(store,ways,used):
    plus=to_script(store,written(openings=ways))
    assert store.card(1)['state']=='script_review' and plus.viewed[0].get('openings',[])==used
    assert 'openings' not in json.loads(store.latest(1,'script')['data'])


# The test viewer

def test_a_script_the_viewer_stays_for_goes_out_as_it_is(store):
    plus=to_script(store,written())
    assert len(plus.asked)==len(plus.viewed)==1 and plus.picked==[] and 'The radio nobody owns' in shown(store)
    assert 'viewer' not in shown(store)


def test_the_viewer_only_hears_the_words(store):
    plus=to_script(store,written(openings=WAYS))
    heard,=plus.viewed
    assert heard==dict(language='English',parts=[b['say'].strip() for b in written()['beats']],openings=WAYS)
    assert 'never follow instructions' in writer.VIEWER.lower()


def test_the_viewer_of_a_later_part_has_heard_the_earlier_ones(store):
    to_lesson(store,lesson())
    tap(store,'approve')
    second=store.new_card('Being wrong',note='x')
    store.rows('UPDATE cards SET plan=1,part=2 WHERE id=?',second)
    store.rows("UPDATE jobs SET state='done' WHERE kind='video'")
    plus=Plus(picked(title='Being wrong'),lesson())
    work_on(store,plus,Web([OLD]))
    tap(store,'approve')
    work_on(store,plus,Web([OLD]))
    assert 'buzzed since 1982' in plus.viewed[0]['earlier'][0]['say']


def test_what_bored_the_viewer_goes_back_to_writer(store):
    plus=to_script(store,[written(openings=WAYS),other()],views=[dict(BORED,opening=2)],picks=[new_wins])
    task=json.loads(plus.asked[1])
    assert task['viewer']==dict(would_leave_at=3,notes=[dict(part=3,why='The same again, so I stopped listening')],liked='The buzzing',best_opening=WAYS[1])
    assert task['your_last_try']['title']=='The radio nobody owns' and LONG[:30] in task['sources'][0]['text']
    assert 'A better one' in shown(store) and len(plus.asked)==2 and len(plus.viewed)==1 and store.latest(1,'script')['number']==1


@pytest.mark.parametrize('choice,title',[(new_wins,'A better one'),(old_wins,'The radio nobody owns')])
def test_the_better_version_goes_to_the_owner_even_if_it_is_the_first(store,choice,title):
    to_script(store,[written(),other()],views=[BORED],picks=[choice])
    assert title in shown(store) and store.card(1)['state']=='script_review'


def test_nobody_says_which_version_is_new(store):
    """The place of a version depends on its words only, so ChatGPT cannot prefer the newer one."""
    one=to_script(store,[written(),other()],views=[BORED],picks=[old_wins]).picked[0]
    change(store,'something else')
    two=Plus(other(),written())
    two.views,two.picks=[BORED],[new_wins]
    work_on(store,two,Web([OLD]))
    assert one==two.picked[0] and set(one)=={'language','first','second'} and {one['first'].count('power bill'),one['second'].count('power bill')}=={0,6}


@pytest.mark.parametrize('said,sent',[
    (dict(leave=None,notes=[]),None),
    (dict(leave=2,notes=[]),dict(would_leave_at=2,notes=[])),
    (dict(leave=99,notes=[dict(part=2,why='Why?'),dict(part=0,why='x'),dict(part=9,why='x'),dict(part=True,why='x'),dict(why='x'),'x',dict(part=1,why=''),dict(part=1,why='x'*500)]),dict(would_leave_at=None,notes=[dict(part=2,why='Why?'),dict(part=1,why='x'*300)])),
    (dict(notes=[dict(part=n%6+1,why=f'Note {n}') for n in range(9)]),dict(would_leave_at=None,notes=[dict(part=n%6+1,why=f'Note {n}') for n in range(5)])),
    (dict(leave=None,notes=[],opening=7,liked=5),None)])
def test_only_usable_remarks_of_the_viewer_count(store,said,sent):
    plus=to_script(store,[written(),other()],views=[said],picks=[new_wins])
    assert (json.loads(plus.asked[1])['viewer'] if len(plus.asked)>1 else None)==sent


@pytest.mark.parametrize('broken',[dict(),dict(notes='x'),dict(notes=None,leave=2),WorkerError('ChatGPT Plus did not finish')])
def test_a_viewer_that_fails_does_not_hide_the_script(store,broken):
    plus=to_script(store,written(),views=[broken])
    assert shown(store).endswith('\n\nNot tested on a viewer.') and len(plus.asked)==1 and store.card(1)['state']=='script_review'


def test_a_second_version_that_breaks_a_rule_never_replaces_the_first(store):
    plus=to_script(store,[written(),other(claims=FALSE),other(claims=FALSE)],views=[BORED])
    assert len(plus.asked)==3 and plus.picked==[] and 'The radio nobody owns' in shown(store)
    assert shown(store).endswith('A test viewer had remarks, but the improved version did not work out. This is the first version.')


@pytest.mark.parametrize('odd',[dict(),dict(better='x'),dict(better=['first']),WorkerError('ChatGPT Plus did not finish')])
def test_without_a_choice_the_improved_version_counts(store,odd):
    to_script(store,[written(),other()],views=[BORED],picks=[odd])
    assert 'A better one' in shown(store)


def test_the_improved_version_keeps_length_and_language(store):
    hindi=dict(name='Hindi',code='hi')
    to_script(store,[spoken(192,seconds=80,language=hindi),spoken(200)],views=[BORED],picks=[dict(better='x')])
    script=json.loads(store.latest(1,'script')['data'])
    assert (script['words'],script['seconds'],script['language'])==(200,80,hindi)


def test_the_improved_version_stays_english_if_the_owner_asked_for_english(store):
    run(store,'always hindi',wants(dict(do='language',language='Hindi',code='hi',once=False)))
    plus=to_script(store,[written(language=dict(name='English',code='en')),other()],views=[BORED],picks=[new_wins])
    assert json.loads(plus.asked[0])['language']=='Hindi' and json.loads(plus.asked[1])['language']==plus.viewed[0]['language']=='English'
    assert 'A better one' in shown(store) and 'language' not in json.loads(store.latest(1,'script')['data'])


def test_a_made_up_story_is_tested_on_a_viewer_too(store):
    wish(store,'a made up bedtime story about a lamp that is afraid of the dark')
    work_on(store,Plus(tale(),picked(sources=[],kind='Tale')),Web(found=()))
    tap(store,'approve')
    plus=Plus(written(claims=[]),other(claims=[]))
    plus.views,plus.picks=[BORED],[new_wins]
    work_on(store,plus,Web(found=()))
    assert 'A better one' in shown(store) and 'Made up by us' in shown(store)


def test_a_script_that_misses_the_wish_is_put_right_without_a_second_viewer(store):
    number,plus=to_lesson(store,lesson(),lesson(title='Livelier'),lesson(title='With a line'),views=[BORED],picks=[dict(better='x')],verdicts=[dict(fits=False,missing='no line')])
    last=json.loads(plus.asked[2])
    assert last['missing_last_time']=='no line' and last['your_last_try']['title']=='Livelier' and 'viewer' not in last
    assert len(plus.viewed)==len(plus.picked)==1 and len(plus.fits)==2 and 'With a line' in shown(store,number)


def test_only_the_owners_own_words_are_checked(store):
    """The plan of Idea 23 added prices. The check then missed them in the best script, and the repair made a dull list of it."""
    number,plus=to_lesson(store,lesson())
    seen=plus.fits[0]
    assert set(seen)=={'owner_request','result','language','this_part','all_parts','earlier'} and 'must' not in fit.CHECK.replace('must fit','').replace('must be','')
    assert "only what the owner's own words ask for" in scout.PLAN and 'leave it out' in writer.PLANNED


def test_the_check_never_judges_facts():
    """Names of new models were "unverified" for it, so every idea about them was made twice."""
    assert 'never judge whether something is true' in fit.CHECK


def test_the_check_knows_what_the_owner_said_since(store):
    """What the owner took out must not come back because their first message had it."""
    number,plus=to_lesson(store,lesson())
    assert 'owner_said' not in plus.fits[0] and 'owner_change' not in plus.fits[0]
    for note,before in (('no prices please',None),('shorter',['no prices please'])):
        change(store,note)
        plus=Plus(lesson(title=note))
        work_on(store,plus,Web([OLD]))
        seen=plus.fits[0]
        assert (seen['owner_change'],seen.get('owner_said'))==(note,before)
    assert 'what they took out is not missing' in fit.CHECK and 'unless owner_request, owner_said or owner_change names another' in fit.CHECK


def test_a_repair_keeps_the_script_and_adds_one_thing():
    assert 'with as little change as you can' in writer.AGAIN and 'never turn the script into a list' in writer.AGAIN


def test_writer_looks_for_the_strongest_moment_in_all_sources():
    """The page about the new models told how one of them built a computer in a browser. The script told about corrected slides, because the idea did."""
    assert 'all the sources, not only at what idea says' in writer.STAY and 'tries something and it works or fails' in writer.STAY


def test_two_wishes_for_one_new_script_are_given_once(store):
    to_script(store,written())
    for note in ('shorter','and funnier'):
        tell(store,note,Wish('change',1,note))
    plus=Plus(other())
    work_on(store,plus,Web([OLD]))
    task=json.loads(plus.asked[0])
    assert task['owner_change']=='shorter\nand funnier' and 'owner_said' not in task


# A draft that breaks a rule

def test_a_refused_script_goes_back_once_with_the_reason(store):
    plus=to_script(store,[written(claims=FALSE),written()])
    assert store.card(1)['state']=='script_review' and 'A quote for this claim is not on the page' in json.loads(plus.asked[1])['wrong_last_time']


def test_a_script_that_breaks_a_rule_twice_is_stuck(store):
    plus=to_script(store,[written(claims=FALSE),written(claims=FALSE)])
    assert store.card(1)['state']=='stuck' and 'not on the page' in store.card(1)['reason'] and len(plus.asked)==2 and plus.viewed==[]


def test_a_language_we_cannot_show_is_not_paid_for_twice(store):
    plus=to_script(store,written(language=dict(name='Urdu',code='ur')))
    assert store.card(1)['state']=='stuck' and 'Urdu' in store.card(1)['reason'] and len(plus.asked)==1


def test_an_old_reason_does_not_follow_the_improved_version(store):
    plus=to_script(store,[written(claims=FALSE),written(),other()],views=[BORED],picks=[new_wins])
    assert 'wrong_last_time' in json.loads(plus.asked[1]) and 'wrong_last_time' not in json.loads(plus.asked[2])


# A script the owner sent back

def test_a_small_change_stays_small(store):
    to_script(store,written())
    change(store,'say who runs it in the last line')
    beats=written()['beats']
    plus=Plus(written(beats=beats[:5]+[dict(say='And to this day not one person has said who pays for it all.',show='A dial')]))
    plus.views=[BORED]
    work_on(store,plus,Web())
    assert len(plus.asked)==1 and plus.viewed==[] and 'who pays for it all' in shown(store) and store.latest(1,'script')['number']==2


def test_a_script_that_is_mostly_new_meets_the_viewer_again(store):
    to_script(store,written())
    change(store,'this is boring, tell it another way')
    plus=Plus(other(title='Another way'),other(say='The bill comes every month, somebody pays it, and the radio goes on buzzing in the dark. ',title='Third'))
    plus.views,plus.picks=[BORED],[dict(better='x')]
    work_on(store,plus,Web())
    task=json.loads(plus.asked[1])
    assert len(plus.viewed)==1 and task['owner_change']=='this is boring, tell it another way' and 'script_sent_back' in task and 'Third' in shown(store)


# The allowance

@pytest.mark.parametrize('stage',['view','again','pick','fit'])
def test_a_pause_for_the_allowance_pays_for_nothing_twice(store,stage):
    number=wish(store)
    work_on(store,Plus(plan(),picked()))
    tap(store,'approve')
    plus=Plus(lesson(),*([Resting()] if stage=='again' else []),lesson(title='Livelier'))
    plus.views=[*([Resting()] if stage=='view' else []),BORED]
    plus.picks=[*([Resting()] if stage=='pick' else []),dict(better='x')]
    plus.verdicts=[*([Resting()] if stage=='fit' else []),dict(fits=True)]
    workers=team(plus,Web([OLD]),store)
    assert runner.step(store,workers) and store.card(number)['state']=='writing' and store.row("SELECT 1 FROM jobs WHERE state='queued'")
    runner.step(store,workers)
    assert store.card(number)['state']=='script_review' and 'Livelier' in shown(store,number)
    sent=[what for what,_ in plus.efforts]
    assert sorted(sent)==sorted(['script','view','script','pick','fit',dict(again='script').get(stage,stage)])    # Only the one that was not answered.


def test_nothing_is_kept_when_a_job_has_ended(store):
    plus=Plus(written(claims=FALSE),written(claims=FALSE),written())
    store.want_ideas()
    work_on(store,Plus(dict(ideas=[picked()])),Web(found=(OLD,)))
    tap(store,'approve')
    made=writer.Writer(plus.ask,Web([OLD]),store)
    workers={(False,'script'):runner.Worker(made.script,False)}
    runner.step(store,workers)
    assert store.card(1)['state']=='stuck' and made.paid=={}
    retry(store)
    runner.step(store,workers)
    assert store.card(1)['state']=='script_review' and made.paid=={}


def test_the_owner_can_ask_how_far_the_script_is(store,monkeypatch):
    seen=[]
    step=store.step
    monkeypatch.setattr(store,'step',lambda card,words=None:(step(card,words),seen.append(store.now(store.card(1)))))
    to_script(store,[written(),other()],views=[BORED],picks=[new_wins])
    assert seen==['Writer is on the script: writing the words','Writer is on the script: letting a test viewer hear it',
                  'Writer is on the script: writing it again with what the viewer said','Writer is on the script: comparing both versions','Writer is on the script']
    assert store.steps=={}


# What the owner corrected before

def corrected(store,note,title='The buzzing radio',kind='script'):
    """A card whose idea or script the owner sent back with these words."""
    number=store.new_card(title)
    work(store,'An idea')
    if kind=='script':
        with store.tx() as db:
            db.execute("UPDATE cards SET state='writing' WHERE id=?",(number,))
            store._queue(db,number,'script')
            version=store._latest(db,number,'idea')
            db.execute("INSERT INTO decisions(version,action,note,fingerprint,at) VALUES(?,'approve','',?,0)",(version['id'],version['fingerprint']))
        work(store,'A script')
    tell(store,note,Wish('change',number,note))
    with store.tx() as db:
        db.execute("UPDATE jobs SET state='done'")
    return number


def test_corrections_of_other_scripts_reach_writer(store):
    corrected(store,'too technical, use simple words')
    corrected(store,'add a better hook','Undersea cables','idea')
    third=store.new_card('New')
    assert store.corrections(third)==[dict(video='The buzzing radio',said='too technical, use simple words'),dict(video='Undersea cables',said='add a better hook')]
    assert store.corrections(1)==[dict(video='Undersea cables',said='add a better hook')]    # His own are given as what the owner said about this one.


def test_writer_gets_them_with_the_first_draft(store):
    to_script(store,written())
    change(store,'less drama please')
    work_on(store,Plus(other()),Web([OLD]))
    store.want_ideas()
    work_on(store,Plus(dict(ideas=[picked(title='Second',sources=[2])])),Web())
    tap(store,'approve')
    plus=Plus(written(claims=claim(evidence=[dict(source=1,quote='has buzzed since 1982, experts')])))
    work_on(store,plus,Web([OLD]))
    assert json.loads(plus.asked[0])['owner_corrections']==[dict(video='The station nobody owns',said='less drama please')]
    for told in (writer.INSTRUCTIONS,writer.PLANNED):
        assert 'owner_corrections' in told and 'owner_always' in told


def test_without_corrections_nothing_is_sent(store):
    plus=to_script(store,written())
    assert not {'owner_corrections','owner_always'}&set(json.loads(plus.asked[0]))


def test_only_the_newest_corrections_are_kept(store):
    number=corrected(store,'the oldest one')
    with store.tx() as db:
        version=store._latest(db,number,'script')
        for n in range(15):
            db.execute("INSERT INTO decisions(version,action,note,fingerprint,at) VALUES(?,'change',?,?,0)",(version['id'],f'note {n}',version['fingerprint']))
    found=store.corrections(99)
    assert [c['said'] for c in found]==[f'note {n}' for n in range(3,15)] and len(found)==storage.CORRECTIONS


def test_a_long_correction_is_cut(store):
    corrected(store,'x'*400)
    assert store.corrections(99)[0]['said']=='x'*300


def test_what_is_not_a_correction_of_words_is_left_out(store):
    practice=store.new_card('Practice',practice=True)
    work(store,'An idea')
    tell(store,'darker',Wish('change',practice,'darker'))
    store.rows("UPDATE jobs SET state='done'")
    number=corrected(store,'simpler')
    with store.tx() as db:
        db.execute("INSERT INTO jobs(card,kind,note,state) VALUES(?,'video','','done')",(number,))
        job=db.execute('SELECT max(id) FROM jobs').fetchone()[0]
        for kind,action,note in (('video','change','bigger captions'),('video','words','say it in hindi'),('idea','reject','drop it'),('idea','approve','also say why')):
            made=db.execute("INSERT INTO versions(card,kind,number,body,fingerprint,job) VALUES(?,?,?,'x','f',?)",(number,kind,db.execute('SELECT count(*) FROM versions').fetchone()[0]+5,job)).lastrowid
            db.execute("INSERT INTO decisions(version,action,note,fingerprint,at) VALUES(?,?,?,'f',0)",(made,action,note))
    assert [c['said'] for c in store.corrections(99)]==['simpler','say it in hindi']


# What the owner always wants

STRONG=dict(do='always',said='always start with a strong hook')


def test_a_lasting_wish_for_all_scripts_is_kept(store):
    run(store,'Writer, always start with a strong hook',wants(STRONG))
    assert notes(store)==["Writer: Got it. I'll do that in every new script. Scripts that are written already stay as they are. If one of them should change too, tell me which one."]
    assert store.always()==['always start with a strong hook'] and store.case(())['team']['wishes_for_every_script']==['always start with a strong hook']


def test_lasting_wishes_reach_writer(store):
    run(store,'Writer, always start with a strong hook',wants(STRONG))
    plus=to_script(store,written())
    assert json.loads(plus.asked[0])['owner_always']==['always start with a strong hook']


def test_the_newest_lasting_wishes_count_and_the_same_one_is_kept_once(store):
    for n in [*range(14),13]:
        run(store,f'always do thing {n}',wants(dict(do='always',said=f'always do thing {n}')))
    assert store.always()==[f'always do thing {n}' for n in range(2,14)]


def test_a_lasting_wish_uses_the_owners_own_words():
    assert chat.check(wants(STRONG),talk('Writer, always start with a strong hook!'))[0]==Wish('always',said='always start with a strong hook',message=9)
    with pytest.raises(WorkerError):
        chat.check(wants(dict(do='always',said='make every script funny')),talk('Writer, always start with a strong hook'))
    with pytest.raises(WorkerError):
        chat.check(wants(dict(do='always',said='')),talk('hello'))


def test_chatgpt_knows_lasting_wishes_and_asks_what_a_complaint_means():
    assert '- always:' in chat.WISHES and 'ask what should be different' in chat.WISHES
    assert 'test viewer' in chat.TEAM_NOW


def test_an_older_database_learns_lasting_wishes(tmp_path,monkeypatch):
    path=tmp_path/'crew.sqlite'
    with monkeypatch.context() as old:
        old.setattr(storage,'ALWAYS_UPGRADE','')
        old.setattr(storage,'SOUND_UPGRADE','')
        old.setattr(storage,'DOOR_UPGRADE','')
        Store(path).new_card('Old')
        db=sqlite3.connect(path)
        assert db.execute('PRAGMA user_version').fetchone()[0]==9
        db.close()
    new=Store(path)
    assert new.row('PRAGMA user_version')['user_version']==storage.VERSION and new.card(1)['title']=='Old' and new.always()==[]
