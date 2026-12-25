"""Joint ZH/JA/EN script clock, bounded tempo fitting, and sample-exact lock.

Independent of legacy Chinese-clock localization packages; never edits approved sources.
"""
from pathlib import Path
from array import array
import argparse
import hashlib
import json
import math
import subprocess
import shutil
import wave
from voice_pace import validate as validate_pace, evaluate as evaluate_pace

LANGUAGES=('zh','ja','en')
SR=48000
MIN_BROADCAST_FRAMES=120*SR
MAX_BROADCAST_FRAMES=150*SR
DEFAULT_POLICY={'min_tempo':0.95,'preferred_min_tempo':0.97,'max_tempo':1.10,'sample_rate':SR,
                'speaker_min_tempo':{'HOST_B':0.97},
                'language_max_tempo':{'ja':1.05,'en':1.05},
                'rounding_tolerance_frames':960,'phonetic_lipsync_required':False}

def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def write(path,data):
    Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def script_hash(data):
    payload=[{k:r[k] for k in ('id','speaker','texts')} for r in data['lines']]
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()
def clock_hash(data):
    payload={'policy':data['policy'],'lines':[{**{k:r[k] for k in ('id','speaker','slot_frames','gap_after_frames','leading_frames','trailing_frames')},
        **({'pace_intent':r.get('pace_intent',r.get('performance',{}).get('pace_intent'))} if r.get('pace_intent',r.get('performance',{}).get('pace_intent')) else {})} for r in data['lines']]}
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode('utf-8')).hexdigest()
def validate_policy(policy):
    lower,upper=policy['min_tempo'],policy['max_tempo']
    assert all(type(v) in (int,float) and math.isfinite(v) for v in (lower,upper))
    assert 0<lower<=1<=upper and policy['sample_rate']==SR
    assert type(policy['rounding_tolerance_frames']) is int and 0<=policy['rounding_tolerance_frames']<=960
    for speaker,value in policy.get('speaker_min_tempo',{}).items():
        assert speaker in ('HOST_A','HOST_B') and type(value) in (int,float) and math.isfinite(value)
        assert lower<=value<=1<=upper
    for language,value in policy.get('language_max_tempo',{}).items():
        assert language in LANGUAGES and type(value) in (int,float) and math.isfinite(value)
        assert 1<=value<=upper

def tempo_bounds(policy,speaker=None,language=None,pace_intent=None):
    validate_policy(policy)
    assert speaker in (None,'HOST_A','HOST_B')
    assert language in (None,*LANGUAGES,'es')
    assert pace_intent in (None,'natural','brisk','unhurried')
    upper=policy.get('language_max_tempo',{}).get(language,policy['max_tempo'])
    if pace_intent=='unhurried':upper=min(upper,1.0)
    return policy.get('speaker_min_tempo',{}).get(speaker,policy['min_tempo']),upper

def common_window(native_frames,policy=None,speaker=None,baseline_frames=None,pace_intent=None):
    """Intersection of achievable active durations; no longest-language padding shortcut."""
    policy=policy or DEFAULT_POLICY; validate_policy(policy)
    assert set(native_frames)==set(LANGUAGES)
    assert all(type(n) is int and n>0 for n in native_frames.values())
    bounds={lang:tempo_bounds(policy,speaker,lang,pace_intent) for lang in LANGUAGES}
    lower=max(math.ceil(native_frames[lang]/bounds[lang][1]) for lang in LANGUAGES)
    upper=min(math.floor(native_frames[lang]/bounds[lang][0]) for lang in LANGUAGES)
    if baseline_frames is None:
        return {'min_active_frames':lower,'max_active_frames':upper,'feasible':False,
                'warning':'PACE_BASELINES_REQUIRED','native_only_feasible':lower<=upper}
    assert set(baseline_frames)==set(LANGUAGES) and all(type(n) is int and n>0 for n in baseline_frames.values())
    lower=max(lower,max(math.ceil(baseline_frames[lang]/bounds[lang][1]) for lang in LANGUAGES))
    upper=min(upper,min(math.floor(baseline_frames[lang]/bounds[lang][0]) for lang in LANGUAGES))
    return {'min_active_frames':lower,'max_active_frames':upper,'feasible':lower<=upper,
            'warning':None if lower<=upper else 'TRILINGUAL_WORDING_OR_DELIVERY_REVISION_REQUIRED'}

