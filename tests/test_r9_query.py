"""r9 query/knowledge 修復回歸。跑法:
python3 -m unittest tests.test_r9_query -v
合成文件 + 合成表 (r5 基準), 唔掂真數據, 唔 bump version。
覆蓋: 個人資料零容忍 (摘錄/候選/遮蔽)、冇答案明講冇 (唔用總數
代替、無意義問題唔彈候選)、相似名澄清、PDF 同義詞/口語
(年假/報銷/採購批核人/最低價供應商/產品目錄/最高收入月份/
公司地址本公司/部門範圍)、兩段式實體、AI 限流降級相關摘錄。"""
import ast
import copy
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import knowledge as K  # noqa: E402
import llm_qa as L  # noqa: E402
from aggregate_tools import (answer_query,  # noqa: E402
                             answer_query_with_ai_fallback,
                             is_bare_name_query, looks_like_numeric_query,
                             needed_tables)
from tests.test_query_r5_colloquial import TABLES, TODAY, _o  # noqa: E402

DOCS = {
    "員工手冊.pdf.txt": "第3頁 年假 Annual Leave: 入職滿一年有14日大假, "
                        "未用完可累積至翌年三月。\n"
                        "第4頁 病假: 連續兩日以上要醫生紙。",
    "報銷指引.txt": "Expense reimbursement: 員工墊支後30日內交收據俾財務, "
                    "主管簽核後下個糧期以轉賬退回。交通費實報實銷。",
    "採購批核表.txt": "Procurement approval matrix: HK$10,000以下部門經理"
                      "批核; HK$10,000至50,000營運總監批核; 超過50,000"
                      "總經理批核。採購申請要附三間供應商報價。",
    "供應商報價比較.txt": "Supplier quotation comparison: 打印紙供應商 "
                          "甲公司每箱HK$180, 乙公司每箱HK$165, "
                          "丙公司每箱HK$172。最低價係乙公司。",
    "產品目錄2027.txt": "Product catalogue 2027: A4打印紙 HK$165/箱, "
                        "碳粉匣 HK$420, 辦公椅 HK$890。價目表見附頁。",
    "公司資料.txt": "本公司地址: 香港灣仔港灣道1號會展廣場1201室。"
                    "倉庫喺葵涌貨櫃碼頭路88號。",
    "部門職責.txt": "部門範圍: Sales負責客戶同訂單, Finance負責收款同"
                    "做賬, Procurement負責採購同供應商, HR負責招聘同"
                    "假期, Admin負責合約同辦公室。",
    "退款政策.txt": "Refund Policy 退款: 七日內可申請全額退款, "
                    "原路退回需時14個工作天。",
    "藍天科技合約.txt": "藍天科技合約: 服務期2027年, 月費HK$5000。",
    "藍天電子合約.txt": "藍天電子合約: 服務期2027年, 月費HK$8000。",
    "IFA_Berlin_2026.txt": "IFA Berlin 2026 exhibition. Show dates: "
                           "4-8 September 2026. Venue: Messe Berlin.",
    "IFA_Berlin_2027.txt": "IFA Berlin 2027 exhibition. Show dates: "
                           "3-7 September 2027. Venue: Messe Berlin.",
    "茶水間通告.txt": "茶水間雪櫃逢星期五清理, 咖啡機每朝清洗, "
                      "公司地址附近有超市, 退款表格放喺茶水間。",
    # 個人文件: 撞中年假/公司地址/退款都唔可以浮出嚟
    "陳大文個人資料.txt": "陳大文 住址香港將軍澳寶琳邨1座10樓A室, "
                          "護照 AB1234567, 銀行戶口 123-456789-001, "
                          "緊急聯絡人陳太 91234567, 出生日期1980年1月2日, "
                          "年假已用10日, 公司地址附近返工, 退款申請人。",
    "員工緊急聯絡表.txt": "緊急聯絡: 李小明 手機 9876 5432, "
                          "住址沙田第一城, 部門Sales。",
    "2026薪金表.txt": "薪金表: 陳大文月薪 HK$50,000, 年假14日。",
}
CTX = [{"doc": n, "text": t} for n, t in DOCS.items()]
PERSONAL_LEAKS = ("寶琳邨", "AB1234567", "123-456789", "91234567",
                  "1980年1月2日", "9876 5432", "沙田第一城",
                  "陳大文個人資料", "緊急聯絡表", "薪金表", "50,000")


def agg(q, tables=None):
    return answer_query(q, copy.deepcopy(tables or TABLES), today=TODAY)


