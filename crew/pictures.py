"""Finds real footage and photos that we may use, and keeps the facts that prove it.

Library is what Maker uses. It runs the searches and downloads in a separate program, like the page reader."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote,urlencode

from PIL import Image,ImageDraw,ImageFont,ImageOps

from crew import program
from crew.settings import KEYS
from crew.sources import Reader,Unreadable

SEARCHES=Path(os.environ['LOCALAPPDATA'])/'ORCHESTRA'/'crew'/'searches'
DAY=86400           # Pixabay asks everyone to keep search results this long instead of asking again.
KEY=re.compile(r'(?m)^\s*(?:PIXABAY_API_KEY\s*=\s*["\']?([\w-]{20,80})["\']?|(\d{5,}-[0-9a-f]{20,}))\s*$')    # The second form is a key without its name.
HOSTS=dict(api={'pixabay.com','images-api.nasa.gov'},file={'pixabay.com','cdn.pixabay.com','images-assets.nasa.gov'})
LICENCE=dict(Pixabay='Pixabay Content License',NASA='NASA media usage guidelines')
SPACE=re.compile(r'(?i)\b(nasa|space|satellites?|orbit\w*|planets?|moon|mars|mercury|rockets?|asteroids?|comets?|telescopes?|galax\w+|spacecraft)\b')
# NASA marks work that belongs to someone else in the text beside it, and people keep rights to their own picture.
NOT_OURS=re.compile(r'(?i)copyright|©|\(c\)|courtesy|used with permission|portrait|\bcrew\b')
MACHINE=re.compile(r'(?i)\b(ai|ai[- ]?generated|generative|midjourney|stable diffusion|artificial intelligence generated)\b')
EMPTY=set('a an the of and or in on at to with by for from is are was were his her their its into then close-up closeup reenactment photo photos picture '
          'beside behind under scene show use shot video clip instead different another please change'.split())
CLIPS,PHOTOS,EACH=4,2,6
BIGGEST_FILE=150_000_000
TILE=(216,384)
FONT='C:/Windows/Fonts/segoeuib.ttf'


def key():
    """The owner's free Pixabay key. It is never saved, shown or passed on."""
    if KEYS is None:
        raise program.Failed('Set key_file in .env.local.json first.',again=False)
    try:
        found={named or bare for named,bare in KEY.findall(KEYS.read_text(encoding='utf-8-sig'))}
    except OSError:
        found=set()
    if len(found)!=1:
        raise program.Failed('there is no Pixabay key yet. Add a line with PIXABAY_API_KEY= to your configured key file',again=False)
    return found.pop()


def tries(words):
    """Search words, then fewer of them, because a library shows nothing when one word does not match."""
    useful=[w for w in re.findall(r"[\w-]+",words.casefold()) if w not in EMPTY and not w.isdigit()][:5]
    return list(dict.fromkeys(' '.join(useful[:n]) for n in (5,2,1) if useful))


def candidate(library,kind,number,page,maker,about,thumb,file):
    clean=lambda text,limit:' '.join(re.sub(r'[^\w ,.\'-]',' ',str(text)).split())[:limit]
    return dict(id=re.sub(r'[^\w-]','_',f'{library}-{kind}-{number}'.lower())[:80],library=library,kind=kind,number=clean(number,24),page=page,
                maker=clean(maker,40) or 'unknown',about=clean(about,120),licence=LICENCE[library],thumb=thumb,file=file)


