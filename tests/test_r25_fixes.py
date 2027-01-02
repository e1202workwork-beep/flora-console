import unittest
from datetime import date
from aggregate_tools import answer_query
from demo_data import DEMO_WORKSHEETS
from llm_qa import build_retrieval_fallback, canonical_document_answer

TODAY=date(2027,1,2)
def empty(): return {k:[] for k in DEMO_WORKSHEETS}
class R25(unittest.TestCase):
 def ans(self,q,t=None): return answer_query(q,t or empty(),today=TODAY) or ""
 def test_counts_empty(self):
  self.assertIn("0 張",self.ans("總共有幾多張訂單？"))
  self.assertIn("0 張",self.ans("最細金額訂單係邊張？"))
  self.assertIn("0 張",self.ans("最新訂單係邊張？"))
  self.assertIn("0 筆",self.ans("待確認收款有幾多筆、幾多錢？"))
  self.assertIn("0 張",self.ans("逾期未付有幾多筆、幾多錢？"))
 def test_nonexistent(self):
  out=self.ans("不存在有限公司未付幾多")
  self.assertIn("搵唔到",out); self.assertNotIn("HK$0",out)
 def test_colloquial(self):
  self.assertIn("逾期",self.ans("overdue"))
  self.assertIn("收入",self.ans("上個月入咗幾多？"))
  self.assertIn("0 張",self.ans("最大單係邊張？"))
 def test_pending_derived(self):
  t=empty(); t["Procurement入貨"]=[{"申請編號":"PR-1","項目":"用品","供應商":"供應商","申請金額":"100","流程狀態":"","老闆批核":""}]
  self.assertIn("共 1 張",self.ans("有幾多張採購單待批核？",t))
  self.assertIn("共 1 筆",self.ans("有咩要我批？",t))
 def test_document(self):
  ctx=[{"doc":"退貨指引","text":"裝修工程要先報價。客戶要在 7 日內提出退貨，貨品要保持完好。收到退貨後 3 個工作天內退款，退款金額以原訂單金額為準。展覽攤位另行安排。"}]
  for q in ("退貨指引","幾多日內可以退貨？","貨品已損壞可唔可以退？","退款金額點計？","退款"):
   out=canonical_document_answer(q,ctx) or build_retrieval_fallback(q,ctx)
   self.assertTrue("退貨" in out or "退款" in out); self.assertNotIn("裝修",out); self.assertNotIn("展覽",out)
if __name__=="__main__": unittest.main()
