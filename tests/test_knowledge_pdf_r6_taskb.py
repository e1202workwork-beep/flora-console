"""Task B (r6): PDF 知識查詢最差 1% — 合成文件本地測試。
涵蓋: 條目清單/分類實體索引、政策細節檢索 (同義詞/exact/計分)、
no-answer 明講冇唔彈候選、相似文件分辨、AI 失敗降級只出相關段落
+ 個人資料過濾、引用 on-topic、地址/付款/流程直接答、
展覽日期/地點/費用、AI 額度/模型路由診斷。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import knowledge as K  # noqa: E402
import llm_qa as L  # noqa: E402

DOCS = {
    "員工年假政策.txt": "Annual Leave Policy. Employees are entitled to "
                        "14 days of annual leave after one year.",
    "員工病假政策.txt": "Sick Leave Policy. 病假需要醫生證明。每年病假上限 120 日。",
    "退款政策.txt": "Refund Policy 退款: 七日內可申請全額退款, 原路退回需時 14 個工作天。",
    "退貨政策.txt": "Returns Policy 退貨: 未開封三十日內可退貨, 運費由客戶承擔。",
    "公司資料.txt": "Company address: Unit 1201, Harbour Centre, Wan Chai. "
                    "公司地址喺灣仔。",
    "付款資料.txt": "Payment methods: bank transfer, FPS, cheque. "
                    "付款方式包括轉數快同銀行轉賬。",
    "採購流程.txt": "採購流程: 第一步填申請表, 第二步主管審批, 第三步落單, 第四步驗收。",
    "IFA_Berlin_2026.txt": "IFA Berlin 2026 exhibition. Show dates: "
                           "4-8 September 2026. Venue: Messe Berlin. "
                           "Booth fee: EUR 320 per sqm.",
    "IFA_Berlin_2027.txt": "IFA Berlin 2027 exhibition. Show dates: "
                           "3-7 September 2027. Venue: Messe Berlin. "
                           "Booth fee: EUR 340 per sqm.",
    "香港電子展2027.txt": "香港電子展2027 展期 2027年10月12至15日, "
                          "地點亞洲國際博覽館, 參展費每平方米港幣 2950 元。",
    "茶水間通告.txt": "茶水間雪櫃逢星期五清理, 咖啡機每朝清洗。",
    "2026薪金表.txt": "薪金表內容不應出現喺清單俾冇 Finance 權限嘅人。",
}


class KnowledgeSearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=cls.db)
        K.index_text("機密合約.txt", "機密合約條款內容。",
                     level="Confidential", db_path=cls.db)

    def top(self, q, **kw):
        hits = K.search(q, db_path=self.db, top_n=5, **kw)
        return hits[0]["doc"] if hits else None

    def test_policy_detail_synonyms(self):
        # 英文文件, 中文口語問
        self.assertEqual(self.top("年假有幾多日"), "員工年假政策.txt")
        self.assertEqual(self.top("病假要唔要醫生證明"), "員工病假政策.txt")
        self.assertEqual(self.top("退款要幾耐"), "退款政策.txt")
        self.assertEqual(self.top("退貨運費邊個俾"), "退貨政策.txt")
        self.assertEqual(self.top("annual leave entitlement"),
                         "員工年假政策.txt")

    def test_address_payment_process_direct(self):
        self.assertEqual(self.top("公司地址係邊"), "公司資料.txt")
        self.assertEqual(self.top("點樣付款"), "付款資料.txt")
        self.assertEqual(K.direct_answer_intent("公司地址係邊"), "address")
        self.assertEqual(K.direct_answer_intent("點樣付款"), "payment")
        self.assertEqual(K.direct_answer_intent("採購流程係點"), "process")
        # 直接答問題唔彈候選, 就算展覽會範圍/信心低
        self.assertFalse(K.needs_two_stage(
            "展覽會", "公司地址係邊", ["IFA 2026", "IFA 2027"], "low"))
        self.assertFalse(K.needs_two_stage(
            "Finance", "點樣付款", ["付款資料", "退款政策"], "low"))
        self.assertFalse(K.needs_two_stage(
            "Procurement", "採購流程係點", ["採購流程", "離職流程"], "low"))
        # 展覽專屬流程唔係公司單一答案
        self.assertIsNone(K.direct_answer_intent("展覽會搭建流程係點"))

    def test_exhibition_date_place_fee(self):
        self.assertEqual(self.top("IFA Berlin 2027 幾時舉行"),
                         "IFA_Berlin_2027.txt")
        self.assertEqual(self.top("香港電子展2027喺邊度舉行"),
                         "香港電子展2027.txt")
        hits = K.search("參展費幾多", db_path=self.db, top_n=5)
        self.assertTrue(hits)  # 英文 booth fee 文件都要搵到
        self.assertEqual(self.top("exhibition fee"),
                         K.search("exhibition fee", db_path=self.db)[0]["doc"])

    def test_similar_docs_ambiguous_not_high(self):
        hits = K.search("exhibition fee", db_path=self.db, top_n=5)
        self.assertEqual(K.assess_confidence(hits, "exhibition fee"), "low")
        hits = K.search("IFA 幾時舉行", db_path=self.db, top_n=5)
        self.assertEqual(K.assess_confidence(hits, "IFA 幾時舉行"), "low")
        # 同品牌唔同年份未指明年份: 出候選; 指明 2027: 唔使揀
        cands = K.entity_candidates(
            "IFA 幾時舉行", ["IFA Berlin 2026", "IFA Berlin 2027"])
        self.assertEqual(len(cands), 2)
        self.assertEqual(K.entity_candidates(
            "IFA Berlin 2027 幾時", ["IFA Berlin 2026", "IFA Berlin 2027"]),
            [])
        # 版本檔合併做一個實體
        self.assertEqual(K.entity_base_name("退款政策_v2.txt"), "退款政策")
        self.assertEqual(len(K.entity_candidates(
            "政策講咩", ["退款政策_v1", "退款政策_v2", "退貨政策"])), 2)

    def test_no_answer_plain_no_candidates(self):
        hits = K.search("公司有冇太空船保險政策", db_path=self.db, top_n=5)
        self.assertFalse(K.results_have_answer(hits))
        gate = K.knowledge_gate("公司有冇太空船保險政策", hits,
                                ["茶水間通告", "公司資料"], scope="其他",
                                confidence="low")
        self.assertEqual(gate["action"], "none")
        self.assertFalse(K.needs_two_stage(
            "其他", "太空船保險", ["茶水間通告", "公司資料"], "low",
            results=hits))

    def test_list_entries_and_entity_index(self):
        entries = K.list_knowledge_entries(
            self.db, allowed_depts=["HR", "Finance"])
        docs = [e["doc"] for e in entries]
        self.assertIn("員工年假政策.txt", docs)
        self.assertNotIn("機密合約.txt", docs)  # Confidential 未解鎖唔列
        # 薪金文件: 冇 Finance 權限連名都唔出
        entries_hr = K.list_knowledge_entries(self.db, allowed_depts=["HR"])
        self.assertNotIn("2026薪金表.txt",
                         [e["doc"] for e in entries_hr])
        self.assertIn("2026薪金表.txt", docs)
        idx = K.entity_index(self.db, allowed_depts=["HR", "Finance"])
        self.assertIn("HR", idx)
        self.assertIn("展覽會", idx)
        self.assertTrue(K.is_list_question("知識庫有咩文件"))
        self.assertTrue(K.is_list_question("列出全部文件"))
        ans = K.list_answer(idx, "知識庫有咩文件")
        self.assertIn("員工年假政策", ans)
        self.assertIn("IFA_Berlin_2027", ans)
        self.assertEqual(K.list_answer({}, "知識庫有咩文件"),
                         "知識庫入面冇文件。")

    def test_classify(self):
        self.assertEqual(K.classify_doc("香港電子展2027.txt"), "展覽會")
        self.assertEqual(K.classify_doc("員工年假政策.txt"), "HR")
        self.assertEqual(K.classify_doc("退款政策.txt"), "Finance")
        self.assertEqual(K.classify_doc("公司資料.txt"), "Admin")
        self.assertEqual(K.classify_doc("採購流程.txt"), "Procurement")


CTX = [
    {"doc": "個人資料.txt",
     "text": "陳大文 出生日期 1990-01-01\n住址: 沙田某街1號\n"
             "電話 91234567 電郵 chan@example.com 身份證 A123456(7)\n"
             "信用卡 4111 1111 1111 1111\n退款需時 14 個工作天。"},
    {"doc": "茶水間通告.txt", "text": "茶水間雪櫃逢星期五清理。"},
    {"doc": "退款政策.txt",
     "text": "前言 " * 200 + "退款需時 14 個工作天, 原路退回。"},
]


class LlmQaTest(unittest.TestCase):
    def setUp(self):
        L._reset_llm_state()

    def tearDown(self):
        L._reset_llm_state()

    def test_fallback_relevant_only_and_personal_filtered(self):
        fb = L.build_retrieval_fallback("退款要幾耐", CTX)
        self.assertIn("退款政策.txt", fb)
        self.assertIn("14 個工作天", fb)  # 摘錄窗口拎到段尾答案
        self.assertNotIn("茶水間", fb)    # 無關段落唔出
        self.assertNotIn("91234567", fb)
        self.assertNotIn("chan@example.com", fb)
        self.assertNotIn("A123456", fb)
        self.assertNotIn("4111", fb)
        self.assertNotIn("1990-01-01", fb)
        self.assertNotIn("沙田某街", fb)

    def test_no_relevant_context_plain_none_no_ai_call(self):
        calls = []

        def boom(*a, **k):
            calls.append(1)
            raise AssertionError("唔應該打模型")

        with mock.patch.object(L, "_call_model", boom), \
                mock.patch.object(L, "get_api_key", return_value="sk-or-x"):
            ans, _ = L.ask_llm("太空船保險政策講咩", CTX)
        self.assertEqual(ans, "資料入面搵唔到相關內容。")
        self.assertEqual(calls, [])
        fb = L.build_retrieval_fallback("太空船保險政策講咩", CTX)
        self.assertEqual(fb, "資料入面搵唔到相關內容。")

    def test_citations_on_topic(self):
        ans, bad = L.verify_citations(
            "公司地址喺灣仔【來源: 茶水間通告.txt】", CTX,
            question="公司地址係邊")
        self.assertNotIn("茶水間通告", ans.split("⚠")[0])
        self.assertTrue(bad)
        ans2, bad2 = L.verify_citations(
            "退款需時14日【來源: 退款政策.txt】", CTX, question="退款要幾耐")
        self.assertIn("退款政策.txt", ans2)
        self.assertEqual(bad2, [])
        # 短名唔誤配
        _a, bad3 = L.verify_citations(
            "日期係9月【來源: IFA】",
            [{"doc": "IFA_Berlin_2027.txt", "text": "IFA dates September"}],
            question="IFA 日期")
        self.assertTrue(bad3)

    def test_direct_clarification_suppressed_and_retried(self):
        self.assertIsNone(L.parse_clarification(
            "【需要揀選】\n你指邊一個?\n1. 公司地址\n2. 倉庫地址",
            question="公司地址係邊"))
        answers = iter([
            "【需要揀選】\n你指邊一個地址?\n1. 公司地址\n2. 倉庫地址",
            "公司地址喺灣仔。【來源: 公司資料.txt】"])

        class Resp:
            class choices:
                pass

        def fake(prompt, key, model, timeout, stream=False):
            text = next(answers)
            msg = type("M", (), {"content": text})()
            choice = type("C", (), {"message": msg})()
            return type("R", (), {"choices": [choice]})()

        ctx = [{"doc": "公司資料.txt", "text": "公司地址喺灣仔 Harbour Centre。"}]
        with mock.patch.object(L, "_call_model", fake), \
                mock.patch.object(L, "get_api_key", return_value="sk-or-x"):
            ans, _ = L.ask_llm("公司地址係邊", ctx)
            self.assertIn("灣仔", ans)
            self.assertIsNone(L.parse_clarification(ans, "公司地址係邊"))
            # 快取: 同問題+同段落唔再打模型
            ans2, _ = L.ask_llm("公司地址係邊", ctx)
            self.assertEqual(ans2, ans)
        self.assertEqual(L._CALL_STATS["clarification_retries"], 1)
        self.assertEqual(L._CALL_STATS["answer_cache_hits"], 1)

    def test_quota_routing_diagnosis(self):
        class E(Exception):
            status_code = 429
        cat, _s = L._classify_error(
            E("Rate limit exceeded: free-models-per-day limit"))
        self.assertEqual(cat, "quota_exhausted_daily")
        self.assertGreaterEqual(L._COOLDOWN_SECONDS[cat], 1800)
        diag = L.diagnose_llm_config()
        self.assertTrue(diag["routing"]["zero_retention_only"])
        self.assertTrue(diag["routing"]["intent_question_only"])
        self.assertEqual(diag["provider_prefs"],
                         {"data_collection": "deny", "zdr": True})
        self.assertIn("call_stats", diag)
        # 模型清單只准免費型號
        self.assertTrue(all(m.endswith(":free") or m == "openrouter/free"
                            for m in diag["models"]))


if __name__ == "__main__":
    unittest.main()
