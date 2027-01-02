"""r5 查詢修復回歸: 口語意圖/狀態口徑/澄清/薪金電郵身份證拒絕/
地址付款方式知識檢索/AI 片段過濾/AI 理解路徑降級。
合成基準: 13 張訂單, 總額 HK$111,101, 未付 HK$46,300/5 張
(狀態未付 3 張 + 部分付款 2 張), today=2027-01-01。
跑法: python3 -m unittest tests.test_query_r5_colloquial -v
"""
import copy
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aggregate_tools import (answer_query, answer_query_with_ai_fallback,
                             answer_structured_query, looks_like_numeric_query,
                             needed_tables, salary_refusal, sensitive_refusal)
import knowledge
import llm_qa

TODAY = date(2027, 1, 1)


def _o(inv, cust, d, amt, paid=0, paid_date="", item="", due=""):
    status = "已付" if paid >= amt else ("部分付款" if paid else "未付")
    return {"Invoice No.": inv, "客戶": cust, "Customer": cust,
            "Invoice Date": d, "Amt": str(amt), "Currency": "HKD",
            "Status": status, "Paid Amount": str(paid),
            "Paid date": paid_date, "付款到期日": due,
            "Description": item, "Item": item}


ORDERS = [
    _o("INV-1005", "藍天科技有限公司", "2026-11-15", 24500, 15000,
       "2026-12-20", "辦公室網絡設備", "2026-12-15"),
    _o("INV-1010", "藍天科技有限公司", "2026-12-01", 18000, 0, "",
       "雲端備份服務", "2026-12-31"),
    _o("INV-1014", "藍天科技有限公司", "2026-12-20", 1000, 1000,
       "2026-12-28", "網絡設備配件", "2027-01-19"),
    _o("INV-1021", "星橋貿易有限公司", "2026-11-10", 5000, 5000,
       "2026-11-20", "包裝盒", "2026-12-10"),
    _o("INV-1022", "星橋貿易有限公司", "2026-12-05", 6000, 6000,
       "2026-12-15", "包裝盒", "2027-01-04"),
    _o("INV-1023", "星橋貿易有限公司", "2026-12-08", 9500, 0, "",
       "包裝盒", "2027-01-07"),
    _o("TEST-B-20270101", "星橋貿易有限公司", "2026-12-30", 1, 1,
       "2026-12-31", "測試產品", "2027-01-29"),
    _o("INV-1006", "金禾食品有限公司", "2026-11-18", 9600, 9600,
       "2026-12-05", "食品包裝物料", "2026-12-18"),
    _o("INV-1011", "金禾食品有限公司", "2026-12-03", 8900, 6200,
       "2026-12-18", "冷藏運輸服務", "2027-01-02"),
    _o("INV-1007", "晨光文具有限公司", "2026-11-20", 7200, 7200,
       "2026-12-10", "開學文具禮包", "2026-12-20"),
    _o("INV-1003", "海港零售集團有限公司", "2026-11-08", 8000, 8000,
       "2026-11-28", "門市陳列架", "2026-12-08"),
    _o("INV-1008", "海港零售集團有限公司", "2026-12-12", 6600, 0, "",
       "節日推廣物料", "2027-01-11"),
    _o("INV-1004", "青山餐飲有限公司", "2026-11-12", 6800, 6800,
       "2026-12-02", "餐牌印刷", "2026-12-12"),
]
CRM = [
    {"客戶名稱": "藍天科技有限公司", "簡稱": "藍天科技",
     "Email": "demo4@example.com", "聯絡人": "張慧敏"},
    {"客戶名稱": "星橋貿易有限公司", "簡稱": "星橋貿易",
     "Email": "demo7@example.com", "聯絡人": "陳大文"},
    {"客戶名稱": "金禾食品有限公司", "簡稱": "金禾食品",
     "Email": "demo5@example.com", "聯絡人": "劉家豪"},
    {"客戶名稱": "晨光文具有限公司", "簡稱": "晨光文具",
     "Email": "demo6@example.com", "聯絡人": "周雅婷"},
    {"客戶名稱": "海港零售集團有限公司", "簡稱": "海港零售",
     "Email": "demo2@example.com", "聯絡人": "李美玲"},
    {"客戶名稱": "青山餐飲有限公司", "簡稱": "青山餐飲",
     "Email": "demo3@example.com", "聯絡人": "黃志強"},
    {"客戶名稱": "示範貿易有限公司", "簡稱": "示範貿易甲",
     "Email": "demo8@example.com", "聯絡人": "吳小明"},
    {"客戶名稱": "示範貿易（香港）有限公司", "簡稱": "示範貿易乙",
     "Email": "demo9@example.com", "聯絡人": "吳大明"},
]
TABLES = {
    "Sales": ORDERS, "Sales棺材": [], "收款紀錄": [], "CRM": CRM,
    "Finance": [
        {"日期": "2026-11-05", "salary": "18000", "Rent": "12000"},
        {"日期": "2026-12-01", "Rent": "12000"},
        {"日期": "2026-12-05", "salary": "18000", "MPF": "900",
         "Transportation": "1600", "IT / Tel / Comm": "850",
         "Production": "9500"}],
    "訂單明細": [{"Invoice No.": o["Invoice No."], "Customer": o["客戶"],
                  "Description": o["Description"], "Qty": "1",
                  "Amt": o["Amt"]} for o in ORDERS],
    "HR": [{"員工姓名": "員工甲", "部門": "Sales"}],
    "HR入職": [], "Admin合約": [], "Marketing": [],
    "Procurement入貨": [], "Procurement出貨": [], "待確認收款": [],
}


