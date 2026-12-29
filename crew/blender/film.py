"""Runs inside Blender: films worlds that are written down as numbers. It reads only plain numbers and pictures, never code."""
import json
import math
import os
from pathlib import Path
import sys

import bpy
from mathutils import Matrix,Vector
import numpy

paper=Path(sys.argv[-1])
request=json.loads(paper.read_text('utf8'))
folder,rate=Path(request['folder']),request['rate']
world=json.loads((folder/'world.json').read_text('utf8'))
bpy.ops.wm.read_factory_settings(use_empty=True)
scene=bpy.context.scene
JUMP=.25    # A thing that moves further than this share of its distance in one frame was put elsewhere: no blur.


def wanted():
    """False when nobody waits for these pictures any more."""
    try:
        return json.loads(paper.read_text('utf8'))['token']==request['token']
    except (OSError,ValueError,KeyError):
        return False


def quality():
    render=scene.render
    render.engine='BLENDER_EEVEE'
    render.resolution_x,render.resolution_y,render.resolution_percentage=1080,1920,request['percent']
    render.fps,render.use_motion_blur,render.motion_blur_shutter=rate,request['blur'],.5
    eevee=scene.eevee
    eevee.taa_render_samples=24
    eevee.use_raytracing=True
    eevee.ray_tracing_options.resolution_scale='2'
    scene.view_settings.view_transform='Khronos PBR Neutral'    # Keeps the colours of the design, also in bright light.


class Nodes:
    """Short words for building a node tree."""
    def __init__(self,tree):
        self.tree=tree
        tree.nodes.clear()

    def add(self,kind,**inputs):
        node=self.tree.nodes.new(kind)
        for name,value in inputs.items():
            self.set(node,name.replace('_',' '),value)
        return node

    def set(self,node,name,value):
        slot=node.inputs[int(name)] if name.strip().isdigit() else node.inputs[name]
        if isinstance(value,bpy.types.NodeSocket):
            self.tree.links.new(value,slot)
        else:
            slot.default_value=value

    def math(self,what,a,b=0):
        node=self.tree.nodes.new('ShaderNodeMath')
        node.operation=what
        self.set(node,'0',a)
        self.set(node,'1',b)
        return node.outputs[0]


meshes,pictures,materials,props={},{},{},request['props']


def mesh(name):
    """A shape from its numbers. Corners that lie together become one, so that light runs softly over it."""
    if name not in meshes:
        data=numpy.fromfile(folder/f'shape-{name}.bin','<f4').reshape(-1,8)
        places,back=numpy.unique(numpy.round(data[:,:3],5),axis=0,return_inverse=True)
        back=back.reshape(-1,3)
        good=(back[:,0]!=back[:,1])&(back[:,1]!=back[:,2])&(back[:,0]!=back[:,2])
        corners=numpy.repeat(good,3)
        made=bpy.data.meshes.new(name)
        made.from_pydata(places.tolist(),[],back[good].tolist())
        if made.polygons:
            layer=made.uv_layers.new()
            layer.data.foreach_set('uv',data[corners,6:8].ravel())
            made.shade_smooth()
            made.normals_split_custom_set(data[corners,3:6].tolist())
        made.materials.append(None)
        meshes[name]=made
    return meshes[name]


def picture(name):
    if name not in pictures:
        pictures[name]=bpy.data.images.load(str(folder/f'picture-{name}.png'))
    return pictures[name]


def surface(n,main,thing,info):
    """A real material from its pictures: colour, how rough and how high each point is. Returns where it has holes."""
    box='metres' in info    # A material for shapes that Maker built is laid on from all sides.
    coords=n.add('ShaderNodeTexCoord').outputs['Object' if box else 'UV']
    if box:
        size=[max(1e-3,math.hypot(*thing['m'][k*4:k*4+3])) for k in range(3)]
        coords=n.add('ShaderNodeMapping',Vector=coords,Scale=[round(s/thing['tile'],2) for s in size]).outputs[0]
    def image(key,plain=False):
        path=info[key]
        if path not in pictures:
            pictures[path]=bpy.data.images.load(path)
            if plain:
                pictures[path].colorspace_settings.name='Non-Color'
        node=n.add('ShaderNodeTexImage',Vector=coords)
        node.image=pictures[path]
        if box:
            node.projection,node.projection_blend='BOX',.25
        return node
    holes=None
    if 'color' in info:
        seen=image('color')
        tint=n.add('ShaderNodeVectorMath',**{'0':seen.outputs['Color'],'1':thing['color']})
        tint.operation='MULTIPLY'
        n.set(main,'Base Color',tint.outputs[0])
        if thing['glow']:
            n.set(main,'Emission Color',tint.outputs[0])
        holes=seen.outputs['Alpha'] if info.get('holes') else None
    if 'arm' in info:
        parts=n.add('ShaderNodeSeparateColor',Color=image('arm',True).outputs['Color'])
        n.set(main,'Roughness',n.math('MULTIPLY',parts.outputs[1],info['coarse']))
        n.set(main,'Metallic',n.math('MULTIPLY',parts.outputs[2],info['metal']))
    elif 'coarse' in info:
        n.set(main,'Roughness',info['coarse'])
        n.set(main,'Metallic',info['metal'])
    if 'rough' in info:
        n.set(main,'Roughness',image('rough',True).outputs['Color'])
    if 'normal' in info:
        n.set(main,'Normal',n.add('ShaderNodeNormalMap',Color=image('normal',True).outputs['Color']).outputs[0])
    if 'height' in info:
        n.set(main,'Normal',n.add('ShaderNodeBump',Height=image('height',True).outputs['Color'],Strength=.6,Distance=.03*thing['tile']).outputs[0])
    return holes


