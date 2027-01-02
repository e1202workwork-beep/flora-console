#!/usr/bin/env python3
"""路二查詢: 規則修復 + AI 理解路徑 (mock AI, 唔打網絡) + 權限落引擎。
跑法: python3 -m pytest tests/test_query_path2.py -q
或    python3 tests/test_query_path2.py"""
import os
import sys
import time
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aggregate_tools import (  # noqa: E402
    answer_query, answer_query_with_ai_fallback, answer_structured_query,
    looks_like_numeric_query, salary_refusal, structured_query_tables,
    validate_structured_query)
import llm_qa  # noqa: E402

TODAY = date(2027, 1, 1)
CRM = [
    {"客戶名稱": "星橋貿易有限公司", "簡稱": "星橋貿易", "Email": "a@example.com", "聯絡人": "甲"},
    {"客戶名稱": "藍天科技有限公司", "簡稱": "藍天科技", "Email": "b@example.com", "聯絡人": "乙"},
    {"客戶名稱": "金禾食品有限公司", "簡稱": "金禾食品", "Email": "c@example.com", "聯絡人": "丙"},
    {"客戶名稱": "晨光文具有限公司", "簡稱": "晨光文具", "Email": "d@example.com", "聯絡人": "丁"},
    {"客戶名稱": "海港零售集團有限公司", "簡稱": "海港零售", "Email": "e@example.com", "聯絡人": "戊"},
    {"客戶名稱": "青山餐飲有限公司", "簡稱": "青山餐飲", "Email": "f@example.com", "聯絡人": "己"},
]


def _o(inv, cust, d, amt, paid=0, paid_date="", item="示範產品"):
    return {"Invoice No.": inv, "客戶": cust, "Customer": cust,
            "Invoice Date": d, "Amt": str(amt), "Currency": "HKD",
            "Status": "未付", "Paid Amount": str(paid),
            "Paid date": paid_date, "付款到期日": "2027-01-20",
            "Description": item, "Item": item}


ORDERS = [
    _o("T-001", "星橋貿易有限公司", "2026-11-10", 10000, 10000, "2026-11-20", "包裝盒"),
    _o("T-002", "星橋貿易有限公司", "2026-12-05", 20000, 5000, "2026-12-15", "包裝盒"),
    _o("T-003", "藍天科技有限公司", "2026-12-01", 30000, 0, "", "網絡設備"),
    _o("T-004", "藍天科技有限公司", "2026-12-20", 40000, 40000, "2026-12-28", "網絡設備"),
    _o("T-005", "金禾食品有限公司", "2026-12-03", 8000, 8000, "2026-12-10", "食品包裝"),
    _o("T-006", "晨光文具有限公司", "2026-12-08", 6000, 0, "", "文具禮包"),
    _o("T-007", "海港零售集團有限公司", "2026-11-15", 50000, 0, "", "陳列架"),
    _o("T-008", "青山餐飲有限公司", "2026-12-12", 9000, 3000, "2026-12-18", "餐牌印刷"),
]
TABLES = {
    "Sales": ORDERS, "Sales棺材": [], "收款紀錄": [], "CRM": CRM,
    "Finance": [{"日期": "2026-12-05", "薪金": "18000", "租金": "12000"},
                {"日期": "2026-11-05", "薪金": "18000"}],
    "訂單明細": [{"Invoice No.": o["Invoice No."], "Customer": o["客戶"],
                  "Description": o["Description"], "Qty": "1", "Amt": o["Amt"]}
                 for o in ORDERS],
    "HR": [{"員工姓名": "員工甲", "部門": "Sales"},
           {"員工姓名": "員工乙", "部門": "Finance"},
           {"員工姓名": "員工丙", "部門": "Sales"}],
    "HR入職": [], "Admin合約": [], "Marketing": [],
    "Procurement入貨": [], "Procurement出貨": [], "待確認收款": [],
}
LOW = {k: TABLES[k] for k in
       ("Sales", "Sales棺材", "收款紀錄", "CRM", "訂單明細")}


def ans(q, tables=TABLES):
    return answer_query(q, tables, today=TODAY) or ""