def choose_common_frames(native_frames,baseline_frames,policy=None,speaker=None,pace_intent='natural'):
    """Prefer the measured reference cadence, never a built-in 2.5% acceleration."""
    result=common_window(native_frames,policy,speaker,baseline_frames,pace_intent)
    if not result['feasible']:return result
    desired=max(baseline_frames.values()) if pace_intent=='unhurried' else sorted(baseline_frames.values())[1]
    result['chosen_frames']=max(result['min_active_frames'],min(result['max_active_frames'],desired))
    return result

def broadcast_duration_bounds(data):
    """Keep the standard budget unless a hash-bound, human-approved episode overrides it.

    The override belongs in policy so clock_hash invalidates all calibration when
    its evidence changes. It changes only duration, never tempo/listening rules.
    """
    override=data['policy'].get('broadcast_duration_override')
    if override is None:
        return MIN_BROADCAST_FRAMES,MAX_BROADCAST_FRAMES,'STANDARD_120_150'
    assert isinstance(override,dict)
    script_path=Path(override['script_path'])
    evidence_path=Path(override['approval_evidence_path'])
    assert script_path.is_absolute() and evidence_path.is_absolute()
    assert digest(script_path)==override['script_sha256']
    assert digest(evidence_path)==override['approval_evidence_sha256']
    script=read(script_path)['episode']; evidence=read(evidence_path)
    assert data['episode_id']==script['id']
    assert evidence['decision']=='APPROVED' and evidence['approved_by']=='human_user_in_current_conversation'
    assert evidence.get('user_message') and evidence['script_sha256']==override['script_sha256']
    assert Path(evidence['script_path']).resolve()==script_path.resolve()
    config=script['config']
    target=config['target_dialogue_duration_sec']; tolerance=config['preferred_tolerance_sec']
    assert all(type(v) in (int,float) and math.isfinite(v) for v in (target,tolerance))
    assert target>0 and 0<=tolerance<target
    return math.ceil((target-tolerance)*SR),math.floor((target+tolerance)*SR),'HUMAN_APPROVED_EPISODE'

def probe_wave(path):
    with wave.open(str(path),'rb') as w:
        assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,SR), 'Requires mono PCM16 48kHz'
        n=w.getnframes(); samples=array('h',w.readframes(n))
    assert n>0 and len(samples)==n
    return n,samples

