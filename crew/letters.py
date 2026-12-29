"""Words in any script: which signs belong to a word, and how a spoken number is read."""
import re
import unicodedata

NAME,CODE=re.compile(r'[^\W\d_][\w ()\'’-]{1,29}'),re.compile(r'[a-z]{2,3}')
JOINERS=dict.fromkeys(map(ord,'\u200c\u200d\u2060'))    # Marks between letters that nobody sees.
# Vowel signs and accents that stand behind their letter. Python's \w leaves them out.
MARKS=''.join(chr(n) for n in range(0x300,0x1e00) if unicodedata.category(chr(n))[0]=='M')


def ours(sign):
    """True if this sign is a part of a word."""
    return sign.isalnum() or unicodedata.category(sign)[0]=='M'


def bare(text,keep=''):
    """The words of a text without signs, in small letters."""
    text=unicodedata.normalize('NFC',text.casefold()).translate(JOINERS)
    words=''.join(c if ours(c) or c in keep else ' ' for c in text).split()
    return [word for word in words if any(c.isalnum() or c in keep for c in word)]


def language(name,code):
    """True if this can be the name and the code of a language."""
    return isinstance(name,str) and isinstance(code,str) and bool(NAME.fullmatch(name) and CODE.fullmatch(code))


def edges(word):
    """What stands before and after a word, such as quotes and a full stop."""
    inner=[n for n,c in enumerate(word) if ours(c)]
    return (word[:inner[0]],word[inner[-1]+1:]) if inner else (word,'')


def merged(words,numbers):
    """The spoken words as viewers read them: a number is one word in digits, for as long as it is spoken.
    words are dict(w,at,end) and numbers are dict(said,shown)."""
    known=sorted(((bare(n['said']),n['shown']) for n in numbers),key=lambda n:-len(n[0]))
    parts,found,at=[bare(p['w']) for p in words],[],0
    while at<len(words):
        after,read=at+1,words[at]
        for said,digits in known:
            end,heard=at,[]
            while end<len(words) and len(heard)<len(said):
                heard+=parts[end]
                end+=1
            if said and heard==said:
                after,read=end,dict(w=edges(words[at]['w'])[0]+digits+edges(words[end-1]['w'])[1],at=words[at]['at'],end=words[end-1]['end'])
                break
        found.append(read)
        at=after
    return found
