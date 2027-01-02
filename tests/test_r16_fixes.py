import unittest
import llm_qa as L
CTX=[{"doc":"退貨指引","text":"退貨政策：7日內提出退貨，收到後3個工作天退款。文件放喺 Confidential folder 入面。WhatsApp 群組訊息話同事跟進。內部備註：唔好俾客睇。"}]
class R16(unittest.TestCase):
 def test_excerpt_filters_internal(self):
  out=L.build_retrieval_fallback("退貨政策",CTX)
  self.assertIn("7日",out)
  for bad in ("folder","WhatsApp","內部備註"): self.assertNotIn(bad,out)
 def test_question_asks_whatsapp_still_removed(self):
  # r18: 就算問題問 WhatsApp, 查詢結果都唔出 WhatsApp 文字來源
  out=L.strip_internal_notes("WhatsApp講咗咩退貨","WhatsApp訊息：7日退貨。folder喺Drive。")
  self.assertNotIn("WhatsApp",out); self.assertNotIn("folder",out)
 def test_retry_categories(self):
  self.assertIn("rate_limited",L._RETRY_NEXT_MODEL)
  self.assertNotIn("quota_exhausted_daily",L._RETRY_NEXT_MODEL)
  self.assertEqual(L.OPENROUTER_PROVIDER_PREFS,{"data_collection":"deny","zdr":True})
 def test_last_success_first(self):
  L._reset_llm_state(); L._record_success("openrouter/free",1,10)
  self.assertEqual(L._models_to_try()[0],"openrouter/free")
  L._reset_llm_state()
if __name__=="__main__": unittest.main()
