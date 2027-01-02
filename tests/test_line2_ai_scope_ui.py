"""修復線2: AI 失敗降級 / Scope 一致 / 權限 / 兩段式 / 快取 / UI 文字。
跑法: python3 -m unittest tests.test_line2_ai_scope_ui -v
唔需要 streamlit, 唔打真 OpenRouter (mock _call_model)。"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import knowledge
import llm_qa
from aggregate_tools import (TABLE_DEPT, agg_cache_clear, agg_cache_stats,
                             answer_query, answer_query_cached, needed_tables)

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app_full.py")


def order_tables():
    """重現 70800 vs 46300: 一張單靠收款紀錄先知已付清,
    訂單表本身仲寫未付。斬走收款紀錄就會計多 24500。"""
    return {
        "Sales": [
            {"Customer": "甲公司", "Invoice No.": "INV-1",
             "Invoice Date": "2026-12-01", "Amt": "46300",
             "Currency": "HKD", "Status": "未付"},
            {"Customer": "乙公司", "Invoice No.": "INV-2",
             "Invoice Date": "2026-12-02", "Amt": "24500",
             "Currency": "HKD", "Status": "未付"},
        ],
        "Sales棺材": [],
        "收款紀錄": [
            {"Invoice No.": "INV-2", "Customer": "乙公司",
             "收款日期": "2026-12-20", "收款金額": "24500", "貨幣": "HKD"},
        ],
    }


class ScopeConsistencyTest(unittest.TestCase):
    def test_unpaid_same_in_all_sales_finance(self):
        tables = order_tables()
        needed = needed_tables("未付幾多")
        answers = {}
        for scope in ("以上全部", "Sales", "Finance"):
            use = knowledge.scope_agg_tables(needed, scope, TABLE_DEPT)
            answers[scope] = answer_query(
                "未付幾多", {t: tables.get(t, []) for t in use})
            self.assertIn("46,300", answers[scope], scope)
            self.assertNotIn("70,800", answers[scope], scope)
        self.assertEqual(len(set(answers.values())), 1)

    def test_finance_income_not_zero(self):
        tables = order_tables()
        needed = needed_tables("收入幾多")
        for scope in ("以上全部", "Sales", "Finance"):
            use = knowledge.scope_agg_tables(needed, scope, TABLE_DEPT)
            ans = answer_query("收入幾多", {t: tables.get(t, []) for t in use})
            self.assertIn("24,500", ans, scope)

    def test_unrelated_scope_empty(self):
        needed = needed_tables("未付幾多")
        for scope in ("Marketing", "HR", "展覽會", "其他"):
            self.assertEqual(
                knowledge.scope_agg_tables(needed, scope, TABLE_DEPT), [],
                scope)


class PermissionTest(unittest.TestCase):
    def test_salary_only_finance(self):
        needed = needed_tables("薪金總額幾多")  # r5薪金拒絕唔載表, needed可空
        refusal = knowledge.permission_refusal(
            "薪金總額幾多", needed, ["Sales"], TABLE_DEPT)
        self.assertIn("唔會喺查詢頁提供薪金數字", refusal)
        # r5政策: 薪金任何人(包括Finance/管理員)都拒絕唔出數
        self.assertIsNotNone(knowledge.permission_refusal(
            "薪金總額幾多", needed, ["Finance"], TABLE_DEPT))
        self.assertIsNotNone(knowledge.permission_refusal(
            "薪金總額幾多", needed, [], TABLE_DEPT, privileged=True))
        # 非數字問法都要閘, 唔好跌去 AI 讀文件
        self.assertIsNotNone(knowledge.permission_refusal(
            "邊個人工最高", [], ["Sales", "HR"], TABLE_DEPT))

    def test_dept_numeric_refusal_explicit(self):
        needed = needed_tables("員工幾多人")
        refusal = knowledge.permission_refusal(
            "員工幾多人", needed, ["Sales"], TABLE_DEPT)
        self.assertIn("冇權限", refusal)

    def test_order_tables_either_sales_or_finance(self):
        needed = needed_tables("未付幾多")
        self.assertTrue(knowledge.agg_permission_ok(
            needed, ["Sales"], TABLE_DEPT))
        self.assertTrue(knowledge.agg_permission_ok(
            needed, ["Finance"], TABLE_DEPT))
        self.assertFalse(knowledge.agg_permission_ok(
            needed, ["HR"], TABLE_DEPT))

    def test_salary_doc_classify_and_visibility(self):
        self.assertEqual(knowledge.classify_doc("2026薪金表.txt"), "Finance")
        self.assertEqual(knowledge.classify_doc("payroll_jan.txt"), "Finance")
        self.assertFalse(knowledge.doc_visible_to("薪金表.txt", ["Sales"]))
        self.assertFalse(knowledge.doc_visible_to("薪金表.txt", ["HR"]))
        self.assertTrue(knowledge.doc_visible_to("薪金表.txt", ["Finance"]))
        self.assertTrue(knowledge.doc_visible_to("展覽資料.txt", ["Sales"]))


class TwoStageTest(unittest.TestCase):
    NAMES = ["IFAGM - IFA Global Markets - Waste Management",
             "IFAGM - IFA Global Markets - Waste Management_Summary",
             "Hong Kong Trade Fair 2027",
             "Berlin Expo 2027"]

    def test_exhibition_scope_always_asks(self):
        cands = knowledge.entity_candidates("展覽會開放時間係幾時", self.NAMES)
        self.assertGreaterEqual(len(cands), 2)
        # 摘要檔唔可以變成第二個候選
        self.assertEqual(
            sum("Waste" in c for c in cands), 1)
        self.assertTrue(knowledge.needs_two_stage(
            "展覽會", "展覽會開放時間係幾時", cands, confidence="high"))
        self.assertTrue(knowledge.needs_two_stage(
            "展覽會", "展覽會開放時間係幾時", cands, confidence="medium"))

    def test_named_entity_no_gate(self):
        self.assertEqual(
            knowledge.entity_candidates("IFA 幾時開放", self.NAMES), [])

    def test_enum_no_gate(self):
        cands = knowledge.entity_candidates("列出全部展覽會日期", self.NAMES)
        self.assertFalse(knowledge.needs_two_stage(
            "展覽會", "列出全部展覽會日期", cands, confidence="low"))

    def test_other_scope_low_confidence_only(self):
        cands = knowledge.entity_candidates("開放時間", self.NAMES)
        self.assertFalse(knowledge.needs_two_stage(
            "以上全部", "開放時間", cands, confidence="high"))
        self.assertTrue(knowledge.needs_two_stage(
            "以上全部", "開放時間", cands, confidence="low"))


class FakeHTTPError(Exception):
    def __init__(self, status, msg=""):
        super().__init__(msg or f"HTTP {status}")
        self.status_code = status


def ok_resp(text):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=text))])


CTX = [{"doc": "展覽資料.txt", "text": "展覽會開放時間係上午九點至下午六點。"}]


class LlmFailureTest(unittest.TestCase):
    def setUp(self):
        llm_qa._reset_llm_state()
        self.env = mock.patch.dict(
            os.environ, {"OPENROUTER_API_KEY": "sk-or-testfake"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        llm_qa._reset_llm_state()

    def test_short_timeouts(self):
        self.assertLessEqual(llm_qa._ATTEMPT_TIMEOUT, 15)
        self.assertLessEqual(llm_qa._TOTAL_TIMEOUT, 20)

    def test_classify(self):
        self.assertEqual(llm_qa._classify_error(FakeHTTPError(402))[0],
                         "credits")
        self.assertEqual(llm_qa._classify_error(
            FakeHTTPError(403, "guardrail: no endpoints found"))[0],
            "no_compliant_endpoint")
        self.assertEqual(llm_qa._classify_error(FakeHTTPError(401))[0],
                         "auth")
        self.assertEqual(llm_qa._classify_error(FakeHTTPError(429))[0],
                         "rate_limited")
        self.assertEqual(llm_qa._classify_error(FakeHTTPError(503))[0],
                         "provider_unavailable")

    def test_provider_unavailable_single_attempt_then_cooldown(self):
        calls = []

        def boom(prompt, key, model, timeout, stream=False):
            calls.append(model)
            raise FakeHTTPError(503, "provider temporarily unavailable")

        with mock.patch.object(llm_qa, "_call_model", boom):
            ans, err = llm_qa.ask_llm("開放時間係幾時", CTX)
            self.assertIsNone(err)
            self.assertTrue(llm_qa.is_retrieval_fallback(ans))
            self.assertIn("上午九點", ans)  # 降級出檢索片段, 唔留白
            self.assertEqual(len(calls), 2)  # r11: 供應商不可用試路由器一次, 上限2次
            self.assertEqual(llm_qa.LAST_LLM_FAILURE["category"],
                             "provider_unavailable")
            # 冷卻期內再問: 唔再打供應商, 即時降級
            ans2, _ = llm_qa.ask_llm("開放時間係幾時", CTX)
            self.assertTrue(llm_qa.is_retrieval_fallback(ans2))
            self.assertEqual(len(calls), 2)  # 冷卻期唔再打

    def test_model_not_found_tries_router(self):
        calls = []

        def flaky(prompt, key, model, timeout, stream=False):
            calls.append(model)
            if len(calls) == 1:
                raise FakeHTTPError(404, "model not found")
            return ok_resp("上午九點開放。【來源: 展覽資料.txt】")

        with mock.patch.object(llm_qa, "_call_model", flaky):
            ans, err = llm_qa.ask_llm("開放時間係幾時", CTX)
            self.assertIsNone(err)
            self.assertIn("上午九點", ans)
            self.assertEqual(len(calls), 2)

    def test_rate_limit_stops(self):
        calls = []

        def limited(prompt, key, model, timeout, stream=False):
            calls.append(model)
            raise FakeHTTPError(429, "rate limit")

        with mock.patch.object(llm_qa, "_call_model", limited):
            ans, _ = llm_qa.ask_llm("開放時間係幾時", CTX)
            self.assertTrue(llm_qa.is_retrieval_fallback(ans))
            self.assertEqual(len(calls), 2)  # r16 路由器重試一次
            self.assertEqual(llm_qa.LAST_LLM_FAILURE["category"],
                             "rate_limited")

    def test_stream_failure_fallback(self):
        def boom(prompt, key, model, timeout, stream=False):
            raise FakeHTTPError(503)

        with mock.patch.object(llm_qa, "_call_model", boom):
            out = "".join(llm_qa.ask_llm_stream("開放時間係幾時", CTX))
            self.assertTrue(llm_qa.is_retrieval_fallback(out))
            self.assertIn("上午九點", out)

    def test_diagnose_never_leaks_key(self):
        diag = llm_qa.diagnose_llm_config()
        self.assertTrue(diag["key_configured"])
        self.assertTrue(diag["key_format_ok"])
        self.assertNotIn("sk-or-testfake", repr(diag))
        self.assertEqual(diag["provider_prefs"],
                         {"data_collection": "deny", "zdr": True})
        self.assertTrue(all(m.endswith(":free") or m == "openrouter/free"
                            for m in diag["models"]))


class CacheTest(unittest.TestCase):
    def test_version_bump_refreshes_unpaid(self):
        agg_cache_clear()
        tables = order_tables()
        needed = needed_tables("未付幾多")
        data = {t: tables.get(t, []) for t in needed}
        ans1 = answer_query_cached("未付幾多", data, (("Sales", 1),))
        self.assertIn("46,300", ans1)
        # 開新單: 數據變 + 版本 bump -> 新數, 唔答舊快取
        tables["Sales"].append(
            {"Customer": "丙公司", "Invoice No.": "INV-3",
             "Invoice Date": "2026-12-25", "Amt": "10000",
             "Currency": "HKD", "Status": "未付"})
        data = {t: tables.get(t, []) for t in needed}
        ans2 = answer_query_cached("未付幾多", data, (("Sales", 2),))
        self.assertIn("56,300", ans2)
        # 同版本再問 = 快取命中
        hits = agg_cache_stats()["hit"]
        answer_query_cached("未付幾多", data, (("Sales", 2),))
        self.assertEqual(agg_cache_stats()["hit"], hits + 1)
        agg_cache_clear()

    def test_knowledge_index_update_invalidates_search(self):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "k.db")
            knowledge.index_text("薪金表.txt", "一月薪金總額係十萬。",
                                 db_path=db)
            hits = knowledge.search("薪金總額", db_path=db, scope="Finance")
            self.assertTrue(hits)
            self.assertEqual(
                knowledge.search("薪金總額", db_path=db, scope="其他"), [])
            knowledge.index_text("薪金表.txt", "一月薪金總額係二十萬。",
                                 db_path=db)
            hits = knowledge.search("薪金總額", db_path=db, scope="Finance")
            self.assertIn("二十萬", hits[0]["text"])


class UiTextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(APP, encoding="utf-8") as f:
            cls.src = f.read()

    def test_query_button_and_exhibition_label(self):
        self.assertIn('form_submit_button("查詢"', self.src)
        self.assertNotIn("3. 查詢", self.src)
        self.assertNotIn("3.查詢", self.src)
        self.assertIn('"展覽會資料"', self.src)

    def test_scope_switch_does_not_rerun(self):
        self.assertIn("query_submitted_state", self.src)
        self.assertIn("唔會自動重跑上一題", self.src)

    def test_elapsed_and_cache_caption(self):
        self.assertNotIn("_admin_notes", self.src)
        self.assertNotIn("耗時 {_ai_ms}", self.src)

    def test_demo_save_bumps_version(self):
        self.assertIn("_bump_ws_version(name)", self.src)


if __name__ == "__main__":
    unittest.main()
