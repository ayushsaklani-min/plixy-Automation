"""The look all our scenes share: colours, materials, light, camera and quality. Runs inside Blender."""
import math
import os
import bmesh
import bpy
from mathutils import Vector

AMBER=(1,.27,.025)
SERIF='C:/Windows/Fonts/georgiai.ttf'
WORLD=dict(cold=((.012,.02,.03),((.50,.72,1),(.62,.80,1),(1,.86,.72))),warm=((.03,.018,.010),((1,.70,.42),(1,.80,.58),(.62,.76,1))))


class Stage:
    def __init__(self,seconds,moment,rate,percent):
        self.seconds,self.moment,self.rate=seconds,moment,rate
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene=bpy.context.scene
        self.shapes={}
        render=self.scene.render
        render.engine='BLENDER_EEVEE'
        render.resolution_x,render.resolution_y,render.resolution_percentage=1080,1920,percent
        render.fps=rate
        render.use_motion_blur,render.motion_blur_shutter=True,.4
        render.image_settings.file_format,render.image_settings.quality='JPEG',96
        self.scene.eevee.taa_render_samples=16
        self.scene.eevee.use_raytracing=False
        self.scene.view_settings.view_transform='AgX'
        self.scene.view_settings.look='AgX - Medium High Contrast'

    def at(self,second):
        return second*self.rate

    # Materials

    def material(self,name,colour,metal=0,rough=.5,glow=None,strength=0,bump=None):
        made=bpy.data.materials.new(name)
        made.use_nodes=True
        nodes,links=made.node_tree.nodes,made.node_tree.links
        main=nodes['Principled BSDF']
        main.inputs['Base Color'].default_value=(*colour,1)
        main.inputs['Metallic'].default_value,main.inputs['Roughness'].default_value=metal,rough
        if glow:
            main.inputs['Emission Color'].default_value,main.inputs['Emission Strength'].default_value=(*glow,1),strength
        if bump:
            noise,rise=nodes.new('ShaderNodeTexNoise'),nodes.new('ShaderNodeBump')
            noise.inputs['Scale'].default_value,noise.inputs['Detail'].default_value=bump[0],6
            rise.inputs['Strength'].default_value,rise.inputs['Distance'].default_value=bump[1],.02
            links.new(noise.outputs[0],rise.inputs['Height'])
            links.new(rise.outputs[0],main.inputs['Normal'])
        return made

    # Shapes. The same shape is built once and then only placed again, which keeps starting quick.

    def put(self,name,data,place=(0,0,0),turn=0):
        made=bpy.data.objects.new(name,data)
        made.location,made.rotation_euler=place,(0,0,turn)
        self.scene.collection.objects.link(made)
        return made

    def shape(self,key,material,build,bevel=0):
        key=(*key,material.name)
        if key not in self.shapes:
            mesh,form=bpy.data.meshes.new(key[0]),bmesh.new()
            build(form)
            if bevel:
                sharp=[e for e in form.edges if len(e.link_faces)==2 and e.calc_face_angle()>.6]
                bmesh.ops.bevel(form,geom=sharp,offset=bevel,segments=3,profile=.5,affect='EDGES')
            form.to_mesh(mesh)
            form.free()
            mesh.materials.append(material)
            self.shapes[key]=mesh
        return self.shapes[key]

    def box(self,size,place,material,bevel=.02,turn=0):
        def build(form):
            bmesh.ops.create_cube(form,size=1)
            bmesh.ops.scale(form,vec=size,verts=form.verts)
        return self.put('box',self.shape(('box',*size,bevel),material,build,bevel),place,turn)

    def cylinder(self,radius,depth,place,material,bevel=0):
        def build(form):
            bmesh.ops.create_cone(form,cap_ends=True,segments=32,radius1=radius,radius2=radius,depth=depth)
            for face in form.faces:
                face.smooth=len(face.verts)==4
        return self.put('cylinder',self.shape(('cylinder',radius,depth,bevel),material,build,bevel),place)

    def ring(self,radius,width,place,material):
        def build(form):
            points=[[form.verts.new(((radius+width*math.cos(b))*math.cos(a),(radius+width*math.cos(b))*math.sin(a),width*math.sin(b)))
                     for b in (n*math.tau/10 for n in range(10))] for a in (n*math.tau/32 for n in range(32))]
            for i in range(32):
                for j in range(10):
                    form.faces.new((points[i][j],points[(i+1)%32][j],points[(i+1)%32][(j+1)%10],points[i][(j+1)%10])).smooth=True
        return self.put('ring',self.shape(('ring',radius,width),material,build),place)

    def floor(self,size,material):
        def build(form):bmesh.ops.create_grid(form,x_segments=1,y_segments=1,size=size/2)
        return self.put('floor',self.shape(('floor',size),material,build))

    def lines(self,paths,material,width,height):
        """Flat tracks. All paths given together are one object."""
        curve=bpy.data.curves.new('lines','CURVE')
        curve.dimensions,curve.bevel_depth,curve.bevel_resolution='3D',width,2
        for path in paths:
            part=curve.splines.new('POLY')
            part.points.add(len(path)-1)
            for point,(x,y) in zip(part.points,path):
                point.co=(x,y,height,1)
        curve.materials.append(material)
        self.put('lines',curve)
        return curve

    def text(self,words,place,material,size,widest):
        """Words at this size, or smaller if they would be too wide."""
        made=bpy.data.curves.new('text','FONT')
        made.body,made.font=words,bpy.data.fonts.load(SERIF)
        made.size,made.extrude,made.align_x,made.align_y=size,.006,'CENTER','CENTER'
        made.materials.append(material)
        shown=self.put('text',made,place)
        bpy.context.view_layer.update()
        if shown.dimensions.x>widest:
            made.size*=widest/shown.dimensions.x
        return shown

    # Movement, light and camera

    def keys(self,thing,name,steps,straight=False):
        for second,value in steps:
            setattr(thing,name,value)
            thing.keyframe_insert(name,frame=self.at(second))
        if straight:
            self.straighten(thing)

    @staticmethod
    def straighten(thing):
        action=thing.animation_data.action
        for curve in action.layers[0].strips[0].channelbag(thing.animation_data.action_slot).fcurves:
            for key in curve.keyframe_points:
                key.interpolation='LINEAR'

    def lamp(self,place,to,size,energy,colour):
        light=bpy.data.lights.new('area','AREA')
        light.shape,light.size,light.energy,light.color,light.specular_factor='DISK',size,energy,colour,.55
        self.put('area',light,place).rotation_euler=(Vector(to)-Vector(place)).to_track_quat('-Z','Y').to_euler()

    def light(self,name):
        """Three soft lights and a faint sky. The first is the strongest."""
        sky,(main,side,front)=WORLD[name]
        self.lamp((-5,7,5),(0,0,0),5,800,main)
        self.lamp((6,3,4),(0,0,0),3,260,side)
        self.lamp((1,-7,7),(0,-1,0),4,230,front)
        world=bpy.data.worlds.new('sky')
        self.scene.world=world
        world.use_nodes=True
        back=world.node_tree.nodes['Background']
        back.inputs[0].default_value,back.inputs[1].default_value=(*sky,1),.6

    def glow(self,place,size=.5):
        """An amber lamp whose energy the scene moves."""
        light=bpy.data.lights.new('glow','POINT')
        light.color,light.shadow_soft_size,light.specular_factor=AMBER,size,0
        self.put('glow',light,place)
        return light

    def camera(self,steps):
        """steps are (second, place, what it looks at, sharp distance)."""
        lens=bpy.data.cameras.new('camera')
        lens.lens,lens.sensor_fit,lens.sensor_height=42,'VERTICAL',36
        lens.dof.use_dof,lens.dof.aperture_fstop=True,.9
        eye,aim=self.put('camera',lens),self.put('aim',None)
        follow=eye.constraints.new('TRACK_TO')
        follow.target,follow.track_axis,follow.up_axis=aim,'TRACK_NEGATIVE_Z','UP_Y'
        self.scene.camera=eye
        self.keys(eye,'location',[(s,place) for s,place,_,_ in steps])
        self.keys(aim,'location',[(s,to) for s,_,to,_ in steps])
        self.keys(lens.dof,'focus_distance',[(s,sharp) for s,_,_,sharp in steps])

    def draw(self,todo,token,wanted):
        for number,path in todo:
            if not wanted():
                return
            self.scene.frame_set(number)
            part=f'{path}.{token}.jpg'
            self.scene.render.filepath=part
            bpy.ops.render.render(write_still=True)
            os.replace(part,path)    # A frame is there completely or not at all.
