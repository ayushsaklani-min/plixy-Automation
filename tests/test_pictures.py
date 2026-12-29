import io
import json
from urllib.parse import parse_qs,urlsplit
import httpx
import pytest
from PIL import Image
from crew import pictures,program
from crew.pictures import Finder
from crew.sources import Reader,Unreadable


def jpeg(size=(400,300),colour='teal',kind='JPEG'):
    out=io.BytesIO()
    Image.new('RGB',size,colour).save(out,kind)
    return out.getvalue()


def clip(number,tags='car, garage',height=2160,**more):
    size=lambda name:dict(url=f'https://cdn.pixabay.com/v/{number}_{name}.mp4',height=height,size=9_000_000,thumbnail=f'https://cdn.pixabay.com/v/{number}_{name}.jpg')
    return dict(dict(id=number,pageURL=f'https://pixabay.com/videos/id-{number}/',tags=tags,duration=12,user='Ann',
                     videos=dict(large=size('large'),medium=size('medium'),small=size('small'))),**more)


def still(number,tags='car'):
    return dict(id=number,pageURL=f'https://pixabay.com/photos/id-{number}/',tags=tags,user='Bob',imageHeight=3000,
                webformatURL=f'https://pixabay.com/get/{number}_640.jpg',largeImageURL=f'https://pixabay.com/get/{number}_1280.jpg')


def space(name,**more):
    return dict(data=[dict(dict(nasa_id=name,title='A satellite'),**more)],
                links=[dict(href=f'https://images-assets.nasa.gov/image/{name}/{name}~{size}.jpg') for size in ('small','large','orig')])


class Shelf:
    """Pretend libraries."""
    def __init__(self,clips=(),stills=(),nasa=(),broken=()):
        self.clips,self.stills,self.items,self.broken,self.asked=clips,stills,nasa,broken,[]

    def get(self,url,biggest=0,hosts=None):
        parts=urlsplit(url)
        assert parts.hostname in hosts
        query={k:v[0] for k,v in parse_qs(parts.query).items()}
        if 'nasa.gov' in parts.hostname and parts.path=='/search':
            return url,json.dumps(dict(collection=dict(items=list(self.items)))).encode(),'utf8'
        if parts.path.startswith('/api/'):
            self.asked.append(query)
            films='videos' in parts.path
            assert query.get('video_type')=='film' if films else query['image_type']=='photo'
            return url,json.dumps(dict(hits=list(self.clips if films else self.stills))).encode(),'utf8'
        if any(word in url for word in self.broken):
            raise Unreadable('The site answered 404')
        return url,b'\0\0\0\x18ftypmp42' if url.endswith('.mp4') else jpeg(),'utf8'


def finder(shelf):
    return Finder(shelf,lambda:'k'*30)


def look(shelf,tmp_path,skip=(),**scenes):
    return finder(shelf).search(dict(scenes=scenes or {'1':'car garage'},skip=skip,folder=str(tmp_path)))


def test_each_scene_gets_labelled_candidates_with_their_rights(tmp_path):
    found=look(Shelf([clip(n) for n in range(9)],[still(50),still(51),still(52)]),tmp_path)['1']
    assert [c['label'] for c in found]==['1.1','1.2','1.3','1.4','1.5','1.6']
    assert [c['kind'] for c in found]==['video']*4+['photo']*2
    assert (found[0]['page'],found[0]['maker'],found[0]['licence'])==('https://pixabay.com/videos/id-0/','Ann','Pixabay Content License')
    assert Image.open(tmp_path/'scene-1.jpg').size==(6*224,384)


def test_no_picture_is_offered_twice(tmp_path):
    shelf=Shelf([clip(n) for n in range(8)])
    found=look(shelf,tmp_path,skip=['https://pixabay.com/videos/id-0/'],**{'1':'car','2':'car'})
    pages=[c['page'] for scene in found.values() for c in scene]
    assert len(pages)==len(set(pages)) and 'https://pixabay.com/videos/id-0/' not in pages


@pytest.mark.parametrize('bad',[clip(1,'robot, ai generated'),clip(1,'AI, city'),clip(1,height=720),clip(1,duration=2),clip(1,isAiGenerated=True),dict(id=1),
                                clip(1,videos=dict())])
def test_unsuitable_or_broken_items_are_left_out(tmp_path,bad):
    assert [c['number'] for c in look(Shelf([bad,clip(2)]),tmp_path)['1']]==['2']


def test_a_picture_nobody_can_see_is_not_offered(tmp_path):
    found=look(Shelf([clip(1),clip(2)],broken=['v/1_']),tmp_path)['1']
    assert [(c['label'],c['number']) for c in found]==[('1.1','2')]


