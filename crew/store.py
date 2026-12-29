"""The team's memory. Every card state change happens here, in one transaction."""
from contextlib import contextmanager
from dataclasses import dataclass,replace
from datetime import date,datetime
import functools
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import threading
import time

from crew import rules,schedule,voice

TRIES=3
IDEA_HOURS=48
LIVE_HOURS=24
TEXT_LIMIT=3800      # Telegram allows 4096 including our heading.
CAPTION_LIMIT=800    # Telegram allows 1024 under a video.
TITLE_LIMIT=80
PREVIEW_BYTES=49_000_000
SOUND_BYTES=20_000_000    # Telegram gives bots no larger files.
DAY=86400
PAUSE=30*60        # Seconds until we look again if ChatGPT does not say when the allowance is back.
CHAT=('chat','answer')
RECENT=6             # Earlier messages ChatGPT sees, so it can follow a conversation.
EVENTS=8             # And what was sent and decided in between.
IDEAS=5
VERSION=12
REST=60              # Days before a picture may appear in another video.
REMARKS=20           # What the owner said about videos lately, for the next one.
CORRECTIONS=12       # The newest corrections of scripts and lasting wishes that Writer gets.
ANSWERED='\nScout asked: '    # Marks an idea whose owner has answered Scout's question.
NEXT='cards.first DESC,jobs.id'    # What the owner wants now goes first, and then the oldest.
SCHEMA='''
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS control(id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL DEFAULT 0, seen REAL);
INSERT OR IGNORE INTO control(id) VALUES(1);
CREATE TABLE IF NOT EXISTS cards(id INTEGER PRIMARY KEY, title TEXT NOT NULL, series TEXT NOT NULL, lane TEXT NOT NULL,
    practice INTEGER NOT NULL, state TEXT NOT NULL, reason TEXT, deadline REAL, slot TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, card INTEGER NOT NULL REFERENCES cards(id), kind TEXT NOT NULL,
    number INTEGER NOT NULL, body TEXT NOT NULL, file TEXT, file_sha TEXT, preview TEXT, preview_sha TEXT,
    fingerprint TEXT NOT NULL, job INTEGER NOT NULL REFERENCES jobs(id), created REAL, UNIQUE(card,kind,number));
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES versions(id),
    action TEXT NOT NULL, note TEXT NOT NULL, fingerprint TEXT NOT NULL, at REAL);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, card INTEGER NOT NULL REFERENCES cards(id), kind TEXT NOT NULL,
    previous INTEGER REFERENCES versions(id), note TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    created REAL);
CREATE TABLE IF NOT EXISTS buttons(code TEXT PRIMARY KEY, card INTEGER NOT NULL REFERENCES cards(id),
    version INTEGER REFERENCES versions(id), action TEXT NOT NULL, used REAL);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, card INTEGER, version INTEGER,
    text TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'waiting', message INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at REAL, what TEXT NOT NULL, card INTEGER, detail TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS decisions_fixed BEFORE UPDATE ON decisions BEGIN SELECT RAISE(ABORT,'Decisions are permanent'); END;
CREATE TRIGGER IF NOT EXISTS decisions_kept BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT,'Decisions are permanent'); END;
PRAGMA user_version=1;
COMMIT;
'''
UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN scouted REAL;
ALTER TABLE control ADD COLUMN told REAL;
ALTER TABLE versions ADD COLUMN data TEXT NOT NULL DEFAULT '';
CREATE TABLE sources(id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES versions(id), number INTEGER NOT NULL,
    publisher TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, date TEXT NOT NULL, text TEXT NOT NULL,
    first_hand INTEGER NOT NULL, UNIQUE(version,number));
CREATE TABLE batches(id INTEGER PRIMARY KEY, state TEXT NOT NULL, reason TEXT, created REAL);
CREATE TABLE turns(id INTEGER PRIMARY KEY, at REAL, what TEXT NOT NULL, card INTEGER, tokens INTEGER);
PRAGMA user_version=2;
COMMIT;
'''
CHAT_UPGRADE='''
BEGIN IMMEDIATE;
CREATE TABLE talk(id INTEGER PRIMARY KEY, message INTEGER UNIQUE, reply_to INTEGER, text TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting', reply TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL DEFAULT '',
    about TEXT NOT NULL DEFAULT '[]', at REAL);
PRAGMA user_version=3;
COMMIT;
'''
TOPIC_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE batches ADD COLUMN topic TEXT NOT NULL DEFAULT '';
PRAGMA user_version=4;
COMMIT;
'''
MAKER_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE jobs ADD COLUMN again INTEGER REFERENCES versions(id);
CREATE TABLE pictures(id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES versions(id), scene INTEGER NOT NULL,
    library TEXT NOT NULL, kind TEXT NOT NULL, page TEXT NOT NULL, maker TEXT NOT NULL, licence TEXT NOT NULL, sha TEXT NOT NULL);
CREATE TABLE taste(id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES versions(id), text TEXT NOT NULL, at REAL);
PRAGMA user_version=5;
COMMIT;
'''
PLAN_UPGRADE='''
BEGIN IMMEDIATE;
CREATE TABLE plans(id INTEGER PRIMARY KEY, wish TEXT NOT NULL, data TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'active', created REAL);
ALTER TABLE cards ADD COLUMN plan INTEGER REFERENCES plans(id);
ALTER TABLE cards ADD COLUMN part INTEGER;
CREATE UNIQUE INDEX one_card_a_part ON cards(plan,part) WHERE plan IS NOT NULL AND state NOT IN ('rejected','expired');
PRAGMA user_version=6;
COMMIT;
'''
LENGTH_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN seconds INTEGER;
PRAGMA user_version=7;
COMMIT;
'''

FULL_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN full REAL;
PRAGMA user_version=8;
COMMIT;
'''
LANGUAGE_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN language TEXT;
ALTER TABLE control ADD COLUMN language_next TEXT;
ALTER TABLE cards ADD COLUMN language TEXT;
CREATE TABLE later(id INTEGER PRIMARY KEY, card INTEGER NOT NULL REFERENCES cards(id), kind TEXT NOT NULL, action TEXT NOT NULL,
    note TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', at REAL);
PRAGMA user_version=9;
COMMIT;
'''
ALWAYS_UPGRADE='''
BEGIN IMMEDIATE;
CREATE TABLE wishes(id INTEGER PRIMARY KEY, text TEXT NOT NULL, at REAL);
ALTER TABLE cards ADD COLUMN first REAL;
PRAGMA user_version=10;
COMMIT;
'''
SOUND_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN speaker TEXT;
ALTER TABLE cards ADD COLUMN speaker TEXT;
CREATE TABLE sounds(id INTEGER PRIMARY KEY, message INTEGER UNIQUE, file TEXT NOT NULL, name TEXT NOT NULL, card INTEGER,
    state TEXT NOT NULL DEFAULT 'waiting', reason TEXT, at REAL);
