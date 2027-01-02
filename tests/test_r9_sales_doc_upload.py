"""r9 銷售訂單三修回歸測試（唔 bump version、唔掂真數據）。

跑法: python3 -m unittest tests.test_r9_sales_doc_upload -v
覆蓋:
1. file_uploader key 唔入切頁 snapshot / 唔還原 assign
   （空值 None/[] 都會爆 StreamlitValueAssignmentNotAllowedError）。
2. 列表 vs 詳情部分付款一致: 同一 invoice 多行以成張單總額計，
   第二行唔誤出已付；Amt 空白跟明細合計補總額，剩餘唔出 0。
3. 文件生成合併其他行唔重複計: collect 一次先展開，總額啱。
"""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from order_lines import collect_order_lines, expand_order_rows
from pivot_tools import combined_orders, enrich_payment
from sales_docs import service_invoice_html

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = open(os.path.join(ROOT, "app_full.py"), encoding="utf-8").read()

SIBLINGS = pd.DataFrame([
    {"Invoice No.": "INV-1", "Customer": "甲", "Amt": "6,000",
     "Qty": "1", "Unit Price": "6,000", "Description": "A", "Item": "A",
     "Transaction ID": "tx1", "Paid Amount": "", "Paid date": "",
     "Status": "", "Currency": "HKD"},
    {"Invoice No.": "INV-1", "Customer": "甲", "Amt": "4,000",
     "Qty": "1", "Unit Price": "4,000", "Description": "B", "Item": "B",
     "Transaction ID": "tx2", "Paid Amount": "", "Paid date": "",
     "Status": "", "Currency": "HKD"}])
PARTIAL = [{"Invoice No.": "INV-1", "收款日期": "2026-12-01",
            "收款金額": "4,000"}]
LINES = [
    {"訂單Transaction ID": "tx9", "Invoice No.": "INV-2", "行號": "1",
     "Item": "A", "Description": "A", "Qty": "1",
     "Unit Price": "6,000", "Amt": "6,000"},
    {"訂單Transaction ID": "tx9", "Invoice No.": "INV-2", "行號": "2",
     "Item": "B", "Description": "B", "Qty": "1",
     "Unit Price": "4,000", "Amt": "4,000"}]


def _upload_key_fn():
    tree = ast.parse(APP)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) \
                and node.name == "_is_file_uploader_key":
            ns = {}
            exec(compile(ast.Module(body=[node], type_ignores=[]),
                         "app_full.py", "exec"), ns)
            return ns["_is_file_uploader_key"]
    raise AssertionError("_is_file_uploader_key not found")


class UploadKeySnapshotTest(unittest.TestCase):
    def test_sales_upload_keys_recognised(self):
        fn = _upload_key_fn()
        for key in ("upload_Sales", "sales_att_up_Sales_tx1", "tpl_Sales",
                    "ptpl_Sales", "bank_top_Finance", "attup_Sales_tx1",
                    "attup_inv_tx1", "wf_up_Procurement入貨",
                    "wf_att_up_Procurement入貨_tx1", "ua_import_file",
                    "org_pdf_up"):
            self.assertTrue(fn(key), key)

    def test_plain_state_keys_kept(self):
        fn = _upload_key_fn()
        for key in ("upload_seen_Sales", "ptpl_bytes_Sales",
                    "att_seen_Sales_tx1", "att_uploaded_Sales_tx1",
                    "vedit_Sales_修改_0_tx1_Customer", "clicked_row_Sales",
                    "invoice_template_Sales"):
            self.assertFalse(fn(key), key)

    def test_snapshot_save_and_restore_skip_uploaders(self):
        # 儲存端唔 snapshot、還原端跳過兼清走舊空值自癒
        self.assertIn("if _is_file_uploader_key(_k):\n            continue",
                      APP)
        self.assertIn("if _is_file_uploader_key(_k):\n"
                      "        if st.session_state.get(_k) is None", APP)


