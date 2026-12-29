import json
import time
import numpy
import pytest
from PIL import Image,ImageDraw
from crew import cut,screen

MOVES='<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.back(c,"#102040","#301050");K.light(c,200+t*300,900,300,"#ffcc44");K.words(c,t,[[{w:"Hello",at:0},{w:"there",at:.2,color:"#66ddff"}]])}</script>'


def test_a_scene_becomes_a_clip_of_exact_length(tmp_path):
    screen.clip(MOVES,{},31,tmp_path/'a.mp4')
    found=cut.facts(tmp_path/'a.mp4')['streams'][0]
    assert (found['width'],found['height'],found['nb_frames'],found['r_frame_rate'])==(1080,1920,'31','30/1') and not (tmp_path/'a').exists()


def test_the_same_second_always_gives_the_same_picture_and_the_words_are_known(tmp_path):
    said=screen.draw(MOVES,{},[.5,1,.5],tmp_path,scale=.3,words=True)
    files=sorted(tmp_path.glob('*.jpg'))
    assert files[0].read_bytes()==files[2].read_bytes()!=files[1].read_bytes()
    assert said['words'][0].split()==['Hello','there'] and said['errors']==[] and screen.movement(files)>1


def test_code_from_chatgpt_reaches_nothing(tmp_path,monkeypatch):
    monkeypatch.setenv('SOME_TOKEN','hidden')
    secret=tmp_path/'secret.txt'
    secret.write_text('hidden')
    Image.new('RGB',(9,9)).save(tmp_path/'secret.png')
    where=tmp_path.as_posix()
    said=screen.draw('''<script>const N=[];const no=async(name,f)=>{try{const v=await Promise.race([f(),new Promise((_,n)=>setTimeout(n,900))]);N.push(name+' '+v)}catch{}};
        const c=K.canvas();window.frame=async t=>{
        await no('internet',()=>fetch('https://example.com'));await no('laptop',()=>fetch('http://127.0.0.1:80'));await no('file',()=>fetch('file:///WHERE/secret.txt'));
        await no('picture',()=>new Promise((y,n)=>{const i=new Image();i.onload=()=>y(1);i.onerror=n;i.src='file:///WHERE/secret.png'}));
        await no('web picture',()=>new Promise((y,n)=>{const i=new Image();i.onload=()=>y(1);i.onerror=n;i.src='https://www.google.com/favicon.ico'}));
        await no('socket',()=>new Promise((y,n)=>{const w=new WebSocket('wss://example.com');w.onopen=()=>y(1);w.onerror=n}));
        await no('eval',async()=>eval('1'));await no('window',async()=>{if(!window.open('https://example.com'))throw 1;return 1});await no('storage',async()=>localStorage.length);
        await no('programs',async()=>{if(typeof process==='undefined'&&typeof require==='undefined')throw 1;return 1});
        c.fillText('found:'+N.join(','),10,10)}</script>'''.replace('WHERE',where),{},[0],tmp_path/'out',scale=.2,words=True)
    assert said['words'][0].strip()=='found:'


@pytest.mark.parametrize('html,why',[
    ('<script>window.frame=t=>{while(true){}}</script>','never ended'),('<p>no script</p>','window.frame is missing'),('<script>window.frame=t=>{nothing.here()}</script>','nothing is not defined'),
    ('<script>window.frame=(t=>{</script>','window.frame is missing'),('',"empty"),('x'*90_000,'too long')],ids=['endless','no script','wrong name','wrong code','empty','long'])
def test_broken_code_is_explained(tmp_path,html,why):
    begin=time.time()
    with pytest.raises(screen.Broken,match=why):
        screen.draw(html,{},[0],tmp_path)
    assert time.time()-begin<30


@pytest.mark.parametrize('body,why',[('K.back(c,"#203050","#302050")','nothing moves'),('c.fillRect(0,0,9,9)','black')])
def test_a_scene_that_stands_still_or_is_black_is_refused(tmp_path,body,why):
    with pytest.raises(screen.Broken,match=why):
        screen.clip(f'<script>const c=K.canvas();window.frame=t=>{{{body}}}</script>',{},50,tmp_path/'a.mp4')


def test_a_quiet_hold_never_costs_a_whole_scene(tmp_path):
    screen.clip('<script>const c=K.canvas();window.frame=t=>{K.back(c,"#203050","#302050");c.fillStyle="#ffcc44";c.fillRect(100+600*Math.min(t,1),600,300,300)}</script>',{},90,tmp_path/'a.mp4')
    assert cut.facts(tmp_path/'a.mp4')['streams'][0]['nb_frames']=='90'


