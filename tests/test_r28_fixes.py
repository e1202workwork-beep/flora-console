import unittest

from aggregate_tools import answer_query, needed_tables, looks_like_numeric_query
from dashboard_tools import filter_demo_records, is_test_row
from knowledge import (is_list_question, is_test_doc, list_answer,
                       strip_test_content)
from llm_qa import (build_retrieval_fallback, canonical_document_answer,
                    expanded_search_query, mask_question,
                    rewrite_question, validate_rewrite)
from order_lines import editor_line_amount, initial_editor_lines, is_blank_line
from sales_docs import document_total, service_invoice_html

RET = {"doc": "退貨指引",
       "text": "退貨指引: 客戶要在 7 日內提出退貨, 貨品要保持完好。"
               "收到退貨後 3 個工作天內退款。退款金額以原訂單金額為準。"}
EXH = {"doc": "展覽手冊",
       "text": "標準攤位面積九平方米，參展商交圖期限三月。"
               "標準攤位包括圍板、檯椅同電力。"}
HR = {"doc": "員工手冊",
      "text": "公司政策：員工要守時。年假十四日。病假要醫生紙。"
              "報銷上限每單 HK$500，要交收據。出差津貼每日 HK$300。"}
CTX = [RET, EXH, HR]
DOC_QS = ["退貨貨品要保持咩狀態？", "退款金額點計？",
          "客戶買咗 8 日仲可唔可以退？", "貨品已損壞可唔可以退？",
          "退款係原訂單金額定扣手續費？", "公司政策是甚麼？",
          "年假政策有幾多日？", "病假要唔要醫生紙？",
          "報銷上限係幾多？", "出差津貼點計？",
          "量子退貨政策係咩？", "邊份文件提過原訂單金額？",
          "展覽會資料有咩文件？", "列出文件名稱，唔好俾無關個人資料。",
          "標攤係咩意思？"]


class Routing(unittest.TestCase):
    def test_document_before_numeric(self):
        for q in DOC_QS:
            self.assertEqual(needed_tables(q), [], q)
            self.assertFalse(looks_like_numeric_query(q), q)
            self.assertIsNone(answer_query(q, {}), q)

    def test_records_still_numeric(self):
        for q in ["退款總額幾多？", "報銷總額幾多？", "未付總額幾多？",
                  "邊個欠我最多錢？"]:
            self.assertTrue(needed_tables(q), q)
            self.assertTrue(looks_like_numeric_query(q), q)


class Canonical(unittest.TestCase):
    def test_returns(self):
        self.assertIn("完好", canonical_document_answer(DOC_QS[0], CTX))
        self.assertIn("原訂單金額", canonical_document_answer(DOC_QS[1], CTX))
        self.assertIn("唔可以", canonical_document_answer(DOC_QS[2], CTX))
        self.assertIn("唔符合", canonical_document_answer(DOC_QS[3], CTX))
        self.assertIn("原訂單金額", canonical_document_answer(DOC_QS[4], CTX))

    def test_policy_and_not_found(self):
        self.assertIn("守時", canonical_document_answer(DOC_QS[5], CTX))
        self.assertIn("十四日", canonical_document_answer(DOC_QS[6], CTX))
        self.assertIn("醫生紙", canonical_document_answer(DOC_QS[7], CTX))
        self.assertIn("500", canonical_document_answer(DOC_QS[8], CTX))
        self.assertIn("300", canonical_document_answer(DOC_QS[9], CTX))
        for q in DOC_QS[5:10]:
            out = canonical_document_answer(q, [RET])
            self.assertIn("搵唔到", out, q)
            self.assertNotIn("退貨", out, q)

    def test_nonexistent_and_exact(self):
        self.assertIn("搵唔到", canonical_document_answer(
            "量子退貨政策係咩？", CTX))
        self.assertIn("搵唔到", canonical_document_answer(
            "火星辦公室政策係咩？", CTX))
        out = canonical_document_answer("邊份文件提過原訂單金額？", CTX)
        self.assertIn("原訂單金額為準", out)
        self.assertNotIn("HK$", out)
        self.assertIn("3個工作天", canonical_document_answer(
            "有冇文件提過 3 個工作天？", CTX))

    def test_definition(self):
        for q in ["標攤係咩意思？", "標準攤位係咩意思？", "標攤", "標攤幾大？"]:
            out = build_retrieval_fallback(q, CTX)
            self.assertIn("標準攤位", out, q)
            self.assertIn("九平方米", out, q)


