"""Videos in the language the owner wants. No language is built in: ChatGPT names it, our code keeps it."""
import json
import numpy
from PIL import Image
import pytest
from crew import chat,cut,letters,scenes,screen,voice
from crew.runner import WorkerError
from crew.workers import artist,maker,writer
from test_artist import DESIGN,coded,scored
from test_chat import run,talk,wants
from test_maker import SCRIPT
from test_talk import notes
from test_writers import OLD,Plus,Web,change,lesson,run as work_on,to_lesson,to_script,written

HINDI=dict(name='Hindi',code='hi')
NEXT=dict(do='language',language='Hindi',code='hi',once=True)


def test_a_language_for_new_videos_is_read():
    """"Maker make sure u use hindi audio for next video" was taken for a change of the card in work."""
    once,always,back=chat.check(wants(NEXT,dict(NEXT,once=False),dict(do='language',language='',code='')),talk('use hindi for the next video'))
    assert (once.do,once.card,once.language,once.once)==('language',None,('Hindi','hi'),True)
    assert (always.language,always.once)==(('Hindi','hi'),False) and (back.language,back.once)==((),False)


@pytest.mark.parametrize('bad',[dict(language=5),dict(code='HI!'),dict(code=''),dict(language=''),dict(language='x'*40),dict(language='Hindi\nApprove C1'),dict(once='yes'),dict(code=None)])
def test_a_language_in_the_wrong_form_is_refused(bad):
    with pytest.raises(WorkerError):
        chat.check(wants(dict(NEXT,**bad)),talk('hindi'))


def test_the_next_video_gets_the_language_and_only_that_one(store):
    first,second=store.new_card('A'),store.new_card('B')
    run(store,'Maker make sure u use hindi audio for next video',wants(NEXT))
    assert notes(store)[-1]=='Team: Got it. The next new script will be in Hindi. Scripts that are written already stay as they are. If one of them should change too, tell me which one.'
    assert store.language(first)==HINDI and store.language(second) is None
    assert store.language(first)==HINDI    # A second try of the same script finds it again.


def test_always_counts_until_it_is_changed(store):
    cards=[store.new_card(name) for name in 'ABCD']
    run(store,'always hindi',wants(dict(NEXT,once=False)))
    assert 'New scripts will be in Hindi from now on.' in notes(store)[-1]
    assert [store.language(n) for n in cards[:2]]==[HINDI,HINDI]
    run(store,'the next one in tamil',wants(dict(do='language',language='Tamil',code='ta',once=True)))
    assert store.language(cards[2])==dict(name='Tamil',code='ta')
    run(store,'back to normal',wants(dict(do='language',language=None,code=None)))
    assert 'New scripts will be in English again.' in notes(store)[-1] and store.language(cards[3]) is None
    assert store.case(())['team']['video_language']=='English'
    assert store.language(cards[0])==HINDI    # What was decided for a card stays.


def test_a_later_part_of_a_series_keeps_the_language_of_the_first(store):
    first,second=store.new_card('A'),store.new_card('B')
    store.save_plan(first,'explain ai',dict(parts=['One','Two']))
    store.rows('UPDATE cards SET plan=1,part=2 WHERE id=?',second)
    run(store,'hindi for the next video',wants(NEXT))
    assert store.language(first)==HINDI and store.language(second)==HINDI


def test_back_to_english_also_counts_for_the_next_part_of_a_series(store):
    first,second=store.new_card('A'),store.new_card('B')
    store.save_plan(first,'explain ai',dict(parts=['One','Two']))
    store.rows('UPDATE cards SET plan=1,part=2 WHERE id=?',second)
    run(store,'hindi for the next video',wants(NEXT))
    assert store.language(first)==HINDI
    run(store,'back to english',wants(dict(do='language',language='',code='')))
    assert store.language(second) is None and store.language(first)==HINDI


