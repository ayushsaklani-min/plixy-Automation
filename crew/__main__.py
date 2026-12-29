"""Start the team: py -3.12 -B -m crew. Add the word status to check on it."""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import sys
import threading

import httpx

from crew import chat,pairing,runner,sounds,status
from crew.desk import Desk
from crew.door import Door
from crew.pictures import Library
from crew.plus import Plus
from crew.props import Shelf
from crew.sources import Web
from crew.store import VERSION,Store
from crew.telegram import Offline,Refused,Telegram
from crew.tunnel import Tunnel
from crew.workers import practice
from crew.workers.artist import Artist
from crew.workers.maker import Maker
from crew.workers.scout import Scout
from crew.workers.writer import Writer

HOME=Path(os.environ['LOCALAPPDATA'])/'ORCHESTRA'/'crew'
BACKUPS=14


def recovered(path):
    """Let SQLite undo a write cut off by a crash, which a backup cannot do. Returns the version, 0 if nothing was saved."""
    with closing(sqlite3.connect(path,timeout=10)) as db:
        return db.execute('PRAGMA user_version').fetchone()[0]


def snapshot(source,target,version):
    """Copy a database that may be in use to a new file, and check the copy."""
    if not source.is_file():
        raise FileNotFoundError(source)
    target.parent.mkdir(parents=True,exist_ok=True)
    target.touch(exist_ok=False)
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()!=('ok',) or dst.execute('PRAGMA user_version').fetchone()!=(version,):
            raise ValueError('The copy is damaged')


def open_store(home):
    """Back up and check the database before using it. Refuse to run on a damaged one."""
    path=home/'crew.sqlite'
    folder=home/'backups'
    if path.exists():
        copy=folder/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite')
        try:
            version=recovered(path)
            if not version and not any(folder.glob('*.sqlite')):
                return Store(path)    # The very first start was cut off.
            if version>VERSION:
                raise SystemExit('The team database was made by a newer version, so nothing was started.')
            snapshot(path,copy,version or VERSION)
        except (sqlite3.Error,ValueError):
            copy.unlink(missing_ok=True)
            good=sorted(folder.glob('*.sqlite'))
            raise SystemExit('The team database is damaged, so nothing was started. '
                             +(f'Latest good backup: {good[-1]}' if good else 'There is no backup yet.')) from None
        for old in sorted(folder.glob('*.sqlite'))[:-BACKUPS]:
            old.unlink()
    return Store(path)


def team(store,web):
    """Who does what. Real post plans have nobody yet, so those cards wait."""
    plus=Plus(store)
    ask=plus.ask
    scout,writer=Scout(ask,web,store.clock,store,plus.search),Writer(ask,web,store)
    return {**practice.WORKERS,(False,'idea'):runner.Worker(scout.idea,local=False),(False,'script'):runner.Worker(writer.script,local=False),
            (False,'video'):runner.Worker(Maker(ask,Library(),store,artist=Artist(ask,plus.draw,store,Shelf())).video,local=False,careful=True),
            'batch':runner.Worker(scout.batch,local=False)}


def start(store,workers,ask,today,stop,fetch=None):
    """Chat and every worker run side by side, so nobody waits for somebody else's work. The team stops if one of them ends."""
    runner.recover(store,workers)
    store.recover_talk()
    threads=[threading.Thread(target=runner.loop,args=(store,some,stop),name=who,daemon=True) for who,some in runner.lines(workers).items()]
    threads.append(threading.Thread(target=chat.loop,args=(store,ask,today,stop),name='chat',daemon=True))
    if fetch:
        threads.append(threading.Thread(target=sounds.loop,args=(store,fetch,stop),name='sounds',daemon=True))
    for thread in threads:
        thread.start()
    return threads,lambda:all(thread.is_alive() for thread in threads)


def serve(telegram,store,desk,stop,report,alive,trusted):
    """Send, listen and decide until stopped. Returns the reason it ended."""
    offset=0
    while not stop.is_set():
        if not trusted():
            return 'The owner pairing was removed.'
        if not alive():
            return 'The work loop stopped. Start the team again.'
        try:
            store.expire()
            store.plan()
            desk.flush()
            updates=telegram.poll(offset)
        except Offline:
            report('offline')
            stop.wait(5)
            continue
        except Refused as reason:
            return f'Telegram refused the connection: {reason}'
        report('polling')
        store.seen()
        # Update numbers can restart after a quiet week, so forget ours once everything is confirmed.
        offset=max(u['update_id'] for u in updates)+1 if updates else 0
        for update in updates:
            event=telegram.read(update)
            try:
                if event and not desk.handle(event):
                    return 'Unpaired.'
            except Exception as problem:
                print('Could not handle a message:',type(problem).__name__)
                store.say('Something went wrong with that. Nothing was approved. Send /today to check.')
    return 'Stopped.'


def main(args):
    if args==['status']:
        print(status.summary(HOME/'editor-status.json'))
        return
    if args==['key']:
        path=HOME/'crew.sqlite'
        if not path.exists() or recovered(path)!=VERSION:
            raise SystemExit('Start the team once with this version, and then make the key.')
        print(f'The new key for the page of the team. It is shown only now, and older keys stop working:\n\n{Store(path).new_key()}\n')
        return
    lock=pairing.exclusive()    # Held until this program ends.
    report=status.Status(HOME)
    token,owner=pairing.setup(report)
    bot=int(token.split(':',1)[0])
    store=open_store(HOME)
    stop=threading.Event()
    threads=[]
    reason='Stopped.'
    try:
        with httpx.Client(base_url=f'https://api.telegram.org/bot{token}/',trust_env=False,
                          timeout=httpx.Timeout(15,read=90,write=90)) as client:
            telegram=Telegram(client,owner)
            desk=Desk(store,telegram,lambda:pairing.revoke(bot,owner))
            threads,alive=start(store,team(store,Web()),Plus(store).ask,desk.today,stop,telegram.fetch)
            for name,part in (('page',Door(store)),('address',Tunnel(store))):    # The team goes on without them.
                threads.append(threading.Thread(target=part.loop,args=(stop,),name=name,daemon=True))
                threads[-1].start()
            print('The team is running. Send /today to the bot. Press Ctrl+C here to stop.')
            reason=serve(telegram,store,desk,stop,report,alive,lambda:pairing.load(bot)==owner)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        for thread in threads:
            thread.join(15)
        report('stopped')
        lock.close()
    print(reason)


if __name__=='__main__':
    main(sys.argv[1:])
