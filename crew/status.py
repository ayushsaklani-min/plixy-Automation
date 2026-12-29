"""What the team program is doing, in a small file for other programs. It never holds messages or keys."""
import json
import os
from pathlib import Path
import time

import psutil


class Status:
    def __init__(self,home):
        self.path=Path(home)/'editor-status.json'
        self.data=dict(pid=os.getpid(),started=psutil.Process().create_time())

    def __call__(self,stage):
        self.data.update(stage=stage,updated=time.time())
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            tmp=self.path.with_suffix(f'.{os.getpid()}.tmp')
            tmp.write_text(json.dumps(self.data),'utf8')
            tmp.replace(self.path)
        except OSError:
            pass    # This must never stop the team.


def summary(path):
    try:
        data=json.loads(path.read_text('utf8'))
        if psutil.Process(data['pid']).create_time()!=data['started']:
            return 'The team is not running.'
        stage=data['stage']
        if stage=='polling':
            stage='running' if time.time()-data['updated']<=25 else 'running, but it has not reported for a while'
        return f'The team: {stage}.'
    except (OSError,ValueError,KeyError,TypeError,psutil.Error):
        return 'The team is not running.'
