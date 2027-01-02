import unittest,pandas as pd
class R14(unittest.TestCase):
 def test_pending_blank_not_counted(self):
  from dashboard_tools import build_dashboard
  rows=[{"客戶":"","單號":"","金額":"","日期":"","狀態":""}]*2400+[{"客戶":"甲","單號":"A1","金額":"100","日期":"2027-01-01","狀態":"待確認"},{"客戶":"乙","單號":"A2","金額":"200","日期":"2027-01-01","狀態":"待確認"}]
  d=build_dashboard({"待確認收款":pd.DataFrame(rows)})
  self.assertTrue(any("待確認收款 2 筆" in a for a in d["alerts"]),d["alerts"])
  from aggregate_tools import answer_query
  ans=answer_query("待確認收款有幾多筆",{"待確認收款":rows})
  self.assertIn("2 筆",ans);self.assertNotIn("2402",ans)
 def test_no_internal_note(self):
  from llm_qa import build_retrieval_fallback,is_retrieval_fallback
  ans=build_retrieval_fallback("退貨政策",[{"doc":"退貨指引","text":"退貨政策：7日內提出退貨，收到後3個工作天退款。"}])
  self.assertTrue(ans.startswith("【來源："),ans)
  self.assertNotIn("以下為",ans);self.assertTrue(is_retrieval_fallback(ans))
  s=open('app_full.py',encoding='utf-8').read()
  self.assertNotIn('以下為相關來源原文摘錄',s)
 def test_audit_auto(self):
  s=open('app_full.py',encoding='utf-8').read()
  self.assertIn('自動備份去公司 Drive',s);self.assertIn('自動備份：立即備份一次',s)
  self.assertIn('2027.01.02-r19',s)
if __name__=='__main__':unittest.main()