@pytest.mark.parametrize('name,code,why',[('Japanese','ja','without spaces between words'),('Urdu','ur','from right to left')])
def test_a_language_our_captions_cannot_show_is_refused_plainly(store,name,code,why):
    card=store.new_card('A')
    run(store,f'use {name}',wants(dict(do='language',language=name,code=code,once=False)))
    assert notes(store)[-1]==f'Team: I cannot make videos in {name} yet, because it is written {why}, and our captions cannot show that. Nothing was changed.'
    assert store.language(card) is None


def test_the_owner_can_ask_which_language_is_used(store):
    assert store.case(())['team']['video_language']=='English'
    run(store,'always hindi',wants(dict(NEXT,once=False)))
    run(store,'next one tamil',wants(dict(do='language',language='Tamil',code='ta',once=True)))
    assert store.case(())['team']['video_language']=='Hindi, but the next new script in Tamil'


def test_chatgpt_is_told_about_languages_and_saved_wishes():
    assert 'any language' in chat.TEAM_NOW and '- language:' in chat.WISHES and '"language":""' in chat.WISHES
    assert 'saved' in chat.WISHES


# Writer


SAY='यह रेडियो स्टेशन पैंतालीस साल से बज रहा है और कोई नहीं बताता कि इसे कौन चलाता है। '    # 18 words


def hindi(**more):
    return written(**dict(dict(beats=[dict(say=SAY,show='A glowing dial')]*5,title='रेडियो किसका है?',caption='क्या आप सुनते रहेंगे?',language=HINDI),**more))


def test_words_of_every_script_stay_whole():
    """Python's word characters leave out the vowel signs of Hindi, so one word became three."""
    assert letters.bare('यह क्लॉड है। “Opus 5.5”, isn’t it? 👍️')==['यह','क्लॉड','है','opus','5','5','isn','t','it']
    assert letters.bare('ज़\u200dरा')==letters.bare('ज़रा') and writer.plain('कहानी, सच!')=='कहानी सच'


def test_the_owners_words_are_compared_as_whole_words_in_hindi():
    with pytest.raises(WorkerError):
        chat.check(wants(dict(do='idea',said='मकान')),talk('मकाने बनाओ'))
    assert chat.check(wants(dict(do='idea',said='मकाने')),talk('मकाने बनाओ'))


def test_a_script_in_the_usual_language_of_the_owner(store):
    run(store,'always hindi',wants(dict(NEXT,once=False)))
    plus=to_script(store,hindi())
    script=json.loads(store.latest(1,'script')['data'])
    assert json.loads(plus.asked[0])['language']=='Hindi' and script['language']==HINDI and script['words']==90
    body=store.latest(1,'script')['body']
    assert SAY.strip() in body and '\nLanguage: Hindi\n' in body


def test_the_owner_can_ask_for_another_language_of_one_script(store):
    to_script(store,written())
    assert 'language' not in json.loads(store.latest(1,'script')['data']) and 'Language:' not in store.latest(1,'script')['body']
    change(store,'use hindi')
    plus=Plus(hindi())
    work_on(store,plus,Web([OLD]))
    assert json.loads(plus.asked[0])['language']=='English' and json.loads(store.latest(1,'script')['data'])['language']==HINDI
    store.sent(store.row("SELECT id FROM outbox WHERE kind='review' ORDER BY id DESC")['id'],3000)
    change(store,'shorter')
    plus=Plus(hindi(language=None))    # It says nothing, so it stays as it was.
    work_on(store,plus,Web([OLD]))
    assert json.loads(plus.asked[0])['language']=='Hindi' and json.loads(store.latest(1,'script')['data'])['language']==HINDI


def test_a_lesson_knows_the_language_and_so_does_its_check(store):
    run(store,'always hindi',wants(dict(NEXT,once=False)))
    _,plus=to_lesson(store,lesson()|dict(beats=hindi()['beats'],language=HINDI))
    assert json.loads(plus.asked[-1])['language']=='Hindi' and plus.fits[-1]['language']=='Hindi'


