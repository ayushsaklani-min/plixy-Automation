import json
import pytest
from crew.runner import WorkerError
from crew.store import TEXT_LIMIT,Result,units
from crew.workers import fit

PLAN=dict(wish='explain ai from a linear equation',must=['a linear equation'],must_not=['news'],parts=['A straight line','Being wrong'],part=1,earlier=[])
YES,NO=dict(fits=True),dict(fits=False,missing='there is no equation in it')


class Team:
    """Pretend worker and ChatGPT. An answer or a result may be an error."""
    def __init__(self,answers,made=('one','two')):
        self.answers,self.made,self.asked,self.reasons=list(answers),list(made),[],[]

    def ask(self,what,card,instructions,prompt):
        assert what=='fit'
        self.asked.append(json.loads(prompt))
        return self.give(self.answers)

    def make(self,missing,before):
        self.reasons.append((missing,before and before.body))
        body=self.give(self.made)
        return Result('idea',body,data=json.dumps(dict(what=body)))

    @staticmethod
    def give(things):
        thing=things.pop(0)
        if isinstance(thing,Exception):
            raise thing
        return thing

    def run(self,**more):
        return fit.matched(self.make,self.ask,7,lambda:PLAN,**more)


def test_a_match_is_shown_as_it_is():
    team=Team([YES])
    assert team.run().body=='one' and team.reasons==[('',None)]
    seen,=team.asked
    assert seen['owner_request']==PLAN['wish'] and seen['this_part']=='A straight line' and seen['result']==dict(what='one')
    assert 'must' not in json.dumps(seen) and 'sources' not in json.dumps(seen)    # What only the team thought of is nothing to miss.


def test_a_miss_is_made_again_once_with_the_reason():
    team=Team([NO,YES])
    assert team.run().body=='two' and team.reasons==[('',None),('there is no equation in it','one')]


def test_a_second_miss_is_shown_with_a_note():
    result=Team([NO,NO]).run()
    assert result.body=='two\n\nDoes not fully match your request: there is no equation in it' and json.loads(result.data)==dict(what='two')


@pytest.mark.parametrize('said,note,before',[([],'',[]),(['a'],'',['a']),(['a','b'],'b',['a']),(['a','b'],'a\nb',[]),(['a','b\nc'],'b\nc',['a']),(['x','a','b'],'a\nb',['x']),
    (['er','shorter'],'shorter',['er']),(['er'],'shorter',['er'])])
def test_the_change_to_make_is_not_repeated_as_an_older_wish(said,note,before):
    assert fit.earlier(said,note)==before


@pytest.mark.parametrize('answer',[WorkerError('x'),dict(),dict(fits='yes'),dict(fits=False),dict(fits=False,missing='')])
def test_a_check_that_fails_does_not_hide_the_work(answer):
    team=Team([answer])
    assert team.run().body=='one\n\nNot checked against your request.' and len(team.reasons)==1


def test_a_second_try_that_fails_keeps_the_first():
    assert Team([NO],['one',WorkerError('ChatGPT did not finish')]).run().body.startswith('one\n\nDoes not fully match your request: there is no equation')


def test_a_first_try_that_fails_is_an_ordinary_failure():
    with pytest.raises(WorkerError):
        Team([],[WorkerError('x')]).run()


@pytest.mark.parametrize('spare',[0,2,20,60])
def test_the_note_never_makes_a_result_too_long(spare):
    body='ü'*(TEXT_LIMIT-spare)
    result=Team([NO,NO],['one',body]).run()
    assert units(result.body)<=TEXT_LIMIT and result.body.startswith(body)


def test_a_change_is_checked_too():
    team=Team([YES])
    team.run(change='make it shorter',said=['no numbers'])
    assert team.asked[0]['owner_change']=='make it shorter' and team.asked[0]['owner_said']==['no numbers']
