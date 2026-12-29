import re
import subprocess
import wave
import numpy
import pytest
from PIL import Image
from crew import cut
from test_voice import tone


def film(path,seconds=2,size='640x360',look='testsrc2',rate=25):
    """A short real video."""
    source=f'{look}=size={size}:rate={rate}' if look=='testsrc2' else f'color={look}:size={size}:rate=25'
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i',source,'-t',str(seconds),'-pix_fmt','yuv420p',str(path)],check=True)
    return path


@pytest.mark.parametrize('sentence',['The tracker’s mileage counter read 17,569.','She sent photos to the Electronic Frontier Foundation, which looked up the ID on the box.',
    'Unbelievablyextraordinarilylongwordthatneverfitsanywhereatall is here','No'])
@pytest.mark.parametrize('size',[64,80])
def test_captions_fit_and_keep_every_word(sentence,size):
    parts=cut.phrases(sentence,size)
    assert ' '.join(word for part in parts for word in part)==sentence
    for part in parts:
        lines=cut.wrap(part,size)
        assert lines and len(lines)<=2
        assert len(part)==1 or all(cut.font(size).getlength(line)<=cut.WIDEST for line in lines)
    assert len(parts)==1 or len(parts[-1])>1


def test_caption_times_fill_the_sentence_and_codes_are_harmless(tmp_path):
    cut.titles([(1.0,5.0,r'A long enough sentence {\b1} to need more than one caption on the screen today.')],[(0,5,'Illustration')],tmp_path/'words.ass')
    rows=[row.split(',',9) for row in (tmp_path/'words.ass').read_text('utf8').splitlines() if row.startswith('Dialogue')]
    spoken=[row for row in rows if row[3]=='Caption']
    assert len(spoken)>1 and spoken[0][1]=='0:00:01.00' and spoken[-1][2]=='0:00:05.00'
    assert all(a[2]==b[1] for a,b in zip(spoken,spoken[1:]))
    assert not any(r'\b1' in row[9] and r'{\b1' in row[9] for row in rows) and rows[-1][9].endswith('Illustration')


def test_times_are_written_correctly():
    assert (cut.stamp(0),cut.stamp(59.999),cut.stamp(61.5))==('0:00:00.00','0:01:00.00','0:01:01.50')


def test_a_wide_clip_that_is_too_short_still_fills_its_time(tmp_path):
    cut.shot(film(tmp_path/'a.mp4',1.5),'video',75,tmp_path/'out.mp4',turn=1)
    found=cut.facts(tmp_path/'out.mp4')['streams'][0]
    assert (found['width'],found['height'],int(found['nb_frames']))==(1080,1920,75)


@pytest.mark.parametrize('make',[lambda p:film(p,2,look='black'),lambda p:film(p,2,look='blue'),lambda p:p.write_bytes(b'#EXTM3U\nhttp://127.0.0.1/x')])
def test_black_frozen_and_fake_clips_are_unusable(tmp_path,make):
    make(tmp_path/'a.mp4')
    with pytest.raises(cut.Unusable):
        cut.shot(tmp_path/'a.mp4','video',60,tmp_path/'out.mp4')


def test_a_whole_video_is_made_and_passes_its_checks(tmp_path):
    film(tmp_path/'a.mp4')
    Image.effect_noise((900,1200),60).convert('RGB').save(tmp_path/'b.jpg')
    cut.card(['17,569','29,000 miles'],tmp_path/'c.png')
    shots=[]
    for place,(name,kind) in enumerate((('a.mp4','video'),('b.jpg','photo'),('c.png','card'))):
        shots.append(tmp_path/f'shot-{place}.mp4')
        cut.shot(tmp_path/name,kind,60+cut.BLEND,shots[-1])
    tone(tmp_path/'line.wav',1.5)
    cut.narration([(n*2,tmp_path/'line.wav') for n in range(3)],6,tmp_path/'voice.wav')
    cut.bed(6,3,cut.BED['normal'],tmp_path/'bed.wav')
    cut.titles([(0,1.5,'The box had a number on it.')],[(0,4,'Illustration')],tmp_path/'words.ass')
    full,phone=cut.join([(path,60) for path in shots],6,tmp_path)
    cut.check(full,6)
    assert phone.stat().st_size<5_000_000
    with pytest.raises(cut.CutError,match='length'):
        cut.check(full,9)
    with pytest.raises(cut.CutError,match='size'):
        cut.check(phone,6)