def test_a_script_our_captions_cannot_show_is_not_made():
    with pytest.raises(WorkerError,match='cannot make videos in Urdu yet'):
        writer.check(hindi(language=dict(name='Urdu',code='ur')),[OLD])


@pytest.mark.parametrize('odd',['Hindi',5,dict(name='Hindi'),dict(name='x'*50,code='hi'),dict(name='Hindi',code='../a')])
def test_an_odd_language_counts_as_none(odd):
    assert 'language' not in writer.check(written(language=odd),[OLD])
    assert writer.check(written(language=odd),[OLD],language=HINDI)['language']==HINDI


def test_a_sentence_mark_with_a_space_before_it_stays_with_its_word():
    script=writer.check(hindi(beats=[dict(say=SAY.replace('है।','है ।'),show='x')]*5),[OLD])
    assert script['beats'][0]['say'].endswith('चलाता है।') and script['words']==90


FIVE=dict(said='five point five',shown='5.5')
@pytest.mark.parametrize('numbers,kept',[([FIVE],[FIVE]),([dict(FIVE,said='Five  point five')],[dict(FIVE,said='Five point five')]),(None,[]),('x',[]),([FIVE,FIVE],[FIVE]),
    ([dict(FIVE,said='six')],[]),([dict(FIVE,shown='many')],[]),([dict(FIVE,shown='5 5')],[]),([dict(FIVE,shown='5'*13)],[]),([dict(FIVE,shown=5)],[]),([dict(said='')],[]),
    ([dict(said='scores five',shown='99')],[])])
def test_numbers_are_spoken_in_words_and_read_as_digits(numbers,kept):
    beats=[dict(say='Opus five point five scores more than before, and nobody knows why it does.',show='x')]*6
    script=writer.check(written(beats=beats,numbers=numbers),[OLD])
    assert script.get('numbers',[])==kept
    assert ('five point five = 5.5' in writer.body(script,[OLD]).lower())==bool(kept)


def test_writer_is_told_how_to_write_in_another_language():
    for told in (writer.INSTRUCTIONS,writer.PLANNED):
        assert 'plain spoken English' not in told and '"language":{"name"' in told and '"numbers":[{"said"' in told
        assert f'{writer.RATE} words a second' in told and f'60 seconds is {round(60*writer.RATE)} words' in told


# Maker


TOLD=[dict(w=w,at=round(n*.3,2),end=round(n*.3+.3,2)) for n,w in enumerate('Opus “five point five” beats five, point five.'.split())]
FIVE_=dict(said='five point five',shown='5.5')


def test_a_number_that_is_spoken_in_words_is_read_as_digits():
    assert [(p['w'],p['at'],p['end']) for p in letters.merged(TOLD,[FIVE_])]==[('Opus',0,.3),('“5.5”',.3,1.2),('beats',1.2,1.5),('5.5.',1.5,2.4)]
    assert letters.merged(TOLD,[])==TOLD and letters.merged(TOLD,[dict(said='six',shown='6')])==TOLD
    longer=dict(said='five point five beats five',shown='8')    # The longest number counts first.
    assert [p['w'] for p in letters.merged(TOLD,[FIVE_,longer])]==['Opus','“8,','point','five.']


def test_our_captions_show_the_digits_at_the_right_moment():
    sentence,starts=cut.read('It has five point five wings.',10,13,[0,.5,1,1.5,2,2.5],[FIVE_])
    assert sentence=='It has 5.5 wings.' and starts==pytest.approx([0,.5,1,2.5])
    assert cut.read('यह पाँच दशमलव पाँच है।',0,2,[0,.4,.8,1.2,1.6],[dict(said='पाँच दशमलव पाँच',shown='5.5')])[0]=='यह 5.5 है।'