def material(thing,light):
    """How a thing looks. The same look is made once."""
    clear=thing['alpha']<1 or thing['soft']
    size=[round(math.hypot(*thing['m'][k*4:k*4+3]),2) for k in range(3)] if 'metres' in props.get(thing['stuff'],{}) else 0
    key=json.dumps([size]+[thing[k] for k in ('stuff','tile','color','shine','metal','glow','rough','alpha','glass','cloth','soft','picture')]+[light['fog'],light['far']])
    if key in materials:
        return materials[key]
    made=bpy.data.materials.new('look')
    made.use_nodes=True
    n=Nodes(made.node_tree)
    colour,solid=(*thing['color'],1),thing['alpha']
    if thing['picture']:
        image=n.add('ShaderNodeTexImage')
        image.image,image.extension=picture(thing['picture']),'EXTEND'
        colour=image.outputs['Color']
        solid=n.math('MULTIPLY',image.outputs['Alpha'],thing['alpha'])
        if not clear:
            solid=n.math('GREATER_THAN',image.outputs['Alpha'],.5)
    main=n.add('ShaderNodeBsdfPrincipled',Base_Color=colour,Metallic=thing['metal'],Roughness=max(.04,(1-thing['shine'])*.92),Emission_Color=colour,Emission_Strength=thing['glow'])
    if thing['stuff'] and (holes:=surface(n,main,thing,props[thing['stuff']])) is not None:
        solid=n.math('MULTIPLY',n.math('GREATER_THAN',holes,.5),thing['alpha'])
    if thing['glass']:
        for name,value in (('Transmission Weight',thing['glass']),('IOR',1.45),('Roughness',max(.02,(1-thing['shine'])*.3))):
            n.set(main,name,value)
        made.use_raytrace_refraction,made.thickness_mode=True,'SLAB'
    if thing['cloth']:
        n.set(main,'Sheen Weight',thing['cloth'])
        n.set(main,'Roughness',.95)
    if (thing['rough'] or thing['cloth']) and not thing['stuff']:
        place=n.add('ShaderNodeTexCoord').outputs['Object']
        grain=n.add('ShaderNodeTexNoise',Vector=place,Scale=160. if thing['cloth'] else 9.,Detail=5.)
        n.set(main,'Normal',n.add('ShaderNodeBump',Height=grain.outputs[0],Strength=min(1,.55*max(thing['rough'],thing['cloth'])),Distance=.004 if thing['cloth'] else .05).outputs[0])
    out=main.outputs[0]
    if light['far']:    # Fog, the same as in the preview.
        away=n.add('ShaderNodeCameraData').outputs['View Distance']
        thick=n.math('SUBTRACT',1,n.math('EXPONENT',n.math('MULTIPLY',n.math('POWER',n.math('DIVIDE',away,light['far']),2),-1)))
        out=n.add('ShaderNodeMixShader',**{'0':thick,'1':out,'2':n.add('ShaderNodeEmission',Color=(*light['fog'],1),Strength=1).outputs[0]}).outputs[0]
    if thing['picture'] or clear or not isinstance(solid,(int,float)):
        out=n.add('ShaderNodeMixShader',**{'0':solid,'1':n.add('ShaderNodeBsdfTransparent').outputs[0],'2':out}).outputs[0]
    made.surface_render_method='BLENDED' if clear else 'DITHERED'
    n.add('ShaderNodeOutputMaterial',Surface=out)
    materials[key]=made
    return made


