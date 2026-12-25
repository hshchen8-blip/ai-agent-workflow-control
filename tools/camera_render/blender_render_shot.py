"""Blender entrypoint for a single validated camera job; never saves the scene."""
from pathlib import Path
import argparse,json,sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from camera_contract import read,write,sha,verify_pins,plan_digest,hosts_for,CameraError

HOST_COLLECTIONS={'HOST_A':'HOST_A_MODEL','HOST_B':'HOST_B_MODEL'}

def apply_host_visibility(bpy, job):
    expected=[] if job['mode']=='plate' else hosts_for(job['camera'])
    if job['visible_hosts']!=expected or job['skip_hosts']!=[h for h in HOST_COLLECTIONS if h not in expected]:raise CameraError('JOB_HOST_POLICY_MISMATCH')
    dependencies=set(job.get('shadow_only_dependencies',[]));rows={}
    for host,name in HOST_COLLECTIONS.items():
        col=bpy.data.collections.get(name)
        if col is None:raise CameraError('HOST_COLLECTION_MISSING:'+name)
        meshes=[o for o in col.all_objects if o.type=='MESH'];hidden=[];still=[]
        for o in meshes:
            if host not in expected:
                if o.name in dependencies:o.visible_camera=False
                else:o.hide_render=True;hidden.append(o.name)
                if not o.hide_render and o.visible_camera:still.append(o.name)
        rows[host]={'hidden_meshes':hidden,'still_camera_renderable':still}
        if host not in expected and still:raise CameraError('OFFSCREEN_HOST_NOT_CULLED:'+host)
    return rows

def run():
    import bpy,runpy
    args=sys.argv[sys.argv.index('--')+1:];p=argparse.ArgumentParser();p.add_argument('--plan',required=True);p.add_argument('--job',required=True);p.add_argument('--out',required=True);p.add_argument('--preview',action='store_true');a=p.parse_args(args)
    plan=read(a.plan);verify_pins(plan);job=next(j for j in plan['jobs'] if j['job_id']==a.job)
    manifest=read(plan['inputs']['animation_manifest']['path']);scene=Path(bpy.data.filepath).resolve();report=read(str(scene)+'.compile_report.json')
    if report['out_sha256']!=sha(scene) or report['manifest_content_sha256']!=manifest['content_sha256']:raise CameraError('COMPILED_SCENE_BINDING_MISMATCH')
    if report.get('status')=='PARTIAL_TEST':
        if not a.preview or job['f0']<report['solved_range'][0] or job['f1']-1>report['solved_range'][1]:raise CameraError('PARTIAL_SCENE_CANNOT_RENDER_FULL_JOB')
    root=Path(__file__).resolve().parents[2];scene_ref=manifest['pins']['scene'];source=Path(scene_ref['path']);source=source if source.is_absolute() else root/source
    if sha(source)!=scene_ref['sha256']:raise CameraError('STALE_SCENE_MASTER')
    camera=bpy.data.objects.get(job['camera'])
    if camera is None or camera.type!='CAMERA':raise CameraError('RENDER_CAMERA_MISSING:'+job['camera'])
    out=Path(a.out).resolve()/job['job_id'];out.mkdir(parents=True,exist_ok=True)
    if any(out.rglob('*.png')):raise CameraError('OUTPUT_DIRECTORY_NOT_EMPTY: use a fresh attempt directory')
    s=bpy.context.scene
    s.frame_set(job['f0']);s.camera=camera
    # Binding markers must not silently replace this job's selected camera.
    for marker in s.timeline_markers:marker.camera=None
    rows=apply_host_visibility(bpy,job);s.render.use_persistent_data=False;s.render.fps=30;s.render.fps_base=1;s.eevee.taa_render_samples=32;s.eevee.use_raytracing=True;s.eevee.use_fast_gi=True
    runtime_errors=[]
    def guard(*_):
        try:
            if s.camera!=camera:raise CameraError('RUNTIME_CAMERA_CHANGED')
            apply_host_visibility(bpy,job)
        except Exception as exc:
            # Blender may log handler exceptions without failing render(); never
            # turn that into a successful execution receipt.
            runtime_errors.append(str(exc))
    bpy.app.handlers.render_pre.append(guard)
    try:
        if job['mode'] in ('plate','fg'):
            tool=Path(__file__).with_name('scene_once.py')
            sys.argv=[str(tool),'--','mode='+job['mode'],'cam='+job['camera'],'f0='+str(job['f0']),'f1='+str(job['f1']-1),'out='+str(out)]
            try:runpy.run_path(str(tool),run_name='__main__')
            except SystemExit as exc:
                if exc.code not in (None,0):raise
        else:
            s.render.resolution_x=1920;s.render.resolution_y=1080;s.render.resolution_percentage=100;s.render.image_settings.file_format='PNG';s.render.filepath=str(out/'frame_');s.frame_start=job['f0'];s.frame_end=job['f1']-1;bpy.ops.render.render(animation=True)
        if runtime_errors:raise CameraError('RUNTIME_CAMERA_GUARD_FAILED:'+str(runtime_errors))
        if s.camera!=camera:raise CameraError('RUNTIME_CAMERA_CHANGED')
        rows=apply_host_visibility(bpy,job)
        files=sorted(out.rglob('*.png'));expected_count=1 if job['mode']=='plate' else job['f1']-job['f0']
        if len(files)!=expected_count:raise CameraError('RENDER_FRAME_COUNT_MISMATCH')
        receipt={'job_id':job['job_id'],'status':'RENDERED','camera':s.camera.name,'visible_hosts':job['visible_hosts'],'skip_hosts':job['skip_hosts'],'offscreen_meshes_still_renderable':{h:len(rows[h]['still_camera_renderable']) for h in job['skip_hosts']},'plan_sha256':plan_digest(plan),'files':[{'path':str(f),'sha256':sha(f)} for f in files]};write(out/'render_receipt.json',receipt);print('CAMERA_JOB_RENDERED',job['job_id'])
    finally:bpy.app.handlers.render_pre.remove(guard)

if __name__=='__main__':run()
