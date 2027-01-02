"""r26: r25 independent failures, architecture, semantic retrieval.

Generated variant matrix: same concept, many phrasings/source shapes.
Semantic evaluation is synthetic/local only (no external embedding).
"""
import os
import tempfile
import unittest
from datetime import date
from itertools import product

import knowledge as K
import llm_qa as L
from aggregate_tools import answer_query, needed_tables
from approval_tools import pending_approvals, validate_rejection
from order_lines import collect_order_lines, delete_line_count
from sales_docs import document_total, service_invoice_html, service_line_amount
from workflow_tools import delete_column_options

TODAY = date(2027, 1, 2)
POLICY = ("退貨指引: 客戶要在 7 日內提出退貨, 貨品要保持完好。"
          "收到退貨後 3 個工作天內退款。退款金額以原訂單金額為準。")
CTX = [{"doc": "退貨指引", "text": POLICY + "裝修工程下星期開始。展覽開放時間九點。"}]


def tables(**kw):
    base = {k: [] for k in (
        "Sales", "Sales棺材", "收款紀錄", "CRM", "訂單明細",
        "Procurement入貨", "HR入職", "Admin合約")}
    base.update(kw)
    return base


class ColloquialVariants(unittest.TestCase):
    def test_owes_most_is_unpaid_not_invoiced(self):
        rows = [
            {"Customer": "大客", "Invoice No.": "INV-1",
             "Invoice Date": "2026-12-01", "Amt": "100000",
             "Paid Amount": "99000", "Due Date": "2027-02-01"},
            {"Customer": "欠客", "Invoice No.": "INV-2",
             "Invoice Date": "2026-12-01", "Amt": "5000",
             "Paid Amount": "0", "Due Date": "2027-02-01"},
        ]
        for q in ("邊個欠我最多錢", "邊間爭我最多", "欠款最高邊個",
                  "邊個未付最多", "邊位欠最多"):
            out = answer_query(q, tables(Sales=rows), today=TODAY)
            self.assertIn("欠客", out, q)
            self.assertIn("未付", out, q)
            self.assertNotIn("開單金額 HK$100,000", out, q)

    def test_overdue_variants_explicit_zero(self):
        for q in ("有咩overdue", "overdue", "有咩逾期", "逾期訂單有幾多"):
            out = answer_query(q, tables(), today=TODAY)
            self.assertIn("逾期", out, q)
            self.assertIn("0 張", out, q)

    def test_pending_counts_always_both_categories_demo_labelled(self):
        demo = {"申請編號": "DEMO-PR-1", "項目": "示範用品",
                "供應商": "DEMO供應商", "申請金額": "100",
                "流程狀態": "", "老闆批核": ""}
        for hr_rows, proc_rows, app_n, proc_n in (
                ([], [demo], 0, 1), ([], [], 0, 0),
                ([{"員工姓名": "新同事", "流程狀態": "待批核"}], [], 1, 0)):
            t = tables(HR入職=hr_rows, Procurement入貨=proc_rows)
            res = pending_approvals(t)
            self.assertEqual(res["counts"], {"申請": app_n, "採購": proc_n})
            out = answer_query("有咩要我批", t, today=TODAY)
            self.assertIn(f"申請待批准 {app_n} 筆", out)
            self.assertIn(f"採購待批准 {proc_n} 筆", out)
            if proc_rows:
                self.assertIn("DEMO", out)