class Film:
    """The world of one place in the scene. A second world in the same moment gets its own."""
    def __init__(self,which):
        self.shots=[some[which] if len(some)>which else None for some in world]
        self.home=bpy.data.collections.new(f'world {which}')
        scene.collection.children.link(self.home)
        self.things={}
        self.camera=self.put('camera',bpy.data.cameras.new('camera'))
        self.camera.data.sensor_fit='VERTICAL'
        self.sun=self.put('sun',bpy.data.lights.new('sun','SUN'))
        self.lamps=[self.put('lamp',bpy.data.lights.new('lamp','POINT')) for _ in range(4)]
        self.sky=bpy.data.worlds.new('sky')
        self.sky.use_nodes=True
        n=Nodes(self.sky.node_tree)
        up=n.add('ShaderNodeSeparateXYZ',Vector=n.add('ShaderNodeTexCoord').outputs['Generated']).outputs[1]    # y is up.
        step=n.add('ShaderNodeMapRange',Value=up,From_Min=-.35,From_Max=.5)
        step.interpolation_type='SMOOTHSTEP'
        self.blend=n.add('ShaderNodeMix',**{'0':step.outputs[0]})
        self.blend.data_type='RGBA'
        n.set(self.blend,'0',step.outputs[0])
        self.day=n.add('ShaderNodeBackground',Color=self.blend.outputs[2])
        self.behind=n.add('ShaderNodeBackground')
        place=next((shot['light']['place'] for shot in self.shots if shot and shot['light']['place']),'')
        if place:    # The light of a real place. In its picture z is up, here it is y.
            way=n.add('ShaderNodeSeparateXYZ',Vector=n.add('ShaderNodeTexCoord').outputs['Generated'])
            stand=n.add('ShaderNodeCombineXYZ',**{'0':way.outputs[0],'1':n.math('MULTIPLY',way.outputs[2],-1),'2':way.outputs[1]})
            self.spin=n.add('ShaderNodeMapping',Vector=stand.outputs[0])
            around=n.add('ShaderNodeTexEnvironment',Vector=self.spin.outputs[0])
            around.image=bpy.data.images.load(props[place]['light'])
            n.set(self.day,'Color',around.outputs[0])
            if any(shot and shot['light']['seen'] for shot in self.shots):
                n.set(self.behind,'Color',around.outputs[0])
        self.place=place
        seen=n.add('ShaderNodeLightPath').outputs['Is Camera Ray']
        n.add('ShaderNodeOutputWorld',Surface=n.add('ShaderNodeMixShader',**{'0':seen,'1':self.day.outputs[0],'2':self.behind.outputs[0]}).outputs[0])
        if request['blur']:
            self.moves()

    def put(self,name,data):
        made=bpy.data.objects.new(name,data)
        made.rotation_mode='QUATERNION'
        self.home.objects.link(made)
        return made

    @staticmethod
    def key(thing):
        return thing['path']

    def eye(self,shot):
        eye,to=Vector(shot['eye']),Vector(shot['to'])
        z=(eye-to).normalized()
        up=Vector((0,0,-1)) if abs(z.y)>.999 else Vector((0,1,0))
        x0=up.cross(z).normalized()
        y0=z.cross(x0)
        x=x0*math.cos(shot['roll'])+y0*math.sin(shot['roll'])
        return Matrix((x,z.cross(x),z)).transposed().to_4x4(),eye

    @staticmethod
    def placed(m):
        return Matrix([m[row::4] for row in range(4)])

    def thing(self,key):
        if key not in self.things:
            self.things[key]=self.put('thing',bpy.data.meshes.new('nothing'))
        return self.things[key]

    def moves(self):
        """The paths of camera and things, so that fast movement is blurred like in a real film."""
        ways={}
        for n,shot in enumerate(self.shots):
            if shot:
                turn,eye=self.eye(shot)
                ways.setdefault('camera',[]).append((n,(eye,turn.to_quaternion(),Vector((1,1,1)))))
                for thing in shot['things']:
                    ways.setdefault(self.key(thing),[]).append((n,self.placed(thing['m']).decompose()))
        for key,steps in ways.items():
            if len(steps)<2:
                continue
            target=self.camera if key=='camera' else self.thing(key)
            values,last=[],None
            for _,(place,turn,size) in steps:
                if last and turn.dot(last)<0:
                    turn=-turn
                last=turn
                values.append([*place,*turn,*size])
            values=numpy.array(values)
            frames=numpy.array([n for n,_ in steps],float)
            if numpy.ptp(values,0).max()<1e-6:
                continue
            action=bpy.data.actions.new('way')
            target.animation_data_create().action=action
            eyes=numpy.array([self.shots[int(n)]['eye'] for n in frames])
            far=numpy.linalg.norm(values[:,:3]-eyes,axis=1)+.5 if key!='camera' else numpy.full(len(frames),4.)
            jumps=numpy.linalg.norm(numpy.diff(values[:,:3],axis=0),axis=1)>JUMP*far[1:]
            column=0
            for path,count in (('location',3),('rotation_quaternion',4),('scale',3)):
                for index in range(count):
                    curve=action.fcurve_ensure_for_datablock(target,path,index=index)
                    curve.keyframe_points.add(len(frames))
                    curve.keyframe_points.foreach_set('co',numpy.column_stack([frames,values[:,column]]).ravel())
                    curve.keyframe_points.foreach_set('interpolation',[0 if jump else 1 for jump in [*jumps,False]])    # Constant or linear
                    curve.update()
                    column+=1

    def show(self,n):
        """Everything as it is in this frame."""
        shot=self.shots[n]
        light=shot['light']
        turn,eye=self.eye(shot)
        lens,distance=self.camera.data,(eye-Vector(shot['to'])).length
        self.stand(self.camera,Matrix.Translation(eye)@turn)
        lens.angle=math.radians(shot['wide'])
        lens.clip_start,lens.clip_end=max(.02,distance*.02),max(80,distance*12)
        lens.dof.use_dof=bool(shot['blur'])
        if shot['blur']:
            lens.dof.focus_distance=max(.05,(turn.to_3x3().inverted()@(eye-Vector(shot['focus'] or shot['to']))).z)
            lens.dof.aperture_fstop=max(.02,.35/shot['blur']/max(1,distance/3))
        sun=self.sun.data
        sun.color,sun.energy=light['sunColor'],math.pi*1.15*light['bright']
        sun.angle,sun.use_shadow=min(1.2,.05*light['soft']),light['shadow']
        self.stand(self.sun,Vector(light['sun'] if any(light['sun']) else (0,1,0)).to_track_quat('Z','Y').to_matrix().to_4x4())
        for lamp,row in zip(self.lamps,[*light['lamps'],*[None]*4]):
            lamp.hide_render=not row or not row['power']
            if row:
                lamp.data.color,lamp.data.energy,lamp.data.shadow_soft_size=row['color'],39.5*row['power'],.12
                self.stand(lamp,Matrix.Translation(row['at']))
        for slot,name in ((6,'ground'),(7,'sky')):
            self.blend.inputs[slot].default_value=(*light[name],1)
        self.day.inputs[1].default_value=light['ambient']*(1 if self.place else .6)
        if self.place:
            self.spin.inputs['Rotation'].default_value=(0,0,light['spin'])
        if light['seen']:
            self.behind.inputs[1].default_value=light['ambient']
        else:
            self.behind.inputs[0].default_value=(*(light['back'] or (0,0,0)),1)
        there=set()
        for thing in shot['things']:
            key=self.key(thing)
            made=self.thing(key)
            there.add(key)
            shape=mesh(thing['shape'])
            if made.data!=shape:
                made.data=shape
            made.material_slots[0].link='OBJECT'
            made.material_slots[0].material=material(thing,light)
            made.hide_render=thing['alpha']<=0
            made.visible_shadow=thing['shadow'] and thing['glow']<1 and thing['alpha']>=.6 and not thing['glass']
            self.stand(made,self.placed(thing['m']))
        for key,made in self.things.items():
            if key not in there:
                made.hide_render=True

    @staticmethod
    def stand(made,place):
        if not (made.animation_data and made.animation_data.action):
            made.matrix_world=place


quality()
films=[Film(which) for which in range(max((len(some) for some in world),default=0))]
used={}
for n,some in enumerate(world):
    for shot in some:
        for thing in shot['things']:
            used[thing['shape']]=n    # The last frame that needs it.
for n,which,path in request['todo']:
    if not wanted():
        break
    film=films[which]
    for other in films:
        other.home.hide_render=other is not film
    film.show(n)
    scene.world,scene.camera=film.sky,film.camera
    scene.frame_set(n)
    see=path.endswith('png')
    scene.render.film_transparent=see
    settings=scene.render.image_settings
    settings.file_format=('PNG' if see else 'JPEG')
    settings.color_mode='RGBA' if see else 'RGB'
    settings.compression,settings.quality=15,95
    part=f'{path}.{request["token"]}{path[-4:]}'
    scene.render.filepath=part
    bpy.ops.render.render(write_still=True)
    os.replace(part,path)    # A picture is there completely or not at all.
    for name in [name for name in meshes if used.get(name,0)<n]:    # Water has a new shape in every frame.
        old=meshes.pop(name)
        for one in films:
            for made in one.things.values():
                if made.data==old:
                    made.data=bpy.data.meshes.new('nothing')
        bpy.data.meshes.remove(old)
