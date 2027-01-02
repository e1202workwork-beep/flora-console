import unittest
import llm_qa as L

META_LINES = [
    "授權 folder 嘅全文分段俾 AI，同時入索引。",
    "Authorized folder content is indexed for AI.",
    "Confidential WhatsApp 對話要成段睇先俾到意見。",
    "呢段係 Confidential 資料，唔好出街。",
    "r18 behavior: 查詢結果過濾內部文字。",
    "AI indexing 會將全文入索引。",
    "WhatsApp reference: 群組訊息原文。",
]

class R22(unittest.TestCase):
    def test_meta_sentences_filtered_policy_kept(self):
        for line in META_LINES:
            out = L.strip_internal_notes(
                "退貨指引", line + "\n退貨7日內提出，收到後3個工作天退款。")
            for bad in ("授權", "folder", "Confidential", "WhatsApp",
                        "r18", "indexing", "入索引", "Authorized"):
                self.assertNotIn(bad, out, line)
            self.assertIn("7日", out, line)
            self.assertIn("3個工作天", out, line)

    def test_unlabeled_excerpt_suppressed(self):
        # 出處清洗後冇標籤 (2nd_brain_master) 嘅摘錄唔出
        ctx = [{"doc": "2nd_brain_master (google doc 索引)",
                "text": "退貨7日內提出，收到後3個工作天退款。"}]
        out = L.build_retrieval_fallback("退貨指引", ctx)
        self.assertNotIn("7日", out)
        # 有標籤照出, meta 行唔出
        ctx = [{"doc": "退貨指引",
                "text": META_LINES[0] + " 退貨7日內提出，收到後3個工作天退款。"}]
        out = L.build_retrieval_fallback("退貨指引", ctx)
        self.assertIn("【來源：退貨指引】", out)
        self.assertIn("7日", out)
        self.assertNotIn("授權", out)
        self.assertNotIn("入索引", out)

    def test_app_render_guards(self):
        s = open("app_full.py", encoding="utf-8").read()
        self.assertIn("2027.01.02-r25", s)
        self.assertIn("_clean_stream", s)
        self.assertIn("無標籤摘錄唔出", s)
        self.assertIn("答案上方無標籤摘錄/meta 行唔出", s)

if __name__ == "__main__":
    unittest.main()
