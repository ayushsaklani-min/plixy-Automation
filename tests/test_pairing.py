"""The team listens to one bot and one owner only."""
import time

import httpx
import pytest

from crew import pairing

BOT=1111111


@pytest.fixture
def saved(tmp_path,monkeypatch):
    monkeypatch.setattr(pairing,'NAME','example_test_bot')
    monkeypatch.setattr(pairing,'PATH',tmp_path/'owner.dpapi')
    return pairing.PATH


def test_the_owner_is_saved_encrypted_and_never_replaced(saved):
    assert pairing.load(BOT) is None
    pairing.save(BOT,234567891)
    assert b'234567891' not in saved.read_bytes() and pairing.load(BOT)==234567891
    for wrong in (lambda:pairing.load(2222222),lambda:pairing.save(BOT,42),lambda:pairing.revoke(BOT,42)):
        with pytest.raises(ValueError):
            wrong()
    saved.write_bytes(saved.read_bytes()[:-7])
    with pytest.raises(ValueError):
        pairing.load(BOT)


def test_a_new_owner_can_be_saved_after_unpairing(saved):
    pairing.save(BOT,42)
    pairing.revoke(BOT,42)
    assert pairing.load(BOT) is None
    pairing.save(BOT,50)
    assert pairing.load(BOT)==50


def test_only_one_program_talks_to_the_bot(saved):
    with pairing.exclusive():
        with pytest.raises(SystemExit):
            pairing.exclusive()
    with pairing.exclusive():
        pass


def test_the_code_counts_only_from_a_person_in_a_fresh_private_chat():
    now=time.time()
    message={'from':dict(id=1,is_bot=False),'chat':dict(type='private',id=1),'text':'/start fixture','date':now}
    assert pairing.owner_from(message,'fixture',now)==1 and pairing.owner_from(message|{'text':'  fixture\n'},'fixture',now)==1
    for wrong in (dict(date=now-200),dict(text='/start other'),dict(forward_origin=dict(type='user')),{'from':dict(id=2,is_bot=False)},{'from':dict(id=1,is_bot=True)},dict(chat=dict(type='group',id=1))):
        assert pairing.owner_from(message|wrong,'fixture',now) is None


def connect(calls,codes,**identity):
    """A pretend Telegram, where the owner sends whatever code is shown."""
    def answer(request):
        method=request.url.path.strip('/')
        calls.append(method)
        if method=='sendMessage':
            assert codes[0] not in request.content.decode()
        return httpx.Response(200,json=dict(ok=True,result=dict(getMe=dict(id=BOT,username=pairing.NAME,is_bot=True)|identity,getWebhookInfo=dict(url=identity.get('webhook','')),sendMessage=True,
            getUpdates=[dict(update_id=13,message={'from':dict(id=12,is_bot=False),'chat':dict(type='private',id=12),'text':'/start '+''.join(codes),'date':time.time()})]).get(method)))
    return httpx.Client(base_url='https://example.invalid',transport=httpx.MockTransport(answer))


@pytest.mark.parametrize('identity,expected',[(dict(username='otherbot'),['getMe']),(dict(id=5),['getMe']),(dict(is_bot=False),['getMe']),(dict(webhook='https://x'),['getMe','getWebhookInfo'])])
def test_another_bot_is_never_paired(saved,identity,expected):
    calls,codes=[],[]
    with connect(calls,codes,**identity) as api,pytest.raises(ValueError):
        pairing.pair(api,BOT,codes.append)
    assert calls==expected and not codes


def test_the_first_pairing_uses_a_code_and_later_starts_do_not(saved):
    calls,codes=[],[]
    with connect(calls,codes) as api:
        assert pairing.pair(api,BOT,codes.append)==12 and calls==['getMe','getWebhookInfo','getUpdates','sendMessage']
        pairing.save(BOT,12)
        calls.clear()
        assert pairing.pair(api,BOT,lambda code:pytest.fail('unnecessary code'))==12 and calls==['getMe','getWebhookInfo']


def test_the_key_file_is_only_read_and_never_shown(tmp_path):
    source=tmp_path/'test.env'
    fake='123456:'+'a'*35
    source.write_text('other=unrelated\nbot='+fake,encoding='utf-16')
    assert pairing.file_token(source)==fake
    for data in ('other=unrelated',fake+'\n'+fake.replace('a','b')):
        source.write_text(data)
        with pytest.raises(SystemExit) as problem:
            pairing.file_token(source)
        assert fake not in str(problem.value) and source.read_text()==data