def test_a_silent_or_damaged_video_is_refused(tmp_path):
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','testsrc2=size=1080x1920:rate=30:duration=2','-f','lavfi','-i','anullsrc','-shortest',
                    '-pix_fmt','yuv420p',str(tmp_path/'quiet.mp4')],check=True)
    with pytest.raises(cut.CutError,match='quiet'):
        cut.check(tmp_path/'quiet.mp4',2)
    (tmp_path/'bad.mp4').write_bytes((tmp_path/'quiet.mp4').read_bytes()[:20000])
    with pytest.raises(cut.CutError):
        cut.check(tmp_path/'bad.mp4',2)


def test_no_background_sound_means_silence(tmp_path):
    cut.bed(1,1,cut.BED['off'],tmp_path/'bed.wav')
    assert set((tmp_path/'bed.wav').read_bytes()[44:])=={0}


def captions(path,style='Caption'):
    """(start, end, words without codes, the lit word) for each row."""
    found=[]
    for row in path.read_text('utf8').splitlines():
        if row.startswith('Dialogue'):
            _,start,end,name,*_,words=row.split(',',9)
            if name==style:
                lit=re.findall(r'\{\\c&H4AA6FF&\}(.*?)\{\\c&HFFFFFF&\}',words)
                found.append((start,end,re.sub(r'\{.*?\}','',words).replace(r'\N',' '),lit))
    return found


def test_each_word_lights_up_in_turn(tmp_path):
    sentence='In the middle of a chip test, a group of AI agents made something they called their daughter.'
    cut.titles([(1.0,7.0,sentence)],[],tmp_path/'words.ass')
    rows=captions(tmp_path/'words.ass')
    assert [lit for *_,lit in rows]==[[word] for word in sentence.split()]
    assert rows[0][0]=='0:00:01.00' and rows[-1][1]=='0:00:07.00'
    assert all(a[1]==b[0] for a,b in zip(rows,rows[1:])) and all(a[0]<a[1] for a in rows)
    assert all(len(words.split())<=5 for _,_,words,_ in rows)


def test_a_comma_gives_the_voice_time_to_breathe(tmp_path):
    cut.titles([(0,4,'then, then then then')],[],tmp_path/'words.ass')
    first,second,*_=captions(tmp_path/'words.ass')
    seconds=lambda row:float(row[1][5:])-float(row[0][5:])
    assert seconds(first)>seconds(second)


@pytest.mark.parametrize('title',['Why Did a Chip Test Have a Daughter?','Short','The '+'Very Long '*7+'Title','Supercalifragilisticexpialidocious Word',r'Odd {\b1} \N title'])
def test_the_title_fits_leaves_early_and_marks_its_last_word(tmp_path,title):
    cut.titles([],[],tmp_path/'words.ass',title=title)
    text=(tmp_path/'words.ass').read_text('utf8')
    rows=captions(tmp_path/'words.ass','Title')
    assert 1<=len(rows)<=4 and all(end<='0:00:02.50' for _,end,*_ in rows)
    assert ' '.join(words for _,_,words,_ in rows)==title.replace('\\','/').replace('{','(').replace('}',')')
    assert text.count(r'\i1')==1
    lines,size=cut.headline(title)
    assert all(cut.font(size,cut.SERIF).getlength(line)<=cut.WIDEST for line in lines)


def test_without_a_title_there_is_none(tmp_path):
    cut.titles([(0,2,'Words.')],[],tmp_path/'words.ass')
    assert not captions(tmp_path/'words.ass','Title')


def test_a_caption_ends_at_a_comma():
    parts=[' '.join(part) for part in cut.phrases('In the middle of a chip test, a group of AI agents made something they called their daughter.',80)]
    assert parts[:3]==['In the middle of a','chip test,','a group of AI agents']


def test_measured_word_times_are_used(tmp_path):
    cut.titles([(10,13,'One two three.',[.05,.4,2.1])],[],tmp_path/'words.ass')
    assert [(a[5:],b[5:]) for a,b,*_ in captions(tmp_path/'words.ass')]==[('10.00','10.40'),('10.40','12.10'),('12.10','13.00')]


@pytest.mark.parametrize('times',[[],[0,1],[0,2,1],[0,1,9]])
def test_word_times_that_cannot_be_right_are_estimated(tmp_path,times):
    cut.titles([(10,13,'One two three.',times)],[],tmp_path/'words.ass')
    cut.titles([(10,13,'One two three.')],[],tmp_path/'plain.ass')
    assert (tmp_path/'words.ass').read_text('utf8')==(tmp_path/'plain.ass').read_text('utf8')