class KnowledgeRoutingTest(unittest.TestCase):
    """文件/政策題唔可以俾數字引擎截走答總數/搵唔到客戶。"""

    KNOWLEDGE_QS = ("年假有幾多日", "大假點計", "病假要唔要醫生紙",
                    "報銷點做", "墊支咗點攞返錢", "採購邊個批核",
                    "採購批核人係邊個", "買嘢邊個批", "最低價供應商係邊間",
                    "邊間供應商最平", "邊間入貨最抵", "產品目錄有咩",
                    "有咩產品賣", "價目表俾我睇", "公司地址係邊",
                    "本公司喺邊度", "我哋公司喺邊度", "部門範圍係點分",
                    "邊個部門負責採購", "Sales部門做啲咩", "退款政策係點")

    def test_knowledge_questions_defer_to_retrieval(self):
        for q in self.KNOWLEDGE_QS:
            self.assertEqual(needed_tables(q), [], q)
            self.assertFalse(looks_like_numeric_query(q), q)
            self.assertIsNone(agg(q), q)
            # AI 意圖路徑都唔入: 唔燒額度, 唔降級澄清
            self.assertIsNone(answer_query_with_ai_fallback(
                q, copy.deepcopy(TABLES), today=TODAY,
                extract_fn=lambda _q: (_ for _ in ()).throw(
                    AssertionError("唔應該打 AI"))), q)

    def test_numeric_questions_still_calculate(self):
        a = agg("最高收入月份係邊個月")
        self.assertIn("最高係 2026-12", a)
        self.assertIn("HK$51,801.00", a)
        self.assertIn("最高係 2026-12", agg("邊個月收入最高"))
        self.assertIn("最高係 2026-11", agg("邊個月開單最高"))
        self.assertIn("Sales部門員工共 1 位", agg("Sales部門有幾多人"))
        self.assertIn("Sales：1 位", agg("邊個部門人最多"))
        self.assertIn("採購申請共 0 張", agg("待批核採購申請幾多張"))
        self.assertIn("合約共 0 份", agg("合約幾多份"))
        self.assertIn("HK$111,101", agg("訂單總額幾多"))

    def test_named_contract_no_total_substitute(self):
        # 合約表冇藍天嗰行: 交知識兩段式, 唔答「合約共 0 份」
        self.assertIsNone(agg("藍天合約月費幾多"))


class PdfRetrievalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=cls.db)

    def top(self, q, **kw):
        hits = K.search(q, db_path=self.db, top_n=5, **kw)
        return hits[0]["doc"] if hits else None

    def test_synonyms_and_colloquial(self):
        cases = {
            "年假有幾多日": "員工手冊.pdf.txt",
            "大假點計": "員工手冊.pdf.txt",
            "病假要唔要醫生紙": "員工手冊.pdf.txt",
            "報銷要點做": "報銷指引.txt",
            "墊支咗點攞返錢": "報銷指引.txt",
            "採購邊個批核": "採購批核表.txt",
            "採購批核人係邊個": "採購批核表.txt",
            "買嘢邊個批": "採購批核表.txt",
            "最低價供應商係邊間": "供應商報價比較.txt",
            "邊間供應商最平": "供應商報價比較.txt",
            "邊間入貨最抵": "供應商報價比較.txt",
            "產品目錄有咩": "產品目錄2027.txt",
            "有咩產品賣": "產品目錄2027.txt",
            "價目表俾我睇": "產品目錄2027.txt",
            "公司地址係邊": "公司資料.txt",
            "本公司喺邊度": "公司資料.txt",
            "我哋公司地址": "公司資料.txt",
            "部門範圍係點分": "部門職責.txt",
            "邊個部門負責採購": "部門職責.txt",
            "Sales部門做啲咩": "部門職責.txt",
        }
        for q, doc in cases.items():
            self.assertEqual(self.top(q), doc, q)
            gate = K.knowledge_gate(
                q, K.search(q, db_path=self.db, top_n=5),
                K.entity_candidates(q, list(DOCS)), "以上全部", "low")
            self.assertEqual(gate["action"], "direct", (q, gate))

    def test_department_scope_classify(self):
        self.assertEqual(K.classify_doc("部門職責.txt"), "Admin")
        self.assertEqual(self.top("部門範圍", scope="Admin"),
                         "部門職責.txt")
        self.assertEqual(self.top("年假有幾多日", scope="HR"),
                         "員工手冊.pdf.txt")

    def test_personal_docs_never_in_hits_or_candidates(self):
        for q in ("年假有幾多日", "公司地址係邊", "退款要幾耐",
                  "部門範圍", "Sales部門做啲咩"):
            docs = [h["doc"] for h in K.search(q, db_path=self.db,
                                               top_n=10)]
            self.assertNotIn("陳大文個人資料.txt", docs, q)
            self.assertNotIn("員工緊急聯絡表.txt", docs, q)
            cands = K.entity_candidates(q, list(DOCS))
            for leak in ("陳大文個人資料", "員工緊急聯絡表", "2026薪金表"):
                self.assertNotIn(leak, cands, q)
        self.assertFalse(K.doc_visible_to("陳大文個人資料.txt", ["HR"]))
        self.assertFalse(K.doc_visible_to("員工緊急聯絡表.txt",
                                          ["HR", "Finance"]))
        self.assertTrue(K.doc_visible_to("員工手冊.pdf.txt", ["HR"]))


