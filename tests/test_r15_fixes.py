import unittest
class R15(unittest.TestCase):
 def test_policy_fallback_no_internal_note_or_paths(self):
  from llm_qa import build_retrieval_fallback,is_retrieval_fallback
  ans=build_retrieval_fallback("退貨政策",[{"doc":"/home/x/knowledge_docs/退貨指引.txt","text":"退貨政策見 /home/x/knowledge_docs/退貨指引.txt，7日內提出，3個工作天退款。"}])
  self.assertTrue(ans.startswith("【來源：退貨指引.txt】"),ans)
  for x in ["/home/","knowledge_docs","管理員診斷","耗時","快取","以下為","未能生成"]:
   self.assertNotIn(x,ans)
  self.assertTrue(is_retrieval_fallback(ans))
  s=open('app_full.py',encoding='utf-8').read()
  for x in ["_admin_notes","管理員診斷：key","**來源原文摘錄**","耗時 {_agg_ms}","耗時 {_ai_ms}"]:
   self.assertNotIn(x,s)
 def test_blank_problem_reports_not_counted(self):
  from problem_reports import normalize_rows,pending_count,append_report
  blank={"時間":"2027-01-02","用戶":"","頁面／部門":"查詢","問題描述":"  ","聯絡方法":"","狀態":"待處理"}
  real=dict(blank,問題描述="查詢壞咗")
  rows=[blank]*2400+[real,dict(real,問題描述="另一單",狀態="已解決")]
  self.assertEqual(len(normalize_rows(rows)),2)
  self.assertEqual(pending_count(rows),1)
  self.assertEqual(len(append_report([blank],real)),1)
 def test_version(self):
  s=open('app_full.py',encoding='utf-8').read();self.assertIn('2027.01.02-r26',s)
if __name__=='__main__':unittest.main()
