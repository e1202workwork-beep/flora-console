"""功能 bug 全面修復回歸測試。
跑法: python3 -m unittest tests.test_function_bugs_fix -v
唔需要 streamlit server, 唔掂 Drive 真數據。
覆蓋: 明細空行覆寫金額 / 採購 KeyError inbound / Admin EOFError /
批核人空 / 報表口徑 / 到期日 / 列表金額 0 / 刪除訂單權限確認 audit 連明細。
"""
import datetime
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from order_lines import (apply_lines_to_order, can_delete_order,
                         collect_order_lines, delete_order_audit,
                         delete_order_rows, is_blank_line, line_rows_for_table,
                         lines_total, meaningful_lines, order_lines)
from workflow_tools import CONTRACT_COLS, INBOUND_COLS, payable_rows
from workflow_ui import _ensure_sheet_cols, load_sheet

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app_full.py")
WF_UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "workflow_ui.py")


def _ensure(df):
    """模擬 app_full.ensure_workbench 管理欄行為。"""
    out = df.loc[:, ~df.columns.duplicated()].copy()
    for c in ("No.", "Transaction ID", "Attachment"):
        if c not in out.columns:
            out[c] = ""
    cols = ["No.", "Transaction ID"] + \
        [c for c in out.columns if c not in ("No.", "Transaction ID", "Attachment")] + \
        ["Attachment"]
    out = out[cols]
    out["No."] = range(1, len(out) + 1)
    return out


class OrderLinesBlankTest(unittest.TestCase):
    def setUp(self):
        self.order = {"Transaction ID": "tx1", "Invoice No.": "INV-1",
                      "Customer": "甲公司", "Amt": "5,000.00",
                      "Description": "", "Qty": "", "Unit Price": ""}
        self.blank_rows = [
            {"訂單Transaction ID": "tx1", "Invoice No.": "INV-1", "行號": "1",
             "Item": "", "Description": "", "Qty": "", "Unit Price": "", "Amt": ""},
            {"訂單Transaction ID": "tx1", "Invoice No.": "INV-1", "行號": "2",
             "Item": "", "Description": "其他", "Qty": "1",
             "Unit Price": "0", "Amt": "0.00"},
        ]

    def test_two_blank_other_lines_do_not_overwrite_amount(self):
        lines, merged = collect_order_lines(self.order, self.blank_rows,
                                            [self.order])
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines_total(lines), 5000.0)
        out, kept, total = apply_lines_to_order(self.order, lines)
        self.assertEqual(out["Amt"], "5,000.00")
        self.assertEqual(total, 5000.0)

    def test_apply_blank_lines_directly_preserves_amt(self):
        out, kept, total = apply_lines_to_order(
            self.order, [{"Description": "其他", "Qty": 1, "Unit Price": 0},
                         {"Description": "", "Qty": 1, "Unit Price": 0}])
        self.assertEqual(total, 5000.0)
        self.assertEqual(out["Amt"], "5,000.00")

    def test_mixed_real_and_blank_lines(self):
        out, kept, total = apply_lines_to_order(
            self.order, [{"Description": "貨品", "Qty": 2, "Unit Price": 100},
                         {"Description": "", "Qty": 1, "Unit Price": 0},
                         {"Description": "其他", "Qty": 1, "Unit Price": 0}])
        self.assertEqual(total, 200.0)
        self.assertEqual(len(kept), 1)

    def test_free_item_with_real_description_respected_zero(self):
        out, kept, total = apply_lines_to_order(
            self.order, [{"Description": "免費贈品", "Qty": 1, "Unit Price": 0}])
        self.assertEqual(total, 0.0)
        self.assertEqual(kept[0]["Description"], "免費贈品")

    def test_order_lines_blank_rows_fall_back_to_legacy(self):
        lines = order_lines(self.order, {"tx1": self.blank_rows})
        self.assertEqual(lines_total(lines), 5000.0)

    def test_blank_lines_not_persisted(self):
        rows = line_rows_for_table(
            self.order, [{"Description": "貨品", "Qty": 1, "Unit Price": 10},
                         {"Description": "其他", "Qty": 1, "Unit Price": 0}])
        self.assertEqual(len(rows), 1)
        self.assertTrue(is_blank_line({"Description": "其他", "Amt": "0.00"}))
        self.assertFalse(is_blank_line({"Description": "其他", "Amt": "50"}))
        self.assertEqual(meaningful_lines(self.blank_rows), [])