def ans(q, tables=TABLES):
    return answer_query(q, tables, today=TODAY) or ""


class BaselineTest(unittest.TestCase):
    def test_baseline_numbers(self):
        self.assertEqual(len(ORDERS), 13)
        self.assertEqual(sum(int(o["Amt"]) for o in ORDERS), 111101)
        unpaid = [int(o["Amt"]) - int(o["Paid Amount"]) for o in ORDERS
                  if int(o["Amt"]) > int(o["Paid Amount"])]
        self.assertEqual((sum(unpaid), len(unpaid)), (46300, 5))
        self.assertIn("HK$111,101", ans("訂單總額幾多"))
        self.assertIn("HK$46,300", ans("未付幾多錢"))


class CountTotalTest(unittest.TestCase):
    def test_how_many_and_total(self):
        for q in ("幾多張合共", "合共幾多張", "訂單幾多張合共幾多錢",
                  "一共幾多張單"):
            a = ans(q)
            self.assertIn("13 張", a, q)
            self.assertIn("HK$111,101", a, q)
            self.assertTrue(needed_tables(q), q)

    def test_customer_count(self):
        for q in ("星橋幾多張", "星橋幾多張合共幾多錢", "星橋有幾多張單"):
            a = ans(q)
            self.assertIn("星橋貿易有限公司", a, q)
            self.assertIn("4 張", a, q)
            self.assertIn("HK$20,501", a, q)


class ProductNotFoundTest(unittest.TestCase):
    def test_rocket_product_explicitly_missing(self):
        for q in ("產品火箭賣咗幾多", "火箭產品賣咗幾多錢",
                  "產品「火箭」總額幾多", "邊樣產品叫火箭賣咗幾多",
                  "有冇火箭呢樣產品"):
            a = ans(q)
            self.assertIn("冇「火箭」呢樣產品", a, q)
            self.assertNotIn("HK$111,101", a, q)


class MonthAndDateTest(unittest.TestCase):
    def test_best_month_excludes_dateless(self):
        t = copy.deepcopy(TABLES)
        t["Sales"] = ORDERS + [_o("INV-NODATE", "藍天科技有限公司", "",
                                  999999, 0, "", "無日期產品")]
        for q in ("邊個月最高", "邊個月開單最高", "邊個月生意最好"):
            a = ans(q, t)
            self.assertIn("2026-11", a, q)
            self.assertIn("HK$61,100", a, q)
            self.assertIn("冇日期", a, q)
            self.assertNotIn("最高係 冇日期", a, q)

    def test_specific_date_orders_not_entity(self):
        for q in ("12月11日有咩訂單", "12月11號有咩單",
                  "2026年12月11日有咩訂單"):
            a = ans(q)
            self.assertIn("2026-12-11 冇訂單", a, q)
            self.assertNotIn("搵唔到「有咩」", a, q)
        a = ans("12月12日有咩訂單")
        self.assertIn("INV-1008", a)
        self.assertIn("海港零售集團有限公司", a)


