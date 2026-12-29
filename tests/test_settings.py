"""No account or local credential file is required to run the tests."""
import json

import pytest

from crew import pairing, pictures, program, settings, voice


def test_settings_read_only_the_bot_name_and_file_location(tmp_path):
    config = tmp_path / 'settings.json'
    keys = tmp_path / 'private.txt'
    config.write_text(json.dumps(dict(telegram_bot='@Example_Bot', key_file=str(keys))))
    assert settings.read(config) == ('example_bot', keys)
    assert not keys.exists()


@pytest.mark.parametrize('content', ['invalid', '{}', '{"telegram_bot":"example_bot","key_file":"relative.txt"}'])
def test_malformed_settings_do_not_echo_values(tmp_path, content):
    config = tmp_path / 'settings.json'
    config.write_text(content)
    with pytest.raises(ValueError, match='Check telegram_bot') as error:
        settings.read(config)
    assert content not in str(error.value)


def test_missing_settings_block_pairing_and_media_keys(tmp_path, monkeypatch):
    name, keys = settings.read(tmp_path / 'absent.json')
    assert not name and keys is None
    monkeypatch.setattr(pairing, 'NAME', name)
    for module in (pairing, voice, pictures):
        monkeypatch.setattr(module, 'KEYS', keys)
    with pytest.raises(SystemExit, match='before pairing'):
        pairing.setup()
    for module in (voice, pictures):
        with pytest.raises(program.Failed, match='key_file'):
            module.key()
