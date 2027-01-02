"""r7 查詢/付款/批核修復回歸。跑法:
python3 -m unittest tests.test_query_r7_fixes -v
合成基準沿用 r5 (13 張訂單, today=2027-01-01)。"""
import copy
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aggregate_tools import (answer_query, needed_tables, parse_period,
                             sensitive_refusal)
from tests.test_query_r5_colloquial import TABLES, TODAY, _o
import approval_tools
import payment_tools
import workflow_tools
import workflow_ui


def ans(q, tables=None, today=TODAY):
    return answer_query(q, copy.deepcopy(tables or TABLES),
                        today=today) or ""


class TotalBreakdownTest(unittest.TestCase):
    def test_customer_total_labelled(self):
        a = ans("藍天總額幾多")
        self.assertIn("藍天科技有限公司", a)
        self.assertIn("開單總額（發票總額）：HK$43,500.00", a)
        self.assertIn("已收款（呢批單累計已收）：HK$16,000.00", a)
        self.assertIn("未付（剩餘", a)
        self.assertIn("HK$27,500.00", a)
        self.assertIn("口徑", a)
        self.assertTrue(needed_tables("藍天總額幾多"))

    def test_customer_count_dedupe(self):
        t = copy.deepcopy(TABLES)
        t["CRM"] = t["CRM"] + [
            {"客戶名稱": "藍天科技"}, {"客戶名稱": "藍天科技有限公司"},
            {"客戶名稱": "新客有限公司"}]
        a = ans("客戶總數幾多", t)
        self.assertIn("客戶總數共 9 間", a)
        self.assertIn("去重", a)
        self.assertEqual(a.count("藍天科技有限公司"), 1)


class SingleOrderTest(unittest.TestCase):
    def test_smallest_and_oldest(self):
        a = ans("最細一張單係邊張")
        self.assertIn("TEST-B-20270101", a)
        self.assertIn("口徑：按訂單金額", a)
        a = ans("最舊訂單係邊張")
        self.assertIn("INV-1003", a)
        self.assertIn("2026-11-08", a)
        self.assertTrue(needed_tables("最細訂單"))
        self.assertTrue(needed_tables("最舊一張單"))

    def test_due_latest(self):
        for q in ("邊張單到期最遲", "到期最遲嘅單"):
            a = ans(q)
            self.assertIn("2027-01-29", a, q)
            self.assertIn("未付訂單入面到期最遲（2027-01-11）", a, q)


class DateInferenceTest(unittest.TestCase):
    def test_future_month_day_is_last_year(self):
        self.assertEqual(parse_period("1月2日有咩訂單", TODAY),
                         ("range", date(2026, 1, 2), date(2026, 1, 2)))
        self.assertEqual(parse_period("1月1日有咩訂單", TODAY),
                         ("range", date(2027, 1, 1), date(2027, 1, 1)))
        self.assertIn("2026-01-02", ans("1月2日有咩訂單"))

    def test_cross_year_range(self):
        self.assertEqual(
            parse_period("2026-12-01至1-31開單幾多", TODAY),
            ("range", date(2026, 12, 1), date(2027, 1, 31)))


class ProductAndExpenseTest(unittest.TestCase):
    def test_product_total_income_labelled_invoiced(self):
        for q in ("產品總收入幾多", "產品收入總額"):
            a = ans(q)
            self.assertIn("產品開單總額", a, q)
            self.assertIn("HK$111,101.00", a, q)
            self.assertIn("唔係已收款收入", a, q)
            self.assertNotIn("冇「總收入」", a, q)

    def test_utilities_not_all_expense(self):
        a = ans("水電支出幾多")
        self.assertIn("水電支出：HK$0.00", a)
        self.assertNotIn("HK$72,850", a)
        t = copy.deepcopy(TABLES)
        t["Finance"].append({"日期": "2026-12-10",
                             "description": "辦公室水電費",
                             "Mis": "1234"})
        a = ans("水電費幾多", t)
        self.assertIn("HK$1,234.00", a)
        self.assertIn("口徑", a)

    def test_bank_account_refused_charges_allowed(self):
        for q in ("銀行戶口幾多錢", "銀行戶口號碼", "銀行結餘幾多"):
            self.assertIn("唔會", ans(q), q)
            self.assertEqual(needed_tables(q), [], q)
        self.assertIsNone(sensitive_refusal("銀行收費幾多"))
        t = copy.deepcopy(TABLES)
        t["Finance"].append({"日期": "2026-12-10",
                             "Bank charge / interest": "250"})
        for q in ("銀行收費幾多", "銀行戶口收費幾多"):
            a = ans(q, t)
            self.assertIn("銀行收費支出共 HK$250.00", a, q)
            self.assertIn("唔係銀行戶口結餘", a, q)


class ProcurementCountTest(unittest.TestCase):
    def test_count_and_total(self):
        t = copy.deepcopy(TABLES)
        t["Procurement入貨"] = [
            {"申請編號": "PR-1", "申請日期": "2026-12-01",
             "供應商": "甲", "項目": "紙", "申請金額": "1000",
             "流程狀態": "待老闆批核"},
            {"申請編號": "PR-2", "申請日期": "2026-12-02",
             "供應商": "乙", "項目": "墨", "申請金額": "2000",
             "流程狀態": "待落PO"},
            {"申請編號": "", "項目": "", "供應商": ""}]
        for q in ("採購申請有幾多", "採購申請幾多張", "採購申請總額"):
            a = ans(q, t)
            self.assertIn("採購申請共 2 張", a, q)
            self.assertIn("HK$3,000.00", a, q)
            self.assertEqual(needed_tables(q), ["Procurement入貨"], q)


