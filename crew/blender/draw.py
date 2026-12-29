"""Runs inside Blender: draws the asked frames of one scene."""
import importlib
import json
from pathlib import Path
import sys

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).parent))
import look

paper=Path(sys.argv[-1])
request=json.loads(paper.read_text('utf8'))


def wanted():
    """False when nobody waits for these pictures any more, because the team was stopped or has started this again."""
    try:
        return json.loads(paper.read_text('utf8'))['token']==request['token']
    except (OSError,ValueError,KeyError):
        return False


filled=request['filled']
stage=look.Stage(filled['seconds'],filled['moment'],request['rate'],request['percent'])
importlib.import_module(filled['scene']).build(stage,filled)
stage.draw(request['todo'],request['token'],wanted)