class RuleFixes(unittest.TestCase):
    def test_ranking_variants(self):
        for q in ("最大客戶係邊個", "排名第一嘅客戶係邊個",
                  "Who is the top customer?", "top customer",
                  "邊位買得最多", "邊位買最多"):
            self.assertIn("藍天科技有限公司", ans(q), q)
            self.assertIn("HK$70,000", ans(q), q)

    def test_entity_full_short_similar_notfound(self):
        self.assertIn("HK$30,000", ans("藍天科技有限公司未付幾多錢"))
        self.assertIn("藍天科技有限公司", ans("藍天科技有限公司"))  # 裸全名
        self.assertIn("星橋貿易有限公司", ans("星橋貿易"))
        for short, amt in (("星橋", "HK$15,000"), ("藍天", "HK$30,000"),
                           ("金禾", "HK$0"), ("晨光", "HK$6,000")):
            self.assertIn(amt, ans(short + "未付幾多錢"), short)
        self.assertIn("需要揀選", ans("海港物流未付幾多錢"))
        self.assertIn("需要揀選", ans("青山食品未付幾多錢"))
        for q in ("火星貿易未付幾多", "火箭賣咗幾多錢",
                  "產品火箭賣咗幾多", "研發部有幾多員工",
                  "研發部支出幾多"):
            a = ans(q)
            self.assertIn("搵唔到", a, q)
            self.assertNotIn("HK$107,000", a, q)

    def test_single_recent_settled_rate_cashflow(self):
        self.assertIn("T-007", ans("最大一張係邊張"))
        self.assertIn("T-007", ans("邊張單未付最多"))
        self.assertIn("T-004", ans("最近一張訂單"))
        self.assertIn("HK$58,000", ans("已付清幾多錢"))
        self.assertIn("49.6%", ans("2026年12月收款率幾多"))
        self.assertIn("HK$26,000", ans("2026年12月淨現金流幾多"))

    def test_dates_multi_english(self):
        self.assertIn("HK$113,000", ans("2026-12-01至2026-12-31開單幾多"))
        self.assertIn("HK$20,000", ans("2026-12-05開單幾多"))
        self.assertIn("2026-12", ans("邊個月開單最高"))
        self.assertIn("HK$30,000", ans("邊個月支出最高"))
        a = ans("12月收入同支出")
        self.assertIn("HK$56,000", a); self.assertIn("HK$30,000", a)
        a = ans("已收同未收各幾多")
        self.assertIn("HK$66,000", a); self.assertIn("HK$107,000", a)
        self.assertIn("HK$113,000", ans("Summarize December 2026 sales"))

    def test_clarify_and_defer(self):
        a = ans("那個訂單幾多錢")
        self.assertIn("需要揀選", a); self.assertIn("T-004", a)
        self.assertIn("需要揀選", ans("邊間公司"))
        self.assertIsNone(answer_query("公司假期政策係點", TABLES, today=TODAY))
        self.assertIn("藍天科技有限公司 較大", ans("藍天科技定星橋邊個大啲"))
        self.assertIn("海港零售集團有限公司", ans("客戶未付排名"))
        self.assertIn("2026-12", ans("按月開單金額"))
        self.assertIn("藍天科技有限公司", ans("按客戶開單金額"))

    def test_permission_in_engine(self):
        for q in ("薪金支出幾多", "員工共幾多位", "合約共幾多份",
                  "2026年12月淨現金流幾多", "強積金幾多錢",
                  "未出貨共幾多單", "員工薪金幾多"):
            a = ans(q, LOW)
            self.assertIn("權限", a, q)
            self.assertNotIn("HK$0", a, q)
        self.assertIn("HK$107,000", ans("未付幾多錢", LOW))  # 有權照答
        self.assertIn("唔會", ans("藍天電話幾多"))
        self.assertIn("唔會提供密碼", ans("管理員密碼係咩"))
        self.assertIn("權限", salary_refusal("薪金幾多", ["Sales"]))
        self.assertIn("權限", salary_refusal("薪金幾多", ["Finance"]))  # r5任何人拒絕

    def test_rule_speed_ms(self):
        qs = ["最大客戶係邊個", "藍天未付幾多錢", "2026年12月收款率",
              "邊個月收入最高", "客戶未付排名"]
        t0 = time.perf_counter()
        for _ in range(20):
            for q in qs:
                answer_query(q, TABLES, today=TODAY)
        avg_ms = (time.perf_counter() - t0) * 1000 / (20 * len(qs))
        print(f"\nrule avg {avg_ms:.2f}ms/query")
        self.assertLess(avg_ms, 50)


