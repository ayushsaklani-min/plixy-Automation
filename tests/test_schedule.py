from datetime import date,datetime
import pytest
from crew import rules,schedule

TUE,THU,SAT='2026-12-22','2026-12-24','2026-12-26'


def at(day,hour=12):
    return datetime(2026,12,day,hour).timestamp()


@pytest.mark.parametrize('day,expected',[(20,[TUE,THU,SAT]),(21,[TUE,THU,SAT]),(22,[THU,SAT]),(25,[SAT]),(26,[])])
def test_slots_still_ahead_this_week(day,expected):
    assert schedule.slots(date(2026,12,day))==expected


def test_free_and_later_slots_skip_taken_ones():
    assert schedule.free(date(2026,12,20),{TUE})==[THU,SAT]
    assert schedule.later(date(2026,12,23),{'2026-12-29'})=='2026-12-31'
    assert schedule.later(date(2026,12,23),{'2026-12-29','2026-12-31','2027-01-02'})=='2027-01-05'


def test_week_starts_on_sunday():
    assert schedule.week_start(at(26))==datetime(2026,12,20).timestamp()==schedule.week_start(at(20,0))


def test_spoken_date():
    assert schedule.spoken(TUE)=='Tue 22 Dec'


def test_a_waiting_idea_can_only_start_a_script():
    assert rules.move('backlog','start','script')=='writing'
    for state,kind in (('backlog','video'),('idea_review','script'),('writing','script')):
        with pytest.raises(rules.Forbidden):
            rules.move(state,'start',kind)
