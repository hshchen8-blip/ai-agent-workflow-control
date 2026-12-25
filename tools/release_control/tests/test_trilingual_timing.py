import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
import wave
from array import array

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from trilingual_timing import DEFAULT_POLICY, assemble_shared_audio, audit, clock_hash, common_window as raw_common_window, digest, fit_native as raw_fit_native, lock, script_hash
from voice_pace import make_provenance,text_hash,seal

def fixture_pace(path,speaker='HOST_A',language='zh',text='你好'):
    return make_provenance(path,path,context={'id':'a','speaker':speaker,'language':language,'text_sha256':text_hash(text),'engine':'FIXED_ASSET','generation_fingerprint':seal('deterministic synthetic PCM fixture')},native_control={})

def fit_native(path,*args,**kwargs):
    kwargs.setdefault('pace_provenance',fixture_pace(path,kwargs.get('speaker') or 'HOST_A',kwargs.get('language') or 'zh'))
    return raw_fit_native(path,*args,**kwargs)

def common_window(native_frames,policy=None,speaker=None,baseline_frames=None):
    return raw_common_window(native_frames,policy,speaker,baseline_frames=native_frames if baseline_frames is None else baseline_frames)

class CommonClockTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.data={'policy':copy.deepcopy(DEFAULT_POLICY),'lines':[{'id':'a','speaker':'HOST_A',
            'texts':{'zh':'你好','ja':'こんにちは','en':'Hello'},'slot_frames':48000,
            'gap_after_frames':119*48000,'leading_frames':0,'trailing_frames':0}], 'measurements':[]}
        self.data['human_script_approval']={'status':'APPROVED','script_sha256':script_hash(self.data),'human_message':'通过三语台本'}
        for language in ('zh','ja','en'):
            path=self.root/f'{language}.wav'
            with wave.open(str(path),'wb') as w:
                w.setparams((1,2,48000,0,'NONE','not compressed')); w.writeframes(b'\0\0'*48000)
            bound={'path':str(path),'sha256':digest(path)}
            self.data['measurements'].append({'id':'a','language':language,'text':self.data['lines'][0]['texts'][language],
                'script_sha256':script_hash(self.data),'clock_sha256':clock_hash(self.data),'native_frames':48000,
                'tempo':1.,'native_audio':bound,'audio':bound,'pace_provenance':fixture_pace(path,language=language,text=self.data['lines'][0]['texts'][language])})
    def tearDown(self): self.temp.cleanup()
    def approve_episode_duration(self,target=110,tolerance=10):
        script=self.root/'approved_episode.json'; evidence=self.root/'human_approval.json'
        script.write_text(json.dumps({'episode':{'id':'duration_test','config':{'target_dialogue_duration_sec':target,'preferred_tolerance_sec':tolerance}}}),encoding='utf-8')
        evidence.write_text(json.dumps({'decision':'APPROVED','approved_by':'human_user_in_current_conversation','user_message':'可以','script_sha256':digest(script),'script_path':str(script)}),encoding='utf-8')
        self.data['episode_id']='duration_test'
        self.data['policy']['broadcast_duration_override']={'script_path':str(script),'script_sha256':digest(script),'approval_evidence_path':str(evidence),'approval_evidence_sha256':digest(evidence)}
        return script,evidence
    def test_episode_duration_override_keeps_tempo_and_listening_gates(self):
        self.approve_episode_duration()
        self.data['lines'][0]['gap_after_frames']=109*48000
        for row in self.data['measurements']:row['clock_sha256']=clock_hash(self.data)
        result=audit(self.data)
        self.assertTrue(result['eligible_clock_lock'])
        self.assertEqual(result['duration_budget_source'],'HUMAN_APPROVED_EPISODE')
        self.assertEqual(result['duration_budget_seconds'],[100.,120.])
        self.data['measurements'][0]['human_listening']='REJECTED'
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
        self.data['measurements'][0]['human_listening']='PENDING'
        self.data['measurements'][0]['tempo']=1.2
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_episode_duration_override_rejects_changed_approval_or_other_episode(self):
        _,evidence=self.approve_episode_duration()
        evidence.write_text('{}',encoding='utf-8')
        self.assertIn('INVALID_BROADCAST_DURATION_OVERRIDE',audit(self.data)['errors'])
        self.approve_episode_duration()
        self.data['episode_id']='other_episode'
        self.assertFalse(audit(self.data)['eligible_script_submission'])
    def test_duration_override_cannot_reuse_prior_clock_calibration(self):
        self.approve_episode_duration()
        result=audit(self.data)
        self.assertFalse(result['eligible_clock_lock'])
        self.assertTrue(any(e.startswith('STALE_CALIBRATION:') for e in result['errors']))
    def test_unresolved_fit_creates_no_production_audio(self):
        self.data['measurements'].pop()
        output=self.root/'production'
        result=assemble_shared_audio(self.data,output)
        self.assertFalse(result['animation_reuse_ready'])
        self.assertEqual(result['deliveries'],{})
        self.assertFalse(output.exists())
    def test_production_mix_has_exact_three_language_samples(self):
        result=assemble_shared_audio(self.data,self.root/'production')
        self.assertTrue(result['animation_reuse_ready'])
        for item in result['deliveries'].values():
            with wave.open(item['path'],'rb') as w:
                self.assertEqual(w.getnframes(),120*48000)
        self.assertEqual(result['human_voice_acceptance'],'PENDING')
    def test_all_three_audio_files_are_required(self):
        self.data['measurements'].pop()
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_exact_clock_can_lock_without_phonetic_lipsync_claim(self):
        result=lock(self.data)
        self.assertEqual(result['status'],'CLOCK_LOCKED')
        self.assertEqual(result['total_frames'],120*48000)
        self.assertFalse(result['phonetic_lipsync_required'])
        self.assertEqual(result['human_voice_acceptance'],'PENDING')
    def test_one_sample_difference_prevents_lock(self):
        path=Path(self.data['measurements'][0]['audio']['path'])
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed')); w.writeframes(b'\0\0'*48001)
        self.data['measurements'][0]['audio']['sha256']=digest(path)
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_editing_one_language_invalidates_script_approval_and_all_measurements(self):
        self.data['lines'][0]['texts']['ja']='別のセリフ'
        result=audit(self.data)
        self.assertFalse(result['eligible_generation']); self.assertFalse(result['eligible_clock_lock'])
    def test_changing_target_clock_invalidates_calibration(self):
        self.data['lines'][0]['slot_frames']+=1
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_human_timing_claim_cannot_replace_audio(self):
        self.data['measurements'][0]['audio']['path']=str(self.root/'missing.wav')
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_intersection_and_rewrite_warning(self):
        self.assertTrue(common_window({'zh':48000,'ja':50000,'en':46000})['feasible'])
        result=common_window({'zh':48000,'ja':96000,'en':46000})
        self.assertFalse(result['feasible']); self.assertIsNotNone(result['warning'])
    def test_outside_speed_range_does_not_execute_fit(self):
        native=self.data['measurements'][0]['native_audio']['path']; destination=self.root/'outside.wav'
        result=fit_native(native,destination,24000)
        self.assertEqual(result['status'],'REWRITE_REQUIRED'); self.assertFalse(destination.exists())
    def test_outside_speed_is_warning_and_prevents_lock(self):
        row=self.data['measurements'][0]; row['native_frames']=96000; row['tempo']=2.
        result=audit(self.data)
        self.assertIn('TEMPO_OUTSIDE_ALLOWED_RANGE',[w['code'] for w in result['warnings']])
        self.assertFalse(result['eligible_clock_lock'])
    def test_rushed_delivery_prevents_lock_inside_range(self):
        self.data['measurements'][0]['rushed']=True
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_expected_unfitted_candidate_is_warning_not_missing_audio_error(self):
        row=self.data['measurements'][0]
        row.update(status='FIT_REVIEW_REQUIRED',warnings=['AUDIBLE_TAIL_WOULD_BE_CUT'])
        row.pop('audio')
        result=audit(self.data)
        self.assertEqual(result['technical_status'],'PASS')
        self.assertFalse(result['eligible_clock_lock'])
        self.assertIn('NATIVE_FIT_UNRESOLVED',[w['code'] for w in result['warnings']])
    def test_duplicate_measurement_prevents_lock(self):
        self.data['measurements'].append(copy.deepcopy(self.data['measurements'][0]))
        self.assertFalse(audit(self.data)['eligible_clock_lock'])
    def test_overlong_approved_script_cannot_generate_or_lock(self):
        self.data['lines'][0]['gap_after_frames']=150*48000
        for row in self.data['measurements']: row['clock_sha256']=clock_hash(self.data)
        result=audit(self.data)
        self.assertEqual(result['technical_status'],'PASS')
        self.assertFalse(result['eligible_script_submission'])
        self.assertFalse(result['eligible_generation']); self.assertFalse(result['eligible_clock_lock'])
        self.assertIn('BROADCAST_DURATION_OUTSIDE_120_150_SECONDS',[w['code'] for w in result['warnings']])
    def test_duration_limits_include_reaction_gaps(self):
        self.data['lines'][0]['gap_after_frames']=118*48000
        for row in self.data['measurements']: row['clock_sha256']=clock_hash(self.data)
        self.assertFalse(audit(self.data)['eligible_script_submission'])
        self.data['lines'][0]['gap_after_frames']=149*48000
        for row in self.data['measurements']: row['clock_sha256']=clock_hash(self.data)
        self.assertTrue(audit(self.data)['eligible_script_submission'])
    def test_only_fixed_welcome_is_excluded(self):
        greeting=copy.deepcopy(self.data['lines'][0]); greeting['id']='fixed_opening_V14'
        greeting['slot_frames']=round(3.28*48000); greeting['gap_after_frames']=0
        self.data['lines'].insert(0,greeting)
        result=audit(self.data)
        self.assertEqual(result['broadcast_frames'],120*48000)
        self.assertEqual(result['fixed_packaging_frames'],round(3.28*48000))
    def test_new_welcome_version_excludes_audio_but_retains_packaging_pause(self):
        greeting=copy.deepcopy(self.data['lines'][0])
        greeting.update(id='fixed_opening_V15',section='FIXED_WELCOME',
            slot_frames=157441,gap_after_frames=21600)
        self.data['lines'].insert(0,greeting)
        result=audit(self.data)
        self.assertEqual(result['fixed_packaging_frames'],157441)
        self.assertEqual(result['broadcast_frames'],120*48000+21600)
    def test_explicit_body_section_cannot_be_excluded_by_legacy_welcome_id(self):
        line=copy.deepcopy(self.data['lines'][0])
        line.update(id='fixed_opening_V14',section='MAIN',gap_after_frames=0)
        self.data['lines'].insert(0,line)
        self.assertEqual(audit(self.data)['fixed_packaging_frames'],0)
    def test_news_cannot_return_to_main_after_support(self):
        self.data['editorial_story_order']=['MAIN','SUPPORT']
        first=self.data['lines'][0]; first['story_id']='MAIN'
        for n,story in enumerate(('SUPPORT','MAIN'),1):
            line=copy.deepcopy(first); line.update(id=f'next_{n}',story_id=story,gap_after_frames=0)
            self.data['lines'].append(line)
        self.data['measurements']=[]
        result=audit(self.data)
        self.assertEqual(result['technical_status'],'PASS')
        self.assertFalse(result['eligible_script_submission'])
        self.assertIn('NEWS_STORIES_INTERLEAVED_OR_MAIN_NOT_FIRST',[w['code'] for w in result['warnings']])
    def test_main_then_support_is_eligible_for_script_submission(self):
        self.data['editorial_story_order']=['MAIN','SUPPORT']
        first=self.data['lines'][0]; first['story_id']='MAIN'
        other=copy.deepcopy(first); other.update(id='support',story_id='SUPPORT',gap_after_frames=0)
        self.data['lines'].append(other); self.data['measurements']=[]
        self.assertTrue(audit(self.data)['eligible_script_submission'])
    def test_real_rubberband_fit_sample_count(self):
        native=self.root/'tone.wav'; samples=array('h')
        for n in range(48000):
            envelope=min(1,n/2400,(47999-n)/4800)
            samples.append(round(3000*envelope*math.sin(2*math.pi*220*n/48000)))
        with wave.open(str(native),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed')); w.writeframes(samples.tobytes())
        for tempo in (.95,.97,1.,1.1):
            with self.subTest(tempo=tempo):
                frames=math.ceil(48000/tempo) if tempo>=1 else math.floor(48000/tempo)
                result=fit_native(native,self.root/f'fitted_{tempo}.wav',frames)
                self.assertEqual(result['status'],'FITTED_CANDIDATE')
                self.assertEqual(result['final_frames'],frames)

    def test_rejected_slowdown_under_new_floor(self):
        native=self.data['measurements'][0]['native_audio']['path']
        destination=self.root/'rejected_090.wav'
        result=fit_native(native,destination,math.floor(48000/.9))
        self.assertEqual(result['status'],'REWRITE_REQUIRED')
        self.assertFalse(destination.exists())

    def test_echo_floor_has_narrower_common_window(self):
        frames={'zh':48000,'ja':52000,'en':48000}
        self.assertTrue(common_window(frames,speaker='HOST_A')['feasible'])
        self.assertFalse(common_window(frames,speaker='HOST_B')['feasible'])

    def test_echo_below_097_withholds_output(self):
        native=self.data['measurements'][0]['native_audio']['path']
        path=self.root/'echo_096.wav'
        result=fit_native(native,path,math.floor(48000/.96),speaker='HOST_B')
        self.assertEqual(result['status'],'REWRITE_REQUIRED')
        self.assertFalse(path.exists())

    def test_echo_097_matches_samples_and_historical_policy_still_blocks(self):
        native=self.data['measurements'][0]['native_audio']['path']
        frames=math.floor(48000/.97)
        result=fit_native(native,self.root/'echo_097.wav',frames,speaker='HOST_B')
        self.assertEqual(result['status'],'FITTED_CANDIDATE')
        self.assertEqual(result['final_frames'],frames)
        historical=copy.deepcopy(DEFAULT_POLICY)
        historical['speaker_min_tempo']={'HOST_B':1.0}
        path=self.root/'echo_historical_097.wav'
        self.assertEqual(fit_native(native,path,frames,historical,speaker='HOST_B')['status'],'REWRITE_REQUIRED')
        self.assertFalse(path.exists())

    def test_language_caps_shape_common_window_and_fit(self):
        frames={'zh':48000,'ja':54000,'en':48000}
        self.assertFalse(common_window(frames,speaker='HOST_A')['feasible'])
        historical=copy.deepcopy(DEFAULT_POLICY)
        historical['language_max_tempo']={}
        self.assertTrue(common_window(frames,historical,speaker='HOST_A')['feasible'])
        native=self.data['measurements'][0]['native_audio']['path']
        for lang in ('ja','en'):
            path=self.root/f'{lang}_106.wav'
            self.assertEqual(fit_native(native,path,math.ceil(48000/1.06),speaker='HOST_A',language=lang)['status'],'REWRITE_REQUIRED')
            self.assertFalse(path.exists())
        result=fit_native(native,self.root/'zh_106.wav',math.ceil(48000/1.06),speaker='HOST_A',language='zh')
        self.assertEqual(result['status'],'FITTED_CANDIDATE')

    def test_language_cap_blocks_formal_lock(self):
        m=next(m for m in self.data['measurements'] if m['language']=='ja')
        m['native_frames']=50880; m['tempo']=1.06
        for m in self.data['measurements']:
            m['script_sha256']=script_hash(self.data)
            m['clock_sha256']=clock_hash(self.data)
        result=audit(self.data)
        self.assertIn('TEMPO_OUTSIDE_ALLOWED_RANGE',[w['code'] for w in result['warnings']])
        self.assertFalse(result['eligible_clock_lock'])

    def test_identity_tempo_preserves_approved_wave_bit_exactly(self):
        native=self.root/'approved_performance.wav'
        samples=array('h',(round(8000*math.sin(2*math.pi*237*n/48000)*(0.6+0.4*math.sin(n/173))) for n in range(48000)))
        with wave.open(str(native),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(samples.tobytes())
        destination=self.root/'identity_delivery.wav'
        result=fit_native(native,destination,48000,speaker='HOST_A',language='zh')
        self.assertEqual(result['status'],'FITTED_CANDIDATE')
        self.assertEqual(native.read_bytes(),destination.read_bytes())
        self.assertEqual(result['final_frames'],48000)

    def test_echo_slowdown_blocks_formal_lock(self):
        self.data['lines'][0]['speaker']='HOST_B'
        m=self.data['measurements'][0]
        m['native_frames']=46080; m['tempo']=.96
        for m in self.data['measurements']:
            m['script_sha256']=script_hash(self.data)
            m['clock_sha256']=clock_hash(self.data)
        result=audit(self.data)
        self.assertIn('TEMPO_OUTSIDE_ALLOWED_RANGE',[w['code'] for w in result['warnings']])
        self.assertFalse(result['eligible_clock_lock'])

if __name__=='__main__': unittest.main()