class DocumentArchitecture(unittest.TestCase):
    def test_canonical_facts_variants(self):
        cases = [
            ("退貨貨品要咩狀態", "完好"), ("退貨有咩條件", "完好"),
            ("退款金額點計", "原訂單金額"),
            ("退款係原訂單金額定扣費", "原訂單金額"),
            ("退款係咪扣手續費", "原訂單金額"),
            ("買咗8日可唔可以退貨", "唔可以"),
            ("買了9天可以退貨嗎", "唔可以"),
            ("買咗3日可唔可以退貨", "可以"),
            ("貨品已損壞可唔可以退", "唔符合"),
        ]
        for q, needle in cases:
            out = L.canonical_document_answer(q, CTX)
            self.assertIn(needle, out, q)
            self.assertNotIn("裝修", out, q)
            self.assertNotIn("展覽開放", out, q)

    def test_nonexistent_modifier_no_substitute(self):
        for modifier in ("量子", "火星", "月球", "瞬移"):
            out = L.canonical_document_answer(f"{modifier}退貨政策係點", CTX)
            self.assertEqual(out, "資料入面搵唔到相關內容。", modifier)
            self.assertEqual(
                L.build_retrieval_fallback(f"{modifier}退款政策", CTX),
                "資料入面搵唔到相關內容。", modifier)

    def test_exact_phrase_source_only_no_numeric(self):
        for phrase in ("7日", "3個工作天", "原訂單金額"):
            for q in (f"邊份文件寫「{phrase}」", f"有冇文件提過{phrase}"):
                self.assertEqual(needed_tables(q), [], q)
                out = L.canonical_document_answer(q, CTX)
                self.assertIn(phrase, out, q)
                self.assertIn("退貨指引", out, q)
                self.assertNotIn("裝修", out, q)
                self.assertNotIn("展覽", out, q)
                self.assertNotIn("HK$", out, q)

    def test_scope_topic_fail_closed_no_excerpt(self):
        for scope in ("HR", "展覽會", "Procurement", "Marketing"):
            out = L.canonical_document_answer("退貨政策係點", CTX, scope=scope)
            self.assertEqual(out, "資料入面搵唔到相關內容。", scope)
            fb = L.build_retrieval_fallback("退貨政策係點", CTX, scope=scope)
            self.assertNotIn("7 日", fb, scope)
        for scope in ("Sales", "Finance", "以上全部"):
            out = L.canonical_document_answer("退貨政策係點", CTX, scope=scope)
            self.assertIn("完好", out, scope)

    def test_metadata_scope_topic_facts(self):
        meta = K.document_metadata("退貨指引", POLICY)
        self.assertIn("returns", meta["topics"])
        self.assertEqual(meta["facts"]["return_window_days"], 7)
        self.assertEqual(meta["facts"]["refund_working_days"], 3)
        self.assertEqual(meta["facts"]["refund_basis"], "原訂單金額")
        self.assertEqual(meta["facts"]["return_condition"], "完好")
        folder_meta = K.document_metadata(
            "退貨指引", POLICY, source="confidential/contracts")
        self.assertEqual(folder_meta["scopes"], ["Admin"])
        self.assertEqual(folder_meta["required_folder"],
                         "confidential/contracts")


class PermissionScope(unittest.TestCase):
    def test_scope_options_only_permitted(self):
        self.assertEqual(K.scope_options(["Sales"]),
                         ["以上全部", "Sales", "展覽會", "其他"])
        self.assertNotIn("Finance", K.scope_options(["Sales", "HR"]))
        self.assertIn("Finance", K.scope_options([], privileged=True))

    def test_doc_permitted_topic_and_folder(self):
        self.assertFalse(K.doc_permitted(
            "財務報表.txt", ["Sales"], text="finance report"))
        self.assertFalse(K.doc_permitted(
            "員工年假政策.txt", ["Sales"], text="年假14日"))
        self.assertTrue(K.doc_permitted(
            "退貨指引.txt", ["Sales"], text=POLICY))
        self.assertTrue(K.doc_permitted(
            "IFA展覽資料.txt", ["Sales"], text="exhibition booth"))
        self.assertFalse(K.doc_permitted(
            "退貨指引.txt", ["Sales", "Admin"], text=POLICY,
            source="confidential/contracts",
            granted_folders=["confidential/orders"]))
        self.assertTrue(K.doc_permitted(
            "退貨指引.txt", ["Admin"], text=POLICY,
            source="confidential/contracts",
            granted_folders=["confidential/contracts"]))

    def test_search_and_list_enforce_permission_and_mask_personal(self):
        db = os.path.join(tempfile.mkdtemp(), "k.db")
        K.index_text("財務報表.txt", "Finance report 收入總額", db_path=db)
        K.index_text("IFA展覽資料.txt", "exhibition booth 開放時間",
                     db_path=db)
        K.index_text("陳大文個人資料.txt", "陳大文個人資料", db_path=db)
        hits = K.search("Finance report", db_path=db,
                        allowed_depts=["Sales"])
        self.assertNotIn("財務報表.txt", [h["doc"] for h in hits])
        entries = K.list_knowledge_entries(
            db, allowed_depts=["Sales"], privileged=True)
        out = K.list_answer(entries, "列出全部文件")
        self.assertNotIn("陳大文", out)
        self.assertIn("個人文件（檔名已隱藏）", out)
        exh = K.list_answer(entries, "展覽會文件清單")
        self.assertIn("IFA展覽資料", exh)
        self.assertNotIn("財務報表", exh)
        self.assertNotIn("陳大文", exh)


