import wave
import numpy
import pytest
from crew import cut,score


def heard(path):
    with wave.open(str(path)) as w:
        assert w.getframerate()==cut.SOUND
        return numpy.frombuffer(w.readframes(w.getnframes()),'<i2')/32768


@pytest.mark.parametrize('mood',score.MOODS)
def test_every_mood_makes_music_of_the_right_length_and_loudness(tmp_path,mood):
    score.write(8,dict(mood=mood,tempo=100),[(0,'boom'),(3,'whoosh')],-37,tmp_path/'a.wav',seed=2)
    made=heard(tmp_path/'a.wav')
    assert len(made)==8*cut.SOUND and .003<numpy.sqrt((made**2).mean())<.12 and abs(made).max()<.95


def test_moods_and_videos_sound_different(tmp_path):
    for n,(mood,seed) in enumerate((('wonder',1),('tense',1),('wonder',2))):
        score.write(5,dict(mood=mood,tempo=90),[],-37,tmp_path/f'{n}.wav',seed=seed)
    a,b,c=(heard(tmp_path/f'{n}.wav') for n in range(3))
    assert not numpy.allclose(a,b) and not numpy.allclose(a,c)


@pytest.mark.parametrize('kind',score.SOUNDS)
def test_every_sound_is_heard_at_its_moment(tmp_path,kind):
    score.write(6,dict(mood='calm',tempo=80),[(3,kind)],0,tmp_path/'a.wav',seed=1)
    loud=[numpy.abs(part).max() for part in numpy.array_split(heard(tmp_path/'a.wav'),12)]
    assert max(loud[4:8])>.02 and loud[0]<.001 and loud[1]<.001


def test_off_and_wrong_wishes_are_safe(tmp_path):
    score.write(3,dict(mood='nonsense',tempo='fast'),[(99,'pop'),(-1,'pop'),(1,'explosion'),('x','pop')],0,tmp_path/'a.wav',seed=1)
    assert not heard(tmp_path/'a.wav').any()


@pytest.mark.parametrize('lead',score.LEADS)
def test_every_instrument_plays(lead):
    note=score.played(lead,69,.5,numpy.random.default_rng(1))
    assert .05<numpy.abs(note).max()<3 and numpy.isfinite(note).all()


@pytest.mark.parametrize('beat',score.BEATS)
def test_every_beat_and_way_to_play_works(tmp_path,beat):
    for notes,pad in zip(score.NOTES,('warm','glass','deep','none','warm','glass')):
        score.write(6,dict(mood='drive',tempo=120,beat=beat,notes=notes,pad=pad,chords=['Am7','F','C/E','G'],lead='marimba'),[],-37,tmp_path/'a.wav')
        assert .002<numpy.sqrt((heard(tmp_path/'a.wav')**2).mean())<.12


def test_chords_are_read_by_name():
    assert [score.chord('Am')[n]-score.chord('Am')[0] for n in (1,2,3)]==[12,15,19] and (score.chord('C#maj7')[0]-score.chord('C')[0])%12==1
    assert score.tune(dict(chords=['Am','H7'],lead=[],beat='gun',tempo=True))==dict(mood='wonder',tempo=96)
    assert score.tune(dict(tempo='120'))['tempo']==120


def test_the_music_follows_the_story(tmp_path):
    score.write(16,dict(mood='drive',tempo=120),[],-37,tmp_path/'a.wav',energy=[(0,.1),(8,1)])
    made=heard(tmp_path/'a.wav');half=len(made)//2
    assert (made[half:]**2).mean()>2*(made[:half]**2).mean()


def test_one_unusual_chord_does_not_spoil_the_rest():
    """Found in the cat video: Bbm6 was unknown, so all eight chords were thrown away."""
    wish=['Fmaj7','Bbm6','Cm7b5','G13','D7#9','Ebmaj7#11','A7sus4','Am(add9)']
    assert score.tune(dict(chords=wish))['chords']==wish
    third=lambda name:(score.chord(name)[2]-score.chord(name)[0])%12
    assert [third(name) for name in wish]==[4,3,3,4,4,4,5,3]
    assert score.tune(dict(chords=['Fmaj7','nonsense','Am']))['chords']==['Fmaj7','Am']