@pytest.mark.parametrize('said,count,why',[('',300,''),('freeze_start: 1\nfreeze_duration: 3.5\nfreeze_end: 4.5',300,''),('freeze_start: 1\nfreeze_duration: 4.2\nfreeze_end: 5.2',300,'nothing moves'),
    ('freeze_start: 7\n',330,''),('freeze_start: 5.5\n',300,'nothing moves'),('freeze_start: 0\n',50,'nothing moves'),('black_start: 1',300,'black')])
def test_what_counts_as_standing_still(said,count,why):
    if why:
        with pytest.raises(screen.Broken,match=why):
            screen.lively(said,count)
    else:
        screen.lively(said,count)


def pictures(folder,*boxes):
    """Dark pictures with a pattern in these boxes."""
    folder.mkdir()
    for n,box in enumerate(boxes):
        page=Image.new('RGB',(270,480),(18,25,29))
        pen=ImageDraw.Draw(page)
        for y in range(box[1],box[3],6):pen.line((box[0],y,box[2],y),fill=(230,230,220),width=2)
        page.save(folder/f'{n}.png')
    return sorted(folder.glob('*.png'))


def test_how_much_of_the_screen_is_used_is_measured(tmp_path):
    for name,box,whole,low in (('none',(0,0,0,0),0,0),('all',(0,0,270,480),1,1),('top',(0,0,270,240),.5,0),('low',(0,330,270,480),.31,1)):
        assert screen.filled(pictures(tmp_path/name,*[box]*3))==(pytest.approx(whole,abs=.06),pytest.approx(low,abs=.12))
    assert screen.filled(pictures(tmp_path/'once',(0,0,270,480),*[(0,0,0,0)]*4))==(0,0) and screen.filled([])==(0,0)    # One full moment is not enough.


def test_a_plain_hill_is_something_and_a_soft_glow_is_nothing(tmp_path):
    for name,colour in (('hill',(45,110,100)),('glow',(34,40,46))):
        page=Image.new('RGB',(270,480),(18,25,29))
        ImageDraw.Draw(page).rectangle((0,320,270,480),fill=colour)
        page.save(tmp_path/f'{name}.png')
    assert screen.filled([tmp_path/'hill.png'])[1]==1 and screen.filled([tmp_path/'glow.png'])[1]<.15


def test_scenes_with_the_same_layout_are_found(tmp_path):
    one,same,other=pictures(tmp_path/'a',(40,60,230,240)),pictures(tmp_path/'b',(44,62,232,238)),pictures(tmp_path/'c',(0,300,140,480))
    assert screen.like(one,same)>.85 and screen.like(one,other)<.2 and screen.like(one,[])==0


def test_drawings_reach_the_scene(tmp_path):
    Image.new('RGB',(40,40),(250,10,10)).save(tmp_path/'red.png')
    screen.draw('<script>const c=K.canvas();window.frame=t=>K.cover(c,IMG.main)</script>',dict(main=tmp_path/'red.png'),[0],tmp_path/'o',scale=.1)
    assert Image.open(tmp_path/'o'/'0000.jpg').getpixel((50,90))[0]>230


def test_an_object_is_taken_off_its_green_background(tmp_path):
    picture=Image.new('RGB',(300,300),(4,248,6))
    ImageDraw.Draw(picture).ellipse((100,80,200,240),fill=(200,60,90))
    picture.save(tmp_path/'a.png')
    assert screen.cutout(tmp_path/'a.png',tmp_path/'b.png')
    made=Image.open(tmp_path/'b.png')
    assert made.size==(101,161) and made.getpixel((50,80))==(200,60,90,255) and made.getpixel((1,1))[3]==0
    Image.new('RGB',(300,300),(20,20,90)).save(tmp_path/'c.png')
    assert not screen.cutout(tmp_path/'c.png',tmp_path/'d.png')


