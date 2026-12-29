"""Compares a result with the owner's own words before the owner sees it."""
from dataclasses import replace
import json

from crew import rules
from crew.runner import WorkerError
from crew.store import TEXT_LIMIT,units
from crew.workers.text import words

CHECK='''You check the work of a small video team before its owner sees it. You did not make it.
You receive JSON. owner_request is what the owner asked for, in their own words. owner_said is what they said about it since, oldest first, and owner_change is the change they want now. The newest words count most: what they took out is not missing, and what they replaced is no longer wanted.
If this_part is given, result is only that part of a series: it must fit that part, and it does not have to cover the others. earlier has the words of the parts before it: it should build on them and not repeat them.
result is the idea or the script. Judge only whether it is what the owner asked for. Do not judge style, and do not ask for more than was asked.
Others have checked the facts with the sources: never judge whether something is true, new or proven, and a name you do not know is no mistake.
If made_up is true, the owner wants an invented story, so nothing in it has to be a fact.
Examples made up by the team are fine if they only explain. If an example says something about the real world as if it were a fact, that does not fit.
seconds is the length the owner asked for, or null. words is the number of spoken words, and people speak RATE a second. The length is right if it is within 15 percent.
language is what the owner wants the narration, the title and the caption to be in, unless owner_request, owner_said or owner_change names another. Everything else may stay in English.
If the narration says a calculation, it must be right and use the same numbers as the sums.
Use no tools. Answer with JSON only, as {"fits":true} or {"fits":false,"missing":"what is wrong or missing, up to 150 characters"}.'''.replace('RATE',str(rules.RATE))


def earlier(said,note):
    """What the owner said before the change that is being made now. That can be several wishes in one note."""
    said=list(said)
    while said and f'\n{note}'.endswith('\n'+said[-1]):
        note=note[:-len(said.pop())].rstrip('\n')
    return said


def missing(ask,card,plan,result,change='',language='',said=()):
    """What the result lacks, or None if it is what the owner asked for. What only the team planned is nothing to miss."""
    task=dict(owner_request=plan['wish'],result=json.loads(result.data))
    if len(plan['parts'])>1:
        task.update(this_part=plan['parts'][plan['part']-1],all_parts=plan['parts'],earlier=plan['earlier'])
    if plan.get('invented'):
        task['made_up']=True
    if said:
        task['owner_said']=said
    if change:
        task['owner_change']=change
    if language:
        task['language']=language
    answer=ask('fit',card,CHECK,json.dumps(task,ensure_ascii=False))
    try:
        if type(answer['fits']) is not bool:
            raise ValueError
        return None if answer['fits'] else words(answer['missing'],200)
    except (KeyError,TypeError,ValueError):
        raise WorkerError('The check did not answer in the agreed form') from None


def noted(result,note):
    """Add a line for the owner, but only as much as still fits in one message."""
    room=TEXT_LIMIT-units(result.body)-2
    while units(note)>room and note:
        note=note[:-2].rstrip()+'…' if len(note)>2 else ''
    return replace(result,body=f'{result.body}\n\n{note}') if note else result


def matched(make,ask,card,plan,change='',language='',said=()):
    """Make something, check it, and make it once more if it misses. make gets what was missing and the first try.
    plan is asked for each time, because a change can give the series other parts.
    Work that was paid for is always shown, if needed with a note."""
    result=make('',None)
    for last in (False,True):
        try:
            lack=missing(ask,card,plan(),result,change,language,said)
        except WorkerError:
            return noted(result,'Not checked against your request.')
        if lack is None:
            return result
        if not last:
            try:
                result=make(lack,result)
            except WorkerError:
                break
    return noted(result,'Does not fully match your request: '+lack)
