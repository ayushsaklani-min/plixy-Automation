from datetime import datetime,timezone
import json
import gzip
import sys
import time
import httpx
from urllib.parse import parse_qs,urlsplit
import pytest
from crew import sources
from crew.sources import Reader,Unreadable,Web

NOW=datetime(2026,12,20,12,tzinfo=timezone.utc).timestamp()
ARTICLE='<html><head><title>The &amp; signal</title><meta property="article:published_time" content="2026-12-18T10:00:00Z"></head>'\
        '<body><script>var x="hidden"</script><nav>Menu</nav>'+'<p>The signal repeats every <b>night</b>.</p>'*30+'</body></html>'
RSS='''<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item><title>Fresh &amp; odd</title><link>https://krebsonsecurity.com/odd/?utm_source=x</link><pubDate>Fri, 18 Dec 2026 10:00:00 +0000</pubDate>
<description>Short</description><content:encoded><![CDATA[<p>The long <b>text</b></p>]]></content:encoded></item>
<item><title>Stale</title><link>https://krebsonsecurity.com/old/</link><pubDate>Fri, 18 Sep 2026 10:00:00 +0000</pubDate></item>
<item><title>Not secure</title><link>http://krebsonsecurity.com/x/</link><pubDate>Fri, 18 Dec 2026 10:00:00 +0000</pubDate></item>
</channel></rss>'''
ATOM='''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom story</title><link rel="alternate" href="https://www.theverge.com/a"/>
<published>2026-12-19T10:00:00-05:00</published><summary type="html">&lt;p&gt;Summary&lt;/p&gt;</summary></entry></feed>'''


def web(pages,address='93.184.216.34'):
    """A pretend internet. pages maps host+path to a body, a status, a redirect or a whole response."""
    asked=[]
    def answer(request):
        host=request.headers['host']
        asked.append((request.url.host,host,request.extensions.get('sni_hostname')))
        page=pages.get(host+request.url.path,404)
        if isinstance(page,httpx.Response):
            return page
        if isinstance(page,int):
            return httpx.Response(page)
        if page.startswith('->'):
            return httpx.Response(302,headers={'location':page[2:]})
        return httpx.Response(200,content=iter([page.encode()]))
    def resolve(host,port,**_):
        found=address(host) if callable(address) else address
        return [(2,1,6,'',(found,port))]
    reader=Reader(httpx.Client(transport=httpx.MockTransport(answer)),resolve)
    made=Web(reader.do)
    made.asked=asked
    return made


def test_reading_an_article():
    page=web({'example.com/a':ARTICLE}).read('https://example.com/a')
    assert (page.publisher,page.title,page.date)==('example.com','The & signal','2026-12-18')
    assert page.text.startswith('The signal repeats every night.') and 'hidden' not in page.text and 'Menu' not in page.text