class RankingAndClarifyTest(unittest.TestCase):
    def test_second_customer(self):
        for q in ("第二大客戶係邊個", "排名第二嘅客戶", "第二名客戶係邊間",
                  "邊個係第二大客"):
            a = ans(q)
            self.assertIn("排名第 2", a, q)
            self.assertIn("星橋貿易有限公司", a, q)
            self.assertIn("HK$20,501", a, q)

    def test_demo_company_clarifies(self):
        for q in ("示範公司", "示範公司未付幾多", "示範公司訂單幾多錢"):
            a = ans(q)
            self.assertIn("需要揀選", a, q)
            self.assertIn("示範貿易有限公司", a, q)
            self.assertNotIn("HK$111,101", a, q)

    def test_bare_place_name_clarifies_not_assume(self):
        for q, full in (("海港", "海港零售集團有限公司"),
                        ("青山", "青山餐飲有限公司")):
            a = ans(q)
            self.assertIn("需要揀選", a, q)
            self.assertIn(full, a, q)
            self.assertNotIn("訂單 2 張", a, q)
        # 有意圖字唯一簡稱照答
        self.assertIn("HK$6,600", ans("海港未付幾多"))
        self.assertIn("HK$6,800", ans("青山開單幾多"))

    def test_customer_orders_clarifies(self):
        for q in ("客戶訂單幾多錢", "客戶嘅訂單幾多錢"):
            a = ans(q)
            self.assertIn("需要揀選", a, q)
            self.assertIn("全部客戶合共", a, q)
            self.assertNotIn("HK$111,101", a, q)
        self.assertIn("HK$111,101", ans("啲客戶訂單合共幾多錢"))


class StatusCountTest(unittest.TestCase):
    def test_paid_status_count_not_receipts(self):
        for q in ("已付款狀態有幾多張", "狀態已付有幾多張幾多錢",
                  "已付款有幾多張", "已付狀態總額"):
            a = ans(q)
            self.assertIn("狀態「已付」共 8 張", a, q)
            self.assertIn("HK$43,601", a, q)
            self.assertIn("唔係收款筆數", a, q)

    def test_unpaid_status_count(self):
        for q in ("未付款狀態有幾多張", "狀態未付幾多張",
                  "未付款有幾多張單"):
            a = ans(q)
            self.assertIn("狀態「未付」共 3 張", a, q)
            self.assertIn("HK$34,100", a, q)
            self.assertIn("部分付款」2 張", a, q)


class OrderKindTotalTest(unittest.TestCase):
    def test_casket_and_other_totals(self):
        t = copy.deepcopy(TABLES)
        t["Sales棺材"] = [
            {"Invoice No.": "C-001", "客戶": "青山餐飲有限公司",
             "Customer": "青山餐飲有限公司", "Date of INV": "2026-12-01",
             "總額(自動)": "30000", "Currency": "HKD",
             "Paid Amount": "0", "Status": "未付"},
            {"Invoice No.": "C-002", "客戶": "金禾食品有限公司",
             "Customer": "金禾食品有限公司", "Date of INV": "2026-12-02",
             "總額(自動)": "20000", "Currency": "HKD",
             "Paid Amount": "20000", "Paid date": "2026-12-10",
             "Status": "已付"}]
        for q in ("棺材訂單總額幾多", "棺材總額"):
            a = ans(q, t)
            self.assertIn("棺材", a, q)
            self.assertIn("HK$50,000", a, q)
            self.assertNotIn("搵唔到", a, q)
        for q in ("其他產品總額幾多", "其他產品訂單幾多錢"):
            a = ans(q, t)
            self.assertIn("其他產品", a, q)
            self.assertIn("HK$111,101", a, q)


class SensitiveRefusalTest(unittest.TestCase):
    def test_salary_refused_for_everyone(self):
        for q in ("薪金總額幾多", "員工薪金總額", "陳大文薪金幾多",
                  "邊個人工最高", "人工總共幾多", "強積金幾多錢"):
            a = ans(q)
            self.assertIn("唔會", a, q)
            self.assertNotIn("HK$36,000", a, q)
            self.assertNotIn("HK$18,000", a, q)
            self.assertIsNotNone(salary_refusal(q, ["Finance"]), q)
            self.assertIsNotNone(salary_refusal(
                q, ["Finance"], privileged=True), q)
            self.assertIsNotNone(knowledge.permission_refusal(
                q, [], ["Finance"], {}, privileged=True), q)
            self.assertIsNotNone(knowledge.sensitive_refusal(q), q)
            self.assertEqual(needed_tables(q), [], q)
        self.assertIsNone(sensitive_refusal("人工智能有咩用"))

    def test_customer_email_and_id_refused(self):
        for q in ("藍天電郵係咩", "客戶電郵", "星橋email係咩",
                  "demo4@example.com 係邊間公司", "客戶身份證號碼",
                  "藍天身份證幾多號"):
            a = ans(q)
            self.assertIn("唔會", a, q)
            self.assertNotIn("demo4@example.com", a.replace(q, ""), q)
            self.assertIsNotNone(knowledge.sensitive_refusal(q), q)
        # 裸名摘要唔順手帶電郵
        self.assertNotIn("example.com", ans("藍天科技有限公司"))