def fit_native(native_path,destination,active_frames,policy=None,leading_frames=0,trailing_frames=0,speaker=None,language=None,pace_provenance=None,pace_intent=None):
    """Input is a reviewed native speech span with internal pauses retained.

    Always derive from native source; cannot compound repeated corrections. Out-of-range
    is a warning and emits no deliverable. No arbitrary padding or speech truncation.
    """
    policy=policy or DEFAULT_POLICY; validate_policy(policy)
    assert type(active_frames) is int and active_frames>0
    assert all(type(n) is int and n>=0 for n in (leading_frames,trailing_frames))
    destination=Path(destination); assert not destination.exists(), 'No overwrite'
    n,_=probe_wave(native_path); tempo=n/active_frames
    record={'native_audio':{'path':str(native_path),'sha256':digest(native_path)},'native_frames':n,
            'active_frames':active_frames,'tempo':tempo,'status':'PENDING','warnings':[]}
    context=(pace_provenance or {}).get('context',{})
    resolved_speaker=speaker or context.get('speaker')
    resolved_language=language or context.get('language')
    min_tempo,max_tempo=tempo_bounds(policy,resolved_speaker,resolved_language,pace_intent or context.get('pace_intent'))
    pace=evaluate_pace(pace_provenance,active_frames,min_tempo,max_tempo,native_path=native_path,speaker=speaker,language=language)
    record['pace_provenance']=pace_provenance
    record['pace_chain']=pace
    if not pace['eligible']:
        record.update(status='REWRITE_REQUIRED',warnings=pace['warnings'])
        return record
    if not min_tempo<=tempo<=max_tempo:
        record.update(status='REWRITE_REQUIRED',warnings=['TEMPO_OUTSIDE_ALLOWED_RANGE'])
        return record
    destination.parent.mkdir(parents=True,exist_ok=True)
    if tempo==1.0 and not leading_frames and not trailing_frames:
        # Approved fixed performances must remain bit-identical at identity tempo.
        # Even RubberBand tempo=1 can alter samples, so bypass it entirely.
        shutil.copyfile(native_path,destination)
        record.update(status='FITTED_CANDIDATE',rounding_frames=0,final_frames=n,
            audio={'path':str(destination),'sha256':digest(destination)},
            processing='IDENTITY_COPY',time_stretch_applied=False,human_listening='PENDING')
        return record
    work=destination.with_name(destination.stem+'.working.wav')
    assert not work.exists()
    subprocess.run(['ffmpeg','-v','error','-nostdin','-i',str(native_path),'-af',f'rubberband=tempo={tempo:.12f}:pitch=1',
                    '-c:a','pcm_s16le',str(work)],check=True,capture_output=True)
    m,samples=probe_wave(work)
    delta=m-active_frames
    if abs(delta)>policy['rounding_tolerance_frames']:
        # Some short RubberBand streams lose their buffered ending at EOF. Flush with
        # known input silence, then remove only verified silent processing remainder.
        # This is rerendered from native at the same tempo, never chained or padded speech.
        flush_frames=19200
        flushed=destination.with_name(destination.stem+'.flushed.wav'); assert not flushed.exists()
        subprocess.run(['ffmpeg','-v','error','-nostdin','-i',str(native_path),'-af',
                        f'apad=pad_len={flush_frames},rubberband=tempo={tempo:.12f}:pitch=1',
                        '-c:a','pcm_s16le',str(flushed)],check=True,capture_output=True)
        flushed_count,flushed_samples=probe_wave(flushed)
        expected=round((n+flush_frames)/tempo)
        remainder=flushed_samples[active_frames:]
        tail_peak=max((abs(x) for x in remainder),default=32768)/32768
        if (abs(flushed_count-expected)<=policy['rounding_tolerance_frames'] and remainder
                and tail_peak<=10**(-50/20)):
            record.update(processing_flush_frames=flush_frames,discarded_silent_flush_frames=len(remainder),
                          original_eof_delta_frames=delta,processing_flush_source='NATIVE_SAME_TEMPO',
                          discarded_tail_peak_dbfs=20*math.log10(max(tail_peak,1e-12)))
            samples=flushed_samples[:active_frames]; delta=0
            flushed.unlink()
        else:
            record.update(status='FIT_REVIEW_REQUIRED',warnings=['STRETCH_ROUNDING_TOO_LARGE'],rounding_frames=delta)
            return record
    if delta>0:
        # Only discard a silent tail rounding remainder, never an audible syllable.
        tail=samples[active_frames:]
        rms=math.sqrt(sum(float(x)*x for x in tail)/len(tail))/32768
        if rms>10**(-50/20):
            record.update(status='FIT_REVIEW_REQUIRED',warnings=['AUDIBLE_TAIL_WOULD_BE_CUT'],rounding_frames=delta)
            return record
        samples=samples[:active_frames]
    elif delta<0: samples.extend(array('h',[0])*(-delta))
    final=array('h',[0])*leading_frames; final.extend(samples); final.extend(array('h',[0])*trailing_frames)
    assert max(abs(x) for x in final)<32767, 'Clipping requires audio remediation'
    with wave.open(str(destination),'wb') as w:
        w.setparams((1,2,SR,0,'NONE','not compressed')); w.writeframes(final.tobytes())
    work.unlink()
    record.update(status='FITTED_CANDIDATE',rounding_frames=delta,final_frames=len(final),
        audio={'path':str(destination),'sha256':digest(destination)},human_listening='PENDING')
    return record

