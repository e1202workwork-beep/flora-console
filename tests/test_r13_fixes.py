import unittest
import pandas as pd
class R13(unittest.TestCase):
 def setUp(self): self.s=open('app_full.py',encoding='utf-8').read()
 def test_demo_toggle(self):
  from dashboard_tools import filter_demo_tables
  df=pd.DataFrame([{"Invoice No.":"DEMO-1","Customer":"示範公司 A"},{"Invoice No.":"INV-1","Customer":"真客"}])
  out,n=filter_demo_tables({"Sales":df}); self.assertEqual((len(out["Sales"]),n),(1,1))
  out,n=filter_demo_tables({"Sales":df},include_demo=True); self.assertEqual((len(out["Sales"]),n),(2,0))
  self.assertIn('包括示範（DEMO）數據',self.s)
 def test_notes_below_answer_admin_only(self):
  self.assertIn('_admin_notes = []',self.s)
  self.assertLess(self.s.index('show_cited_page_images(answer'),self.s.index('for _note in _admin_notes'))
  self.assertIn('if _is_admin and is_retrieval_fallback(answer):',self.s)
  # 診斷 caption 唔再直接 st.caption 喺答案上方
  self.assertNotIn('st.caption(\n                        "管理員診斷',self.s)
 def test_audit_drive(self):
  from action_log import merge_records,records_from_csv,records_to_csv
  a=[{"time":"2027-01-02 10:00:00","email":"a@x","action":"登入","detail":""}]
  self.assertEqual(records_from_csv(records_to_csv(a)),a)
  self.assertEqual(len(merge_records(a,a)),1)
  for x in ['_flush_audit_to_drive','"操作紀錄"','備份去公司 Drive']:
   self.assertIn(x,self.s)
 def test_supplier_delete_dropdown(self):
  self.assertIn('_d != "Procurement" or c in _cols',self.s)
 def test_version(self): self.assertIn('2027.01.02-r13',self.s)
if __name__=='__main__':unittest.main()
