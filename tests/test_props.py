"""Real 3D things are found, made into plain numbers and filmed."""
import hashlib
import io
import json
import numpy
import pytest
from PIL import Image
from crew import film,program,props,screen
from crew.sources import Unreadable


def jpg(colour,size=(16,16)):
    out=io.BytesIO()
    Image.new('RGB',size,colour).save(out,'JPEG')
    return out.getvalue()


def desk():
    """A small glTF file: one square, twice as wide as high, moved and turned by its node."""
    places=numpy.array([[-1,-.5,0],[1,-.5,0],[1,.5,0],[-1,.5,0]],'<f4')
    raw=places.tobytes()+numpy.array([[0,0,1]]*4,'<f4').tobytes()+numpy.array([[0,1],[1,1],[1,0],[0,0]],'<f4').tobytes()+numpy.array([0,1,2,0,2,3],'<u2').tobytes()
    view=lambda at,long:dict(buffer=0,byteOffset=at,byteLength=long)
    row=lambda v,kind,count,name:dict(bufferView=v,componentType=kind,count=count,type=name)
    doc=dict(scenes=[dict(nodes=[0])],nodes=[dict(translation=[5,3,0],children=[1]),dict(mesh=0,scale=[2,2,2])],meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,NORMAL=1,TEXCOORD_0=2),indices=3,material=0)])],
             buffers=[dict(uri='desk.bin')],bufferViews=[view(0,48),view(48,48),view(96,32),view(128,12)],accessors=[row(0,5126,4,'VEC3'),row(1,5126,4,'VEC3'),row(2,5126,4,'VEC2'),row(3,5123,6,'SCALAR')],
             materials=[dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0),metallicFactor=0))],textures=[dict(source=0)],images=[dict(uri='textures/desk.jpg')])
    return {'desk.gltf':json.dumps(doc).encode(),'desk.bin':raw,'textures/desk.jpg':jpg((200,30,20))}


class Site:
    """Stands in for Poly Haven."""
    def __init__(self):
        self.asked=[]
        about=dict(categories=['furniture'],description='',polycount=2,dimensions=[1500,1500],thumbnail_url='https://cdn.polyhaven.com/t.png',download_count=5)
        self.files={'https://cdn.polyhaven.com/t.png':jpg((90,90,90)),**{f'https://dl.polyhaven.org/{k}':v for k,v in desk().items()},'https://dl.polyhaven.org/c.jpg':jpg((120,80,40)),'https://dl.polyhaven.org/l.hdr':b'#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 1\n\x80\x80\x80\x81'}
        self.files['https://api.polyhaven.com/assets?type=models']=json.dumps(dict(old_desk=dict(about,name='Old Office Desk',tags=['wood']),desk_lamp=dict(about,name='Lamp',tags=['desk']),heavy_desk=dict(about,name='Desk Desk',tags=['office'],polycount=900_000),bear=dict(about,name='Bear',tags=['toy']))).encode()
        self.files['https://api.polyhaven.com/assets?type=textures']=json.dumps(dict(oak=dict(about,name='Oak Boards',tags=['wood']))).encode()
        self.files['https://api.polyhaven.com/assets?type=hdris']=json.dumps(dict(attic=dict(about,name='Attic',tags=['window','room']))).encode()
        row=lambda name:dict(url='https://dl.polyhaven.org/'+name,md5=hashlib.md5(self.files['https://dl.polyhaven.org/'+name]).hexdigest(),size=len(self.files['https://dl.polyhaven.org/'+name]))
        self.about=dict(old_desk=dict(gltf={'2k':dict(gltf=dict(row('desk.gltf'),include={n:row(n) for n in ('desk.bin','textures/desk.jpg')}))}),oak=dict(Diffuse={'2k':dict(jpg=row('c.jpg'))}),attic=dict(hdri={'2k':dict(hdr=row('l.hdr'))}))
        for name,files in self.about.items():self.files['https://api.polyhaven.com/files/'+name]=json.dumps(files).encode()

    def get(self,url,biggest,hosts):
        self.asked.append(url)
        if url not in self.files or len(self.files[url])>biggest or url.split('/')[2] not in hosts:raise Unreadable('no')
        return url,self.files[url],'utf-8'


@pytest.fixture
def shelf(tmp_path):
    finder=props.Finder(Site(),tmp_path/'props',wait=0)
    made=props.Shelf(lambda module,request,seconds:getattr(finder,request['job'])(request),tmp_path/'props')
    made.site=finder.reader
    return made


