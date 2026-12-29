"""Real 3D models, materials and light from Poly Haven, which gives them away for any use.

Shelf is what Maker uses. Searches and downloads run in a separate program, like the pictures. Only plain numbers and pictures are kept, never files that can hold programs."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import time

import numpy
from PIL import Image,ImageDraw,ImageFont

from crew import program
from crew.pictures import EMPTY,FONT,photo
from crew.sources import Reader,Unreadable

KEEP=Path(os.environ['LOCALAPPDATA'])/'ORCHESTRA'/'crew'/'props'
WEEK=7*86400        # The list of all things is asked for once a week.
AGENT='social-video-maker/1.0'
HOSTS={'api.polyhaven.com','cdn.polyhaven.com','dl.polyhaven.org'}
KINDS=dict(model='models',material='textures',light='hdris')
MODELS,MOST,EACH=8,12,6
BIGGEST=60_000_000  # Bytes of one thing with all its pictures.
TRIANGLES=60_000
ID=re.compile(r'[A-Za-z0-9_-]{1,80}')


def tokens(text):
    return [w for w in re.findall(r'[a-z0-9]+',str(text).casefold()) if w not in EMPTY]


def fits(wanted,item):
    """How well a thing answers the search words. Its name counts most."""
    stem=lambda words:{w[:-1] if len(w)>3 and w.endswith('s') else w for w in words}
    name,tags,rest=stem(tokens(item['name'])),stem(tokens(' '.join(item.get('tags') or []))),stem(tokens(' '.join([*(item.get('categories') or []),item.get('description') or ''])))
    return sum(4*(w in name)+2*(w in tags)+(w in rest) for w in stem(wanted))


class Finder:
    """The part that goes online."""
    def __init__(self,reader=None,keep=KEEP,clock=time.time,wait=2):
        self.wait=wait
        self.reader=reader or Reader(agent=AGENT)
        self.keep=keep
        self.clock=clock

    def get(self,url,biggest=BIGGEST):
        for last in (False,True):    # One hiccup must not cost a thing.
            try:
                return self.reader.get(url,biggest,HOSTS)[1]
            except Unreadable:
                if last:
                    raise program.Failed('the 3D library did not answer') from None
                time.sleep(self.wait)

    def every(self,kind):
        """All things of this kind."""
        path=self.keep/f'all-{kind}.json'
        try:
            if path.stat().st_mtime>self.clock()-WEEK:
                return json.loads(path.read_text('utf8'))
        except (OSError,ValueError):
            pass
        found=json.loads(self.get('https://api.polyhaven.com/assets?type='+KINDS[kind]))
        found={key:{name:item.get(name) for name in ('name','tags','categories','description','polycount','dimensions','thumbnail_url','download_count')} for key,item in found.items() if ID.fullmatch(key)}
        path.parent.mkdir(parents=True,exist_ok=True)
        part=path.with_suffix('.part')
        part.write_text(json.dumps(found),'utf8')
        part.replace(path)
        return found

    def one(self,wish):
        wanted=tokens(wish['shows'])
        found=[(fits(wanted,item),item.get('download_count') or 0,key,item) for key,item in self.every(wish['kind']).items()
               if wish['kind']!='model' or (item.get('polycount') or 0)<=TRIANGLES and 'rigged' not in (item.get('categories') or [])]
        found=sorted((row for row in found if row[0]>1),key=lambda row:row[:2],reverse=True)[:EACH]
        return [dict(id=key,kind=wish['kind'],title=' '.join(tokens(item['name']))[:60],thumb=item['thumbnail_url']) for _,_,key,item in found]

    def look(self,request):
        """Candidates for each wish, and one sheet with a row of numbered pictures for each."""
        answer={}
        for wish in request['wishes']:
            shown=[]
            for item in self.one(wish):
                try:
                    shown.append((item,photo(self.get(item['thumb'],5_000_000)).resize((200,200))))
                except (Unreadable,program.Failed):
                    continue    # Nobody can choose what they cannot see.
            answer[wish['name']]=shown
        rows=[(name,shown) for name,shown in answer.items() if shown]
        page=Image.new('RGB',(EACH*208,max(1,len(rows))*244),'white')
        pen,font=ImageDraw.Draw(page),ImageFont.truetype(FONT,24)
        for y,(name,shown) in enumerate(rows):
            pen.text((6,y*244),name,font=font,fill='black')
            for x,(_,tile) in enumerate(shown):
                page.paste(tile,(x*208,y*244+34))
                pen.rectangle((x*208,y*244+34,x*208+30,y*244+64),fill='black')
                pen.text((x*208+8,y*244+34),str(x+1),font=font,fill='white')
        page.save(request['sheet'],'JPEG',quality=88)
        return {name:[item for item,_ in shown] for name,shown in answer.items()}

    # Downloading

    def file(self,row):
        raw=self.get(row['url'])
        if hashlib.md5(raw).hexdigest()!=row['md5']:
            raise program.Failed('a 3D file was damaged on the way')
        return raw

    def fetch(self,request):
        """One chosen thing, ready for use. It is only loaded once."""
        kind,key=request['kind'],request['id']
        if kind not in KINDS or not ID.fullmatch(key):
            raise program.Failed('there is no such 3D thing',again=False)
        place=self.keep/f'{kind}-{key}'
        if (place/'ready.json').exists():
            return json.loads((place/'ready.json').read_text('utf8'))
        part=self.keep/f'{kind}-{key}.part'
        shutil.rmtree(part,ignore_errors=True)
        part.mkdir(parents=True)
        try:
            files,item=json.loads(self.get('https://api.polyhaven.com/files/'+key)),self.every(kind).get(key) or {}
            ready=getattr(self,kind)(files,item,part)
        except (KeyError,IndexError,TypeError,ValueError,Unreadable):
            shutil.rmtree(part,ignore_errors=True)
            raise program.Failed('a 3D thing has a form we do not know',again=False) from None
        (part/'ready.json').write_text(json.dumps(ready),'utf8')
        shutil.rmtree(place,ignore_errors=True)
        part.replace(place)
        return ready

    def light(self,files,item,place):
        raw=self.file(files['hdri']['2k']['hdr'])
        if not raw.startswith((b'#?RADIANCE',b'#?RGBE')):
            raise ValueError
        (place/'light.hdr').write_bytes(raw)
        small=numpy.asarray(photo(self.get(item['thumbnail_url'],5_000_000)).resize((32,32)),float)
        return dict(kind='light',light='light.hdr',sky=hexed(small[:14].mean((0,1))),ground=hexed(small[20:].mean((0,1))))

    def material(self,files,item,place):
        made=dict(kind='material')
        for name,key in (('color','Diffuse'),('height','Displacement'),('rough','Rough')):
            if key in files:
                picture=photo(self.file(files[key]['2k']['jpg']))
                picture.save(place/f'{name}.jpg',quality=93)
                made[name]=f'{name}.jpg'
                if name=='color':
                    made['mean']=hexed(numpy.asarray(picture.resize((8,8)),float).mean((0,1)))
        made['color']    # Without a colour picture it is no material.
        wide=(item.get('dimensions') or [2000])[0]
        return dict(made,metres=round(max(.1,min(50,wide/1000)),2))

    def model(self,files,item,place):
        row=next(row for size in ('2k','1k') if (row:=files['gltf'].get(size,{}).get('gltf')) and row['size']+sum(f['size'] for f in row['include'].values())<=BIGGEST)
        shape=Model(json.loads(self.file(row)),lambda uri:self.file(row['include'][uri]))
        return shape.save(place)


def hexed(colour):
    return '#'+''.join(f'{max(0,min(255,round(float(v)))):02x}' for v in colour)


class Model:
    """Reads a glTF file. Every thing in it becomes a list of triangles for each material."""
    KIND={5120:'i1',5121:'u1',5122:'<i2',5123:'<u2',5125:'<u4',5126:'<f4'}
    WIDE=dict(SCALAR=1,VEC2=2,VEC3=3,VEC4=4)

    def __init__(self,doc,load):
        self.doc,self.load,self.raw,self.parts=doc,load,{},{}
        for node in doc['scenes'][doc.get('scene',0)]['nodes']:
            self.walk(node,numpy.eye(4),0)
        self.parts={key:numpy.concatenate(rows) for key,rows in self.parts.items()}
        total=sum(len(rows) for rows in self.parts.values())//3
        if not total or total>TRIANGLES*1.5 or len(self.parts)>12:
            raise ValueError
        every=numpy.concatenate([rows[:,:3] for rows in self.parts.values()])
        if not numpy.isfinite(every).all():
            raise ValueError
        low,high=every.min(0),every.max(0)
        self.scale=1/max(1e-6,(high-low).max())
        self.size=[round(float(v),3) for v in (high-low)*self.scale]
        for rows in self.parts.values():    # The longest side is 1, and it stands around its middle.
            rows[:,:3]=(rows[:,:3]-(low+high)/2)*self.scale

    def buffer(self,number):
        if number not in self.raw:
            uri=self.doc['buffers'][number]['uri']
            self.raw[number]=base64.b64decode(uri.split(',',1)[1]) if uri.startswith('data:') else self.load(uri)
        return self.raw[number]

    def numbers(self,which):
        row=self.doc['accessors'][which]
        view,kind,wide=self.doc['bufferViews'][row['bufferView']],numpy.dtype(self.KIND[row['componentType']]),self.WIDE[row['type']]
        step=view.get('byteStride') or kind.itemsize*wide
        data=numpy.ndarray((row['count'],wide),kind,self.buffer(view['buffer']),view.get('byteOffset',0)+row.get('byteOffset',0),(step,kind.itemsize)).astype(float)
        return data/numpy.iinfo(kind).max if row.get('normalized') else data

    def walk(self,number,above,deep):
        if deep>20:
            raise ValueError
        node=self.doc['nodes'][number]
        if 'matrix' in node:
            own=numpy.array(node['matrix'],float).reshape(4,4).T
        else:
            x,y,z,w=node.get('rotation',(0,0,0,1))
            own=numpy.eye(4)
            own[:3,:3]=numpy.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],[2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],[2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])*numpy.array(node.get('scale',(1,1,1)))
            own[:3,3]=node.get('translation',(0,0,0))
        here=above@own
        for piece in self.doc['meshes'][node['mesh']]['primitives'] if 'mesh' in node else ():
            if piece.get('mode',4)!=4:
                continue
            has=piece['attributes']
            places=self.numbers(has['POSITION'])
            order=self.numbers(piece['indices']).astype(int).ravel() if 'indices' in piece else numpy.arange(len(places))
            turned=self.numbers(has['NORMAL'])@numpy.linalg.inv(here[:3,:3]) if 'NORMAL' in has else numpy.zeros((len(places),3))
            turned/=numpy.maximum(numpy.linalg.norm(turned,axis=1,keepdims=True),1e-9)
            flat=self.numbers(has['TEXCOORD_0']) if 'TEXCOORD_0' in has else numpy.zeros((len(places),2))
            rows=numpy.column_stack([places@here[:3,:3].T+here[:3,3],turned,flat[:,0],1-flat[:,1]])[order[:len(order)//3*3]]
            self.parts.setdefault(piece.get('material',-1),[]).append(rows)
        for child in node.get('children',()):
            self.walk(child,here,deep+1)

    def picture(self,where,alpha=False):
        """A picture of a material, opened and made anew by our code."""
        image=self.doc['images'][self.doc['textures'][where['index']]['source']]
        raw=self.load(image['uri'])
        if not alpha:
            return photo(raw)
        found=Image.open(io.BytesIO(raw),formats=('JPEG','PNG','WEBP'))
        if found.width*found.height>60_000_000:
            raise ValueError
        return found.convert('RGBA')

    def save(self,place):
        parts=[]
        for n,(number,rows) in enumerate(self.parts.items()):
            look=self.doc['materials'][number] if number>=0 else {}
            base,holes=look.get('pbrMetallicRoughness',{}),look.get('alphaMode','OPAQUE')!='OPAQUE'
            rows.astype('<f4').tofile(place/f'part-{n}.bin')
            factor=base.get('baseColorFactor',(1,1,1,1))
            part=dict(data=f'part-{n}.bin',tint=[max(0,min(1,float(v))) for v in factor[:3]],metal=float(base.get('metallicFactor',1)),rough=float(base.get('roughnessFactor',1)),holes=holes,mean='#cccccc')
            if 'baseColorTexture' in base:
                picture=self.picture(base['baseColorTexture'],holes)
                part['color']=f'color-{n}.{"png" if holes else "jpg"}'
                picture.save(place/part['color'],**({} if holes else dict(quality=93)))
                small=picture.copy()
                small.thumbnail((512,512))
                part['look']=f'look-{n}.{"png" if holes else "jpg"}'
                small.save(place/part['look'])
                part['mean']=hexed(numpy.asarray(small.convert('RGB').resize((8,8)),float).mean((0,1)))
            for name,where in (('arm',base.get('metallicRoughnessTexture')),('normal',look.get('normalTexture'))):
                if where:
                    part[name]=f'{name}-{n}.jpg'
                    self.picture(where).save(place/part[name],quality=95)
            parts.append(part)
        return dict(kind='model',size=self.size,parts=parts)


class Shelf:
    """The models, materials and lights Maker may use."""
    def __init__(self,run=program.run,keep=KEEP):
        self.run,self.keep=run,keep

    def look(self,wishes,sheet):
        return self.run('crew.props',dict(job='look',wishes=wishes,sheet=str(sheet)),150)

    def fetch(self,item):
        return self.run('crew.props',dict(job='fetch',kind=item['kind'],id=item['id']),300)

    def there(self,prop):
        return (self.place(prop)/'ready.json').is_file()

    def place(self,prop):
        return self.keep/f"{prop['kind']}-{prop['id']}"

    def browser(self,props):
        """What the preview needs: files, and a short list that explains them."""
        files,kits={},{}
        for name,prop in props.items():
            place,kit=self.place(prop),dict(kind=prop['kind'])
            if prop['kind']=='model':
                kit['parts']=[]
                for n,part in enumerate(prop['parts']):
                    files[f'prop_{name}_{n}']=place/part['data']
                    if 'look' in part:
                        files[f'prop_{name}_{n}_look']=place/part['look']
                    kit['parts'].append(dict(data=f'prop_{name}_{n}',look=f'prop_{name}_{n}_look' if 'look' in part else '',color=hexed([255*v**(1/2.2) for v in part['tint']]),metal=part['metal'] if 'arm' not in part else 0,shine=round(1-part['rough'],2) if 'arm' not in part else .3))
            elif prop['kind']=='material':
                kit['color']=prop['mean']
            else:
                kit.update(sky=prop['sky'],ground=prop['ground'])
            kits[name]=kit
        return files,kits

    def film(self,props):
        """What Blender needs, by the names a scene may use."""
        found={}
        for name,prop in props.items():
            full=lambda row:{key:str(self.place(prop)/row[key]) for key in ('color','arm','normal','height','rough','light') if isinstance(row.get(key),str)}
            if prop['kind']=='model':
                for n,part in enumerate(prop['parts']):
                    found[f'{name}_{n}']=dict(full(part),holes=part['holes'],metal=part['metal'],coarse=part['rough'])
            else:
                found[name]=dict(full(prop),**(dict(metres=prop['metres']) if prop['kind']=='material' else {}))
        return found


if __name__=='__main__':
    program.serve(lambda request:getattr(Finder(),dict(look='look',fetch='fetch')[request['job']])(request))