def test_every_effect_of_the_kit_draws_something(tmp_path):
    calls=['K.light(c,500,500,200,"#fff")','K.spark(c,500,500,99,"#f00")','K.line(c,[[100,100],[900,900]],{draw:.6})','K.flow(c,[[100,100],[900,900]],t)','K.smoke(c,500,900,t,{alpha:.6})','K.dust(c,t,{alpha:1,size:30})',
           'K.burst(c,500,500,t,.3)','K.ring(c,500,500,t,.3)','K.camera(c,{zoom:2,shift:K.shake(t,.3)},()=>K.box(c,300,700,400,400))','K.picture(c,IMG.a,{width:400,shadow:20})','K.words(c,t,[{size:150,words:[{w:"Wide words that must shrink to fit",at:0}]}])',
           'c.fillStyle="#fff";c.font="90px Segoe UI";c.fillText(K.count(t,0,1,0,1234)+K.type("abc",t,0),90,500)','{const [x,y,s]=K.point3(.5,.2,.3,{turn:t});K.light(c,x,y,99*s,"#0ff")}']
    Image.new('RGB',(40,40),(250,10,10)).save(tmp_path/'red.png')
    html='<script>const c=K.canvas();const all=['+','.join(f't=>{{{call}}}' for call in calls)+'];window.frame=n=>{K.clear(c);all[n](.55)}</script>'
    assert screen.draw(html,dict(a=tmp_path/'red.png'),list(range(len(calls))),tmp_path/'o',scale=.25)['errors']==[]
    for call,path in zip(calls,sorted((tmp_path/'o').glob('*.jpg'))):
        assert numpy.asarray(Image.open(path)).max()>60,call


def test_every_spoken_word_appears_when_it_is_said(tmp_path):
    say=[dict(w=w,at=i*.4,end=i*.4+.3) for i,w in enumerate('AI runs on power. Somebody has to make it, every single day.'.split())]
    html=f'<script>window.SAY={json.dumps(say)};const c=K.canvas();window.frame=t=>{{K.clear(c);K.say(c,t,{{bright:["power"]}})}}</script>'
    said=screen.draw(html,{},[.1,1.4,2.1,4.75],tmp_path,scale=.25,words=True)['words']
    assert [text.split() for text in said]==[['AI'],['AI','runs','on','power.'],['Somebody','has'],['every','single','day.']]


@pytest.mark.parametrize('name',['idea','place','paper'])
def test_the_examples_for_chatgpt_run_and_move(tmp_path,name):
    Image.effect_noise((200,350),60).convert('RGB').save(tmp_path/'main.png')
    say=[dict(w=w,at=.1+i*.4,end=.4+i*.4) for i,w in enumerate('Somebody learns that electricity is the answer.'.split())]
    html=f'<script>window.SAY={json.dumps(say)};window.LONG=5</script>'+(screen.STAGE.parent/'examples'/f'{name}.html').read_text('utf8')
    assert screen.draw(html,dict(main=tmp_path/'main.png'),[.2,1.4,2.6,4.8],tmp_path/'o',scale=.2)['errors']==[]
    assert screen.movement(sorted((tmp_path/'o').glob('*.jpg')))>3


def test_a_busy_laptop_gets_a_second_try_with_more_time(tmp_path,monkeypatch):
    given=[]
    def run(command,input,**more):
        given.append(json.loads(input)['seconds'])
        class Done:stdout=json.dumps(dict(problem=screen.SLOW) if len(given)==1 else dict(frames=1,errors=[],words=[])).encode()
        return Done
    monkeypatch.setattr(screen.subprocess,'run',run)
    assert screen.draw(MOVES,{},[0],tmp_path)['frames']==1 and given[1]==3*given[0]
    given.clear()
    monkeypatch.setattr(screen.json,'loads',lambda text:dict(seconds=1,problem=screen.SLOW))
    with pytest.raises(screen.Broken,match='too long'):
        screen.draw(MOVES,{},[0],tmp_path)
    assert len(given)==2


def test_a_browser_that_never_answers_gets_a_second_try_too(tmp_path,monkeypatch):
    """The whole laptop was busy, so the browser could not even say that it was slow."""
    given=[]
    def run(command,input,**more):
        given.append(json.loads(input)['seconds'])
        if len(given)!=2:
            raise screen.subprocess.TimeoutExpired('node',1)
        class Done:stdout=json.dumps(dict(frames=1,errors=[],words=[])).encode()
        return Done
    monkeypatch.setattr(screen.subprocess,'run',run)
    assert screen.draw(MOVES,{},[0],tmp_path)['frames']==1 and given[1]==3*given[0]
    with pytest.raises(cut.CutError,match='stopped'):    # Not the fault of the scene, so ChatGPT is not asked to repair it.
        screen.draw(MOVES,{},[0],tmp_path)
    assert len(given)==4


def sheet(path,back=(0,255,0),places=((60,90),(560,100),(70,600),(570,590)),many=4):
    """A character in poses: a body with a head that is different each time."""
    page=Image.new('RGB',(1000,1000),back)
    pen=ImageDraw.Draw(page)
    for n,(x,y) in enumerate(places[:many]):
        pen.rectangle((x+50,y+100,x+250,y+300),fill=(170,80,30))
        pen.ellipse((x+90+n*8,y,x+210+n*8,y+120),fill=(200,40,60+n*50))
    page.save(path)
    return path


