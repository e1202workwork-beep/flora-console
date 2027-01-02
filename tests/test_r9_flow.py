"""r9 flow 修復回歸測試（唔 bump version、唔掂真數據）。

跑法: python3 -m unittest tests.test_r9_flow -v
覆蓋:
1. 採購批核 TypeError: table_display.show_table 冇 label_fn 唔可以
   傳 format_func=None 俾 st.multiselect。
2. 部分付款狀態/已付金額/日期同步（enrich + sync + 表單儲存接線）。
3. 明細 description 空白但有數量/單價，金額唔可以出 0
   （order_lines / sales_docs / finance invoice_info / app fallback）。
4. 開單/改單/刪單/收款後查詢快取失效（版本鍵 + agg cache clear 接線）。
5. 待確認收款一致性/孤兒清理函數（已確認永遠保留）。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import aggregate_tools
import payment_tools
from finance_tools import invoice_info
from order_lines import (apply_lines_to_order, is_blank_line,
                         meaningful_lines)
from pivot_tools import enrich_payment
from sales_docs import service_line_amount
from table_display import show_table

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = open(os.path.join(ROOT, "app_full.py"), encoding="utf-8").read()


class _FakeColumnConfig:
    @staticmethod
    def TextColumn(label):
        return ("text", label)

    @staticmethod
    def Column(label):
        return ("col", label)


class _FakeSt:
    """模擬 Streamlit multiselect: 對每個選項行 format_func。
    format_func=None 嗰陣同真 Streamlit 一樣 TypeError。"""
    column_config = _FakeColumnConfig

    def __init__(self):
        self.multiselect_calls = []

    def multiselect(self, label, options, default=None, key=None,
                    format_func=str):
        self.multiselect_calls.append((label, list(options), format_func))
        _labels = [format_func(o) for o in options]  # None -> TypeError
        return list(default or options)

    def dataframe(self, df, **kwargs):
        return df


class ProcurementTableTest(unittest.TestCase):
    def test_show_table_without_label_fn_no_typeerror(self):
        # workflow_ui 採購入貨/出貨/HR/Admin 頁都係咁叫，冇 label_fn
        st = _FakeSt()
        df = pd.DataFrame([{"申請編號": "P1", "老闆批核": "待批核",
                            "申請金額": "1,000.00"}])
        shown, event = show_table(st, df, "wf_inbound",
                                  required=["申請編號", "老闆批核"])
        self.assertIn("申請編號", shown)
        self.assertIsNone(event)
        self.assertTrue(callable(st.multiselect_calls[0][2]))

    def test_demo_supplier_table_columns_match_canonical(self):
        # 示範供應商/入貨表欄位要同 workflow_tools.INBOUND_COLS 完全一致
        # (連次序), 唔准缺批核理由/批核人欄令 demo 同正式表唔同 schema。
        import csv
        import io

        import demo_data
        from workflow_tools import INBOUND_COLS
        rows = list(csv.reader(io.StringIO(
            demo_data.DEMO_WORKSHEETS["Procurement入貨"])))
        self.assertEqual(rows[0],
                         ["No.", "Transaction ID"] + INBOUND_COLS
                         + ["Attachment"])
        for row in rows[1:]:
            self.assertEqual(len(row), len(rows[0]))

    def test_show_table_with_label_fn_still_uses_it(self):
        st = _FakeSt()
        df = pd.DataFrame([{"Amt": "5"}])
        show_table(st, df, "q", label_fn=lambda c: {"Amt": "金額"}.get(c, c))
        self.assertEqual(st.multiselect_calls[0][2]("Amt"), "金額")


class PartialPaymentSyncTest(unittest.TestCase):
    def test_enrich_syncs_amount_date_status(self):
        df = pd.DataFrame([{
            "Invoice No.": "INV-1", "Customer": "甲", "Amt": "10,000.00",
            "Paid Amount": "0", "Paid date": "", "Status": "未付"}])
        receipts = [{"Invoice No.": "INV-1", "收款日期": "2026-12-01",
                     "收款金額": "4,000.00"}]
        out = enrich_payment(df, receipts)
        self.assertEqual(out.iloc[0]["付款狀態"], "部分付款")
        self.assertEqual(out.iloc[0]["Status"], "部分付款")
        self.assertEqual(out.iloc[0]["Paid Amount"], "4,000.00")
        self.assertEqual(out.iloc[0]["Paid date"], "2026-12-01")
        self.assertEqual(out.iloc[0]["剩餘金額"], 6000.0)

    def test_enrich_multi_row_same_invoice_amount_once(self):
        df = pd.DataFrame([
            {"Invoice No.": "INV-1", "Amt": "6,000", "Paid Amount": "",
             "Paid date": "", "Status": ""},
            {"Invoice No.": "INV-1", "Amt": "4,000", "Paid Amount": "",
             "Paid date": "", "Status": ""}])
        receipts = [{"Invoice No.": "INV-1", "收款日期": "2026-12-20",
                     "收款金額": "10,000"}]
        out = enrich_payment(df, receipts)
        self.assertEqual(list(out["Paid Amount"]), ["10,000.00", ""])
        self.assertEqual(list(out["Paid date"]),
                         ["2026-12-20", "2026-12-20"])

    def test_manual_partial_entry_derives_status_and_date(self):
        # 表單入部分金額+日期（未有明細）: 狀態推導部分付款，日期保留
        row = {"Invoice No.": "INV-2", "Amt": "1,000",
               "Paid Amount": "400", "Paid date": "2027-01-01",
               "Status": "未付"}
        out = payment_tools.sync_payment_fields(row, {})
        self.assertEqual(out["Status"], "部分付款")
        self.assertEqual(out["Paid Amount"], "400.00")
        self.assertEqual(out["Paid date"], "2027-01-01")

    def test_casket_aliases_sync(self):
        row = {"INV NO.": "C1", "總額(自動)": "1,000", "付款金額": "400",
               "付款日期": "2027-01-01", "Paid": ""}
        out = payment_tools.sync_payment_fields(row, {})
        self.assertEqual(out["付款金額"], "400.00")
        self.assertEqual(out["付款日期"], "2027-01-01")
        self.assertEqual(out["Status"], "部分付款")

    def test_app_form_save_syncs_payment(self):
        self.assertIn('"sync_payment_fields"', APP)
        self.assertIn('"付款金額", "付款日期"', APP)  # 棺材補欄入到部分付款
        # sync_order_payment 別名欄一齊同步
        self.assertIn('("Paid Amount", "付款金額", "已收金額")', APP)
        self.assertIn('("狀態", stt["status"])', APP)


class EmptyDescriptionLineAmountTest(unittest.TestCase):
    def test_empty_description_with_qty_price_not_blank(self):
        line = {"Item": "", "Description": "", "Qty": 2,
                "Unit Price": 500, "Amt": 0}
        self.assertFalse(is_blank_line(line))
        kept = meaningful_lines([line])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["Amt"], "1,000.00")

    def test_apply_lines_empty_description_total_not_zero(self):
        out, lines, total = apply_lines_to_order(
            {"Amt": ""},
            [{"Description": "", "Qty": 2, "Unit Price": 500, "Amt": 0}])
        self.assertEqual(total, 1000.0)
        self.assertEqual(out["Amt"], "1,000.00")

    def test_service_line_amount_zero_amt_falls_back_qty_price(self):
        self.assertEqual(service_line_amount(
            {"Description": "", "Qty": "2", "Unit Price": "500",
             "Amt": "0.00"}), 1000.0)
        self.assertEqual(service_line_amount(
            {"Qty": "1", "Unit Price": "500", "Amt": "450.00"}), 450.0)

    def test_invoice_info_amount_qty_price_when_amt_zero(self):
        dfs = {"Sales": pd.DataFrame([{
            "Invoice No.": "INV-9", "Customer": "甲", "Amt": "0.00",
            "Qty": "2", "Unit Price": "500", "Description": "",
            "Currency": "HKD", "Paid Amount": "400",
            "Paid date": "2027-01-01"}])}
        info = invoice_info(dfs, "INV-9")
        self.assertEqual(info["amount"], 1000.0)
        self.assertEqual(info["paid"], 400.0)
        self.assertEqual(info["remaining"], 600.0)
        self.assertEqual(info["status"], "部分付款")

    def test_app_fallback_blank_line_checks_price(self):
        # 混版 fallback 唔可以只睇 description
        self.assertIn("def _fb_is_blank_line", APP)
        self.assertIn('("order_lines", "is_blank_line"): _fb_is_blank_line',
                      APP)


class CacheInvalidationTest(unittest.TestCase):
    def setUp(self):
        aggregate_tools.agg_cache_clear()

    def tearDown(self):
        aggregate_tools.agg_cache_clear()

    def _tables(self, amt):
        return {"Sales": [{"Invoice No.": "INV-1", "Customer": "甲公司",
                           "Amt": str(amt), "Invoice Date": "2026-12-01",
                           "Currency": "HKD", "Status": "未付"}],
                "Sales棺材": [], "收款紀錄": []}

    def test_version_bump_and_clear_return_new_total(self):
        q = "未付總數幾多"
        a1 = aggregate_tools.answer_query_cached(
            q, self._tables(1000), (("Sales", 1),))
        # 開新單/改單/刪單/收款 save bump 版本 -> 新鍵重計
        a2 = aggregate_tools.answer_query_cached(
            q, self._tables(3000), (("Sales", 2),))
        self.assertNotEqual(a1, a2)
        self.assertIn("3,000", a2 or "")
        # agg_cache_clear 之後同鍵都重計（bump 時 app 會清）
        aggregate_tools.agg_cache_clear()
        a3 = aggregate_tools.answer_query_cached(
            q, self._tables(500), (("Sales", 2),))
        self.assertIn("500", a3 or "")

    def test_app_bump_clears_agg_cache_for_order_payment(self):
        self.assertIn('"agg_cache_clear"', APP)
        for name in ("Sales", "Sales棺材", "收款紀錄", "訂單明細",
                     "待確認收款"):
            self.assertIn(f'"{name}"', APP)

    def test_app_copy_row_persists_and_bumps(self):
        # 複製成行（開新單）唔可以淨改 session: 要 duplicate_row +
        # save_worksheet（bump 版本清快取）
        self.assertNotIn(
            "st.session_state[_key]=ensure_workbench(pd.concat("
            "[st.session_state[_key],_newrow]", APP)
        self.assertIn("_copied_cp, _new_idx_cp = duplicate_row(", APP)

    def test_app_query_worksheet_hits_version_checked(self):
        self.assertIn("load_dept_df(_name)", APP)


class PendingOrphanCleanupTest(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"客戶": "甲", "單號": "INV-1", "金額": "100",
             "日期": "2026-12-01", "狀態": "待確認"},
            {"客戶": "乙", "單號": "TEST-B", "金額": "1",
             "日期": "2026-12-02", "狀態": "待確認"},          # 孤兒
            {"客戶": "丙", "單號": "", "金額": "50",
             "日期": "2026-12-03", "狀態": "待確認"},          # 孤兒
            {"客戶": "丁", "單號": "GONE-1", "金額": "70",
             "日期": "2026-12-04", "狀態": "已確認"},          # 已確認保留
            {"客戶": "戊", "單號": "INV-1, GONE-2", "金額": "90",
             "日期": "2026-12-05", "狀態": "待確認"},          # 有一張搵得返
            {"客戶": "", "單號": "", "金額": "", "日期": "",
             "狀態": ""},                                      # 空白佔位保留
        ]

    def test_cleanup_removes_only_unconfirmed_orphans(self):
        kept, removed = payment_tools.cleanup_pending_orphans(
            self.rows, ["INV-1"])
        self.assertEqual([r["單號"] for r in removed], ["TEST-B", ""])
        self.assertEqual(len(kept), 4)
        self.assertIn("GONE-1", [r["單號"] for r in kept])
        # 原 rows 唔改
        self.assertEqual(len(self.rows), 6)

    def test_cleanup_no_orphans_noop(self):
        kept, removed = payment_tools.cleanup_pending_orphans(
            self.rows[:1], ["INV-1"])
        self.assertEqual(removed, [])
        self.assertEqual(len(kept), 1)

    def test_app_pending_consistency_wiring(self):
        self.assertIn('"cleanup_pending_orphans"', APP)
        self.assertIn("一鍵清理全部孤兒", APP)
        # 入錯單號唔俾入待確認（唔製造新孤兒）
        self.assertIn("未入待確認", APP)
        # 配對前驗全部單號，搵唔到唔標已確認
        self.assertIn("未確認入賬", APP)


if __name__ == "__main__":
    unittest.main()
