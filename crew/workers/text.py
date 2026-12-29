"""Cleans text from ChatGPT before the owner or a viewer sees it."""
import re

from crew.letters import bare

NUMBERS,DIGITS=8,12    # Spoken numbers that are read as digits in one video, and how long one may be.


def line(value,limit):
    """One line of text from the model, or an error if it is missing, broken or too long."""
    if not isinstance(value,str):
        raise ValueError('a part is missing')
    value.encode('utf8')    # Half an emoji cannot be saved or sent. The error is a ValueError.
    value=' '.join(value.split())
    if not value or len(value)>limit:
        raise ValueError('a part is empty or too long')
    return value


def words(value,limit):
    """The same for text people will see. Telegram makes links, names and commands tappable, so none may stay."""
    value=line(value,limit)
    value=re.sub(r'(?i)\b(?:[a-z][a-z+.-]*://|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}/\S*','',value)
    value=re.sub(r'(?<=\w)\.(?=[^\W\d_]{2,})',' dot ',value)
    return line(re.sub(r'(?<!\w)[@/](?=\w)','',value),limit)


def read_as(numbers,spoken):
    """The spoken numbers that viewers read as digits. Only what is really said in one of the spoken texts counts."""
    plain=lambda text:f" {' '.join(bare(text))} "
    said,found=[plain(text) for text in spoken],[]
    for row in numbers[:NUMBERS] if isinstance(numbers,list) else []:
        try:
            one=dict(said=line(row['said'],60),shown=line(row['shown'],DIGITS))
        except (KeyError,TypeError,ValueError):
            continue
        if ' ' not in one['shown'] and re.search(r'\d',one['shown']) and plain(one['said']).strip() and any(plain(one['said']) in text for text in said) and one not in found:
            found.append(one)
    return found