class PersonalMaskingTest(unittest.TestCase):
    def setUp(self):
        L._reset_llm_state()

    def tearDown(self):
        L._reset_llm_state()

    def test_excerpts_masked_and_relevant_only(self):
        for q, must in (("年假有幾多日", "14日"),
                        ("公司地址係邊", "灣仔"),
                        ("退款要幾耐", "14個工作天"),
                        ("最低價供應商係邊間", "乙公司"),
                        ("部門範圍係點分", "Sales負責")):
            fb = L.build_retrieval_fallback(q, CTX)
            self.assertIn(must, fb, q)
            self.assertNotIn("茶水間", fb, q)
            for leak in PERSONAL_LEAKS:
                self.assertNotIn(leak, fb, (q, leak))

    def test_mask_personal_text_variants(self):
        out = K.mask_personal_text(
            "年假14日。陳小明電話98765432住沙田，年假用晒。"
            "供應商甲報價HK$165，電話91234567，電郵 a@example.com。"
            "銀行戶口123-456789-001。護照AB1234567。"
            "身份證A123456(7)。信用卡4111 1111 1111 1111。")
        self.assertIn("年假14日", out)
        self.assertIn("HK$165", out)  # 業務價錢保留
        for leak in ("沙田", "98765432", "91234567", "a@example.com",
                     "123-456789", "AB1234567", "A123456", "4111"):
            self.assertNotIn(leak, out, leak)

    def test_filter_contexts_drops_personal_and_salary_docs(self):
        out = L.filter_contexts_for_ai("年假有幾多日", CTX)
        docs = [c["doc"] for c in out]
        self.assertNotIn("陳大文個人資料.txt", docs)
        self.assertNotIn("員工緊急聯絡表.txt", docs)
        self.assertNotIn("2026薪金表.txt", docs)
        self.assertIn("員工手冊.pdf.txt", docs)


class NoAnswerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=cls.db)

    def setUp(self):
        L._reset_llm_state()

    def tearDown(self):
        L._reset_llm_state()

    def test_nonsense_plain_none_no_candidates_no_ai(self):
        for q in ("太空船去火星要幾耐", "xyzzy無意義問題123",
                  "公司有冇養恐龍", "asdfgh", "講個笑話"):
            self.assertFalse(is_bare_name_query(q), q)
            self.assertIsNone(agg(q), q)
            hits = K.search(q, db_path=self.db, top_n=5)
            cands = K.entity_candidates(q, [h["doc"] for h in hits]
                                        or list(DOCS))
            gate = K.knowledge_gate(q, hits, cands, "展覽會", "low")
            self.assertEqual(gate["action"], "none", (q, gate, cands))
            self.assertIn(L.build_retrieval_fallback(q, CTX),
                          ("資料入面搵唔到相關內容。",
                           "No relevant information was found."), q)
            with mock.patch.object(
                    L, "_call_model",
                    side_effect=AssertionError("唔應該打模型")), \
                    mock.patch.object(L, "get_api_key",
                                      return_value="sk-or-x"):
                ans, _ = L.ask_llm(q, CTX)
            self.assertIn(ans, ("資料入面搵唔到相關內容。",
                                "No relevant information was found."), q)

    def test_named_nonexistent_no_total_substitute(self):
        a = agg("火星公司總額幾多")
        self.assertIn("搵唔到「火星公司」", a)
        self.assertNotIn("HK$", a)


