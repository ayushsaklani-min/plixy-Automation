import json
import httpx
import pytest
from crew.telegram import Offline,Refused,Tap,Telegram,Text


def connect(reply):
    calls=[]
    def handle(request):
        calls.append(request)
        return reply(request) if callable(reply) else reply
    client=httpx.Client(base_url='https://example.invalid/botSECRET/',transport=httpx.MockTransport(handle))
    return Telegram(client,42),calls


OK=httpx.Response(200,json=dict(ok=True,result=dict(message_id=7)))


def message(text='hello',user=42,chat=42,kind='private',**extra):
    return {'message':{'message_id':5,'from':dict(id=user,is_bot=False),'chat':dict(id=chat,type=kind),'text':text,**extra}}


def tap(user=42,chat=42,kind='private',data='abc'):
    return {'callback_query':{'id':'q1','from':dict(id=user,is_bot=False),'data':data,
                              'message':{'message_id':9,'chat':dict(id=chat,type=kind)}}}


def test_buttons_carry_only_the_code():
    telegram,calls=connect(OK)
    assert telegram.send('Hi',[('Approve','a'*16)])==7
    body=json.loads(calls[0].content)
    assert body['chat_id']==42
    assert body['reply_markup']['inline_keyboard']==[[{'text':'Approve','callback_data':'a'*16}]]


def test_change_prompt_opens_a_reply_box():
    telegram,calls=connect(OK)
    telegram.send('What should change?',prompt=True)
    assert json.loads(calls[0].content)['reply_markup']['force_reply'] is True


def test_video_is_uploaded_with_its_buttons(tmp_path):
    clip=tmp_path/'x.mp4'
    clip.write_bytes(b'VIDEO-BYTES')
    telegram,calls=connect(OK)
    assert telegram.send('Look',[('Approve','abc')],video=clip)==7
    assert calls[0].url.path.endswith('/sendVideo')
    assert b'VIDEO-BYTES' in calls[0].content and b'"callback_data": "abc"' in calls[0].content


@pytest.mark.parametrize('reply',[httpx.Response(429,json=dict(ok=False)),httpx.Response(502,text='bad gateway'),
                                  httpx.Response(200,text='not json')])
def test_temporary_trouble_is_offline(reply):
    with pytest.raises(Offline):
        connect(reply)[0].send('Hi')


def test_connection_errors_never_reveal_the_token():
    def broken(request):
        raise httpx.ConnectError('cannot reach '+str(request.url))
    with pytest.raises(Offline) as error:
        connect(broken)[0].send('Hi')
    assert 'SECRET' not in str(error.value) and error.value.__suppress_context__


def test_refusal_is_not_retried_and_cosmetic_calls_ignore_it():
    telegram,_=connect(httpx.Response(400,json=dict(ok=False,description='Bad Request: query is too old')))
    with pytest.raises(Refused,match='too old'):
        telegram.send('Hi')
    telegram.answer(Tap('q','c',1),'Done')
    telegram.clear(1)


def test_owner_input():
    telegram,_=connect(OK)
    assert telegram.read(message(' /today '))==Text('/today',None,5)
    assert telegram.read(message('darker',reply_to_message=dict(message_id=3)))==Text('darker',3,5)
    assert telegram.read(tap())==Tap('q1','abc',9)


@pytest.mark.parametrize('reply',[OK,httpx.Response(500),httpx.Response(400,json=dict(ok=False,description='no'))])
def test_typing_never_raises(reply):
    telegram,calls=connect(reply)
    telegram.typing()
    assert calls[0].url.path.endswith('/sendChatAction') and json.loads(calls[0].content)==dict(chat_id=42,action='typing')


def test_a_photo_or_sticker_is_empty_text():
    update=message()
    del update['message']['text']
    assert connect(OK)[0].read(update)==Text('',None,5)


@pytest.mark.parametrize('update',[
    message(user=1),message(chat=-5,kind='group'),message(forward_origin=dict(type='user')),message(via_bot=dict(id=3)),
    tap(user=1),tap(chat=-5,kind='group'),tap(data=None),{'callback_query':{'id':'q','from':dict(id=42),'data':'x'}},
    {'message':{'from':dict(id=42,is_bot=True),'chat':dict(id=42,type='private'),'text':'x'}},{'edited_message':{}},{}])
def test_everyone_and_everything_else_is_ignored(update):
    assert connect(OK)[0].read(update) is None


def test_four_buttons_make_two_rows():
    telegram,calls=connect(OK)
    telegram.send('Hi',[(name,name) for name in 'abcd'])
    telegram.send('Hi',[(name,name) for name in 'abc'])
    assert [[len(row) for row in json.loads(c.content)['reply_markup']['inline_keyboard']] for c in calls]==[[2,2],[3]]
