"""Run a locked shot plan serially; receipts, not process exit alone, prove success."""
from pathlib import Path
import argparse, datetime, json, os, subprocess, sys, time
from camera_contract import read, write, verify_pins, plan_digest, validate_receipt, CameraError

def run():
    p=argparse.ArgumentParser()
    p.add_argument('--blender',required=True);p.add_argument('--scene',required=True)
    p.add_argument('--plan',required=True);p.add_argument('--frames',required=True)
    p.add_argument('--timeout-per-job',type=int,default=21600)
    a=p.parse_args();plan=read(a.plan);verify_pins(plan)
    frames=Path(a.frames).resolve();frames.mkdir(parents=True,exist_ok=True)
    root=Path(__file__).resolve().parents[2]
    lock=root/'.tmp/local_gpu.lock';lock.parent.mkdir(exist_ok=True)
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    os.write(fd,json.dumps({'pid':os.getpid(),'plan':str(Path(a.plan).resolve())}).encode());os.close(fd)
    status={'status':'RUNNING','pid':os.getpid(),'total_jobs':len(plan['jobs']),'completed_jobs':0,'plan_sha256':plan_digest(plan),'started_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    write(frames/'queue_status.json',status)
    try:
        for job in plan['jobs']:
            verify_pins(plan)
            status.update(current_job=job['job_id'],camera=job['camera']);write(frames/'queue_status.json',status)
            argv=[a.blender,'-b',str(Path(a.scene).resolve()),'--gpu-backend','vulkan','-P',str(Path(__file__).with_name('blender_render_shot.py')),'--','--plan',str(Path(a.plan).resolve()),'--job',job['job_id'],'--out',str(frames)]
            log=frames/(job['job_id']+'.log')
            with log.open('w',encoding='utf-8') as f:
                proc=subprocess.run(argv,cwd=root,stdout=f,stderr=subprocess.STDOUT,timeout=a.timeout_per_job)
            text=log.read_text(encoding='utf-8',errors='replace')
            if proc.returncode or not any(x.startswith('CAMERA_JOB_RENDERED '+job['job_id']) for x in text.splitlines()):
                raise CameraError('JOB_FAILED:'+job['job_id']+'; see '+str(log))
            receipt=read(frames/job['job_id']/'render_receipt.json')
            # Validate against the full plan digest; completeness is checked after all jobs.
            errors=validate_receipt(plan,{'plan_sha256':plan_digest(plan),'jobs':[receipt]})
            errors=[e for e in errors if e!='RENDER_JOBS_INCOMPLETE']
            if errors:raise CameraError(str(errors))
            status['completed_jobs']+=1;write(frames/'queue_status.json',status)
        receipt={'plan_path':str(Path(a.plan).resolve()),'plan_sha256':plan_digest(plan),'jobs':[read(frames/j['job_id']/'render_receipt.json') for j in plan['jobs']]}
        errors=validate_receipt(plan,receipt)
        if errors:raise CameraError(str(errors))
        write(frames/'camera_render_receipts.json',receipt)
        status['status']='RENDERED';write(frames/'queue_status.json',status)
        print('CAMERA_QUEUE_RENDERED',len(plan['jobs']),flush=True)
    except Exception as exc:
        status.update(status='FAILED',error=str(exc));write(frames/'queue_status.json',status);raise
    finally:
        lock.unlink()

if __name__=='__main__':run()
