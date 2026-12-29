"""Talks to Telegram. Knows nothing about cards."""
from dataclasses import dataclass
import json
from urllib.parse import quote

import httpx


class Offline(Exception):
    """Try again later."""


class Refused(Exception):
    """Telegram understood and said no. Trying again will not help."""


@dataclass(frozen=True)
class Tap:
    id:str
    code:str
    message:int|None


@dataclass(frozen=True)
class Text:
    text:str
    reply_to:int|None
    message:int|None=None    # Telegram numbers these in order, so they tell what the owner had already seen.


@dataclass(frozen=True)
class Sound:
    """A sound file. Unlike words, it may be forwarded, because somebody else records it."""
    file:str
    name:str
    size:int
    text:str
    message:int|None=None


SOUNDS=('.wav','.mp3','.m4a','.ogg','.oga','.opus','.flac','.aac')


class Telegram:
    def __init__(self,client,owner):
        self.client=client
        self.owner=owner

    def call(self,method,files=None,**data):
        try:
            response=self.client.post(method,data=data,files=files) if files else self.client.post(method,json=data)
            if response.status_code==429 or response.status_code>=500:
                raise Offline
            body=response.json()
        except (httpx.HTTPError,ValueError):
            raise Offline from None    # The original error can contain the bot token.
        if not body.get('ok'):
            raise Refused(str(body.get('description','no reason given'))[:200])
        return body['result']

    def poll(self,offset):
        return self.call('getUpdates',offset=offset,timeout=4,allowed_updates=['message','callback_query'])

    def send(self,text,buttons=(),prompt=False,video=None):
        """Send one private message and return its number."""
        markup=None
        if buttons:
            keys=[{'text':label,'callback_data':code} for label,code in buttons]
            wide=2 if len(keys)>3 else 3    # Four in one row would be cut off on a phone.
            markup={'inline_keyboard':[keys[n:n+wide] for n in range(0,len(keys),wide)]}
        elif prompt:
            markup={'force_reply':True,'input_field_placeholder':'What should change?'}
        if video:
            extra={'reply_markup':json.dumps(markup)} if markup else {}
            with open(video,'rb') as stream:
                return self.call('sendVideo',files={'video':('preview.mp4',stream,'video/mp4')},chat_id=self.owner,
                                 caption=text,supports_streaming='true',**extra)['message_id']
        extra={'reply_markup':markup} if markup else {}
        return self.call('sendMessage',chat_id=self.owner,text=text,**extra)['message_id']

    def fetch(self,file,path,most):
        """Save a file the owner sent. Too large raises ValueError."""
        place=self.call('getFile',file_id=file)['file_path']
        size=0
        try:
            with self.client.stream('GET',str(self.client.base_url).replace('/bot','/file/bot',1)+quote(place)) as response:
                if response.status_code!=200:
                    raise Offline
                with open(path,'wb') as out:
                    for part in response.iter_bytes():
                        size+=len(part)
                        if size>most:
                            raise ValueError('That file is too large')
                        out.write(part)
        except httpx.HTTPError:
            raise Offline from None    # The original error can contain the bot token.
        finally:
            if size>most:
                path.unlink(missing_ok=True)

    def answer(self,tap,text):
        """Stop the button's spinner. Taps made while we were off are too old to answer, which is fine."""
        self._try('answerCallbackQuery',callback_query_id=tap.id,text=text[:200])

    def clear(self,message):
        """Take the buttons off a decided message. Cosmetic only."""
        if message:
            self._try('editMessageReplyMarkup',chat_id=self.owner,message_id=message,reply_markup={'inline_keyboard':[]})

    def typing(self):
        """Show "typing…" for a few seconds. Cosmetic only."""
        self._try('sendChatAction',chat_id=self.owner,action='typing')

    def goodbye(self,text):
        self._try('sendMessage',chat_id=self.owner,text=text)

    def _try(self,method,**data):
        try:
            self.call(method,**data)
        except (Offline,Refused):
            pass

    def read(self,update):
        """Return a Tap or Text from the paired owner in the private chat, otherwise None."""
        query=update.get('callback_query')
        message=(query or update).get('message') or {}
        sender=(query or message).get('from') or {}
        chat=message.get('chat') or {}
        if sender.get('id')!=self.owner or sender.get('is_bot') or chat.get('type')!='private' or chat.get('id')!=self.owner:
            return None
        if query:
            code=query.get('data')
            return Tap(query['id'],code,message.get('message_id')) if isinstance(code,str) else None
        if message.get('sender_chat') or message.get('via_bot'):
            return None
        for kind in ('audio','voice','document'):
            file=message.get(kind) or {}
            name=str(file.get('file_name') or kind)[:100]
            if isinstance(file.get('file_id'),str) and (kind!='document' or str(file.get('mime_type')).startswith('audio/') or name.lower().endswith(SOUNDS)):
                return Sound(file['file_id'],name,file.get('file_size') or 0,(message.get('caption') or message.get('text') or '').strip(),message.get('message_id'))
        if message.get('forward_origin'):
            return None
        return Text((message.get('text') or '').strip(),(message.get('reply_to_message') or {}).get('message_id'),message.get('message_id'))