def test_the_best_match_comes_first_and_heavy_ones_are_left_out(shelf,tmp_path):
    found=shelf.look([dict(name='desk',kind='model',shows='an old office desk'),dict(name='ship',kind='model',shows='pirate ship')],tmp_path/'sheet.jpg')
    assert [c['id'] for c in found['desk']]==['old_desk','desk_lamp'] and found['ship']==[] and Image.open(tmp_path/'sheet.jpg').width>1000


def test_a_model_becomes_plain_triangles_of_size_one(shelf,tmp_path):
    made=shelf.fetch(dict(kind='model',id='old_desk'))
    data=numpy.fromfile(tmp_path/'props'/'model-old_desk'/'part-0.bin','<f4').reshape(-1,8)
    assert made['size']==[1,.5,0] and len(data)==6 and data[:,0].min()==-.5 and data[:,1].max()==.25 and (data[:,5]==1).all() and made['parts'][0]['mean'].startswith('#c')
    before=len(shelf.site.asked)
    assert shelf.fetch(dict(kind='model',id='old_desk'))==made and len(shelf.site.asked)==before    # Loaded only once.


def test_one_hiccup_does_not_cost_a_thing(shelf):
    site,failed=shelf.site,[]
    old=site.get
    def shaky(url,*more):
        if 'desk.bin' in url and not failed:
            failed.append(url)
            raise Unreadable('timeout')
        return old(url,*more)
    site.get=shaky
    assert shelf.fetch(dict(kind='model',id='old_desk'))['size'] and failed


@pytest.mark.parametrize('spoil',['md5','form','id'])
def test_a_damaged_or_strange_file_is_refused_and_not_kept(shelf,tmp_path,spoil):
    site=shelf.site
    if spoil=='md5':site.files['https://dl.polyhaven.org/desk.bin']=b'x'*140
    if spoil=='form':site.files['https://api.polyhaven.com/files/old_desk']=b'{}'
    with pytest.raises(program.Failed):
        shelf.fetch(dict(kind='model',id='../../x' if spoil=='id' else 'old_desk'))
    assert not (tmp_path/'props'/'model-old_desk').exists()


def test_a_model_a_material_and_a_real_light_are_filmed(shelf,tmp_path):
    mine={name:dict(shelf.fetch(dict(kind=kind,id=key)),id=key) for name,kind,key in (('desk','model','old_desk'),('oak','material','oak'),('room','light','attic'))}
    files,kits=shelf.browser(mine)
    page='<script>window.KITS='+json.dumps(kits)+'</script><script>const c=K.canvas(),f=SPACE.box(8,.2,8,0),d=SPACE.model("desk");window.frame=t=>{K.clear(c);SPACE.show(c,{from:[0,.6,3],to:[0,0,0]},[{...d,size:1.6},{shape:f,at:[0,-.9,0],stuff:"oak",tile:2}],{back:"#0000ff",place:"room",ambient:1,sun:[0,1,2]})}</script>'
    red=lambda path:(lambda a:((a[...,0]>a[...,2]*1.5)&(a[...,0]>40)).mean())(numpy.asarray(Image.open(path).convert('RGB'),float))
    screen.draw(page,files,[0],tmp_path/'a',scale=.1)
    film.draw(page,files,[0],tmp_path/'b',scale=.1,props=shelf.film(mine))
    assert red(tmp_path/'a'/'0000.jpg')>.2 and red(tmp_path/'b'/'0000.jpg')>.2 and abs(red(tmp_path/'a'/'0000.jpg')-red(tmp_path/'b'/'0000.jpg'))<.12


def test_a_scene_cannot_name_what_was_not_found_for_it(tmp_path):
    with pytest.raises(screen.Broken,match='no model ship'):
        screen.draw('<script>const s=SPACE.model("ship");window.frame=t=>{}</script>',{},[0],tmp_path)
    light=dict(sun=[1,1,1],sunColor=[1,1,1],sky=[1,1,1],ground=[0,0,0],fog=[0,0,0],place='../secret')
    thing=dict(path='0',shape='a',m=[1]*16,color=[1,1,1],stuff='C:/x')
    row=film.checked({'from':[0,0,1],'to':[0,0,0],'light':light,'things':[thing]},('oak',))
    assert row['light']['place']==row['things'][0]['stuff']==''