class InboundKeyErrorTest(unittest.TestCase):
    def test_ensure_sheet_cols_subset_empty_duplicate_none(self):
        ctx = {"ensure": _ensure}
        for df in (pd.DataFrame([{"申請編號": "PR-1", "項目": "紙"}]),
                   pd.DataFrame(),
                   pd.DataFrame([["a", "b"]], columns=["項目", "項目"]),
                   None, "唔係 dataframe"):
            out = _ensure_sheet_cols(ctx, "Procurement入貨", df)
            self.assertEqual([c for c in INBOUND_COLS if c not in out.columns],
                             [])

    def test_load_sheet_session_subset_no_keyerror(self):
        class FakeSt:
            session_state = {
                "dept_Procurement入貨": pd.DataFrame([{"申請編號": "PR-9"}]),
                "drive_loaded_Procurement入貨": True}
        ctx = {"st": FakeSt, "pd": pd, "ensure": _ensure,
               "drive": lambda *a: None}
        loaded = load_sheet(ctx, "Procurement入貨")
        self.assertEqual([c for c in INBOUND_COLS if c not in loaded.columns],
                         [])
        # render_inbound 開頭 refresh 迴圈唔爆
        from workflow_tools import refresh_inbound
        from workflow_ui import _set_cell
        for i, r in enumerate(loaded.to_dict("records")):
            row = refresh_inbound(dict(r))
            for c in ("申請金額", "應付金額", "差額待下批", "流程狀態"):
                _set_cell(loaded, i, c, row.get(c, ""))


class AdminEofTest(unittest.TestCase):
    def test_parse_settings_payload_never_raises(self):
        from access_settings import _parse_settings_payload
        for payload in (None, "", b"", "not json", '{"ok":true,"settings":"',
                        {"ok": True, "settings": ""}, {"ok": False}, [],
                        123, {"ok": True}, {"ok": True, "settings": []}):
            self.assertIsNone(_parse_settings_payload(payload), repr(payload))
        self.assertEqual(
            _parse_settings_payload(
                {"ok": True, "settings": '{"a@b.c":{"admin":true}}'}),
            {"a@b.c": {"admin": True}})

    def test_save_settings_non_dict_response(self):
        import access_settings
        fake_resp = mock.Mock()
        fake_resp.json.return_value = ["截斷回應"]
        with mock.patch.object(access_settings, "_secret",
                               return_value="x"), \
                mock.patch("requests.post", return_value=fake_resp):
            ok, msg = access_settings.save_settings({"a@b.c": {}}, reserved={})
        self.assertFalse(ok)
        self.assertIn("未確認存入", msg)

    def test_save_settings_eof_response(self):
        import access_settings
        fake_resp = mock.Mock()
        fake_resp.json.side_effect = EOFError("unexpected end of file")
        with mock.patch.object(access_settings, "_secret",
                               return_value="x"), \
                mock.patch("requests.post", return_value=fake_resp):
            ok, msg = access_settings.save_settings({"a@b.c": {}}, reserved={})
        self.assertFalse(ok)


class ApproverStampTest(unittest.TestCase):
    def test_approver_columns_exist(self):
        for c in ("部門Head批核人/日期", "老闆付款批核人/日期"):
            self.assertIn(c, INBOUND_COLS)
        for c in ("Admin Review人/日期", "老闆Approval人/日期"):
            self.assertIn(c, CONTRACT_COLS)

    def test_workflow_ui_writes_approver_and_date(self):
        with open(WF_UI, encoding="utf-8") as f:
            src = f.read()
        for col in ("部門Head批核人/日期", "老闆付款批核人/日期",
                    "Admin Review人/日期", "老闆Approval人/日期"):
            self.assertIn(f'"{col}": f"{{ctx[\'email\']()}} {{today()}}"', src, col)

    def test_payable_rows_carry_approvers(self):
        inbound = [{"Transaction ID": "t1", "申請編號": "PR-1", "項目": "紙",
                    "供應商": "S", "老闆付款批核": "已批核",
                    "部門Head批核人/日期": "head@x 2027-01-01",
                    "老闆付款批核人/日期": "boss@x 2027-01-01",
                    "應付金額": "100"}]
        contracts = [{"Transaction ID": "t2", "合約編號": "C-1",
                      "事項/合約名稱": "清潔", "老闆Approval": "已批核",
                      "Admin Review人/日期": "admin@x 2027-01-01",
                      "老闆Approval人/日期": "boss@x 2027-01-01",
                      "應付金額": "200"}]
        pays = payable_rows(inbound, contracts)
        self.assertEqual(pays[0]["部門Head批核人/日期"], "head@x 2027-01-01")
        self.assertEqual(pays[0]["老闆付款批核人/日期"], "boss@x 2027-01-01")
        self.assertEqual(pays[1]["老闆Approval人/日期"], "boss@x 2027-01-01")