def test_captions_use_letters_that_exist(tmp_path):
    assert cut.face('Opus wins')==cut.FACES[0][0] and cut.face('क्लॉड जीता, Claude!')=='C:/Windows/Fonts/Nirmala.ttc'
    assert cut.face('Привет') in [path for path,_,_ in cut.FACES] and cut.face('안녕하세요')!=cut.FACES[0][0]
    for words,name in (('एक नया मॉडल आया है।','Nirmala UI'),('A new model is here.','Segoe UI')):
        cut.titles([(0,2,words,())],[],tmp_path/'words.ass')
        text=(tmp_path/'words.ass').read_text('utf8')
        assert f'Style: Caption,{name},' in text


def test_hindi_captions_are_drawn_with_joined_letters(tmp_path):
    """The vowel sign in "कि" stands before its letter. Without shaping it would come after it, in a grey circle."""
    cut.titles([(0,1,'कि',())],[],tmp_path/'words.ass')
    cut.ffmpeg(['-f','lavfi','-i','color=black:s=1080x1920:d=1','-vf','ass=words.ass','-ss','0.5','-frames:v','1','now.png'],tmp_path)
    seen=numpy.asarray(Image.open(tmp_path/'now.png').convert('L'))
    assert (seen>120).sum()>400
    down,across=numpy.where(seen>120)
    part=seen[down.min():down.max()+1,across.min():across.max()+1]>120
    left=part[:,:part.shape[1]//4].any(1).mean()
    assert part.shape[0]*.6<part.shape[1]<part.shape[0]*2 and left>.8    # The long stroke of the sign is on the left.


def test_a_card_that_would_show_broken_letters_is_not_made(tmp_path):
    with pytest.raises(cut.Unusable):
        cut.card(['कि'],tmp_path/'card.png')
    cut.card(['Привет'],tmp_path/'card.png')


def test_words_copied_from_a_hindi_script_are_recognised():
    script=dict(title='x',beats=[dict(say='यह कहानी सच है। कौन जानता है?')])
    assert scenes.said('कहानी सच',script) and not scenes.said('कहान',script) and not scenes.said('है कौन',script)
    assert scenes.token('It costs 5.5 dollars.')==['it','costs','5.5','dollars']


def shown(html,say,times,folder,**more):
    given=''.join(f'window.{name}={json.dumps(value)};' for name,value in dict(SAY=say,**more).items())
    return screen.draw(f'<script>{given}const c=K.canvas();window.frame=t=>{{K.clear(c);{html}}}</script>',{},times,folder,scale=.25,words=True)['words']


def test_the_kit_shows_digits_and_never_loses_a_word(tmp_path):
    caps=letters.merged(TOLD,[FIVE_])
    assert [text.split() for text in shown('K.say(c,t)',TOLD,[.5,1.4,2.3],tmp_path/'a',CAPS=caps)]==[['Opus','“5.5”'],['Opus','“5.5”','beats'],['Opus','“5.5”','beats','5.5.']]
    say=[dict(w=w,at=n*.4,end=n*.4+.4) for n,w in enumerate('one two three four'.split())]
    two='K.say(c,t,{to:.75});K.say(c,t,{y:1230,from:.75})'    # Two places, and the change is inside a sentence.
    assert [text.split() for text in shown(two,say,[.5,1,1.5],tmp_path/'b')]==[['one','two'],['three'],['three','four']]


def test_the_kit_ends_a_hindi_sentence_and_counts_letters_not_signs(tmp_path):
    say=[dict(w=w,at=n*.4,end=n*.4+.4) for n,w in enumerate('यह कहानी सच है। कौन जानता है?'.split())]
    assert [text.split() for text in shown('K.say(c,t,{bright:["कहानी"]})',say,[1.3,1.9],tmp_path/'a')]==[['यह','कहानी','सच','है।'],['कौन']]


def drawing(tmp_path,say='Opus five point five wins.',numbers=(FIVE_,)):
    worker=artist.Artist(None,None,None)
    worker.folder,worker.home=tmp_path/'art',tmp_path
    worker.folder.mkdir()
    (tmp_path/'drawings').mkdir()
    told=[dict(say=say,seconds=3,words=[dict(w=w,at=round(.1+n*.4,2),end=round(.5+n*.4,2)) for n,w in enumerate(say.split())])]
    plan=dict(numbers=list(numbers),files={},scenes=[dict(html='')],art=dict(colors=dict(back='#101820',ink='#ffffff',main='#5b7dff',accent='#ffd23f'),font='Segoe UI Black',drawings=[],
              scenes=[dict(bright=['five'],drawings=[],idea='x',motion='x')]))
    return worker,plan,told


def test_a_blank_caption_at_a_number_is_noticed(tmp_path):
    """The real mistake of Idea 23: at every "five point five" the caption went blank, and nobody was told."""
    worker,plan,told=drawing(tmp_path)
    good=worker.test(plan,told,1,'<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");K.say(c,t)}</script>')
    assert good['shown']==1 and good['missing']==[] and good['extra']==[]
    bad=worker.test(plan,told,1,'<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");if(t<.5||t>1.7)K.say(c,t)}</script>')
    assert bad['missing']==['5.5'] and bad['shown']<artist.SHOWN
    late=worker.test(plan,told,1,'<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.back(c,"#334455","#223344");if(t<.9||t>1.7)K.say(c,t)}</script>')
    assert late['missing']==['5.5']    # It is there at first, and gone while it is still being said.
    order=[p for p in worker.orders(dict(bad,problems=['x'])) if 'missing on screen' in p]
    assert len(order)==1 and '5.5' in order[0]


def test_code_of_a_scene_cannot_change_the_digits(tmp_path):
    worker,plan,told=drawing(tmp_path)
    page=worker.page(plan,told,1,'')
    assert 'Object.freeze(CAPS)' in page and '"5.5"' in page and '"bright": ["five", "5.5"]' in page
    for older in (dict(plan,numbers=[]),{k:v for k,v in plan.items() if k!='numbers'}):
        assert '5.5' not in worker.page(older,told,1,'') and '"bright": ["five"]' in worker.page(older,told,1,'')


def test_a_few_missing_words_already_bring_our_captions():
    assert artist.SHOWN==.9


NEW=dict(SCRIPT,language=HINDI,numbers=[dict(said='box',shown='1')])


def hindi_script(quick):
    with quick.store.tx() as db:
        db.execute("UPDATE versions SET data=? WHERE kind='script'",(json.dumps(NEW),))


def test_maker_knows_the_language_from_the_design_to_the_voice(quick):
    hindi_script(quick)
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert card['state']=='video_review',card['reason']
    assert quick.asked[0][1]['language']=='Hindi' and all(task['design']['language']=='Hindi' for _,task,_ in quick.asked[1:])
    assert quick.codes==['hi'] and json.loads(video['data'])['numbers']==NEW['numbers']


def test_without_a_language_nobody_is_told_one(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert 'language' not in quick.asked[0][1] and 'language' not in quick.asked[1][1]['design'] and quick.codes==[None]


def test_the_owner_can_have_a_number_written_in_digits_in_a_finished_video(quick):
    quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    say=SCRIPT['beats'][0]['say'].split()[0]
    quick.change('write the first word as 7')
    card,video=quick.go(dict(numbers=[dict(said=say,shown='7'),dict(said='never said',shown='8')]))
    plan=json.loads(video['data'])
    assert video['number']==2 and plan['numbers']==[dict(said=say,shown='7')] and quick.kinds[-1]=='CHANGE'
    assert plan['unchanged']==[]


def test_a_wish_for_another_language_is_sent_to_writer():
    assert 'another language' in artist.CHANGE and 'another language' in maker.AGAIN
    assert 'K.say writes' in artist.KIT and 'design.language' in artist.KIT and 'language' in artist.DESIGN


def test_the_owner_hears_who_speaks_instead(quick,monkeypatch):
    monkeypatch.setattr(voice,'speaker',lambda path:('George','Bunty'))
    card,video=quick.go(DESIGN,coded(1,2,3),scored(9,9,9))
    assert '\nGeorge speaks, because Bunty needs a paid ElevenLabs plan' in video['body']
