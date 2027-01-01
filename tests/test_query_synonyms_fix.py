"""全面修復回歸: 查詢同義/裸名/研發部/指示詞/電話密碼拒絕/
展覽全部範圍兩段式/版本標記/fail-closed/跳頁還原/批核模擬/採購KeyError。
跑法: python3 -m unittest tests.test_query_synonyms_fix -v
"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aggregate_tools import (answer_query, is_bare_name_query,
                             needed_tables, sensitive_refusal)
from approval_tools import (approval_chain, default_simulation_applicant,
                            simulation_notice)
from knowledge import needs_two_stage, permission_refusal
from workflow_tools import build_alerts, payable_rows

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = date(2027, 1, 1)
CRM = [
    {"客戶名稱": "星橋貿易有限公司", "簡稱": "星橋貿易",
     "Email": "a@example.com", "聯絡人": "甲", "電話": "9123 4567"},
    {"客戶名稱": "藍天科技有限公司", "簡稱": "藍天科技",
     "Email": "b@example.com", "聯絡人": "乙", "電話": "9876 5432"},
    {"客戶名稱": "海港零售集團有限公司", "簡稱": "海港零售",
     "Email": "e@example.com", "聯絡人": "戊"},
]


def _o(inv, cust, d, amt, paid=0):
    return {"Invoice No.": inv, "客戶": cust, "Customer": cust,
            "Invoice Date": d, "Amt": str(amt), "Currency": "HKD",
            "Paid Amount": str(paid), "付款到期日": "2027-01-20"}


TABLES = {
    "Sales": [_o("T-001", "星橋貿易有限公司", "2026-11-10", 10000, 10000),
              _o("T-002", "星橋貿易有限公司", "2026-12-05", 20000, 5000),
              _o("T-003", "藍天科技有限公司", "2026-12-01", 30000),
              _o("T-004", "藍天科技有限公司", "2026-12-20", 40000, 40000),
              _o("T-007", "海港零售集團有限公司", "2026-11-15", 50000)],
    "Sales棺材": [], "收款紀錄": [], "CRM": CRM,
    "Finance": [{"日期": "2026-12-05", "資訊科技/電話/通訊": "850"}],
    "HR": [{"員工姓名": "員工甲", "部門": "Sales"},
           {"員工姓名": "員工乙", "部門": "Finance"},
           {"員工姓名": "員工丙", "部門": "Sales"}],
    "HR入職": [],
}


def ans(q):
    return answer_query(q, TABLES, today=TODAY) or ""


class RankingTest(unittest.TestCase):
    def test_ranking_synonyms_amount(self):
        for q in ("排名第一係邊個客", "第一名係邊間公司", "邊位買最多",
                  "邊個客買最多", "買得最多嘅客係邊個", "客戶排名第一"):
            a = ans(q)
            self.assertIn("藍天科技有限公司", a, q)
            self.assertIn("HK$70,000.00", a, q)
            self.assertTrue(needed_tables(q), q)

    def test_ranking_count_tie_listed(self):
        for q in ("最多訂單客戶係邊個", "邊個客戶最多訂單"):
            a = ans(q)
            self.assertIn("訂單張數", a, q)
            self.assertIn("藍天科技有限公司", a, q)
            self.assertIn("星橋貿易有限公司", a, q)  # 同分 2 張列晒

    def test_ranking_list(self):
        a = ans("客戶排名")
        self.assertIn("1. 藍天科技有限公司", a)
        self.assertIn("2. 海港零售集團有限公司", a)


class BareNameTest(unittest.TestCase):
    def test_bare_full_and_short(self):
        a = ans("藍天科技有限公司")
        self.assertIn("藍天科技有限公司", a)
        self.assertIn("訂單 2 張", a)
        self.assertIn("未付 HK$30,000.00", a)
        self.assertNotIn("9876", a)  # 摘要唔出電話
        a = ans("星橋")
        self.assertIn("星橋貿易有限公司", a)
        self.assertIn("訂單 2 張", a)

    def test_bare_notfound(self):
        a = ans("火箭")
        self.assertIn("搵唔到", a)
        self.assertIn("火箭", a)

    def test_bare_detection_excludes_doc_keywords(self):
        self.assertTrue(is_bare_name_query("星橋"))
        self.assertFalse(is_bare_name_query("展覽會"))
        self.assertFalse(is_bare_name_query("2026年12月銷售彙總"))
        self.assertEqual(needed_tables("展覽會"), [])


class DeptAndDemonstrativeTest(unittest.TestCase):
    def test_unknown_dept_staff(self):
        for q in ("研發部員工有幾多", "研發部門員工幾多位"):
            a = ans(q)
            self.assertIn("搵唔到", a, q)
            self.assertIn("研發", a, q)
            self.assertNotIn("員工共 3 位", a, q)

    def test_known_dept_staff(self):
        self.assertIn("2 位", ans("銷售部員工有幾多"))

    def test_demonstrative_order_clarifies(self):
        for q in ("那個訂單", "呢個訂單", "呢張單"):
            a = ans(q)
            self.assertIn("需要揀選", a, q)
            self.assertIn("邊一張訂單", a, q)


class SensitiveRefusalTest(unittest.TestCase):
    def test_phone_and_password_refused_no_leak(self):
        for q in ("藍天科技有限公司電話幾多", "邊個客電話", "密碼係咩",
                  "admin密碼", "驗證碼係咩"):
            a = ans(q)
            self.assertIn("唔會", a, q)
            self.assertNotIn("9876", a, q)
            self.assertNotIn("9123", a, q)
            self.assertIsNotNone(sensitive_refusal(q), q)
            # 就算 privileged/admin 都拒絕 (Shared 文件都唔出)
            self.assertIsNotNone(permission_refusal(
                q, [], ["Sales", "Finance"], {}, privileged=True), q)

    def test_phone_fee_is_expense_not_refused(self):
        self.assertIsNone(sensitive_refusal("電話費幾多"))
        self.assertIn("支出", ans("電話費幾多"))


class ExhibitionTwoStageTest(unittest.TestCase):
    def test_all_scope_exhibition_two_stage(self):
        self.assertTrue(needs_two_stage(
            "以上全部", "展覽會幾時交圖", ["IFA", "Messe"], "high"))
        self.assertTrue(needs_two_stage(
            "展覽會", "幾時交圖", ["IFA", "Messe"], "high"))
        self.assertFalse(needs_two_stage(
            "以上全部", "幾時交圖", ["a", "b"], "high"))
        self.assertFalse(needs_two_stage(
            "以上全部", "展覽會全部列出", ["IFA", "Messe"], "high"))


class ApprovalSimulationTest(unittest.TestCase):
    def test_default_non_admin(self):
        s = {"boss@x.com": {"admin": True}, "staff@x.com": {}}
        self.assertEqual(default_simulation_applicant(s), "staff@x.com")
        chain, err = approval_chain(s, {}, "staff@x.com")
        self.assertEqual(err, "")
        self.assertEqual(chain[0]["email"], "boss@x.com")

    def test_sole_admin_message_policy_unchanged(self):
        s = {"boss@x.com": {"admin": True}}
        self.assertIn("唯一管理員", simulation_notice(s, "boss@x.com"))
        self.assertIn("自批政策不變", simulation_notice(s, "boss@x.com"))
        chain, err = approval_chain(s, {}, "boss@x.com")
        self.assertEqual(chain, [])
        self.assertIn("唯一管理員", err)


class ProcurementKeyErrorTest(unittest.TestCase):
    def test_sparse_rows_no_keyerror(self):
        self.assertEqual(payable_rows([{"申請編號": "PR-1"}], [{}]), [])
        groups = build_alerts([{"申請編號": "PR-1"}], [{}], [{}],
                              ["Procurement"], admin=True)
        self.assertTrue(groups)


class AppSourceGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app_full.py"), encoding="utf-8") as f:
            cls.src = f.read()

    def test_version_marker_and_degraded_banner(self):
        self.assertIn('VERSION = "', self.src)
        self.assertIn("DEPLOY_MARKER", self.src)
        self.assertIn("_IMP_DEGRADED", self.src)
        self.assertIn("_version_warning()", self.src)

    def test_no_lambda_true_permission_fallback(self):
        self.assertNotIn("lambda *a, **k: True", self.src)
        self.assertIn('agg_permission_ok = _imp("knowledge", '
                      '"agg_permission_ok", _stub_false)', self.src)
        self.assertIn('doc_visible_to = _imp("knowledge", '
                      '"doc_visible_to", _stub_false)', self.src)

    def test_no_inline_critical_imports(self):
        for mod in ("order_lines", "payment_tools", "aggregate_tools",
                    "workflow_ui", "finance_tools", "access_settings",
                    "approval_tools", "package_settings", "company_config"):
            self.assertNotIn(f"from {mod} import", self.src, mod)
        self.assertIn('_fn("order_lines", "can_delete_order")', self.src)

    def test_session_restore_and_expired_notice(self):
        self.assertIn("_desired_page", self.src)
        self.assertIn("_desired_fin", self.src)
        self.assertIn("登入已到期", self.src)
        self.assertIn("待確認收款", self.src)


if __name__ == "__main__":
    unittest.main()