def audit(data):
    errors=[]; warnings=[]
    try: validate_policy(data['policy'])
    except (AssertionError,KeyError,TypeError): errors.append('INVALID_TEMPO_POLICY')
    lines=data.get('lines',[])
    if not lines or len({r['id'] for r in lines})!=len(lines): errors.append('MISSING_OR_DUPLICATE_LINES')
    offset=0; timeline=[]
    for r in lines:
        for k in ('slot_frames','gap_after_frames','leading_frames','trailing_frames'):
            if type(r.get(k)) is not int or r[k]<(1 if k=='slot_frames' else 0): errors.append('INVALID_CLOCK:'+r['id'])
        if any(not r.get('texts',{}).get(lang,'').strip() for lang in LANGUAGES): warnings.append({'code':'TRILINGUAL_TEXT_MISSING','id':r['id']})
        if set(r.get('texts',{}))!=set(LANGUAGES): errors.append('LANGUAGE_SET_CHANGED:'+r['id'])
        active=r['slot_frames']-r['leading_frames']-r['trailing_frames']
        if active<=0: errors.append('EMPTY_SPEECH_SLOT:'+r['id'])
        timeline.append({'id':r['id'],'speaker':r['speaker'],'start_frame':offset,'end_frame':offset+r['slot_frames']})
        offset+=r['slot_frames']+r['gap_after_frames']
    # Asset versions may change. Exclude the declared fixed welcome WAV only;
    # its following pause remains part of the broadcast budget. Legacy V14
    # packages without a section retain their established interpretation.
    fixed_frames=sum(r['slot_frames'] for r in lines
        if r.get('section')=='FIXED_WELCOME'
        or (not r.get('section') and r['id']=='fixed_opening_V14'))
    broadcast_frames=offset-fixed_frames
    try:
        duration_min,duration_max,duration_source=broadcast_duration_bounds(data)
    except (AssertionError,KeyError,TypeError,ValueError,OSError):
        errors.append('INVALID_BROADCAST_DURATION_OVERRIDE')
        duration_min,duration_max,duration_source=MIN_BROADCAST_FRAMES,MAX_BROADCAST_FRAMES,'INVALID_OVERRIDE'
    duration_ready=duration_min<=broadcast_frames<=duration_max and duration_source!='INVALID_OVERRIDE'
    if not duration_ready:
        warnings.append({'code':'BROADCAST_DURATION_OUTSIDE_120_150_SECONDS' if duration_source=='STANDARD_120_150' else 'BROADCAST_DURATION_OUTSIDE_APPROVED_EPISODE_BUDGET',
                         'duration_sec':broadcast_frames/SR,'min_sec':duration_min/SR,'max_sec':duration_max/SR})
    story_ready=True
    planned=data.get('editorial_story_order')
    if planned is not None:
        runs=[]
        for r in lines:
            story=r.get('story_id')
            if story is not None and (not runs or runs[-1]!=story): runs.append(story)
        story_ready=(planned==['MAIN','SUPPORT'] and runs==planned)
        if not story_ready:
            warnings.append({'code':'NEWS_STORIES_INTERLEAVED_OR_MAIN_NOT_FIRST','actual_runs':runs,
                             'required_order':['MAIN','SUPPORT']})
    sh=script_hash(data); ch=clock_hash(data)
    approval=data.get('human_script_approval',{})
    approved=(approval.get('status')=='APPROVED' and approval.get('script_sha256')==sh and bool(approval.get('human_message')))
    if not approved: warnings.append({'code':'TRILINGUAL_SCRIPT_APPROVAL_REQUIRED'})
    ready=approved and duration_ready and story_ready and not errors and not any(w['code']=='TRILINGUAL_TEXT_MISSING' for w in warnings)
    measurements=data.get('measurements',[]); measured={(r['id'],r['language']):r for r in measurements}
    expected={(r['id'],l) for r in lines for l in LANGUAGES}
    if len(measured)!=len(measurements) or set(measured)-expected: errors.append('INVALID_MEASUREMENT_SET')
    if set(measured)!=expected: warnings.append({'code':'ALL_THREE_LANGUAGE_AUDIO_MEASUREMENTS_REQUIRED'})
    timing_ready=set(measured)==expected
    for r in lines:
        for lang in LANGUAGES:
            m=measured.get((r['id'],lang))
            if not m: continue
            if m.get('script_sha256')!=sh or m.get('clock_sha256')!=ch or m.get('text')!=r['texts'][lang]:
                errors.append('STALE_CALIBRATION:'+r['id']+':'+lang); timing_ready=False; continue
            active=r['slot_frames']-r['leading_frames']-r['trailing_frames']
            native=m.get('native_frames'); tempo=m.get('tempo')
            if type(native) is not int or native<=0 or type(tempo) not in (int,float) or not math.isfinite(tempo) or abs(tempo-native/active)>1e-6:
                errors.append('INCONSISTENT_NATIVE_TEMPO:'+r['id']+':'+lang); timing_ready=False; continue
            min_tempo,max_tempo=tempo_bounds(data['policy'],r['speaker'],lang,r.get('pace_intent',r.get('performance',{}).get('pace_intent')))
            pace=evaluate_pace(m.get('pace_provenance'),active,min_tempo,max_tempo,
                native_path=m.get('native_audio',{}).get('path'),speaker=r['speaker'],language=lang,text=r['texts'][lang],segment_id=r['id'])
            if not pace['eligible']:
                warnings.extend({'code':code,'id':r['id'],'language':lang} for code in pace['warnings'])
                timing_ready=False
            listening=m.get('human_listening');listening=listening.get('status') if isinstance(listening,dict) else listening
            if listening in ('REJECTED','REVIEW_REQUIRED','REVISION_REQUESTED'):
                warnings.append({'code':'HUMAN_PACE_REVIEW_REQUIRED','id':r['id'],'language':lang});timing_ready=False
            if not min_tempo<=tempo<=max_tempo:
                warnings.append({'code':'TEMPO_OUTSIDE_ALLOWED_RANGE','id':r['id'],'language':lang}); timing_ready=False
            if m.get('status') in ('REWRITE_REQUIRED','FIT_REVIEW_REQUIRED'):
                warnings.append({'code':'NATIVE_FIT_UNRESOLVED','id':r['id'],'language':lang,
                                 'detail':m.get('warnings',[])})
                timing_ready=False
                # A withheld final WAV is an expected unresolved fit, not a missing-file execution error.
                item=m.get('native_audio',{})
                try:
                    assert digest(item['path'])==item['sha256']
                    actual,_=probe_wave(item['path']); assert actual==native
                except (KeyError,OSError,AssertionError,wave.Error):
                    errors.append('NATIVE_AUDIO_BINDING_MISMATCH:'+r['id']+':'+lang)
                continue
            for field in ('native_audio','audio'):
                item=m.get(field,{})
                try:
                    assert digest(item['path'])==item['sha256']
                    actual,_=probe_wave(item['path'])
                    assert actual==(native if field=='native_audio' else r['slot_frames'])
                except (KeyError,OSError,AssertionError,wave.Error):
                    errors.append('AUDIO_BINDING_OR_SAMPLE_MISMATCH:'+r['id']+':'+lang+':'+field); timing_ready=False
            if any(m.get(k) for k in ('rushed','swallowed_words','dragged','lost_comic_pause')):
                warnings.append({'code':'WORDING_OR_DELIVERY_REVIEW_REQUIRED','id':r['id'],'language':lang}); timing_ready=False
    return {'technical_status':'FAIL' if errors else 'PASS','errors':errors,'warnings':warnings,
            'script_sha256':sh,'clock_sha256':ch,'eligible_generation':ready and not errors,
            'eligible_clock_lock':ready and timing_ready and not errors,'total_frames':offset,
            'broadcast_frames':broadcast_frames,'fixed_packaging_frames':fixed_frames,
            'duration_budget_status':'PASS' if duration_ready else 'TIMING_WARNING',
            'duration_budget_source':duration_source,
            'duration_budget_seconds':[duration_min/SR,duration_max/SR],
            'eligible_script_submission':duration_ready and story_ready and not errors and not any(w['code']=='TRILINGUAL_TEXT_MISSING' for w in warnings),
            'timeline':timeline,'phonetic_lipsync_required':False,'listening_acceptance_inferred':False}

