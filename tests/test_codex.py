"""A request to ChatGPT stops when anything is not as expected."""
import pytest

from crew import codex


def test_model_rejects_failed_or_mismatched_results(monkeypatch):
    client=codex.Client(None)
    thread={"model":"expected","modelProvider":"openai","thread":{"id":"local"}}
    calls=[]
    def request(method,**params):
        calls.append(method)
        if method=="thread/start":
            assert params["sandbox"]=="read-only" and params["ephemeral"]
            return thread
        return {"turn":{"id":"turn"}}
    monkeypatch.setattr(client,"request",request)
    with pytest.raises(codex.Unavailable):
        client.generate("different","test")
    assert calls==["thread/start"]
    assert client.generate("expected",None) is None
    assert "turn/start" not in calls
    events=iter([{"method":"model/rerouted"},
        {"method":"item/completed","params":{"threadId":"local","turnId":"turn",
         "item":{"type":"agentMessage","text":"fixture"}}},
        {"method":"turn/completed","params":{"threadId":"local","turn":{"id":"turn","status":"completed"}}}])
    monkeypatch.setattr(client,"receive",lambda:next(events))
    with pytest.raises(codex.Unavailable):
        client.generate("expected","test")
    assert client.generate("expected","test")==("fixture",None)


@pytest.mark.parametrize("usage",[101,None,-1])
def test_no_turn_when_quota_unavailable(monkeypatch,usage):
    client=codex.Client(None)
    monkeypatch.setattr(codex,"credentials",lambda:{})
    replies={"initialize":{},"initialized":{},"account/login/start":{},
             "account/read":{"account":{"planType":"plus"}},
             "model/list":{"data":[{"model":"expected"}]},
             "account/rateLimits/read":{"rateLimits":{"primary":{"usedPercent":20},
                                                     "secondary":{"usedPercent":usage}}}}
    monkeypatch.setattr(client,"request",lambda method,**params:replies[method])
    with pytest.raises(codex.Unavailable,match="Allowance"):
        client.preflight("expected")


@pytest.mark.parametrize("primary,weekly,allowed",[(79,79,True),(80,20,False),(20,80,False)])
def test_a_caller_can_stop_earlier(monkeypatch,primary,weekly,allowed):
    client=codex.Client(None)
    monkeypatch.setattr(codex,"credentials",lambda:{})
    replies={"initialize":{},"initialized":{},"account/login/start":{},
             "account/read":{"account":{"planType":"plus"}},"model/list":{"data":[{"model":"expected"}]},
             "account/rateLimits/read":{"rateLimits":{"primary":{"usedPercent":primary},"secondary":{"usedPercent":weekly}}}}
    monkeypatch.setattr(client,"request",lambda method,**params:replies[method])
    client.preflight("expected")
    assert client.used==dict(primary=primary,secondary=weekly)
    if allowed:
        client.preflight("expected",80)
    else:
        with pytest.raises(codex.Full):
            client.preflight("expected",80)


def test_a_used_up_allowance_says_when_it_is_back(monkeypatch):
    client=codex.Client(None)
    monkeypatch.setattr(codex,"credentials",lambda:{})
    replies={"initialize":{},"initialized":{},"account/login/start":{},
             "account/read":{"account":{"planType":"plus"}},"model/list":{"data":[{"model":"expected"}]},
             "account/rateLimits/read":{"rateLimits":{"primary":{"usedPercent":100,"resetsAt":50},"secondary":{"usedPercent":40,"resetsAt":900}}}}
    monkeypatch.setattr(client,"request",lambda method,**params:replies[method])
    with pytest.raises(codex.Full) as full:
        client.preflight("expected")
    assert full.value.until==50