def test_a_moment_has_its_own_sound_unless_sound_is_off(tmp_path):
    def heard(name,*args):
        cut.bed(6,1,*args[:1],tmp_path/name,*args[1:])
        with wave.open(str(tmp_path/name)) as sound:
            return numpy.abs(numpy.frombuffer(sound.readframes(sound.getnframes()),'<i2').astype(float))
    plain,hit,off=heard('a.wav',-44),heard('b.wav',-44,[3.0]),heard('c.wav',0,[3.0])
    before,after=slice(int(2.5*cut.SOUND),int(2.95*cut.SOUND)),slice(int(3.0*cut.SOUND),int(3.3*cut.SOUND))
    assert abs(hit[before]-plain[before]).max()<=1 and hit[after].mean()>plain[after].mean()*3 and hit.max()<30000 and off.max()==0


def test_a_card_has_the_dark_blue_green_of_our_scenes(tmp_path):
    cut.card(['17,569'],tmp_path/'card.png')
    r,g,b=Image.open(tmp_path/'card.png').convert('RGB').getpixel((40,960))
    assert max(r,g,b)<45 and g>r*1.5 and b>r*1.5


@pytest.mark.parametrize('bars',['pad=640:360:0:0','pad=640:360:0:40','pad=640:360:0:20'])
def test_black_bars_inside_a_clip_are_cut_off(tmp_path,bars):
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','color=0x8090a0:size=640x320:rate=25,noise=alls=40:allf=t','-t','2','-vf',bars,'-pix_fmt','yuv420p',str(tmp_path/'a.mp4')],check=True)
    cut.shot(tmp_path/'a.mp4','video',45,tmp_path/'out.mp4')
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-ss','1','-i',str(tmp_path/'out.mp4'),'-frames:v','1',str(tmp_path/'f.png')],check=True)
    light=Image.open(tmp_path/'f.png').convert('L').resize((1,192),Image.BOX)
    assert min(light.getdata())>90


def test_a_dark_picture_is_not_taken_for_bars(tmp_path):
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i','color=black:size=640x360:rate=25','-f','lavfi','-i','testsrc2=size=120x90:rate=25','-t','2',
        '-filter_complex','overlay=260:130','-pix_fmt','yuv420p',str(tmp_path/'a.mp4')],check=True)
    assert cut.inside(tmp_path/'a.mp4',0,2)==''


def grey(path):
    """Every picture of a video, small and grey."""
    raw=subprocess.run(['ffmpeg','-nostdin','-v','error','-i',str(path),'-vf','scale=90:160,format=gray','-f','rawvideo','-'],capture_output=True,check=True).stdout
    return numpy.frombuffer(raw,'u1').reshape(-1,160,90).astype(float)


@pytest.mark.parametrize('rate,clock',[('24',[]),('24',['-video_track_timescale','24']),('25',['-video_track_timescale','25']),('24000/1001',[]),('30',[]),('50',[]),('60',[])])
def test_a_clip_with_another_frame_rate_never_repeats_a_frame(tmp_path,rate,clock):
    """A repeated frame five or six times a second looks like stutter."""
    source=f'nullsrc=size=640x360:rate={rate},geq=lum=mod(X*2+N*9\\,255):cb=128:cr=128'
    subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i',source,'-t','4','-pix_fmt','yuv420p',*clock,str(tmp_path/'a.mp4')],check=True)    # Some files count time in whole frames.
    cut.shot(tmp_path/'a.mp4','video',60,tmp_path/'out.mp4')
    change=numpy.abs(numpy.diff(grey(tmp_path/'out.mp4'),axis=0)).mean((1,2))
    assert len(change)==59 and (change<numpy.median(change)*.2).sum()<=1


def test_a_clip_with_too_few_frames_is_unusable(tmp_path):
    with pytest.raises(cut.Unusable):
        cut.shot(film(tmp_path/'a.mp4',4,rate=12),'video',60,tmp_path/'out.mp4')