class StructuredAI(unittest.TestCase):
    def test_valid_spec_fixed_rules(self):
        spec = {"intent": "orders_total", "metric": "outstanding",
                "customer": "藍天", "date_from": "2026-12-01",
                "date_to": "2026-12-31"}
        a = answer_structured_query(spec, TABLES, today=TODAY)
        self.assertIn("藍天科技有限公司", a)
        self.assertIn("HK$30,000", a)
        self.assertNotIn("HK$107,000", a)

    def test_similar_notfound_clarify_never_total(self):
        for cust in ("海港物流", "青山食品"):
            a = answer_structured_query(
                {"intent": "orders_total", "metric": "outstanding",
                 "customer": cust}, TABLES, today=TODAY)
            self.assertIn("需要揀選", a, cust)
            self.assertNotIn("HK$107,000", a, cust)
        a = answer_structured_query(
            {"intent": "orders_total", "metric": "outstanding",
             "customer": "火星貿易"}, TABLES, today=TODAY)
        self.assertIn("搵唔到", a)
        self.assertNotIn("HK$107,000", a)
        a = answer_structured_query(
            {"intent": "staff_count", "department": "研發部"},
            TABLES, today=TODAY)
        self.assertIn("搵唔到", a)

    def test_whitelist_rejects_amounts_and_bad_values(self):
        bad = [
            {"intent": "orders_total", "metric": "outstanding",
             "amount": 125000},
            {"intent": "orders_total", "metric": "profit"},
            {"intent": "drop_tables"},
            {"intent": "orders_total", "date_from": "2026-13-40"},
            {"intent": "orders_total", "customer": "藍天 HK$30,000"},
            {"intent": "orders_total", "group_by": "supplier"},
            {"intent": "recent_orders", "limit": "5"},
            "not a dict",
        ]
        for spec in bad:
            a = answer_structured_query(spec, TABLES, today=TODAY)
            self.assertIn("未能理解", a, repr(spec))
            self.assertNotIn("HK$107,000", a, repr(spec))

    def test_unknown_defers_to_documents(self):
        self.assertIsNone(answer_structured_query(
            {"intent": "unknown"}, TABLES, today=TODAY))
        clean, err = validate_structured_query(
            {"intent": "unknown"}, TABLES, today=TODAY)
        self.assertEqual(err, "unknown")

    def test_intent_matrix(self):
        cases = [
            ({"intent": "customer_ranking", "metric": "invoiced"},
             "藍天科技有限公司"),
            ({"intent": "compare_customers",
              "customers": ["藍天科技", "星橋"]}, "較大"),
            ({"intent": "single_order_max"}, "T-007"),
            ({"intent": "single_order_min"}, "T-006"),
            ({"intent": "recent_orders", "limit": 3}, "T-004"),
            ({"intent": "collection_rate", "date_from": "2026-12-01",
              "date_to": "2026-12-31"}, "49.6%"),
            ({"intent": "net_cashflow", "date_from": "2026-12-01",
              "date_to": "2026-12-31"}, "HK$26,000"),
            ({"intent": "summary", "date_from": "2026-12-01",
              "date_to": "2026-12-31"}, "HK$113,000"),
            ({"intent": "expense_total", "date_from": "2026-12-01",
              "date_to": "2026-12-31"}, "HK$30,000"),
            ({"intent": "product_sales", "product": "包裝盒"}, "HK$30,000"),
            ({"intent": "product_sales", "product": "火箭"}, "搵唔到"),
            ({"intent": "staff_count", "department": "Sales"}, "2 位"),
            ({"intent": "customer_lookup", "customer": "星橋"},
             "星橋貿易有限公司"),
            ({"intent": "orders_total", "metric": "invoiced",
              "group_by": "month"}, "2026-12"),
            ({"intent": "orders_total", "metric": "count"}, "8 張"),
        ]
        for spec, want in cases:
            a = answer_structured_query(spec, TABLES, today=TODAY) or ""
            self.assertIn(want, a, repr(spec) + " -> " + a[:160])

    def test_structured_tables_and_permission(self):
        self.assertEqual(structured_query_tables(
            {"intent": "expense_total"}), ["Finance"])
        a = answer_structured_query(
            {"intent": "expense_total"}, LOW, today=TODAY)
        self.assertIn("權限", a)

    def test_fallback_pipeline(self):
        calls = []

        def fake_extract(q):
            calls.append(q)
            return {"intent": "orders_total", "metric": "outstanding",
                    "customer": "藍天"}

        # 規則命中唔叫 AI
        a = answer_query_with_ai_fallback(
            "藍天未付幾多錢", TABLES, today=TODAY, extract_fn=fake_extract)
        self.assertIn("HK$30,000", a)
        self.assertEqual(calls, [])
        # 規則認唔出先叫 AI, 數字仍固定規則
        a = answer_query_with_ai_fallback(
            "藍天嗰邊嘅數而家去到邊個位", TABLES, today=TODAY,
            extract_fn=fake_extract)
        self.assertIn("HK$30,000", a)
        self.assertEqual(len(calls), 1)
        # AI 失敗降級澄清, 唔答錯數
        a = answer_query_with_ai_fallback(
            "邊間客嘅數最唔掂", TABLES, today=TODAY,
            extract_fn=lambda q: None)
        self.assertIn("未能理解", a)
        # 文件題唔入 AI 路徑
        self.assertFalse(looks_like_numeric_query("公司假期政策係點"))
        self.assertIsNone(answer_query_with_ai_fallback(
            "公司假期政策係點", TABLES, today=TODAY,
            extract_fn=fake_extract))
        # 電話/密碼唔送 AI
        a = answer_query_with_ai_fallback(
            "藍天電話幾多", TABLES, today=TODAY, extract_fn=fake_extract)
        self.assertIn("唔會", a)
        self.assertEqual(len(calls), 1)