class DashboardBasisTest(unittest.TestCase):
    def test_list_amount_not_zero_and_due_date_real(self):
        from dashboard_tools import normalize_orders
        sales = pd.DataFrame([{
            "Customer": "A", "Invoice No.": "INV-1",
            "Invoice Date": "2027-01-01", "Amt": "", "Qty": "2",
            "Unit Price": "2500", "Payment due": "2027-03-15",
            "Currency": "HKD"}])
        casket = pd.DataFrame([{
            "客戶": "B", "INV NO.": "INV-2", "Date of INV": "2027-01-02",
            "總額（自動）": "8000", "訂購日期": "2027-01-02"}])
        orders = normalize_orders(sales, casket)
        self.assertEqual(orders[0]["金額"], 5000.0)
        self.assertEqual(orders[0]["到期日"], datetime.date(2027, 3, 15))
        self.assertEqual(orders[1]["金額"], 8000.0)
        self.assertEqual(orders[1]["剩餘"], 8000.0)

    def test_due_terms_30_days(self):
        from dashboard_tools import normalize_orders
        sales = pd.DataFrame([{
            "Customer": "A", "Invoice No.": "INV-1",
            "Invoice Date": "2027-01-01", "Amt": "100",
            "Payment due": "30日", "Currency": "HKD"}])
        orders = normalize_orders(sales, None)
        self.assertEqual(orders[0]["到期日"], datetime.date(2027, 1, 31))

    def test_basis_labelled_and_collection_rate_cumulative(self):
        from dashboard_tools import build_dashboard
        dash = build_dashboard({}, today=datetime.date(2027, 1, 1))
        self.assertIn("口徑", dash["basis"])
        self.assertIn("累計", dash["basis"])
        self.assertIn("收款率（累計）", [k[0] for k in dash["kpis"]])


class DeleteOrderTest(unittest.TestCase):
    def test_permission(self):
        self.assertFalse(can_delete_order("只讀"))
        self.assertFalse(can_delete_order("無"))
        self.assertTrue(can_delete_order("可編輯"))
        self.assertTrue(can_delete_order("無", is_admin=True))

    def test_delete_header_and_lines_only_target(self):
        orders = [{"Transaction ID": "tx1", "Invoice No.": "INV-1",
                   "Customer": "甲", "Amt": "5,000.00", "Currency": "HKD"},
                  {"Transaction ID": "tx2", "Invoice No.": "INV-2"}]
        lines = [{"訂單Transaction ID": "tx1", "Description": "貨", "Amt": "5000"},
                 {"訂單Transaction ID": "tx2", "Description": "貨2", "Amt": "10"}]
        kept, kept_lines, deleted, deleted_lines = delete_order_rows(
            orders, lines, "tx1")
        self.assertEqual([o["Transaction ID"] for o in kept], ["tx2"])
        self.assertEqual(len(kept_lines), 1)
        self.assertEqual(deleted["Invoice No."], "INV-1")
        self.assertEqual(len(deleted_lines), 1)
        audit = delete_order_audit("Sales", deleted, deleted_lines)
        for token in ("INV-1", "甲", "5,000.00", "明細 1 行", "tx1"):
            self.assertIn(token, audit)

    def test_delete_missing_tx_noop(self):
        orders = [{"Transaction ID": "tx1"}]
        kept, kept_lines, deleted, deleted_lines = delete_order_rows(
            orders, [], "唔存在")
        self.assertEqual(kept, orders)
        self.assertIsNone(deleted)

    def test_app_has_confirmation_and_audit(self):
        with open(APP, encoding="utf-8") as f:
            src = f.read()
        for token in ("pending_delete_", "我確認刪除，明白唔可以復原",
                      "can_delete_order", "delete_order_audit",
                      "刪除呢張訂單（連明細）"):
            self.assertIn(token, src, token)


class AppFormGuardTest(unittest.TestCase):
    """app_full 表單/列表守衛（靜態檢查，唔跑 streamlit）。"""

    @classmethod
    def setUpClass(cls):
        with open(APP, encoding="utf-8") as f:
            cls.src = f.read()

    def test_payment_due_terms_preserved(self):
        self.assertIn('"_terms"', self.src)
        self.assertIn("條款文字（如「30日」）", self.src)

    def test_sales_canonical_cols_include_payment_due(self):
        self.assertIn('_dept_pages["Sales"][1] + ["項目名稱"]', self.src)

    def test_line_records_filter_blank(self):
        self.assertIn("if not _is_blank2(r)", self.src)

    def test_form_widget_key_bound_to_tx(self):
        self.assertIn("_vk_base = f\"vedit_{_d}_{_vmode}_{_row_idx}_{_row_tx}\"",
                      self.src)


if __name__ == "__main__":
    unittest.main()
