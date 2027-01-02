import unittest
import llm_qa as L
import knowledge as K

BAD = ("whatsapp", "folder", "資料夾", "confidential/", "shared/",
       "文字來源", "內部備註", "原資料夾")

class R18(unittest.TestCase):
    def assertClean(self, out):
        low = str(out).lower()
        for b in BAD:
            self.assertNotIn(b, low, out)

    def test_fallback_confidential_whatsapp_doc(self):
        ctx = [{"doc": "Confidential / whatsapp / 退貨指引.txt",
                "text": "【資料夾/展會: IFAGM】退貨政策：7日內提出，"
                        "收到後3個工作天退款。WhatsApp文字來源話同事跟進。"
                        "文件保留於原資料夾。內部備註：唔好俾客睇。"}]
        out = L.build_retrieval_fallback("退貨政策", ctx)
        self.assertIn("7日", out); self.assertClean(out)

    def test_index_metadata_stripped(self):
        txt = ("【來源】Drive 檔案：退貨指引.pdf 【時間】2026-08-25 "
               "【備註】檔案保留於原資料夾\n退貨要7日內提出。")
        out = L.strip_internal_notes("退貨", txt)
        self.assertIn("7日", out); self.assertClean(out)
        self.assertNotIn("Drive", out)

    def test_mixed_sentence_keeps_policy(self):
        out = L.strip_internal_notes(
            "退貨", "退貨7日內提出，WhatsApp群組訊息話同事跟進，退款3個工作天。")
        self.assertIn("7日", out); self.assertIn("3個工作天", out)
        self.assertClean(out)

    def test_answer_citation_label_cleaned(self):
        out = L._mask_answer(
            "7日內退貨。【來源: Confidential/whatsapp/退貨指引.txt】", "退貨")
        self.assertIn("退貨指引", out); self.assertClean(out)

    def test_clean_source_label(self):
        self.assertEqual(L.clean_source_label(
            "Confidential / whatsapp / 退貨指引.txt"), "退貨指引.txt")
        self.assertEqual(L.clean_source_label("whatsapp"), "")
        self.assertEqual(L.clean_source_label(
            "2nd_Brain_Master (Google Doc 索引)"), "")

    def test_filter_contexts_doc_and_text(self):
        ctx = L.filter_contexts_for_ai("退貨", [
            {"doc": "confidential/whatsapp/退貨指引",
             "text": "退貨7日。來源：WhatsApp文字。"}])
        self.assertEqual(ctx[0]["doc"], "退貨指引")
        self.assertClean(ctx[0]["text"])

    def test_entity_candidate_label(self):
        self.assertEqual(
            K.entity_base_name("Confidential/whatsapp/退貨指引.txt"),
            "退貨指引")
        out = K.list_answer([{"category": "其他",
                              "entity": "whatsapp 退貨指引",
                              "doc": "confidential/whatsapp/退貨指引"}])
        self.assertClean(out)

    def test_app_render_paths(self):
        s = open("app_full.py", encoding="utf-8").read()
        self.assertIn("2027.01.02-r23", s)
        self.assertIn("_clean_query_render(_agg_ans)", s)
        self.assertIn("_clean_query_render(list_answer", s)
        self.assertNotIn('label = folder.replace("confidential/"', s)
        self.assertNotIn("[data/sample_orders.xlsx]", s)
        self.assertNotIn("2nd_Brain_Master (Google Doc", s.split(
            "DOC_DISPLAY_NAMES")[1].split("def doc_display_name")[0]
            .replace("2nd_Brain_Master (Google Doc 索引)", "")
            .replace("2nd_Brain_Master (Google Doc 全文)", ""))

if __name__ == "__main__":
    unittest.main()
