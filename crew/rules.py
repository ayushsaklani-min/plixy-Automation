"""Which moves a card may make. No files, network or clock in here."""
import re

KINDS=('idea','script','video','post')
WORKING=dict(idea='thinking',script='writing',video='making',post='planning')
REVIEW={kind:kind+'_review' for kind in KINDS}
STEP={state:n for table in (WORKING,REVIEW) for n,state in enumerate(table.values())}
WORKER=dict(idea='Scout',script='Writer',video='Maker',post='Publisher')
NAME=dict(idea='idea',script='script',video='video',post='post plan')
CLOSED=('rejected','expired','done')
AFTER_APPROVAL=('scheduled','live')
STATES=(*STEP,'backlog','stuck',*AFTER_APPROVAL,*CLOSED)
CHOICES={kind:('approve','change','reject') for kind in KINDS}|dict(video=('approve','change','words','reject'))
MANAGER='Instinct'    # Another assistant of the owner, who may decide like the owner.
DECISIONS=('approve','start','change','words','reject')
DONE=dict(approve='approved',change='asked for changes in',words='asked for other words in',reject='dropped')
RATE=2.4          # Words the voice speaks in a second.
SHORT,LONG=15,120    # Seconds a video may take. More pictures than that do not fit in one request.
NOT_YET=dict.fromkeys(('zh','ja','th','lo','km','my'),'without spaces between words')|dict.fromkeys(('ar','he','fa','ur','ps','sd','yi','ug','dv'),'from right to left')    # Our captions cannot show these.
NEEDS_CONFIRMING=(('post','approve'),*((kind,'reject') for kind in KINDS))
MADE='the video is finished and approved, so nobody is working on it. It can still be changed until it is posted'
UNREAD=("I can't watch a video from a link yet",'I could not read that link','That link is too long')    # How Scout begins when a link of the owner does not work.
LINK=re.compile(r'(?i)(?:https?://|\bwww\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}/\S+')


def minutes(seconds):
    """80 as "1:20"."""
    return f'{seconds//60}:{seconds%60:02}'


def refused(name,code):
    """Why there can be no video in this language yet, or nothing."""
    return f'I cannot make videos in {name} yet, because it is written {NOT_YET[code]}, and our captions cannot show that.' if code in NOT_YET else ''


def label(number,kind='',version=0):
    """How the owner sees a card: "Idea 6", "Idea 6 v1" for the idea itself, or "Idea 6 script v4"."""
    part='' if kind in ('','idea') else ' '+NAME[kind]
    return f'Idea {number}{part}'+(f' v{version}' if version else '')


def number(text):
    """The card number if that is all the text says, such as "Idea 6", "C6" or "6". Otherwise None."""
    match=re.fullmatch(r'(?i)(?:c|card|idea)?\s*#?\s*(\d{1,9})',text.strip())
    return int(match[1]) if match else None


def doing(card,step=None,why=''):
    """What is happening with a card nobody has to decide on yet. step is what the worker is busy with. why is what keeps it from starting."""
    kind=next(k for k,v in WORKING.items() if v==card['state'])
    if why:
        return f'the {NAME[kind]} is waiting to start, because {why}'
    if not step and not card['practice'] and kind=='video':
        return 'the video is waiting for Maker to start'
    return f'{WORKER[kind]} is on the {NAME[kind]}'+(f': {step}' if step else '')


def now(card,step=None,why=''):
    """The same for every card, in words ChatGPT cannot misread."""
    state=card['state']
    if state in WORKING.values():
        return doing(card,step,why)
    kind=next((k for k,v in REVIEW.items() if v==state),None)
    if kind:
        return f"the {NAME[kind]} is waiting for the owner's OK, so nobody is working on it yet"
    return dict(backlog='approved and waiting for a free slot',stuck='stuck until the owner says to try again or what should be different',
                rejected='dropped by the owner, who can bring it back',expired='closed because time ran out, but the owner can bring it back',done='finished').get(state,state)


class Forbidden(ValueError):
    """The card may not make this move."""


def move(state,action,kind,practice=False):
    """Return the next state, or refuse."""
    if kind not in KINDS:
        raise Forbidden(f'Unknown kind {kind}')
    place=KINDS.index(kind)
    if state==REVIEW[kind]:
        if action=='approve':
            if kind=='idea':
                return 'writing' if practice else 'backlog'
            if kind=='post':
                return 'done' if practice else 'scheduled'
            return WORKING[KINDS[place+1]]
        if action=='change':
            return WORKING[kind]
        if action=='words' and kind=='video':
            return WORKING['script']    # Maker may not touch words, so they go back to Writer.
        if action=='reject':
            return 'rejected'
    if state==WORKING[kind]:
        if action=='ready':
            return REVIEW[kind]
        if action=='fail':
            return 'stuck'
    # An approved step can still change while nobody works on the next one, which Store checks.
    if state in ('making','stuck') and (action,kind)==('change','script') or state in ('making','stuck','planning') and (action,kind)==('words','video'):
        return 'writing'
    if state=='planning' and (action,kind)==('posted','post') and not practice:
        return 'done'
    if state=='planning' and (action,kind)==('change','video'):
        return 'making'
    if state=='backlog' and action=='start' and kind=='script':
        return 'writing'
    if state=='stuck' and action=='retry':
        return WORKING[kind]
    # A file changed after the owner saw it, so that step is done again.
    if action=='remake' and state in STEP and (state==REVIEW[kind] or STEP[state]>place):
        return WORKING[kind]
    if action in ('drop','expire') and state in STATES and state not in (*AFTER_APPROVAL,*CLOSED):
        return 'rejected' if action=='drop' else 'expired'
    if state in ('rejected','expired') and action in ('reopen','pick up'):    # Where the owner left it: a finished version, or work that was not done.
        return REVIEW[kind] if action=='reopen' else 'stuck'
    raise Forbidden(f'{action} is not allowed for a {kind} in {state}')


def before(kind):
    """The kind this one is built from, or None for an idea."""
    place=KINDS.index(kind)
    return KINDS[place-1] if place else None