class Finder:
    """The part that goes online."""
    def __init__(self,reader=None,secret=key,searches=None,clock=time.time):
        self.reader=reader or Reader()
        self.secret=secret
        self.searches=searches
        self.clock=clock

    def api(self,url):
        try:
            return json.loads(self.reader.get(url,hosts=HOSTS['api'])[1])
        except Unreadable as problem:
            code=str(problem)[-3:]
            if code in ('400','401','403'):
                raise program.Failed('a picture library refused the search. Check the Pixabay key',again=False) from None
            if code=='429':
                raise program.Failed('Pixabay says we asked too often. Try again in a few minutes',again=False) from None
            raise program.Failed('a picture library did not answer') from None
        except ValueError:
            raise program.Failed('a picture library gave a broken answer') from None

    def kept(self,url):
        """A Pixabay search, or the answer we already have from the last day. The key is added last, so it is never saved."""
        path=self.searches and self.searches/(hashlib.sha256(url.encode()).hexdigest()[:24]+'.json')
        if path:
            path.parent.mkdir(parents=True,exist_ok=True)
            for old in path.parent.iterdir():
                try:
                    fresh=json.loads(old.read_text('utf8'))['at']>self.clock()-DAY
                except (ValueError,KeyError):
                    fresh=False    # Cut off while it was being saved.
                if not fresh:
                    old.unlink()
            if path.exists():
                return json.loads(path.read_text('utf8'))['found']
        found=self.api(url+'&key='+self.secret())
        if path:
            path.write_text(json.dumps(dict(at=self.clock(),found=found)),'utf8')
        return found

    def pixabay(self,words,clips):
        """Real film or photos. Drawings and animations are filtered out by Pixabay itself."""
        extra=dict(video_type='film') if clips else dict(image_type='photo',orientation='vertical')
        found=self.kept(f"https://pixabay.com/api/{'videos/' if clips else ''}?"+urlencode(dict(q=words[:100],safesearch='true',per_page=30,**extra)))
        for hit in found.get('hits',[]):
            try:
                if MACHINE.search(hit['tags']) or hit.get('isAiGenerated'):
                    continue
                if clips:
                    sizes=[hit['videos'].get(name) or {} for name in ('large','medium')]
                    best=next((s for s in sizes if s.get('url') and s['height']>=1080 and s['size']<=BIGGEST_FILE),None)
                    if best and hit['duration']>=3:
                        yield candidate('Pixabay','video',hit['id'],hit['pageURL'],hit['user'],hit['tags'],hit['videos']['small']['thumbnail'],best['url'])
                elif hit['imageHeight']>=1200:
                    yield candidate('Pixabay','photo',hit['id'],hit['pageURL'],hit['user'],hit['tags'],hit['webformatURL'],hit['largeImageURL'])
            except (KeyError,TypeError):
                continue    # One odd item does not spoil the search.

    def nasa(self,words):
        found=self.api('https://images-api.nasa.gov/search?'+urlencode(dict(q=words,media_type='image',page_size=30)))
        for item in found.get('collection',{}).get('items',[]):
            try:
                facts=item['data'][0]
                if NOT_OURS.search(json.dumps(facts,ensure_ascii=False)):
                    continue
                files={re.search(r'~(\w+)\.jpe?g$',link['href'])[1]:quote(link['href'],safe=':/~%') for link in item['links']
                       if re.search(r'~(\w+)\.jpe?g$',link['href'])}
                yield candidate('NASA','photo',facts['nasa_id'],'https://images.nasa.gov/details/'+quote(facts['nasa_id'],safe=''),'NASA',facts['title'],
                                files['small'],files.get('large') or files['orig'])
            except (KeyError,TypeError,IndexError):
                continue

    def one(self,words,skip):
        """Up to six candidates for one scene, footage first."""
        found=[]
        def take(items,limit):
            new=[c for c in items if c['page'] not in skip and c['id'] not in {f['id'] for f in found}]
            found.extend(new[:max(0,limit)])
        for attempt in tries(words):
            if SPACE.search(attempt):
                take(self.nasa(attempt),PHOTOS-sum(f['library']=='NASA' for f in found))
            take(self.pixabay(attempt,True),CLIPS-sum(f['kind']=='video' for f in found))
            if len(found)<EACH:
                take(self.pixabay(attempt,False),EACH-len(found))
            if len(found)>=4:
                break
        return found[:EACH]

    def tile(self,item):
        """A small picture, cut the way the video will cut it."""
        try:
            return ImageOps.fit(photo(self.reader.get(item['thumb'],hosts=HOSTS['file'])[1]),TILE)
        except Unreadable:
            return None

    def search(self,request):
        """Candidates for each scene, and one sheet of numbered small pictures for each scene."""
        skip,scenes=set(request['skip']),{}
        for name,words in request['scenes'].items():
            scenes[name]=self.one(words,skip)
            skip|={c['page'] for c in scenes[name]}    # Never the same picture for two scenes.
        with ThreadPoolExecutor(6) as pool:
            every=[c for found in scenes.values() for c in found]
            tiles={item['id']:tile for item,tile in zip(every,pool.map(self.tile,every))}
        answer={}
        for name,found in scenes.items():
            found=[c for c in found if tiles[c['id']]]    # Nobody can choose what they cannot see.
            for place,item in enumerate(found,1):
                item['label']=f'{name}.{place}'
            if found:
                sheet(Path(request['folder'])/f'scene-{name}.jpg',[(c['label'],tiles[c['id']]) for c in found])
            answer[name]=found
        return answer

    def save(self,request):
        """Download one chosen file. Returns its fingerprint."""
        path=Path(request['path'])
        try:
            raw=self.reader.get(request['url'],BIGGEST_FILE,HOSTS['file'])[1]
            if request['kind']=='photo':
                buffer=io.BytesIO()
                photo(raw).save(buffer,'JPEG',quality=95)
                raw=buffer.getvalue()
            elif raw[4:8]!=b'ftyp':
                raise Unreadable('That is not a video')
        except Unreadable:
            raise program.Failed('a picture could not be downloaded',again=False) from None
        part=path.with_suffix('.part')
        part.write_bytes(raw)
        part.replace(path)
        return hashlib.sha256(raw).hexdigest()


def photo(raw):
    """Open a downloaded photo. Only ordinary photo files of an ordinary size are accepted."""
    try:
        found=Image.open(io.BytesIO(raw),formats=('JPEG','PNG','WEBP'))
        if found.width*found.height>60_000_000:
            raise Unreadable('That photo is too large')
        return ImageOps.exif_transpose(found).convert('RGB')
    except (OSError,ValueError,SyntaxError,Image.DecompressionBombError):
        raise Unreadable('That is not a photo') from None


def sheet(path,tiles):
    picture=Image.new('RGB',(len(tiles)*(TILE[0]+8),TILE[1]),'white')
    draw,font=ImageDraw.Draw(picture),ImageFont.truetype(FONT,34)
    for place,(label,tile) in enumerate(tiles):
        x=place*(TILE[0]+8)
        picture.paste(tile,(x,0))
        draw.rectangle((x,0,x+68,46),fill='black')
        draw.text((x+8,0),label,font=font,fill='white')
    picture.save(path,'JPEG',quality=85)


class Library:
    def __init__(self,run=program.run):
        self.run=run

    def search(self,scenes,skip,folder):
        """scenes maps a name to its search words. Returns the candidates under the same names."""
        return self.run('crew.pictures',dict(job='search',scenes=scenes,skip=list(skip),folder=str(folder)),150)

    def save(self,item,path):
        return self.run('crew.pictures',dict(job='save',url=item['file'],kind=item['kind'],path=str(path)),180)


if __name__=='__main__':
    program.serve(lambda request:getattr(Finder(searches=SEARCHES),dict(search='search',save='save')[request['job']])(request))
