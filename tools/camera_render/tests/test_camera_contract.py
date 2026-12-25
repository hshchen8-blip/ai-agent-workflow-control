import copy,importlib.util,json,sys,tempfile,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE));import camera_contract as c

class CameraContractTest(unittest.TestCase):
    def test_material_intent_cannot_silently_default_to_main(self):
        for value in (None,'','show the material','screen_ctu'):
            with self.assertRaisesRegex(c.CameraError,'CAMERA_INTENT_REQUIRED'):c.resolve_camera('MATERIAL_ON_SCREEN','HOST_B',value)
        self.assertEqual(c.resolve_camera('MATERIAL_ON_SCREEN','HOST_B','cohost_screen'),'CAM_TALK_MAIN_V2')

    def fixture(self,d):
        scene=d/'scene.blend';scene.write_bytes(b'fixture')
        script={'episode':{'beats':[{'id':'a','beat_type':'dialogue','editing':{'shot':'MATERIAL_ON_SCREEN','camera_intent':'screen_cut'}}]}}
        edit={'fps':30,'total_frames':60,'shots':[{'shot_id':'a','camera':'CAM_SCREEN_CUT_43','f0':0,'f1':60}]}
        manifest={'pins':{'scene':c.pin(scene)},'cameras':[{'shot_id':'a','camera':'CAM_SCREEN_CUT_43','frame_start':0,'frame_end':60}],'findings':[]}
        paths=[]
        for name,obj in [('script',script),('edit',edit),('manifest',manifest)]:
            path=d/(name+'.json');c.write(path,obj);paths.append(path)
        return script,edit,manifest,paths

    def test_actual_camera_mismatch_and_middle_push_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            script,edit,manifest,_=self.fixture(Path(t));manifest['cameras'][0]['camera']='CAM_TALK_MAIN_V2'
            self.assertTrue(any('COMPILED_CAMERA_MISMATCH' in e for e in c.mapping_errors(script,edit,manifest)))
            manifest['cameras'][0].update(camera='CAM_SCREEN_CUT_43',camera_move={'type':'PUSH'})
            self.assertIn('COMPILED_SCREEN_PUSH_FORBIDDEN',c.mapping_errors(script,edit,manifest))

    def test_screen_plan_has_no_character_foreground_and_master_changes_block(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);_,_,_,paths=self.fixture(d);plan=c.make_plan(*paths)
            self.assertEqual([(j['mode'],j['visible_hosts']) for j in plan['jobs']],[('plate',[])])
            (d/'scene.blend').write_bytes(b'new master')
            with self.assertRaisesRegex(c.CameraError,'STALE_SCENE_MASTER'):c.make_plan(*paths)
            with self.assertRaisesRegex(c.CameraError,'STALE_RENDER_INPUT'):c.verify_pins(plan)

    def test_receipts_need_real_execution_matching_camera_culling_and_files(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);_,_,_,paths=self.fixture(d);plan=c.make_plan(*paths);job=plan['jobs'][0];image=d/'frame.png';image.write_bytes(b'fixture frame')
            row={'job_id':job['job_id'],'status':'RENDERED','camera':job['camera'],'plan_sha256':c.plan_digest(plan),'visible_hosts':[],'skip_hosts':['HOST_A','HOST_B'],'offscreen_meshes_still_renderable':{'HOST_A':0,'HOST_B':0},'files':[c.pin(image)]};receipt={'plan_sha256':c.plan_digest(plan),'jobs':[row]}
            self.assertEqual(c.validate_receipt(plan,receipt),[])
            for field,value,expected in [('status','PLANNED','RENDER_CAMERA_OR_STATUS_MISMATCH'),('camera','CAM_TALK_MAIN_V2','RENDER_CAMERA_OR_STATUS_MISMATCH'),('offscreen_meshes_still_renderable',{'HOST_A':1,'HOST_B':0},'OFFSCREEN_HOST_NOT_CULLED')]:
                bad=copy.deepcopy(receipt);bad['jobs'][0][field]=value;self.assertTrue(any(expected in e for e in c.validate_receipt(plan,bad)))
            image.write_bytes(b'changed');self.assertTrue(any('SHA_MISMATCH' in e for e in c.validate_receipt(plan,receipt)))
            self.assertIn('RENDER_JOBS_INCOMPLETE',c.validate_receipt(plan,{'jobs':[]}))

if __name__=='__main__':unittest.main()