def lock(data):
    result=audit(data)
    if not result['eligible_clock_lock']: return {'status':'CALIBRATION_PENDING','audit':result}
    return {'status':'CLOCK_LOCKED','script_sha256':result['script_sha256'],'clock_sha256':result['clock_sha256'],
            'sample_rate':SR,'total_frames':result['total_frames'],'timeline':result['timeline'],
            'audio_bindings':[{k:m[k] for k in ('id','language','audio')} for m in data['measurements']],
            'human_voice_acceptance':'PENDING','phonetic_lipsync_required':False}

def assemble_shared_audio(data,out_dir):
    """Production handoff: only real locked sentence WAVs may enter shared animation audio."""
    result=lock(data)
    if result['status']!='CLOCK_LOCKED':
        return {'status':'CALIBRATION_PENDING','warning':'SAMPLE_EXACT_AUDIO_REQUIRED',
                'animation_reuse_ready':False,'deliveries':{},'audit':result['audit']}
    destination=Path(out_dir)
    assert not destination.exists(), 'Preserve earlier deliveries; use a new output directory'
    measurements={(m['id'],m['language']):m for m in data['measurements']}
    mixes={}
    for language in LANGUAGES:
        samples=array('h')
        for row in data['lines']:
            n,part=probe_wave(measurements[(row['id'],language)]['audio']['path'])
            assert n==row['slot_frames']
            samples.extend(part)
            samples.extend(array('h',[0])*row['gap_after_frames'])
        assert len(samples)==result['total_frames']
        mixes[language]=samples
    # All checks above finish before creating any purported production audio.
    destination.mkdir(parents=True)
    deliveries={}
    for language,samples in mixes.items():
        path=destination/f'dialogue_{language.upper()}_SAMPLE_EXACT.wav'
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,SR,0,'NONE','not compressed')); w.writeframes(samples.tobytes())
        frames,_=probe_wave(path); assert frames==result['total_frames']
        deliveries[language]={'path':str(path),'sha256':digest(path),'frames':frames}
    manifest={'status':'SAMPLE_EXACT_HANDOFF','animation_reuse_ready':True,'sample_rate':SR,
              'script_sha256':result['script_sha256'],'clock_sha256':result['clock_sha256'],
              'total_frames':result['total_frames'],'timeline':result['timeline'],'deliveries':deliveries,
              'human_voice_acceptance':'PENDING','phonetic_lipsync_required':False}
    write(destination/'shared_audio_manifest.json',manifest)
    return manifest

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    for command in ('audit','lock'):
        p=sub.add_parser(command); p.add_argument('--input',required=True); p.add_argument('--out',required=True)
    p=sub.add_parser('fit'); p.add_argument('--native',required=True); p.add_argument('--active-frames',required=True,type=int)
    p.add_argument('--audio-out',required=True); p.add_argument('--out',required=True)
    p.add_argument('--speaker',choices=('HOST_A','HOST_B'),required=True)
    p.add_argument('--language',choices=LANGUAGES,required=True)
    p.add_argument('--pace-provenance',type=Path)
    p=sub.add_parser('assemble'); p.add_argument('--input',required=True); p.add_argument('--audio-dir',required=True); p.add_argument('--out',required=True)
    args=parser.parse_args(); assert not Path(args.out).exists(), 'Use a new report path'
    if args.command=='assemble': result=assemble_shared_audio(read(args.input),args.audio_dir)
    elif args.command=='fit': result=fit_native(args.native,args.audio_out,args.active_frames,speaker=args.speaker,language=args.language,
        pace_provenance=read(args.pace_provenance) if args.pace_provenance else None)
    else: result=(audit if args.command=='audit' else lock)(read(args.input))
    write(args.out,result)
    print(json.dumps({k:v for k,v in result.items() if k in ('status','technical_status','eligible_generation','eligible_clock_lock')},ensure_ascii=False))

if __name__=='__main__': main()