def pdf(*rows):
    """A small real PDF."""
    text='BT /F1 9 Tf 40 780 Td 11 TL '+' '.join(f'({row}) Tj T*' for row in rows)+' ET'
    parts=['<</Type/Catalog/Pages 2 0 R>>','<</Type/Pages/Kids[3 0 R]/Count 1>>','<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>',
           f'<</Length {len(text)}>>stream\n{text}\nendstream','<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
    made,places='%PDF-1.4\n',[]
    for n,part in enumerate(parts,1):
        places.append(len(made))
        made+=f'{n} 0 obj{part}endobj\n'
    table=len(made)
    made+=f'xref\n0 {len(parts)+1}\n0000000000 65535 f \n'+''.join(f'{at:010} 00000 n \n' for at in places)+f'trailer<</Size {len(parts)+1}/Root 1 0 R>>\nstartxref\n{table}\n%%EOF'
    return httpx.Response(200,content=iter([made.encode()]))


def test_a_paper_in_a_pdf_is_read():
    rows=['In our sample 83.6% of browsers had an instantaneously unique finger-','print, and nobody else had the same one.',*[f'Line {n} of the paper says something about browsers.' for n in range(12)]]
    page=web({'example.com/paper.pdf':pdf(*rows)}).read('https://example.com/paper.pdf')
    assert '83.6% of browsers had an instantaneously unique fingerprint, and nobody else' in ' '.join(page.text.split()) and page.publisher=='example.com' and page.title


def test_joined_letters_in_a_pdf_are_written_out(monkeypatch):
    """Otherwise a true quote would never be found on the page."""
    import pypdf
    part=type('Part',(),dict(extract_text=lambda self:'The device ﬁngerprint and its conﬂict, ½ of all. '*20))()
    monkeypatch.setattr(pypdf,'PdfReader',lambda _:type('File',(),dict(pages=[part],metadata=None))())
    assert 'device fingerprint and its conflict, ½' in Reader.paper('https://a.com/x',b'').text


@pytest.mark.parametrize('answer,why',[(pdf('Short.'),'too little'),(httpx.Response(200,content=iter([b'%PDF-1.4 broken'])),'could not be read')])
def test_a_pdf_without_text_is_refused(answer,why):
    with pytest.raises(Unreadable,match=why):
        web({'example.com/p':answer}).read('https://example.com/p')


def test_the_checked_address_is_the_one_connected_to():
    made=web({'example.com/a':ARTICLE})
    made.read('https://example.com/a')
    assert made.asked==[('93.184.216.34','example.com','example.com')]


@pytest.mark.parametrize('address',['127.0.0.1','192.168.1.1','10.0.0.5','169.254.169.254','::1','0.0.0.0','100.64.0.1','::ffff:127.0.0.1',
    '64:ff9b::c0a8:101','fec0::1','::7f00:1','2002:c0a8:101::1','ff0e::1','224.0.0.1'])
def test_private_addresses_are_never_opened(address):
    made=web({'example.com/a':ARTICLE},address)
    with pytest.raises(Unreadable):
        made.read('https://example.com/a')
    assert made.asked==[]


@pytest.mark.parametrize('url',['http://example.com/a','file:///c:/x','https://user:pw@example.com/a','https://example.com:8443/a','https://','nonsense'])
def test_only_plain_https_links_are_opened(url):
    made=web({'example.com/a':ARTICLE})
    with pytest.raises(Unreadable):
        made.read(url)
    assert made.asked==[]


def test_a_redirect_is_checked_again():
    pages={'example.com/a':'->https://inside.example.com/b','inside.example.com/b':ARTICLE}
    assert web(pages).read('https://example.com/a').url=='https://inside.example.com/b'
    made=web(pages,lambda host:'192.168.1.1' if host.startswith('inside') else '93.184.216.34')
    with pytest.raises(Unreadable):
        made.read('https://example.com/a')
    assert len(made.asked)==1


def test_refusals_loops_huge_and_empty_pages_are_unreadable():
    made=web({'a.com/no':403,'a.com/loop':'->https://a.com/loop','a.com/big':'x'*(sources.BIGGEST+1),'a.com/thin':'<p>Subscribe</p>'})
    for path in ('no','loop','big','thin'):
        with pytest.raises(Unreadable):
            made.read('https://a.com/'+path)


def test_feeds_keep_recent_secure_items():
    items=sources.parse(RSS.encode(),NOW)
    assert [(i.title,i.url,i.date,i.text,i.publisher) for i in items]==[
        ('Fresh & odd','https://krebsonsecurity.com/odd/','2026-12-18','The long text','krebsonsecurity.com')]
    assert [(i.title,i.text) for i in sources.parse(ATOM.encode(),NOW)]==[('Atom story','Summary')]


@pytest.mark.parametrize('raw',[b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>',b'not xml',b''])
def test_unsafe_or_broken_feeds_are_refused(raw):
    with pytest.raises(Unreadable):
        sources.parse(raw,NOW)


def test_collecting_skips_broken_used_and_repeated_items():
    hits=json.dumps(dict(hits=[
        dict(title='Popular',url='https://blog.example.com/p',created_at='2026-12-17T00:00:00Z',points=900),
        dict(title='Unreadable',url='https://wall.example.com/p',created_at='2026-12-17T00:00:00Z',points=800),
        dict(title='Ask HN',url=None,created_at='2026-12-17T00:00:00Z',points=700)]))
    made=web({'krebsonsecurity.com/feed/':RSS,'www.theverge.com/rss/index.xml':ATOM,'openai.com/news/rss.xml':500,
              'hn.algolia.com/api/v1/search':hits,'blog.example.com/p':ARTICLE,'wall.example.com/p':403})
    found=made.collect(NOW)
    assert sorted(i.title for i in found)==['Atom story','Fresh & odd','Popular']
    assert next(i for i in found if i.title=='Popular').date=='2026-12-18'
    assert 'Popular' not in [i.title for i in made.collect(NOW,['https://blog.example.com/p'])]


def test_asking_again_looks_for_other_older_stories():
    def words(now):
        asked=[]
        def call(job,url,*_):
            if job=='hits':asked.append(url)
            return []
        sources.Web(call).collect(now)
        asked=[parse_qs(urlsplit(url).query) for url in asked]
        return {(q['query'][0],q['page'][0]) for q in asked if 'restrictSearchableAttributes' in q}
    assert len(words(NOW))==3 and not words(NOW)&words(NOW+60)
    assert len(set().union(*(words(NOW+60*n) for n in range(12))))==36    # Every word, and three pages of each.


def test_first_hand_sources_and_outlets():
    item=sources.parse(RSS.replace('krebsonsecurity.com','openai.com').encode(),NOW)[0]
    assert item.first_hand and not sources.parse(RSS.encode(),NOW)[0].first_hand
    assert sources.outlet('https://blog.example.com/a')==sources.outlet('https://www.example.com/b')


@pytest.mark.parametrize('page',[
    httpx.Response(302),httpx.Response(304),'->https://[bad','->https://ex\u00e4mple\u2028.com/','->https://a.com/\x01',ARTICLE+'<![foo[',
    httpx.Response(200,headers={'content-type':'text/html; charset=nonsense'},content=b'x'),
    httpx.Response(200,headers={'content-encoding':'gzip'},content=iter([b'not gzip']))])
def test_odd_pages_are_only_unreadable(page):
    made=web({'a.com/x':page})
    with pytest.raises(Unreadable):
        made.read('https://a.com/x')


def test_international_addresses_work():
    assert web({'xn--exmple-cua.com/a':ARTICLE}).read('https://ex\u00e4mple.com/a').title=='The & signal'


def test_one_bad_item_does_not_lose_the_feed():
    raw=RSS.replace('<item><title>Stale','<item><title>Bad</title><link>https://[bad</link><pubDate>Fri, 18 Dec 2026 10:00:00 +0000</pubDate></item><item><title>Stale')
    assert [i.title for i in sources.parse(raw.encode(),NOW)]==['Fresh & odd']


def test_compressed_pages_are_read_but_cannot_fill_the_memory():
    def packed(text):
        return httpx.Response(200,headers={'content-encoding':'gzip'},content=iter([gzip.compress(text)]))
    assert web({'a.com/x':packed(ARTICLE.encode())}).read('https://a.com/x').title=='The & signal'
    with pytest.raises(Unreadable,match='too large'):
        web({'a.com/x':packed(b'x'*(sources.BIGGEST*3))}).read('https://a.com/x')


@pytest.mark.parametrize('found,date',[('2026-12-18T10:00:00Z','2026-12-18'),('Dec 18, 2026',''),('2019',''),('1797585600000','')])
def test_only_real_dates_are_kept(found,date):
    assert web({'a.com/x':ARTICLE.replace('2026-12-18T10:00:00Z',found)}).read('https://a.com/x').date==date


def test_a_popular_page_without_a_date_is_not_given_the_date_of_the_post():
    hits=json.dumps(dict(hits=[dict(title='Popular',url='https://a.com/x',created_at='2026-12-17T00:00:00Z')]))
    made=web({'hn.algolia.com/api/v1/search':hits,'a.com/x':ARTICLE.replace('published_time','other')})
    assert [i.date for i in made.collect(NOW)]==['']


@pytest.mark.parametrize('url,kept',[('https://a.com/t.php?12345&utm_source=x','https://a.com/t.php?12345'),
    ('https://a.com/?id=&b=a%20b#top','https://a.com/?id=&b=a%20b')])
def test_cleaning_a_link_does_not_change_where_it_leads(url,kept):
    assert sources.clean(url)==kept


@pytest.mark.parametrize('url,first',[('https://openai.com/index/x',True),('https://www.openai.com/x',True),('https://huggingface.co/blog/official',True),
    ('https://community.openai.com/t/1',False),('https://discuss.huggingface.co/t/1',False),('https://huggingface.co/someone/model',False),
    ('https://huggingface.co/blog/someone/post',False)])
def test_only_the_makers_own_pages_are_first_hand(url,first):
    assert sources.source('t',url,'','x').first_hand is first


def test_a_page_that_never_finishes_is_stopped(monkeypatch):
    monkeypatch.setattr(sources,'COMMAND',[sys.executable,'-c','import time; time.sleep(60)'])
    monkeypatch.setattr(sources,'SECONDS',1)
    started=time.monotonic()
    with pytest.raises(Unreadable,match='too long'):
        Web().read('https://a.com/x')
    assert time.monotonic()-started<10


def test_reading_happens_in_a_separate_program():
    with pytest.raises(Unreadable,match='public internet'):
        Web().read('https://127.0.0.1/x')
    with pytest.raises(Unreadable):
        Web().read('https://a.com/\ud83d')


# More places to look, for ideas that are not news

LEARN='https://learn.example.com/a'


def test_gather_only_looks_where_it_was_told():
    pages={'krebsonsecurity.com/feed/':RSS,'learn.example.com/a':ARTICLE}
    made=web(pages)
    assert [p.url for p in made.gather(NOW,('web',),('signal',),links=(LEARN,))]==[LEARN] and {host for _,host,_ in made.asked}=={'learn.example.com'}
    found=web(pages).gather(NOW,('web','news'),('fresh signal',),links=(LEARN,))
    assert [p.url for p in found]==[LEARN,'https://krebsonsecurity.com/odd/']
    made=web(pages)
    assert made.gather(NOW,('news',),('fresh',),links=(LEARN,)) and 'learn.example.com' not in {host for _,host,_ in made.asked}


def test_news_about_something_else_is_left_out():
    made=web({'krebsonsecurity.com/feed/':RSS,'www.theverge.com/rss/index.xml':ATOM})
    assert [p.title for p in made.gather(NOW,('news',),('odd things',))]==['Fresh & odd']


def test_one_page_that_fails_does_not_stop_the_others():
    made=web({'krebsonsecurity.com/feed/':RSS})
    assert [p.title for p in made.gather(NOW,('news','web'),('odd',),links=('https://gone.example.com/a','https://127.0.0.1/x'))]==['Fresh & odd']


def test_a_page_is_never_gathered_twice_or_again():
    made=web({'learn.example.com/a':ARTICLE})
    look=lambda **more:made.gather(NOW,('web',),('signal',),links=(LEARN,LEARN),**more)
    assert len(look())==1 and look(used=[LEARN])==[]


def test_lists_and_small_headings_are_read_but_menus_are_not():
    """The page explained in a list how commands are typed. Writer never saw it and called the claim unknown."""
    raw='''<nav><ul><li>Home page</li></ul></nav><ul><li><a href="/a">Older posts</a></li></ul><h3>How to type</h3><p>Do this:</p>
        <ul><li>Type <code>$ </code> and a command.</li><li>Using enter <a href="/b">does not</a> work.<li><p>Press space first.</p></li></ul><table><tr><td>Most lines</td><td>20</td></tr></table><footer><ul><li>All rights reserved</li></ul></footer>Loose'''
    assert sources.page(raw).text.split('\n')==['How to type','Do this:','Type $ and a command.','Using enter does not work.','Press space first.','Most lines','20']
