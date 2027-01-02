"""AllDesk app bug + 防混版回歸測試。
跑法: python3 -m unittest tests.test_app_bug_antimix -v
唔需要 streamlit server, 唔掂 Drive 真數據, 唔改 aggregate/llm。
覆蓋: order_lines 缺函式 fallback / 採購 KeyError / 待確認收款跳頁還原 /
批核人冇 fallback 顯示 / 版本標記一致檢查 / 展覽會兩段式 /
AI 失敗出片段 + 權限明確拒絕。
"""
import ast
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pandas as pd  # noqa: E402

import order_lines  # noqa: E402
import workflow_ui  # noqa: E402
from workflow_tools import INBOUND_COLS  # noqa: E402

APP = os.path.join(ROOT, "app_full.py")
with open(APP, encoding="utf-8") as f:
    APP_SRC = f.read()


def _extract(*names, extra=None):
    """由 app_full 抽純函式定義出嚟 exec, 唔使起 streamlit。"""
    tree = ast.parse(APP_SRC)
    wanted = [n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(wanted) == len(names), names
    ns = dict(extra or {})
    exec(compile(ast.Module(body=wanted, type_ignores=[]), APP, "exec"), ns)
    return ns


def _app_version():
    tree = ast.parse(APP_SRC)
    for n in tree.body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "VERSION":
            return n.value.value
    raise AssertionError("VERSION not found")


class VersionMarkerTest(unittest.TestCase):
    def test_module_versions_match_app(self):
        # 全部關鍵模組 (app _CRITICAL_MODULES) 都要標 MODULE_VERSION
        # 同 app VERSION 一致, 唔准得個別模組標記。
        import importlib
        v = _app_version()
        self.assertEqual(v, "2027.01.02-r18")
        for name in ("order_lines", "payment_tools", "finance_tools",
                     "aggregate_tools", "workflow_tools", "workflow_ui",
                     "approval_tools", "access_settings", "company_config",
                     "package_settings", "org_tools", "knowledge", "auth",
                     "llm_qa"):
            mod = importlib.import_module(name)
            self.assertEqual(getattr(mod, "MODULE_VERSION", None), v, name)

    def test_deploy_markers_sync_with_version(self):
        # 部署標記要跟 VERSION 同一版, 唔准停喺舊 r6/r4 令人誤判未部署。
        tree = ast.parse(APP_SRC)
        marker = next(n.value.value for n in tree.body
                      if isinstance(n, ast.Assign)
                      and getattr(n.targets[0], "id", "") == "DEPLOY_MARKER")
        self.assertIn("2027-01-02 r18", marker)
        self.assertNotIn("r6", marker)
        with open(os.path.join(ROOT, "requirements.txt"),
                  encoding="utf-8") as f:
            req = f.read()
        self.assertIn("# r18 redeploy marker 2027-01-02", req)
        self.assertNotIn("r4 redeploy marker", req)

    def test_query_pipeline_path2_wiring(self):
        # 路二: 敏感/薪金拒絕喺檢索同 AI 之前; 表按權限載入
        # (有權俾 key、冇紀錄 []、冇權唔俾 key); 規則快取先行,
        # 認唔出先 answer_query_with_ai_fallback, None 先文件檢索。
        src = APP_SRC
        i_sens = src.index('_agg_sensitive_refusal(q_input)')
        i_sal = src.index('_agg_salary_refusal(q_input')
        i_fb = src.index('"answer_query_with_ai_fallback")', i_sal)
        i_doc = src.index("search_index_entries", i_fb)
        self.assertLess(i_sens, i_fb)
        self.assertLess(i_sal, i_fb)
        self.assertLess(i_fb, i_doc)
        self.assertIn("_table_allowed", src)
        self.assertIn("_recs = []  # 有權冇紀錄", src)
        self.assertIn("answer_query_cached(q_input, _agg_data, _agg_vkey, allowed_depts",
                      src)
        self.assertNotIn("耗時 {_agg_ms}", src)
        self.assertNotIn("_admin_notes", src)

    def test_module_version_report_flags_mixed(self):
        class FakeMod:
            MODULE_VERSION = "old"
        ns = _extract("_module_version_report", extra={
            "VERSION": _app_version(),
            "_CRITICAL_MODULES": ("order_lines", "ghost", "unmarked"),
            "_EXPECTED_FUNCS": {"order_lines": ("collect_order_lines", "nope")},
            "_mod": lambda name: {"order_lines": FakeMod(),
                                  "ghost": None,
                                  "unmarked": object()}[name],
        })
        rows = {r["模組"]: r for r in ns["_module_version_report"]()}
        self.assertEqual(rows["order_lines"]["狀態"], "版本不一致")
        self.assertIn("nope", rows["order_lines"]["缺函式"])
        self.assertEqual(rows["ghost"]["狀態"], "未能載入")
        self.assertEqual(rows["unmarked"]["狀態"], "未標記（舊版）")

    def test_admin_shows_version_and_degraded_banner_every_page(self):
        self.assertIn("_module_version_report()", APP_SRC)
        self.assertIn("模組版本未完全一致", APP_SRC)
        # 缺函式唔靜默: 每頁 banner + Admin 明細
        self.assertIn("if _IMP_DEGRADED:", APP_SRC)
        self.assertIn("_version_warning()", APP_SRC)

    def test_all_fn_calls_have_fallbacks(self):
        tree = ast.parse(APP_SRC)
        fb = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and \
                    getattr(n.targets[0], "id", "") == "_FALLBACKS":
                for k in n.value.keys:
                    fb.add((k.elts[0].value, k.elts[1].value))
        missing = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) \
                    and n.func.id == "_fn" and len(n.args) >= 2 \
                    and all(isinstance(a, ast.Constant) for a in n.args[:2]):
                key = (n.args[0].value, n.args[1].value)
                if key not in fb:
                    missing.add(key)
        self.assertEqual(missing, set())

    def test_order_lines_expected_funcs_exist(self):
        for name in ("collect_order_lines", "delete_order_rows",
                     "can_delete_order", "meaningful_lines",
                     "apply_lines_to_order", "line_rows_for_table"):
            self.assertTrue(hasattr(order_lines, name), name)


