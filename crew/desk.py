"""The front desk in Telegram. It sends the saved messages, and turns taps and texts of the owner into decisions."""
from crew import rules,schedule
from crew.store import IDEAS,TITLE_LIMIT
from crew.telegram import Refused,Sound,Tap

LABEL=dict(approve='✅ Approve',change='✏️ Change',reject='❌ Reject',words='📝 Change words',sure_approve='Yes, approve',
           sure_reject='Yes, drop it',retry='🔁 Try again',close='❌ Drop it',sure_close='Yes, drop it')
HELP=('Just write to me normally, like "Idea 6 is good, go ahead" or "make the ending darker".\n\n/today shows what is waiting for you\n/ideas asks Scout for new ideas\n/idea and your own idea or a link makes a card\n/card 12 shows one card and its buttons\n/pause stops work, /resume restarts it\n'
      '/test starts a practice card\n/unpair disconnects this phone\n\nTo change something, tap Change and reply to my question.')
SHOWN=10
FREE=dict(today='/today',status='/today',help='/help',pause='/pause',resume='/resume')|{'instinct off':'/instinct off','instinct on':'/instinct on'}    # Understood without a request.
LONGEST=2000


def title(card):
    return f"{rules.label(card['id'])} · {card['title']}"


def when(card):
    return f" · {schedule.spoken(card['slot'])}" if card['slot'] else ''