class TestContentExclusion(unittest.TestCase):
    def test_strip_and_doc(self):
        text = ("退貨指引: 7 日內退貨。\n"
                "AllDesk r27 獨立重測\n預期答案：量子退貨搵唔到\n"
                "2027-01-03｜Email｜真郵件\n內容保留")
        out = strip_test_content(text)
        self.assertIn("退貨指引", out)
        self.assertNotIn("預期答案", out)
        self.assertNotIn("量子", out)
        self.assertTrue(is_test_doc("AllDesk_r27_獨立AI實體測試包.md"))
        # 測試清單唔可以令量子變成存在
        poisoned = [RET, {"doc": "筆記", "text": text}]
        self.assertIn("搵唔到", canonical_document_answer(
            "量子退貨政策係咩？", poisoned))


class ExhibitionList(unittest.TestCase):
    def test_list_by_scope_topics(self):
        entries = [
            {"doc": "IFA手冊", "category": "其他", "scopes": ["展覽會"],
             "topics": ["exhibition"], "summary": "展覽"},
            {"doc": "個人筆記", "category": "其他", "scopes": [],
             "topics": [], "summary": "私人"},
            {"doc": "AllDesk_r27_測試包", "category": "展覽會",
             "scopes": ["展覽會"], "topics": ["exhibition"],
             "summary": "測試"},
        ]
        for q, scope in [("展覽會資料有咩文件？", "以上全部"),
                         ("列出文件名稱，唔好俾無關個人資料。", "展覽會")]:
            self.assertTrue(is_list_question(q), q)
            out = list_answer(entries, q, scope=scope)
            self.assertIn("IFA手冊", out, q)
            self.assertNotIn("個人筆記", out, q)
            self.assertNotIn("測試包", out, q)


class NumericFixes(unittest.TestCase):
    TABLES = {"Sales": [
        {"Customer": "TEST-R23-001", "Invoice No.": "TEST-R23-001",
         "Amt": "9999"},
        {"Customer": "真公司", "Invoice No.": "INV1001", "Amt": "1000",
         "Paid Amount": "0"}],
        "Sales棺材": [], "收款紀錄": [],
        "CRM": [{"客戶名稱": "真公司"}, {"客戶名稱": "不存在有限公司"}],
        "訂單明細": []}

    def test_nonexistent_company(self):
        out = answer_query("不存在有限公司未付幾多", self.TABLES)
        self.assertIn("搵唔到", out)
        self.assertNotIn("HK$0", out)

    def test_first_true_and_bare(self):
        out = answer_query("第一張真訂單詳情", self.TABLES)
        self.assertIn("INV1001", out)
        self.assertIn("真公司", out)
        self.assertIn("INV1001", answer_query("查1001", self.TABLES))
        self.assertIn("INV1001", answer_query("1001詳情", self.TABLES))

    def test_test_excluded_default_explicit_found(self):
        self.assertIn("HK$1,000", answer_query("總開單金額幾多？", self.TABLES))
        self.assertIn("9,999", answer_query(
            "TEST-R23-001未付幾多", self.TABLES))
        self.assertTrue(is_test_row({"Invoice No.": "TEST-R23-001"}))
        filtered, n = filter_demo_records(
            {"Sales": self.TABLES["Sales"]})
        self.assertEqual(len(filtered["Sales"]), 1)
        self.assertEqual(n, 1)


class GeneratedAndLines(unittest.TestCase):
    def test_total_from_selected_lines(self):
        rows = [{"Customer": "甲", "Invoice No.": "INV1",
                 "Description": "A", "Qty": "2", "Unit Price": "100",
                 "Amt": "", "Currency": "HKD"}]
        html, total = service_invoice_html(rows, order_total=3800)
        self.assertEqual(total, 200)
        self.assertNotIn("調整／折扣", html)
        self.assertEqual(document_total(rows, "Sales", 3800), 200)
        self.assertEqual(document_total([], "Sales", 3800), 3800)

    def test_initial_line_price(self):
        lines = initial_editor_lines({}, header_amount=1000)
        self.assertEqual(lines[0]["Unit Price"], "1,000.00")
        self.assertEqual(lines[0]["Amt"], "1,000.00")
        self.assertEqual(editor_line_amount(1, 1000), 1000)
        self.assertFalse(is_blank_line(
            {"Description": "", "Qty": 1, "Unit Price": 1000}))
        self.assertTrue(is_blank_line(
            {"Description": "", "Qty": 1, "Unit Price": 0}))


