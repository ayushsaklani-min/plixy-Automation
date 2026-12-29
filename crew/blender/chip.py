"""A circuit board. Light runs into the chip and at the moment a word lights up on it."""
import math
import random
from look import AMBER

PINS,PITCH,HALF=15,.15,1.28


def between(a,b,share):
    return tuple(x+(y-x)*share for x,y in zip(a,b))


def build(stage,filled):
    luck=random.Random(4)
    moment,end=stage.moment,stage.seconds
    board=stage.material('board',(.006,.022,.023),0,.62,bump=(60,.12))
    copper=stage.material('copper',(.10,.17,.15),.55,.38)
    gold=stage.material('gold',(.75,.48,.20),1,.28)
    black=stage.material('black',(.012,.012,.014),0,.42,bump=(220,.25))
    steel=stage.material('steel',(.34,.36,.40),1,.33,bump=(140,.05))
    tin=stage.material('tin',(.55,.57,.6),1,.35)
    brown=stage.material('brown',(.13,.07,.035),0,.5)
    pulse=stage.material('pulse',(0,0,0),0,.5,AMBER,3.2)
    word=stage.material('word',(.05,.05,.055),.6,.4,AMBER,0)
    stage.floor(60,board)

    # Tracks from every side, and light that runs along them into the chip
    middle,tracks=(PINS-1)/2,[]
    for side in range(4):
        angle=side*math.pi/2
        def turn(along,off):return along*math.cos(angle)-off*math.sin(angle),along*math.sin(angle)+off*math.cos(angle)
        for pin in range(PINS):
            off=(pin-middle)*PITCH
            wide,bend,far=off*2.3,1.75+(middle-abs(pin-middle))*.24,luck.uniform(8,15)
            path=[turn(HALF+.02,off),turn(bend,off),turn(bend+abs(wide-off),wide),turn(far,wide)]
            tracks.append(path)
            stage.box((.24,.075,.05),(*turn(HALF+.08,off),.035),gold,.01,angle)
            stage.ring(.075,.028,(*path[-1],.015),gold)
            count=max(1,round(moment/2.6)) if side==3 else 1
            runs=[(luck.uniform(-1.2,max(0,moment-1.5)),luck.uniform(1.5,2.3)) for _ in range(count)]
            if side==3:
                runs.append((luck.uniform(-1.6,-.4),luck.uniform(1.5,2.3)))    # Something already moves in the first picture.
            runs.append((moment-1.35+luck.uniform(-.12,.12),1.3))    # All of them arrive together, just before the moment.
            for start,lasts in runs:
                light=stage.lines([path[::-1]],pulse,.027,.018)
                light.bevel_factor_mapping_start=light.bevel_factor_mapping_end='SPLINE'
                stage.keys(light,'bevel_factor_end',[(start,0),(start+lasts,1)])
                stage.keys(light,'bevel_factor_start',[(start+.16,0),(start+lasts+.16,1)])
    stage.lines(tracks,copper,.022,.012)

    # The chip and its word
    stage.box((2.62,2.62,.20),(0,0,.13),black,.03)
    stage.box((2.10,2.10,.12),(0,0,.28),steel,.05)
    stage.cylinder(.05,.01,(-.88,-.88,.342),black)
    shown=stage.text(filled['words'],(0,.02,.343),word,.50,1.75)
    stage.keys(shown,'hide_render',[(-1,True),(moment-.1,False)])
    strength=word.node_tree.nodes['Principled BSDF'].inputs['Emission Strength']
    lamp=stage.glow((0,-.1,.95))
    beat=[(-1,0),(moment-.1,0),(moment+.22,1),(moment+.6,.62),(moment+.95,.6),(moment+1.1,.95),(moment+1.5,.55),(moment+2,.55),(moment+2.15,.95),(moment+2.55,.55),(moment+3.05,.5)]
    stage.keys(strength,'default_value',[(second,3.4*value) for second,value in beat])
    stage.keys(lamp,'energy',[(second,26*value) for second,value in beat])

    # Parts in the corners between the tracks
    taken=[]
    for _ in range(900):
        x,y=luck.uniform(-9,9),luck.uniform(-9,9)
        if min(abs(x),abs(y))<2.85 or any(math.hypot(x-p,y-q)<r for p,q,r in taken):
            continue
        angle,kind=luck.choice((0,math.pi/2)),luck.random()
        def near(along,off):return x+along*math.cos(angle)-off*math.sin(angle),y+along*math.sin(angle)+off*math.cos(angle)
        if kind<.62:
            stage.box((.34,.19,.15),(x,y,.075),luck.choice((brown,black)),.012,angle)
            for along in (-.17,.17):
                stage.box((.09,.2,.16),(*near(along,0),.08),tin,.012,angle)
            taken.append((x,y,.55))
        elif kind<.82:
            stage.box((.95,.6,.22),(x,y,.12),black,.02,angle)
            for leg in range(5):
                for off in (-.36,.36):
                    stage.box((.07,.16,.05),(*near((leg-2)*.19,off),.03),tin,.008,angle)
            taken.append((x,y,1.1))
        else:
            stage.cylinder(.3,.6,(x,y,.3),steel,.04)
            taken.append((x,y,.85))

    stage.light(filled['light'])
    early=1-min(1,moment/4)    # A short lead starts closer, so the camera never races.
    if filled['camera']=='fly_in':
        low,near_,over,last=((1.5,-9.6,.62),(.5,-4.6,.15),(4.6,)),((.9,-6.9,1.35),(.1,-1.9,.15),(5.0,)),((0,-4.0,4.5),(0,-.62,.2),(5.45,)),((0,-3.35,4.35),(0,-.55,.2),(5.1,))
        first=[between(a,b,early) for a,b in zip(low,near_)]
        steps=[(0,first),(moment*.41,near_),(moment*.94,over),(max(end,moment+1.5),last)]
    elif filled['camera']=='above':
        steps=[(0,((.5,-3.2,7.6),(.2,-.5,.2),(8.0,))),(moment,((0,-2.6,5.6),(0,-.45,.2),(5.7,))),(max(end,moment+1.5),((0,-2.3,5.0),(0,-.4,.2),(5.1,)))]
    else:
        steps=[(share*max(end,moment+1.5),((6*math.sin(a),-6*math.cos(a),height),(0,-.45,.2),(math.hypot(6,height)-.4,)))
               for share,a,height in ((0,-.75,2.6),(.5,-.38,3.5),(1,-.05,4.2))]
    stage.camera([(second,place,to,sharp[0]) for second,(place,to,sharp) in steps])
