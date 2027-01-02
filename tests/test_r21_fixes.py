import unittest
import llm_qa as L
LINE="授權 folder 嘅全文 (分段俾 AI, 唔好俾 16000 字截斷), 同時入索引。 WhatsApp 對話要成段睇先俾到意見, 唔可以淨靠關鍵字段落。"
class R21(unittest.TestCase):
 def test_line_removed_no_replacement(self):
  for txt in (LINE, LINE+"\n退貨7日內提出，3個工作天退款。",
              "退貨7日。"+LINE+"退款3個工作天。",
              LINE.replace("。",""), "唔好俾 16000 字截斷，同時入索引。退貨7日。"):
   out=L.strip_internal_notes("退貨指引",txt)
   for bad in ("授權","folder","WhatsApp","16000","同時入索引","成段睇","關鍵字段落","分段俾"):
    self.assertNotIn(bad,out,txt)
  out=L.strip_internal_notes("退貨指引",LINE+"\n退貨7日內提出，3個工作天退款。")
  self.assertIn("7日",out);self.assertIn("3個工作天",out)
 def test_stream_and_fallback(self):
  ctx=[{"doc":"退貨指引","text":LINE+" 退貨7日內提出，收到後3個工作天退款。"}]
  out=L.build_retrieval_fallback("退貨指引",ctx)
  self.assertNotIn("授權",out);self.assertIn("7日",out)
  s=open("app_full.py",encoding="utf-8").read()
  self.assertIn("2027.01.02-r23",s);self.assertIn("_local_strip",s)
  self.assertIn("order_matches.map",s);self.assertIn("_shown.map",s)
if __name__=="__main__":unittest.main()
