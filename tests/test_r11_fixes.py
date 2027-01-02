import unittest, llm_qa
class R11(unittest.TestCase):
 def test_fallback_professional(self):
  out=llm_qa.build_retrieval_fallback("退貨政策",[{"doc":"退貨指引","text":"退貨政策：7日內提出退貨，3個工作天退款。"}])
  self.assertNotIn("未能生成",out);self.assertIn("【來源：",out);self.assertTrue(llm_qa.is_retrieval_fallback(out))
 def test_retry_categories(self):
  self.assertIn("provider_unavailable",llm_qa._RETRY_NEXT_MODEL)
  self.assertIn("rate_limited",llm_qa._RETRY_NEXT_MODEL)  # r16 路由器重試一次
  self.assertNotIn("quota_exhausted_daily",llm_qa._RETRY_NEXT_MODEL)
 def test_app_hooks(self):
  s=open("app_full.py",encoding="utf-8").read()
  for x in ["clicked_tx_","_snapshot_restored_for","_sup_map","2027.01.02-r17"]:self.assertIn(x,s)
if __name__=="__main__":unittest.main()
