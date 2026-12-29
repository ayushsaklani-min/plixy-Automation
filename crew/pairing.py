"""Who the team listens to: one bot and its owner, paired once with a private code and saved encrypted for this Windows user."""
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

import httpx
import win32crypt

from crew.settings import BOT_NAME as NAME, KEYS

LABEL='ORCHESTRA owner v1'    # Written into the saved pairing, so it must stay as it is.
PATH=Path(os.environ['LOCALAPPDATA'])/'ORCHESTRA'/'pilot'/'telegram'/'trusted-owner.dpapi'


# The saved owner

def valid_id(value):
    return type(value) is int and 0<value<2**53


def load(bot):
    if not valid_id(bot):
        raise ValueError('Unknown bot')
    if PATH.is_symlink() or PATH.parent.is_symlink() or PATH.parent.is_junction():
        raise ValueError('Linked owner store')
    try:
        encrypted=PATH.read_bytes()
    except FileNotFoundError:
        return None
    try:
        label,raw=win32crypt.CryptUnprotectData(encrypted,None,None,None,1)
        data=json.loads(raw)
        if label!=LABEL or data['name']!=NAME or data['bot']!=bot or not valid_id(data['owner']):
            raise ValueError
        return data['owner']
    except Exception:
        raise ValueError('Owner record unavailable or wrong bot') from None


def save(bot,owner):
    if not valid_id(owner) or load(bot) is not None:
        raise ValueError('Refusing owner replacement')
    data=json.dumps(dict(bot=bot,owner=owner,name=NAME)).encode()
    blob=win32crypt.CryptProtectData(data,LABEL,None,None,None,1)
    PATH.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=PATH.parent,delete=False) as out:
        temp=Path(out.name)
        out.write(blob)
        out.flush()
        os.fsync(out.fileno())
    try:
        temp.rename(PATH)    # Windows refuses to replace a pairing that was made meanwhile.
    finally:
        temp.unlink(missing_ok=True)
    if load(bot)!=owner:
        raise ValueError('Owner verification failed')


def revoke(bot,owner):
    if not valid_id(owner) or load(bot)!=owner:
        raise ValueError('Owner mismatch')
    PATH.unlink()


def exclusive():
    """Make sure that only one program talks to the bot. The lock lasts until the file is closed."""
    import msvcrt
    PATH.parent.mkdir(parents=True,exist_ok=True)
    handle=(PATH.parent/'poller.lock').open('a+b')
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        handle.close()
        raise SystemExit('The team is already open in another window.') from None
    return handle


# The first pairing

def owner_from(message,challenge,now):
    """The sender of the private code, or None."""
    sender,chat=message.get('from',{}),message.get('chat',{})
    if (chat.get('type')=='private' and sender.get('is_bot') is False and sender.get('id')==chat.get('id') and not message.get('forward_origin')
            and abs(now-message.get('date',0))<120 and message.get('text','').split() in (['/start',challenge],[challenge])):
        return sender.get('id')


def pair(api,bot,show):
    """The owner of this bot: the saved one, or whoever sends the code from show within five minutes."""
    def call(method,**data):
        response=api.post(method,json=data).raise_for_status().json()
        if not response['ok']:
            raise ValueError
        return response['result']
    identity=call('getMe')
    if not NAME or identity.get('id')!=bot or not identity['is_bot'] or identity['username'].lower()!=NAME:
        raise ValueError('Not our bot')
    if call('getWebhookInfo')['url']:
        raise ValueError('Something else listens to this bot')
    if (owner:=load(bot)) is not None:
        return owner
    challenge=secrets.token_hex(6)
    show(challenge)
    until,offset=time.monotonic()+300,0
    while time.monotonic()<until:
        for entry in call('getUpdates',offset=offset,timeout=5,allowed_updates=['message']):
            offset=entry['update_id']+1
            owner=owner_from(entry.get('message',{}),challenge,time.time())
            if owner and time.monotonic()<until:
                call('sendMessage',chat_id=owner,text='I received your pairing code. Type YES in the window of the team to finish.')
                return owner
            print('No match. Send just the current code in the private bot chat. Never forward it.')
    raise ValueError('Nobody sent the code')


def show(challenge):
    print(f'In Telegram Web in Chrome, open the private chat with @{NAME}.')
    print('Send ONLY the code below within five minutes. Keep it private.')
    print(challenge)


def file_token(path):
    """The one Telegram key in the key file. The file is only read."""
    try:
        raw=path.read_bytes()
        data=raw.decode('utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
    except (OSError,UnicodeError):
        raise SystemExit('Cannot read the local bot file.') from None
    keys=set(re.findall(r'(?<![\w-])\d{6,15}:[a-zA-Z0-9_-]{30,50}(?![\w-])',data))
    if len(keys)!=1:
        raise SystemExit('Expected exactly one distinct Telegram key. File unchanged.')
    return keys.pop()


def setup(report=lambda stage:None):
    """Connect to the bot. Returns its key and its owner."""
    report('checking bot setup')
    if not NAME or KEYS is None:
        raise SystemExit('Set telegram_bot and key_file in .env.local.json before pairing.')
    token=file_token(KEYS)
    bot,new=int(token.split(':',1)[0]),False
    def first(challenge):
        nonlocal new
        if not sys.stdin.isatty():
            raise ValueError('First pairing needs an interactive console')
        new=True
        report('waiting for private pairing code')
        show(challenge)
    try:
        with httpx.Client(base_url=f'https://api.telegram.org/bot{token}/',timeout=15,trust_env=False) as api:
            owner=pair(api,bot,first)
    except Exception:
        raise SystemExit('Pairing failed. Check bot identity, webhook, connectivity or timeout.') from None
    if not new:
        print('The saved owner is connected. Send /unpair to the bot to end that.')
        report('trusted owner restored')
        return token,owner
    report('waiting for terminal pairing confirmation')
    print('Private pairing received. Confirm you sent the code from your own account.')
    if input('Trust this owner until /unpair [YES]: ').strip().upper()!='YES':
        raise SystemExit('Pairing cancelled.')
    try:
        save(bot,owner)
    except Exception:
        raise SystemExit('Could not save the owner, so nothing was started.') from None
    print('Owner saved. Send /unpair to the bot to end that.')
    return token,owner