CREATE TABLE recordings(id INTEGER PRIMARY KEY, card INTEGER NOT NULL REFERENCES cards(id), words TEXT NOT NULL, file TEXT NOT NULL, at REAL);
PRAGMA user_version=11;
COMMIT;
'''
DOOR_UPGRADE='''
BEGIN IMMEDIATE;
ALTER TABLE control ADD COLUMN door_key TEXT;
ALTER TABLE control ADD COLUMN door_on INTEGER NOT NULL DEFAULT 1;
ALTER TABLE decisions ADD COLUMN who TEXT;
ALTER TABLE talk ADD COLUMN who TEXT;
ALTER TABLE talk ADD COLUMN seen INTEGER;
ALTER TABLE sounds ADD COLUMN who TEXT;
CREATE TABLE posts(id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES versions(id), link TEXT NOT NULL, who TEXT, at REAL);
PRAGMA user_version=12;
COMMIT;
'''


class BadResult(ValueError):
    """The worker's result cannot be put in front of the owner. The message is safe to show."""


class Stopped(Exception):
    """The owner dropped this work or wants it differently, so whoever is on it can stop."""


class Unchecked(Exception):
    """A step needs to know whether these files are still the ones the owner saw."""


@dataclass(frozen=True)
class Source:
    """One page we read. The text is kept to check claims against, not to publish."""
    publisher:str
    title:str
    url:str
    date:str
    text:str
    first_hand:bool


@dataclass(frozen=True)
class Result:
    """What a worker hands back. file is full quality, preview is the copy sent to the phone.
    An idea with a lane also names its card. data is the same content in a form the next worker can read."""
    kind:str
    body:str
    file:Path|None=None
    preview:Path|None=None
    title:str=''
    series:str=''
    lane:str=''
    sources:tuple=()
    data:str=''
    pictures:tuple=()     # one dict for each picture in a video: scene, library, kind, page, maker, licence, sha
    go:str=''             # Why nobody has to look at it, if the one who sent it wants it to go on.


@dataclass(frozen=True)
class Job:
    id:int
    card:dict
    kind:str
    source:dict|None      # the approved version this one is built from
    previous:dict|None    # the version the owner asked to change
    note:str
    number:int
    folder:Path
    sources:tuple=()      # pages behind the previous version, or else behind the source
    used:tuple=((),())    # links and titles already on a card
    again:dict|None=None  # a version whose files were lost, to be made again exactly the same


@dataclass(frozen=True)
class Talk:
    """One message from the owner. said is what they may be held to: this message last, after any that the team had to ask about.
    numbers has Telegram's number for each, because old words count only for what the owner had seen then."""
    id:int
    text:str
    message:int|None
    reply_to:int|None
    said:tuple
    numbers:tuple
    who:str|None=None    # None is the owner.


@dataclass(frozen=True)
class Wish:
    """One thing the owner seems to want. ChatGPT names it and code decides what happens."""
    do:str
    card:int|None=None
    said:str=''    # the owner's own words
    ask:str=''     # a question back, if it was unclear
    message:int|None=None    # Telegram's number of the message those words are in
    named:tuple=()           # versions the owner named
    seconds:int|None=None    # how long new videos should be, or only this idea
    also:str=''              # what Writer should know when an idea is approved
    language:tuple=()        # name and code of the language of new videos
    once:bool=False          # only for the next one
    by:str=''                # who speaks: 'recording' or 'elevenlabs'
    go:str=''                # 'approve' or 'start' if the owner wants a change and also said to go ahead


@dataclass(frozen=True)
class Acted:
    """What is left to do after acting: show the list, or answer a question about these cards."""
    status:bool
    about:tuple
    question:bool


def file_sha(path):
    with open(path,'rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def units(text):
    """Telegram counts UTF-16 units, so an emoji is two."""
    return len(text.encode('utf-16-le'))//2


def intact(version):
    """True while the files are exactly what the owner was shown."""
    try:
        return all(file_sha(version[k])==version[k+'_sha'] for k in ('file','preview') if version[k])
    except OSError:
        return False


def unlocked(step):
    """Check large files while the database is free. The step stops when it needs a file checked, then starts over."""
    @functools.wraps(step)
    def run(self,*args,**more):
        self.seen_files.known={}
        while True:
            try:
                return step(self,*args,**more)
            except Unchecked as need:
                version=need.args[0]
                self.seen_files.known[version['id']]=intact(version)
    return run


def joined(first,second):
    """Two wishes for the same card as one. "Yes" or "now" goes together with what should be different."""
    both=(first,second)
    go=next((go for go in ('start','approve') if any(go in (wish.do,wish.go) for wish in both)),'')
    notes='\n'.join(dict.fromkeys(filter(None,(text for wish in both for text in (wish.said if wish.do in ('change','words') else '',wish.also)))))
    more=dict(message=min((wish.message for wish in both if wish.message),default=None),named=first.named or second.named)
    if not notes:
        return replace(first,do=go or first.do,**more)
    return replace(first,do='words' if 'words' in (first.do,second.do) else 'change',go=go,said=notes,also='',**more)


def named(kept):
    """A language as it was saved, or None for English."""
    found=json.loads(kept) if kept else None
    return found if found and found['code']!='en' else None


class Store:
    def __init__(self,path,clock=time.time):
        self.path=Path(path)
        self.media=self.path.parent/'media'
        self.shown=self.path.parent/'shown.json'    # Outside the database, so clearing the ideas does not bring old stories back.
        self.clock=clock
        self.seen_files=threading.local()
        self.mine=threading.local()    # The job this thread took, and who decides in it if not the owner.
        self.steps={}    # What a worker is doing with a card right now. Lost with the program, like the work itself.
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=10)
        try:
            db.execute('PRAGMA journal_mode=WAL')    # Somebody who reads the records can then never stop the team from saving.
            for script in (SCHEMA,UPGRADE,CHAT_UPGRADE,TOPIC_UPGRADE,MAKER_UPGRADE,PLAN_UPGRADE,LENGTH_UPGRADE,FULL_UPGRADE,LANGUAGE_UPGRADE,ALWAYS_UPGRADE,SOUND_UPGRADE,DOOR_UPGRADE)[db.execute('PRAGMA user_version').fetchone()[0]:]:
                db.executescript(script)
        finally:
            db.close()

    @contextmanager
    def tx(self):
        db=sqlite3.connect(self.path,timeout=10,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
            except BaseException:
                db.execute('ROLLBACK')
                raise
            db.execute('COMMIT')
        finally:
            db.close()

    # Reading

    def rows(self,sql,*args):
        with self.tx() as db:
            return [dict(row) for row in db.execute(sql,args)]

    def row(self,sql,*args):
        found=self.rows(sql,*args)
        return found[0] if found else None

    def card(self,number):
        return self.row('SELECT * FROM cards WHERE id=?',number)

    def latest(self,card,kind):
        with self.tx() as db:
            return self._latest(db,card,kind)

    def sources(self,version):
        with self.tx() as db:
            return self._sources(db,version)

    def used(self):
        """Links and titles already shown, so Scout does not offer them again. They are also kept for after a clean start."""
        with self.tx() as db:    # The others read the file only while they have the database, so nobody has it open now.
            links,titles=self._used(db)
            new=self.shown.with_suffix('.new')
            new.write_text(json.dumps(dict(links=links,titles=titles),ensure_ascii=False),encoding='utf8')
            new.replace(self.shown)
        return links,titles

    def _used(self,db):
        links=[r[0] for r in db.execute('SELECT DISTINCT url FROM sources ORDER BY url')]
        titles=[r[0] for r in db.execute('SELECT title FROM cards WHERE practice=0 ORDER BY id DESC LIMIT 100')]
        try:
            kept=json.loads(self.shown.read_text(encoding='utf8'))
            earlier=[[text for text in kept[key] if isinstance(text,str)] for key in ('links','titles')]
        except (OSError,ValueError,KeyError,TypeError):
            earlier=[],[]
        return list(dict.fromkeys(links+earlier[0])),list(dict.fromkeys(titles+earlier[1]))[:100]

    def seconds(self):
        """How long the owner wants new videos, or None for the usual length."""
        return self.row('SELECT seconds FROM control')['seconds']

    def language(self,card):
        """The language for the words of a card as dict(name,code), or None for English. It is decided once, when the first script is written."""
        with self.tx() as db:
            found=self._card(db,card)['language']
            if found:
                return named(found)
            next_,usual=db.execute('SELECT language_next,language FROM control').fetchone()
            series=db.execute('SELECT language FROM cards WHERE plan=(SELECT plan FROM cards WHERE id=?) AND language IS NOT NULL ORDER BY part DESC LIMIT 1',(card,)).fetchone()
            found=next_ or usual or (series and series[0])
            if next_:
                db.execute('UPDATE control SET language_next=NULL')
            if found:
                db.execute('UPDATE cards SET language=? WHERE id=?',(found,card))
            return named(found)

    def said(self,card,pictures=False,who=None):
        """What the owner asked to change in the idea and the script of a card so far, oldest first. With pictures, also in its videos, even before the first one was made.
        who is "owner" or "manager" for the words of only one of them."""
        found=self.rows("""SELECT note,decisions.at,decisions.id,who FROM decisions JOIN versions ON versions.id=decisions.version
            WHERE card=?1 AND note!='' AND (kind IN ('idea','script') OR action='words' OR ?2)
            UNION ALL SELECT note,created,0,NULL FROM jobs WHERE card=?1 AND kind='video' AND previous IS NULL AND note!='' AND ?2 ORDER BY 2,3""",card,pictures)
        manager={row['note'] for row in found if row['who']}
        return list(dict.fromkeys(row['note'] for row in found if not who or (row['note'] in manager)==(who=='manager')))

    def corrections(self,card):
        """What the owner wanted different in the words of other videos lately, oldest first, so that Writer learns their taste."""
        return [dict(video=row['title'],said=row['note'][:300]) for row in self.rows("""SELECT cards.title,decisions.note FROM decisions
            JOIN versions ON versions.id=decisions.version JOIN cards ON cards.id=versions.card WHERE cards.id!=? AND practice=0 AND note!=''
            AND (action='words' OR action='change' AND kind IN ('idea','script')) ORDER BY decisions.id DESC LIMIT ?""",card,CORRECTIONS)][::-1]

    def always(self):
        """What the owner wants from every script, oldest first."""
        with self.tx() as db:
            return self._always(db)

    @staticmethod
    def _always(db):
        return [row['text'] for row in db.execute('SELECT text FROM wishes ORDER BY id DESC LIMIT ?',(CORRECTIONS,))][::-1]

    def pictures(self,version):
        return self.rows('SELECT scene,library,kind,page,maker,licence,sha FROM pictures WHERE version=? ORDER BY id',version)

    def resting(self,card):
        """Pages of pictures used by other cards lately."""
        return {row['page'] for row in self.rows('''SELECT DISTINCT page FROM pictures JOIN versions ON versions.id=pictures.version
            JOIN cards ON cards.id=versions.card WHERE cards.id!=? AND versions.created>? AND cards.state NOT IN ('rejected','expired')''',
            card,self.clock()-REST*DAY)}

    def finished(self,days):
        """Cards that closed at least this many days ago."""
        return [row['id'] for row in self.rows("SELECT id FROM cards WHERE state IN ('rejected','expired','done') AND updated<?",self.clock()-days*DAY)]

    def step(self,card,words=None):
        """A worker says what it is doing with a card, or that it is finished. It stops here if nobody wants the work any more."""
        if not words:
            self.steps.pop(card,None)
            return
        if (job:=getattr(self.mine,'job',None)) and self.row('SELECT state FROM jobs WHERE id=?',job)['state']=='cancelled':
            raise Stopped
        self.steps[card]=words

    def now(self,card):
        with self.tx() as db:
            return self._now(db,card)

    def _now(self,db,card):
        if self._question(db,card):
            return card['reason'].replace('Scout asks','Scout asked the owner',1)+' (work goes on when the owner answers)'
        return rules.MADE if self.made(card) else rules.now(card,self.steps.get(card['id']),self._hold(db,card)[0])

    @staticmethod
    def made(card):
        """True for an approved video. Nobody can post yet, so it waits and can still change."""
        return card['state']==rules.WORKING['post'] and not card['practice']

    def _work(self,db,card):
        """The job somebody does on a card now or next."""
        return self._one(db,"SELECT * FROM jobs WHERE card=? AND state IN ('queued','running') ORDER BY id DESC LIMIT 1",card)

    def _hold(self,db,card):
        """What keeps the work on a card from starting, for ChatGPT and for the owner. Empty if it has begun or starts in a moment."""
        job=self._work(db,card['id'])
        if not job or job['state']=='running' or self.made(card):
            return '',''
        who=rules.WORKER[job['kind']]
        if db.execute('SELECT paused FROM control').fetchone()[0]:
            return 'the team is paused until the owner writes Resume','The team is paused, so it starts when you write Resume.'
        if not card['practice'] and not job['attempts'] and (when:=self._full(db)):
            return f'the ChatGPT allowance is used up. It starts by itself {when}',f'The ChatGPT allowance is used up, so it starts by itself {when}.'
        if job['kind']=='idea' and db.execute("SELECT 1 FROM batches WHERE state='running'").fetchone():
            return f'{who} is still looking for new ideas',f'{who} is still looking for new ideas and starts this right after.'
        if self._mute(db,job):
            return "it needs the owner's voice recording as a sound file in this chat",'I wait for your voice recording. Send or forward the sound file here.'
        line=[row['card'] for row in db.execute(f"""SELECT card,kind,jobs.state FROM jobs JOIN cards ON cards.id=jobs.card WHERE kind=? AND jobs.state IN ('queued','running')
            ORDER BY jobs.state='running' DESC,{NEXT}""",(job['kind'],)).fetchall() if not self._mute(db,row)]
        ahead=[rules.label(number) for number in line[:line.index(card['id'])]]
        if len(ahead)<2:
            return (f'{who} is still on {ahead[0]}',f'{who} is still on {ahead[0]} and starts this right after.') if ahead else ('','')
        first=f"{who} does {', '.join(ahead[:-1])} and {ahead[-1]} first"
        return first,first+', and this right after.'

    def _soon(self,db,card):
        """Tell the owner why the work on a card has to wait, or nothing."""
        words=self._hold(db,self._card(db,card['id']))[1]
        return ' '+words if words else ''

    def taste(self):
        """What the owner said about videos lately, oldest first."""
        return [row['text'] for row in self.rows('SELECT text FROM taste ORDER BY id DESC LIMIT ?',REMARKS)][::-1]

    def drawn(self,approved,many):
        """What Maker used for the latest drawn videos, newest first."""
        found=self.rows("SELECT data FROM versions WHERE kind='video' AND data LIKE '%\"art\"%'"+(" AND id IN (SELECT version FROM decisions WHERE action='approve')" if approved else '')+' ORDER BY id DESC LIMIT ?',many)
        return [data for row in found if 'art' in (data:=json.loads(row['data']))]

    def liked(self):
        """The best scene of the two latest videos the owner approved, for Maker to learn from."""
        best=[max((s for s in data['scenes'] if s.get('html')),key=lambda s:s.get('score',0),default=None) for data in self.drawn(True,2)]
        return [scene['html'] for scene in best if scene]

    def looks(self):
        """How the latest videos looked, so that the next one looks different."""
        found={}
        for data in self.drawn(False,12):
            art=data['art']
            found.setdefault(art['look'],{key:art[key] for key in ('look','colors','font','music')}|dict(places=[s.get('place','') for s in art['scenes']]))
        return list(found.values())[:4]

    def lessons(self):
        """What Maker learned from his own mistakes and the owner's wishes, newest first."""
        return list(dict.fromkeys(lesson for data in self.drawn(False,30) for lesson in data.get('lessons',())))[:12]

    def _remember(self,db,version,text):
        db.execute('INSERT INTO taste(version,text,at) VALUES(?,?,?)',(version['id'],text[:300],self.clock()))

    # Shared steps. Each runs inside the caller's transaction.

    @staticmethod
    def _one(db,sql,*args):
        row=db.execute(sql,args).fetchone()
        return dict(row) if row else None

    def _card(self,db,number):
        return self._one(db,'SELECT * FROM cards WHERE id=?',number)

    def _latest(self,db,card,kind):
        return self._one(db,'SELECT * FROM versions WHERE card=? AND kind=? ORDER BY number DESC LIMIT 1',card,kind)

    @staticmethod
    def _sources(db,version):
        return [Source(*row[:5],bool(row[5])) for row in db.execute(
            'SELECT publisher,title,url,date,text,first_hand FROM sources WHERE version=? ORDER BY number',(version,))]

    def _source(self,db,card,kind):
        """The newest version of the earlier step, which the owner must have approved."""
        earlier=rules.before(kind)
        if not earlier:
            return None
        version=self._latest(db,card,earlier)
        approved=version and self._one(db,"SELECT id FROM decisions WHERE version=? AND action='approve' AND fingerprint=?",
                                       version['id'],version['fingerprint'])
        if not approved:
            raise rules.Forbidden(f'No approved {earlier} for C{card}')
        return version

    def _event(self,db,what,card=None,detail=''):
        db.execute('INSERT INTO events(at,what,card,detail) VALUES(?,?,?,?)',(self.clock(),what,card,detail))

    def _say(self,db,kind,card=None,version=None,text=''):
        db.execute('INSERT INTO outbox(kind,card,version,text,created) VALUES(?,?,?,?,?)',(kind,card,version,text,self.clock()))

    def _button(self,db,card,action,version=None):
        db.execute('INSERT INTO buttons(code,card,version,action) VALUES(?,?,?,?)',(secrets.token_hex(8),card,version,action))

    def _set(self,db,card,action,kind,reason=None):
        state=rules.move(card['state'],action,kind,bool(card['practice']))
        db.execute('UPDATE cards SET state=?,reason=?,updated=? WHERE id=?',(state,reason,self.clock(),card['id']))
        self._event(db,action,card['id'],f"{kind}: {card['state']} -> {state}")
        return state

    def _queue(self,db,card,kind,note='',previous=None,again=None):
        return db.execute("INSERT INTO jobs(card,kind,previous,note,state,created,again) VALUES(?,?,?,?,'queued',?,?)",
                          (card,kind,previous,note,self.clock(),again)).lastrowid

    def _intact(self,version):
        """Ask for the files to be checked outside this transaction, then use the answer."""
        if not version['file']:
            return True
        if version['id'] not in self.seen_files.known:
            raise Unchecked(version)
        return self.seen_files.known[version['id']]

    def _offer(self,db,version):
        """Put a version in front of the owner with fresh buttons."""
        for action in rules.CHOICES[version['kind']]:
            self._button(db,version['card'],action,version['id'])
        self._say(db,'review',version['card'],version['id'])

    def _remake(self,db,card,version):
        """A file changed or vanished. Make it again once, exactly the same, and return to review."""
        kind=version['kind']
        db.execute("UPDATE jobs SET state='cancelled' WHERE card=? AND state IN ('queued','running')",(card['id'],))
        db.execute('UPDATE buttons SET used=? WHERE card=? AND used IS NULL',(self.clock(),card['id']))
        self._set(db,card,'remake',kind)
        made=self._one(db,'SELECT * FROM jobs WHERE id=?',version['job'])
        job=self._queue(db,card['id'],kind,made['note'],made['previous'],version['id'])
        if made['again']:    # Something keeps changing the files, and making them again would never end.
            db.execute("UPDATE jobs SET state='failed' WHERE id=?",(job,))
            self._stick(db,self._card(db,card['id']),kind,f"The {rules.NAME[kind]} file changed or went missing twice")
            return f"The file changed again after you saw it. {rules.label(card['id'])} is stuck."
        self._say(db,'note',card['id'],text=f"{rules.label(card['id'])} · The {rules.NAME[kind]} v{version['number']} file changed or went missing, "
                  'so that version no longer counts. A new one is being made for you to review.')
        return 'The file changed after you saw it. A new version is on its way.'

    def _stick(self,db,card,kind,reason):
        self._set(db,card,'fail',kind,reason)
        self._button(db,card['id'],'retry')
        self._button(db,card['id'],'close')
        self._say(db,'stuck',card['id'])

    # Work

    def new_card(self,title,*,series='',lane='slow',practice=False,note=''):
        title=title.strip()
        if not 1<=len(title)<=TITLE_LIMIT:
            raise ValueError(f'A title needs 1 to {TITLE_LIMIT} characters')
        with self.tx() as db:
            return self._new_card(db,title,series,lane,practice,note)

    def _new_card(self,db,title,series='',lane='slow',practice=False,note=''):
        now=self.clock()
        deadline=now+IDEA_HOURS*3600 if lane=='fast' else None
        number=db.execute('INSERT INTO cards(title,series,lane,practice,state,deadline,created,updated) VALUES(?,?,?,?,?,?,?,?)',
                          (title,series,lane,int(practice),'thinking',deadline,now,now)).lastrowid
        self._event(db,'created',number,title)
        self._queue(db,number,'idea',note)
        return number

    @unlocked
    def claim(self,can=None,costly=()):
        """Take the next queued job, or None when paused, busy or idle.
        can lists the (practice, kind) pairs the caller does. Others may be at work at the same time. costly lists those that use Plus."""
        with self.tx() as db:
            self._expire(db)
            pair=lambda job:(bool(job['practice']),job['kind'])
            jobs=[job for job in db.execute(f"SELECT jobs.*,cards.practice FROM jobs JOIN cards ON cards.id=jobs.card WHERE jobs.state IN ('queued','running') ORDER BY {NEXT}").fetchall()
                  if (can is None or pair(job) in can) and not self._mute(db,job)]
            if db.execute('SELECT paused FROM control').fetchone()[0] or any(job['state']=='running' for job in jobs):
                return None
            for job in jobs:
                if job['attempts'] or pair(job) not in costly or not self._broke(db):    # A second try was already paid for.
                    break
            else:
                return None
            card=self._card(db,job['card'])
            source=self._source(db,card['id'],job['kind'])
            if source and not self._intact(source):
                self._remake(db,card,source)
                return None
            db.execute("UPDATE jobs SET state='running',attempts=attempts+1 WHERE id=?",(job['id'],))
            last=self._latest(db,card['id'],job['kind'])
            number=last['number']+1 if last else 1
            previous,again=(self._one(db,'SELECT * FROM versions WHERE id=?',job[key]) for key in ('previous','again'))
            pages=self._sources(db,(previous or source or dict(id=None))['id'])
            self.mine.job=job['id']
            return Job(job['id'],card,job['kind'],source,previous,job['note'],number,
                       self.media/f"C{card['id']}"/f"{job['kind']}-v{number}",tuple(pages),self._used(db),again)

    def running(self):
        """Jobs left unfinished by a crash. Call only before the runner starts."""
        return self.rows("SELECT jobs.*,cards.practice FROM jobs JOIN cards ON cards.id=jobs.card WHERE jobs.state='running'")

    def finish(self,job,result):
        """Save a version and ask the owner. Returns False if the card moved on meanwhile."""
        if result.kind!=job.kind or not isinstance(result.body,str) or not result.body.strip():
            raise BadResult('The worker returned an empty or wrong result')
        if units(result.body)>(CAPTION_LIMIT if result.preview else TEXT_LIMIT):
            raise BadResult('The result is too long to show you in full')
        if bool(result.file)!=bool(result.preview):
            raise BadResult('The video has no phone copy')
        if result.preview and Path(result.preview).stat().st_size>PREVIEW_BYTES:
            raise BadResult('The phone copy is too large to send')
        shas=[file_sha(p) if p else None for p in (result.file,result.preview)]
        with self.tx() as db:
            self._expire(db)
            row=self._one(db,'SELECT * FROM jobs WHERE id=?',job.id)
            card=self._card(db,job.card['id'])
            if row['state']!='running' or card['state']!=rules.WORKING[job.kind]:
                self._event(db,'discarded',card['id'],job.kind)
                return False
            self._save(db,card,job.id,job.number,result,shas,job.source['fingerprint'] if job.source else None)
            return True

    def _save(self,db,card,job,number,result,shas=(None,None),earlier=None):
        """Store one version and put it in front of the owner."""
        parts=[card['id'],result.kind,number,result.body,*shas,earlier]
        if result.sources or result.data:
            parts+=[result.data,[[s.url,hashlib.sha256(s.text.encode()).hexdigest()] for s in result.sources]]
        fingerprint=hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()
        if result.lane:
            if not 1<=len(result.title.strip())<=TITLE_LIMIT:
                raise BadResult(f'An idea title needs 1 to {TITLE_LIMIT} characters')
            db.execute('UPDATE cards SET title=?,series=?,lane=?,deadline=? WHERE id=?',(result.title.strip(),result.series,result.lane,
                self.clock()+IDEA_HOURS*3600 if result.lane=='fast' else None,card['id']))
        version=db.execute('''INSERT INTO versions(card,kind,number,body,file,file_sha,preview,preview_sha,fingerprint,job,data,created)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(card['id'],result.kind,number,result.body,str(result.file) if result.file else None,
            shas[0],str(result.preview) if result.preview else None,shas[1],fingerprint,job,result.data,self.clock())).lastrowid
        for place,s in enumerate(result.sources,1):
            db.execute('INSERT INTO sources(version,number,publisher,title,url,date,text,first_hand) VALUES(?,?,?,?,?,?,?,?)',
                       (version,place,s.publisher,s.title,s.url,s.date,s.text,int(s.first_hand)))
        for p in result.pictures:
            db.execute('INSERT INTO pictures(version,scene,library,kind,page,maker,licence,sha) VALUES(?,?,?,?,?,?,?,?)',
                       (version,*(p[key] for key in ('scene','library','kind','page','maker','licence','sha'))))
        db.execute("UPDATE jobs SET state='done' WHERE id=?",(job,))
        self._set(db,card,'ready',result.kind)
        version=self._one(db,'SELECT * FROM versions WHERE id=?',version)
        if self._go_on_saved(db,version,True):
            return
        if not result.go:
            return self._offer(db,version)
        self._say(db,'note',card['id'],text=result.go)
        with self.speaking(self._given(db,card['id'])['who']):
            self._decide(db,version,self._card(db,card['id']),'approve',now=True)

    def _go_on_saved(self,db,version,new=False):
        """Start what the owner asked for while this version was in work. Returns False if there is nothing."""
        card=self._card(db,version['card'])
        rows=db.execute("SELECT action,note FROM later WHERE card=? AND kind=? AND state='waiting' ORDER BY id",(card['id'],version['kind'])).fetchall()
        if not rows:
            return False
        db.execute("UPDATE later SET state='done' WHERE card=? AND kind=? AND state='waiting'",(card['id'],version['kind']))
        kind=version['kind']
        action='words' if kind=='video' and any(row['action']=='words' for row in rows) else 'change'
        note='\n'.join(row['note'] for row in rows)
        self._decide(db,version,card,action,note)
        made='script' if action=='words' else kind
        coming=rules.label(card['id'],made,self._latest(db,card['id'],made)['number']+1)
        quote=' / '.join(note.split('\n'))
        self._say(db,'note',card['id'],text=f"{rules.WORKER[kind]}: {rules.label(card['id'],kind,version['number'])} is done. You wanted something else meanwhile, "
                  f"so that starts now: “{quote[:200]+'…' if len(quote)>200 else quote}”. I'll send you {coming} to {'approve' if made=='script' else 'check'}.")
        if new and version['preview']:
            self._say(db,'look',card['id'],version['id'])    # It was work, so the owner may see it.
        return True

    @staticmethod
    def _saved(db,card):
        """What waits for the end of the work on a card, for ChatGPT."""
        notes=[row[0] for row in db.execute("SELECT note FROM later WHERE card=? AND state='waiting' ORDER BY id",(card,))]
        return dict(saved=notes) if notes else {}

    def _later(self,db,card,action,note):
        """Keep a wish for the end of the work that is going on."""
        kind=next((k for k,state in rules.WORKING.items() if state==card['state']),None) or self._last(db,card['id'])['kind']
        if not db.execute("SELECT 1 FROM later WHERE card=? AND action=? AND note=? AND state='waiting'",(card['id'],action,note)).fetchone():
            db.execute('INSERT INTO later(card,kind,action,note,at) VALUES(?,?,?,?,?)',(card['id'],kind,action,note,self.clock()))

    @staticmethod
    def _kept(db,card):
        """Take back the wishes that waited for work nobody finished. They go with the next try."""
        notes=[row[0] for row in db.execute("SELECT note FROM later WHERE card=? AND state='waiting' ORDER BY id",(card,))]
        db.execute("UPDATE later SET state='done' WHERE card=? AND state='waiting'",(card,))
        return notes

    def decline(self,job,reason):
        """The worker made nothing on purpose. The version the owner already has comes back."""
        with self.tx() as db:
            row,card=self._one(db,'SELECT * FROM jobs WHERE id=?',job.id),self._card(db,job.card['id'])
            if row['state']!='running' or card['state']!=rules.WORKING[job.kind]:
                return
            db.execute("UPDATE jobs SET state='done' WHERE id=?",(job.id,))
            self._set(db,card,'ready',job.kind)
            self._event(db,'declined',card['id'],json.dumps(dict(job=job.id,reason=reason),ensure_ascii=False))
            self._say(db,'note',card['id'],text=f"{rules.label(card['id'])} · {reason}")
            if not self._go_on_saved(db,job.previous):
                self._offer(db,job.previous)

    # Plans for the owner's own ideas

    def add_ready(self,sent,who):
        """A finished script from the owner's manager. It skips the idea and begins with the check of its facts. Returns the card and what happened."""
        with self.tx() as db:
            same=db.execute(f"SELECT id FROM cards WHERE title=? AND practice=0 AND state NOT IN ({','.join('?'*len(rules.CLOSED))})",(sent['title'],*rules.CLOSED)).fetchone()
            if same:
                return None,f'There is already an open video with this title, {rules.label(same[0])}, so nothing was added.'
            number=self._new_card(db,sent['title'])
            style=sent['style'] or f"A short video: {sent['title']}"
            data=dict(want=sent['title'],kind='',must=[],must_not=[],look='',tone='',parts=[sent['title']],invented=sent['invented'],given=dict(sent,who=who))
            plan=db.execute('INSERT INTO plans(wish,data,created) VALUES(?,?,?)',(style,json.dumps(data,ensure_ascii=False),self.clock())).lastrowid
            db.execute("UPDATE cards SET plan=?,part=1,speaker='own' WHERE id=?",(plan,number))    # ElevenLabs is never paid for these.
            said='\n\n'.join(b['say'] for b in sent['beats'])
            self._save(db,self._card(db,number),self._work(db,number)['id'],1,Result('idea',f"{sent['title']}\n\n{said}\n\n{style}",
                       go=f"{who} sent a finished script: {rules.label(number)}, {sent['title']}. Writer only checks the facts."))
            return number,f'{rules.label(number)} is in. The facts are checked now, which takes a few minutes.'

    def _given(self,db,card):
        """The finished script a card came with, or None."""
        return (self._plan_of(db,card) or {}).get('given')

    def save_plan(self,card,wish,data):
        """Keep what Scout understood from the owner's words, so it is never paid for twice."""
        with self.tx() as db:
            plan=db.execute('INSERT INTO plans(wish,data,created) VALUES(?,?,?)',(wish,json.dumps(data,ensure_ascii=False),self.clock())).lastrowid
            db.execute('UPDATE cards SET plan=?,part=1 WHERE id=?',(plan,card))

    def plan_of(self,card):
        """The plan behind a card, with the approved words of the parts before it. None for ideas Scout found by himself."""
        with self.tx() as db:
            return self._plan_of(db,card)

    def _plan_of(self,db,card):
        row=self._one(db,'SELECT plans.*,cards.part FROM plans JOIN cards ON cards.plan=plans.id WHERE cards.id=?',card)
        if not row:
            return None
        earlier=db.execute('''SELECT cards.part,versions.data FROM versions JOIN cards ON cards.id=versions.card JOIN decisions ON decisions.version=versions.id
            WHERE cards.plan=? AND cards.part<? AND cards.state NOT IN ('rejected','expired') AND versions.kind='script' AND decisions.action='approve'
            ORDER BY cards.part,versions.number''',(row['id'],row['part'])).fetchall()
        data=json.loads(row['data'])
        said={part:' '.join(beat['say'] for beat in json.loads(script)['beats']) for part,script in earlier if script}    # The newest version comes last and wins.
        return dict(data,id=row['id'],wish=row['wish'],state=row['state'],part=row['part'],
                    earlier=[dict(part=part,title=data['parts'][part-1],say=say) for part,say in said.items()])

    def keep_links(self,card,links):
        """Remember what a paid web search found for this part. None forgets it."""
        with self.tx() as db:
            plan=self._one(db,'SELECT plans.*,cards.part FROM plans JOIN cards ON cards.plan=plans.id WHERE cards.id=?',card)
            data=json.loads(plan['data'])
            data.setdefault('links',{}).pop(str(plan['part']),None)
            if links is not None:
                data['links'][str(plan['part'])]=list(links)
            db.execute('UPDATE plans SET data=? WHERE id=?',(json.dumps(data,ensure_ascii=False),plan['id']))

    def _next_part(self,db,card):
        """Make the card for the part after this one. Returns the words for the owner, or None if nothing follows."""
        plan=self._plan_of(db,card['id'])
        if not plan or plan['state']!='active' or plan['part']>=len(plan['parts']):
            return None
        return self._part(db,plan,plan['part']+1)

    def _part(self,db,plan,part):
        if self._holder(db,plan,part):
            return None
        name=plan['parts'][part-1]
        number=self._new_card(db,name[:TITLE_LIMIT],note=plan['wish'])
        db.execute('UPDATE cards SET plan=?,part=? WHERE id=?',(plan['id'],part,number))
        return f"Scout is preparing part {part} of {len(plan['parts'])}: {name}."

    def _holder(self,db,plan,part):
        """The card that has this part, unless it was dropped."""
        return self._one(db,"SELECT * FROM cards WHERE plan=? AND part=? AND state NOT IN ('rejected','expired')",plan['id'],part)

    def _part_of(self,db,card):
        """Such as "2 of 6", or '' if the card is not part of a series."""
        plan=self._plan_of(db,card) or dict(parts=[])
        return f"{plan['part']} of {len(plan['parts'])}" if len(plan['parts'])>1 else ''

    def part_of(self,card):
        with self.tx() as db:
            return self._part_of(db,card)

    def _wish_series(self,db,wish):
        """Stop a series, or go on with the first part that is not made yet."""
        name=rules.label(wish.card)
        if not self._card(db,wish.card):
            return f'Team: There is no {name}.'
        plan=self._plan_of(db,wish.card)
        if not plan or len(plan['parts'])<2:
            return f'Team: {name} is not part of a series.'
        if wish.do=='stop_series':
            db.execute("UPDATE plans SET state='stopped' WHERE id=?",(plan['id'],))
            return 'Team: The series is stopped, so no new part starts. Parts that are already on their way go on. Write "next part" to continue it.'
        db.execute("UPDATE plans SET state='active' WHERE id=?",(plan['id'],))
        for part in range(1,len(plan['parts'])+1):
            card=self._holder(db,plan,part)
            if not card:
                return self._part(db,plan,part)+self._delay(db)
            if card['state'] not in ('planning','post_review','done',*rules.AFTER_APPROVAL):
                return f"Team: First comes {rules.label(card['id'])}, part {part}: {self._now(db,card)}.".replace("the owner's",'your')
        return f"Team: All {len(plan['parts'])} parts of this series are made."

    def asked(self,job,question):
        """Scout needs one answer from the owner before he can go on."""
        with self.tx() as db:
            card=self._card(db,job.card['id'])
            if self._one(db,'SELECT state FROM jobs WHERE id=?',job.id)['state']!='running' or card['state']!=rules.WORKING[job.kind]:
                return
            db.execute("UPDATE jobs SET state='asked' WHERE id=?",(job.id,))
            self._set(db,card,'fail',job.kind,f'Scout asks: {question}')
            self._button(db,card['id'],'close')
            self._say(db,'stuck',card['id'])

    def _question(self,db,card):
        """The job that waits for the owner's answer, or None."""
        job=self._one(db,'SELECT * FROM jobs WHERE card=? ORDER BY id DESC LIMIT 1',card['id']) if card['state']=='stuck' else None
        return job if job and job['state']=='asked' else None

    def _go_on(self,db,card,job,answer):
        """Give Scout the owner's answer."""
        db.execute('UPDATE buttons SET used=? WHERE card=? AND used IS NULL',(self.clock(),card['id']))
        question=card['reason'].removeprefix('Scout asks: ')
        self._set(db,card,'retry',job['kind'])
        self._queue(db,card['id'],job['kind'],f'{job["note"]}{ANSWERED}{question}\nOwner: {answer}')
        return f"Scout: Thanks, that helps. I'm working on {rules.label(card['id'])}."

    def change_parts(self,card,parts):
        """Take a new list of parts from this card on. Parts before it, and parts that already have another card, keep their names."""
        with self.tx() as db:
            plan=self._one(db,'SELECT plans.*,cards.part FROM plans JOIN cards ON cards.plan=plans.id WHERE cards.id=?',card)
            data=json.loads(plan['data'])
            old,mine=data['parts'],plan['part']
            others={part for part, in map(tuple,db.execute("SELECT part FROM cards WHERE plan=? AND id!=? AND state NOT IN ('rejected','expired')",(plan['id'],card)))}
            keep=lambda n:n<mine or n in others or n>len(parts)
            data['parts']=[old[n-1] if keep(n) else parts[n-1] for n in range(1,max(len(parts),mine,*others)+1)]
            db.execute('UPDATE plans SET data=? WHERE id=?',(json.dumps(data,ensure_ascii=False),plan['id']))

    # Scout's batches of ideas

    def want_ideas(self):
        """Ask Scout for new ideas. False if a batch is already going or enough ideas are waiting."""
        with self.tx() as db:
            return self._want(db)

    def _want(self,db,topic='',asked=False):
        busy=db.execute("SELECT 1 FROM batches WHERE state IN ('queued','running')").fetchone()
        waiting=db.execute("SELECT count(*) FROM cards WHERE practice=0 AND state IN ('idea_review','thinking')").fetchone()[0]
        if busy or waiting>=IDEAS and not (topic or asked):    # Asked for in words, a new search is what the owner wants.
            return False
        db.execute("INSERT INTO batches(state,created,topic) VALUES('queued',?,?)",(self.clock(),topic))
        return True

    def topic(self,batch):
        """The subject the owner named for this search, or ''."""
        return self.row('SELECT topic FROM batches WHERE id=?',batch)['topic']

    def batch(self):
        """'queued', 'running' or None."""
        found=self.row("SELECT state FROM batches WHERE state IN ('queued','running')")
        return found and found['state']

    def claim_batch(self):
        with self.tx() as db:
            batch=self._one(db,"SELECT * FROM batches WHERE state='queued'")
            if not batch or db.execute('SELECT paused FROM control').fetchone()[0] or self._broke(db):
                return None
            db.execute("UPDATE batches SET state='running' WHERE id=?",(batch['id'],))
            return batch['id']

    def finish_batch(self,batch,ideas):
        with self.tx() as db:
            for idea in ideas:
                if idea.kind!='idea' or not idea.body.strip() or units(idea.body)>TEXT_LIMIT:
                    raise BadResult('An idea was empty or too long to show you in full')
                now=self.clock()
                number=db.execute("INSERT INTO cards(title,series,lane,practice,state,created,updated) VALUES('New idea','','slow',0,'thinking',?,?)",
                                  (now,now)).lastrowid
                self._event(db,'created',number,'Scout')
                job=self._queue(db,number,'idea')
                self._save(db,self._card(db,number),job,1,idea)
            db.execute("UPDATE batches SET state='done' WHERE id=?",(batch,))

    def fail_batch(self,batch,reason):
        """Never repeated by itself, because it may already have used a Plus request."""
        with self.tx() as db:
            db.execute("UPDATE batches SET state='failed',reason=? WHERE id=?",(reason,batch))
            self._event(db,'batch failed',None,reason)
            topic=self._one(db,'SELECT topic FROM batches WHERE id=?',batch)['topic']
            about,again=(f' looking for ideas about {topic}','Ask again to retry') if topic else ('','Send /ideas to try again')
            self._say(db,'note',text=f'Scout could not finish{about}. Reason: {reason}. {again}. That can use 1 Plus request.')

    def recover_batch(self):
        """Call only before the runner starts."""
        for batch in self.rows("SELECT id FROM batches WHERE state='running'"):
            self.fail_batch(batch['id'],'The laptop stopped during this step')

    # ChatGPT Plus requests

    def _spent(self,db):
        return db.execute("SELECT count(*) FROM turns WHERE at>=? AND what NOT IN ('chat','answer')",(schedule.week_start(self.clock()),)).fetchone()[0]

    def spent(self):
        with self.tx() as db:
            return self._spent(db)

    def spent_on(self,card):
        """All the requests for the work on one card so far."""
        return self.row("SELECT count(*) AS n FROM turns WHERE card=? AND what NOT IN ('chat','answer')",card)['n']

    def _broke(self,db):
        """True while the ChatGPT allowance is used up. Tells the owner once."""
        when=self._full(db)
        if not when:
            return False
        full,told=db.execute('SELECT full,told FROM control').fetchone()
        if told!=full:
            db.execute('UPDATE control SET told=full')
            self._say(db,'note',text=f'The ChatGPT allowance is used up. Waiting work goes on by itself {when}.')
        return True

    def _full(self,db):
        """When the ChatGPT allowance is back, in words, or None if there is some now."""
        full=db.execute('SELECT full FROM control').fetchone()[0]
        return f'{datetime.fromtimestamp(full):on %A at %H:%M}' if full and full>self.clock() else None

    def full(self,until):
        """Remember that the allowance is used up until then, or with 0 that there is some again."""
        with self.tx() as db:
            if until==0:
                db.execute('UPDATE control SET full=NULL WHERE full IS NOT NULL')
                return None
            db.execute('UPDATE control SET full=?',(max(until or 0,self.clock()+60)+60 if until else self.clock()+PAUSE,))
            return self._full(db)

    def rest(self,number):
        """Put work back in line, as if it had not started. What it already made is kept."""
        with self.tx() as db:
            db.execute("UPDATE jobs SET state='queued',attempts=0 WHERE id=? AND state='running'",(number,))

    def rest_batch(self,number):
        with self.tx() as db:
            db.execute("UPDATE batches SET state='queued' WHERE id=? AND state='running'",(number,))

    def spend(self,what,card):
        """Record a Plus request just before it is sent. Returns its number."""
        with self.tx() as db:
            return db.execute('INSERT INTO turns(at,what,card) VALUES(?,?,?)',(self.clock(),what,card)).lastrowid

    def cost(self,turn,tokens):
        with self.tx() as db:
            db.execute('UPDATE turns SET tokens=? WHERE id=?',(tokens,turn))

    def fail(self,number,reason,retry):
        """Try local work again up to three times. Anything that may cost money stops at once."""
        with self.tx() as db:
            job=self._one(db,'SELECT * FROM jobs WHERE id=?',number)
            if job['state']!='running':
                return
            self._event(db,'failed',job['card'],reason)
            if retry and job['attempts']<TRIES:
                db.execute("UPDATE jobs SET state='queued' WHERE id=?",(number,))
                return
            db.execute("UPDATE jobs SET state='failed' WHERE id=?",(number,))
            card=self._card(db,job['card'])
            if card['state']==rules.WORKING[job['kind']]:
                self._stick(db,card,job['kind'],reason)

    # Talking with the owner

    def hear(self,text,message=None,reply_to=None,who=None,seen=None):
        """Save a message before anything is done with it. False if Telegram already sent us this one.
        Somebody other than the owner writes on the page, and seen is the newest version it showed them."""
        with self.tx() as db:
            if who:
                self._say(db,'note',text=f'{who} wrote: {text}')
            return bool(db.execute('INSERT OR IGNORE INTO talk(message,reply_to,text,at,who,seen) VALUES(?,?,?,?,?,?)',
                                   (message,reply_to,text,self.clock(),who,seen)).rowcount)

    def next_talk(self):
        """Take the oldest message nobody has read, one at a time."""
        with self.tx() as db:
            if db.execute("SELECT 1 FROM talk WHERE state IN ('running','answering')").fetchone():
                return None
            row=self._one(db,"SELECT * FROM talk WHERE state='waiting' ORDER BY id LIMIT 1")
            if not row:
                return None
            db.execute("UPDATE talk SET state='running' WHERE id=?",(row['id'],))
            heard=self._heard(db,row)
            return Talk(row['id'],row['text'],row['message'],row['reply_to'],*(tuple(r[k] for r in heard) for k in ('text','message')),row['who'])

    def _heard(self,db,row):
        """This message, after the unbroken run of messages the team had to ask about today."""
        run=[row]
        for before in db.execute('SELECT * FROM talk WHERE id<? AND at>=? AND who IS ? ORDER BY id DESC',(row['id'],self.clock()-DAY,row['who'])):
            if before['state']!='asked':
                break
            run.append(dict(before))
        return run[::-1]

    def talking(self):
        return bool(self.row("SELECT 1 FROM talk WHERE state IN ('waiting','running','answering')"))

    def view(self,talk):
        """What ChatGPT may know when it works out what the owner wants. No text from the web, so a page cannot give orders."""
        with self.tx() as db:
            cards=[]
            closed=','.join(f"'{state}'" for state in rules.CLOSED)
            for card in db.execute(f'''SELECT * FROM cards WHERE state NOT IN ({closed}) OR id IN
                    (SELECT id FROM cards WHERE state IN ({closed}) ORDER BY id DESC LIMIT 10) ORDER BY id''').fetchall():
                newest=self._one(db,'SELECT kind,number FROM versions WHERE card=? ORDER BY id DESC LIMIT 1',card['id']) or dict(kind=None,number=None)
                cards.append(dict(card=card['id'],title=card['title'],state=card['state'],now=self._now(db,card),kind=newest['kind'],version=newest['number'],slot=card['slot'],
                                  **({'part':part} if (part:=self._part_of(db,card['id'])) else {}),**self._saved(db,card['id'])))
            recent=db.execute('''SELECT text,reply,answer,about,at FROM talk WHERE id<? AND at>=? AND who IS ? AND state IN ('asked','done','failed') ORDER BY id DESC LIMIT ?''',
                              (talk.id,self.clock()-DAY,talk.who,RECENT)).fetchall()
            return dict(cards=cards,recent=self._in_order(db,[(r['at'],dict(owner=r['text'],team=self._told(r))) for r in reversed(recent)]),
                        replying_to=self._one(db,'''SELECT outbox.card,versions.kind,versions.number AS version,
                            CASE outbox.kind WHEN 'confirm' THEN 'confirm '||outbox.text ELSE outbox.kind END AS message FROM outbox
                            LEFT JOIN versions ON versions.id=outbox.version WHERE outbox.message=? AND outbox.card IS NOT NULL''',talk.reply_to))

    def _in_order(self,db,said):
        """The conversation with what was sent for approval and decided in between, also with buttons, so that "is it done?" is understood."""
        since,event=self.clock()-DAY,lambda who,row:(row['at'],dict(event=f"{who} {rules.label(row['card'],row['kind'],row['number'])}"+row.get('end','')))
        events=[event(rules.WORKER[row['kind']]+' sent',dict(row,end=' for approval.')) for row in db.execute('''SELECT outbox.created AS at,versions.card,versions.kind,versions.number FROM outbox
            JOIN versions ON versions.id=outbox.version WHERE outbox.kind='review' AND outbox.message IS NOT NULL AND outbox.created>=?''',(since,))]
        events+=[event((row['who'] or 'The owner')+' '+rules.DONE[row['action']],dict(row,end='.')) for row in db.execute('''SELECT decisions.at,decisions.action,decisions.who,versions.card,versions.kind,versions.number
            FROM decisions JOIN versions ON versions.id=decisions.version WHERE decisions.at>=?''',(since,)) if row['action'] in rules.DONE]
        return [item for _,item in sorted([*sorted(events,key=lambda e:e[0])[-EVENTS:],*said],key=lambda e:e[0])]

    @staticmethod
    def _told(row):
        """What the team said. An answer can repeat words from the web, so only who gave it and about what."""
        if not row['answer']:
            return row['reply']
        cards=' and '.join(map(rules.label,json.loads(row['about'])))
        who=next((w for w in rules.WORKER.values() if row['answer'].startswith(w+':')),'Team')
        return '\n'.join(filter(None,[row['reply'],f'{who} answered this question'+(f' about {cards}' if cards else '')+'.']))

    def talk_failed(self,number,reason):
        """Say what was not done. Never repeated by itself, because it may already have used a request."""
        with self.tx() as db:
            row=self._one(db,'SELECT * FROM talk WHERE id=?',number)
            words=dict(running=f'Team: I could not work that out, so nothing was done. Reason: {reason}. Buttons and commands still work.',
                       answering=f'Team: I could not answer your question. Reason: {reason}.').get(row['state'])
            if words:
                db.execute("UPDATE talk SET state='failed',reply=trim(reply||char(10)||?,char(10)) WHERE id=?",(words,number))
                self._event(db,'talk failed',None,reason)
                self._say(db,'note',text=words)

    def recover_talk(self):
        """Call only before the chat thread starts."""
        for row in self.rows("SELECT id,state FROM talk WHERE state IN ('running','answering')"):
            self.talk_failed(row['id'],'the laptop stopped, so please '+('ask again' if row['state']=='answering' else 'send it again'))
        with self.tx() as db:
            db.execute("UPDATE sounds SET state='waiting' WHERE state='running'")    # Listening again costs nothing.

    @unlocked
    def act(self,number,wishes):
        """Do what the owner asked, all or nothing, by the same rules as the buttons."""
        with self.tx() as db:
            self._expire(db)
            talk=self._one(db,"SELECT * FROM talk WHERE id=? AND state='running'",number)
            if not talk:
                return Acted(False,(),False)
            wishes,unclear=self._sort(wishes)
            if unclear:
                words='Team: '+unclear.ask
                db.execute("UPDATE talk SET state='asked',reply=? WHERE id=?",(words,number))
                self._say(db,'note',text=words)
                return Acted(False,(),False)
            # Our answer comes first, before any buttons it leads to.
            note=db.execute("INSERT INTO outbox(kind,created) VALUES('note',?)",(self.clock(),)).lastrowid
            aside=[]    # What another message tells the owner. Kept so that ChatGPT can follow a plain "yes".
            words='\n'.join(filter(None,[self._wish(db,talk,wish,aside) for wish in wishes]))
            cards={w.card for w in wishes if w.card and self._card(db,w.card)}
            if words:
                db.execute('UPDATE outbox SET text=?,card=? WHERE id=?',(words,cards.pop() if len(cards)==1 else None,note))
            else:
                db.execute('DELETE FROM outbox WHERE id=?',(note,))
            asked=[w for w in wishes if w.do=='question']
            if any(w.do=='status' for w in wishes):
                aside.append('The team sent the list of all cards.')
            about=tuple([n for n in dict.fromkeys(w.card for w in asked) if n and self._card(db,n)][:3])
            db.execute('UPDATE talk SET state=?,reply=?,about=? WHERE id=?',
                       ('answering' if asked else 'done','\n'.join(filter(None,[words,*aside])),json.dumps(about),number))
            return Acted(any(w.do=='status' for w in wishes),about,bool(asked))

    @staticmethod
    def _sort(wishes):
        """One order for each card. Only dropping it and going on with it cannot both be meant, so that is asked about."""
        unclear=next((w for w in wishes if w.do=='unclear'),None)
        found={}
        for wish in wishes:
            if wish.do not in rules.DECISIONS:
                found[len(found),]=wish
            elif wish.card not in found:
                found[wish.card]=wish
            elif wish.do!=found[wish.card].do and 'reject' in (wish.do,found[wish.card].do):
                unclear=unclear or Wish('unclear',ask=f'Should I drop {rules.label(wish.card)}, or go on with it? Nothing is done yet.')
            else:
                found[wish.card]=joined(found[wish.card],wish)
        # Liking a card says nothing more once there is a decision about it.
        return [w for w in found.values() if w.do!='like' or w.card not in found],unclear

    def _wish(self,db,talk,wish,aside):
        """Do one thing and return the words for the owner, or nothing if another message says it."""
        if wish.do in rules.DECISIONS:
            return self._wish_card(db,talk,wish,aside)
        if wish.do=='chat':
            return 'Team: '+wish.ask
        if wish.do=='like':
            return self._like(db,talk,wish)
        if wish.do=='idea' and talk['reply_to']:
            card=self._one(db,"SELECT cards.* FROM cards JOIN outbox ON outbox.card=cards.id WHERE outbox.message=? AND outbox.kind='stuck'",talk['reply_to'])
            if card and card['state']=='stuck':    # An answer to that message is about that card.
                return self._wish_card(db,talk,replace(wish,do='change',card=card['id']),aside)
        if wish.do=='idea' and (known:=rules.number(wish.said)):
            return f'Team: What should I do with {rules.label(known)}?'
        if wish.do=='idea':
            made=self._new_card(db,' '.join(wish.said.split())[:TITLE_LIMIT],note=wish.said+(f'\nMake this one about {wish.seconds} seconds long.' if wish.seconds else ''))
            return f"Scout: On it. Yours is {rules.label(made)}, and I'm looking for sources."+self._delay(db)
        if wish.do=='ideas' and wish.said:
            return f"Scout: On it. I'm looking for ideas about {wish.said}."+self._delay(db) if self._want(db,wish.said) else \
                f"Scout: I'm already looking. Ask me about {wish.said} when I'm done."
        if wish.do=='ideas':
            waiting=[str(row['id']) for row in db.execute("SELECT id FROM cards WHERE practice=0 AND state='idea_review' ORDER BY id")]
            if not self._want(db,asked=True):
                return "Scout: I'm already looking. The new ideas come in a few minutes."
            left=f" Ideas {', '.join(waiting[:-1])} and {waiting[-1]} are still waiting for you. Tell me which ones to drop." if len(waiting)>1 else ''
            return "Scout: On it. I'm looking for new ideas."+left+self._delay(db)
        if wish.do in ('stop_series','next_part'):
            return self._wish_series(db,wish)
        if wish.do=='length':
            return self._length(db,wish.seconds)
        if wish.do=='language':
            return self._language(db,wish)
        if wish.do=='speaker':
            return self._speaker(db,wish)
        if wish.do=='always':
            db.execute('DELETE FROM wishes WHERE text=?',(wish.said[:300],))
            db.execute('INSERT INTO wishes(text,at) VALUES(?,?)',(wish.said[:300],self.clock()))
            return "Writer: Got it. I'll do that in every new script. Scripts that are written already stay as they are. If one of them should change too, tell me which one."
        if wish.do=='pause':
            self._pause(db,True)
            return 'Team: Paused. You can still approve things.'
        if wish.do=='resume':
            self._pause(db,False)
            return 'Team: Working again.'+self._starting(db,wish.card)

    def _length(self,db,seconds):
        """Keep how long new videos should be. None goes back to the usual length."""
        kept=seconds and min(max(seconds,rules.SHORT),rules.LONG)
        db.execute('UPDATE control SET seconds=?',(kept,))
        words='30 to 45 seconds' if not kept else f'about {rules.minutes(kept)}'
        limit=f" {rules.minutes(kept)} is the {'longest' if kept<seconds else 'shortest'} we can make." if kept!=seconds else ''
        return f'Team: Got it.{limit} New scripts will be {words} from now on. Scripts that are written already stay as they are. If one of them should change, tell me which one.'

    def _language(self,db,wish):
        """Keep the language of new videos, or of only the next one. Nothing means English again."""
        if wish.language and (why:=rules.refused(*wish.language)):
            return f'Team: {why} Nothing was changed.'
        kept=json.dumps(dict(zip(('name','code'),wish.language or ('English','en'))),ensure_ascii=False)
        if wish.once and wish.language:
            db.execute('UPDATE control SET language_next=?',(kept,))
            words=f'The next new script will be in {wish.language[0]}.'
        else:
            db.execute('UPDATE control SET language=?,language_next=NULL',(kept,))
            words=f'New scripts will be in {wish.language[0]} from now on.' if wish.language else 'New scripts will be in English again.'
        return f'Team: Got it. {words} Scripts that are written already stay as they are. If one of them should change too, tell me which one.'

    @staticmethod
    def _languages(db):
        """The language of new videos in words."""
        usual,next_=db.execute('SELECT language,language_next FROM control').fetchone()
        name=lambda kept:json.loads(kept)['name']
        return (name(usual) if usual else 'English')+(f', but the next new script in {name(next_)}' if next_ else '')

    # The manager's page

    @contextmanager
    def speaking(self,who):
        """Whatever is decided in here was decided by who. None is the owner."""
        self.mine.who=who
        try:
            yield
        finally:
            self.mine.who=None

    def door(self):
        """The fingerprint of the key that opens the page, and whether the owner lets anybody in."""
        return self.row('SELECT door_key AS key,door_on AS "on" FROM control')

    def new_key(self):
        """Make the only key that opens the page. It is shown once and never saved."""
        key=secrets.token_urlsafe(24)
        with self.tx() as db:
            db.execute('UPDATE control SET door_key=?',(hashlib.sha256(key.encode()).hexdigest(),))
            self._event(db,'new key')
        return key

    def door_open(self,on):
        with self.tx() as db:
            db.execute('UPDATE control SET door_on=?',(on,))
            self._event(db,'door '+('on' if on else 'off'))
            self._say(db,'note',text=f'Team: {rules.MANAGER} can manage the team again. Write "{rules.MANAGER} off" to stop that at once.' if on else
                      f'Team: Done. {rules.MANAGER} cannot see or decide anything any more. Write "{rules.MANAGER} on" to allow it again.')

    def choices(self,number):
        """What can be decided about a card now, as (action, button code)."""
        with self.tx() as db:
            card=self._card(db,number)
            kind=next((k for k,state in rules.REVIEW.items() if state==card['state']),None)
            version=self._latest(db,number,kind)['id'] if kind else None
            wanted=(*rules.CHOICES[kind],'sure_approve','sure_reject') if kind else ('retry','close','sure_close') if card['state']=='stuck' else ('sure_close',)
            found={row['action']:row['code'] for row in db.execute('SELECT action,code FROM buttons WHERE card=? AND used IS NULL ORDER BY rowid',(number,))
                   if row['action'] in wanted and self._one(db,'SELECT 1 FROM buttons WHERE code=? AND version IS ?',row['code'],version)}
            return [(action,found[action]) for action in wanted if action in found]+([tuple(row) for row in self._swaps(db,number)] if card['state']=='backlog' else [])

    def tap(self,code,who,note=''):
        """A button on the page. Returns what happened, and the owner always hears of it."""
        button=self.row('SELECT * FROM buttons WHERE code=?',code)
        asks=button and button['action'] in ('change','words')
        if asks and not button['used'] and not 1<=len(note.strip())<=1000:
            return 'Write what should be different first, in 1 to 1,000 characters.'
        last=self.row('SELECT max(id) AS id FROM decisions')['id']
        with self.speaking(who):
            words=self._send_back(code,note.strip()) if asks else self.press(code)[0]
        if button and not button['used'] and self.row('SELECT used FROM buttons WHERE code=?',code)['used'] and self.row('SELECT max(id) AS id FROM decisions')['id']==last:
            with self.tx() as db:
                self._say(db,'note',button['card'],text=f"{who}, {rules.label(button['card'])}: {words}")
        return words

    @unlocked
    def _send_back(self,code,note):
        """A change with its words in one step. In Telegram the words come as a reply."""
        with self.tx() as db:
            self._expire(db)
            button=self._one(db,'SELECT * FROM buttons WHERE code=?',code)
            version,card,open_=self._review(db,button['version'])
            if button['used'] or not open_:
                return self._past(db,version,card)
            self._settle(db,card)
            return self._decide(db,version,card,button['action'],note)+self._soon(db,card)

    def posted(self,number,link,who=None):
        """The video is public, so the card is finished."""
        with self.tx() as db:
            card,name=self._card(db,number),rules.label(number)
            if not card or not self.made(card):
                return f'The video of {name} is '+('already posted.' if card and card['state']=='done' else 'not approved, so it cannot be marked as posted.')
            db.execute('INSERT INTO posts(version,link,who,at) VALUES(?,?,?,?)',(self._latest(db,number,'video')['id'],link,who,self.clock()))
            db.execute("UPDATE jobs SET state='cancelled' WHERE card=? AND state='queued'",(number,))
            self._set(db,card,'posted','post')
            self._say(db,'note',number,text=f"{who or 'You'} posted the video of {name}: {link}")
            return f'{name} is posted and finished.'

    # Recorded voices

    @staticmethod
    def _own(db,card=None):
        """True if a recording is wanted, for one card or for new videos."""
        usual=db.execute('SELECT speaker FROM control').fetchone()[0]
        return (card and card['speaker'] or usual)=='own'

    @staticmethod
    def _lines(script):
        """The sentences of a script in the order they are spoken."""
        return [line for beat in json.loads(script['data'])['beats'] for line in voice.sentences(beat['say'])]

    @staticmethod
    def _spoken(script):
        """Name and code of the language a script is in."""
        return json.loads(script['data']).get('language') or dict(name='English',code='en')

    def _recording(self,db,card,lines):
        """The newest recording of exactly these words, if the owner has not gone back to ElevenLabs."""
        if card['speaker']=='elevenlabs':
            return None
        row=db.execute('SELECT file FROM recordings WHERE card=? AND words=? ORDER BY id DESC LIMIT 1',(card['id'],' '.join(lines))).fetchone()
        return Path(row[0]) if row and Path(row[0]).exists() else None

    def script(self,card):
        """What Writer saved with the newest script, such as its title and caption."""
        version=self.latest(card,'script')
        return json.loads(version['data']) if version and version['data'] else {}

    def mute(self,card):
        """True if the video of a card only waits for its recording."""
        with self.tx() as db:
            job=self._work(db,card)
            return bool(job and job['state']=='queued' and self._mute(db,job))

    def declined(self,card):
        """Why the newest work on a card was not done, or None."""
        row=self.row("SELECT detail,(SELECT max(id) FROM jobs WHERE card=events.card) AS job FROM events WHERE card=? AND what='declined' ORDER BY id DESC LIMIT 1",card)
        found=json.loads(row['detail']) if row else {}
        return found['reason'] if found and found['job']==row['job'] else None

    def recording(self,card,lines):
        with self.tx() as db:
            return self._recording(db,self._card(db,card),lines)

    def _mute(self,db,job):
        """True for a video that cannot start, because its recording has not come yet."""
        if job['kind']!='video':
            return False
        card=self._card(db,job['card'])
        return not card['practice'] and self._own(db,card) and not self._recording(db,card,self._lines(self._latest(db,card['id'],'script')))

    def _ask_voice(self,db,number):
        """Give the owner the words to record, in a message that can be forwarded as it is."""
        card=self._card(db,number)
        script=self._latest(db,number,'script')
        if card['practice'] or not self._own(db,card) or self._recording(db,card,self._lines(script)):
            return
        if db.execute("SELECT 1 FROM sounds WHERE card=? AND state IN ('waiting','running')",(number,)).fetchone():
            return    # It is here already, and Maker listens to it now.
        language=self._spoken(script)['name']
        if db.execute('SELECT door_key IS NOT NULL AND door_on FROM control').fetchone()[0]:
            self._say(db,'note',number,text=f'Maker: I need a voice recording in {self._spoken(script)['name']} for {rules.label(number)}. {rules.MANAGER} sees the words on its page and can send the recording there.')
            return
        self._say(db,'note',number,text=f'Maker: I need a voice recording for {rules.label(number)}. The next message has the words. Forward it to Instinct, and then forward the sound file to me.')
        self._say(db,'note',number,text=f"Please record this in {language} and send it as a WAV or MP3 file. Voice only, no music. Speak exactly these words, warm and natural, with a short pause between sentences:\n\n{' '.join(self._lines(script))}")

    def _speaker(self,db,wish):
        """Keep who speaks new videos, or one of them."""
        kept='own' if wish.by=='recording' else 'elevenlabs'
        if not wish.card:
            db.execute('UPDATE control SET speaker=?',(kept,))
            for card in db.execute("SELECT * FROM cards WHERE state='making' AND speaker IS NULL").fetchall():
                if (job:=self._work(db,card['id'])) and job['state']=='queued':
                    self._ask_voice(db,card['id'])
            return ("Team: Got it. From now on Maker waits for a recording of each new video. I'll send you the words as soon as you approve a script." if kept=='own'
                    else 'Team: Got it. ElevenLabs speaks new videos again.')
        card,name=self._card(db,wish.card),rules.label(wish.card)
        if not card or card['state'] in (*rules.CLOSED,*rules.AFTER_APPROVAL):
            return f"Team: {name} is {'closed' if card else 'not there'}, so nothing was changed."
        db.execute('UPDATE cards SET speaker=? WHERE id=?',(kept,card['id']))
        card,job=self._card(db,card['id']),self._work(db,card['id'])
        waits=job and job['kind']=='video' and job['state']=='queued'
        if kept=='own':
            if waits:
                self._ask_voice(db,card['id'])
            return f'Team: Got it. {name} gets a recorded voice.'+(' Send me the sound file, and Maker makes a new video with it.' if not waits and self._latest(db,card['id'],'video') else '')
        if not waits and self._latest(db,card['id'],'video') and card['state']!=rules.WORKING['script']:
            return self._order(db,card,'','Use the voice from ElevenLabs. Everything else stays as it is.')
        return f'Team: Got it. ElevenLabs speaks {name}.'+(self._soon(db,card) or ' Maker starts now.' if waits else '')

    def scripts(self,card=None):
        """Every script a recording can belong to, or only that of one card."""
        with self.tx() as db:
            found=[]
            for row in db.execute('SELECT * FROM cards WHERE practice=0 ORDER BY id').fetchall():
                if row['state'] in (*rules.CLOSED,*rules.AFTER_APPROVAL,rules.WORKING['script']) or card not in (None,row['id']):
                    continue
                script=self._latest(db,row['id'],'script')
                if script and script['data']:
                    data=json.loads(script['data'])
                    found.append(dict(card=row['id'],lines=self._lines(script),code=self._spoken(script)['code'],language=self._spoken(script)['name'],numbers=data.get('numbers') or []))
            return found

    def sound_came(self,file,name,size,message,card=None,who=None):
        """Keep a sound file for the listener, or say at once why it is no use. True if it is kept."""
        why=('Maker: That file is larger than 20 MB, and Telegram does not give it to me. Please send it as MP3.' if size>SOUND_BYTES else
             "Maker: There is no script"+(f' for {rules.label(card)}' if card else '')+' that needs a voice right now, so I did not use that recording.' if not self.scripts(card) and not (card and self._early(card)) else '')
        with self.tx() as db:
            if db.execute('SELECT 1 FROM sounds WHERE message=?',(message,)).fetchone():
                return
            db.execute('INSERT INTO sounds(message,file,name,card,state,reason,at,who) VALUES(?,?,?,?,?,?,?,?)',(message,file,name,card,'failed' if why else 'waiting',why or None,self.clock(),who))
            if who:
                self._say(db,'note',card,text=f'{who} sent a voice recording'+(f' for {rules.label(card)}.' if card else '.'))
            self._say(db,'note',text=why or "Maker: Got the recording. I'm listening to it, which takes about a minute.")
            return not why

    def _early(self,number):
        """True if a finished script is still being checked, so that its recording has to wait."""
        with self.tx() as db:
            card=self._card(db,number)
            return bool(card and card['state'] not in rules.CLOSED and self._given(db,number) and not self._latest(db,number,'script'))

    def next_sound(self):
        for row in self.rows("SELECT * FROM sounds WHERE state='waiting' ORDER BY id"):
            if row['card'] and self._early(row['card']):
                continue
            with self.tx() as db:
                closed=row['card'] and self._card(db,row['card'])['state'] in rules.CLOSED
                db.execute('UPDATE sounds SET state=?,reason=? WHERE id=?',('failed' if closed else 'running','The video was dropped.' if closed else None,row['id']))
            if closed:
                Path(row['file']).unlink(missing_ok=True) if row['who'] else None
                continue
            return row

    def sound_waits(self,number):
        with self.tx() as db:
            db.execute("UPDATE sounds SET state='waiting' WHERE id=?",(number,))

    def sound_failed(self,number,reason):
        with self.tx() as db:
            self._sound_failed(db,number,reason)

    def _sound_failed(self,db,number,reason,card=None):
        db.execute("UPDATE sounds SET state='failed',reason=? WHERE id=?",(reason,number))
        self._say(db,'note',card,text=f'Maker: I cannot use that recording. {reason[0].upper()+reason[1:]}'.rstrip('.')+'. Please send a new one.')

    @unlocked
    def sound_heard(self,number,found,take):
        """Keep a recording that fits, and use it at once if its script is approved. take is where the listener left it."""
        with self.tx() as db:
            card=self._card(db,found['card']) if found['card'] else None
            if not card:
                return self._sound_failed(db,number,'It does not fit any script that is open. The words must be exactly those of the script')
            if found['problems']:
                return self._sound_failed(db,number,f"It is for {rules.label(card['id'])}, but the words are not right. "+' '.join(found['problems'][:4]),card['id'])
            script=self._latest(db,card['id'],'script')
            lines=self._lines(script)
            if json.loads(take.with_name(take.name+'.json').read_text('utf8'))['text']!=' '.join(lines):
                return self._sound_failed(db,number,f"The script of {rules.label(card['id'])} has changed meanwhile",card['id'])
            folder=self.media/f"C{card['id']}"/'voice'
            folder.mkdir(parents=True,exist_ok=True)
            for end in ('.wav','.json'):    # The note comes last: without it there is no recording.
                shutil.copyfile(take.with_name(take.name+end),folder/(take.name+end))
            db.execute('INSERT INTO recordings(card,words,file,at) VALUES(?,?,?,?)',(card['id'],' '.join(lines),str(folder/(take.name+'.json')),self.clock()))
            db.execute("UPDATE sounds SET state='done',card=? WHERE id=?",(card['id'],number))
            db.execute("UPDATE cards SET speaker='own' WHERE id=?",(card['id'],))
            card,job=self._card(db,card['id']),self._work(db,card['id'])
            name=rules.label(card['id'])
            head=f"Maker: The recording fits {name}. It is {round(found['seconds'])} seconds long, and every sentence is there."+(' '+found['note'] if found['note'] else '')
            if card['state']==rules.REVIEW['script']:
                more=f" Approve script v{script['number']}, and I build the video around it."
            elif job and job['kind']=='video' and job['state']=='queued':
                more=' I use it for the video.'+self._soon(db,card)
            elif card['state']=='stuck' and self._last(db,card['id'])['kind']!='video':
                more=' I use it as soon as the script is approved.'
            else:
                more='\n'+self._order(db,card,'','Use the new voice recording. Everything else stays as it is.')
            self._say(db,'note',card['id'],text=head+more)

    def _starting(self,db,number):
        """What starts after a pause. All of it, but a card the owner named comes first."""
        db.execute('UPDATE cards SET first=? WHERE id=?',(self.clock(),number))
        jobs=[f"{rules.label(job['card'])} ({rules.NAME[job['kind']]})" for job in db.execute(f"""SELECT card,kind FROM jobs JOIN cards ON cards.id=jobs.card
            WHERE jobs.state='queued' AND (kind!='post' OR practice) ORDER BY {NEXT}""")]
        if db.execute("SELECT 1 FROM batches WHERE state='queued'").fetchone():
            jobs.append('new ideas (Scout)')
        words=(' Next is ' if len(jobs)==1 else ' In line: ')+', '.join(jobs)+'.' if jobs else ''
        card=self._card(db,number) if number else None
        if number and not card:
            return words+f' There is no {rules.label(number)}.'
        if card and (card['state'] not in rules.WORKING.values() or self.made(card)):
            words+=f" {rules.label(number)}: {self._now(db,card)}.".replace("the owner's",'your')
        return words

    def _like(self,db,talk,wish):
        """Praise is not an approval, but the owner should hear what is missing."""
        card=self._card(db,wish.card)
        name=rules.label(wish.card)
        if not card:
            return f'Team: There is no {name}.'
        kind=next((k for k,state in rules.REVIEW.items() if state==card['state']),None)
        if not kind:
            words=self._now(db,card)
            return f'Team: Glad you like {name}! {words[0].upper()+words[1:]}.'
        version=self._latest(db,card['id'],kind)
        if kind=='video':
            self._remember(db,version,talk['text'])
        return f"Team: Glad you like {name}! Shall I approve {rules.label(card['id'],kind,version['number'])}?"+(' Writer starts as soon as there is a free slot.' if kind=='idea' else '')

    def _wish_card(self,db,talk,wish,aside):
        """Do what the owner wants with one card. Whatever state it is in, work starts or the answer says what to write."""
        card=self._card(db,wish.card)
        if not card:
            return f'Team: There is no {rules.label(wish.card)}.'
        name,since=rules.label(card['id']),wish.message or talk['message']
        answered=self._one(db,'SELECT card,version FROM outbox WHERE message=? AND card IS NOT NULL',talk['reply_to'])
        if answered and answered['card']!=card['id'] and not any(self._names(heard['text'],card['id']) for heard in self._heard(db,talk)):
            return f"Team: You replied to {rules.label(answered['card'])}, so I did nothing with {name}. Please name it, like {name}."
        go=wish.go or (wish.do if wish.do in ('approve','start') else '')
        note='' if wish.do=='reject' else wish.also if wish.do==go else wish.said
        if len(note)>1000:
            return 'Team: That is too long for one change. Please keep it under 1,000 characters.'
        if card['state'] in ('done',*rules.AFTER_APPROVAL):
            return f'Team: {name} is already finished.'
        written=(self._one(db,'SELECT at FROM talk WHERE message=?',since) or talk)['at']
        back=''
        if card['state'] in rules.CLOSED:
            if wish.do=='reject':
                return f'Team: {name} is already dropped.'
            if card['state']=='rejected' and card['updated']>written:
                return f'Team: You dropped {name} after you wrote that, so it stays closed. Write it again if you want it back.'
            card,back=self._reopen(db,card)
            if not card:
                return back
        if wish.do=='reject':
            self._ask_drop(db,card)
            aside.append(f'The team asked for a tap on a button to reject {name}.')
            return None
        kind=next((k for k,state in rules.REVIEW.items() if state==card['state']),None)
        yes=(go and kind in ('idea','script') or go=='approve' and kind) and (kind=='idea' or not note)    # These words are an approval.
        if kind:
            version=self._latest(db,card['id'],kind)
            shown=rules.label(card['id'],kind,version['number'])
            meant=self._one(db,'SELECT created FROM jobs WHERE id=?',version['job'])['created']<=written    # A wish from while it was made is for this version.
            if (yes or note and not meant) and not self._seen(db,since,answered,version,talk):
                self._show(db,card['id'])
                return f'{back}Team: {shown} is newer, and you had not seen it yet. Please check it first.'
            if yes and wish.named and version['number'] not in wish.named:
                return f"{back}Team: The newest is {shown}, and only that one can be approved. Tell me what to change, or approve v{version['number']}."
        if go and not note and self._dropping(db,talk,since,card):
            if kind:
                self._show(db,card['id'])
            return f'Team: I asked whether to drop {name}. Tap the button if you want that, or write "go on with {name}".'
        self._settle(db,card)
        if yes and (kind,'approve') in rules.NEEDS_CONFIRMING:
            self._confirm(db,version,card,'approve')
            aside.append(f'The team asked for a tap on a button to approve {name}.')
            return None
        return back+self._order(db,card,go,note,wish.do=='words',wish.said)

    @staticmethod
    def _names(text,card):
        return bool(re.search(rf'(?i)\b(?:c|card|idea)\s*#?\s*{card}\b',text))

    def _dropping(self,db,talk,since,card):
        """True if these words may answer "Drop this idea?", so that a plain yes can never mean the opposite."""    # Words on the page have no message numbers.
        if not db.execute("SELECT 1 FROM buttons WHERE card=? AND action IN ('sure_reject','sure_close') AND used IS NULL",(card['id'],)).fetchone():
            return False
        if talk['who']:
            return not self._names(talk['text'],card['id'])
        for heard in self._heard(db,talk):
            if heard['message']==since and self._names(heard['text'],card['id']):
                return False    # "Go on with Idea 1" says enough. A name that only comes in a later message does not.
            if heard['message']>=since:
                last=self._one(db,'SELECT kind,card FROM outbox WHERE message=?',heard['reply_to']) if heard['reply_to'] else \
                    self._one(db,'SELECT kind,card FROM outbox WHERE message<? ORDER BY message DESC LIMIT 1',heard['message'])
                if last and (last['kind'],last['card'])==('confirm',card['id']):
                    return True
        return False

    def _settle(self,db,card):
        """A newer order ends the question whether to drop a card."""
        db.execute("UPDATE buttons SET used=? WHERE card=? AND action IN ('sure_reject','sure_close') AND used IS NULL",(self.clock(),card['id']))

    # What an order does, in every state a card can be in

    def _order(self,db,card,go,note,words=False,said=''):
        """Carry out the owner's order for an open card. go is 'approve', 'start' or nothing, and note is what should be different, with words=True in the spoken words."""
        if go=='start':
            db.execute('UPDATE cards SET first=? WHERE id=?',(self.clock(),card['id']))    # Its work goes before that on other cards until the video is approved.
        kind,job=next((k for k,state in rules.REVIEW.items() if state==card['state']),None),self._work(db,card['id'])
        if card['state']==rules.WORKING['post'] and not (job and job['state']=='running'):
            kind='video'    # Approved, but nobody has started to post it.
        if card['state']=='stuck':
            told=self._again(db,card,note,words,said)
        elif card['state']=='backlog':
            told=self._unplanned(db,card,go,note)
        elif kind:
            told=self._judge(db,card,kind,go,note,words)
        else:
            told=self._join(db,card,job,go,note,words)
        script=go=='start' and self._card(db,card['id'])['state']==rules.WORKING['script'] and 'Maker makes' not in told
        return told+self._soon(db,card)+(' Maker makes the video as soon as you approve the script.' if script else '')

    def _judge(self,db,card,kind,go,note,words):
        """An order about a finished version."""
        name,version,approved=rules.label(card['id']),self._latest(db,card['id'],kind),card['state']==rules.WORKING['post']
        shown=rules.label(card['id'],kind,version['number'])
        if go and kind=='idea':
            return f"Team: {shown}: {self._decide(db,version,card,'approve',note,go=='start')}"+(' Writer gets your wish too.' if note else '')
        if note and words and kind=='video':
            return self._to_writer(db,card,version['id'],note)
        if note:
            self._decide(db,version,card,'change',note)
            return (f"{rules.WORKER[kind]}: On it. I'll send you {rules.label(card['id'],kind,version['number']+1)} to check."
                    +(' It replaces the one you approved, so please approve it again.' if approved else ''))
        if approved and go=='approve':
            return f'Team: You already approved the video of {name}.'+self._day(card)+' You can still ask for changes until it is posted.'
        if approved:
            self._say(db,'look',card['id'],version['id'])
            return (f'Team: The video of {name} is finished and you approved it, so nobody is working on it. Here it is again. '
                    f'If you want a new version, write what should be different, such as "{name} in Hindi" or "{name} with brighter pictures".')
        if go=='start' and kind!='script':
            self._show(db,card['id'])
            return f'Team: The {rules.NAME[kind]} of {name} is finished and waits for your OK. Here it is again.'
        return f"Team: {shown}: {self._decide(db,version,card,'approve')}"

    def _to_writer(self,db,card,video,note):
        """Other words for a video nobody works on. Writer makes a new script first. video is the version the owner means, if there was one."""
        script=self._latest(db,card['id'],'script')
        note='\n'.join([*self._kept(db,card['id']),note])    # A saved wish for the old video counts for the new one.
        self._decide(db,self._one(db,'SELECT * FROM versions WHERE id=?',video) or script,card,'words' if video else 'change',note)
        return f"Writer: On it. I'll send you {rules.label(card['id'],'script',script['number']+1)} to approve, and then Maker makes {'a new' if video else 'the'} video."

    def _unplanned(self,db,card,go,note):
        """An order for an approved idea that waits for a free day."""
        name=rules.label(card['id'])
        if note:
            self._record(db,self._latest(db,card['id'],'idea'),'change',note)    # Writer gets everything the owner said about it.
        if go=='start':
            return 'Team: '+self._start_now(db,card)+(' Writer gets your wish too.' if note else '')
        if note:
            return f'Writer: Got it. I will use that for the script of {name}, which is waiting for a slot'+self._why_wait(db,card)
        self._show(db,card['id'])
        return f'Team: {name} is waiting for a slot'+self._why_wait(db,card)

    def _join(self,db,card,job,go,note,words):
        """An order for a card somebody works on or will in a moment. Work that has not begun takes a wish in, and otherwise it comes right after."""
        kind,name=job['kind'],rules.label(card['id'])
        who=rules.WORKER[kind]
        if note and self._unstarted(db,job):
            if kind=='video' and (words or self._other_words(db,card['id'])):
                return self._to_writer(db,card,job['previous'],note)
            note='\n'.join([*self._kept(db,card['id']),note])
            if kind=='script' and not job['previous']:
                self._record(db,self._latest(db,card['id'],'idea'),'change',note)
                return f"{who}: Got it. I'll use that for {self._what(card,kind)}."
            if job['previous'] or kind=='video' or not card['plan']:
                db.execute('UPDATE jobs SET note=? WHERE id=?',('\n'.join(filter(None,(job['note'],note))),job['id']))
                if job['previous']:
                    self._record(db,self._one(db,'SELECT * FROM versions WHERE id=?',job['previous']),'change',note)
                return f"{who}: Got it. I'll use that for {self._what(card,kind)}."
        if note:
            self._later(db,card,'words' if words and kind=='video' else 'change',note)
            return f'Team: Saved. Your wish starts as soon as {who} is done with {name}.'
        if go=='start' and job['state']=='queued' and self._soon(db,card):
            return f'Team: {name} is next in line.'
        if go=='start':
            return f'Team: {name}: {self._now(db,card)}.'
        return f'Team: There is nothing to approve in {name} yet.' if self._soon(db,card) else f'Team: {who} is still working on {name}. Tell me again when the new version arrives.'

    def _unstarted(self,db,job):
        """True while nothing of this work is done or paid for."""
        return job['state']=='queued' and not job['attempts'] and not job['again'] and not self._paid(db,job['card'])

    @staticmethod
    def _paid(db,card):
        """True if work on a card was paid for since the owner's last decision about it."""
        return bool(db.execute("""SELECT 1 FROM turns WHERE card=?1 AND what NOT IN ('chat','answer') AND at>
            (SELECT coalesce(max(decisions.at),0) FROM decisions JOIN versions ON versions.id=decisions.version WHERE versions.card=?1)""",(card,)).fetchone())

    @staticmethod
    def _other_words(db,card):
        """True if a saved wish is about the spoken words, which only Writer can change."""
        return bool(db.execute("SELECT 1 FROM later WHERE card=? AND state='waiting' AND action='words'",(card,)).fetchone())

    @staticmethod
    def _what(card,kind):
        return rules.label(card['id']) if kind=='idea' else f"the {rules.NAME[kind]} of {rules.label(card['id'])}"

    def _last(self,db,card):
        return self._one(db,'SELECT * FROM jobs WHERE card=? ORDER BY id DESC LIMIT 1',card)

    def _again(self,db,card,note,words,said):
        """Go on with a card that is stuck, the way the owner wants it."""
        job=self._last(db,card['id'])
        if job['state']=='asked':
            return self._go_on(db,card,job,said[:1000])    # Even a plain "yes" is an answer.
        kind,first,how=job['kind'],not job['previous'],''
        if note and kind=='video' and (words or self._other_words(db,card['id'])):
            return self._to_writer(db,card,job['again'] or job['previous'],note)
        shared=card['plan'] and db.execute('SELECT 1 FROM cards WHERE plan=? AND id!=?',(card['plan'],card['id'])).fetchone()
        if note and (job['again'] or first and (kind=='video' and self._paid(db,card['id']) or kind=='idea' and shared)):
            self._later(db,card,'change',note)    # What is paid for stays, so the same work is finished first.
            how=', and your wish comes right after it'
        elif note:
            note='\n'.join([*self._kept(db,card['id']),note])
            how=', with your wish'
            if kind=='idea' and first:
                db.execute('UPDATE cards SET plan=NULL,part=NULL WHERE id=?',(card['id'],))    # Scout plans it anew.
                old=rules.LINK.sub('',job['note']) if (card['reason'] or '').startswith(rules.UNREAD) else job['note']
                job['note']='\n'.join(filter(None,(note,old.strip())))
            elif kind=='script' and first:
                self._record(db,self._latest(db,card['id'],'idea'),'change',note)
            else:
                if not first:
                    self._record(db,self._one(db,'SELECT * FROM versions WHERE id=?',job['previous']),'change',note)
                job['note']='\n'.join(filter(None,(job['note'],note)))
        self._retry(db,card,job)
        return f"{rules.WORKER[kind]}: On it. I'm trying {self._what(card,kind)} again{how}."

    def _retry(self,db,card,job):
        """Do the work again that did not work out."""
        db.execute('UPDATE buttons SET used=? WHERE card=? AND version IS NULL AND used IS NULL',(self.clock(),card['id']))
        self._set(db,card,'retry',job['kind'])
        self._queue(db,card['id'],job['kind'],job['note'],job['previous'],job['again'])

    def _ask_drop(self,db,card):
        """Dropping throws work away, so it needs a tap."""
        kind=next((k for k,state in rules.REVIEW.items() if state==card['state']),None)
        if kind:
            self._confirm(db,self._latest(db,card['id'],kind),card,'reject')
        else:
            self._button(db,card['id'],'sure_close')
            self._say(db,'confirm',card['id'],text='close')

    def _drop(self,db,card):
        """Close a card the owner does not want, whatever somebody is doing with it. The reason stays, in case it comes back."""
        version=self._one(db,'SELECT * FROM versions WHERE card=? ORDER BY id DESC LIMIT 1',card['id'])
        if version:
            self._record(db,version,'reject')
        db.execute("UPDATE jobs SET state='cancelled' WHERE card=? AND state IN ('queued','running')",(card['id'],))
        db.execute('UPDATE buttons SET used=? WHERE card=? AND used IS NULL',(self.clock(),card['id']))
        self._kept(db,card['id'])
        self._set(db,card,'drop',self._last(db,card['id'])['kind'],card['reason'])
        return f"{rules.label(card['id'])} closed."+self._gap(db,card)

    def _gap(self,db,card):
        return ' The series waits. Write "next part" to have this part made again, or "stop the series".' if self._part_of(db,card['id']) else ''

    def _reopen(self,db,card):
        """Bring a dropped or expired card back to where the owner left it. Returns the card and our words, or no card and why not."""
        name,plan=rules.label(card['id']),self._plan_of(db,card['id'])
        if plan and (other:=self._holder(db,plan,plan['part'])):
            other=rules.label(other['id'])
            return None,f'Team: {other} took the place of {name} in the series, so tell me what to do with {other}.'
        job=self._one(db,"SELECT * FROM jobs WHERE card=? AND kind!='post' ORDER BY id DESC LIMIT 1",card['id'])
        taken=self._taken(db)
        self._set(db,card,'reopen' if job['state']=='done' else 'pick up',job['kind'],card['reason'])
        if card['slot'] and (card['slot'] in taken or card['slot']<self._today().isoformat()):
            db.execute('UPDATE cards SET slot=? WHERE id=?',(schedule.soonest(self._today(),taken),card['id']))
        db.execute('UPDATE cards SET deadline=NULL WHERE id=?',(card['id'],))
        if job['state']=='done':
            for action in rules.CHOICES[job['kind']]:
                self._button(db,card['id'],action,self._latest(db,card['id'],job['kind'])['id'])
        why=f'You had dropped {name}' if card['state']=='rejected' else f'{name} had run out of time'
        return self._card(db,card['id']),f'Team: {why}, so I brought it back.\n'

    @staticmethod
    def _seen(db,message,answered,version,talk):
        """True if the owner had this version when writing. Telegram numbers the messages of a chat in order, so no clock is needed."""
        if talk['who']:
            return version['id']<=(talk['seen'] or 0)
        if answered and answered['card']==version['card'] and answered['version'] not in (None,version['id']):
            return False
        return bool(db.execute("SELECT 1 FROM outbox WHERE kind='review' AND version=? AND message<?",(version['id'],message)).fetchone())

    def case(self,about):
        """Everything saved about these cards, for answering a question. Without cards, a short list of all of them."""
        with self.tx() as db:
            team=dict(paused=bool(db.execute('SELECT paused FROM control').fetchone()[0]),
                      video_seconds=db.execute('SELECT seconds FROM control').fetchone()[0] or '30 to 45',
                      video_language=self._languages(db),voice='recordings the owner sends' if self._own(db) else 'ElevenLabs',wishes_for_every_script=self._always(db),doing=self._doing(db),plan=self._days(db),
                      scout_is_searching=bool(db.execute("SELECT 1 FROM batches WHERE state IN ('queued','running')").fetchone()),
                      work_requests_this_week=self._spent(db),chatgpt_allowance_used_up_until=self._full(db))
            if not about:
                cards=[]
                for card in db.execute('SELECT * FROM cards ORDER BY id DESC LIMIT 40').fetchall():
                    idea=self._latest(db,card['id'],'idea') if card['state'] not in rules.CLOSED else None
                    told=json.loads(idea['data']) if idea and idea['data'] else {}
                    cards.append(dict(card=card['id'],title=card['title'],series=card['series'],now=self._now(db,card),slot=card['slot'],
                                      **{k:told[k] for k in ('hook','what') if k in told}))
                return dict(cards=cards,team=team)
            cards=[]
            for number in about:
                card=self._card(db,number)
                newest=[v for kind in rules.KINDS if (v:=self._latest(db,number,kind))]
                pages=next((found for v in reversed(newest) if (found:=self._sources(db,v['id']))),[])
                cards.append(dict(card=number,title=card['title'],series=card['series'],state=card['state'],now=self._now(db,card),reason=card['reason'],slot=card['slot'],
                    **self._saved(db,number),part=self._part_of(db,number),series_parts=(self._plan_of(db,number) or {}).get('parts',[]),
                    versions=[dict(kind=v['kind'],number=v['number'],body=v['body']) for v in newest],
                    decisions=[dict(row) for row in db.execute('''SELECT kind,number,action,note,coalesce(who,'the owner') AS who FROM decisions
                        JOIN versions ON versions.id=decisions.version WHERE card=? ORDER BY decisions.id''',(number,))],
                    sources=[dict(vars(s),text=s.text[:6000]) for s in pages]))
            return dict(cards=cards,team=team)

    def _doing(self,db):
        """What each worker is busy with, for a question such as "what are you doing?"."""
        found=dict.fromkeys(('Scout','Writer','Maker'),'nothing, free for work')
        if db.execute("SELECT 1 FROM batches WHERE state='running'").fetchone():
            found['Scout']='looking for new ideas'
        for job in db.execute("SELECT card,kind FROM jobs WHERE state='running' ORDER BY id"):
            if who:=dict(idea='Scout',script='Writer',video='Maker').get(job['kind']):
                found[who]=f"the {rules.NAME[job['kind']]} of {rules.label(job['card'])}"
        return found

    def conversation(self,number):
        """What was said before this message, oldest first. Answers can repeat words from the web, so this is only for answering."""
        found=self.rows("SELECT text,reply,answer,at FROM talk WHERE id<? AND at>=? AND who IS (SELECT who FROM talk WHERE id=?) AND state IN ('asked','done','failed') ORDER BY id DESC LIMIT ?",
                        number,self.clock()-DAY,number,RECENT)
        with self.tx() as db:
            return self._in_order(db,[(r['at'],dict(owner=r['text'],team='\n'.join(filter(None,[r['reply'],r['answer']])))) for r in found[::-1]])

    def answered(self,number,who,text):
        with self.tx() as db:
            words=f'{who}: {text}'
            if db.execute("UPDATE talk SET state='done',answer=? WHERE id=? AND state='answering'",(words,number)).rowcount:
                about=json.loads(self._one(db,'SELECT about FROM talk WHERE id=?',number)['about'])
                self._say(db,'note',about[0] if len(about)==1 else None,text=words)

    # Decisions

    def _review(self,db,number):
        """The version, its card, and whether the owner may still decide on it."""
        version=self._one(db,'SELECT * FROM versions WHERE id=?',number)
        card=self._card(db,version['card'])
        newest=self._latest(db,card['id'],version['kind'])
        return version,card,card['state']==rules.REVIEW[version['kind']] and newest['id']==version['id']

    def _past(self,db,version,card):
        """Explain why a button no longer works."""
        done=version and self._one(db,'SELECT action FROM decisions WHERE version=? ORDER BY id DESC LIMIT 1',version['id'])
        if done:
            word=dict(approve='approved',change='sent back for changes',words='sent back to Writer',reject='rejected')[done['action']]
            return f"{rules.label(card['id'],version['kind'],version['number'])} was already {word}."
        if card['state']=='expired':
            return f"{rules.label(card['id'])} has expired. Write \"start {rules.label(card['id'])}\" to bring it back."
        return f"That button is out of date. Send /card {card['id']} for the current one."

    def _record(self,db,version,action,note=''):
        who=getattr(self.mine,'who',None)
        db.execute('INSERT INTO decisions(version,action,note,fingerprint,at,who) VALUES(?,?,?,?,?,?)',(version['id'],action,note,version['fingerprint'],self.clock(),who))
        if who:
            self._say(db,'note',version['card'],text=f"{who} {rules.DONE[action]} {rules.label(version['card'],version['kind'],version['number'])}"+(f': {note}' if note else '.'))
        if (version['kind'],action)==('video','change'):
            self._remember(db,version,note)

    @staticmethod
    def _day(card):
        return f" Its day is {schedule.spoken(card['slot'])}." if card['slot'] else ''

    def _decide(self,db,version,card,action,note='',now=False):
        """Record one permanent decision and start whatever comes next. now means the owner does not want to wait for a free slot."""
        kind=version['kind']
        if action=='approve':
            for item in (version,self._source(db,card['id'],kind)):
                if item and not self._intact(item):
                    return self._remake(db,card,item)
        self._record(db,version,action,note)
        db.execute("UPDATE buttons SET used=? WHERE (version=? OR card=? AND action IN ('retry','close')) AND used IS NULL",(self.clock(),version['id'],card['id']))
        state=self._set(db,card,action,kind)
        if action in ('change','words'):
            db.execute("UPDATE jobs SET state='cancelled' WHERE card=? AND state='queued'",(card['id'],))    # What came after the old version.
        if action=='change':
            self._queue(db,card['id'],kind,note,version['id'])
            if kind=='idea':
                db.execute('UPDATE cards SET deadline=NULL WHERE id=?',(card['id'],))    # The race starts again with the new version.
            return f'Sent back. {rules.WORKER[kind]} is making a new version.'
        if action=='words':
            self._queue(db,card['id'],'script',note,self._latest(db,card['id'],'script')['id'])
            return 'Sent to Writer. You approve the new words, then a new video is made.'
        if action=='reject':
            return f"{rules.label(card['id'])} rejected."+self._gap(db,card)
        if state=='backlog':
            db.execute('UPDATE cards SET deadline=NULL WHERE id=?',(card['id'],))    # The race to go live starts in stage 4.
            self._plan(db)
            slot=self._card(db,card['id'])['slot']
            if slot:
                return f'Approved for {schedule.spoken(slot)}. Writer is next.'
            if now:
                return self._start_now(db,self._card(db,card['id']))
            if card['lane']=='fast' and self._ask_swap(db,card['id']):
                return 'Approved, but this week is full. Choose which card to move.'
            return 'Approved. Waiting for a slot'+self._why_wait(db,card)
        if kind=='idea' and card['lane']=='fast':
            db.execute('UPDATE cards SET deadline=? WHERE id=?',(self.clock()+LIVE_HOURS*3600,card['id']))
        following=next((k for k,v in rules.WORKING.items() if v==state),None)
        if following:
            self._queue(db,card['id'],following)
            if following=='video':
                self._ask_voice(db,card['id'])
            if kind!='video':
                return f'Approved. {rules.WORKER[following]} is next.'
            db.execute('UPDATE cards SET first=NULL WHERE id=?',(card['id'],))
            more=self._next_part(db,card)
            return ('Approved. Publisher is next.' if card['practice'] else f'Approved. This video is finished.{self._day(card)} The team cannot post yet, so please post it yourself. You can still ask for changes.')+(' '+more if more else '')
        if state=='done':
            self._say(db,'note',card['id'],text=f"{rules.label(card['id'])} · Practice complete, nothing was posted.")
        return dict(done='Approved. Practice complete.',scheduled='Approved.')[state]

    # Weekly slots

    def _today(self):
        return datetime.fromtimestamp(self.clock()).date()

    def _taken(self,db):
        return {row[0] for row in db.execute("SELECT slot FROM cards WHERE slot IS NOT NULL AND state NOT IN ('rejected','expired')")}

    def _start(self,db,card,slot):
        self._set(db,card,'start','script')
        db.execute('UPDATE cards SET slot=? WHERE id=?',(slot,card['id']))
        db.execute("UPDATE buttons SET used=? WHERE card=? AND action LIKE 'swap:%' AND used IS NULL",(self.clock(),card['id']))
        self._queue(db,card['id'],'script')

    def _start_now(self,db,card):
        """Start a waiting idea because the owner said so. A full week only means a later day, so no other idea has to move."""
        full=not schedule.free(self._today(),self._taken(db))
        slot=schedule.soonest(self._today(),self._taken(db))
        self._start(db,card,slot)
        day=f'This week is full, so its day is {schedule.spoken(slot)}. No other idea had to move.' if full else f'Its day is {schedule.spoken(slot)}.'
        return f"On it. Writer {'does' if (waits:=self._soon(db,card)) else 'starts'} the script of {rules.label(card['id'])} {'next' if waits else 'now'}. {day}"

    @staticmethod
    def _waiting(db):
        """Approved ideas without a slot, oldest approval first."""
        return [dict(row) for row in db.execute('''SELECT cards.* FROM cards JOIN versions ON versions.card=cards.id JOIN decisions ON decisions.version=versions.id
            WHERE cards.state='backlog' AND decisions.action='approve' GROUP BY cards.id ORDER BY min(decisions.id)''')]

    def _why_wait(self,db,card):
        """Why a waiting idea has not started, when it will, and how to start it now."""
        taken=self._taken(db)
        full=not schedule.free(self._today(),taken)
        for other in self._waiting(db):
            slot=schedule.soonest(self._today(),taken)
            taken.add(slot)
            if other['id']==card['id']:
                break
        else:
            slot=schedule.soonest(self._today(),taken)
        opens=schedule.sunday(date.fromisoformat(slot))
        when=f'Writer starts on {schedule.spoken(opens.isoformat())}' if opens>self._today() else 'Writer starts in a moment'
        return f"{': this week is full, so ' if full else '. '}{when}. Write \"start {rules.label(card['id'])} now\" to begin at once."

    def _days(self,db):
        """Which card has which day, to explain a full week."""
        return dict(days_left_this_week=[dict(day=schedule.spoken(card['slot']),card=card['id'],title=card['title'],now=self._now(db,card)) for card in self._movable(db)],
                    next_free_day=schedule.spoken(schedule.soonest(self._today(),self._taken(db))))

    def _plan(self,db):
        """Give this week's free slots to waiting ideas, oldest approval first."""
        for slot,card in zip(schedule.free(self._today(),self._taken(db)),self._waiting(db)):
            self._start(db,card,slot)

    def plan(self):
        with self.tx() as db:
            self._plan(db)

    def _movable(self,db):
        """Cards planned for a slot that is still ahead this week."""
        return [card for slot in schedule.slots(self._today()) if (card:=self._one(db,
            "SELECT * FROM cards WHERE slot=? AND state NOT IN ('rejected','expired','done')",slot))]

    def _ask_swap(self,db,number):
        """Ask which card to move, always with the cards that can move right now."""
        planned=self._movable(db)
        db.execute("UPDATE buttons SET used=? WHERE card=? AND action LIKE 'swap:%' AND used IS NULL",(self.clock(),number))
        for card in planned:
            self._button(db,number,f"swap:{card['id']}")
        if planned:
            self._say(db,'swap',number)
        return bool(planned)

    def _swap(self,db,button):
        """Put an urgent idea in a planned card's slot. The planned card keeps its work and moves to a later week."""
        card=self._card(db,button['card'])
        if button['used'] or card['state']!='backlog':
            return self._past(db,None,card)
        other=int(button['action'].split(':')[1])
        planned=next((c for c in self._movable(db) if c['id']==other),None)
        if not planned:
            asked=self._ask_swap(db,card['id'])
            return f"{rules.label(other)} can no longer move. "+('Choose again below.' if asked else f"{rules.label(card['id'])} waits for a free slot.")
        moved=schedule.later(self._today(),self._taken(db))
        db.execute('UPDATE cards SET slot=? WHERE id=?',(moved,other))
        self._start(db,card,planned['slot'])
        words=f"{rules.label(card['id'])} takes {schedule.spoken(planned['slot'])}. {rules.label(other)} moves to {schedule.spoken(moved)}."
        self._event(db,'swapped',card['id'],words)
        self._say(db,'note',card['id'],text=words)
        return words


    @unlocked
    def press(self,code):
        """Handle one button tap. Returns the words to show and whether to remove the buttons."""
        with self.tx() as db:
            self._expire(db)
            button=self._one(db,'SELECT * FROM buttons WHERE code=?',code)
            if not button:
                return 'I do not recognise that button. Send /today.',False
            action=button['action']
            if action.startswith('swap:'):
                return self._swap(db,button),True
            if action in ('retry','close','sure_close'):
                card=self._card(db,button['card'])
                if button['used'] or card['state'] in (*rules.CLOSED,*rules.AFTER_APPROVAL) or action!='sure_close' and card['state']!='stuck':
                    return self._past(db,None,card),True
                if action=='sure_close':
                    return self._drop(db,card),True
                if action=='close':
                    self._ask_drop(db,card)
                    return 'Please confirm below.',False
                self._retry(db,card,self._last(db,card['id']))
                return 'Trying again.'+self._soon(db,card),True
            version,card,open_=self._review(db,button['version'])
            if button['used'] or not open_:
                return self._past(db,version,card),True
            if action in ('change','words'):
                self._say(db,'ask',card['id'],version['id'],action)
                return 'Tell me what to change.',False
            if (version['kind'],action) in rules.NEEDS_CONFIRMING:
                self._confirm(db,version,card,action)
                return 'Please confirm below.',False
            words=self._decide(db,version,card,action.removeprefix('sure_'))
            self._settle(db,card)
            if self.made(self._card(db,card['id'])):    # The words on a button are gone after three seconds, and this is worth keeping.
                self._say(db,'note',card['id'],text=f"Team: {rules.label(card['id'],version['kind'],version['number'])}: {words}")
                words='Approved.'
            return words+self._soon(db,card),True

    def _confirm(self,db,version,card,action):
        self._button(db,card['id'],'sure_'+action,version['id'])
        self._say(db,'confirm',card['id'],version['id'],action)

    def reply(self,message,note):
        """The owner answered a Change prompt. None means the message was not a prompt."""
        with self.tx() as db:
            self._expire(db)
            prompt=self._one(db,"SELECT * FROM outbox WHERE message=? AND kind='ask'",message)
            if not prompt:
                return None
            note=note.strip()
            if not note or len(note)>1000:
                return 'Please reply to that message with 1 to 1,000 characters of text.'
            version,card,open_=self._review(db,prompt['version'])
            if card['state'] in ('done',*rules.AFTER_APPROVAL):
                return self._past(db,version,card)
            self._settle(db,card)
            if open_:
                return self._decide(db,version,card,prompt['text'] or 'change',note)+self._soon(db,card)
            back=''
            if card['state'] in rules.CLOSED:
                card,back=self._reopen(db,card)
            words=prompt['text']=='words' or version['kind'] in ('idea','script')    # The card moved on meanwhile, so the wish is for what is there now.
            return back+self._order(db,card,'',note,words,note) if card else back

    def expire(self):
        with self.tx() as db:
            self._expire(db)

    def _expire(self,db):
        """Close fast cards that ran out of time. Runs before every decision, so a late one cannot count."""
        for card in [dict(row) for row in db.execute('SELECT * FROM cards WHERE deadline<=?',(self.clock(),))]:
            try:
                self._set(db,card,'expire','idea',card['reason'])
            except rules.Forbidden:
                continue
            db.execute("UPDATE jobs SET state='cancelled' WHERE card=? AND state IN ('queued','running')",(card['id'],))
            db.execute('UPDATE buttons SET used=? WHERE card=? AND used IS NULL',(self.clock(),card['id']))
            self._say(db,'note',card['id'],text=f"{rules.label(card['id'])} · {card['title']} ran out of time and expired. Nothing was posted.")

    # Control and messages

    def pause(self,on):
        with self.tx() as db:
            self._pause(db,on)

    def _pause(self,db,on):
        db.execute('UPDATE control SET paused=?',(int(on),))
        if not on:
            db.execute('UPDATE control SET full=NULL')    # The owner may have got more allowance, so look again.
        self._event(db,'paused' if on else 'resumed')

    def delay(self):
        """Why new work will not start yet, or nothing."""
        with self.tx() as db:
            return self._delay(db)

    def _delay(self,db):
        if db.execute('SELECT paused FROM control').fetchone()[0]:
            return ' Work is paused, so it starts after /resume.'
        if when:=self._full(db):
            return f' The ChatGPT allowance is used up, so it starts by itself {when}.'
        return ''

    def paused(self):
        return bool(self.row('SELECT paused FROM control')['paused'])

    def seen(self):
        """Remember that Telegram answered. It forgets taps after a day, so after a longer gap ask again."""
        with self.tx() as db:
            before=db.execute('SELECT seen FROM control').fetchone()[0]
            db.execute('UPDATE control SET seen=?',(self.clock(),))
            if before and self.clock()-before>DAY:
                for card in db.execute('SELECT id FROM cards ORDER BY id').fetchall():
                    self._show(db,card['id'])

    def say(self,text):
        with self.tx() as db:
            self._say(db,'note',text=text)

    def show(self,number):
        """Send a card's current buttons again. Returns False if it needs nothing from the owner."""
        with self.tx() as db:
            return self._show(db,number)

    def _show(self,db,number):
        card=self._card(db,number)
        if card and card['state']=='stuck':
            self._say(db,'stuck',number)
            return True
        if card and card['state']=='backlog' and db.execute("SELECT 1 FROM buttons WHERE card=? AND action LIKE 'swap:%'",(number,)).fetchone():
            return self._ask_swap(db,number)
        for kind,state in rules.REVIEW.items():
            if card and card['state']==state:
                self._say(db,'review',number,self._latest(db,number,kind)['id'])
                return True
        return False

    def _swaps(self,db,number):
        return db.execute("SELECT action,code FROM buttons WHERE card=? AND action LIKE 'swap:%' AND used IS NULL ORDER BY rowid",(number,)).fetchall()

    @unlocked
    def next_message(self):
        """The oldest unsent message with its card, version and live buttons."""
        with self.tx() as db:
            while row:=self._one(db,"SELECT * FROM outbox WHERE state='waiting' ORDER BY id LIMIT 1"):
                version=card=None
                current=True
                if row['version']:
                    version,card,current=self._review(db,row['version'])
                    if row['kind']=='look':
                        current=self._intact(version)
                elif row['card']:
                    card=self._card(db,row['card'])
                    current=card['state']==dict(stuck='stuck',swap='backlog').get(row['kind'],card['state']) and (row['kind']!='confirm' or
                        bool(self._one(db,'SELECT 1 FROM buttons WHERE card=? AND action=? AND used IS NULL',card['id'],'sure_'+row['text'])))
                if current and row['kind']=='review' and not self._intact(version):
                    self._remake(db,card,version)    # Never show a file that is not the one we recorded.
                    current=False
                if current:
                    wanted=dict(review=rules.CHOICES[version['kind']] if version else (),confirm=('sure_'+row['text'],),stuck=('retry','close')).get(row['kind'],())
                    buttons=[(action,found['code']) for action in wanted if (found:=self._one(db,'''SELECT code FROM buttons WHERE card=?
                        AND version IS ? AND action=? AND used IS NULL ORDER BY rowid DESC LIMIT 1''',row['card'],row['version'],action))]
                    planned=[]
                    if row['kind']=='swap':
                        buttons=[tuple(b) for b in self._swaps(db,row['card'])]
                        planned=[self._card(db,int(action.split(':')[1])) for action,_ in buttons]
                    return dict(row,card=card,version=version,buttons=buttons,planned=planned)
                db.execute("UPDATE outbox SET state='skipped' WHERE id=?",(row['id'],))
            return None

    def sent(self,number,message):
        with self.tx() as db:
            db.execute("UPDATE outbox SET state='sent',message=? WHERE id=?",(message,number))

    def spent_messages(self):
        """Telegram numbers of messages whose buttons no longer do anything."""
        return [row['message'] for row in self.rows('''SELECT outbox.id,message FROM outbox JOIN buttons ON buttons.card=outbox.card AND CASE outbox.kind
            WHEN 'review' THEN buttons.version=outbox.version AND buttons.action IN ('approve','change','words','reject')
            WHEN 'confirm' THEN buttons.version IS outbox.version AND buttons.action='sure_'||outbox.text
            WHEN 'stuck' THEN buttons.action IN ('retry','close') WHEN 'swap' THEN buttons.action LIKE 'swap:%' END
            WHERE outbox.state='sent' AND message IS NOT NULL GROUP BY outbox.id HAVING count(buttons.used)=count(*) ORDER BY outbox.id''')]

    def closed(self,message):
        """The buttons were taken off this message."""
        with self.tx() as db:
            db.execute("UPDATE outbox SET state='closed' WHERE message=? AND state='sent'",(message,))

    def unsendable(self,number,reason):
        with self.tx() as db:
            row=self._one(db,'SELECT * FROM outbox WHERE id=?',number)
            db.execute("UPDATE outbox SET state='refused' WHERE id=?",(number,))
            self._event(db,'message refused',row['card'],reason)
            if row['kind']!='note':    # A refused note gets no second note, or this could go on forever.
                self._say(db,'note',row['card'],text=f"{rules.label(row['card'])} · I could not send you a message about this card. "
                          f"Reason: {reason}. Send /card {row['card']} to try again.")