class Desk:
    def __init__(self,store,telegram,unpair):
        self.store=store
        self.telegram=telegram
        self.unpair=unpair

    # To the owner

    def render(self,row):
        """Everything needed to send one saved message."""
        card,version=row['card'],row['version']
        message=dict(buttons=[(LABEL.get(action) or 'Move '+rules.label(action.split(':')[1]),code) for action,code in row['buttons']])
        if row['kind']=='review':
            lines=[f"{title(card)}\n{rules.NAME[version['kind']].capitalize()} v{version['number']} needs your OK",version['body']]
            if left:=self.time_left(card):
                lines.append(left)
            return dict(message,text='\n\n'.join(lines),video=version['preview'])
        if row['kind']=='look':
            return dict(message,text=f"{title(card)}\n{rules.NAME[version['kind']].capitalize()} v{version['number']}, only to look at\n\n{version['body']}",video=version['preview'])
        if row['kind']=='ask':
            asked=f"What should change in {rules.NAME[version['kind']]} v{version['number']}? Reply to this message."
            if row['text']=='words':
                asked=('What should the words say instead? Reply to this message.\n\nWriter makes a new script for you to approve, then Maker makes a new video.'
                       +('' if card['practice'] else ' That uses 2 or more Plus requests.'))
            elif version['kind']=='video' and not card['practice']:
                asked+=('\n\nThis is for pictures, cards, speed, captions and sound, and uses 1 Plus request. '
                        'Scenes you do not mention stay as they are. For other words, tap Change words instead.')
            return dict(message,prompt=True,text=f'{title(card)}\n{asked}')
        if row['kind']=='confirm':
            if row['text'] in ('close','reject'):
                busy=next((rules.WORKER[kind] for kind,state in rules.WORKING.items() if state==card['state']),None)
                more='' if not busy else ' The finished video will not be posted.' if self.store.made(card) else f' {busy} stops working on it.'
                return dict(message,text=f'{title(card)}\nDrop this idea?{more} You can bring it back later by asking for it.')
            end='This is practice, so nothing will be posted.' if card['practice'] else 'This is the last step before it goes public.'
            return dict(message,text=f'{title(card)}\nApprove this post plan? {end}')
        if row['kind']=='swap':
            planned='\n'.join(title(c)+when(c) for c in row['planned'])
            return dict(message,text=f'{title(card)}\nThis week is full. Which card should move to a later week? It keeps its work.\n\n{planned}\n\n'
                        'Leave this alone and the new idea waits for a free slot.')
        if row['kind']=='stuck':
            if (card['reason'] or '').startswith('Scout asks: '):
                return dict(message,text=f"{title(card)}\n{card['reason']}\n\nJust write your answer.")
            cost='' if card['practice'] else ' Trying again can use 1 or more Plus requests.'
            return dict(message,text=f"{title(card)}\nThis card is stuck.\nReason: {card['reason']}\n\nTap Try again, or just write what should be different.{cost}")
        return dict(message,text=row['text'])

    def time_left(self,card):
        if not card['deadline']:
            return ''
        hours=max(0,int((card['deadline']-self.store.clock())//3600))
        return f'Expires in about {hours} h' if hours else 'Expires within the hour'

    def flush(self):
        """Send waiting messages in order. Offline stops here and nothing is lost."""
        while row:=self.store.next_message():
            try:
                number=self.telegram.send(**self.render(row))
            except (Refused,OSError) as problem:
                self.store.unsendable(row['id'],str(problem) if isinstance(problem,Refused) else 'The phone copy is missing')
                continue
            self.store.sent(row['id'],number)
        for number in self.store.spent_messages():
            self.telegram.clear(number)
            self.store.closed(number)
        if self.store.talking():
            self.telegram.typing()

    def delay(self):
        return self.store.delay()

    def today(self):
        name=lambda c:title(c)+(f' · part {part}' if (part:=self.store.part_of(c['id'])) else '')
        cards=self.store.rows("SELECT * FROM cards ORDER BY state='stuck',id")    # What needs a decision comes first.
        waiting=[name(c)+' · '+(c['reason'] if (c['reason'] or '').startswith('Scout asks: ') else f"stuck: {c['reason']}" if c['state']=='stuck' else c['state'].removesuffix('_review').replace('post','post plan'))
                 for c in cards if c['state']=='stuck' or c['state'] in rules.REVIEW.values()]
        working=[name(c)+' · '+self.store.now(c)+when(c) for c in cards if c['state'] in rules.WORKING.values() and not self.store.made(c)]
        if batch:=self.store.batch():
            working.insert(0,'Scout is looking for new ideas' if batch=='running' or not self.delay() else 'New ideas are waiting to start.'+self.delay())
        coming=[name(c)+' · '+('waiting for a slot' if c['state']=='backlog' else ('the video is finished' if self.store.made(c) else c['state'])+when(c))
                for c in cards if c['state'] in ('backlog','scheduled') or self.store.made(c)]
        parts=['Paused. Send /resume to restart work.'] if self.store.paused() else []
        for heading,lines in (('Waiting for you',waiting),('In progress',working),('Coming up',coming)):
            if lines:
                more=[f'and {len(lines)-SHOWN} more'] if len(lines)>SHOWN else []
                parts.append('\n'.join([heading,*lines[:SHOWN],*more]))
        if not (waiting or working or coming):
            parts.append('Nothing is waiting. Send /ideas for new ideas.')
        elif waiting:
            parts.append('Send /card with its number to get the buttons again.')
        parts.append(f'Plus requests this week: {self.store.spent()}')
        return '\n\n'.join(parts)

    def about(self,number):
        card=self.store.card(number)
        if not card:
            return f'There is no {rules.label(number)}.'
        past=self.store.rows('''SELECT kind,number,action,note,who FROM decisions JOIN versions ON versions.id=decisions.version
            WHERE card=? ORDER BY decisions.id DESC LIMIT ?''',number,SHOWN)
        word=dict(approve='approved',change='sent back',words='sent to Writer',reject='rejected')
        lines=[f"{rules.NAME[p['kind']].capitalize()} v{p['number']} {word[p['action']]}"+(f" by {p['who']}" if p['who'] else '')+(f": {p['note'][:200]}" if p['note'] else '')
               for p in reversed(past)]
        status=self.store.now(card)+when(card) if card['state'] in rules.WORKING.values() else card['state'].replace('_',' ')
        video=self.store.latest(number,'video')
        shown=[f"{p['scene']}. {p['library']}, {p['maker']}: {p['page']}" for p in self.store.pictures(video['id'])] if video else []
        if shown:
            shown=[f"\nPictures in video v{video['number']}, by scene",*shown]
        return '\n'.join([title(card),'Now: '+status,*lines,*shown])

    # From the owner

    def handle(self,event):
        """Act on one owner message. Returns False once the owner has unpaired."""
        if isinstance(event,Tap):
            words,clear=self.store.press(event.code)
            self.telegram.answer(event,words)
            if clear and event.message:
                self.telegram.clear(event.message)
                self.store.closed(event.message)
            return True
        if isinstance(event,Sound):
            self.store.sound_came(event.file,event.name,event.size,event.message,rules.number(event.text))
            return True
        if event.reply_to and not event.text.startswith('/'):
            words=self.store.reply(event.reply_to,event.text)
            if words:
                self.store.say(words)
                return True
        parts=event.text.split()
        command=parts[0].lower().split('@')[0] if parts else ''
        if command=='/idea' and rules.number(event.text[len(parts[0]):]):
            command='/card'    # "/idea 6" means Idea 6, not a new idea called 6.
        if parts and not command.startswith('/'):
            command=FREE.get(event.text.lower().rstrip('.!? '))
            if not command:
                if len(event.text)>LONGEST:
                    self.store.say(f'Team: That message is too long for me. Please keep it under {LONGEST:,} characters.')
                else:
                    self.store.hear(event.text,event.message,event.reply_to)
                return True
        if command.startswith('/instinct'):
            on=(command+' '+event.text.lower()).split()[-1].rstrip('.!?')
            if on in ('on','off'):
                self.store.door_open(on=='on')
            else:
                self.store.say('Write "Instinct on" or "Instinct off".')
            return True
        if command=='/unpair':
            self.unpair()
            self.telegram.goodbye('Disconnected. Start the team on the laptop to pair again.')
            return False
        if command=='/test':
            number=self.store.new_card('Practice card',series='Practice',practice=True)
            self.store.say(f'{rules.label(number)} started. '+('Work is paused, so it starts after /resume.' if self.store.paused() else 'The first step is on its way.'))
        elif command=='/ideas':
            delay=self.delay()
            self.store.say(('Asked Scout for new ideas.'+delay if delay else
                            'Scout is looking. This takes a few minutes and uses 1 Plus request.') if self.store.want_ideas()
                           else f'Scout is already looking, or {IDEAS} ideas are still waiting for you. Send /today to see them.')
        elif command=='/idea':
            note=event.text[len(parts[0]):].strip()
            if 1<=len(note)<=1000:
                number=self.store.new_card(' '.join(note.split())[:TITLE_LIMIT],note=note)
                delay=self.delay()
                self.store.say(f'{rules.label(number)} '+('saved.'+delay if delay else 'started. Scout is looking for sources. This uses about 4 Plus requests.'))
            else:
                self.store.say('Write your idea after /idea, up to 1,000 characters. A link helps, like /idea https://example.com/story')
        elif command in ('/pause','/resume'):
            self.store.pause(command=='/pause')
            self.store.say('Paused. You can still approve things, and work restarts with /resume.' if command=='/pause' else 'Working again.')
        elif command=='/card':
            number=rules.number(event.text[len(parts[0]):])
            self.store.say(self.about(number) if number else 'Send /card with a number, like /card 12.')
            if number:
                self.store.show(number)
        elif command in ('/help','/start'):
            self.store.say(HELP)
        else:
            self.store.say(self.today())
        return True
