"""Takes recorded voices from the owner, beside all other work, because listening takes a while."""
from pathlib import Path
import shutil

from crew import program
from crew.store import SOUND_BYTES
from crew.telegram import Offline,Refused


def step(store,fetch,run=program.run):
    """Deal with one sound file. Returns False when there is none or Telegram cannot be reached."""
    row=store.next_sound()
    if not row:
        return False
    folder=store.media/'sounds'
    folder.mkdir(parents=True,exist_ok=True)
    path,out=folder/f"{row['id']}.in",folder/f"own-{row['id']}"
    try:
        if row['who']:
            shutil.copyfile(row['file'],path)    # It came through the page and is here already.
        else:
            fetch(row['file'],path,SOUND_BYTES)
        found=run('crew.listen',dict(sound=str(path),options=store.scripts(row['card']),out=str(out)),400)
        store.sound_heard(row['id'],found,out)
    except Offline:
        store.sound_waits(row['id'])
        return False
    except (program.Failed,Refused,ValueError) as problem:
        store.sound_failed(row['id'],str(problem) if isinstance(problem,program.Failed) else 'I could not get that file from Telegram')
    except Exception as problem:
        store.sound_failed(row['id'],'unexpected problem: '+type(problem).__name__)
    finally:
        for left in (path,*(out.with_name(out.name+end) for end in ('.wav','.json','.f32'))):
            left.unlink(missing_ok=True)
    if row['who']:
        Path(row['file']).unlink(missing_ok=True)
    return True


def loop(store,fetch,stop):
    while not stop.is_set():
        if not step(store,fetch):
            stop.wait(2)