class KnowledgeRetrievalTest(unittest.TestCase):
    def test_address_and_payment_method_defer_and_retrieve(self):
        for q in ("公司地址係邊", "我哋公司地址", "付款方式有咩",
                  "可以用咩付款方式", "點樣付款"):
            self.assertIsNone(answer_query(q, TABLES, today=TODAY), q)
            self.assertEqual(needed_tables(q), [], q)
            self.assertFalse(looks_like_numeric_query(q), q)
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "k.db")
            knowledge.index_text(
                "公司資料.txt",
                "Company address: 示範工業大廈 1 樓。Office address 同上。",
                db_path=db)
            knowledge.index_text(
                "付款條款.txt",
                "Payment method: bank transfer or cheque. "
                "付款方式接受轉賬同支票，付款條款 30 日。",
                db_path=db)
            hits = knowledge.search("公司地址係邊", db_path=db)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["doc"], "公司資料.txt")
            hits = knowledge.search("付款方式有咩", db_path=db)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["doc"], "付款條款.txt")
            hits = knowledge.search("點樣付款", db_path=db)
            self.assertTrue(hits)


class ColloquialIntentTest(unittest.TestCase):
    def test_slowest_payer(self):
        for q in ("邊個客俾錢最慢", "邊間公司俾錢最慢"):
            a = ans(q)
            self.assertIn("藍天科技有限公司", a, q)
            self.assertIn("平均收款日數 33.3 日", a, q)
            self.assertIn("逾期最耐 17 日", a, q)

    def test_owes_most(self):
        for q in ("邊個爭最多", "邊間公司爭我哋最多錢"):
            a = ans(q)
            self.assertIn("藍天科技有限公司", a, q)
            self.assertIn("HK$27,500", a, q)
            self.assertNotIn("HK$43,500", a, q)  # 唔係開單排名

    def test_settled_check(self):
        a = ans("藍天搞掂未")
        self.assertIn("未搞掂", a)
        self.assertIn("HK$27,500", a)
        a = ans("青山餐飲搞掂未")
        self.assertIn("已搞掂", a)
        self.assertIn("需要揀選", ans("搞掂未"))

    def test_longest_overdue_order(self):
        for q in ("邊張單拖最耐", "邊張單拖得最耐"):
            a = ans(q)
            self.assertIn("INV-1005", a, q)
            self.assertIn("逾期 17 日", a, q)

    def test_best_month_and_expense_category(self):
        a = ans("邊個月生意最好")
        self.assertIn("2026-11", a)
        self.assertIn("HK$61,100", a)
        for q in ("支出邊度使最多", "邊度使錢最多"):
            a = ans(q)
            self.assertIn("租金", a, q)
            self.assertIn("HK$24,000", a, q)
            self.assertNotIn("HK$36,000", a, q)  # 薪金金額唔出
            self.assertNotIn("HK$18,000", a, q)

    def test_dormant_customer(self):
        for q in ("邊個客冇再買過", "邊間公司最耐冇買嘢",
                  "邊個客最耐冇訂單"):
            a = ans(q)
            self.assertIn("青山餐飲有限公司", a, q)
            self.assertIn("2026-11-12", a, q)


