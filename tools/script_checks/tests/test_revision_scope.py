import copy
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('scope',Path(__file__).resolve().parents[1]/'scripts/check_revision_scope.py')
scope=importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


class RevisionScopeTests(unittest.TestCase):
    def setUp(self):
        self.before={'episode':{'beats':[{'id':'a','locales':{'zh-CN':{'voice_text':'诶，我也想试。'}}},
                {'id':'b','performance':{'pause_after_ms':180},'locales':{'zh-CN':{'voice_text':'嗯？你说什么？'}}}]}}

    def test_allowed_change_package_input(self):
        after=copy.deepcopy(self.before)
        after['episode']['beats'][0]['locales']['zh-CN']['voice_text']='诶，我也想盖了。'
        result=scope.compare(self.before,{'script_payload':after},{'a'})
        self.assertEqual(result['scope_status'],'PASS')
        self.assertFalse(result['human_approval_inferred'])

    def test_protected_sound_word_removed(self):
        after=copy.deepcopy(self.before)
        after['episode']['beats'][1]['locales']['zh-CN']['voice_text']='你说什么？'
        self.assertEqual(scope.compare(self.before,after,{'a'})['unexpected_beat_ids'],['b'])

    def test_protected_cue_changed(self):
        after=copy.deepcopy(self.before)
        after['episode']['beats'][1]['performance']['pause_after_ms']=0
        self.assertEqual(scope.compare(self.before,after,{'a'})['scope_status'],'FAIL')

    def test_delete_add_and_reorder(self):
        after=copy.deepcopy(self.before)
        after['episode']['beats'].reverse()
        self.assertTrue(scope.compare(self.before,after,{'a','b'})['existing_order_changed'])
        after['episode']['beats']=[{'id':'c'}]
        result=scope.compare(self.before,after,{'a'})
        self.assertEqual(result['unexpected_beat_ids'],['b','c'])

    def test_duplicate_and_unknown(self):
        after=copy.deepcopy(self.before)
        after['episode']['beats'].append(after['episode']['beats'][0])
        with self.assertRaises(ValueError): scope.compare(self.before,after,{'a'})
        self.assertEqual(scope.compare(self.before,self.before,{'typo'})['scope_status'],'FAIL')


if __name__=='__main__': unittest.main()