class YtdAndBestMonthTest(unittest.TestCase):
    def test_this_year_business_ytd(self):
        a = ans("今年生意幾多")
        self.assertIn("今年至今生意（YTD）", a)
        self.assertIn("2027-01-01 至 2027-01-01", a)
        self.assertIn("開單（發票總額）HK$0.00", a)
        self.assertNotIn("HK$111,101", a)  # 唔用上年代替

    def test_this_year_best_month_no_data(self):
        a = ans("今年邊個月生意最好")
        self.assertIn("YTD", a)
        self.assertIn("唔會用上年數字代替", a)

    def test_best_month_receipts(self):
        a = ans("邊個月入最多")
        self.assertIn("收入（已收款）", a)
        self.assertIn("最高係 2026-12：HK$51,801.00（8 筆）", a)
        self.assertIn("口徑：按付款日期", a)
        self.assertIn("2026-11", a)  # 完整月份清單


class LatestPayerTest(unittest.TestCase):
    def test_distinct_from_slowest(self):
        a = ans("邊個客最遲找數")
        self.assertIn("最遲找數係 藍天科技有限公司", a)
        self.assertIn("遲咗 5 日", a)
        self.assertIn("唔係平均收款日數", a)
        # 完整排名: 最早俾嗰筆都列
        self.assertIn("INV-1014", a)


class ColloquialCompleteListTest(unittest.TestCase):
    def test_slowest_and_dormant_complete(self):
        a = ans("邊個客俾錢最慢")
        for name in ("藍天", "晨光", "海港", "青山", "金禾", "星橋"):
            self.assertIn(name, a)
        a = ans("邊個客冇再買過")
        self.assertIn("星橋貿易有限公司", a)  # 排名尾都列


class TestEInvoiceTest(unittest.TestCase):
    def test_needed_and_notfound(self):
        self.assertTrue(needed_tables("TEST-E 總額幾多"))
        for q in ("TEST-E 總額幾多", "TEST-E未付幾多"):
            a = ans(q)
            self.assertIn("搵唔到訂單 TEST-E", a, q)
            self.assertNotIn("HK$46,300", a, q)


class PaymentSyncTest(unittest.TestCase):
    def test_partial_consistency(self):
        row = {"Invoice No.": "INV-1", "Amt": "10000",
               "Paid Amount": "4000", "Paid date": "2026-12-01",
               "Status": "已付", "狀態": "已付", "付款金額": "4000"}
        out = payment_tools.sync_payment_fields(row)
        self.assertEqual(out["Status"], "部分付款")
        self.assertEqual(out["狀態"], "部分付款")
        self.assertEqual(out["Paid Amount"], "4,000.00")
        self.assertEqual(row["Status"], "已付")  # 原 row 唔改

    def test_receipts_cumulative_latest_date(self):
        row = {"Invoice No.": "INV-1", "Amt": "10000", "Status": "未付"}
        rmap = payment_tools.receipts_by_invoice([
            {"Invoice No.": "INV-1", "收款日期": "2026-12-01",
             "收款金額": "4000"},
            {"Invoice No.": "INV-1", "收款日期": "2026-12-20",
             "收款金額": "6000"}])
        out = payment_tools.sync_payment_fields(row, rmap)
        self.assertEqual(out["Status"], "已付")
        self.assertEqual(out["Paid Amount"], "10,000.00")
        self.assertEqual(out["Paid date"], "2026-12-20")


class ApprovalSafeCtxTest(unittest.TestCase):
    def test_approval_type_errors_safe(self):
        chain, err = approval_tools.approval_chain(
            {"staff@x": None, "boss@x": {"admin": True}}, "bad",
            "staff@x", amount="abc")
        self.assertEqual(err, "")
        self.assertEqual(chain[0]["email"], "boss@x")
        self.assertFalse(approval_tools.can_approve({}, {}, None, None)[0])
        store, req, err = approval_tools.create_request(
            "bad", {"staff@x": {}, "boss@x": {"admin": True}}, {},
            "staff@x", "採購", amount="1,000")
        self.assertEqual(err, "")
        self.assertEqual(req["amount"], 1000.0)

    def test_workflow_ctx_shapes(self):
        for ctx in (None, "bad",
                    {"email": "boss@x", "admin": lambda: True,
                     "dept_perm": lambda: "可編輯"},
                    {"dept_perm": {"Procurement": "可編輯"}},
                    {"dept_perm": "只讀", "ensure": "x", "drive": 123}):
            c = workflow_ui._norm_ctx(ctx)
            self.assertIsInstance(c["admin"], bool)
            self.assertTrue(callable(c["email"]))
            self.assertTrue(callable(c["dept_perm"]))
            self.assertIsNone(c["drive"]("get_worksheet", "x"))
        c = workflow_ui._norm_ctx(
            {"email": "boss@x", "admin": lambda: True,
             "dept_perm": lambda: "可編輯"})
        self.assertEqual(c["dept_perm"]("Procurement"), "可編輯")
        self.assertTrue(c["admin"])

    def test_workflow_tools_sparse(self):
        self.assertEqual(workflow_tools.inbound_status(None), "待老闆批核")
        self.assertEqual(workflow_tools.payable_rows(None, [None, "x"]), [])
        self.assertEqual(
            workflow_tools.build_alerts(None, None, None, "Procurement",
                                        admin=True), [])


if __name__ == "__main__":
    unittest.main()
