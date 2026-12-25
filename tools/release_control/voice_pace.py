"""Measured native + post tempo provenance. No duration-factor estimates."""
from pathlib import Path
import hashlib,json,math,wave,array

VERSION='VOICE_PACE_CHAIN_V1'

def seal(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()

def text_hash(text):
    return seal(str(text))

def asset(path):
    p=Path(path)
    with wave.open(str(p),'rb') as w:
        assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,48000)
        n=w.getnframes()
    assert n>0
    return {'path':str(p.resolve()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'frames':n,'sample_rate':48000}

def normal_control(engine,speaker):
    assert speaker in ('HOST_A','HOST_B')
    # HOST_B baseline moved from 0.9 to 1.0 with the gen1 references (owner listening, 2026-10-15 R07).
    if engine=='IndexTTS2.5':return {'duration_factor':1.0}
    assert engine in ('VoxCPM2','FIXED_ASSET')
    return {}

def remove_zero_edges(source,destination):
    """Conservative speech envelope: drop exact exterior zeros, preserve every
    nonzero breath/tail and all interior pauses. Never pad to disguise pace.
    Raw model output remains separate for listening and detector refinement.
    """
    info=asset(source)
    with wave.open(str(source),'rb') as w:
        samples=array.array('h');samples.frombytes(w.readframes(w.getnframes()))
    start=next((i for i,v in enumerate(samples) if v),None)
    if start is None:raise ValueError('EMPTY_NATIVE_SPEECH')
    end=len(samples)-next(i for i,v in enumerate(reversed(samples)) if v)
    with wave.open(str(destination),'wb') as w:
        w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(samples[start:end].tobytes())
    return {'method':'EXACT_ZERO_EDGES_ONLY','source':info,'start_frame':start,'end_frame':end,
            'internal_pauses_preserved':True}

def make_provenance(baseline_path,native_path,*,context,native_control,baseline_control=None):
    """Producer passes actual executed controls and a paired generation fingerprint.

    The fingerprint binds model/sampling, identity/emotion, seed, lexical text and
    chunking. A changed default-pace take is not its own baseline.
    """
    expected=normal_control(context['engine'],context['speaker'])
    result={'version':VERSION,'context':context,'baseline':{'audio':asset(baseline_path),'control':expected if baseline_control is None else baseline_control},'native':{'audio':asset(native_path),'control':native_control},'listening_status':'PENDING'}
    result['sha256']=seal(result)
    return result

def validate(provenance,*,native_path=None,speaker=None,language=None,text=None,segment_id=None):
    if not provenance:return ['PACE_PROVENANCE_MISSING']
    try:
        value={k:v for k,v in provenance.items() if k!='sha256'}
        assert provenance['version']==VERSION and provenance['sha256']==seal(value)
        ctx=provenance['context'];assert ctx['speaker'] in ('HOST_A','HOST_B') and ctx['language'] in ('zh','ja','en','es')
        assert isinstance(ctx['id'],str) and ctx['id']
        assert len(ctx['generation_fingerprint'])==64 and len(ctx['text_sha256'])==64
        if speaker is not None:assert ctx['speaker']==speaker
        if language is not None:assert ctx['language']==language
        if text is not None:assert ctx['text_sha256']==text_hash(text)
        if segment_id is not None:assert ctx['id']==segment_id
        expected=normal_control(ctx['engine'],ctx['speaker'])
        baseline,native=provenance['baseline'],provenance['native']
        assert baseline['control']==expected
        if expected:
            assert set(native['control'])=={'duration_factor'}
            factor=native['control']['duration_factor'];assert type(factor) in (int,float) and math.isfinite(factor) and .5<=factor<=2
        else:assert native['control']=={}
        for item in (baseline,native):assert asset(item['audio']['path'])==item['audio']
        if native_path is not None:assert asset(native_path)==native['audio']
        if native['control']!=baseline['control']:
            assert native['audio']['sha256']!=baseline['audio']['sha256'], 'A pace variant cannot relabel itself as its default baseline'
        if ctx['engine']=='FIXED_ASSET':assert native['audio']==baseline['audio']
    except (AssertionError,KeyError,TypeError,ValueError,OSError,wave.Error):return ['PACE_PROVENANCE_INVALID_OR_STALE']
    listening=provenance.get('listening_status')
    if isinstance(listening,dict):listening=listening.get('status')
    if listening in ('REJECTED','REVIEW_REQUIRED','REVISION_REQUESTED'):
        return ['HUMAN_PACE_REVIEW_REQUIRED']
    return []

def evaluate(provenance,target_frames,lower,upper,**binding):
    warnings=validate(provenance,**binding)
    if warnings:return {'eligible':False,'warnings':warnings}
    assert type(target_frames) is int and target_frames>0
    b=provenance['baseline']['audio']['frames'];n=provenance['native']['audio']['frames']
    result={'baseline_frames':b,'native_frames':n,'target_active_frames':target_frames,'native_pace_ratio':b/n,'post_tempo':n/target_frames,'total_tempo':b/target_frames,'warnings':[]}
    if not lower<=result['native_pace_ratio']<=upper:result['warnings'].append('NATIVE_PACE_OUTSIDE_ALLOWED_RANGE')
    if not lower<=result['post_tempo']<=upper:result['warnings'].append('POST_TEMPO_OUTSIDE_ALLOWED_RANGE')
    if not lower<=result['total_tempo']<=upper:result['warnings'].append('TOTAL_TEMPO_OUTSIDE_ALLOWED_RANGE')
    result['eligible']=not result['warnings']
    return result

def generation_preflight(row,engine='IndexTTS2.5'):
    """A native pace override needs a real performance-repair feedback artifact.

    Timing-only overrides are withheld before model loading. Text/clock changes
    are the normal response to a failed fit.
    """
    normal=normal_control(engine,row['speaker'])
    chosen={'duration_factor':float(row.get('duration_factor',normal['duration_factor']))} if normal else {}
    if chosen==normal:return []
    ref=row.get('native_pace_feedback_ref',{})
    try:
        assert row.get('native_pace_reason')=='PERFORMANCE_REPAIR'
        p=Path(ref['path']);assert hashlib.sha256(p.read_bytes()).hexdigest()==ref['sha256']
        feedback=json.loads(p.read_text(encoding='utf-8'))
        assert feedback['source']=='HUMAN' and feedback['human_message'].strip()
        assert feedback['id']==row['id'] and feedback['text_sha256']==text_hash(row['text'])
        assert feedback['reason']=='PERFORMANCE_REPAIR'
    except (AssertionError,KeyError,ValueError,TypeError,OSError):
        return ['NATIVE_PACE_OVERRIDE_REQUIRES_PERFORMANCE_FEEDBACK']
    return []