def test_four_poses_are_cut_out_and_lie_exactly_over_each_other(tmp_path):
    files=[tmp_path/f'cat_{n}.png' for n in range(1,5)]
    assert screen.poses(sheet(tmp_path/'sheet.png'),files)
    seen=[numpy.asarray(Image.open(f).convert('RGBA'),int) for f in files]
    assert len({s.shape for s in seen})==1
    body=[numpy.argwhere((abs(s[...,:3]-[170,80,30]).sum(2)<60)&(s[...,3]>200)) for s in seen]
    for part in body[1:]:
        assert abs(part.min(0)-body[0].min(0)).max()<=4 and abs(part.max(0)-body[0].max(0)).max()<=4
    assert not (seen[0]==seen[3]).all() and all((s[0,0,3],s[-1,-1,3])==(0,0) or s[...,3].min()==0 for s in seen)


@pytest.mark.parametrize('wrong',[dict(back=(200,200,200)),dict(many=3)])
def test_a_sheet_without_four_poses_is_refused(tmp_path,wrong):
    assert not screen.poses(sheet(tmp_path/'sheet.png',**wrong),[tmp_path/f'{n}.png' for n in range(4)])


def test_a_character_breathes_and_changes_its_pose(tmp_path):
    for n,color in enumerate(('red','blue'),1):
        Image.new('RGBA',(200,300),color).save(tmp_path/f'cat_{n}.png')
    html='<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.act(c,[IMG.cat_1,IMG.cat_2],t,[[0,0],[1,1]],{width:500,y:900})}</script>'
    assert screen.draw(html,{f'cat_{n}':tmp_path/f'cat_{n}.png' for n in (1,2)},[0,.7,1.6],tmp_path/'o',scale=.25)['errors']==[]
    first,second,third=[numpy.asarray(Image.open(p),int) for p in sorted((tmp_path/'o').glob('*.jpg'))]
    middle=lambda p:p[p.shape[0]*900//1920,p.shape[1]//2]
    assert middle(first)[0]>200 and middle(third)[2]>200 and middle(third)[0]<60
    assert abs(first-second).max()>100    # It breathes, in the same pose.


def test_a_drawing_that_ends_in_a_hard_line_is_noticed(tmp_path):
    page=Image.new('RGBA',(300,300));page.paste((90,40,20,255),(40,60,260,300));page.save(tmp_path/'bust.png')
    assert screen.cut_sides(tmp_path/'bust.png')==['bottom']


def test_a_strip_that_a_scene_leaves_empty_is_measured(tmp_path):
    Image.new('RGB',(100,200),'black').save(tmp_path/'dark.png')
    page=Image.new('RGB',(100,200),(90,40,120));page.save(tmp_path/'full.png')
    page.paste(screen.EMPTY,(0,0,3,200));page.save(tmp_path/'strip.png')
    assert screen.empty([tmp_path/'dark.png',tmp_path/'full.png'])==0 and screen.empty(tmp_path.glob('*.png'))==.03


def test_spoken_words_and_own_words_are_told_apart(tmp_path):
    html='<script>window.SAY=[{w:"Hello",at:0,end:1}];const c=K.canvas();window.frame=t=>{K.clear(c);K.say(c,t);c.font="90px Georgia";c.fillText("Something else entirely",90,900)}</script>'
    found=screen.draw(html,{},[.5],tmp_path,scale=.25,words=True)
    assert found['said']==['Hello'] and list(found['own'][0])==['Something else entirely']


@pytest.mark.parametrize('back',[(4,248,6),(25,205,70)])
def test_soft_edges_keep_none_of_the_background(tmp_path,back):
    """Fur and hair are half see-through, so the green behind them has to be taken out of their colour."""
    fur=numpy.array([225,205,190]) if back[0]<9 else numpy.array([235,140,60])
    solid=numpy.zeros((200,200))
    solid[50:150,50:150]=1
    solid[50:150,40:50]=numpy.linspace(0,1,10)
    picture=solid[...,None]*fur+(1-solid[...,None])*numpy.array(back)
    Image.fromarray(picture.round().astype('uint8')).save(tmp_path/'a.png')
    made=screen.keyed(tmp_path/'a.png').astype(float)
    soft=(solid>.3)&(solid<.95)
    assert abs(made[soft][:,:3]-fur).max()<26 and abs(made[soft][:,3]/255-solid[soft]).max()<.16


def test_the_tips_of_fur_do_not_turn_yellow_and_white_hair_stays_white(tmp_path):
    picture=numpy.full((200,200,3),(4,248,6),'uint8')
    picture[60:150,60:150]=235,140,60
    picture[60:150,57:60]=200,215,50    # A tip as ChatGPT draws it, with green in it
    picture[100:103,150:190]=250,250,250    # A white whisker
    Image.fromarray(picture).save(tmp_path/'a.png')
    made=screen.keyed(tmp_path/'a.png').astype(int)
    red,green,blue,solid=made[100,58]
    assert solid<30 or green<red*.75
    assert (made[101,155:185,:3]>235).all() and (made[101,155:185,3]>235).all()


DEEP='<script>const c=K.canvas(),S=SPACE,a=S.box(1,1,1,.1),b=S.ball(.5);window.frame=t=>{K.clear(c);const spot=S.show(c,{from:[3,2,5],to:[0,.5,0]},[{shape:S.land(20,(x,z)=>.1*Math.sin(x)),color:"#88aa66"},{shape:a,at:[0,.6,0],turn:[0,t,0],color:"#cc4422"},{parts:[{shape:b},{shape:S.tube(.2,0,.6),at:[0,.7,0]},{shape:S.rope([[0,0,0],[1,1,0],[2,0,0]],.05)}],at:[-1,.5,0],color:"#2244cc"}],{back:"#bfe3f5"});c.font="60px Arial";c.fillText("top",...spot([0,1.2,0]).slice(0,2))}</script>'


def test_a_3d_scene_has_light_shadow_and_labels_and_is_the_same_every_time(tmp_path):
    said=screen.draw(DEEP,{},[0,1,0],tmp_path,scale=.3,words=True)
    files=sorted(tmp_path.glob('*.jpg'))
    first,second,again=(numpy.asarray(Image.open(f).convert('RGB'),float) for f in files)
    assert said['errors']==[] and said['words'][0].strip()=='top'
    assert abs(first-again).max()<8 and abs(first-second).mean()>.3
    red=(first[...,0]>first[...,1]+50)&(first[...,0]>first[...,2]+50)
    assert red.mean()>.02 and first[red].sum(1).max()>first[red].sum(1).min()*1.4    # One side is in the light and another is not.


@pytest.mark.parametrize('bad,why',[('SPACE.box(0,1,1)','sizes above 0'),('SPACE.rope([[0,0,0]])','at least 2 points'),('SPACE.pushed([[0,0]])','outline')])
def test_a_wrong_shape_is_explained(tmp_path,bad,why):
    with pytest.raises(screen.Broken,match=why):
        screen.draw('<script>const c=K.canvas();window.frame=t=>{const s='+bad+'}</script>',{},[0],tmp_path,scale=.2)


def test_a_3d_thing_without_a_shape_or_a_camera_without_numbers_is_explained(tmp_path):
    for call,why in (('SPACE.show(c,{},[{at:[0,0,0]}])','needs a shape'),('SPACE.show(c,{from:[0,NaN,3]},[])','needs numbers')):
        with pytest.raises(screen.Broken,match=why):
            screen.draw('<script>const c=K.canvas();window.frame=t=>{'+call+'}</script>',{},[0],tmp_path,scale=.2)


def test_a_character_keeps_its_shape_whatever_movement_is_asked(tmp_path):
    """Maker once wrote breathe:2.4, and the man filled the whole picture."""
    Image.new('RGBA',(200,300),(255,0,0,255)).save(tmp_path/'man.png')
    html='<script>const c=K.canvas();window.frame=t=>{K.clear(c);K.alive(c,IMG.man,t,{width:400,height:600,y:900,breathe:2.4,sway:1.6})}</script>'
    screen.draw(html,dict(man=tmp_path/'man.png'),[.3,.7,1.2,2.1,3],tmp_path/'out',scale=.25)
    for file in (tmp_path/'out').glob('*.jpg'):
        rows,cols=numpy.where(numpy.asarray(Image.open(file).convert('RGB'))[:,:,0]>120)
        assert 95<=numpy.ptp(cols)<=125 and 140<=numpy.ptp(rows)<=165


def test_a_whole_sentence_can_be_there_from_its_first_word(tmp_path):
    say=[dict(w=w,at=.1+i*.4,end=.4+i*.4) for i,w in enumerate('This font is an operating system. Nobody believes it.'.split())]
    html=f'<script>window.SAY={json.dumps(say)};const c=K.canvas();window.frame=t=>{{K.clear(c);K.say(c,t,{{whole:true,most:8,wide:19}})}}</script>'
    said=screen.draw(html,{},[.2,2.2,2.7],tmp_path,scale=.25,words=True)['words']
    assert [text.split() for text in said]==['This font is an operating system.'.split()]*2+['Nobody believes it.'.split()]