class Rewrite(unittest.TestCase):
    def test_mask_before_external(self):
        q = ("真公司有限公司買咗 8 日，單號 INV1001 金額 HK$1,000，"
             "仲可唔可以退？聯絡 a@b.com 91234567")
        masked, mapping = mask_question(q)
        for secret in ["真公司", "INV1001", "1,000", "a@b.com", "91234567"]:
            self.assertNotIn(secret, masked)
        seen = []
        out = rewrite_question(
            q, call_fn=lambda m: (seen.append(m), {
                "rewrite": m.replace("買咗", "購買後"),
                "keywords": [], "topic": "returns"})[1])
        self.assertEqual(out["source"], "ai")
        self.assertIn("真公司", out["rewrite"])  # 本地還原
        self.assertNotIn("真公司", seen[0])      # 外部只見遮蔽版

    def test_gemini_fallback_then_local(self):
        out = rewrite_question(
            "標攤幾大？", call_fn=lambda m: None,
            gemini_fn=lambda m: {"rewrite": "標準攤位面積是多少？",
                                 "keywords": ["標準攤位"],
                                 "topic": "exhibition"})
        self.assertEqual(out["source"], "gemini")
        import llm_qa
        llm_qa._REWRITE_CACHE.clear()
        out2 = rewrite_question(
            "標攤幾大？", call_fn=lambda m: None,
            gemini_fn=lambda m: None)
        self.assertEqual(out2["source"], "local")
        self.assertIn("標準攤位", expanded_search_query("標攤幾大？", out2))

    def test_validate_rejects_invented_amount(self):
        self.assertIsNone(validate_rewrite(
            "標攤幾大？", {"rewrite": "標準攤位面積是多少？HK$9999",
                           "keywords": [], "topic": "exhibition"}))


class MaskingRoundTrip(unittest.TestCase):
    def test_placeholders_preserved_and_reintegrated(self):
        q = ("「星橋貿易有限公司」單價 HK$1,234.50，單號 INV-9876，"
             "買咗 8 日仲可唔可以退？")
        masked, mapping = mask_question(q)
        self.assertTrue(mapping)
        for ph in mapping:
            self.assertIn(ph, masked)
        for secret in ["星橋貿易", "1,234.50", "INV-9876"]:
            self.assertNotIn(secret, masked)
        seen = []

        def fake_external(m):
            seen.append(m)
            # 外部 AI 只見遮蔽版, 保留 placeholder 改寫
            return {"rewrite": m.replace("買咗", "購買後")
                    .replace("仲可唔可以退", "是否仍可按退貨政策退貨"),
                    "keywords": ["退貨政策"], "topic": "returns"}

        out = rewrite_question(q, call_fn=fake_external)
        self.assertEqual(out["source"], "ai")
        # 本地還原: 公司/價格/單號準確返入改寫, 先至搜尋
        for secret in ["星橋貿易有限公司", "HK$1,234.50", "INV-9876"]:
            self.assertIn(secret, out["rewrite"])
            self.assertNotIn(secret, seen[0])
        search_q = expanded_search_query(q, out)
        self.assertIn("星橋貿易有限公司", search_q)
        self.assertIn("退貨政策", search_q)
        self.assertNotIn("<NAME", search_q)
        self.assertNotIn("<AMOUNT", search_q)
        self.assertNotIn("<ID", search_q)

    def test_placeholder_eaten_rejected(self):
        import llm_qa
        llm_qa._REWRITE_CACHE.clear()
        out = rewrite_question(
            "真公司有限公司退貨政策係咩？",
            call_fn=lambda m: {"rewrite": "退貨政策是什麼？",
                               "keywords": [], "topic": "returns"},
            gemini_fn=lambda m: None)
        self.assertEqual(out["source"], "local")


class Version(unittest.TestCase):
    def test_r28(self):
        self.assertIn("2027.01.03-r28",
                      open("app_full.py", encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
