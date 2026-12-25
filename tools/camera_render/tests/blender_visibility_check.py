"""Run with Blender --factory-startup -b -P; creates only temporary fixture objects."""
import bpy,sys,json
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(HERE));from blender_render_shot import apply_host_visibility
for host in ('HOST_A','HOST_B'):
    c=bpy.data.collections.new('HOST_'+host+'_主模型');bpy.context.scene.collection.children.link(c)
    mesh=bpy.data.meshes.new('FixtureMesh_'+host);mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)],[],[(0,1,2)]);o=bpy.data.objects.new('Fixture_'+host,mesh);c.objects.link(o)
    rig=bpy.data.objects.new('FixtureRig_'+host,None);c.objects.link(rig)
for cam,visible in [('CAM_CLOSE_HOST_A',['HOST_A']),('CAM_CLOSE_HOST_B',['HOST_B']),('CAM_SCREEN_CUT_43',[])]:
    for host in ('HOST_A','HOST_B'):bpy.data.objects['Fixture_'+host].hide_render=False;bpy.data.objects['Fixture_'+host].visible_camera=True
    job={'camera':cam,'mode':'fg' if visible else 'plate','visible_hosts':visible,'skip_hosts':[h for h in ('HOST_A','HOST_B') if h not in visible]}
    result=apply_host_visibility(bpy,job)
    for host in ('HOST_A','HOST_B'):
        assert bpy.data.objects['Fixture_'+host].hide_render==(host not in visible)
        assert not bpy.data.objects['FixtureRig_'+host].hide_render
        if host not in visible:assert result[host]['still_camera_renderable']==[]
print('BLENDER_VISIBILITY_PASS: close HOST_A/HOST_B and screen jobs cull the correct host meshes; rig clocks retained')
