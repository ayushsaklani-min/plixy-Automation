import json

from crew import status


def test_the_state_of_the_program_is_told_in_plain_words(tmp_path):
    path=tmp_path/'editor-status.json'
    assert status.summary(path)=='The team is not running.'
    status.Status(tmp_path)('polling')
    assert status.summary(path)=='The team: running.'
    data=json.loads(path.read_text('utf8'))
    path.write_text(json.dumps(data|dict(updated=0)),'utf8')
    assert 'not reported' in status.summary(path)
    path.write_text(json.dumps(data|dict(started=0)),'utf8')
    assert status.summary(path)=='The team is not running.'
