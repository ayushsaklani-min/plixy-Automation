"""Weekly slots. Give it dates and it answers. No clock or files in here."""
from datetime import datetime,time,timedelta

SLOTS=(2,4,6)      # Tuesday, Thursday and Saturday, counted from Sunday.


def sunday(day):
    """The Sunday that opens this day's planning week."""
    return day-timedelta(days=(day.weekday()+1)%7)


def slots(day):
    """This week's slots that are still ahead. A slot today is too late to plan for."""
    start=sunday(day)
    return [d.isoformat() for d in (start+timedelta(days=n) for n in SLOTS) if d>day]


def free(day,taken):
    return [slot for slot in slots(day) if slot not in taken]


def later(day,taken):
    """The first free slot after this week."""
    week=sunday(day)+timedelta(days=7)
    while not (found:=free(week,taken)):
        week+=timedelta(days=7)
    return found[0]


def soonest(day,taken):
    """The first free slot, this week or later."""
    return (free(day,taken) or [later(day,taken)])[0]


def week_start(now):
    """When this planning week began, as a timestamp."""
    return datetime.combine(sunday(datetime.fromtimestamp(now).date()),time()).timestamp()


def spoken(slot):
    day=datetime.fromisoformat(slot)
    return f'{day:%a} {day.day} {day:%b}'
