"""Explicit camera decisions, render jobs and verifiable execution receipts."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path

VERSION = 'CAMERA_RENDER_CONTRACT_V1'
SCREEN_CAMERAS = {'CAM_PUSH_SCREEN', 'CAM_SCREEN_CUT_43'}
HOSTS = ('HOST_A', 'HOST_B')

class CameraError(ValueError): pass

def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write(path, data):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def resolve_camera(shot, focus=None, intent=None):
    if shot == 'CHARACTER_FULL':
        if focus not in (None, 'HOST_A', 'HOST_B'): raise CameraError('INVALID_FOCUS_CHARACTER')
        return 'CAM_CLOSE_'+focus if focus else 'CAM_TALK_MAIN_V2'
    if shot == 'MATERIAL_ON_SCREEN':
        if intent == 'screen_cut': return 'CAM_SCREEN_CUT_43'
        if intent == 'cohost_screen': return 'CAM_TALK_MAIN_V2'
        raise CameraError('CAMERA_INTENT_REQUIRED: MATERIAL_ON_SCREEN requires screen_cut or explicit cohost_screen; no main-camera fallback')
    if shot == 'MATERIAL_FULL': return None
    raise CameraError('UNKNOWN_SHOT: '+str(shot))

def episode(data):
    data=data.get('script_payload',data)
    return data.get('episode',data)

def beat_ids(shot): return shot.get('beat_ids') or [shot.get('shot_id')]
def camera_equal(a,b): return a==b or a in SCREEN_CAMERAS and b in SCREEN_CAMERAS

def mapping_errors(script, edit, compiled=None):
    beats={b['id']:b for b in episode(script)['beats'] if b.get('beat_type','dialogue')=='dialogue'}
    errors=[];covered=set()
    for shot in edit.get('shots',[]):
        for bid in beat_ids(shot):
            if bid not in beats: continue
            covered.add(bid);ed=beats[bid].get('editing',{})
            try: expected=resolve_camera(ed.get('shot'),ed.get('focus_character'),ed.get('camera_intent'))
            except CameraError as exc: errors.append(f'{bid}: {exc}');continue
            if not camera_equal(expected,shot.get('camera')):errors.append(f'{bid}: CAMERA_MAPPING_MISMATCH expected {expected}, got {shot.get("camera")}')
            if expected in SCREEN_CAMERAS and shot.get('camera_move',{}).get('type') not in (None,'CUT_SCREEN'):
                errors.append(f'{bid}: SCREEN_CAMERA_MUST_BE_FIXED')
    for bid in beats.keys()-covered:errors.append(f'{bid}: SCRIPT_CAMERA_COVERAGE_MISSING')
    if compiled:
        actual=compiled.get('cameras',[])
        for shot in edit.get('shots',[]):
            if shot.get('camera') is None:continue
            f0,f1=shot['f0'],shot['f1'];overlaps=[c for c in actual if c['frame_start']<f1 and c['frame_end']>f0]
            cursor=f0
            for c in sorted(overlaps,key=lambda x:x['frame_start']):
                if c['frame_start']>cursor:errors.append(f'{shot["shot_id"]}: COMPILED_CAMERA_GAP')
                cursor=max(cursor,min(f1,c['frame_end']))
                # The retained, explicit exit push may cover the end of a spoken beat.
                is_exit=c.get('camera_move',{}).get('type')=='EXIT_PUSH'
                if not is_exit and not camera_equal(c['camera'],shot.get('camera')):errors.append(f'{shot["shot_id"]}: COMPILED_CAMERA_MISMATCH {c["camera"]}')
                if c['camera'] in SCREEN_CAMERAS and c.get('camera_move',{}).get('type') not in (None,'CUT_SCREEN'):errors.append('COMPILED_SCREEN_PUSH_FORBIDDEN')
            if cursor<f1:errors.append(f'{shot["shot_id"]}: COMPILED_CAMERA_COVERAGE_MISSING')
    return sorted(set(errors))

def hosts_for(camera):
    if camera=='CAM_CLOSE_HOST_A':return ['HOST_A']
    if camera=='CAM_CLOSE_HOST_B':return ['HOST_B']
    if camera in SCREEN_CAMERAS:return []
    if camera in ('CAM_TALK_MAIN_V2','EAC_CAM_EXIT'):return list(HOSTS)
    raise CameraError('UNKNOWN_RENDER_CAMERA: '+str(camera))

def pin(path):return {'path':str(Path(path).resolve()),'sha256':sha(path)}
def verify_pins(plan):
    for key,p in plan['inputs'].items():
        if not Path(p['path']).is_file() or sha(p['path'])!=p['sha256']:raise CameraError('STALE_RENDER_INPUT: '+key)

def make_plan(script_path, edit_path, manifest_path):
    script,edit,manifest=map(read,(script_path,edit_path,manifest_path))
    errors=mapping_errors(script,edit,manifest)
    if errors:raise CameraError('\n'.join(errors))
    if any(f.get('severity')=='ERROR' for f in manifest.get('findings',[])):raise CameraError('ANIMATION_MANIFEST_HAS_ERRORS')
    root=Path(__file__).resolve().parents[2]
    scene_ref=manifest['pins']['scene'];scene=Path(scene_ref['path'])
    scene=scene if scene.is_absolute() else root/scene
    if not scene.is_file() or sha(scene)!=scene_ref['sha256']:raise CameraError('STALE_SCENE_MASTER')
    groups=[]
    for c in manifest['cameras']:
        if groups and groups[-1]['camera']==c['camera'] and groups[-1]['f1']==c['frame_start'] and not c.get('camera_move'):
            groups[-1]['f1']=c['frame_end'];groups[-1]['shot_ids'].append(c['shot_id'])
        else:groups.append({'camera':c['camera'],'f0':c['frame_start'],'f1':c['frame_end'],'shot_ids':[c['shot_id']],'moving':bool(c.get('camera_move') and c['camera_move']['type']!='CUT_SCREEN')})
    jobs=[];plates={}
    for n,g in enumerate(groups):
        visible=hosts_for(g['camera'])
        if not g['moving'] and g['camera'] not in plates:
            jid='plate_'+g['camera'];plates[g['camera']]=jid
            jobs.append({'job_id':jid,'camera':g['camera'],'mode':'plate','f0':g['f0'],'f1':g['f0']+1,'visible_hosts':[],'skip_hosts':list(HOSTS),'shadow_only_dependencies':[]})
        if g['moving'] or visible:
            jobs.append({'job_id':f'shot_{n:03d}','camera':g['camera'],'mode':'full' if g['moving'] else 'fg','f0':g['f0'],'f1':g['f1'],'visible_hosts':visible,'skip_hosts':[h for h in HOSTS if h not in visible],'shadow_only_dependencies':[]})
        g['plate_job']=plates.get(g['camera'])
    return {'schema_version':VERSION,'status':'PLANNED','fps':30,'inputs':{'script':pin(script_path),'edit_plan':pin(edit_path),'animation_manifest':pin(manifest_path),'scene_master':pin(scene),'camera_contract':pin(__file__),'render_executor':pin(Path(__file__).with_name('blender_render_shot.py')),'scene_once':pin(Path(__file__).with_name('scene_once.py'))},'camera_count':len({g['camera'] for g in groups}),'continuous_shots':groups,'jobs':jobs,'render_evidence':'PENDING','note':'screen shots have no host foreground jobs; offscreen animation clocks remain intact'}

def validate_receipt(plan, receipt):
    jobs={j['job_id']:j for j in plan['jobs']};seen=set();errors=[]
    if receipt.get('plan_sha256')!=hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest():errors.append('RECEIPT_PLAN_MISMATCH')
    for row in receipt.get('jobs',[]):
        jid=row.get('job_id');job=jobs.get(jid)
        if not job or jid in seen:errors.append('UNKNOWN_OR_DUPLICATE_RENDER_JOB');continue
        seen.add(jid)
        if row.get('status')!='RENDERED' or row.get('camera')!=job['camera']:errors.append(jid+': RENDER_CAMERA_OR_STATUS_MISMATCH')
        if row.get('plan_sha256')!=plan_digest(plan):errors.append(jid+': STALE_JOB_RECEIPT')
        if row.get('visible_hosts')!=job['visible_hosts'] or row.get('skip_hosts')!=job['skip_hosts']:errors.append(jid+': HOST_CULLING_MISMATCH')
        for h in job['skip_hosts']:
            if row.get('offscreen_meshes_still_renderable',{}).get(h)!=0:errors.append(jid+': OFFSCREEN_HOST_NOT_CULLED:'+h)
        files=row.get('files',[])
        if not files:errors.append(jid+': RENDER_OUTPUT_MISSING')
        if len(files)!=(1 if job['mode']=='plate' else job['f1']-job['f0']):errors.append(jid+': RENDER_FRAME_COUNT_MISMATCH')
        if len({f['path'] for f in files})!=len(files):errors.append(jid+': DUPLICATE_RENDER_OUTPUT')
        for f in files:
            if not Path(f['path']).is_file() or sha(f['path'])!=f['sha256']:errors.append(jid+': RENDER_OUTPUT_SHA_MISMATCH')
    if seen!=set(jobs):errors.append('RENDER_JOBS_INCOMPLETE')
    return sorted(set(errors))

def plan_digest(plan):return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def main():
    p=argparse.ArgumentParser();sp=p.add_subparsers(dest='command',required=True)
    q=sp.add_parser('plan');q.add_argument('--script',required=True);q.add_argument('--edit-plan',required=True);q.add_argument('--animation-manifest',required=True);q.add_argument('--out',required=True)
    q=sp.add_parser('check-pre-render');q.add_argument('--check',required=True)
    q=sp.add_parser('check-receipts');q.add_argument('--frames',required=True)
    q=sp.add_parser('collect');q.add_argument('--plan',required=True);q.add_argument('--frames',required=True)
    a=p.parse_args()
    try:
        if a.command=='plan':
            d=make_plan(a.script,a.edit_plan,a.animation_manifest);write(a.out,d);print(json.dumps({'status':'PLANNED','cameras':d['camera_count'],'jobs':len(d['jobs'])}));return 0
        if a.command=='check-pre-render':
            c=read(a.check);ref=c.get('camera_render_plan')
            if not isinstance(ref,dict) or not ref.get('path') or not ref.get('sha256'):raise CameraError('CAMERA_RENDER_PLAN_REQUIRED')
            if sha(ref['path'])!=ref['sha256']:raise CameraError('CAMERA_RENDER_PLAN_SHA_MISMATCH')
            d=read(ref['path']);verify_pins(d)
            fresh=make_plan(*(d['inputs'][k]['path'] for k in ('script','edit_plan','animation_manifest')))
            if plan_digest(d)!=plan_digest(fresh):raise CameraError('CAMERA_RENDER_PLAN_DRIFT')
        elif a.command=='collect':
            d=read(a.plan);verify_pins(d)
            receipt={'plan_path':str(Path(a.plan).resolve()),'plan_sha256':plan_digest(d),'jobs':[read(Path(a.frames)/j['job_id']/'render_receipt.json') for j in d['jobs']]}
            errors=validate_receipt(d,receipt)
            if errors:raise CameraError('\n'.join(errors))
            write(Path(a.frames)/'camera_render_receipts.json',receipt)
        else:
            receipt=read(Path(a.frames)/'camera_render_receipts.json');d=read(receipt['plan_path']);verify_pins(d)
            errors=validate_receipt(d,receipt)
            if errors:raise CameraError('\n'.join(errors))
        print('PASS camera/render contract');return 0
    except (CameraError,KeyError,FileNotFoundError,ValueError) as exc:print('BLOCKED:',exc);return 2

if __name__=='__main__':raise SystemExit(main())
