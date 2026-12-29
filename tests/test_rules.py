import itertools
import pytest
from crew import rules


def test_the_whole_line():
    state='thinking'
    for kind in rules.KINDS:
        state=rules.move(state,'ready',kind)
        assert state==rules.REVIEW[kind]
        state=rules.move(state,'approve',kind,practice=True)
    assert state=='done'


def test_real_cards_wait_for_a_slot_and_end_scheduled():
    assert rules.move('idea_review','approve','idea')=='backlog'
    assert rules.move('post_review','approve','post')=='scheduled'


def test_change_returns_to_the_same_worker():
    assert rules.move('script_review','change','script')=='writing'


def test_retry_only_from_stuck():
    assert rules.move('stuck','retry','video')=='making'
    with pytest.raises(rules.Forbidden):
        rules.move('making','retry','video')


def test_a_changed_video_can_be_remade_until_the_post_is_approved():
    for state in ('video_review','planning','post_review'):
        assert rules.move(state,'remake','video')=='making'
    for state in ('making','script_review','scheduled','done'):
        with pytest.raises(rules.Forbidden):
            rules.move(state,'remake','video')


ALLOWED_APPROVALS={('idea_review','idea'),('script_review','script'),('video_review','video'),('post_review','post')}


@pytest.mark.parametrize('state,kind',itertools.product(rules.STATES,rules.KINDS))
def test_approval_works_only_in_its_own_review(state,kind):
    if (state,kind) in ALLOWED_APPROVALS:
        rules.move(state,'approve',kind)
    else:
        with pytest.raises(rules.Forbidden):
            rules.move(state,'approve',kind)


@pytest.mark.parametrize('state',['scheduled','live','done','rejected','expired'])
def test_finished_cards_do_not_expire(state):
    with pytest.raises(rules.Forbidden):
        rules.move(state,'expire','idea')


def test_unknown_input_is_refused():
    for bad in (('idea_review','publish','idea'),('nowhere','approve','idea'),('idea_review','approve','song')):
        with pytest.raises(rules.Forbidden):
            rules.move(*bad)


OPEN=[state for state in rules.STATES if state not in (*rules.AFTER_APPROVAL,*rules.CLOSED)]


@pytest.mark.parametrize('state',rules.STATES)
def test_a_card_can_be_dropped_until_it_is_posted_and_brought_back(state):
    if state in OPEN:
        assert rules.move(state,'drop','video')=='rejected'
        return
    with pytest.raises(rules.Forbidden):
        rules.move(state,'drop','video')
    if state in ('rejected','expired'):
        assert rules.move(state,'reopen','script')=='script_review' and rules.move(state,'pick up','script')=='stuck'
    else:
        for action in ('reopen','pick up'):
            with pytest.raises(rules.Forbidden):
                rules.move(state,action,'script')


def test_a_video_can_get_other_words_or_pictures_until_it_is_posted():
    for state in ('video_review','making','stuck','planning'):
        assert rules.move(state,'words','video')=='writing'
    for state in ('video_review','planning'):
        assert rules.move(state,'change','video')=='making'
    for state,kind in (('script_review','script'),('post_review','post'),('done','video'),('scheduled','video')):
        with pytest.raises(rules.Forbidden):
            rules.move(state,'words',kind)
