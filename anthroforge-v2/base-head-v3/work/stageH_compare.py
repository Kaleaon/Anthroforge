import bpy, os, sys
from pathlib import Path
from mathutils import Vector, Matrix

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from v3_render_common import place  # noqa: E402
OUT="/home/hatch/workspace/anthroforge-v2/base-head-v3"
def append_from(path, names):
    with bpy.data.libraries.load(path, link=False) as (src,dst):
        dst.objects=[n for n in names if n in src.objects]
    got=[]
    for ob in dst.objects:
        bpy.context.collection.objects.link(ob); got.append(ob)
    return got
v1=append_from("/home/hatch/workspace/anthroforge-v2/base-head/neutral_base_head.blend", ["Head"])
v2=append_from("/home/hatch/workspace/anthroforge-v2/base-head-v2/neutral_base_head_v2.blend", ["TissueHead"])
v3=append_from(OUT+"/neutral_base_head_v3.blend", ["TissueHead","Ear_L","Ear_R","Jaw"])
bpy.context.view_layer.update()
print("comparison sets:", [o.name for o in v1], [o.name for o in v2], [o.name for o in v3])
scene=bpy.context.scene
scene.render.engine='CYCLES'; scene.cycles.samples=40; scene.cycles.use_denoising=True
scene.render.resolution_x=950; scene.render.resolution_y=950
world=bpy.data.worlds.new('W'); scene.world=world
env=world.node_tree.nodes.new('ShaderNodeTexEnvironment')
env.image=bpy.data.images.load(os.path.expanduser('~/workspace/bodies-3d/parts-library/polyhaven/photo-studio-01-hdri/photo_studio_01_2k.hdr'))
bg=world.node_tree.nodes['Background']
world.node_tree.links.new(env.outputs['Color'], bg.inputs['Color']); bg.inputs['Strength'].default_value=0.85
bg2=world.node_tree.nodes.new('ShaderNodeBackground'); bg2.inputs['Color'].default_value=(0.145,0.145,0.15,1.0)
lp=world.node_tree.nodes.new('ShaderNodeLightPath'); mix=world.node_tree.nodes.new('ShaderNodeMixShader')
wo=world.node_tree.nodes['World Output']
world.node_tree.links.new(lp.outputs['Is Camera Ray'], mix.inputs['Fac'])
world.node_tree.links.new(bg.outputs['Background'], mix.inputs[1])
world.node_tree.links.new(bg2.outputs['Background'], mix.inputs[2])
world.node_tree.links.new(mix.outputs['Shader'], wo.inputs['Surface'])
clay=bpy.data.materials.new("Clay")
bsdf=clay.node_tree.nodes["Principled BSDF"]; bsdf.inputs["Base Color"].default_value=(0.72,0.62,0.52,1); bsdf.inputs["Roughness"].default_value=0.55
bsdf.inputs["Subsurface Weight"].default_value=0.25
place(v1, -1.18, clay); place(v2, 0.0, clay); place(v3, 1.18, clay)
cd=bpy.data.cameras.new('C'); cd.lens=58
cam=bpy.data.objects.new('C', cd); scene.collection.objects.link(cam); scene.camera=cam
cam.location=Vector((0,3.8,0.12))
cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler()
scene.render.filepath=os.path.join(OUT,"render_compare_v1v2v3.png")
bpy.ops.render.render(write_still=True)
print("COMPARISON DONE")
