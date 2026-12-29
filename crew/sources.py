"""Reads public feeds and pages for Scout and Writer. Everything it returns is untrusted text.

Web is what the workers use. It runs Reader in a separate program for each page, because a hostile or broken
page can keep a reader busy for hours. A program can be stopped, and a thread cannot."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date,datetime,timedelta,timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import ipaddress
import io
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import unicodedata
from urllib.parse import urlencode,urljoin,urlsplit
import xml.etree.ElementTree as ET
import zlib

import httpx

from crew.store import Source

# Each one was read successfully on 21 December 2026.
FEEDS=('https://feeds.arstechnica.com/arstechnica/index','https://www.theverge.com/rss/index.xml','https://www.wired.com/feed/rss',
       'https://www.404media.co/rss/','https://www.bleepingcomputer.com/feed/','https://krebsonsecurity.com/feed/',
       'https://techcrunch.com/category/artificial-intelligence/feed/','https://www.quantamagazine.org/feed/',
       'https://spectrum.ieee.org/feeds/feed.rss','https://www.technologyreview.com/feed/',
       'https://www.newscientist.com/subject/technology/feed/','https://openai.com/news/rss.xml',
       'https://deepmind.google/blog/rss.xml','https://huggingface.co/blog/feed.xml')
# The makers' own pages. Their forums and pages written by members do not count.
FIRST_HAND=re.compile(r'https://(www\.)?(openai\.com/|deepmind\.google/|huggingface\.co/blog/[^/]+/?$)')
POPULAR='https://hn.algolia.com/api/v1/search?'
OLDER=('mystery','outage','hacked','bug','cipher','backdoor','leaked','deleted','stolen','glitch','vulnerability','accident')
COMMON={'the','and','for','with','from','how','what','why','who','when','are','was','new','latest','about','into'}
DAYS=14
PER_FEED=8
MOST=24            # Pages for one idea.
BIGGEST=3_000_000
SECONDS=25         # The longest one page may take, from start to finish.
COMMAND=[sys.executable,'-B','-m','crew.sources']
KEEP=12_000        # Characters of one page kept as evidence.
LINK=200           # A longer link would not leave room for the script around it.
ENOUGH=500         # Less text than this is a paywall, a menu or an error page.


class Unreadable(Exception):
    """This page or feed cannot be used."""


def outlet(url):
    """example.com for any of its sites, so one publisher never counts as two."""
    return '.'.join((urlsplit(url).hostname or '').split('.')[-2:])


def clean(url):
    """Drop tracking words from a link."""
    parts=urlsplit(url)
    query='&'.join(part for part in parts.query.split('&') if not part.startswith('utm_'))
    return parts._replace(query=query,fragment='').geturl()


def day(text):
    """An ISO date, or nothing when the page gives something else."""
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return ''


def whole(text):
    """Replace half characters, which cannot be saved or sent."""
    return text.encode('utf8','replace').decode('utf8')


def source(title,url,when,text):
    host=(urlsplit(url).hostname or '').removeprefix('www.')
    return Source(host,whole(' '.join(title.split())[:200]),url,day(when),whole(text[:KEEP]),bool(FIRST_HAND.match(url)))


class Page(HTMLParser):
    """Keeps the title, date, paragraphs, lists and tables of a web page, and no menus."""
    MORE=('li','h3','h4','dt','dd','td','th','pre','figcaption')
    AROUND=('nav','footer','aside','menu')
    def __init__(self,every=False):
        super().__init__()
        self.every=every     # Feed summaries are often bare text without paragraphs.
        self.title=self.date=''
        self.lines=['']
        self.inside=self.hidden=None
        self.around=self.link=self.free=0    # Inside a menu, inside a link, and the letters of this line outside a link.

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag in ('script','style','noscript'):
            self.hidden=tag
        self.around+=tag in self.AROUND
        self.link+=tag=='a'
        if tag in ('p','blockquote','h2','title') or tag in self.MORE and not self.around:
            self.done()
            self.inside=tag
        if tag=='meta' and attrs.get('property')=='article:published_time':
            self.date=attrs.get('content') or ''

    def handle_endtag(self,tag):
        if tag==self.hidden:
            self.hidden=None
        self.around=max(0,self.around-(tag in self.AROUND))
        self.link=max(0,self.link-(tag=='a'))
        if tag==self.inside or tag in ('ul','ol','table') and self.inside in self.MORE:
            self.done()

    def done(self):
        """Begin a new line. A line of a list that is only a link belongs to a menu."""
        if self.inside in self.MORE and not self.free:
            self.lines[-1]=''
        self.inside,self.free=None,0
        self.lines.append('')

    def handle_data(self,data):
        if self.hidden:
            return
        if self.inside=='title':
            self.title+=data
        elif self.inside or self.every:
            self.lines[-1]+=data
            self.free+=0 if self.link else len(data.strip())

    @property
    def text(self):
        return '\n'.join(line for line in (' '.join(line.split()) for line in self.lines) if line)


def page(raw,every=False):
    made=Page(every)
    made.feed(raw)
    made.close()
    return made


def parse(raw,now):
    """Recent items from an RSS or Atom feed."""
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise Unreadable('Unsafe feed')
    try:
        root=ET.fromstring(raw)
    except ET.ParseError:
        raise Unreadable('Broken feed') from None
    found=[]
    today=datetime.fromtimestamp(now,timezone.utc)
    for item in root.iter():
        if item.tag.split('}')[-1] not in ('item','entry'):
            continue
        parts={}
        for child in item:
            name=child.tag.split('}')[-1]
            value=child.get('href') if name=='link' and child.get('href') and child.get('rel','alternate')=='alternate' else child.text
            if value and value.strip():
                parts.setdefault(name,value.strip())
        try:
            when=parsedate_to_datetime(parts['pubDate']) if 'pubDate' in parts else datetime.fromisoformat(parts.get('published') or parts['updated'])
            if not when.tzinfo:
                when=when.replace(tzinfo=timezone.utc)
            link=clean(parts['link'])
            if not link.startswith('https://') or not today-timedelta(days=DAYS)<=when<=today+timedelta(hours=1):
                continue
            body=parts.get('encoded') or parts.get('content') or parts.get('description') or parts.get('summary') or ''
            found.append(source(page(parts['title'],True).text,link,when.date().isoformat(),page(body,True).text))
        except (KeyError,TypeError,ValueError,OverflowError,AssertionError):
            continue    # One odd item does not spoil the feed.
        if len(found)==PER_FEED:
            break
    return found


def public(ip):
    """True only for ordinary internet addresses. Several IPv6 forms can hide an address on the home network."""
    if ip.version==6:
        return ip in ipaddress.ip_network('2000::/3') and ip.is_global and not ip.sixtofour and not ip.teredo
    return ip.is_global and not ip.is_multicast


class Reader:
    """Downloads and reads one page or feed."""
    def __init__(self,client=None,resolve=socket.getaddrinfo,agent='feed-reader/1.0'):
        self.agent=agent    # The name this program gives itself.
        # Connections are not reused, so every site has to show its own certificate.
        self.client=client or httpx.Client(timeout=12,trust_env=False,limits=httpx.Limits(max_keepalive_connections=0))
        self.resolve=resolve

    def do(self,job,url,now=0):
        """Returns a list. Whatever is wrong with the page, the only error is Unreadable."""
        try:
            if job=='read':
                return [self.read(url)]
            raw=self.get(url)[1]
            if job=='feed':
                return parse(raw,now)
            return [dict(title=h['title'],url=h['url']) for h in json.loads(raw)['hits'] if h.get('url') and h.get('title')]
        except Unreadable:
            raise
        except Exception:
            raise Unreadable('The page could not be read') from None

    def address(self,url):
        """The public address behind a plain https link. Anything on this laptop or its network is refused."""
        try:
            parts=urlsplit(url)
            if parts.scheme!='https' or not parts.hostname or parts.port not in (None,443) or parts.username or parts.password:
                raise Unreadable('Only plain https links can be opened')
            name=parts.hostname.encode('idna').decode()
            found=[ipaddress.ip_address(info[4][0]) for info in self.resolve(name,443,type=socket.SOCK_STREAM)]
        except (OSError,ValueError):
            raise Unreadable('That address does not work') from None
        if not found or not all(public(ip) for ip in found):
            raise Unreadable('That address is not on the public internet')
        return parts,name,min(found,key=lambda ip:ip.version)

    def get(self,url,biggest=BIGGEST,hosts=None):
        """Download one public file. Returns its final link and content. hosts limits every step to those sites."""
        for _ in range(5):
            parts,name,ip=self.address(url)
            if hosts and name not in hosts:
                raise Unreadable('That file is on a site we do not use')
            # Connect to the address that was checked, so a second lookup cannot lead somewhere else.
            place=parts._replace(netloc=f'[{ip}]' if ip.version==6 else str(ip),fragment='').geturl()
            request=self.client.build_request('GET',place,headers={'Host':name,'User-Agent':self.agent,'Accept-Encoding':'gzip'},
                                              extensions={'sni_hostname':name,'timeout':httpx.Timeout(12).as_dict()})
            try:
                response=self.client.send(request,stream=True,follow_redirects=False)
                try:
                    if response.is_redirect:
                        url=urljoin(url,response.headers['location'])
                        continue
                    if response.status_code!=200:
                        raise Unreadable(f'The site answered {response.status_code}')
                    packing=response.headers.get('content-encoding','identity').lower()
                    if packing not in ('identity','gzip'):
                        raise Unreadable('The page is packed in a way I cannot read')
                    unpack=zlib.decompressobj(31) if packing=='gzip' else None
                    raw=bytearray()
                    for chunk in response.iter_raw():
                        # Unpack only up to the limit, so a tiny file cannot fill the memory.
                        raw.extend(unpack.decompress(chunk,biggest+1-len(raw)) if unpack else chunk)
                        if len(raw)>biggest:
                            raise Unreadable('The page is too large')
                    return url,bytes(raw),response.charset_encoding or 'utf-8'
                finally:
                    response.close()
            except httpx.HTTPError:
                raise Unreadable('The site did not answer') from None
        raise Unreadable('Too many redirects')

    def read(self,url):
        """One article as a source. Refuses pages without enough text to check a claim against."""
        final,raw,charset=self.get(url)
        if raw[:1024].lstrip().startswith(b'%PDF-'):
            return self.paper(clean(final),raw)
        made=page(raw.decode(charset,'replace'))
        if len(made.text)<ENOUGH:
            raise Unreadable('The page has too little text to read')
        return source(made.title or final,clean(final),made.date,made.text)


    @staticmethod
    def paper(url,raw):
        """A PDF as a source, as far as it is kept. It is read in the same stopped program as every page."""
        import pypdf    # Only here, because it is slow to load.
        made,text=pypdf.PdfReader(io.BytesIO(raw)),''
        for part in made.pages:
            text+=(part.extract_text() or '')+'\n'
            if len(text)>KEEP:
                break
        text=re.sub('[\ufb00-\ufb06]',lambda found:unicodedata.normalize('NFKC',found[0]),text)    # Joined letters such as fi
        text='\n'.join(filter(None,(' '.join(line.split()) for line in re.sub(r'(?<=[a-z])-\n(?=[a-z])','',text).splitlines())))
        if len(text)<ENOUGH:
            raise Unreadable('The page has too little text to read')
        return source(str((made.metadata or {}).get('/Title') or '').strip() or text.split('\n')[0],url,'',text)


def child(job,url,now=0):
    """Run Reader in its own program and stop it if it takes too long."""
    try:
        done=subprocess.run(COMMAND,input=json.dumps([job,url,now]).encode(),capture_output=True,timeout=SECONDS,
                            cwd=Path(__file__).resolve().parent.parent,creationflags=subprocess.CREATE_NO_WINDOW)
        answer=json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        raise Unreadable('The page took too long') from None
    except (OSError,ValueError):
        raise Unreadable('The page could not be read') from None
    if 'problem' in answer:
        raise Unreadable(answer['problem'])
    return [Source(**item) if job!='hits' else item for item in answer['found']]


class Web:
    def __init__(self,call=child):
        self.call=call

    def read(self,url):
        return self.call('read',url)[0]

    def try_all(self,task,items):
        """Run a download for each item and drop the ones that fail."""
        def attempt(item):
            try:
                return task(item)
            except Unreadable:
                return None
        with ThreadPoolExecutor(6) as pool:
            return [result for result in pool.map(attempt,items) if result]

    def popular(self,**query):
        """Hacker News shows what people care about. Only the linked page itself is used as a source."""
        def one(hit):
            return Source(**{**vars(self.read(hit['url'])),'title':whole(hit['title'])[:200]})
        try:
            hits=self.call('hits',POPULAR+urlencode(query))
        except Unreadable:
            return []
        return self.try_all(one,hits)

    def gather(self,now,where,searches,used=(),links=()):
        """Pages for one planned idea, only from the places the plan names. links were found by a web search."""
        found=self.try_all(self.read,links) if 'web' in where else []
        if 'news' in where:
            wanted={word for word in re.findall(r'\w+',' '.join(searches).casefold()) if len(word)>2 and word not in COMMON}
            fits=lambda page:len(wanted&set(re.findall(r'\w+',f'{page.title} {page.text}'.casefold())))
            found+=sorted(filter(fits,self.collect(now,used,' '.join(searches))),key=fits,reverse=True)
        kept={}
        for page in found:
            if page.url not in used and len(page.url)<=LINK:
                kept.setdefault(page.url,page)
        return list(kept.values())[:MOST]

    def collect(self,now,used=(),words=''):
        """Everything Scout may choose from. words looks for older stories about one subject."""
        found=[item for feed in self.try_all(lambda url:self.call('feed',url,now),FEEDS) for item in feed]
        turn=int(now//60)    # Asking again looks for other older stories.
        year=int(now-365*86400)
        searches=[dict(query=words[:200],optionalWords=words[:200],tags='story',numericFilters='points>50',hitsPerPage=10)] if words else [
            dict(tags='story',numericFilters=f'points>200,created_at_i>{int(now-7*86400)}',hitsPerPage=15),
            *(dict(query=OLDER[(turn*3+n)%len(OLDER)],tags='story',restrictSearchableAttributes='title',
                   numericFilters=f'points>200,created_at_i<{year}',hitsPerPage=10,page=turn//4%3) for n in range(3))]
        for query in searches:
            found+=self.popular(**query)
        unique={}
        for item in found:
            if item.url not in used and len(item.url)<=LINK:
                unique.setdefault(re.sub(r'\W+','',item.title.casefold()),item)
        return list({item.url:item for item in unique.values()}.values())


if __name__=='__main__':
    try:
        answer=dict(found=[item if isinstance(item,dict) else vars(item) for item in Reader().do(*json.load(sys.stdin))])
    except Unreadable as problem:
        answer=dict(problem=str(problem))
    print(json.dumps(answer))
