"""Reads a finished script that the owner's manager sends in one form. The words stay as they are."""
import re

from crew import rules
from crew.workers.text import words
from crew.workers.writer import CAPTION,TITLE,room

LINKS=5            # Source pages of one script.
LETTERS=1900       # Characters of narration, so that the checked script still fits in one message.
SCENE,DRAWN,STYLE=600,300,1500
NUMBER=re.compile(r'^\d{1,2}[.)]\s+')
PICTURE=re.compile(r'\[(.+)\]')


class TooLong(Exception):
    """What a scene shows does not fit."""


def scenes(text):
    """One line is one scene. A line in square brackets says what the scene before it shows."""
    found=[]
    for row in filter(None,map(str.strip,text.splitlines())):
        if picture:=PICTURE.fullmatch(row):
            if len(picture[1])>DRAWN:
                raise TooLong
            if found:
                found[-1]['show']=words(picture[1],DRAWN)
        else:
            found.append(dict(say=words(NUMBER.sub('',row),SCENE),show=''))
    return found


def read(sent):
    """What the form says, or a ValueError that tells the sender what to change."""
    def text(name,limit):
        try:
            return words(sent.get(name),limit)
        except ValueError:
            raise ValueError(f'The {name} is missing or longer than {limit} characters.') from None
    title,caption=text('title',TITLE),text('caption',CAPTION)
    try:
        beats=scenes(sent.get('script') or '')
    except TooLong:
        raise ValueError(f'What a picture shows, in square brackets, is longer than {DRAWN} characters. Make it shorter.') from None
    except ValueError:
        raise ValueError(f'One line of the script is longer than {SCENE} characters. Put every scene on its own line.') from None
    if not beats:
        raise ValueError('The script is missing. Put every scene on its own line.')
    count=sum(len(b['say'].split()) for b in beats)
    seconds=round(count/rules.RATE)
    if not rules.SHORT<=seconds<=rules.LONG or sum(len(b['say']) for b in beats)>LETTERS:
        raise ValueError(f'The script has {count} words, about {seconds} seconds. It must be {rules.SHORT} to {rules.LONG} seconds and at most {LETTERS:,} characters.')
    most=room(seconds)[2]
    if len(beats)>most:
        raise ValueError(f'The script has {len(beats)} scenes. A video of {seconds} seconds can have up to {most}, so join some lines.')
    links=list(dict.fromkeys((sent.get('sources') or '').split()))
    if len(links)>LINKS or not all(re.fullmatch(r'https://[^\s<>"]{4,400}',link) for link in links):
        raise ValueError(f'Put up to {LINKS} full links in the sources, each on its own line and starting with https://')
    invented=bool(sent.get('invented'))
    if not links and not invented:
        raise ValueError('A source is missing. Put in the links the facts come from, or tick that the story is made up.')
    style=' '.join((sent.get('style') or '').split())
    if len(style)>STYLE:
        raise ValueError(f'The style is longer than {STYLE:,} characters. Keep what matters most.')
    return dict(title=title,caption=caption,beats=beats,links=links,invented=invented,style=style)
