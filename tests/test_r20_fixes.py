import os,unittest
import llm_qa as L
class R20(unittest.TestCase):
 def test_exact_instruction_note_removed_render(self):
  txt="退貨7日內提出。WhatsApp 對話要成段睇先俾到意見，唔可以淨靠關鍵字段落。退款3個工作天。"
  out=L.strip_internal_notes("退貨",txt)
  self.assertIn("7日",out);self.assertIn("3個工作天",out)
  for bad in ("WhatsApp","成段睇","關鍵字段落"):self.assertNotIn(bad,out)
  out2=L._mask_answer("結論。對話要睇晒成段睇先俾意見。","意見")
  self.assertNotIn("成段睇",out2)
 def test_r18_context_filtering_restored(self):
  ctx=[{"doc":"對話.txt","authorized_full":True,"text":"WhatsApp對話記錄\n阿明應承交貨。folder入面有單。"}]
  out=L.filter_contexts_for_ai("俾意見",ctx)
  self.assertTrue(out);self.assertNotIn("WhatsApp",out[0]["text"]);self.assertNotIn("folder",out[0]["text"])
 def test_no_authorized_full_path(self):
  for f in ("app_full.py","llm_qa.py","knowledge.py"):
   s=open(f,encoding="utf-8").read();self.assertNotIn("authorized_full",s,f)
  s=open("app_full.py",encoding="utf-8").read()
  self.assertIn("min(len(text), 120000)",s);self.assertIn("2027.01.02-r26",s)
  self.assertTrue(os.path.exists("render.yaml"))
  self.assertIn("Render",open("DEPLOY.md",encoding="utf-8").read())
if __name__=="__main__":unittest.main()