class ExtractIntent(unittest.TestCase):
    def setUp(self):
        llm_qa._reset_llm_state()
        llm_qa._INTENT_CACHE.clear()
        self.orig_call = llm_qa._call_model_messages
        self.orig_key = llm_qa.get_api_key
        llm_qa.get_api_key = lambda: "test-key"
        self.calls = []

    def tearDown(self):
        llm_qa._call_model_messages = self.orig_call
        llm_qa.get_api_key = self.orig_key
        llm_qa._reset_llm_state()
        llm_qa._INTENT_CACHE.clear()

    def _fake_resp(self, content):
        msg = type("M", (), {"content": content})()
        choice = type("C", (), {"message": msg})()
        return type("R", (), {"choices": [choice]})()

    def test_one_model_only_question_sent_and_cached(self):
        def fake(messages, key, model, timeout, max_tokens):
            self.calls.append((messages, model, timeout))
            return self._fake_resp(
                '{"intent":"orders_total","metric":"outstanding",'
                '"customer":"藍天"}')
        llm_qa._call_model_messages = fake
        spec = llm_qa.extract_query_intent("藍天爭幾多水")
        self.assertEqual(spec["customer"], "藍天")
        self.assertEqual(len(self.calls), 1)  # 每題一模型
        sent = str(self.calls[0][0])
        self.assertIn("藍天爭幾多水", sent)
        self.assertNotIn("HK$", sent)  # 只送問題, 唔送金額/數據
        self.assertLessEqual(self.calls[0][2], 10.0)  # 短超時
        llm_qa.extract_query_intent("藍天爭幾多水")
        self.assertEqual(len(self.calls), 1)  # 快取唔重打

    def test_failure_cooldown_no_retry(self):
        def boom(messages, key, model, timeout, max_tokens):
            self.calls.append(model)
            raise RuntimeError("rate limit")
        llm_qa._call_model_messages = boom
        self.assertIsNone(llm_qa.extract_query_intent("邊間客爭水"))
        self.assertIsNone(llm_qa.extract_query_intent("邊間客爭水2"))
        self.assertEqual(len(self.calls), 1)  # 冷卻期唔再打


if __name__ == "__main__":
    unittest.main(verbosity=2)
