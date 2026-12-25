from pathlib import Path
import copy,json,math,sys,tempfile,unittest,wave
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from voice_pace import make_provenance,validate,evaluate,text_hash,seal,generation_preflight,remove_zero_edges
from trilingual_timing import fit_native,common_window,choose_common_frames,clock_hash,tempo_bounds,DEFAULT_POLICY

class PaceChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.ctx={'id':'turn','speaker':'HOST_A','language':'zh','engine':'IndexTTS2.5','text_sha256':text_hash('同一句话'),'generation_fingerprint':seal({'reference':'controlled','seed':42})}
    def tearDown(self):self.tmp.cleanup()
    def wave(self,name,n):
        p=self.root/name
        with wave.open(str(p),'wb') as w:w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(b'\x01\x00'*n)
        return p
    def prov(self,b,n,factor):
        return make_provenance(self.wave('baseline.wav',b),self.wave('native.wav',n),context=self.ctx,native_control={'duration_factor':factor})
    def test_stacked_speed_fails_even_when_post_only_passes(self):
        p=self.prov(219166,201813,.9189)
        result=evaluate(p,188610,.95,1.1)
        self.assertAlmostEqual(result['post_tempo'],1.07,places=5)
        self.assertGreater(result['total_tempo'],1.16)
        self.assertIn('TOTAL_TEMPO_OUTSIDE_ALLOWED_RANGE',result['warnings'])
        dest=self.root/'formal.wav'
        fitted=fit_native(p['native']['audio']['path'],dest,188610,speaker='HOST_A',language='zh',pace_provenance=p)
        self.assertEqual(fitted['status'],'REWRITE_REQUIRED');self.assertFalse(dest.exists())
    def test_hidden_slowdown_fails(self):
        p=self.prov(48000,52000,1.08)
        r=evaluate(p,53000,.95,1.1)
        self.assertIn('TOTAL_TEMPO_OUTSIDE_ALLOWED_RANGE',r['warnings'])
    def test_no_baseline_withholds_output_and_common_window(self):
        native=self.wave('missing.wav',48000);dest=self.root/'missing_final.wav'
        self.assertEqual(fit_native(native,dest,48000)['warnings'],['PACE_PROVENANCE_MISSING'])
        self.assertFalse(dest.exists())
        self.assertFalse(common_window({'zh':48000,'ja':48000,'en':48000})['feasible'])
    def test_speed_variant_cannot_self_declare_default_baseline(self):
        n=self.wave('self.wav',48000)
        p=make_provenance(n,n,context=self.ctx,native_control={'duration_factor':.9189})
        self.assertTrue(validate(p))
    def test_wrong_baseline_control_rejected(self):
        p=self.prov(48000,44000,.92)
        p['baseline']['control']={'duration_factor':.92};p['sha256']=seal({k:v for k,v in p.items() if k!='sha256'})
        self.assertTrue(validate(p))
    def test_baseline_audio_or_text_change_invalidates_proof(self):
        p=self.prov(48000,48000,1.)
        self.assertTrue(validate(p,text='改词了'))
        self.wave('baseline.wav',48001)
        self.assertTrue(validate(p))

    def test_human_pace_rejection_overrides_numeric_pass(self):
        p=self.prov(48000,48000,1.)
        self.assertTrue(evaluate(p,48000,.95,1.1)['eligible'])
        p['listening_status']={'status':'REVISION_REQUESTED'}
        p['sha256']=seal({k:v for k,v in p.items() if k!='sha256'})
        r=evaluate(p,48000,.95,1.1)
        self.assertFalse(r['eligible'])
        self.assertIn('HUMAN_PACE_REVIEW_REQUIRED',r['warnings'])
    def test_baseline_bounds_participate_in_common_window(self):
        n={'zh':48000,'ja':48000,'en':48000}
        self.assertTrue(common_window(n,speaker='HOST_A',baseline_frames=n)['feasible'])
        self.assertFalse(common_window(n,speaker='HOST_A',baseline_frames={'zh':57600,'ja':48000,'en':48000})['feasible'])
    def test_native_timing_override_needs_human_performance_feedback(self):
        row={'id':'turn','speaker':'HOST_A','text':'同一句话','duration_factor':.92}
        self.assertTrue(generation_preflight(row))
        f=self.root/'feedback.json';f.write_text(json.dumps({'source':'HUMAN','id':'turn','text_sha256':text_hash(row['text']),'reason':'PERFORMANCE_REPAIR','human_message':'这一句原生表演拖慢，请做对照。'},ensure_ascii=False),encoding='utf-8')
        row.update(native_pace_reason='PERFORMANCE_REPAIR',native_pace_feedback_ref={'path':str(f),'sha256':__import__('hashlib').sha256(f.read_bytes()).hexdigest()})
        self.assertEqual(generation_preflight(row),[])
    def test_vox_rejects_index_duration_control(self):
        n=self.wave('vox.wav',48000);ctx={**self.ctx,'engine':'VoxCPM2','speaker':'HOST_B'}
        p=make_provenance(n,n,context=ctx,native_control={'duration_factor':.9})
        self.assertTrue(validate(p))

    def test_natural_clock_does_not_force_extra_speed(self):
        n={'zh':48000,'ja':48000,'en':48000}
        result=choose_common_frames(n,n,speaker='HOST_A')
        self.assertEqual(result['chosen_frames'],48000)

    def test_external_zero_trim_preserves_breath_and_internal_pause(self):
        source=self.root/'raw.wav';target=self.root/'active.wav'
        with wave.open(str(source),'wb') as w:
            w.setparams((1,2,48000,0,'NONE','not compressed'))
            w.writeframes(b'\0\0'*10+b'\x01\x00'+b'\0\0'*20+b'\x01\x00'+b'\0\0'*5)
        result=remove_zero_edges(source,target)
        self.assertEqual((result['start_frame'],result['end_frame']),(10,32))
        with wave.open(str(target),'rb') as w:self.assertEqual(w.getnframes(),22)

    def test_unhurried_intent_caps_speed_and_binds_clock(self):
        self.assertEqual(tempo_bounds(DEFAULT_POLICY,'HOST_A','zh','unhurried')[1],1.)
        data={'policy':{},'lines':[{'id':'turn','speaker':'HOST_A','slot_frames':48000,'gap_after_frames':0,'leading_frames':0,'trailing_frames':0}]}
        before=clock_hash(data)
        data['lines'][0]['pace_intent']='unhurried'
        self.assertNotEqual(before,clock_hash(data))
        p=self.prov(48000,48000,1.)
        fitted=fit_native(p['native']['audio']['path'],self.root/'fast.wav',46000,speaker='HOST_A',language='zh',pace_provenance=p,pace_intent='unhurried')
        self.assertEqual(fitted['status'],'REWRITE_REQUIRED')
        self.assertFalse((self.root/'fast.wav').exists())

if __name__=='__main__':unittest.main()
