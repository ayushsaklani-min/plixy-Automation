"""Practice workers. They make clearly labelled test content and nothing else."""
import subprocess

from crew.runner import Worker,WorkerError
from crew.store import Result

TEXT=dict(
    idea='TEST IDEA\nA radio picks up the same three seconds of sound every night. Nobody is sending it.\n\n'
         'Series: Unexplained\nSources: none, this is a practice card',
    script='TEST SCRIPT\n0-3s  "This radio should be silent."\n3-20s  Every night it plays the same three seconds.\n'
           '20-35s  Nobody has found the sender.\n\nClaims: all invented for practice',
    video='TEST VIDEO\nA 5 second test pattern with a tone, so you can check sound and picture on your phone.',
    post='TEST POST PLAN\nTitle: The radio that should be silent\nTime: none\nVisibility: none, practice cards are never posted')


def text(job):
    body=TEXT[job.kind]+f'\n\nPractice version {job.number}'
    return body+(f'\nYou asked for: {job.note[:300]}' if job.note else '')


def words(job):
    return Result(job.kind,text(job))


def video(job):
    """A new colour for each version, so a change is easy to see."""
    job.folder.mkdir(parents=True,exist_ok=True)
    full,phone=job.folder/'full.mp4',job.folder/'phone.mp4'
    encode=['-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart']
    base=['ffmpeg','-nostdin','-y','-v','error']
    commands=(
        [*base,'-f','lavfi','-i','testsrc2=size=1080x1920:rate=30:duration=5','-f','lavfi','-i','sine=frequency=330:duration=5',
         '-vf',f'hue=h={(job.number-1)*70%360}',*encode,str(full)],
        [*base,'-i',str(full),'-vf','scale=540:960',*encode,str(phone)])
    for command in commands:
        try:
            subprocess.run(command,check=True,timeout=120,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except (OSError,subprocess.SubprocessError):
            raise WorkerError('FFmpeg could not make the test video') from None
    return Result('video',text(job),full,phone)


WORKERS={(True,kind):Worker(video if kind=='video' else words,local=True) for kind in TEXT}