def test_nasa_is_only_asked_about_space_and_marked_work_is_left_out(tmp_path):
    items=[space('good'),space('theirs',description='Image courtesy of A Studio'),space('face',title='Official portrait')]
    found=look(Shelf([],[],items),tmp_path,**{'1':'satellite orbit','2':'car'})
    assert [(c['number'],c['maker'],c['licence']) for c in found['1']]==[('good','NASA','NASA media usage guidelines')] and found['2']==[]
    assert found['1'][0]['file'].endswith('good~large.jpg')


def test_fewer_words_are_tried_when_nothing_matches():
    assert pictures.tries('Reenactment: a wired box under the driver’s seat')==['wired box driver s seat','wired box','wired']
    assert pictures.tries('the of 17')==[]


@pytest.mark.parametrize('code,words,again',[('400','key',False),('429','too often',False),('500','did not answer',True)])
def test_a_library_that_refuses_is_explained(tmp_path,code,words,again):
    class Refusing(Shelf):
        def get(self,*args,**more):raise Unreadable('The site answered '+code)
    with pytest.raises(program.Failed,match=words) as problem:
        look(Refusing(),tmp_path)
    assert problem.value.again is again and 'k'*30 not in str(problem.value)


def test_a_photo_is_saved_again_as_a_plain_photo(tmp_path):
    shelf=Shelf()
    shelf.get=lambda *a:(a[0],jpeg((900,1600),kind='PNG'),'utf8')
    sha=finder(shelf).save(dict(url='https://pixabay.com/get/1.png',kind='photo',path=str(tmp_path/'a.jpg')))
    assert Image.open(tmp_path/'a.jpg').format=='JPEG' and len(sha)==64 and not list(tmp_path.glob('*.part'))


@pytest.mark.parametrize('kind,raw',[('photo',b'<html>'),('video',b'#EXTM3U\nfile:///secret'),('photo',jpeg()[:200])])
def test_a_file_that_is_not_what_it_says_is_refused(tmp_path,kind,raw):
    shelf=Shelf()
    shelf.get=lambda *a:(a[0],raw,'utf8')
    with pytest.raises(program.Failed) as problem:
        finder(shelf).save(dict(url='x',kind=kind,path=str(tmp_path/'a.x')))
    assert not problem.value.again and not list(tmp_path.iterdir())


@pytest.mark.parametrize('text,good',[('A=1\nPIXABAY_API_KEY='+'a1-'*10+'\n',True),('PIXABAY_API_KEY = "'+'b'*34+'"',True),('PIXABAY_API_KEY=',False),('',False),
    ('sk_other\n12345678-'+'0a'*12+'\n',True),('12345678-'+'0a'*12+'\n12345679-'+'0a'*12,False),('1234567890:'+'0a'*17,False)])
def test_the_key_comes_from_the_owners_file(tmp_path,monkeypatch,text,good):
    monkeypatch.setattr(pictures,'KEYS',tmp_path/'keys.txt')
    (tmp_path/'keys.txt').write_text(text,encoding='utf-8-sig')
    if good:
        assert len(pictures.key())>=30
    else:
        with pytest.raises(program.Failed,match='PIXABAY_API_KEY='):
            pictures.key()


def test_a_redirect_to_another_site_is_never_followed():
    asked=[]
    def answer(request):
        asked.append(request.headers['host'])
        return httpx.Response(302,headers={'location':'https://example.com/x'})
    made=Reader(httpx.Client(transport=httpx.MockTransport(answer)),lambda *a,**k:[(2,1,6,'',('93.184.216.34',443))])
    with pytest.raises(Unreadable,match='site we do not use'):
        made.get('https://pixabay.com/get/1.jpg',hosts=pictures.HOSTS['file'])
    assert asked==['pixabay.com']


def test_searching_happens_in_a_separate_program(tmp_path,monkeypatch):
    seen=[]
    library=pictures.Library(lambda *a:seen.append(a) or {'1':[]})
    assert library.search({'1':'car'},{'x'},tmp_path)=={'1':[]}
    library.save(dict(file='https://cdn.pixabay.com/v.mp4',kind='video'),tmp_path/'v.mp4')
    assert [(module,request['job']) for module,request,_ in seen]==[('crew.pictures','search'),('crew.pictures','save')]


def test_the_same_search_is_asked_once_a_day_and_the_key_is_never_saved(tmp_path):
    shelf,now=Shelf([clip(1)]),[1_000_000.0]
    made=Finder(shelf,lambda:'k'*30,tmp_path/'searches',lambda:now[0])
    ask=lambda:list(made.pixabay('car',True))
    assert ask()==ask() and len(shelf.asked)==1
    saved=list((tmp_path/'searches').iterdir())
    assert len(saved)==1 and 'k'*30 not in saved[0].name+saved[0].read_text('utf8')
    now[0]+=86401
    (tmp_path/'searches'/'half.json').write_text('{"at":')
    ask()
    assert len(shelf.asked)==2 and len(list((tmp_path/'searches').iterdir()))==1