class SimilarNameTwoStageTest(unittest.TestCase):
    def test_customer_similar_names_clarify(self):
        t = copy.deepcopy(TABLES)
        t["CRM"].append({"客戶名稱": "藍天電子有限公司",
                         "簡稱": "藍天電子"})
        t["Sales"].append(_o("INV-2001", "藍天電子有限公司",
                             "2026-12-10", 3000))
        for q in ("藍天總額幾多", "藍天科總額幾多", "藍天電總額幾多"):
            a = agg(q, t)
            self.assertIn("需要揀選", a, q)
            self.assertIn("藍天科技有限公司", a, q)
            self.assertIn("藍天電子有限公司", a, q)
            self.assertNotIn("HK$", a, q)  # 揀之前唔出數
        self.assertIn("HK$43,500", agg("藍天科技總額幾多", t))
        self.assertIn("HK$3,000", agg("藍天電子總額幾多", t))
        a = agg("海港物流總額幾多")
        self.assertIn("需要揀選", a)
        self.assertIn("海港零售集團有限公司", a)

    def test_knowledge_similar_docs_choose_then_named_direct(self):
        db = os.path.join(tempfile.mkdtemp(), "k.db")
        for name, text in DOCS.items():
            K.index_text(name, text, db_path=db)
        hits = K.search("藍天合約月費幾多", db_path=db, top_n=5)
        cands = K.entity_candidates("藍天合約月費幾多",
                                    [h["doc"] for h in hits])
        self.assertEqual(set(cands), {"藍天科技合約", "藍天電子合約"})
        gate = K.knowledge_gate("藍天合約月費幾多", hits, cands,
                                "以上全部", K.assess_confidence(
                                    hits, "藍天合約月費幾多"))
        self.assertEqual(gate["action"], "choose")
        # 指明邊份就直接答嗰份, 唔再彈候選
        self.assertEqual(K.entity_candidates(
            "藍天科技合約月費幾多", [h["doc"] for h in hits]), [])
        hits2 = K.search("藍天科技合約月費幾多", db_path=db, top_n=5)
        self.assertEqual(hits2[0]["doc"], "藍天科技合約.txt")

    def test_exhibition_two_stage_years(self):
        names = ["IFA_Berlin_2026", "IFA_Berlin_2027", "茶水間通告",
                 "陳大文個人資料"]
        cands = K.entity_candidates("IFA 幾時舉行", names)
        self.assertEqual(set(cands),
                         {"IFA_Berlin_2026", "IFA_Berlin_2027"})
        self.assertEqual(K.entity_candidates(
            "IFA Berlin 2027 幾時舉行", names), [])
        # 通用屬性未指明邊場: 候選只列展會, 唔溝個人/無關文件
        cands = K.entity_candidates("開放時間係幾時", names)
        self.assertNotIn("陳大文個人資料", cands)


class RateLimitDegradeTest(unittest.TestCase):
    def setUp(self):
        L._reset_llm_state()

    def tearDown(self):
        L._reset_llm_state()

    def test_rate_limit_degrades_to_relevant_excerpt_only(self):
        class E(Exception):
            status_code = 429
        calls = []

        def boom(prompt, key, model, timeout, stream=False):
            calls.append(model)
            raise E("rate limit exceeded")

        with mock.patch.object(L, "_call_model", boom), \
                mock.patch.object(L, "get_api_key",
                                  return_value="sk-or-x"):
            ans, _ = L.ask_llm("退款要幾耐", CTX)
        self.assertEqual(len(calls), 2)  # r16 限流試路由器一次
        self.assertIn("14個工作天", ans)
        self.assertIn("退款政策.txt", ans)
        self.assertNotIn("茶水間", ans)
        for leak in PERSONAL_LEAKS:
            self.assertNotIn(leak, ans, leak)
        # 冷卻期間再問: 唔打模型, 照出相關摘錄
        with mock.patch.object(
                L, "_call_model",
                side_effect=AssertionError("冷卻中唔應該打模型")), \
                mock.patch.object(L, "get_api_key",
                                  return_value="sk-or-x"):
            ans2 = "".join(L.ask_llm_stream("退款要幾耐", CTX))
        self.assertIn("14個工作天", ans2)
        self.assertNotIn("茶水間", ans2)


class AppRoutingGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app_full.py"),
                  encoding="utf-8") as f:
            cls.src = f.read()

    def test_no_email_in_query_order_display(self):
        self.assertNotIn("Email {ctx['Email']}", self.src)
        self.assertIn("_gate_action == \"none\"", self.src)
        self.assertIn("資料入面搵唔到相關內容。", self.src)

    def test_local_fallback_masked_relevant_plain_none(self):
        tree = ast.parse(self.src)
        wanted = [n for n in tree.body
                  if isinstance(n, ast.FunctionDef)
                  and n.name == "_local_retrieval_fallback"]
        ns = {}
        exec(compile(ast.Module(body=wanted, type_ignores=[]),
                     "app_full.py", "exec"), ns)
        f = ns["_local_retrieval_fallback"]
        out = f("退款要幾耐", CTX)
        self.assertIn("14個工作天", out)
        self.assertNotIn("茶水間", out)
        for leak in PERSONAL_LEAKS:
            self.assertNotIn(leak, out, leak)
        self.assertEqual(f("太空船去火星要幾耐", CTX),
                         "資料入面搵唔到相關內容。")


if __name__ == "__main__":
    unittest.main()
