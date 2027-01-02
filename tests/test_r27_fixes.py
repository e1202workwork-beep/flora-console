import unittest
from aggregate_tools import answer_query
from approval_tools import pending_approvals
class R27(unittest.TestCase):
 def test_no_session_direct_access(self):
  s=open('app_full.py',encoding='utf-8').read()
  self.assertNotIn('st.session_state.session_token:',s)
  self.assertIn('_allowed_levels_now = tuple(allowed_levels())',s)
  self.assertIn('granted_folders=_granted_folders_now',s)
 def test_customer_excludes_test(self):
  t={'CRM':[{'客戶名稱':'TEST-R23-001'},{'客戶名稱':'TEST-R23-001B'}],'Sales':[],'Sales棺材':[]}
  self.assertIn('共 0 間',answer_query('客戶總數',t))
 def test_demo_pending_filtered_by_app(self):
  s=open('app_full.py',encoding='utf-8').read()
  self.assertIn('if not _demo_mode() and not _wants_demo:',s)
 def test_doc_total_lines(self):
  s=open('app_full.py',encoding='utf-8').read()
  self.assertIn('_order_doc_total = _lt_doc(_doc_lines)',s)
 def test_version(self):
  self.assertIn('2027.01.02-r27',open('app_full.py',encoding='utf-8').read())