class SemanticRetrieval(unittest.TestCase):
    DOCS = [
        {"doc": "展覽手冊", "text": "標準攤位面積九平方米，參展商交圖期限三月。"},
        {"doc": "退貨指引", "text": POLICY},
        {"doc": "員工手冊", "text": "年假十四日，病假要醫生紙。"},
        {"doc": "茶水間通告", "text": "雪櫃逢星期五清理，唔好放過期食物。"},
    ]

    def test_abbreviation_fuzzy_glossary(self):
        for q in ("標攤幾大", "標準展位面積", "標攤位交圖", "standard booth"):
            scores = K.semantic_scores(q, self.DOCS)
            self.assertEqual(max(range(len(scores)), key=lambda i: scores[i]),
                             0, (q, scores))
        glossary = K.derive_glossary(
            ["標準攤位（標攤）面積九平方米。", "特裝即特裝攤位。"])
        self.assertIn("標準攤位", glossary["標攤"])
        self.assertIn("特裝攤位", glossary["特裝"])

    def test_semantic_evaluation_matrix(self):
        cases = []
        for q, relevant in (
                ("標攤面積", [0]), ("參展交圖期限", [0]),
                ("退貨期限同退款", [1]), ("return refund policy", [1]),
                ("annual leave", [2]), ("年假幾多日", [2]),
                ("雪櫃清理", [3])):
            cases.append({"question": q, "contexts": self.DOCS,
                          "relevant": relevant})
        metrics = K.evaluate_semantic_retrieval(cases)
        self.assertGreaterEqual(metrics["recall"], 0.85, metrics)
        self.assertGreaterEqual(metrics["precision"], 0.6, metrics)
        # Fail-closed: unrelated question scores below threshold everywhere
        # or rank_contexts returns nothing for a nonexistent topic.
        self.assertEqual(L.rank_contexts("量子退貨政策", self.DOCS), [])


class WorkflowUiHelpers(unittest.TestCase):
    def test_supplier_delete_dropdown_visible_fields(self):
        cols = ["Supplier", "項目", "Quote", "PO No.", "收貨",
                "Delivery Date", "Payment Status", "出貨編號"]
        self.assertEqual(
            delete_column_options(cols, "Procurement"),
            ["供應商", "項目", "報價", "採購單", "收貨狀態",
             "交貨日期", "付款狀態"])
        src = open("app_full.py", encoding="utf-8").read()
        self.assertIn("_sup_map0", src)
        self.assertLess(src.index("_sup_map0"), src.index("_rm_opts ="))

    def test_reject_without_reason_validation_and_persistence(self):
        self.assertIn("請填寫不批核理由", validate_rejection(""))
        self.assertEqual(validate_rejection("價錢太高"), "")
        src = open("workflow_ui.py", encoding="utf-8").read()
        self.assertIn("in_boss_reject_error", src)
        self.assertIn("validate_rejection", src)

    def test_delete_line_count_variants(self):
        order = {"Transaction ID": "T1", "Invoice No.": "INV1",
                 "Amt": "300", "Description": "A", "Qty": "1",
                 "Unit Price": "100"}
        variants = [
            ([{"訂單Transaction ID": "T1", "Description": "A",
               "Qty": "1", "Unit Price": "100"},
              {"訂單Transaction ID": "T1", "Description": "B",
               "Qty": "1", "Unit Price": "200"},
              {"訂單Transaction ID": "T1", "Description": "其他",
               "Qty": "", "Unit Price": "", "Amt": "0"}], [], 2),
            ([{"訂單Transaction ID": "TX", "Invoice No.": "INV1",
               "Description": "A", "Qty": "1", "Unit Price": "100"},
              {"訂單Transaction ID": "TY", "Invoice No.": "INV1",
               "Description": "B", "Qty": "1", "Unit Price": "200"}],
             [order, dict(order, **{"Transaction ID": "T2"})], 2),
            ([], [order], 1),
        ]
        for lines, siblings, expected in variants:
            self.assertEqual(
                delete_line_count(order, lines, siblings), expected)

    def test_generated_total_matches_order(self):
        rows = [{"Customer": "甲", "Invoice No.": "INV1",
                 "Description": "A", "Qty": "2", "Unit Price": "100",
                 "Amt": "200.00", "Currency": "HKD"}]
        # r28 supersedes r26: 生成總額跟所選明細合計 (2x100=200),
        # 表頭 180 差額唔加「調整／折扣」幻影行。
        html, total = service_invoice_html(rows, order_total=180)
        self.assertEqual(total, 200)
        self.assertNotIn("調整／折扣", html)
        self.assertEqual(document_total(rows, "Sales", order_total=180), 200)
        self.assertEqual(service_line_amount(
            {"Qty": "1", "Unit Price": "500", "Amt": "450"}), 450)

    def test_version_gate_source(self):
        src = open("app_full.py", encoding="utf-8").read()
        for needle in ("_version_gate_mismatches", "_force_reload_modules",
                       "st.cache_data.clear()", "_VERSION_GATE_BLOCKED",
                       "st.stop()"):
            self.assertIn(needle, src)


if __name__ == "__main__":
    unittest.main()