class ListDetailPartialTest(unittest.TestCase):
    def test_sibling_rows_both_partial_not_paid(self):
        out = enrich_payment(SIBLINGS, PARTIAL)
        self.assertEqual(list(out["付款狀態"]), ["部分付款", "部分付款"])
        self.assertEqual(list(out["Status"]), ["部分付款", "部分付款"])
        self.assertEqual(list(out["訂單總額"]), [10000.0, 10000.0])
        # 累計/剩餘只寫第一行，樞紐加總唔重複計
        self.assertEqual(list(out["累計已收"]), [4000.0, 0.0])
        self.assertEqual(list(out["剩餘金額"]), [6000.0, 0.0])
        self.assertEqual(list(out["Paid Amount"]), ["4,000.00", ""])
        self.assertEqual(list(out["Paid date"]),
                         ["2026-12-01", "2026-12-01"])

    def test_blank_amt_backfilled_from_lines_total(self):
        df = pd.DataFrame([{
            "Invoice No.": "INV-2", "Customer": "乙", "Amt": "",
            "Qty": "", "Unit Price": "", "Description": "A",
            "Transaction ID": "tx9", "Paid Amount": "", "Paid date": "",
            "Status": ""}])
        rec = [{"Invoice No.": "INV-2", "收款日期": "2026-12-01",
                "收款金額": "4,000"}]
        out = enrich_payment(df, rec, LINES)
        self.assertEqual(out.iloc[0]["Amt"], "10,000.00")
        self.assertEqual(out.iloc[0]["訂單總額"], 10000.0)
        self.assertEqual(out.iloc[0]["付款狀態"], "部分付款")
        self.assertEqual(out.iloc[0]["剩餘金額"], 6000.0)

    def test_blank_amt_full_payment_is_paid_not_partial(self):
        df = pd.DataFrame([{
            "Invoice No.": "INV-2", "Customer": "乙", "Amt": "",
            "Qty": "", "Unit Price": "", "Description": "A",
            "Transaction ID": "tx9", "Paid Amount": "", "Paid date": "",
            "Status": ""}])
        rec = [{"Invoice No.": "INV-2", "收款日期": "2026-12-01",
                "收款金額": "10,000"}]
        out = enrich_payment(df, rec, LINES)
        self.assertEqual(out.iloc[0]["付款狀態"], "已付")
        self.assertEqual(out.iloc[0]["剩餘金額"], 0.0)

    def test_combined_orders_same_group_basis(self):
        out = combined_orders(SIBLINGS, None, PARTIAL)
        self.assertEqual(list(out["付款狀態"]), ["部分付款", "部分付款"])
        self.assertEqual(out["剩餘金額"].sum(), 6000.0)
        self.assertEqual(out["累計已收"].sum(), 4000.0)
        self.assertEqual(out["金額"].sum(), 10000.0)

    def test_app_wiring_list_detail_same_basis(self):
        # 列表（查詢訂單/工作台）傳明細 enrich；工作台抄返
        # 狀態+已付金額/日期/Amt；詳情用訂單總額計。
        self.assertIn("lines_df().to_dict(\"records\")\n"
                      "                           if _sd == \"Sales\" else None",
                      APP)
        self.assertIn("lines_df().to_dict(\"records\") if _d == \"Sales\" "
                      "else None", APP)
        self.assertIn('"Paid Amount",\n                            '
                      '"付款金額", "已收金額", "Paid date", "付款日期",',
                      APP)
        self.assertIn('_detail_row.get("訂單總額")', APP)


class DocumentMergeTotalTest(unittest.TestCase):
    def test_collect_once_no_double_count_other_lines(self):
        # 表頭 Amt 已係總額、明細掛第一行、第二行係未合併舊行:
        # 逐行 expand 會將 B 計兩次出 14,000，collect 一次出 10,000。
        orders = [
            {"Invoice No.": "INV-1", "Customer": "甲", "Amt": "10,000",
             "Qty": "1", "Unit Price": "6,000", "Description": "A",
             "Item": "A", "Transaction ID": "tx1", "Currency": "HKD"},
            {"Invoice No.": "INV-1", "Customer": "甲", "Amt": "4,000",
             "Qty": "1", "Unit Price": "4,000", "Description": "B",
             "Item": "B", "Transaction ID": "tx2", "Currency": "HKD"}]
        line_rows = [{**l, "訂單Transaction ID": "tx1",
                      "Invoice No.": "INV-1"} for l in LINES]
        doc_lines, _ = collect_order_lines(orders[0], line_rows, orders)
        rows = expand_order_rows(orders[0], doc_lines)
        self.assertEqual([r["Description"] for r in rows], ["A", "B"])
        _html, total = service_invoice_html(rows)
        self.assertEqual(total, 10000.0)

    def test_legacy_siblings_without_lines_total(self):
        orders = SIBLINGS.to_dict("records")
        doc_lines, merged = collect_order_lines(orders[0], [], orders)
        rows = expand_order_rows(orders[0], doc_lines)
        _html, total = service_invoice_html(rows)
        self.assertTrue(merged)
        self.assertEqual(total, 10000.0)

    def test_app_doc_generation_collects_once(self):
        self.assertIn('_collect3(\n                        _sel.to_dict(), '
                      'lines_df().to_dict("records"), _rows)', APP)
        self.assertNotIn(
            "_rows = [r for _o in _rows for r in _expand3", APP)


if __name__ == "__main__":
    unittest.main()