class WorkflowKeyErrorTest(unittest.TestCase):
    def test_workflow_ui_not_degraded_locally(self):
        self.assertEqual(workflow_ui.DEGRADED, [])

    def test_inbound_subset_no_keyerror(self):
        def ensure(df):
            out = df.loc[:, ~df.columns.duplicated()].copy()
            for c in ("No.", "Transaction ID", "Attachment"):
                if c not in out.columns:
                    out[c] = ""
            return out
        ctx = {"ensure": ensure}
        for df in (pd.DataFrame([{"申請編號": "PR-1"}]), pd.DataFrame(),
                   None, "唔係 dataframe"):
            out = workflow_ui._ensure_sheet_cols(ctx, "Procurement入貨", df)
            self.assertEqual([c for c in INBOUND_COLS
                              if c not in out.columns], [])

    def test_render_banners_present(self):
        with open(os.path.join(ROOT, "workflow_ui.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertGreaterEqual(src.count("_degraded_banner(ctx)"), 5)
        self.assertIn("版本不一致", src)


class PendingReceiptNavigationTest(unittest.TestCase):
    def test_session_expiry_restores_fin_page(self):
        # 待確認收款點擊跳查詢頁根源: session 到期可見頁收窄覆寫
        # active_page; 修復要記低 _desired_fin 並還原, 唔抹走。
        self.assertIn('"_desired_fin"', APP_SRC)
        self.assertIn('st.session_state["fin_page"] = _dfin', APP_SRC)
        self.assertIn("登入已到期", APP_SRC)


class ApproverFallbackTest(unittest.TestCase):
    def test_sole_admin_no_approver_explained(self):
        import approval_tools as apr
        settings = {"boss@x.com": {"admin": True}}
        default, note, _ = apr.suggest_approver(settings, {}, "boss@x.com")
        self.assertIsNone(default)
        self.assertIn("唔可以批自己", note)
        self.assertEqual(apr.eligible_approvers(settings, {}, "boss@x.com"),
                         [])
        self.assertIn("唯一管理員",
                      apr.simulation_notice(settings, "boss@x.com"))

    def test_default_applicant_prefers_non_admin(self):
        import approval_tools as apr
        settings = {"boss@x.com": {"admin": True},
                    "staff@x.com": {"admin": False}}
        self.assertEqual(apr.default_simulation_applicant(settings),
                         "staff@x.com")
        default, _, _ = apr.suggest_approver(settings, {}, "staff@x.com")
        self.assertEqual(default, "boss@x.com")

    def test_app_shows_reasonable_fallback_not_bare_none(self):
        self.assertIn("暫時未有 Default approver", APP_SRC)
        self.assertIn("自批政策不變", APP_SRC)
        self.assertNotIn("Default approver：{_apr_def or '冇'}", APP_SRC)


class ExhibitionTwoStageTest(unittest.TestCase):
    def test_generic_attr_detection(self):
        ns = _extract("_is_generic_exhibition_attr")
        f = ns["_is_generic_exhibition_attr"]
        self.assertTrue(f("開放時間係幾時"))
        self.assertTrue(f("展覽會幾時開"))
        self.assertFalse(f("IFA 展位編號"))

    def test_corpus_candidate_fallback_in_app(self):
        # 檢索只中一場都要由全部展覽會文件出選擇清單
        self.assertIn("_cands_all = entity_candidates(search_q, _all_names)",
                      APP_SRC)
        self.assertIn("knowledge_gate(search_q, results, _cands", APP_SRC)

    def test_knowledge_gate(self):
        import knowledge
        names = ["Hong Kong Trade Fair 2027", "Berlin Expo 2027",
                 "Hong Kong Trade Fair 2027_Summary"]
        cands = knowledge.entity_candidates("開放時間係幾時", names)
        self.assertEqual(len(cands), 2)
        self.assertTrue(knowledge.needs_two_stage(
            "展覽會", "開放時間係幾時", cands, confidence="high"))


class AiFailureAndPermissionTest(unittest.TestCase):
    def test_local_fallback_shows_snippets_not_blank(self):
        ns = _extract("_local_retrieval_fallback")
        out = ns["_local_retrieval_fallback"](
            "開放時間", [{"doc": "展覽資料.txt",
                          "text": "開放時間上午九點至下午六點。"}])
        self.assertIn("上午九點", out)
        self.assertIn("展覽資料", out)
        empty = ns["_local_retrieval_fallback"]("開放時間", [])
        self.assertTrue(empty.strip())

    def test_ai_err_or_blank_guard_in_app(self):
        self.assertIn('if err or not str(answer or "").strip():', APP_SRC)
        self.assertIn("answer = _local_retrieval_fallback(q, contexts)",
                      APP_SRC)

    def test_permission_refusal_fallback(self):
        ns = _extract("_sens_fallback", "_permission_refusal_fallback",
                      extra={"agg_permission_ok":
                             lambda tables, allowed, td: False})
        f = ns["_permission_refusal_fallback"]
        # 薪金冇 Finance: 明確拒絕
        self.assertIn("冇權限查閱薪金",
                      f("薪金總額幾多", ["Finance"], ["Sales"],
                        {"Finance": "Finance"}))
        # 有 Finance: 放行 (agg 閘由 agg_permission_ok 決定, 呢度 stub False
        # 所以用冇 tables 驗證薪金閘放行)
        self.assertIsNone(f("薪金總額幾多", [], ["Finance"], {}))
        # 密碼/電話: 唔經 AI 直接拒絕, 連 privileged 都唔出
        self.assertIn("唔會提供密碼",
                      f("密碼係咩", [], ["Finance"], {}, privileged=True))
        self.assertIn("唔會喺查詢頁提供電話",
                      f("客戶電話幾多", [], ["Sales"], {}))
        # 部門數字冇權: 明確拒絕唔含糊
        self.assertIn("冇權限查閱呢條問題",
                      f("員工幾多人", ["HR入職"], ["Sales"],
                        {"HR入職": "HR"}))


if __name__ == "__main__":
    unittest.main()
