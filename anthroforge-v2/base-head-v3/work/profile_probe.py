import bpy
bpy.ops.wm.open_mainfile(filepath="/home/hatch/workspace/anthroforge-v2/base-head-v3/work/head_source.blend")
T=bpy.data.objects["TissueHead_source"]
vs=[v.co for v in T.data.vertices]
print(f"BBOX x {min(v.x for v in vs):.3f}..{max(v.x for v in vs):.3f} y {min(v.y for v in vs):.3f}..{max(v.y for v in vs):.3f} z {min(v.z for v in vs):.3f}..{max(v.z for v in vs):.3f}")
print("y-band: width / zmin / zmax (band 0.04)")
for i in range(12):
    yc=0.46-i*0.0833
    b=[v for v in vs if abs(v.y-yc)<0.021]
    if b: print(f" y={yc:+.2f} n={len(b):3d} w={max(v.x for v in b)-min(v.x for v in b):.3f} z {min(v.z for v in b):.3f}..{max(v.z for v in b):.3f}")