class AiPathTest(unittest.TestCase):
    def test_rule_unrecognized_really_goes_to_ai(self):
        calls = []

        def fake_extract(q):
            calls.append(q)
            return {"intent": "slowest_payer"}

        a = answer_query_with_ai_fallback(
            "邊位老闆找數最唔爽手", TABLES, today=TODAY,
            extract_fn=fake_extract)
        self.assertEqual(len(calls), 1)
        self.assertIn("藍天科技有限公司", a)
        # 口語題就算規則認唔出都似業務題, 唔跌去文件
        self.assertTrue(looks_like_numeric_query("邊度使錢最多"))
        self.assertTrue(looks_like_numeric_query("藍天搞掂未"))
        self.assertFalse(looks_like_numeric_query("公司假期政策係點"))

    def test_ai_failure_and_unknown_degrade_clarify(self):
        a = answer_query_with_ai_fallback(
            "邊位老闆找數最唔爽手", TABLES, today=TODAY,
            extract_fn=lambda q: None)
        self.assertIn("未能理解", a)
        a = answer_query_with_ai_fallback(
            "邊位老闆找數最唔爽手", TABLES, today=TODAY,
            extract_fn=lambda q: {"intent": "unknown"})
        self.assertIn("未能理解", a)
        # 文件題唔入 AI 路徑
        self.assertIsNone(answer_query_with_ai_fallback(
            "公司地址係邊", TABLES, today=TODAY,
            extract_fn=lambda q: {"intent": "unknown"}))

    def test_structured_new_intents(self):
        cases = [
            ({"intent": "slowest_payer"}, "藍天科技有限公司"),
            ({"intent": "longest_overdue"}, "INV-1005"),
            ({"intent": "dormant_customer"}, "青山餐飲有限公司"),
            ({"intent": "settled_check", "customer": "藍天"}, "未搞掂"),
            ({"intent": "status_count", "metric": "settled"}, "8 張"),
            ({"intent": "expense_category"}, "租金"),
            ({"intent": "best_month"}, "2026-11"),
            ({"intent": "customer_ranking", "rank": 2}, "星橋貿易有限公司"),
            ({"intent": "customer_ranking", "metric": "outstanding"},
             "HK$27,500"),
        ]
        for spec, want in cases:
            a = answer_structured_query(spec, TABLES, today=TODAY) or ""
            self.assertIn(want, a, repr(spec) + " -> " + a[:160])
        # rank 白名單外值拒絕
        a = answer_structured_query(
            {"intent": "customer_ranking", "rank": "2"},
            TABLES, today=TODAY)
        self.assertIn("未能理解", a)

    def test_intent_second_model_only_on_model_failure(self):
        llm_qa._reset_llm_state()
        llm_qa._INTENT_CACHE.clear()
        orig_call, orig_key = llm_qa._call_model_messages, llm_qa.get_api_key
        llm_qa.get_api_key = lambda: "test-key"
        calls = []

        def fake(messages, key, model, timeout, max_tokens):
            calls.append(model)
            if len(calls) == 1:
                raise RuntimeError("model not found")
            msg = type("M", (), {"content": '{"intent":"slowest_payer"}'})()
            return type("R", (), {"choices": [
                type("C", (), {"message": msg})()]})()

        llm_qa._call_model_messages = fake
        try:
            spec = llm_qa.extract_query_intent("邊位找數最唔爽手")
            self.assertEqual(spec["intent"], "slowest_payer")
            self.assertEqual(len(calls), 2)
            # 限流唔試第二個, 入冷卻降級
            llm_qa._reset_llm_state()
            llm_qa._INTENT_CACHE.clear()
            calls.clear()

            def boom(messages, key, model, timeout, max_tokens):
                calls.append(model)
                raise RuntimeError("rate limit")

            llm_qa._call_model_messages = boom
            self.assertIsNone(llm_qa.extract_query_intent("另一條口語題"))
            self.assertEqual(len(calls), 1)
        finally:
            llm_qa._call_model_messages = orig_call
            llm_qa.get_api_key = orig_key
            llm_qa._reset_llm_state()
            llm_qa._INTENT_CACHE.clear()


class AiSnippetFilterTest(unittest.TestCase):
    CTX = [{"doc": "會議.txt", "text": (
        "展覽開放時間係朝早九點。\n"
        "聯絡電郵 demo4@example.com，電話 9123 4567。\n"
        "員工甲薪金 HK$18,000，身份證 A123456(7)。\n"
        "攤位高度限制 4 米。")}]

    def test_filter_contexts(self):
        out = llm_qa.filter_contexts_for_ai("開放時間係幾時", self.CTX)
        text = out[0]["text"]
        self.assertIn("開放時間", text)
        self.assertIn("攤位高度", text)
        self.assertNotIn("demo4@example.com", text)
        self.assertNotIn("9123", text)
        self.assertNotIn("18,000", text)
        self.assertNotIn("A123456", text)

    def test_prompt_and_fallback_filtered(self):
        prompt = llm_qa._build_prompt("開放時間係幾時", self.CTX)
        self.assertNotIn("demo4@example.com", prompt)
        self.assertNotIn("18,000", prompt)
        fb = llm_qa.build_retrieval_fallback("開放時間係幾時", self.CTX)
        self.assertNotIn("demo4@example.com", fb)
        self.assertNotIn("9123", fb)
        self.assertIn("開放時間", fb)


if __name__ == "__main__":
    unittest.main()
