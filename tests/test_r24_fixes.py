import csv
import io
import re
import tempfile
import unittest
from datetime import date

from aggregate_tools import answer_query, clean_answer_text, needed_tables
from dashboard_tools import filter_demo_records, wants_demo_query
from demo_data import DEMO_WORKSHEETS
from knowledge import (delete_knowledge_doc, index_text, list_answer,
                       list_knowledge_entries, purge_test_knowledge_docs,
                       results_have_answer, search)
from llm_qa import build_retrieval_fallback, rank_contexts

TODAY = date(2027, 1, 2)


def demo_tables(slash=False):
    tables = {k: list(csv.DictReader(io.StringIO(v)))
              for k, v in DEMO_WORKSHEETS.items()}
    if slash:
        for rows in tables.values():
            for r in rows:
                for k, v in list(r.items()):
                    if isinstance(v, str) and re.fullmatch(r"20\d\d-\d\d-\d\d", v):
                        y, m, d = v.split("-")
                        r[k] = f"{int(m)}/{int(d)}/{y}"
    return tables


class R24Aggregate(unittest.TestCase):
    def ans(self, q, tables=None):
        return answer_query(q, tables or demo_tables(slash=True),
                            today=TODAY) or ""

    def test_slash_month_day_dates(self):
        self.assertIn("DEMO-1001", self.ans("最舊一張單係邊張"))
        self.assertIn("2026-11-03", self.ans("最舊一張單係邊張"))
        self.assertIn("DEMO-1013", self.ans("最新一張單係邊張"))
        self.assertIn("2026-12-08", self.ans("最新一張單係邊張"))
        self.assertIn("HK$42,700.00", self.ans("上個月其他產品開單幾多"))
        self.assertIn("HK$133,100.00", self.ans("2026年Q4其他產品開單幾多"))

    def test_smallest_and_fully_paid(self):
        self.assertIn("DEMO-1001", self.ans("最細一張單係邊張"))
        out = self.ans("邊啲單已全數付款")
        self.assertIn("已付清訂單", out)
        self.assertNotIn("DEMO-1013", out)

    def test_supplier_pending_contract_overdue_tasks(self):
        self.assertIn("最大供應商", self.ans("供應商邊間最大"))
        self.assertIn("待批採購申請共 1 張",
                      self.ans("有幾多張採購申請待批"))
        self.assertIn("待批准申請共 2 筆", self.ans("申請待批准有幾多"))
        self.assertIn("90 日內到期 1 份",
                      self.ans("合約90日內到期有幾多份"))
        self.assertIn("逾期事項共 0 項", self.ans("逾期事項有幾多"))

    def test_colloquial(self):
        self.assertIn("未付訂單共", self.ans("仲有幾多錢未收"))
        self.assertIn("逾期未付訂單共", self.ans("有冇單過期未俾錢"))
        self.assertIn("藍天科技有限公司", self.ans("邊間客最勁"))
        self.assertIn("%", self.ans("收咗幾多成"))
        self.assertIn("待批准申請", self.ans("有咩要我批"))
        out = self.ans("邊啲單要追")
        self.assertIn("逾期優先", out)
        self.assertIn("DEMO-1010", out)

    def test_partial_total_uses_lines(self):
        tables = demo_tables()
        tables["Sales"][4]["Amt"] = "4,800"  # 表頭快取錯, 明細 24,500
        out = self.ans("邊啲單部分付款", tables)
        self.assertIn("總額 HK$24,500.00", out)
        self.assertNotIn("總額 HK$4,800", out)

    def test_internal_wording_removed(self):
        out = self.ans("客戶總數幾多")
        for bad in ("訂單表直接計算", "CRM+Sales", "唔經 AI"):
            self.assertNotIn(bad, out)
        self.assertNotIn("唔經 AI", clean_answer_text(
            "共 HK$1。（由訂單表直接計算，唔經 AI。）"))

    def test_demo_filter(self):
        tables = {"Sales": [{"Invoice No.": "DEMO-1", "Customer": "示範公司"},
                            {"Invoice No.": "INV-1", "Customer": "真客戶"}]}
        kept, excluded = filter_demo_records(tables)
        self.assertEqual(excluded, 1)
        self.assertEqual(kept["Sales"][0]["Invoice No."], "INV-1")
        self.assertTrue(wants_demo_query("DEMO 訂單幾多"))
        self.assertFalse(wants_demo_query("訂單幾多"))


class R24Knowledge(unittest.TestCase):
    def setUp(self):
        self.db = tempfile.mktemp(suffix=".db")
        self.policy = open("knowledge_docs/退貨指引.txt",
                           encoding="utf-8").read()
        index_text("退貨指引.txt", self.policy, db_path=self.db)
        index_text("IFA展覽資料.txt",
                   "IFA exhibition venue opening hours booth fee return "
                   "to hall. Refund of booth deposit rules.",
                   db_path=self.db)
        self.ctx = [
            {"doc": "退貨指引", "text": self.policy},
            {"doc": "IFA展覽資料",
             "text": "IFA exhibition return to hall. Refund deposit."},
        ]

    def test_detail_questions_rank_policy_only(self):
        for q in ("幾多日內要退貨", "退貨貨品狀態要點", "退款要幾多日",
                  "退款金額點計", "買咗8日可唔可以退貨",
                  "貨品損壞可唔可以退貨", "退款係原金額定扣費",
                  "What is the return policy?", "return", "refund",
                  "有冇文件提過7日", "有冇文件提過3個工作天",
                  "有冇文件提過原訂單金額"):
            docs = [c["doc"] for c in rank_contexts(q, self.ctx)]
            self.assertEqual(docs, ["退貨指引"], q)
            # r26: 細節題只答問嗰項 (唔再每題都塞 7 日),
            # 答案要含該題 canonical fact。
            _fb = build_retrieval_fallback(q, self.ctx)
            self.assertTrue(any(k in _fb for k in
                                ("7 日", "7日", "完好", "3 個工作天",
                                 "3個工作天", "原訂單金額", "唔可以",
                                 "唔符合")), (q, _fb))

    def test_search_numeric_detail(self):
        for q in ("有冇文件提過7日", "有冇文件提過3個工作天",
                  "有冇文件提過原訂單金額"):
            results = search(q, db_path=self.db)
            self.assertTrue(results_have_answer(results), q)
            self.assertEqual(results[0]["doc"], "退貨指引.txt", q)

    def test_list_masks_personal_and_delete(self):
        index_text("陳大文個人資料.txt", "陳大文退貨", db_path=self.db)
        index_text("2nd_Brain_Email_eric.txt", "exhibition", db_path=self.db)
        out = list_answer(list_knowledge_entries(self.db, privileged=True))
        self.assertNotIn("陳大文", out)
        self.assertNotIn("eric", out.lower())
        # r28: 測試文件入庫嗰刻已排除, purge 冇嘢要清
        index_text("TEST-R23-DOC.txt", "test", db_path=self.db)
        self.assertEqual(purge_test_knowledge_docs(self.db), [])
        self.assertNotIn("TEST-R23-DOC.txt",
                         [r["doc"] for r in search("test", db_path=self.db)])
        self.assertGreater(delete_knowledge_doc("退貨指引.txt",
                                                db_path=self.db), 0)
        self.assertNotIn("退貨指引.txt", [r["doc"] for r in search("退貨政策", db_path=self.db)])


if __name__ == "__main__":
    unittest.main()