def test_one_picture_melts_into_the_next(tmp_path):
    for name,look in (('a','white'),('b','black')):
        subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i',f'color={look}:size=1080x1920:rate=30','-frames:v','30','-pix_fmt','yuv420p',str(tmp_path/f'{name}.mp4')],check=True)
    for name in ('voice','bed'):
        tone(tmp_path/f'{name}.wav',2)
    cut.titles([],[(0,.1,'x')],tmp_path/'words.ass')
    full,_=cut.join([(tmp_path/'a.mp4',30),(tmp_path/'b.mp4',30)],2,tmp_path)    # Clips without spare frames hold their last one.
    light=grey(full).mean((1,2))
    assert len(light)==60 and light[29]>200 and light[30+cut.BLEND]<40 and 60<light[30+cut.BLEND//2]<200


def speech(path,seconds):
    """Sounds like talking to a loudness meter: bursts of noise with short pauses, and softer at the end."""
    t=numpy.arange(round(seconds*cut.SOUND))/cut.SOUND
    cut.save(path,numpy.random.default_rng(1).normal(0,.1,len(t))*(numpy.sin(2*numpy.pi*1.7*t)>-.6)*(t%4.1<3.6)*numpy.where(t<seconds/2,1,.35),cut.SOUND)


def loudness(path):
    """Of every tenth of a second, in decibels."""
    raw=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-vn','-af','aresample=async=1','-ac','1','-ar',str(cut.SOUND),'-f','f32le','-'],capture_output=True).stdout
    sound=numpy.frombuffer(raw,'<f4')
    return 20*numpy.log10(numpy.sqrt(numpy.mean(sound[:len(sound)//4800*4800].reshape(-1,4800)**2,axis=1))+1e-4)


def test_no_word_is_lost_or_made_louder_than_the_others(tmp_path):
    seconds=16
    film(tmp_path/'a.mp4',seconds,f'{cut.W//4}x{cut.H//4}',rate=cut.RATE)
    speech(tmp_path/'voice.wav',seconds)
    cut.bed(seconds,1,cut.BED['off'],tmp_path/'bed.wav')
    cut.titles([],[],tmp_path/'words.ass')
    for video in cut.join([(tmp_path/'a.mp4',round(seconds*cut.RATE))],seconds,tmp_path):
        cut.unbroken(video,seconds)
        said,heard=loudness(tmp_path/'voice.wav')[:155],loudness(video)[:155]
        loud=said>-36
        change=(heard-said)[loud]
        assert numpy.percentile(change,95)-numpy.percentile(change,5)<2


@pytest.mark.parametrize('lost',['between(t,1,1.2)','gt(t,2.5)','lt(t,.5)'])
def test_a_video_with_missing_sound_is_refused(tmp_path,lost):
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'testsrc2=s={cut.W}x{cut.H}:r={cut.RATE}:d=3','-f','lavfi','-i','sine=d=3:r=48000','-af',f"volume=8dB,aselect='not({lost})'",
                    '-c:v','libx264','-preset','ultrafast','-c:a','aac',str(tmp_path/'holes.mp4')],check=True)
    with pytest.raises(cut.CutError,match='sound'):
        cut.check(tmp_path/'holes.mp4',3)


def test_scenes_lead_into_each_other_in_every_way(tmp_path):
    for name,look in (('a','white'),('b','gray')):
        subprocess.run(['ffmpeg','-nostdin','-y','-v','error','-f','lavfi','-i',f'color={look}:size=1080x1920:rate=30','-frames:v','16','-pix_fmt','yuv420p',str(tmp_path/f'{name}.mp4')],check=True)
    for name in ('voice','bed'):
        tone(tmp_path/f'{name}.wav',len(cut.CHANGES)/3+1)
    cut.titles([],[(0,.1,'x')],tmp_path/'words.ass')
    count=len(cut.CHANGES)+1
    full,_=cut.join([(tmp_path/f'{"ab"[n%2]}.mp4',10) for n in range(count)],count/3,tmp_path,list(cut.CHANGES))
    light=grey(full).mean((1,2))
    assert len(light)==count*10 and light[9]>240 and light[11]<140    # The first change is a clean cut.
    assert all((light[n*10+8]>220)==(n%2==0) for n in range(count))


def test_captions_take_the_colours_of_the_video(tmp_path):
    cut.titles([(0,2,'One two.')],[],tmp_path/'words.ass',colors=dict(back='#102030',ink='#fafafa',main='#b8b8b8',accent='#aabbcc'))
    text=(tmp_path/'words.ass').read_text('utf8')
    assert '&H00CCBBAA&' in text and 'Segoe UI,' in text and ',&H00FAFAFA,&H00FFFFFF,&H00302010,' in text and cut.AMBER not in text


def test_the_silence_at_the_end_of_a_recording_is_measured(tmp_path):
    def take(sound):
        with wave.open(str(tmp_path/'a.wav'),'wb') as out:
            out.setnchannels(1);out.setsampwidth(2);out.setframerate(1000);out.writeframes(numpy.array(sound,'<i2').tobytes())
        return cut.silence(tmp_path/'a.wav')
    assert take([9000]*1000+[40]*700)==pytest.approx(.7,abs=.01) and take([9000]*500)==0 and take([0]*500)==0
