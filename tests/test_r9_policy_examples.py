"""r9 後續: 政策問句召回 / 例子問題 / AI 失敗摘錄去重。
跑法: python3 -m unittest tests.test_r9_policy_examples -v
合成文件, 唔掂真數據, 唔 bump version。"""
import copy
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import knowledge as K  # noqa: E402
import llm_qa as L  # noqa: E402
from aggregate_tools import (answer_query, is_bare_name_query,  # noqa: E402
                             looks_like_numeric_query, needed_tables)
from i18n import STRINGS  # noqa: E402
from tests.test_r9_query import TABLES, TODAY  # noqa: E402

# 政策段落喺手冊入面, 檔名冇主題詞 (之前關鍵字/問句都俾相關性閘擋走)
DOCS = {
    "員工手冊.pdf.txt":
        "第5頁 假期安排: 年假14日, 病假連續兩日以上要醫生紙。\n"
        "第9頁 退貨及退款安排: 客戶收貨後七日內可申請退貨, "
        "未開封全額退款, 原路退回需時三個工作天, 運費由客戶承擔。",
    "訂單流程.txt": "訂單流程: 收到訂單後確認庫存, 出發票, 收款後安排出貨。",
    "項目進度.txt": "項目進度: 第一期已完成, 第二期進行中。",
    "茶水間通告.txt": "茶水間雪櫃逢星期五清理, 退貨表格同退款表格放喺茶水間, "
                      "公司地址附近有超市。",
    "部門職責.txt": "部門範圍: HR負責招聘同假期, Admin負責合約同辦公室。",
}
CTX = [{"doc": n, "text": t} for n, t in DOCS.items()]


class PolicyQuestionFormTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=cls.db)

    def test_policy_question_forms_recall_handbook_section(self):
        for q in ("退貨政策係點", "公司退貨政策係點", "公司退款政策是什麼",
                  "乜嘢係退貨政策", "講下退貨政策", "退貨指引係點",
                  "what is the returns policy"):
            hits = K.search(q, db_path=self.db, top_n=5)
            self.assertTrue(hits, q)
            self.assertEqual(hits[0]["doc"], "員工手冊.pdf.txt", q)
            fb = L.build_retrieval_fallback(q, CTX)
            self.assertIn("三個工作天", fb, q)
            self.assertNotIn("茶水間", fb, q)

    def test_leave_policy_question_form(self):
        for q in ("假期政策係點", "公司假期政策係點", "年假政策係點"):
            fb = L.build_retrieval_fallback(q, CTX)
            self.assertIn("年假14日", fb, q)
            self.assertNotIn("HR負責招聘", fb, q)

    def test_mention_without_policy_value_still_excluded(self):
        tea = [c for c in CTX if c["doc"] == "茶水間通告.txt"]
        self.assertEqual(L.build_retrieval_fallback("退貨政策係點", tea),
                         "資料入面搵唔到相關內容。")
        dept = [c for c in CTX if c["doc"] == "部門職責.txt"]
        self.assertEqual(L.build_retrieval_fallback("假期政策係點", dept),
                         "資料入面搵唔到相關內容。")

    def test_nonexistent_policy_still_not_found(self):
        fb = L.build_retrieval_fallback("太空船保險政策係點", CTX)
        self.assertEqual(fb, "資料入面搵唔到相關內容。")


class ExampleQueriesTest(unittest.TestCase):
    EXAMPLES = ("訂單流程", "退貨指引", "項目進度",
                "order process", "returns", "project status")

    def test_examples_route_to_knowledge_not_customer_lookup(self):
        for q in self.EXAMPLES:
            self.assertFalse(is_bare_name_query(q), q)
            self.assertEqual(needed_tables(q), [], q)
            self.assertFalse(looks_like_numeric_query(q), q)
            self.assertIsNone(
                answer_query(q, copy.deepcopy(TABLES), today=TODAY), q)

    def test_examples_recall_matching_docs(self):
        db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=db)
        expect = {"訂單流程": "確認庫存", "退貨指引": "三個工作天",
                  "項目進度": "第一期已完成", "order process": "確認庫存",
                  "returns": "三個工作天", "project status": "第一期已完成"}
        for q, needle in expect.items():
            hits = K.search(q, db_path=db, top_n=5)
            self.assertTrue(hits, q)
            self.assertIn(needle, L.build_retrieval_fallback(q, CTX), q)

    def test_placeholder_no_longer_promises_examples(self):
        for lang, label in STRINGS["question"].items():
            for example in ("訂單流程", "退貨指引", "項目進度",
                            "order process", "project status"):
                self.assertNotIn(example, label, (lang, label))

    def test_numeric_return_question_still_numeric(self):
        self.assertTrue(looks_like_numeric_query("退貨訂單幾多張"))
        self.assertNotEqual(needed_tables("退貨訂單幾多張"), [])


class FallbackDedupTest(unittest.TestCase):
    TEXT = ("Returns Policy 退貨: 未開封三十日內可退貨, "
            "運費由客戶承擔, 退款原路退回需時三個工作天。")

    def test_same_excerpt_via_different_docs_shown_once(self):
        ctx = [{"doc": "退貨政策", "text": self.TEXT},
               {"doc": "退貨政策.txt", "text": self.TEXT},
               {"doc": "退貨政策_Summary.txt", "text": self.TEXT[:50]},
               {"doc": "索引全文", "text": "條目: 退貨政策\n" + self.TEXT},
               {"doc": "員工手冊", "text": "第9頁 " + self.TEXT}]
        fb = L.build_retrieval_fallback("退貨政策係點", ctx)
        self.assertEqual(fb.count("三十日"), 1, fb)
        ranked = L.rank_contexts("退貨政策係點", ctx)
        texts = [c["text"] for c in ranked]
        self.assertEqual(texts.count(self.TEXT), 1, texts)

    def test_distinct_excerpts_not_deduped(self):
        ctx = [{"doc": "退貨政策.txt", "text": self.TEXT},
               {"doc": "員工手冊.pdf.txt",
                "text": "退貨安排補充: 換貨需時五個工作天, "
                        "保養期內維修免費, 運費由公司承擔。"}]
        fb = L.build_retrieval_fallback("退貨政策係點", ctx)
        self.assertIn("三十日", fb)
        self.assertIn("五個工作天", fb)


if __name__ == "__main__":
    unittest.main()
