"""AllDesk application."""
import io
import os
import re
import sqlite3

import pandas as pd
import streamlit as st

# 防混版: Streamlit 部署快取可能新 app_full 配舊模組, 缺新函式唔准成個 app 冧。
# 所有頂層跨模組 import 經 _imp 拎, 拎唔到用後備, 功能降級唔好 ImportError。
import importlib as _importlib

# 版本標記: 每次推送必須更新 (Admin 頁顯示, 對照部署係咪新版)。
VERSION = "2027.01.03-r28"
DEPLOY_MARKER = "2027-01-03 r28: 文件路由/canonical/遮蔽改寫/測試排除/明細總額"

_IMP_DEGRADED = []  # ["mod.name", ...] 混版缺模組/函式清單, Admin banner 顯示
def _imp(mod, name, fallback):
    try:
        return getattr(_importlib.import_module(mod), name)
    except Exception:
        _tag = f"{mod}.{name}"
        if _tag not in _IMP_DEGRADED:
            _IMP_DEGRADED.append(_tag)
        return fallback

_MOD_CACHE = {}
def _mod(mod):
    """防禦式拎模組: 缺/舊版回 None 並記錄降級, 唔爆 ImportError。"""
    if mod not in _MOD_CACHE:
        try:
            _MOD_CACHE[mod] = _importlib.import_module(mod)
        except Exception:
            _MOD_CACHE[mod] = None
            if mod not in _IMP_DEGRADED:
                _IMP_DEGRADED.append(mod)
    return _MOD_CACHE[mod]

def _version_warning():
    if not _IMP_DEGRADED:
        return ""
    return ("⚠ 版本不一致：以下模組/函式未能載入（部署快取混版），"
            "相關功能已降級或停用以保護數據，請等部署完成後重新整理："
            + "、".join(_IMP_DEGRADED))

def _fb_num(v):
    try:
        return float(str(v or "").replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0

def _fb_line_amount(line):
    # 同 order_lines.line_amount 一致: 有單價用數量×單價（Amt 可能係
    # 編輯器未更新嘅 0），冇單價先用儲存 Amt。
    _p = _fb_num((line or {}).get("Unit Price"))
    if _p:
        return round((_fb_num((line or {}).get("Qty")) or 1) * _p, 2)
    return round(_fb_num((line or {}).get("Amt")), 2)

def _fb_is_blank_line(r):
    # 同 order_lines.is_blank_line 一致: description 空白但有數量/單價/
    # 金額唔係空白行，唔可以剔走令合計變 0（舊 fallback 只睇
    # description，混版嗰陣空描述行金額即刻唔見）。
    r = r or {}
    _desc = str(r.get("Description") or r.get("描述") or "").strip()
    _item = str(r.get("Item") or r.get("項目") or "").strip()
    if _item or (_desc and _desc != "其他"):
        return False
    return not _fb_num(r.get("Unit Price")) and not _fb_line_amount(r)

def _fb_line(order):
    amt = _fb_num((order or {}).get("Amt") or (order or {}).get("總額(自動)"))
    return {"Item": (order or {}).get("Item", ""),
            "Description": (order or {}).get("Description") or "其他",
            "Qty": _fb_num((order or {}).get("Qty")) or 1,
            "Unit Price": _fb_num((order or {}).get("Unit Price")) or amt,
            "Amt": amt}

def _is_file_uploader_key(key):
    """file_uploader 嘅 widget key: 值唔可以經 session_state assign
    （StreamlitValueAssignmentNotAllowedError），切頁 snapshot 唔可以
    存/還原。空 uploader 值係 None（單檔）/ []（多檔），啱啱係
    snapshot 會存嘅簡單型別，唔剔走就會還原嗰陣爆——銷售訂單頁
    upload_Sales / sales_att_up_* / tpl_* / ptpl_* 全部中。
    upload_seen_/ptpl_bytes_/att_seen_ 係普通狀態，唔係 widget，保留。"""
    k = str(key or "")
    if k in ("ua_import_file", "org_pdf_up"):
        return True
    if k.startswith(("upload_seen_", "ptpl_bytes_", "att_seen_",
                     "att_uploaded_")):
        return False
    return k.startswith(("upload_", "bank_top_", "attup_",
                         "sales_att_up_", "tpl_", "ptpl_",
                         "wf_up_", "wf_att_up_"))

# 關鍵模組缺失時嘅安全後備: 唔刪單、唔覆寫金額、權限 fail-closed。
_FALLBACKS = {
    ("order_lines", "LINE_COLS"): ["訂單Transaction ID", "Invoice No.",
        "Customer", "Invoice Date", "Currency", "行號", "Item",
        "Description", "Qty", "Unit Price", "Amt", "來源", "備註"],
    ("payment_tools", "RECEIPT_COLS"): ["Invoice No.", "Customer",
        "收款日期", "收款金額", "貨幣", "付款方法", "來源", "備註"],
    ("order_lines", "can_delete_order"): lambda *a, **k: False,
    ("order_lines", "delete_order_rows"):
        lambda orders, lines, tx: (orders, lines, None, []),
    ("order_lines", "delete_order_audit"):
        lambda *a, **k: "（版本不一致，明細未能載入）",
    ("order_lines", "line_rows_for_table"): lambda *a, **k: None,
    ("order_lines", "collect_order_lines"):
        lambda order, *a, **k: ([_fb_line(order)], False),
    ("order_lines", "legacy_line"): lambda order: _fb_line(order),
    ("order_lines", "order_lines"):
        lambda order, m=None: (m or {}).get(
            str((order or {}).get("Transaction ID") or "").strip())
            or [_fb_line(order)],
    ("order_lines", "lines_by_tx"): lambda rows: {},
    ("order_lines", "expand_order_rows"): lambda order, lines: [order],
    ("order_lines", "is_blank_line"): _fb_is_blank_line,
    ("order_lines", "normalize_line"): lambda r, i=1: {
        "Item": (r or {}).get("Item", ""),
        "Description": (r or {}).get("Description") or "其他",
        "Qty": _fb_num((r or {}).get("Qty")) or 1,
        "Unit Price": _fb_num((r or {}).get("Unit Price")),
        "Amt": _fb_line_amount(r)},
    ("order_lines", "lines_total"):
        lambda lines: round(sum(_fb_line_amount(l)
                                for l in lines or []), 2),
    ("order_lines", "apply_lines_to_order"): lambda order, lines: (
        {**(order or {}),
         "Amt": f"{round(sum(_fb_line_amount(l) for l in lines or []), 2):,.2f}"},
        lines,
        round(sum(_fb_line_amount(l) for l in lines or []), 2)),
    ("order_lines", "product_sales"): lambda *a, **k: {},
    ("order_lines", "initial_editor_lines"):
        lambda order=None, *a, **k: [_fb_line(order or {})],
    ("llm_qa", "rewrite_question"):
        lambda q, *a, **k: {"rewrite": q, "keywords": [],
                            "topic": "general", "source": "local"},
    ("llm_qa", "expanded_search_query"):
        lambda q, rw=None, *a, **k: q,
    ("order_lines", "meaningful_lines"): lambda lines: [
        l for l in (lines or []) if not _fb_is_blank_line(l)],
    ("finance_tools", "parse_bank_statement_pdf"):
        lambda *a, **k: pd.DataFrame(),
    ("finance_tools", "receivables"): lambda *a, **k: pd.DataFrame(
        columns=["訂單編號", "客戶名稱", "金額", "日期", "收款狀態", "已過日數"]),
    ("finance_tools", "payroll"): lambda rows=None, *a, **k: rows
        if rows is not None else pd.DataFrame(),
    ("finance_tools", "balance_summary"): lambda *a, **k: (
        pd.DataFrame(), {"收入": 0, "支出": 0, "結餘": 0}),
    ("finance_tools", "report_amount_currency"):
        lambda *a, **k: (0.0, "HKD", ""),
    ("payment_tools", "receipts_by_invoice"): lambda rows: {},
    ("payment_tools", "order_amount"):
        lambda r: _fb_num((r or {}).get("Amt") or (r or {}).get("總額(自動)")),
    ("payment_tools", "sync_due_alias"): lambda r: dict(r or {}),
    ("payment_tools", "pending_orphans"): lambda rows, known: [],
    ("payment_tools", "cleanup_pending_orphans"):
        lambda rows, known: (list(rows or []), []),
    ("payment_tools", "sync_payment_fields"):
        lambda r, m=None: dict(r or {}),
    ("payment_tools", "can_delete_pending"): lambda *a, **k: False,
    ("payment_tools", "delete_pending_audit"): lambda r: "（版本不一致）",
    ("payment_tools", "payment_state"): lambda r, m=None: {
        "amount": _fb_num((r or {}).get("Amt") or (r or {}).get("總額(自動)")),
        "paid": _fb_num((r or {}).get("Paid Amount")),
        "remaining": max(_fb_num((r or {}).get("Amt")
                                  or (r or {}).get("總額(自動)"))
                         - _fb_num((r or {}).get("Paid Amount")), 0.0),
        "status": "未付", "receipts": [], "latest_date": ""},
    ("access_settings", "load_settings"): lambda *a, **k: {},
    ("access_settings", "load_reserved"): lambda *a, **k: {},
    ("access_settings", "save_settings"):
        lambda *a, **k: (False, "版本不一致，未儲存"),
    ("access_settings", "save_reserved"):
        lambda *a, **k: (False, "版本不一致，未儲存"),
    ("access_settings", "is_admin"): lambda *a, **k: False,
    ("access_settings", "pages_for"): lambda *a, **k: {},
    ("access_settings", "dept_pages_for"): lambda *a, **k: {},
    ("access_settings", "folders_for"): lambda *a, **k: [],
    ("access_settings", "PAGES"): ["查詢", "增加知識", "查詢訂單",
                                   "Dashboard", "做賬"],
    ("access_settings", "WORKBENCH_DEPTS"): ["Sales", "Marketing",
        "Finance", "Procurement", "HR", "Admin"],
    ("access_settings", "_migrate"): lambda r: r or {},
    ("company_config", "legacy_knowledge_enabled"): lambda *a, **k: False,
    ("company_config", "company_admin_email"): lambda *a, **k: "",
    ("company_config", "SETUP_GUIDE"): "",
    ("package_settings", "has_feature"): lambda *a, **k: False,
    ("package_settings", "dept_allowed"): lambda *a, **k: False,
    ("package_settings", "normalize"): lambda x=None, *a, **k: x or {},
    ("package_settings", "from_rows"): lambda rows: None,
    ("package_settings", "badge_html"): lambda *a, **k: "",
    ("package_settings", "PACKAGES"): ["Free"],
    ("package_settings", "CAPS"): {"Free": 50000},
    ("package_settings", "ADDONS"): [],
    ("package_settings", "TIER_SUMMARY"): {"Free": ""},
    ("package_settings", "comparison_rows"): lambda *a, **k: [],
    ("package_settings", "NOT_INCLUDED_NOTE"): "",
    ("package_settings", "trial_status"): lambda *a, **k: "",
    ("package_settings", "to_rows"): lambda *a, **k: [],
    ("package_settings", "usage"): lambda *a, **k: {},
    ("aggregate_tools", "needed_tables"): lambda q: [],
    ("aggregate_tools", "answer_query"): lambda *a, **k: None,
    ("aggregate_tools", "answer_query_cached"): lambda *a, **k: None,
    ("aggregate_tools", "agg_cache_stats"): lambda *a, **k: {},
    ("aggregate_tools", "agg_cache_clear"): lambda *a, **k: None,
    ("aggregate_tools", "TABLE_DEPT"): {},
    ("aggregate_tools", "sensitive_refusal"): lambda q: None,
    ("aggregate_tools", "salary_refusal"): lambda *a, **k: None,
    ("aggregate_tools", "looks_like_numeric_query"): lambda q: False,
    ("aggregate_tools", "answer_query_with_ai_fallback"): lambda *a, **k: None,
    ("aggregate_tools", "is_bare_name_query"): lambda q: False,
    ("aggregate_tools", "clean_answer_text"): lambda x=None, *a, **k: x or "",
    ("workflow_ui", "sidebar_alerts"): lambda ctx: None,
    ("llm_qa", "canonical_document_answer"): lambda *a, **k: None,
    ("workflow_ui", "load_sheet"): lambda ctx, name: None,
    ("workflow_ui", "_rows"): lambda df: [],
    ("finance_tools", "split_invoice_nos"):
        lambda s: [x.strip() for x in str(s or "").replace("，", ",").split(",")
                   if x.strip()],
    ("finance_tools", "invoice_info"): lambda *a, **k: None,
    ("finance_tools", "allocate_amount"): lambda *a, **k: [],
    ("finance_tools", "FINANCE_COLS"): [],
    ("workflow_ui", "render_contracts"): lambda ctx, **k: None,
    ("workflow_ui", "render_inbound"): lambda ctx, **k: None,
    ("workflow_ui", "render_onboard"): lambda ctx, **k: None,
    ("workflow_ui", "render_outbound"): lambda ctx, **k: None,
    ("workflow_ui", "render_payables"): lambda ctx, **k: None,
    ("approval_tools", "REQUEST_TYPES"): ["採購", "付款", "假期", "報銷", "其他"],
    ("approval_tools", "flow_html"): lambda *a, **k: "⚠ 版本不一致，批核流程圖未能載入",
    ("approval_tools", "flow_text"): lambda *a, **k: "⚠ 版本不一致",
    ("approval_tools", "rules_for"): lambda *a, **k: {
        "manager_up_to": 10000, "head_up_to": 50000, "chase_days": 3},
    ("approval_tools", "set_rule"): lambda *a, **k: (None, "版本不一致，未儲存"),
    ("approval_tools", "eligible_approvers"): lambda *a, **k: [],
    ("approval_tools", "suggest_approver"): lambda *a, **k: (None, "版本不一致", []),
    ("approval_tools", "vacation_map"): lambda *a, **k: set(),
    ("approval_tools", "default_simulation_applicant"):
        lambda settings: sorted((settings or {}).keys())[0]
        if settings else "",
    ("approval_tools", "simulation_notice"): lambda *a, **k: "",
}

def _fn(mod, name):
    """拎關鍵模組函式/常數: 缺就用安全後備 + 記錄降級, 唔爆。"""
    m = _mod(mod)
    if m is not None and hasattr(m, name):
        return getattr(m, name)
    _tag = f"{mod}.{name}"
    if _tag not in _IMP_DEGRADED:
        _IMP_DEGRADED.append(_tag)
    if (mod, name) in _FALLBACKS:
        return _FALLBACKS[(mod, name)]
    def _missing(*a, **k):
        return None
    return _missing

# 頂層預載關鍵模組: 混版一開 app 就知邊啲缺, Admin banner 即刻顯示,
# 唔使等用戶撳開單/刪單先爆。
# 每個關鍵模組必須定義 MODULE_VERSION = VERSION (推送時一齊更新);
# 未標記/唔一致即混版, Admin 頁逐個列出, 唔靜默。
_CRITICAL_MODULES = ("order_lines", "payment_tools", "finance_tools",
                     "aggregate_tools", "workflow_tools", "workflow_ui",
                     "approval_tools", "access_settings", "company_config",
                     "package_settings", "org_tools", "knowledge", "auth",
                     "llm_qa")
_EXPECTED_FUNCS = {
    "order_lines": ("LINE_COLS", "can_delete_order", "delete_order_rows",
                    "delete_order_audit", "collect_order_lines",
                    "legacy_line", "order_lines", "lines_by_tx",
                    "expand_order_rows", "is_blank_line", "normalize_line",
                    "lines_total", "apply_lines_to_order", "meaningful_lines",
                    "line_rows_for_table", "product_sales",
                    "delete_line_count"),
    "workflow_ui": ("render_inbound", "render_outbound", "render_onboard",
                    "render_contracts", "render_payables", "sidebar_alerts",
                    "load_sheet", "_rows"),
    "workflow_tools": ("INBOUND_COLS", "OUTBOUND_COLS", "ONBOARD_COLS",
                       "CONTRACT_COLS", "inbound_status", "refresh_inbound",
                       "build_alerts", "payable_rows"),
    "approval_tools": ("REQUEST_TYPES", "flow_html", "flow_text", "rules_for",
                       "eligible_approvers", "suggest_approver",
                       "default_simulation_applicant", "simulation_notice",
                       "pending_approvals", "validate_rejection"),
    "knowledge": ("search", "scope_options", "permission_refusal",
                  "sensitive_refusal", "entity_candidates", "needs_two_stage",
                  "is_exhibition_question", "doc_visible_to",
                  "agg_permission_ok", "scope_agg_tables",
                  "list_knowledge_entries", "entity_index", "list_answer",
                  "is_list_question", "knowledge_gate", "doc_permitted",
                  "document_metadata", "semantic_scores"),
    "llm_qa": ("ask_llm", "ask_llm_stream", "build_retrieval_fallback", "canonical_document_answer", "rewrite_question", "expanded_search_query", "local_rewrite_question", "validate_rewrite",
               "is_retrieval_fallback", "parse_clarification",
               "resolve_choice_input", "strip_internal_notes",
               "clean_source_label"),
    "aggregate_tools": ("needed_tables", "answer_query", "TABLE_DEPT",
                        "sensitive_refusal", "salary_refusal",
                        "looks_like_numeric_query",
                        "answer_query_with_ai_fallback"),
    "finance_tools": ("FINANCE_COLS", "split_invoice_nos", "invoice_info"),
    "access_settings": ("load_settings", "save_settings", "is_admin",
                        "pages_for", "dept_pages_for"),
}
def _module_version_report():
    """逐模組版本一致檢查: 回 [{模組, 模組版本, 狀態, 缺函式}]。
    狀態: 一致 / 版本不一致 / 未標記（舊版）/ 未能載入。"""
    rows = []
    for name in _CRITICAL_MODULES:
        m = _mod(name)
        if m is None:
            rows.append({"模組": name, "模組版本": "—",
                         "狀態": "未能載入", "缺函式": "成個模組"})
            continue
        mv = getattr(m, "MODULE_VERSION", None)
        missing = [f for f in _EXPECTED_FUNCS.get(name, ())
                   if not hasattr(m, f)]
        if mv is None:
            status = "未標記（舊版）"
        elif str(mv) != VERSION:
            status = "版本不一致"
        elif missing:
            status = "版本不一致"
        else:
            status = "一致"
        rows.append({"模組": name, "模組版本": str(mv or "—"),
                     "狀態": status, "缺函式": "、".join(missing)})
    return rows


# --- 啟動自檢自動重載 (r4) ---
# 根因: Streamlit Cloud 更新檔案後只 rerun 主腳本 app_full.py,
# 已 import 嘅本地模組留喺 sys.modules 舊版, 唔會自動 reload,
# 造成新主腳本配舊模組混版。解法: 主腳本每次 rerun 先檢查
# 關鍵模組版本/函式, 唔一致就由磁碟重新載入該模組 (檔案已更新
# 到新版時即刻自癒, 唔使 reboot/refresh)。檔案未更新到時
# 保留舊模組 + banner 警告, 檔案一到 (mtime 變) 下次 rerun 再試。
import sys as _sys
_LOCAL_MODULES = ("company_config", "access_settings", "package_settings",
    "auth", "capture", "csv_safety", "date_widgets", "browser_session",
    "table_display", "mail_merge", "action_log", "sales_docs", "crm_tools",
    "i18n", "drive_upload", "knowledge", "aggregate_tools", "llm_qa",
    "order_lines", "payment_tools", "finance_tools", "workflow_tools",
    "approval_tools", "org_tools", "digest_tools", "perf_tools",
    "quality_tools", "upgrade_tools", "dashboard_tools", "pivot_tools",
    "accounting_tools", "demo_data", "problem_reports", "workflow_ui")
def _files_signature():
    sig = []
    for _n in _LOCAL_MODULES:
        try:
            sig.append((_n, os.path.getmtime(_n + ".py")))
        except OSError:
            sig.append((_n, 0))
    return tuple(sig)
def _self_heal_modules():
    _state = _sys.modules.get("_alldesk_heal_state")
    if _state is None:
        class _S: pass
        _state = _S(); _state.sig = None; _state.healed = []
        _sys.modules["_alldesk_heal_state"] = _state
    _sig = _files_signature()
    if _state.sig == _sig:
        return _state.healed
    _state.sig = _sig
    _healed = []
    for _n in _LOCAL_MODULES:
        _m = _sys.modules.get(_n)
        if _m is None:
            continue
        _mv = getattr(_m, "MODULE_VERSION", None)
        _missing = [f for f in _EXPECTED_FUNCS.get(_n, ())
                    if not hasattr(_m, f)]
        if _n in _CRITICAL_MODULES and _mv == VERSION and not _missing:
            continue
        if _n not in _CRITICAL_MODULES and not _missing and _mv in (None, VERSION):
            # 非關鍵模組未標記版本: 用檔案 mtime 判斷係咪舊載入
            _loaded = getattr(_m, "_ALLDESK_LOADED_MTIME", None)
            try:
                _mt = os.path.getmtime(_n + ".py")
            except OSError:
                continue
            if _loaded is not None and _loaded >= _mt:
                continue
            if _loaded is None and _mv == VERSION:
                continue
        # 版本唔一致/缺函式/檔案更新過: 由磁碟重新載入
        _old = _m
        try:
            del _sys.modules[_n]
            _importlib.invalidate_caches()
            _new = _importlib.import_module(_n)
            try:
                _new._ALLDESK_LOADED_MTIME = os.path.getmtime(_n + ".py")
            except OSError:
                pass
            _MOD_CACHE.pop(_n, None)
            _healed.append(_n)
        except Exception:
            _sys.modules[_n] = _old  # 載入失敗保留舊版, banner 照顯示
    _state.healed = _healed
    return _healed
_HEALED_MODULES = _self_heal_modules()
def _version_gate_mismatches():
    """關鍵模組版本/函式同 app VERSION 唔一致清單 (stale module)。"""
    bad = []
    for _n in _CRITICAL_MODULES:
        _m = _sys.modules.get(_n)
        if _m is None:
            try:
                _m = _importlib.import_module(_n)
            except Exception:
                bad.append(_n)
                continue
        if str(getattr(_m, "MODULE_VERSION", "")) != VERSION or any(
                not hasattr(_m, _f) for _f in _EXPECTED_FUNCS.get(_n, ())):
            bad.append(_n)
    return bad
def _force_reload_modules(names):
    """版本唔一致: 清 Streamlit cache + 由磁碟強制 reload, 唔用舊模組。"""
    try:
        st.cache_data.clear()
    except Exception:
        pass
    try:
        st.cache_resource.clear()
    except Exception:
        pass
    _importlib.invalidate_caches()
    for _n in names:
        _old = _sys.modules.get(_n)
        try:
            _sys.modules.pop(_n, None)
            _new = _importlib.import_module(_n)
            try:
                _new._ALLDESK_LOADED_MTIME = os.path.getmtime(_n + ".py")
            except OSError:
                pass
            _MOD_CACHE.pop(_n, None)
        except Exception:
            if _old is not None:
                _sys.modules[_n] = _old
_VERSION_GATE_BLOCKED = _version_gate_mismatches()
if _VERSION_GATE_BLOCKED:
    _force_reload_modules(_VERSION_GATE_BLOCKED)
    _VERSION_GATE_BLOCKED = _version_gate_mismatches()
for _cm in _CRITICAL_MODULES:
    _m0 = _mod(_cm)
    if _m0 is not None:
        for _f0 in _EXPECTED_FUNCS.get(_cm, ()):
            if not hasattr(_m0, _f0):
                _tag0 = f"{_cm}.{_f0}"
                if _tag0 not in _IMP_DEGRADED:
                    _IMP_DEGRADED.append(_tag0)
def _stub_none(*a, **k):
    return None
def _stub_false(*a, **k):
    return False
def _stub_empty_list(*a, **k):
    return []
def _stub_empty_str(*a, **k):
    return ""
def _stub_identity(x=None, *a, **k):
    return x

check_session = _imp("auth", "check_session", lambda *a, **k: {"ok": False})
logout = _imp("auth", "logout", _stub_none)
request_otp = _imp("auth", "request_otp", _stub_false)
verify_otp = _imp("auth", "verify_otp", _stub_false)
extract_text_from_upload = _imp("capture", "extract_text_from_upload", _stub_empty_str)
save_note = _imp("capture", "save_note", _stub_none)
DB_PATH = _imp("knowledge", "DB_PATH", "knowledge.db")
index_text = _imp("knowledge", "index_text", _stub_none)
search = _imp("knowledge", "search", _stub_empty_list)
assess_confidence = _imp("knowledge", "assess_confidence",
                         lambda results: "low" if not results else "medium")
classify_doc = _imp("knowledge", "classify_doc", lambda *a, **k: "其他")
scope_options = _imp("knowledge", "scope_options",
                     lambda allowed: ["以上全部"] + list(allowed or []) + ["展覽會", "其他"])
scope_agg_tables = _imp("knowledge", "scope_agg_tables", lambda tables, *a, **k: [])
agg_permission_ok = _imp("knowledge", "agg_permission_ok", _stub_false)
def _clean_source_label(value):
    """AllDesk."""
    _fn = globals().get("clean_source_label")
    if _fn is not None:
        try:
            return _fn(value)
        except Exception:
            pass
    import re as _re
    label = str(value or "").strip().replace("\\", "/")
    if "/" in label:
        label = label.rsplit("/", 1)[-1].strip()
    for _pat in (r"whats\s*app", r"confidential", r"shared", r"folder",
                 r"資料夾", r"文件夾", r"檔案夾", r"文字來源",
                 r"訊息來源", r"內部(?:溝通|通訊|訊息|備註|文字|來源)?"):
        label = _re.sub(_pat, " ", label, flags=_re.I)
    return _re.sub(r"[\s\-–—/|:：()（）\[\]【】]+", " ", label).strip()


def _clean_query_render(text):
    """AllDesk."""
    import re as _re
    # r23: code/docstring/comment 永不渲染做查詢摘錄
    try:
        from knowledge import strip_code_comments as _scc
        text = _scc(str(text or ""))
    except Exception:
        text = "\n".join(
            _ln for _ln in str(text or "").splitlines()
            if not _re.match(r"^\s*(?:#|//|def\s|class\s|import\s|from\s+\S+\s+import\s)", _ln))
    # r21: app 層先獨立移除授權說明行 (唔靠 llm_qa 版本, 防混版漏出),
    # 之後先交 llm_qa 過濾, 最後再行一次本地過濾。冇替代文字。
    def _local_strip(_t):
        # r22: 成行系統說明先移除 (授權 folder/Confidential/WhatsApp
        # 引用/AI 入索引/版本行為), 再逐句移除同類句子, 冇替代文字。
        _t = "".join(
            _ln for _ln in _re.split(r"(?<=[。；;\n])", str(_t or ""))
            if not _re.search(
                r"(授權[^\n]*(?:全文|folder|confidential|whatsapp|資料夾|文件夾)"
                r"|(?:folder|confidential|whatsapp)[^\n]*授權"
                r"|authorized\s+folder"
                r"|(?:ai|人工智慧|人工智能)[^\n。；;]*(?:入)?索引"
                r"|索引[^\n。；;]*(?:ai|人工智慧|人工智能)"
                r"|\br\d{1,2}\b[^\n。；;]*(?:行為|behavior|behaviour|渲染|過濾|filter|render)"
                r"|confidential[^\n。；;]*(?:whatsapp|folder|資料夾)"
                r"|(?:whatsapp|folder|資料夾)[^\n。；;]*confidential)",
                _ln, flags=_re.I))
        return _re.sub(
            r"[^。；;\n]*(?:對話要(?:睇晒)?成段睇先俾(?:到)?意見|"
            r"唔可以淨靠關鍵字段落|授權[^。；;\n]*全文[^。；;\n]*俾\s*AI|"
            r"授權[^。；;\n]*(?:folder|confidential|whatsapp|資料夾|文件夾)|"
            r"(?:folder|confidential|whatsapp)[^。；;\n]*授權|"
            r"authorized\s+folder|confidential|whats\s*app|"
            r"(?:ai|人工智慧|人工智能)[^。；;\n]*(?:入)?索引|入索引|indexing|"
            r"\br18\b|16000\s*字截斷|同時入索引|分段俾\s*AI)"
            r"[^。；;\n]*[。；;]?", "", _t, flags=_re.I)
    text = _local_strip(text)
    _fn = globals().get("strip_internal_notes")
    if _fn is not None:
        try:
            text = _fn("", text)
        except Exception:
            pass
    text = _local_strip(text)
    try:
        _cat = _fn("aggregate_tools", "clean_answer_text")
        text = _cat(text)
    except Exception:
        text = _re.sub(r"CRM\+Sales[^，。；）)]*", "客戶資料同訂單紀錄",
                       text, flags=_re.I)
        text = _re.sub(r"[，；、]?直接計算[，、]?唔經 AI", "", text)
        text = text.replace("訂單表直接計算", "按訂單紀錄計算")
    out = []
    for line in str(text or "").splitlines():
        segs = _re.findall(r"[^。；;，,\n]+[。；;，,]?", line)
        kept = [seg for seg in segs if not any(
            k in seg.lower() for k in (
                "folder", "資料夾", "文件夾", "檔案夾", "whatsapp",
                "whats app", "文字來源", "訊息來源", "群組訊息",
                "內部溝通", "內部通訊", "內部訊息", "內部備註",
                "confidential", "shared/", "原資料夾", "授權",
                "入索引", "ai 索引", "ai索引", "indexing", "indexed",
                "索引元數據", "索引條目", "元數據", "r18"))]
        joined = "".join(kept).strip(" ，,")
        if joined:
            out.append(joined)
    # r22: 答案上方無標籤摘錄/meta 行唔出: 第一個【來源】之前
    # 嘅 meta/摘錄標記行 (摘錄/原文/索引/元數據/孤立檔名路徑)
    # 壓走; 正常答案開頭句唔受影響。
    _src_at = next((i for i, _ln in enumerate(out)
                    if _ln.startswith("【來源")), None)
    if _src_at:
        out = [ln for ln in out[:_src_at]
               if not _re.search(
                   r"(摘錄|原文片段|來源文件|索引|元數據|處理模式"
                   r"|^【[^】]*】$|\.(?:txt|pdf|docx?|xlsx?|csv)$)",
                   ln, flags=_re.I)] \
            + out[_src_at:]
    return "\n".join(out).strip()


def _local_retrieval_fallback(question, contexts, lang_override=None):
    """AllDesk."""
    _delegate = globals().get("build_retrieval_fallback")
    if _delegate is not None and _delegate is not _local_retrieval_fallback:
        try:
            return _delegate(question, contexts,
                             lang_override=lang_override)
        except Exception:
            pass
    import re as _re
    _q = str(question or "").lower()
    _terms = [t for t in _re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", _q)
              if t not in ("文件", "資料", "內容", "政策", "公司", "問題",
                           "相關", "有咩", "點樣", "係邊", "邊度", "幾多")]
    _bigrams = {t[i:i + 2] for t in _terms
                if _re.fullmatch(r"[\u4e00-\u9fff]+", t)
                for i in range(len(t) - 1)}
    _terms = list(dict.fromkeys(_terms + sorted(_bigrams)))
    _personal_doc = ("個人資料", "个人资料", "緊急聯絡", "紧急联络",
                     "身份證", "身分證", "身份证", "護照", "护照",
                     "銀行戶口", "银行户口", "薪金", "薪酬", "糧單",
                     "salary", "payroll", "hkid", "passport")
    parts = []  # 答案上方唔加內部提示
    seen = 0
    _seen_texts = set()
    for c in contexts or []:
        text = str((c or {}).get("text") or "").strip()
        doc = str((c or {}).get("doc") or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
        doc = _re.sub(r"whats\s*app|confidential|shared|folder|資料夾|文件夾|檔案夾|文字來源|訊息來源|內部(?:溝通|通訊|訊息|備註|文字|來源)?",
                      " ", doc, flags=_re.I).strip(" -–—/|:：")
        try:
            from knowledge import is_code_doc as _icd, strip_code_comments as _scc2
            if _icd(doc):
                continue
            text = _scc2(text)
        except Exception:
            if doc.lower().endswith((".py", ".js", ".ts", ".java", ".gs")):
                continue
        if not text or any(k in doc.lower() for k in _personal_doc):
            continue
        if _terms and not any(t in (doc + " " + text).lower()
                              for t in _terms):
            continue
        # 答案屬性檢查: 淨係提過主題詞唔算相關
        # (退款表格放喺茶水間 != 退款政策; 公司地址附近有超市 != 地址)
        _value_pat = None
        if "退款" in _q:
            _value_pat = r"退回|全額|工作天|refund"
        elif "地址" in _q or "本公司" in _q:
            _value_pat = r"室|樓|號|centre|center|building|地址[:：]"
        elif "年假" in _q or "大假" in _q:
            _value_pat = r"\d+\s*(?:日|天|days)|annual leave"
        elif "批核" in _q:
            _value_pat = r"經理|總監|主管|批核|審批|approv"
        if _value_pat and not _re.search(
                _value_pat, doc + " " + text, flags=_re.I):
            continue
        text = _re.sub(r"(?:[A-Za-z]:\\[^\s，。；：、]+|/(?:home|workspace|tmp|var|opt|Users)/[^\s，。；：、]+|(?:knowledge_docs|workspace)/[^\s，。；：、]+)", "", text)
        # 逐句遮蔽: 個人句剔走, 電郵/電話/身份證/銀行戶口遮蔽
        _kept = []
        for _seg in _re.findall(r"[^。；;，,]+[。；;，,]?", text):
            _internal = ("folder", "資料夾", "文件夾", "檔案夾",
                         "whatsapp", "whats app", "文字來源",
                         "訊息來源", "群組訊息", "聊天記錄",
                         "對話記錄", "內部溝通", "內部通訊",
                         "內部訊息", "內部備註", "internal note",
                         "internal communication", "confidential",
                         "shared/", "原資料夾", "授權", "入索引",
                         "indexing", "元數據", "r18")
            if any(k in _seg.lower() for k in _personal_doc + _internal + (
                    "住址", "出生日期", "緊急聯絡", "住喺", "住在")):
                continue
            _seg = _re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+",
                           "[電郵已隱藏]", _seg)
            _seg = _re.sub(r"\b[A-Za-z]{1,2}\d{6}\(?[0-9A]\)?\b",
                           "[身份證已隱藏]", _seg)
            _seg = _re.sub(r"(?<!\d)\d{3}-\d{6,9}-\d{1,3}(?!\d)",
                           "[銀行戶口已隱藏]", _seg)
            _seg = _re.sub(r"(?<!\d)(?:\+?852[-\s]?)?[235689]\d{3}"
                           r"[-\s]?\d{4}(?!\d)", "[電話已隱藏]", _seg)
            _kept.append(_seg)
        text = "".join(_kept).strip()
        if not text:
            continue
        # 同一段原文以唔同 doc 名重複入嚟只出一次
        _norm_text = _re.sub(r"[\s\W_]+", "", text.lower(),
                             flags=_re.UNICODE)
        if _norm_text in _seen_texts:
            continue
        _seen_texts.add(_norm_text)
        if not doc:
            continue  # r22: 無標籤摘錄唔出
        parts.append(f"**{doc}**\n\n{text[:800]}")
        seen += 1
        if seen >= 3:
            break
    if not seen:
        return "資料入面搵唔到相關內容。"
    return "\n\n---\n\n".join(parts)

def _fb_ask_llm(question, contexts=None, **k):
    return _local_retrieval_fallback(question, contexts), None

def _fb_ask_llm_stream(question, contexts=None, **k):
    yield _local_retrieval_fallback(question, contexts)

def _is_generic_exhibition_attr(question):
    """問展覽會通用屬性 (開放時間/日期/地點…) 而冇指明邊場。"""
    q = str(question or "")
    return any(k in q for k in ("開放時間", "開放", "幾時", "日期", "地點",
                                "地址", "入場", "門票", "opening", "when",
                                "where", "venue"))

def _sens_fallback(q):
    s = str(q or "").lower()
    if any(k in s for k in ("密碼", "password", "驗證碼", "otp")):
        return "唔會提供密碼／驗證碼：系統唔儲存密碼，查詢頁唔會顯示。"
    s2 = s.replace("電話費", "")
    if any(k in s2 for k in ("電話", "手機", "phone")):
        return "唔會喺查詢頁提供電話號碼（就算文件有都唔出）。"
    return None
sensitive_refusal = _imp("knowledge", "sensitive_refusal", _sens_fallback)
def _permission_refusal_fallback(question, tables, allowed_depts,
                                 table_dept, privileged=False):
    """AllDesk."""
    _sens = _sens_fallback(question)
    if _sens:
        return _sens
    if privileged:
        return None
    allowed = set(allowed_depts or [])
    q = str(question or "").lower()
    if any(k in q for k in ("薪金", "薪酬", "工資", "工资", "人工",
                            "出糧", "出粮", "糧單", "salary", "payroll",
                            "強積金", "mpf")) and "Finance" not in allowed:
        return ("你冇權限查閱薪金／出糧資料，所以唔會提供呢方面嘅"
                "數字或文件內容。如需查閱，請聯絡管理員開通 Finance 權限。")
    if tables and not agg_permission_ok(tables, allowed, table_dept):
        return ("你冇權限查閱呢條問題涉及嘅部門資料，所以唔會提供"
                "數字或文件內容。如需查閱，請聯絡管理員開通權限。")
    return None
permission_refusal = _imp("knowledge", "permission_refusal",
                          _permission_refusal_fallback)
is_exhibition_question = _imp("knowledge", "is_exhibition_question",
                              lambda q: any(k in str(q or "") for k in
                                            ("展覽", "展會", "exhibition", "expo")))
doc_visible_to = _imp("knowledge", "doc_visible_to", _stub_false)
entity_candidates = _imp("knowledge", "entity_candidates", _stub_empty_list)
list_knowledge_entries = _imp("knowledge", "list_knowledge_entries", _stub_empty_list)
entity_index = _imp("knowledge", "entity_index", lambda *a, **k: {})
list_answer = _imp("knowledge", "list_answer", lambda *a, **k: "資料入面搵唔到相關內容。")
is_list_question = _imp("knowledge", "is_list_question", _stub_false)
knowledge_gate = _imp("knowledge", "knowledge_gate", lambda *a, **k: {"action": "direct"})
needs_two_stage = _imp("knowledge", "needs_two_stage",
                       lambda scope, q, c, confidence="medium": confidence == "low" and len(c or []) >= 2)
ask_llm = _imp("llm_qa", "ask_llm", _fb_ask_llm)
build_effective_question = _imp("llm_qa", "build_effective_question", _stub_identity)
build_retry_question = _imp("llm_qa", "build_retry_question", _stub_identity)
build_retrieval_fallback = _imp("llm_qa", "build_retrieval_fallback",
                                _local_retrieval_fallback)
diagnose_llm_config = _imp("llm_qa", "diagnose_llm_config", lambda *a, **k: {})
get_api_key = _imp("llm_qa", "get_api_key", _stub_empty_str)
is_incomplete_answer = _imp("llm_qa", "is_incomplete_answer", _stub_false)
is_retrieval_fallback = _imp("llm_qa", "is_retrieval_fallback", _stub_false)
not_found_message = _imp("llm_qa", "not_found_message", lambda *a, **k: "搵唔到相關資料。")
parse_clarification = _imp("llm_qa", "parse_clarification", _stub_none)
strip_internal_notes = _imp("llm_qa", "strip_internal_notes", None)
clean_source_label = _imp("llm_qa", "clean_source_label", None)
resolve_choice_input = _imp("llm_qa", "resolve_choice_input", _stub_none)
ask_llm_stream = _imp("llm_qa", "ask_llm_stream", _fb_ask_llm_stream)
strip_clarification_marker = _imp("llm_qa", "strip_clarification_marker", _stub_identity)
upload_to_drive = _imp("drive_upload", "upload_to_drive", _stub_none)
drive_configured = _imp("drive_upload", "drive_configured", _stub_false)
clearable_date_input = _imp("date_widgets", "clearable_date_input",
                            lambda label, value=None, **k: st.date_input(label, value=value, **{kk: vv for kk, vv in k.items() if kk in ("key", "min_value", "max_value", "help")}))
strip_date_times = _imp("date_widgets", "strip_date_times", _stub_identity)
csv_download_bytes = _imp("csv_safety", "csv_download_bytes",
                          lambda df, *a, **k: df.to_csv(index=False).encode("utf-8-sig"))
unguard_df = _imp("csv_safety", "unguard_df", _stub_identity)
cookie_from_request = _imp("browser_session", "cookie_from_request", _stub_none)
render_cookie_bridge = _imp("browser_session", "render_cookie_bridge", _stub_none)
render_bridge_v2 = _imp("browser_session", "render_bridge_v2", _stub_none)
_table_column_config = _imp("table_display", "column_config", lambda *a, **k: {})
display_df = _imp("table_display", "display_df", _stub_identity)
ensure_columns = _imp("table_display", "ensure_columns", _stub_identity)
show_table = _imp("table_display", "show_table", lambda df, *a, **k: st.dataframe(df))
batch_merge = _imp("mail_merge", "batch_merge", _stub_none)
filter_orders = _imp("mail_merge", "filter_orders", _stub_identity)
load_orders = _imp("mail_merge", "load_orders", _stub_none)
parse_bulk_orders = _imp("mail_merge", "parse_bulk_orders", _stub_empty_list)
row_to_context = _imp("mail_merge", "row_to_context", lambda *a, **k: {})
validate_orders = _imp("mail_merge", "validate_orders", _stub_empty_list)
append_record = _imp("action_log", "append_record", _stub_none)
count_cell_changes = _imp("action_log", "count_cell_changes", lambda *a, **k: 0)
make_record = _imp("action_log", "make_record", lambda *a, **k: {})
read_records = _imp("action_log", "read_records", _stub_empty_list)
import hashlib
import math
import time as _time
import uuid

import pandas as pd

TX_ID = "Transaction ID"
ATTACHMENT = "Attachment"
NO = "No."
MANAGED_COLS = (NO, TX_ID, ATTACHMENT)

def _safe_num(v):
    """文字/空值/NaN/inf 一律當 0, 避免 balance/金額計算爆 ValueError。"""
    try:
        x = float(str(v if v is not None else "").replace(",", "").replace("HK$", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def _new_id():
    return uuid.uuid4().hex[:12]


def ensure_workbench(df):
    """補齊 No.（最前）/ Transaction ID / Attachment（最後）, ID 唯一, 行號重排。"""
    out = df.loc[:, ~df.columns.duplicated()].copy()
    for col in MANAGED_COLS:
        if col not in out.columns:
            out[col] = ""
    seen = set()
    ids = []
    for value in out[TX_ID].astype(object):
        tx = "" if pd.isna(value) else str(value).strip()
        if not tx or tx in seen:
            tx = _new_id()
        seen.add(tx)
        ids.append(tx)
    out[TX_ID] = ids
    out[ATTACHMENT] = out[ATTACHMENT].fillna("").astype(object)
    cols = [NO, TX_ID] + [c for c in out.columns if c not in MANAGED_COLS] + [ATTACHMENT]
    out = out.replace({"None": "", "nan": "", "NaT": ""})
    out = out[cols]
    out[NO] = range(1, len(out) + 1)
    out = strip_date_times(out)
    # 工作表全部係文字格: 除 No. 外一律 object，表單改已付金額等
    # 字串寫入數字欄唔會 LossySetitemError（新 pandas）。
    for col in out.columns:
        if col != NO and str(out[col].dtype) != "object":
            out[col] = out[col].astype(object)
    return out


def _set_cell(df, pos, col, value):
    """按位置寫一格: 欄唔存在補欄，數字欄先轉 object 先寫字串。"""
    if col not in df.columns:
        df[col] = ""
    if str(df[col].dtype) != "object":
        df[col] = df[col].astype(object)
    df.iloc[pos, df.columns.get_loc(col)] = value


DEFAULT_TRANSFER_STATION = {"名稱": "紅磡中轉站",
    "地址": "紅磡 漆咸道北 (請到達前1小時致電 9493 6341 樂 查詢取貨地點)",
    "電話": "9493 6341", "開放時間": "上午10點30分至下午4點", "備註": ""}


def replace_from_upload(new_df):
    """上載完全取代原有表: 行同欄位全部跟上載檔, 系統有但檔冇嘅欄唔保留
    (No. / Transaction ID / Attachment 三個管理欄除外, 由 ensure_workbench 補)。"""
    new_df = new_df.loc[:, ~new_df.columns.duplicated()]
    order = [c for c in new_df.columns if c not in MANAGED_COLS]
    out = ensure_workbench(new_df.copy())
    return out[[NO, TX_ID] + order + [ATTACHMENT]]


def pad_rows(df, n):
    """用戶揀第 n 行加附件但表未有嗰行: 補空白行到 n（上限防打錯大數）。"""
    out = ensure_workbench(df)
    n = min(int(n), len(out) + 100)
    if len(out) >= n:
        return out
    blank = pd.DataFrame([{c: "" for c in out.columns}] * (n - len(out)))
    return ensure_workbench(pd.concat([out, blank], ignore_index=True))


def file_key(name, content):
    return hashlib.sha256(name.encode("utf-8") + b"\0" + content).hexdigest()


def merge_attachments(existing, new_files):
    """existing/new_files: [(filename, bytes)]; 同名同內容唔重複加。回傳 (merged, added)。"""
    merged = list(existing or [])
    known = {file_key(name, content) for name, content in merged}
    added = 0
    for name, content in new_files or []:
        key = file_key(name, content)
        if key not in known:
            merged.append((name, content))
            known.add(key)
            added += 1
    return merged, added


def attachment_names(files):
    return "; ".join(name for name, _ in files or [])


def duplicate_row(df, idx):
    """複製成行: 新行插喺原行下面, 新 Transaction ID/No., 附件唔跟
    (附件綁 Transaction ID, 跟過去會指向唔存在嘅檔)。CRM Sub 自動新編號。
    回傳 (新表, 新行 index)。其餘欄位原樣複製, 等用戶入去改。"""
    out = ensure_workbench(df)
    if not (0 <= int(idx) < len(out)):
        return out, -1
    new_row = out.iloc[[int(idx)]].copy()
    new_row[TX_ID] = _new_id()
    new_row[ATTACHMENT] = ""
    if "Sub" in out.columns and "客戶名稱" in out.columns:
        _sub = str(new_row.iloc[0].get("Sub") or "").strip()
        _m = re.match(r"^(.*?)_(\d+)$", _sub)
        if _m:
            _base = _m.group(1)
            _used = [int(mm.group(2)) for v in out["Sub"].astype(str)
                     for mm in [re.match(r"^(.*?)_(\d+)$", v.strip())]
                     if mm and mm.group(1) == _base]
            new_row["Sub"] = f"{_base}_{max(_used, default=0) + 1}"
    out = pd.concat([out.iloc[:int(idx) + 1], new_row, out.iloc[int(idx) + 1:]],
                    ignore_index=True)
    return ensure_workbench(out), int(idx) + 1


def sync_editor(old, edited):
    """data_editor 只顯示部分欄嗰陣, 將隱藏欄按 index 駁返, 新增/刪除行都啱。"""
    out = edited.copy()
    for col in old.columns:
        if col not in out.columns:
            out[col] = old[col].reindex(out.index)
    out = out.fillna("")
    _order = [c for c in old.columns if c in out.columns] + [c for c in out.columns if c not in old.columns]
    return ensure_workbench(out[_order])


def append_saved(saved, current):
    """Save-append: 已 save 過嘅 Transaction ID 唔重複入。回傳 (combined, added, skipped)。"""
    current = ensure_workbench(current)
    if saved is None or len(saved) == 0:
        return current.copy(), len(current), 0
    saved = ensure_workbench(saved)
    known = set(saved[TX_ID])
    fresh = current[~current[TX_ID].isin(known)]
    combined = ensure_workbench(pd.concat([saved, fresh], ignore_index=True))
    return combined, len(fresh), len(current) - len(fresh)


def _nonblank_rows(df):
    """剔走完全空白行（No./Transaction ID/Attachment 唔計內容）。"""
    out = ensure_workbench(df)
    content_cols = [c for c in out.columns if c not in MANAGED_COLS]
    if not content_cols:
        return out.iloc[0:0].copy(), len(out)
    mask = out[content_cols].fillna("").astype(str).apply(
        lambda row: any(str(v).strip() not in ("", "nan", "NaT", "None") for v in row), axis=1)
    kept = ensure_workbench(out[mask].reset_index(drop=True))
    return kept, int((~mask).sum())


def save_snapshot(current):
    """儲存此工作頁：已儲存版本 = 而家張表（空白行剔走）。
    回傳 (saved, blank_skipped)。修改、刪除都會反映。"""
    return _nonblank_rows(current)


def upsert_saved(saved, current):
    """加入已儲存紀錄之後：新 Transaction ID 順序加入原本紀錄之後，
    已存在嘅 ID 更新內容（唔再跳過，改完再儲存唔會唔見）。
    唔會刪除已儲存但而家張表冇嘅行（例如再 import 新 bank statement）。
    回傳 (combined, added, updated, blank_skipped)。"""
    current, blank = _nonblank_rows(current)
    if saved is None or len(saved) == 0:
        return current.copy(), len(current), 0, blank
    saved, _ = _nonblank_rows(saved)
    cols = list(saved.columns) + [c for c in current.columns
                                  if c not in saved.columns]
    saved = saved.reindex(columns=cols, fill_value="")
    current = current.reindex(columns=cols, fill_value="")
    pos = {tx: i for i, tx in enumerate(saved[TX_ID])}
    added = updated = 0
    new_rows = []
    for _, row in current.iterrows():
        tx = row[TX_ID]
        if tx in pos:
            i = pos[tx]
            if any(str(saved.at[i, c]) != str(row[c])
                   for c in cols if c != NO):
                for c in cols:
                    if c != NO:
                        saved.at[i, c] = row[c]
                updated += 1
        else:
            new_rows.append(row)
            added += 1
    if new_rows:
        saved = pd.concat([saved, pd.DataFrame(new_rows)],
                          ignore_index=True)
    return ensure_workbench(saved), added, updated, blank

BOX_PRICE = _imp("sales_docs", "BOX_PRICE", 0)
COVER_PRICE = _imp("sales_docs", "COVER_PRICE", 0)
MIRROR_PRICE = _imp("sales_docs", "MIRROR_PRICE", 0)
SIZE_PRICE = _imp("sales_docs", "SIZE_PRICE", {})
STYLE_PRICE = _imp("sales_docs", "STYLE_PRICE", {})
casket_invoice_html = _imp("sales_docs", "casket_invoice_html", _stub_empty_str)
casket_production_html = _imp("sales_docs", "casket_production_html", _stub_empty_str)
casket_total = _imp("sales_docs", "casket_total", lambda *a, **k: 0)
fill_invoice_template = _imp("sales_docs", "fill_invoice_template", _stub_none)
service_delivery_html = _imp("sales_docs", "service_delivery_html", _stub_empty_str)
service_invoice_html = _imp("sales_docs", "service_invoice_html", _stub_empty_str)
workbook_to_pdf = _imp("sales_docs", "workbook_to_pdf", _stub_none)
CRM_COLS = _imp("crm_tools", "CRM_COLS", [])
apply_customer = _imp("crm_tools", "apply_customer", _stub_identity)
customer_options = _imp("crm_tools", "customer_options", _stub_empty_list)

BASE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_EXCEL = os.path.join(BASE, "data", "sample_orders.xlsx")
SAMPLE_TEMPLATE = os.path.join(BASE, "templates", "order_template.docx")
KNOWLEDGE_DOCS_DIR = os.path.join(BASE, "knowledge_docs")

st.set_page_config(page_title="全企工作台 AllDesk", layout="wide")
LANGUAGES = _imp("i18n", "LANGUAGES", {"繁體中文": "zh-Hant"})
STRINGS = _imp("i18n", "STRINGS", {})
_col_title, _col_lang = st.columns([5, 1])
with _col_lang:
    _lang = st.selectbox("Language / 語言", list(LANGUAGES.keys()),
                         key="ui_language", label_visibility="collapsed")
st.session_state.ui_lang = _lang


def T(key):
    return STRINGS.get(key, {}).get(_lang, STRINGS.get(key, {}).get("繁體中文", key))

_LANG_IDX = {"繁體中文": 0, "简体中文": 1, "English": 2, "日本語": 3, "한국어": 4}
_TR = {"銷售工作台":("銷售工作台","销售工作台","Sales Workbench","販売ワークベンチ","판매 워크벤치"),
"其他產品 / 服務":("其他產品 / 服務","其他产品 / 服务","Other Products / Services","その他製品/サービス","기타 제품/서비스"),
"棺材":("棺材","棺材","Caskets","棺","관"),"客戶資料":("客戶資料","客户资料","Customers","顧客情報","고객 정보"),
"月結表":("月結表","月结表","Monthly Statement","月次明細","월별 명세"),"價格表":("價格表","价格表","Price List","価格表","가격표"),
"上載 CSV":("上載 CSV","上传 CSV","Upload CSV","CSVアップロード","CSV 업로드"),
"下載 CSV":("下載 CSV","下载 CSV","Download CSV","CSVダウンロード","CSV 다운로드"),
"新增欄位":("新增欄位","新增栏位","Add Column","列を追加","열 추가"),"欄位名":("欄位名","栏位名","Column Name","列名","열 이름"),
"＋ 加欄":("＋ 加欄","＋ 加栏","＋ Add","＋ 追加","＋ 추가"),"刪除欄位":("刪除欄位","删除栏位","Delete Column","列を削除","열 삭제"),
"刪除欄":("刪除欄","删除栏","Delete","削除","삭제"),"公式欄位":("公式欄位","公式栏位","Formula Column","数式列","수식 열"),
"套用公式":("套用公式","套用公式","Apply Formula","数式を適用","수식 적용"),"顯示欄位":("顯示欄位","显示栏位","Show Columns","表示列","표시 열"),
"訂單資料":("訂單資料","订单资料","Order Details","注文情報","주문 정보"),"公司名":("公司名","公司名","Company","会社名","회사명"),
"人名 / Sub":("人名 / Sub","人名 / Sub","Contact / Sub","担当者 / Sub","담당자 / Sub"),
"填入第幾行":("填入第幾行","填入第几行","Fill Row","行番号","행 번호"),"自動填入":("自動填入","自动填入","Auto Fill","自動入力","자동 입력"),
"儲存":("儲存","保存","Save","保存","저장"),"篩選欄位":("篩選欄位","筛选栏位","Filter Column","フィルター列","필터 열"),
"全部欄位":("全部欄位","全部栏位","All Columns","すべての列","모든 열"),"篩選關鍵字":("篩選關鍵字","筛选关键字","Filter Keyword","フィルターキーワード","필터 키워드"),
"取消篩選":("取消篩選","取消筛选","Clear Filter","フィルター解除","필터 취소"),
"篩選值（可多選）":("篩選值（可多選）","筛选值（可多选）","Filter Values","フィルター値","필터 값"),
"輸入關鍵字篩選":("輸入關鍵字篩選","输入关键字筛选","Type to filter","キーワードで絞り込み","키워드 필터"),
"模式":("模式","模式","Mode","モード","모드"),"修改":("修改","修改","Edit","編集","수정"),"新增":("新增","新增","Add","追加","추가"),
"第幾列":("第幾列","第几行","Row","行","행"),"儲存新增":("儲存新增","保存新增","Save New","新規保存","새로 저장"),
"儲存修改":("儲存修改","保存修改","Save Changes","変更を保存","변경 저장"),
"修改 / 新增一列（垂直填寫）":("修改 / 新增一列（垂直填寫）","修改 / 新增一行（垂直填写）","Edit / Add a Row (Vertical)","行の編集/追加（縦）","행 수정/추가 (세로)"),
"選聯絡人（可多選）":("選聯絡人（可多選）","选联系人（可多选）","Select Contacts","連絡先を選択","연락처 선택"),
"付款狀態":("付款狀態","付款状态","Payment Status","支払い状態","결제 상태"),
"全部":("全部","全部","All","すべて","전체"),"已付款":("已付款","已付款","Paid","支払済み","결제 완료"),
"未付款":("未付款","未付款","Unpaid","未払い","미결제"),"驗證成功後，可使用所有已授權資料夾。":("驗證成功後，可使用所有已授權資料夾。","验证成功后，可使用所有已授权资料夹。","After verification, you can use all authorised folders.","認証後、許可されたフォルダを使用できます。","인증 후 허용된 폴더를 사용할 수 있습니다."),"驗證碼已寄去你 email，10 分鐘內有效。":("驗證碼已寄去你 email，10 分鐘內有效。","验证码已寄去你 email，10 分钟内有效。","Code sent to your email, valid for 10 minutes.","コードをメール送信しました。10分間有効です。","코드를 이메일로 보냈습니다. 10분간 유효합니다."),"內容語言":("內容語言","内容语言","Content Language","コンテンツ言語","콘텐츠 언어"),
"上載銀行月結單 (PDF)":("上載銀行月結單 (PDF)","上传银行月结单 (PDF)","Upload Bank Statement (PDF)","銀行明細アップロード (PDF)","은행 명세서 업로드 (PDF)"),
"生成文件行號":("生成文件行號","生成文件行号","Document Row","書類の行","문서 행"),
"輸入 Invoice No. 轉呢張單":("輸入 Invoice No. 轉呢張單","输入 Invoice No. 转这张单","Enter Invoice No. to generate","Invoice No. を入力","Invoice No. 입력"),
"搵唔到呢張 Invoice":("搵唔到呢張 Invoice","找不到这张 Invoice","Invoice not found","Invoice が見つかりません","Invoice를 찾을 수 없습니다"),
"上載 Invoice Template Excel（上載一次會存起，之後自動用）":("上載 Invoice Template Excel（上載一次會存起，之後自動用）","上传 Invoice Template Excel（上传一次会保存，之后自动用）","Upload Invoice Template Excel (saved for next time)","Invoice Template Excel をアップロード（保存されます）","Invoice Template Excel 업로드 (저장됨)"),
"下載 Excel（跟 template，可改）":("下載 Excel（跟 template，可改）","下载 Excel（跟 template，可改）","Download Excel (template format, editable)","Excel ダウンロード（template 形式）","Excel 다운로드 (template 형식)"),
"下載 PDF（跟 template）":("下載 PDF（跟 template）","下载 PDF（跟 template）","Download PDF (template format)","PDF ダウンロード（template 形式）","PDF 다운로드 (template 형식)"),
"未有 template：上載一次你份 Invoice Template Excel，之後 Excel 同 PDF 都跟嗰個版式出。":("未有 template：上載一次你份 Invoice Template Excel，之後 Excel 同 PDF 都跟嗰個版式出。","未有 template：上传一次你的 Invoice Template Excel，之后 Excel 和 PDF 都跟那个版式出。","No template yet: upload your Invoice Template Excel once; Excel and PDF will follow its layout.","Template がありません：一度アップロードしてください。","Template 없음: 한 번 업로드하세요."),
"已解鎖 60 分鐘":("已解鎖 60 分鐘","已解锁 60 分钟","Unlocked for 60 minutes","60分間ロック解除","60분간 잠금 해제"),
"已登入":("已登入","已登录","Signed in","ログイン中","로그인됨"),
"剩":("剩","剩","remaining","残り","남음"),"分鐘":("分鐘","分钟","minutes","分","분")}
def _tr(k):
    return _TR.get(k,(k,k,k,k,k))[_LANG_IDX.get(_lang,0)]
_DL_NAME = {"CRM":"crm","Sales":"services","Sales棺材":"casket","月結":"monthly","價格表":"pricelist","Finance":"finance","Marketing":"marketing","Procurement":"procurement","HR":"hr","Admin":"admin"}
def _dl_file(d):
    import datetime as _dt
    return f"{_DL_NAME.get(d,'worksheet')}_{_dt.date.today().isoformat()}.csv"


with _col_title:
    st.title(T("title"))


def _legacy_docs_on():
    try:
        legacy_knowledge_enabled = _fn("company_config", "legacy_knowledge_enabled")
        _ls_leg = _fn("access_settings", "load_settings")
        return legacy_knowledge_enabled(_ls_leg())
    except Exception:
        return False


# 新公司未開通: 顯示指引, 唔指向任何人嘅資料夾/文件
try:
    _cae = _fn("company_config", "company_admin_email")
    _sg = _fn("company_config", "SETUP_GUIDE")
    _ls_setup = _fn("access_settings", "load_settings")
    if not _cae() and not any(v.get("admin") for v in _ls_setup().values()):
        st.warning(_sg)
except Exception:
    pass

if "session_token" not in st.session_state:
    st.session_state.session_token = None
    st.session_state.email = None
    # 2026-12-31: session token 搬離 URL, 改存瀏覽器 cookie。
    # 舊 ?s= link 一律唔再接受 (分享 link 唔等於分享登入), 並清走參數。
    if "s" in st.query_params:
        del st.query_params["s"]
    # Refresh 還原: 新 session 由握手 cookie 讀返 token, 驗證
    # (簽名/撤銷/60 分鐘到期) 合格先當已登入。
    _saved = cookie_from_request()
    if _saved:
        _chk = check_session(_saved)
        if _chk.get("ok"):
            st.session_state.session_token = _saved
            st.session_state.email = _chk["email"]

# Cookie bridge (2027-01-02 refresh 登出修復):
# 登入期間每一次 rerun 都重寫 cookie (max-age = token 剩餘秒數,
# 唔延長 60 分鐘)。舊版只喺登入後寫一次: iframe 未載入就
# refresh/rerun 換走元素, JS 永遠唔執行, cookie 冇寫過。
# 登出後每一次 rerun 都重清, 直到再登入; 就算清唔走, token
# 已撤銷, refresh 讀返舊 cookie 都入唔到。
# st.context.cookies 係握手快照, 同一 session 內唔會更新,
# 所以登出後要用 blocked_cookie_token 擋住舊快照自動登入返。
st.session_state.pop("pending_cookie_action", None)
_sess_chk = (check_session(st.session_state.session_token)
             if st.session_state.get("session_token") else {"ok": False})
import time as _time_mod
if _sess_chk.get("ok"):
    st.session_state.email = _sess_chk["email"]
    _exp = int(_time_mod.time()) + max(1, _sess_chk.get("seconds_left", 0))
    # exp 要穩定唔好每 rerun 變 (變會令 component 不停 render):
    _exp = st.session_state.setdefault("_sess_exp", _exp)
    if render_bridge_v2("set", st.session_state.session_token, _exp) is None:
        render_cookie_bridge("set", st.session_state.session_token,
                             max_age=max(1, _sess_chk.get("seconds_left", 0)))
elif st.session_state.get("blocked_cookie_token"):
    st.session_state.pop("_sess_exp", None)
    if render_bridge_v2("clear") is None:
        render_cookie_bridge("clear")
elif not st.session_state.get("session_token"):
    st.session_state.pop("_sess_exp", None)
    # r8: Cloud proxy 過濾 websocket cookie, st.context 讀唔到;
    # v2 component 喺 app page 讀 cookie/localStorage 回傳。
    # 首次 render 回 None (未返), component 返值觸發 rerun 先有 token。
    _cookie_val = render_bridge_v2("read") or cookie_from_request()
    if _cookie_val:
        _chk = check_session(_cookie_val)
        if _chk.get("ok"):
            st.session_state.session_token = _cookie_val
            st.session_state.email = _chk["email"]
            st.rerun()
        elif not st.session_state.get("_cleared_bad_cookie"):
            st.session_state["_cleared_bad_cookie"] = True
            if render_bridge_v2("clear") is None:
                render_cookie_bridge("clear")


ACTION_LOG_PATH = os.path.join(BASE, "action.log.jsonl")


def _current_email():
    try:
        if st.session_state.get("session_token"):
            email = check_session(st.session_state.session_token).get("email")
            if email:
                return email
    except Exception:
        pass
    return st.session_state.get("email") or "未登入"


_AUDIT_FLUSH = {"at": 0.0, "pending": 0}
def _flush_audit_to_drive(force=False):
    """操作紀錄備份去公司 Drive「操作紀錄」工作頁: 讀現有 CSV
    合併本機紀錄去重再寫返, restart/redeploy 後仍喺 Drive。
    節流: 最多每 60 秒或累積 20 筆先 flush, 唔好每下操作都打
    Apps Script 拖慢畫面; Admin 開操作紀錄頁會 force flush。
    失敗唔影響操作本身, 本機檔仍係暫存尾段。回 True=已備份。"""
    try:
        if _demo_mode():
            return False
    except Exception:
        pass
    now = _time.time()
    if not force and _AUDIT_FLUSH["pending"] < 20 \
            and now - _AUDIT_FLUSH["at"] < 60:
        return False
    try:
        from action_log import merge_records, records_from_csv, records_to_csv
        _dr = _drive_worksheet("get_worksheet", "操作紀錄")
        if _dr is None:
            return False
        _merged = merge_records(records_from_csv(_dr.get("csv") or ""),
                                read_records(ACTION_LOG_PATH, limit=0))
        _sv = _drive_worksheet("save_worksheet", "操作紀錄",
                               records_to_csv(_merged))
        if _sv and _sv.get("ok"):
            _AUDIT_FLUSH.update(at=now, pending=0)
            return True
    except Exception:
        pass
    return False


def _log_action(action, detail="", email=None):
    """記錄邊個做咗咩: 本機即寫 + 定期備份 Drive 永久保存。"""
    try:
        _rec = append_record(ACTION_LOG_PATH,
                             make_record(email or _current_email(), action, detail))
        _AUDIT_FLUSH["pending"] += 1
        _flush_audit_to_drive()
        return _rec
    except Exception:
        return None


def _do_logout():
    """登出: 撤銷 token (即刻失效) + 擋握手舊 cookie + 清 cookie。
    Sidebar 同登入頁共用, 唔好兩份邏輯。"""
    _log_action("登出")
    for _dk in ("_desired_page", "_desired_dept", "_desired_fin",
                "_was_expired"):
        st.session_state.pop(_dk, None)
    if st.session_state.get("session_token"):
        st.session_state["blocked_cookie_token"] = st.session_state.session_token
        logout(st.session_state.session_token)
    st.session_state.session_token = None
    st.session_state.email = None
    st.rerun()


# 登入狀態全頁顯示: sidebar (email + 剩餘分鐘 + 登出掣) 同
# 頁頂一行 (sidebar 收埋嗰陣都見到)。呢度喺所有頁面 render
# 之前行, 所以邊一頁都見到; 剩餘分鐘向上取整, 登入嗰刻顯示 60。
if _sess_chk.get("ok"):
    _remain_min = max(1, (_sess_chk.get("seconds_left", 0) + 59) // 60)
    _sess_line = (f"{_tr('已登入')}: {_sess_chk['email']} · "
                  f"{_tr('剩')} {_remain_min} {_tr('分鐘')}")
    st.caption("🔐 " + _sess_line)
    with st.sidebar:
        st.success(_sess_line)
        if st.button(T("logout"), key="sidebar_logout",
                     use_container_width=True):
            _do_logout()
        st.divider()
elif st.session_state.get("session_token"):
    st.caption("🔐 " + _tr("已登入") + ": " +
               (st.session_state.get("email") or "") + " · 已過期，請重新登入")
    with st.sidebar:
        st.warning("登入已過期，請去登入頁重新驗證。")
        if st.button(T("logout"), key="sidebar_logout_expired",
                     use_container_width=True):
            _do_logout()
        st.divider()

def ensure_seed_knowledge():
    """AllDesk."""
    if st.session_state.get("seeded_knowledge"):
        return
    st.session_state.seeded_knowledge = True
    # repo knowledge_docs/ 係 Eric 個人文件, 只入 Eric app;
    # 新公司文件由自己 Drive 經 fetch_knowledge_from_drive 嚟。
    try:
        legacy_knowledge_enabled = _fn("company_config", "legacy_knowledge_enabled")
        _ls_gate = _fn("access_settings", "load_settings")
        if not legacy_knowledge_enabled(_ls_gate()):
            return
    except Exception:
        return
    try:
        if not os.path.isdir(KNOWLEDGE_DOCS_DIR):
            return
        existing = {}
        if os.path.exists(DB_PATH):
            conn = sqlite3.connect(DB_PATH)
            try:
                existing = {r[0]: r[1] for r in conn.execute("SELECT doc_name, source FROM docs")}
            except Exception:
                existing = {}
            finally:
                conn.close()
        import hashlib
        for fname in sorted(os.listdir(KNOWLEDGE_DOCS_DIR)):
            if not fname.endswith(".txt") or "TEST-R23-DOC" in fname \
                    or "TEST-" in fname.upper():
                continue
            fpath = os.path.join(KNOWLEDGE_DOCS_DIR, fname)
            with open(fpath, encoding="utf-8") as f:
                content = f.read()
            try:
                from knowledge import is_code_doc as _icd_seed
                if _icd_seed(fname):
                    continue
            except Exception:
                pass
            digest = "seed:" + hashlib.md5(content.encode("utf-8")).hexdigest()
            if existing.get(fname) == digest:
                continue
            index_text(fname, content, level="Shared", source=digest)
    except Exception:
        pass


@st.cache_data(ttl=600)
def fetch_knowledge_from_drive():
    """AllDesk."""
    try:
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token:
            return False
        r = _rq.post(url, json={"token": token, "action": "get_knowledge"}, timeout=60)
        files = (r.json() or {}).get("files") or {}
        os.makedirs(KNOWLEDGE_DOCS_DIR, exist_ok=True)
        for name, text in files.items():
            if "TEST-R23-DOC" in name or "TEST-" in name.upper():
                try:
                    os.remove(os.path.join(KNOWLEDGE_DOCS_DIR, name))
                except OSError:
                    pass
                continue
            if name.endswith(".txt") and "/" not in name:
                with open(os.path.join(KNOWLEDGE_DOCS_DIR, name), "w", encoding="utf-8") as f:
                    f.write(text)
        return bool(files)
    except Exception:
        return False


def _demo_mode():
    """示範模式: 未登入先有效; 一登入真帳戶即刻唔再係 demo。"""
    return bool(st.session_state.get("demo_mode")) and not st.session_state.get("session_token")

# Drive worksheet 讀取快取 (process-wide, 3 分鐘): Streamlit 每次撳掣/揀行
# 都全頁 rerun, 所有分頁一齊重行; 冇快取的話 Admin 問題報告、訂單表等
# 每下都打一次 Apps Script (幾秒), 成頁灰住等。儲存即更新快取, 唔會讀舊。
_WS_CACHE = {}
_WS_TTL = 300  # 同 session 表 5 分鐘失效一致, 跨用戶最多 5 分鐘見新數
_WS_VERSION = {}  # 表名 -> 版本號, save 即 bump, session 比對失效
_WS_SAVED_AT = {}

def _bump_ws_version(name, own_save=False):
    """AllDesk."""
    _WS_VERSION[name] = _WS_VERSION.get(name, 0) + 1
    _WS_SAVED_AT[name] = _time.time()
    # 訂單/收款一改（開單/改單/刪單/新增或刪除收款/待確認配對），
    # process-wide 查詢答案快取一齊清: 版本鍵只綁今次載入嘅表組，
    # 範圍外/未載入嘅相依表（收款紀錄/訂單明細）改咗都唔可以答舊數。
    if name in ("Sales", "Sales棺材", "收款紀錄", "訂單明細",
                "待確認收款", "Finance"):
        try:
            _fn("aggregate_tools", "agg_cache_clear")()
        except Exception:
            pass
    try:
        for _ck in ("ai_answer_cache", "_ai_fallback_cache"):
            st.session_state.pop(_ck, None)
        if own_save:
            st.session_state[f"_dept_ver_{name}"] = _WS_VERSION[name]
            st.session_state[f"_dept_ts_{name}"] = _time.time()
    except Exception:
        pass


def _drive_worksheet(action, name, csv_text=None):
    if _demo_mode():
        from demo_data import demo_worksheet
        _store = st.session_state.setdefault("demo_store", {})
        _res = demo_worksheet(action, name, store=_store, csv_text=csv_text)
        if action == "save_worksheet":
            # 示範沙盒開新單都要 bump 版本, 否則查詢快取鍵不變,
            # 未付總數會繼續答舊數。
            _bump_ws_version(name, own_save=True)
        return _res
    if action == "get_worksheet":
        _hit = _WS_CACHE.get(name)
        if _hit and _time.time() - _hit[0] < _WS_TTL:
            return dict(_hit[1])
    try:
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token:
            if action == "save_worksheet":
                _bump_ws_version(name, own_save=True)
            return None
        payload={"token":token,"action":action,"name":name}
        if csv_text is not None: payload["csv"]=csv_text
        r=_rq.post(url,json=payload,timeout=60)
        _res = r.json()
        if action == "get_worksheet" and isinstance(_res, dict):
            _old = _WS_CACHE.get(name)
            if _old and (_old[1].get("csv") or "") != (_res.get("csv") or ""):
                _bump_ws_version(name)  # 外部改咗表, 舊答案快取失效
            _WS_CACHE[name] = (_time.time(), dict(_res))
        elif action == "save_worksheet":
            if isinstance(_res, dict) and _res.get("ok"):
                _WS_CACHE[name] = (_time.time(), {"ok": True, "csv": csv_text or ""})
            # 儲存成功與否都要 bump: session 表已經係新內容,
            # 快取鍵唔變就會答返儲存前嘅舊數。
            _bump_ws_version(name, own_save=True)
        return _res
    except Exception:
        if action == "save_worksheet":
            _bump_ws_version(name, own_save=True)
        return None

_TPL_CACHE = {}
def _drive_template(action, dept, content_b64=None):
    if _demo_mode():
        return {"ok": False, "demo": True}
    # template 每次 rerun 都去 Drive 拎係成頁灰住主因之一: get 快取 10 分鐘,
    # save 即更新快取, 唔會用舊 template。
    if action == "get_template":
        _hit = _TPL_CACHE.get(dept)
        if _hit and _time.time() - _hit[0] < 600:
            return dict(_hit[1]) if isinstance(_hit[1], dict) else _hit[1]
    try:
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token: return None
        payload = {"token": token, "action": action, "name": dept}
        if content_b64 is not None: payload["content_b64"] = content_b64
        r = _rq.post(url, json=payload, timeout=60)
        _res = r.json()
        if action == "get_template" and isinstance(_res, dict):
            _TPL_CACHE[dept] = (_time.time(), dict(_res))
        elif action == "save_template":
            _TPL_CACHE.pop(dept, None)
        return _res
    except Exception:
        return None

def _drive_attachment(action, dept, tx_id, **kw):
    if _demo_mode():
        return {"ok": False, "demo": True, "files": []}
    try:
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token: return None
        payload = {"token": token, "action": action, "dept": dept, "tx_id": str(tx_id)}
        payload.update(kw)
        return _rq.post(url, json=payload, timeout=60).json()
    except Exception:
        return None

def _load_problem_reports():
    """由 Drive 拎問題報告。回傳 (rows, ok): ok=False 代表拎唔到, 唔好覆寫。"""
    from problem_reports import normalize_rows as _pr_norm
    _dr = _drive_worksheet("get_worksheet", "問題報告")
    if _dr is None:
        return [], False
    if _dr.get("csv"):
        import io as _io_pr
        try:
            return _pr_norm(pd.read_csv(_io_pr.StringIO(_dr["csv"]),
                                        dtype=str).fillna("").to_dict("records")), True
        except Exception:
            return [], False
    # Drive 回應咗但未有檔案 = 未有報告, 可以由空開始
    return [], bool(_dr.get("ok", True))


def _save_problem_reports(rows):
    from problem_reports import COLUMNS as _pr_cols, normalize_rows as _pr_norm
    _sv = _drive_worksheet("save_worksheet", "問題報告",
                           pd.DataFrame(_pr_norm(rows), columns=_pr_cols).to_csv(index=False))
    return bool(_sv and _sv.get("ok"))


def load_dept_df(dept):
    """拎某部門工作頁 DataFrame: session 有用 session, 冇就由 Drive 載入。"""
    key = f"dept_{dept}"
    if key in st.session_state:
        _age = _time.time() - st.session_state.get(f"_dept_ts_{dept}", 0)
        _ver_ok = st.session_state.get(f"_dept_ver_{dept}", -1) == _WS_VERSION.get(dept, 0)
        if _age < 300 and _ver_ok:
            return st.session_state[key]
        # 版本變咗或者超過5分鐘: 失效, 重新由 Drive/process快取載入
        st.session_state.pop(key, None)
    drive = _drive_worksheet("get_worksheet", dept)
    if drive and drive.get("csv"):
        import io as _io_ld
        st.session_state[key] = ensure_workbench(
            pd.read_csv(_io_ld.StringIO(drive["csv"]), dtype=str).fillna(""))
    else:
        st.session_state[key] = ensure_workbench(pd.DataFrame([{}]))
    st.session_state[f"_dept_ts_{dept}"] = _time.time()
    st.session_state[f"_dept_ver_{dept}"] = _WS_VERSION.get(dept, 0)
    return st.session_state[key]


def order_dfs():
    return {d: load_dept_df(d) for d in ("Sales", "Sales棺材")}


def receipts_df():
    RECEIPT_COLS = _fn("payment_tools", "RECEIPT_COLS")
    df = load_dept_df("收款紀錄")
    for c in RECEIPT_COLS:
        if c not in df.columns:
            df[c] = ""
    return df


def save_receipts(df):
    st.session_state["dept_收款紀錄"] = ensure_workbench(df)
    return _drive_worksheet("save_worksheet", "收款紀錄",
                            st.session_state["dept_收款紀錄"].to_csv(index=False))


def lines_df():
    LINE_COLS = _fn("order_lines", "LINE_COLS")
    df = load_dept_df("訂單明細")
    for c in LINE_COLS:
        if c not in df.columns:
            df[c] = ""
    return df


def save_lines(df):
    st.session_state["dept_訂單明細"] = ensure_workbench(df)
    return _drive_worksheet("save_worksheet", "訂單明細",
                            st.session_state["dept_訂單明細"].to_csv(index=False))


def replace_order_lines(order, lines, source="手動輸入"):
    """呢張單嘅明細整批取代 (舊單遷移/修改都行呢度), 其他單唔郁。"""
    line_rows_for_table = _fn("order_lines", "line_rows_for_table")
    tx = str(order.get(TX_ID) or "").strip()
    df = lines_df().copy()
    if tx and "訂單Transaction ID" in df.columns:
        df = df[df["訂單Transaction ID"].astype(str).str.strip() != tx]
    new_rows = line_rows_for_table(order, lines, source)
    if new_rows is None:
        # 混版缺 order_lines: 唔好用空明細覆寫舊明細, 原封不動
        st.warning(_version_warning() or "版本不一致，訂單明細未儲存。")
        return False
    if new_rows:
        df = pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True)
    return save_lines(df)


def delete_order_lines(tx):
    df = lines_df().copy()
    if "訂單Transaction ID" in df.columns:
        df = df[df["訂單Transaction ID"].astype(str).str.strip() != str(tx).strip()]
    return save_lines(df)


def append_receipts(new_rows):
    """每筆收款獨立一行入收款紀錄表; 舊 Paid Amount 未有明細先遷移一筆。"""
    df = receipts_df().copy()
    for r in new_rows:
        df.loc[len(df)] = {c: r.get(c, "") for c in df.columns}
    save_receipts(df)
    return df


def sync_order_payment(dept, idx_list, invoice):
    """按收款明細累計更新訂單快取: Paid Amount=累計, Paid date=最新, Status 推導。"""
    payment_state = _fn("payment_tools", "payment_state")
    receipts_by_invoice = _fn("payment_tools", "receipts_by_invoice")
    df = load_dept_df(dept)
    rmap = receipts_by_invoice(receipts_df().to_dict("records"))
    total_amt = 0.0
    for idx in idx_list:
        order_amount = _fn("payment_tools", "order_amount")
        total_amt += order_amount(df.loc[idx].to_dict())
    first = df.loc[idx_list[0]].to_dict() if idx_list else {}
    stt = payment_state({**first, "Amt": total_amt, "Invoice No.": invoice}, rmap)
    for pos, idx in enumerate(idx_list):
        _pos = df.index.get_loc(idx)
        for col, val in (("Status", stt["status"]), ("Paid", stt["status"]),
                         ("狀態", stt["status"]),
                         ("Paid date", stt["latest_date"]),
                         ("付款日期", stt["latest_date"])):
            if col in df.columns:
                _set_cell(df, _pos, col, val)
        for col in ("Paid Amount", "付款金額", "已收金額"):
            if col in df.columns:
                _set_cell(df, _pos, col,
                          f"{stt['paid']:,.2f}" if pos == 0 and stt["paid"] else "")
    st.session_state[f"dept_{dept}"] = ensure_workbench(df)
    _drive_worksheet("save_worksheet", dept,
                     st.session_state[f"dept_{dept}"].to_csv(index=False))
    return stt


def mark_invoices_paid(invoice_text, total, currency, paid_date, method=""):
    """一筆銀行金額分攤去多張 invoice: 每張加一筆收款紀錄 (獨立金額+日期),
    累計對 invoice; 未收清 = 部分付款, 剩餘自動計。分攤按剩餘金額比例。"""
    allocate_amount = _fn("finance_tools", "allocate_amount")
    invoice_info = _fn("finance_tools", "invoice_info")
    split_invoice_nos = _fn("finance_tools", "split_invoice_nos")
    payment_state = _fn("payment_tools", "payment_state")
    receipts_by_invoice = _fn("payment_tools", "receipts_by_invoice")
    dfs = order_dfs()
    existing = receipts_df().to_dict("records")
    infos, missing = [], []
    for inv in split_invoice_nos(invoice_text):
        info = invoice_info(dfs, inv, existing)
        (infos.append(info) if info else missing.append(inv))
    alloc = allocate_amount(total, infos)
    # 舊數據遷移: 已有累計但未有明細, 先補一筆舊收款, 之後累計唔重複
    migrate = []
    rmap = receipts_by_invoice(existing)
    for info in infos:
        if info["invoice"] not in rmap and info["paid"]:
            _row = info["rows"][0] if info["rows"] else {}
            migrate.append({"Invoice No.": info["invoice"], "Customer": info["customer"],
                            "收款日期": str(_row.get("Paid date") or _row.get("付款日期") or "")[:10],
                            "收款金額": f"{info['paid']:,.2f}", "貨幣": currency,
                            "付款方法": "", "來源": "舊紀錄遷移", "備註": ""})
    if migrate:
        append_receipts(migrate)
    new_rows = [{"Invoice No.": info["invoice"], "Customer": info["customer"],
                 "收款日期": str(paid_date or "")[:10],
                 "收款金額": f"{amt:,.2f}", "貨幣": currency,
                 "付款方法": method, "來源": "Finance配對", "備註": ""}
                for info, amt in zip(infos, alloc) if amt]
    if new_rows:
        append_receipts(new_rows)
    detail = []
    for info, amt in zip(infos, alloc):
        stt = sync_order_payment(info["dept"], info["index"], info["invoice"])
        df = load_dept_df(info["dept"])
        _proj = ""
        for _idx in info["index"]:
            _proj = str(df.at[_idx, "項目名稱"] or "").strip() if "項目名稱" in df.columns else ""
            if _proj: break
        detail.append({"Invoice No.": info["invoice"], "客戶": info["customer"],
                       "項目名稱": _proj, "訂單金額": info["amount"],
                       "今筆收款": amt, "累計已收": stt["paid"],
                       "剩餘": stt["remaining"], "狀態": stt["status"],
                       "貨幣": currency})
    for inv in missing:
        detail.append({"Invoice No.": inv, "客戶": "（搵唔到訂單）",
                       "訂單金額": "", "今筆收款": "", "累計已收": "",
                       "剩餘": "", "狀態": "", "貨幣": currency})
    return detail


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_page_image(name):
    try:
        import base64 as _b64
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token:
            return None
        for _try in range(3):
            try:
                r = _rq.post(url, json={"token": token, "action": "get_page_image", "name": name}, timeout=90)
                data = (r.json() or {}).get("data")
                if data:
                    return _b64.b64decode(data)
            except Exception:
                continue
        return None
    except Exception:
        return None


def show_cited_page_images(answer, results=None, q=""):
    """答案引用邊頁, 就顯示嗰頁 PDF 圖。"""
    seen = []
    try:
        docs = [f[:-4] for f in os.listdir(KNOWLEDGE_DOCS_DIR) if f.endswith(".txt")]
    except Exception:
        docs = []
    bases = sorted({re.sub(r"(_Summary|_Screenshot_Supplement)$", "", d) for d in docs},
                   key=len, reverse=True)
    text = re.sub(r"(?<=[A-Za-z0-9])-(?=[A-Za-z0-9])", "_", answer or "")
    for base in bases:
        for m in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(base) + r"[^】\n]{0,60}?(?:第\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*頁|pages?\s*(\d+)(?:\s*[-–]\s*(\d+))?)", text, flags=re.I):
            p1 = m.group(1) or m.group(3)
            p2 = m.group(2) or m.group(4)
            for p in range(int(p1), int(p2 or p1) + 1):
                name = f"{base}_p{p}.png"
                if name not in seen:
                    seen.append(name)
    # 答案任何位置寫咗「第10-11頁」+ 提到文件, 就出嗰幾頁
    if not seen:
        mentioned_bases = [b for b in bases if b in text]
        for pm in re.finditer(r"第\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*頁", text):
            for base in mentioned_bases[:1]:
                for p in range(int(pm.group(1)), int(pm.group(2) or pm.group(1)) + 1):
                    name = f"{base}_p{p}.png"
                    if name not in seen:
                        seen.append(name)
    # 答案冇引用頁數嗰陣, 只喺答案講緊嘅文件入面搵同答案內容對得上嘅頁;
    # 唔再估: 以前 fallback 會拎搜尋結果第一份文件嘅第一個「第N頁」,
    # 問 show date 揀完 IFA 就出咗廢物管理第4頁嗰種錯圖。
    # 答案講搵唔到嗰陣唔出圖。
    _not_found = any(k in (answer or "").lower() for k in
                     ("搵唔到", "找不到", "not found", "could not find"))
    if q and not seen and not _not_found:
        from knowledge import to_simp
        terms = [to_simp(q[i:i+2]) for i in range(len(q) - 1)
                 if q[i:i+2].strip() and not q[i:i+2].isascii()]
        terms += [w.lower() for w in re.findall(r"[A-Za-z]{3,}", q)
                  if w.lower() not in ("the", "show", "date", "what", "when")]
        # 答案入面嘅日期/數字要喺嗰頁出現, 先算對得上
        facts = re.findall(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日|"
                           r"\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|"
                           r"July|August|September|October|November|December)",
                           answer or "", flags=re.I)
        mentioned = [d for d in docs if d in text or re.sub(r"(_Summary|_Screenshot_Supplement)$", "", d) in text]
        scored = []
        for fname in mentioned:
            if not (fname.endswith("_Screenshot_Supplement") or fname.endswith("_Summary")):
                continue
            base = re.sub(r"(_Summary|_Screenshot_Supplement)$", "", fname)
            try:
                content = open(os.path.join(KNOWLEDGE_DOCS_DIR, fname + ".txt"), encoding="utf-8").read()
            except Exception:
                continue
            marks = list(re.finditer(r"第\s*(\d+)\s*頁", content))
            for i2, m in enumerate(marks):
                end = marks[i2 + 1].start() if i2 + 1 < len(marks) else len(content)
                section_raw = content[m.start():end]
                section = to_simp(section_raw)
                if facts and not any(f.replace(" ", "") in section_raw.replace(" ", "")
                                     for f in facts):
                    continue
                heading = to_simp(content[m.start():m.start() + 120])
                score = sum(section.lower().count(t) for t in terms) + 5 * sum(heading.lower().count(t) for t in terms)
                if score >= 2:
                    scored.append((score, base, int(m.group(1))))
        scored.sort(reverse=True)
        for score, base, page in scored[:2]:
            name = f"{base}_p{page}.png"
            if name not in seen:
                seen.append(name)
    seen = seen[:4]
    for name in seen[:6]:
        img = None
        for _try in range(3):
            img = fetch_page_image(name.replace(".png", ".jpg")) or fetch_page_image(name)
            if img:
                break
        if img:
            st.image(img, caption=name.rsplit("_p", 1)[0].replace("_", " ") + " 第" + name.rsplit("_p", 1)[1].replace(".png", "") + "頁")
        else:
            st.caption("（" + name.rsplit("_p", 1)[0].replace("_", " ") + " 第" + name.rsplit("_p", 1)[1].replace(".png", "") + "頁圖載入失敗, 再問一次）")


fetch_knowledge_from_drive()
ensure_seed_knowledge()
try:
    from knowledge import purge_test_knowledge_docs as _purge_test
    _purge_test(DB_PATH)
except Exception:
    pass

def granted_folders():
    """AllDesk."""
    if not st.session_state.get("session_token"):
        return []
    chk = check_session(st.session_state.session_token)
    if not chk.get("ok"):
        return []
    # 用最新設定, 唔好用登入嗰陣嘅快照: Admin 啱啱俾/收權要即刻生效
    try:
        folders_for = _fn("access_settings", "folders_for")
        live = folders_for(chk["email"])
    except Exception:
        live = chk.get("folders", [])
    return [f for f in live if f.startswith("confidential/")]


def allowed_levels():
    if _demo_mode():
        return ["示範數據"]
    # 逐 folder 過濾: 冇 whatsapp 權嘅人, 就算解鎖咗 orders 都搜尋唔到 whatsapp
    return ["Shared"] + granted_folders()


def is_unlocked(folder=None):
    if not st.session_state.get("session_token"):
        return False
    return check_session(st.session_state.session_token, folder).get("ok", False)


@st.cache_data(ttl=600)
def fetch_confidential_knowledge(folder):
    """AllDesk."""
    try:
        import requests as _rq
        from drive_upload import _secret
        url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
        if not url or not token:
            return {}
        r = _rq.post(url, json={"token": token,
                                "action": "get_confidential_knowledge",
                                "folder": folder}, timeout=60)
        files = (r.json() or {}).get("files") or {}
        return {n: t for n, t in files.items()
                if isinstance(t, str) and "/" not in n}
    except Exception:
        return {}


def confidential_contexts():
    if _demo_mode():
        return []
    contexts = []
    for folder in granted_folders():
        for name, text in sorted(fetch_confidential_knowledge(folder).items()):
            try:
                from knowledge import (is_code_doc as _icd,
                                       is_test_doc as _itd,
                                       strip_code_comments as _scc,
                                       strip_test_content as _stc)
                if _icd(name) or _itd(name):
                    continue
                text = _stc(_scc(text))
            except Exception:
                if name.lower().endswith((".py", ".js", ".ts", ".java", ".gs")):
                    continue
            if not text:
                continue
            label = name
            text = text[:min(len(text), 120000)]
            _parts = [text[i:i + 12000]
                      for i in range(0, len(text), 12000)] or [""]
            for _part in _parts:
                contexts.append({"doc": label, "text": _part,
                                 "folder": folder, "source": folder,
                                 "level": folder})
    return contexts


INDEX_FILE = os.path.join(BASE, "knowledge_docs", "2nd_Brain_Master_Index.txt")
FULL_FILE = os.path.join(BASE, "knowledge_docs", "2nd_Brain_Master_Full.txt")
TRAINING_FILE = os.path.join(BASE, "knowledge_docs", "Raw_Space_Contractor_Training.txt")


def search_index_entries(q):
    """AllDesk."""
    entries = all_index_entries()
    if not entries:
        return []
    ql = (q or "").lower()
    latin = [t for t in re.findall(r"[a-z0-9@._-]+", ql) if len(t) > 1]
    terms = latin + re.findall(r"[\u4e00-\u9fff]", ql)
    scored = []
    for e in entries:
        el = e.lower()
        # 英文詞要全部對中先算 (例如 jenny + email), 唔係淨係對中 email 嗰啲
        # 無關條目會排晒出嚟; 冇一條全中先退返去對中任何一個
        latin_hits = sum(1 for t in latin if t in el)
        score = sum(el.count(t) * (3 if len(t) > 1 else 1) for t in terms)
        if score > 0:
            scored.append({"entry": e, "score": score, "latin_hits": latin_hits})
    if latin:
        full = [s for s in scored if s["latin_hits"] == len(latin)]
        if full:
            scored = full
    scored.sort(key=lambda x: x["score"], reverse=True)
    if not scored:
        return []
    # 顯示所有對中英文關鍵詞嘅條目 (最多 8 條), 唔好淨係第一名;
    # 冇英文詞嗰陣先用分數門檻隔走太弱嘅
    if latin:
        return scored[:8]
    top = scored[0]["score"]
    return [s for s in scored[:8] if s["score"] >= top * 0.4]




@st.cache_data(ttl=600)
def all_index_entries():
    try:
        legacy_knowledge_enabled = _fn("company_config", "legacy_knowledge_enabled")
        _ls_idx = _fn("access_settings", "load_settings")
        if not legacy_knowledge_enabled(_ls_idx()):
            return []
    except Exception:
        return []
    if not os.path.exists(INDEX_FILE):
        return []
    with open(INDEX_FILE, encoding="utf-8") as f:
        _entries = [e.strip() for e in f.read().split("=" * 40)
                    if e.strip()]
    try:
        from knowledge import is_test_content as _itc_idx, \
            strip_test_content as _stc_idx
        _entries = [_stc_idx(e) for e in _entries
                    if not _itc_idx((e.splitlines() or [""])[0], e)]
        _entries = [e for e in _entries if e.strip()]
    except Exception:
        pass
    return _entries


def format_index_entry(entry):
    """AllDesk."""
    lines = [ln.strip() for ln in entry.splitlines() if ln.strip()]
    if not lines:
        return entry
    title = lines[0]
    rest = " ".join(lines[1:])
    fields = re.findall(r"【([^】]+)】\s*([^【]*)", rest)
    out = [f"**{title}**"]
    seen = set()
    for label, value in fields:
        value = value.strip()
        if not value or label in seen:
            continue
        seen.add(label)
        if "Summary" in label and "待補" in value:
            continue
        out.append(f"- {label}：{value}")
    if len(out) == 1 and rest:
        out.append(rest[:300])
    return "\n".join(out)


@st.cache_data(ttl=600)
def _all_full_entries():
    try:
        legacy_knowledge_enabled = _fn("company_config", "legacy_knowledge_enabled")
        _ls_full = _fn("access_settings", "load_settings")
        if not legacy_knowledge_enabled(_ls_full()):
            return []
    except Exception:
        return []
    if not os.path.exists(FULL_FILE):
        return []
    with open(FULL_FILE, encoding="utf-8") as f:
        _full = [e.strip() for e in f.read().split("=" * 40) if e.strip()]
    try:
        from knowledge import is_test_content as _itc_full, \
            strip_test_content as _stc_full
        _full = [_stc_full(e) for e in _full
                 if not _itc_full((e.splitlines() or [""])[0], e)]
        _full = [e for e in _full if e.strip()]
    except Exception:
        pass
    return _full


def get_detail_for_entry(entry_text):
    """AllDesk."""
    if "Raw Space Contractor Training" in entry_text and os.path.exists(TRAINING_FILE):
        with open(TRAINING_FILE, encoding="utf-8") as f:
            return f.read()[:3000] + "\n\n…（詳細內容在 Drive 原件，呢度先顯示頭 3000 字）"
    if os.path.exists(FULL_FILE):
        title = entry_text.splitlines()[0].strip() if entry_text.strip() else ""
        full_entries = _all_full_entries()
        for e in full_entries:
            if title and title in e:
                return e
        # 標題對唔上就用主旨再搵
        m = re.search(r"【主旨】\s*([^【]+)", entry_text)
        if m:
            subj = m.group(1).strip()[:40]
            for e in full_entries:
                if subj and subj in e:
                    return e
    return "全文檔未同步到，稍後再試。"


def search_orders_for_query(q):
    """AllDesk."""
    if "orders_df" in st.session_state and not st.session_state.orders_df.empty:
        df = st.session_state.orders_df
    elif not os.path.exists(SAMPLE_EXCEL):
        return pd.DataFrame()
    else:
        try:
            df = load_orders(SAMPLE_EXCEL)
        except Exception:
            return pd.DataFrame()
    m = re.search(r"ORD[-\s]?\d+", q, re.IGNORECASE)
    if m:
        order_no = re.sub(r"\s+", "", m.group(0)).upper()
        return filter_orders(df, order_no=order_no)
    # 齋打數字都得, 例如 "1001" 當 ORD-1001 (中文前後都認到, 唔用 \b)
    m2 = re.search(r"(?<!\d)(\d{4,})(?!\d)", q)
    if m2:
        hits = filter_orders(df, order_no=f"ORD-{m2.group(1)}")
        if not hits.empty:
            return hits
    for col in ("客戶名稱", "Email"):
        if col in df.columns:
            for val in df[col].dropna().astype(str).unique():
                if val and len(val) >= 2 and val in q:
                    return filter_orders(df, **{"customer": val} if col == "客戶名稱" else {"email": val})
    return pd.DataFrame()


# 出處顯示名: 索引用嘅係 .txt 抽取版, 但俾用戶睇要寫返原文件名
DOC_DISPLAY_NAMES = {
    "Raw_Space_Contractor_Training.txt": "[DONE] Raw Space Contractor Training - HK Fall 2026 (PDF)",
    "Raw_Space_Screenshot_Supplement.txt": "[DONE] Raw Space Contractor Training - HK Fall 2026 (PDF 截圖頁補充)",
    "2nd_Brain_Master_Index.txt": "2nd_Brain_Master (Google Doc 索引)",
    "2nd_Brain_Master_Full.txt": "2nd_Brain_Master (Google Doc 全文)",
}


def doc_display_name(doc):
    _name = DOC_DISPLAY_NAMES.get(
        doc, doc[:-4] if str(doc).endswith(".txt") else doc)
    return _clean_source_label(_name)

def _is_admin_unlocked():
    if not st.session_state.get("session_token"):
        return False
    chk = check_session(st.session_state.session_token)
    if not chk.get("ok"):
        return False
    try:
        is_admin = _fn("access_settings", "is_admin")
        return is_admin(chk["email"])
    except Exception:
        return False



def _attachment_downloads(dept, row, key_prefix):
    """顯示該行附件下載掣; 檔案內容喺今次 session 先有, 冇就講明只有檔名紀錄。"""
    import streamlit as _st
    _names = str(row.get(ATTACHMENT, "") or "").strip()
    if not _names:
        _st.caption("附件：無")
        return
    _store = _st.session_state.get(f"attachments_{dept}", {})
    _files = _store.get(str(row.get(TX_ID, "") or ""), [])
    if not _files and _demo_mode():
        from demo_data import demo_attachments
        _files = demo_attachments(str(row.get(TX_ID, "") or ""))
    _cache_key = f"att_cache_{dept}_{row.get(TX_ID,'')}"
    if not _files and _cache_key in _st.session_state:
        _files = _st.session_state[_cache_key]
    if not _files and _cache_key not in _st.session_state:
        # 懶載入: 揀行即刻去 Drive 拎附件內容會拖慢成頁; 撳掣先拎
        if not _st.button(f"📎 載入附件（{_names}）", key=f"{key_prefix}_loadatt"):
            return
        _lst = _drive_attachment("list_tx_attachments", dept, row.get(TX_ID, ""))
        if _lst and _lst.get("ok"):
            for _f in _lst.get("files", []):
                _got = _drive_attachment("get_tx_attachment", dept, row.get(TX_ID, ""), id=_f["id"])
                if _got and _got.get("ok"):
                    import base64 as _b64
                    _files.append((_got.get("name") or _f["name"], _b64.b64decode(_got["content_b64"])))
    _st.session_state[_cache_key] = _files
    # 同名同內容只顯示一份 (舊重複上載唔好刷屏)
    _seen=set(); _uniq=[]
    for _fn,_fb in _files:
        _k=file_key(_fn,_fb)
        if _k in _seen: continue
        _seen.add(_k); _uniq.append((_fn,_fb))
    _files=_uniq
    if _files:
        for _i, (_fn, _fb) in enumerate(_files):
            _st.download_button(f"⬇ {_fn}", data=_fb, file_name=_fn,
                                key=f"{key_prefix}_{_i}_{file_key(_fn, _fb)[:12]}")
    else:
        _st.caption(f"附件檔名：{_names}（Drive 未搵到檔案內容；舊附件要重新上載一次，之後會永久存喺 Drive）")

# 權限: 每個 email 逐頁設定 無/只讀/可編輯; 部門工作台逐部門設定, 可多部門不同權限
_ORDER_DEPTS = ("全部部門", "全部", "Sales", "Finance")
_is_admin = _is_admin_unlocked()
_user_pages, _user_dept_pages = {}, {}
if _demo_mode():
    from demo_data import DEMO_PAGES, DEMO_DEPTS
    _user_pages, _user_dept_pages = dict(DEMO_PAGES), dict(DEMO_DEPTS)
elif st.session_state.get("session_token"):
    _chk0 = check_session(st.session_state.session_token)
    if _chk0.get("ok"):
        pages_for = _fn("access_settings", "pages_for")
        dept_pages_for = _fn("access_settings", "dept_pages_for")
        _user_pages = pages_for(_chk0["email"])
        _user_dept_pages = dept_pages_for(_chk0["email"])
def _perm(page):
    return "可編輯" if _is_admin else _user_pages.get(page, "無")
def _dept_perm(dept):
    if _is_admin:
        return "可編輯"
    # 示範沙盒開放跨部門流程部門（採購/HR/Admin）俾人試批核流程，
    # 數據只存 session；真帳戶照舊跟 per-email 權限。
    if _demo_mode() and dept in ("Procurement", "HR", "Admin"):
        return "可編輯"
    return _user_dept_pages.get(dept, "無")
# 部門顯示名稱 (公司自訂, 內部 ID 不變): Admin 設定改名, 全系統跟住變
_DEPT_LABELS = {}
try:
    if _demo_mode():
        _DEPT_LABELS = {}  # 示範唔讀真公司部門改名/設定
    else:
        _lr_labels = _fn("access_settings", "load_reserved")
        _DEPT_LABELS = dict((_lr_labels().get("_org") or {}).get("dept_labels") or {})
except Exception:
    _DEPT_LABELS = {}
def _dl(dept, fallback=None):
    return _DEPT_LABELS.get(dept) or fallback or dept
def _labels_text(text):
    from org_tools import apply_labels_text as _alt
    return _alt(text, _DEPT_LABELS)
# 公司 Package: 未買 add-on 部門非 admin 隱藏; 未設定過全部開, 唔影響現有用戶
_pkg_norm = _imp("package_settings", "normalize", _stub_identity)
_pkg_dept_allowed = _imp("package_settings", "dept_allowed", _stub_false)
if _demo_mode():
    st.session_state["company_package"] = _pkg_norm(None)
if "company_package" not in st.session_state:
    _pkg = None
    try:
        _dr_pkg = _drive_worksheet("get_worksheet", "公司Package")
        if _dr_pkg and _dr_pkg.get("csv"):
            import io as _io_pkg
            _pkg_from_rows = _fn("package_settings", "from_rows")
            _pkg = _pkg_from_rows(pd.read_csv(_io_pkg.StringIO(_dr_pkg["csv"]), dtype=str).fillna("").to_dict("records"))
    except Exception:
        _pkg = None
    st.session_state["company_package"] = _pkg_norm(_pkg)
_company_package = st.session_state["company_package"]
def _pkg_has(_feat):
    try:
        _hf = _fn("package_settings", "has_feature")
        return _hf(_company_package, _feat)
    except Exception:
        return False
def _pkg_locked(_feat_label, _tier):
    st.info(f"🔒 {_feat_label}係 {_tier} 或以上版本功能。你而家嘅版本未包，升級即刻解鎖，數據原地不動。左邊欄「Package 同申請升級」可以申請。")

# Package 徽章加申請升級 (標題位置一眼知用緊邊個 package)
try:
    _badge_html = _fn("package_settings", "badge_html")
    _ALL_PKGS = _fn("package_settings", "PACKAGES")
    st.sidebar.markdown("**全企工作台 AllDesk** " + _badge_html(_company_package),
                        unsafe_allow_html=True)
    if _is_admin or st.session_state.get("session_token"):
        with st.sidebar.expander("📦 Package 同申請升級"):
            st.markdown(_badge_html(_company_package), unsafe_allow_html=True)
            _TS = _fn("package_settings", "TIER_SUMMARY")
            _cmp_rows = _fn("package_settings", "comparison_rows")
            _NIN = _fn("package_settings", "NOT_INCLUDED_NOTE")
            for _pn in _ALL_PKGS:
                st.markdown(_badge_html({"package": _pn, "configured": True, "addons": {}})
                            + " " + _TS[_pn], unsafe_allow_html=True)
            with st.expander("功能對比表（逐項）"):
                st.dataframe(pd.DataFrame(_cmp_rows()), hide_index=True, use_container_width=True)
                st.caption(_NIN + " 全部按公司月費，唔按人頭。")
            _up_target = st.selectbox("想升級去", _ALL_PKGS, key="upgrade_target")
            _up_addons = st.multiselect("Add-on", ["Procurement", "HR", "Admin", "Plus"],
                                        key="upgrade_addons")
            if st.button("申請升級", key="upgrade_request_btn"):
                _up_lr = _fn("access_settings", "load_reserved")
                _up_sr = _fn("access_settings", "save_reserved")
                from upgrade_tools import request_upgrade as _req_up, RESERVED_KEY as _UP_KEY
                _store, _err = _req_up(dict(_up_lr().get(_UP_KEY) or {}),
                                       _current_email, _up_target, _up_addons)
                if _err:
                    st.warning(_err)
                elif _up_sr(_UP_KEY, _store):
                    _log_action("申請升級", _up_target)
                    st.success("申請已送出，管理員會開 invoice 俾你，俾錢後即刻開通，數據原地不動。")
                else:
                    st.error("申請儲存失敗，請稍後再試。")
            try:
                _up_lr2 = _fn("access_settings", "load_reserved")
                from upgrade_tools import RESERVED_KEY as _UP_KEY2
                for _r in (dict(_up_lr2().get(_UP_KEY2) or {}).get("requests") or [])[-3:]:
                    st.caption(f"{_r['id']} 升級去 {_r['target_package']}：{_r['status']}"
                               + (f"（invoice {_r['invoice_no']} HK${_r['amount']:,.0f}，俾錢後開通）"
                                  if _r.get("invoice_no") else ""))
            except Exception:
                pass
except Exception:
    pass
_allowed_depts = [d for d in ["Sales","Marketing","Finance","Procurement","HR","Admin"]
                  if (_dept_perm(d) != "無" or (d == "Finance" and _perm("做賬") != "無")
                      # 部門 Head 要入 HR 入職頁 mark access right（只睇自己部門，
                      # 員工/考勤表唔會顯示俾冇 HR 權嘅人）
                      or (d == "HR" and any(_dept_perm(x) != "無" for x in
                                            ["Sales","Marketing","Finance","Procurement","Admin"])))
                  and _pkg_dept_allowed(_company_package, d, _is_admin)]
_dept_view = _allowed_depts[0] if _allowed_depts else "Finance"
# Session 到期跳頁修復: 到期嗰陣可見頁收窄, active_page 唔好俾覆寫走;
# 之前頁面/部門/財務子頁 (例如待確認收款) 記低, 重新登入即刻還原。
_tok_now = st.session_state.get("session_token")
_logged_ok_now = bool(_tok_now and check_session(_tok_now).get("ok"))
_session_expired = bool(_tok_now and not _logged_ok_now and not _demo_mode())
if _session_expired:
    st.session_state["_was_expired"] = True
if _session_expired and not st.session_state.get("_desired_page"):
    if st.session_state.get("active_page") in (3, 5, 6, 7):
        st.session_state["_desired_page"] = st.session_state["active_page"]
        st.session_state["_desired_dept"] = st.session_state.get("dept_view")
        st.session_state["_desired_fin"] = st.session_state.get("fin_page")
if _logged_ok_now and st.session_state.get("_was_expired") and \
        st.session_state.get("_desired_page"):
    st.session_state.pop("_was_expired", None)
    _dp = st.session_state.pop("_desired_page")
    _dd = st.session_state.pop("_desired_dept", None)
    _dfin = st.session_state.pop("_desired_fin", None)
    _page_ok = (_is_admin or _dp in (1, 2, 4)
                or (_dp == 3 and _perm("查詢訂單") != "無")
                or (_dp == 6 and _perm("Dashboard") != "無")
                or (_dp == 7 and bool(_allowed_depts)))
    if _page_ok:
        st.session_state["active_page"] = _dp
        if _dd in _allowed_depts:
            st.session_state["dept_view"] = _dd
        if _dfin:
            st.session_state["fin_page"] = _dfin
        st.session_state["_restored_page_msg"] = True
if _allowed_depts and (_is_admin or _demo_mode() or st.session_state.get("session_token")):
    _dept_label = {d: _dl(d, T(k)) for d, k in
                   [("Sales","dept_sales"),("Marketing","dept_marketing"),
                    ("Finance","dept_finance"),("Procurement","dept_procurement"),
                    ("HR","dept_hr"),("Admin","dept_admin")]}
    def _keep_workbench_page():
        # 子頁/模式切換只改子頁, 唔可以俾主導航重置跳去查詢頁。
        st.session_state["active_page"] = 7
        st.session_state["_desired_page"] = 7
    _dept_view = st.sidebar.radio(T("dept"), _allowed_depts, key="dept_view",
                                  format_func=lambda d: _dept_label.get(d, d),
                                  on_change=_keep_workbench_page)
    if _dept_perm(_dept_view) == "只讀":
        st.sidebar.caption(f"{_dept_label.get(_dept_view, _dept_view)}: {T('read_only')}")
    if _logged_ok_now or _is_admin:
        st.session_state["_desired_dept"] = _dept_view
def _wf_ctx():
    # 示範沙盒任改: 批核當管理員示範，批核人寫「示範用戶」唔好空白/
    # 未登入；真帳戶照舊跟登入 email 同 admin 權限。
    return {"st": st, "pd": pd, "ensure": ensure_workbench,
            "duplicate": duplicate_row, "drive": _drive_worksheet,
            "log": _log_action,
            "email": (lambda: "示範用戶") if _demo_mode() else _current_email,
            "dept_perm": _dept_perm,
            "admin": _is_admin or _demo_mode(), "dept_labels": _DEPT_LABELS,
            "demo": _demo_mode, "load_dept": load_dept_df,
            "ws_version": lambda name: _WS_VERSION.get(name, 0),
            "attachment": _drive_attachment,
            "att_downloads": _attachment_downloads}
if (_logged_in_alerts := (_is_admin or bool(st.session_state.get("session_token")))) and _pkg_has("station_alerts"):
    try:
        _wf_alerts = _fn("workflow_ui", "sidebar_alerts")
        _wf_alerts(_wf_ctx())
    except Exception:
        pass
    # 每日待處理電郵摘要: 登入後更新快照 (內容有變先寫 Drive),
    # Apps Script 定時觸發器到設定時間先寄; 未部署 Code.gs 之前唔會寄。
    # 效能統計: 每 session 記一次登入+同時使用峰值, flush 彙總入 _perf
    # (只記數字, 唔記問題內容/電郵; Streamlit 冇俾流量數字, 呢度自己量度)
    if not _demo_mode() and not st.session_state.get("_perf_recorded"):
        st.session_state["_perf_recorded"] = True
        try:
            import uuid as _uuid
            from perf_tools import record as _pf_rec, touch_session as _pf_touch, \
                flush_into as _pf_flush, RESERVED_KEY as _PF_KEY
            _pf_lr = _fn("access_settings", "load_reserved")
            _pf_sr = _fn("access_settings", "save_reserved")
            st.session_state.setdefault("_perf_sid", _uuid.uuid4().hex)
            _pf_rec("login")
            _pf_touch(st.session_state["_perf_sid"])
            try:
                _pf_cs = _fn("aggregate_tools", "agg_cache_stats")
                _pf_cache = _pf_cs()
            except Exception:
                _pf_cache = None
            _pf_sr(_PF_KEY, _pf_flush(dict(_pf_lr().get(_PF_KEY) or {}),
                                       cache_stats=_pf_cache))
        except Exception:
            pass
    if _pkg_has("daily_digest") and not _demo_mode() and not st.session_state.get("_digest_refreshed"):
        st.session_state["_digest_refreshed"] = True
        try:
            _dg_ls = _fn("access_settings", "load_settings")
            _dg_lr = _fn("access_settings", "load_reserved")
            _dg_sr = _fn("access_settings", "save_reserved")
            from digest_tools import build_snapshot as _dg_snap, \
                get_config as _dg_cfg, RESERVED_KEY as _DG_KEY
            _dg_sheet = _fn("workflow_ui", "load_sheet")
            _dg_rows = _fn("workflow_ui", "_rows")
            _dg_reserved = dict(_dg_lr().get(_DG_KEY) or {})
            if _dg_cfg(_dg_reserved).get("enabled"):
                _ctx_dg = _wf_ctx()
                try:
                    from quality_tools import list_pending as _dg_qp
                    _dg_quality = _dg_qp()
                except Exception:
                    _dg_quality = []
                _snap = _dg_snap(
                    _dg_ls(), _dg_rows(_dg_sheet(_ctx_dg, "Procurement入貨")),
                    _dg_rows(_dg_sheet(_ctx_dg, "HR入職")),
                    _dg_rows(_dg_sheet(_ctx_dg, "Admin合約")),
                    quality_pending=_dg_quality, dept_labels=_DEPT_LABELS,
                    stagger_window_minutes=_dg_cfg(_dg_reserved).get("stagger_window_minutes", 30))
                if _snap["hash"] != (_dg_reserved.get("snapshot") or {}).get("hash"):
                    _dg_reserved["snapshot"] = _snap
                    _dg_sr(_DG_KEY, _dg_reserved)
        except Exception:
            pass
    # 個人退訂每日電郵提醒
    if not _demo_mode() and _current_email():
        try:
            _dg_ls2 = _fn("access_settings", "load_settings")
            _dg_ss2 = _fn("access_settings", "save_settings")
            _me = _current_email().strip().lower()
            _all = _dg_ls2()
            if _me in _all:
                _opt = st.sidebar.checkbox(
                    "每日待處理電郵提醒", key="digest_opt_in",
                    value=not _all[_me].get("digest_opt_out"))
                if _opt == bool(_all[_me].get("digest_opt_out")):
                    _all[_me]["digest_opt_out"] = not _opt
                    _dg_ss2(_all)
        except Exception:
            pass
_can_orders = _dept_view in _ORDER_DEPTS
_can_edit_dept = _dept_perm(_dept_view) == "可編輯"
# 報告問題: 登入用戶喺 sidebar 直接報, 存 Drive「問題報告」, admin 喺 Admin 設定跟進
_logged_in = _is_admin or bool(st.session_state.get("session_token")
                               and check_session(st.session_state.session_token).get("ok"))
if _logged_in:
    with st.sidebar.expander(T("report_problem"), expanded=False):
        from problem_reports import PAGES as _pr_pages, make_report as _pr_make, append_report as _pr_append
        with st.form(key="problem_report_form", clear_on_submit=False):
            _pr_default = _dept_view if _dept_view in _pr_pages else "其他"
            _pr_label = {"查詢": T("tab1"), "增加知識": T("tab2"), "查詢訂單": T("tab3"),
                         "Sales": T("dept_sales"), "Finance": T("dept_finance"),
                         "做賬": T("accounting"), "Marketing": T("dept_marketing"),
                         "Procurement": T("dept_procurement"), "HR": T("dept_hr"),
                         "Admin": T("dept_admin"), "Dashboard": T("dashboard"),
                         "其他": T("other")}
            _pr_page = st.selectbox(T("report_page"), _pr_pages,
                                    index=_pr_pages.index(_pr_default), key="pr_page",
                                    format_func=lambda x: _pr_label.get(x, x))
            _pr_desc = st.text_area(T("report_desc"), key="pr_desc",
                                    placeholder=T("report_desc_ph"))
            _pr_contact = st.text_input(T("report_contact"), key="pr_contact")
            if st.form_submit_button(T("report_submit")):
                _pr_row, _pr_err = _pr_make(_current_email(), _pr_page, _pr_desc, _pr_contact)
                if _pr_err:
                    st.error(T("report_desc_required"))
                else:
                    _pr_rows, _pr_ok = _load_problem_reports()
                    if not _pr_ok:
                        st.error(T("report_load_error"))
                    elif _save_problem_reports(_pr_append(_pr_rows, _pr_row)):
                        _log_action("報告問題", f"{_pr_page} | {_pr_desc.strip()[:80]}")
                        st.success(T("report_success"))
                    else:
                        st.error(T("report_save_error"))
if _is_admin:
    _visible = [1, 2, 3, 7, 6, 4, 5]  # 統一次序: 查詢/增加知識/查詢訂單/訂單或報表/Dashboard/登入/Admin
elif st.session_state.get("session_token") and check_session(st.session_state.session_token).get("ok"):
    _visible = [4]
    if _perm("查詢") != "無": _visible += [1]
    if _perm("增加知識") != "無": _visible += [2]
    if _perm("查詢訂單") != "無": _visible += [3]
    if _allowed_depts: _visible += [7]
    if _perm("Dashboard") != "無": _visible += [6]
    _visible = [i for i in [1, 2, 3, 7, 6, 4, 5] if i in set(_visible)]
elif _demo_mode():
    _visible = [1, 3, 7, 6, 4]
else:
    _visible = [1, 2, 4]
if _demo_mode():
    _bc1, _bc2 = st.columns([5, 1])
    _bc1.warning("🎬 示範沙盒 · 假數據 · 任改唔影響真資料 — 可以新增訂單、改金額、對賬；退出再入即還原。")
    if _bc2.button("退出示範", key="exit_demo"):
        st.session_state["demo_mode"] = False
        st.session_state.pop("demo_store", None)
        for _k in [k for k in list(st.session_state.keys())
                   if k.startswith(("dept_", "drive_loaded_", "att_cache_", "editor_", "vedit_", "clicked_row_", "attachments_", "att_uploaded_")) or k in ("acct_chart", "acct_manual", "company_package", "fin_page", "ai_answer_cache", "_ai_fallback_cache", "qa_pending", "qa_resolved", "query_submitted_state", "_desired_page", "_desired_dept", "_desired_fin", "_widget_snapshot", "_small_files_cache", "_conf_indexed")]:
            st.session_state.pop(_k, None)
        st.session_state["active_page"] = 1
        st.rerun()
_all_labels = {1: T("tab1"), 2: T("tab2"), 3: T("tab3"), 4: T("tab4"), 5: T("tab5"), 6: T("dashboard"), 7: ("訂單" if _dept_view=="Sales" else T("workbench"))}
# 只 render 目前一頁: st.tabs 每下 rerun 會行晒所有分頁 (查詢搜尋/AI圖、
# 工作台 template、Admin 設定一齊打 Drive), 揀一行就成頁灰住等幾秒。
# 改橫向導航, 次序/名稱不變; 未顯示頁面嘅 widget 值由 snapshot 還原,
# 切頁唔會唔見已填內容。
_snap_page = st.session_state.get("active_page")
_snap_items = (st.session_state.get("_widget_snapshot") or {}).items() if st.session_state.get("_snapshot_restored_for") != _snap_page else []
st.session_state["_snapshot_restored_for"] = _snap_page
for _k, _v in _snap_items:
    # 按鈕/download/form-submit 嘅值 (bool) 唔可以 assign 入 session_state,
    # 還原咗會喺建立按鈕嗰陣爆 StreamlitValueAssignmentNotAllowedError。
    # file_uploader 一樣唔俾 assign（空值 None/[] 都唔得）: 跳過還原，
    # 舊 snapshot/session 已經塞咗空值入去就清走自癒，唔好每 rerun 爆。
    if _is_file_uploader_key(_k):
        if st.session_state.get(_k) is None or \
                st.session_state.get(_k) == []:
            st.session_state.pop(_k, None)
        continue
    if isinstance(_v, bool) or str(_k).endswith("__clear"):
        continue
    if _k not in st.session_state:
        try:
            st.session_state[_k] = _v
        except Exception:
            pass
if _session_expired:
    st.warning("登入已到期（60 分鐘）。請去「登入」頁重新以電郵及驗證碼"
               "登入；登入後會自動返去之前嘅頁面（包括部門同財務子頁，"
               "例如待確認收款），唔使重新搵。")
    if st.session_state.get("_desired_page") in (3, 5, 6, 7):
        st.session_state["active_page"] = 4
if st.session_state.pop("_restored_page_msg", None):
    st.success("已重新登入，並還原到之前嘅頁面。")
if st.session_state.get("active_page") not in _visible:
    # 到期/權限收窄唔好抹走想去嘅頁: 記低等重新登入還原
    if st.session_state.get("active_page") in (3, 5, 6, 7) and \
            not st.session_state.get("_desired_page"):
        st.session_state["_desired_page"] = st.session_state["active_page"]
        st.session_state["_desired_dept"] = st.session_state.get("dept_view")
        st.session_state["_desired_fin"] = st.session_state.get("fin_page")
    st.session_state["active_page"] = _visible[0]
_active_page = st.radio("頁面", _visible, horizontal=True, key="active_page",
                        format_func=lambda i: _all_labels[i],
                        label_visibility="collapsed")
import contextlib as _ctx
t1 = t2 = t3 = t4 = t5 = t6 = t7 = _ctx.nullcontext()
_show = lambda n: n == _active_page
if _VERSION_GATE_BLOCKED:
    # Stale module gate: 強制 reload 後版本仍唔一致就停用成個 app,
    # 唔俾新主腳本配舊模組降級行 (數據/權限唔可以估)。
    st.error("⚠ 系統版本不一致（" + "、".join(_VERSION_GATE_BLOCKED)
             + "），已清除快取並重新載入模組仍未一致，暫時停用以保護數據。"
             "請等部署完成後重新整理；如持續出現請通知管理員。")
    st.stop()
if _IMP_DEGRADED:
    # 缺函式唔靜默降級: 每頁頂部出警告; 管理員睇到邊啲模組/函式缺。
    if _is_admin:
        st.error(_version_warning())
    else:
        st.warning("⚠ 系統版本更新中，部分功能暫時降級或停用以保護數據，"
                   "請稍後重新整理；如持續出現請通知管理員。")
if (_logged_ok_now or _is_admin) and _active_page in (3, 5, 6, 7):
    st.session_state["_desired_page"] = _active_page

if _show(1):
  with t1:
    st.subheader(T("search"))
    # 查閱索引範圍: 查詢之前先揀範圍, 只查嗰個範圍, 快啲準啲。
    # 只顯示有權限部門, 冇權限唔出現唔洩露; 展覽會/其他係文件分類。
    # Scope 只跟部門權限: 查詢訂單/做賬頁面權限唔借入 Sales/Finance
    # 範圍 (冇 Finance 部門權限就冇 Finance 選項同數據)。
    _scope_depts = [d for d in ("Sales", "Marketing", "Finance",
                                "Procurement", "HR", "Admin")
                    if _dept_perm(d) != "無"]
    try:
        _scope_opts = scope_options(
            _scope_depts, privileged=(_is_admin or _demo_mode()))
    except TypeError:
        _scope_opts = scope_options(_scope_depts)
    if st.session_state.get("query_scope") not in _scope_opts:
        st.session_state["query_scope"] = "以上全部"
    _scope_labels = {d: _dl(d, T(k)) for d, k in
                     [("Sales","dept_sales"),("Marketing","dept_marketing"),
                      ("Finance","dept_finance"),("Procurement","dept_procurement"),
                      ("HR","dept_hr"),("Admin","dept_admin")]}
    _scope_labels["展覽會"] = "展覽會資料"  # 顯示名; 內部範圍值不變
    if _pkg_has("scope_selector") or _demo_mode():
        _q_scope = st.radio("1. 揀查詢範圍（查閱索引）", _scope_opts,
                            horizontal=True, key="query_scope",
                            format_func=lambda s: ("全部" if s == "以上全部"
                                                   else _scope_labels.get(s, s)))
    else:
        _q_scope = "以上全部"
        st.caption("1. 查詢範圍：全部一齊查（Free 版；Standard 或以上可以揀部門/展覽會資料範圍）")
    # 查詢要用 form 提交先執行: 切換範圍只係改選擇, 唔自動重跑舊題
    # (唔燒 AI 額度, 唔會突然換咗個答案); 撳「查詢」先用新範圍查。
    with st.form("query_form"):
        _q_text = st.text_input("2. " + T("question"), key="knowledge_query")
        _q_submitted = st.form_submit_button("查詢", key="query_submit")
    if _q_submitted:
        st.session_state["query_submitted_state"] = {
            "q": (_q_text or "").strip(), "scope": _q_scope}
    _q_sub = st.session_state.get("query_submitted_state") or {}
    q_input = _q_sub.get("q", "") if _q_sub.get("scope") == _q_scope else ""
    if _q_sub.get("q") and _q_sub.get("scope") != _q_scope:
        st.caption("查詢範圍已改，撳「查詢」先會用新範圍查，唔會自動重跑上一題。")
    if q_input and _DEPT_LABELS:
        # 查詢問法新舊部門名都認: 自訂名換返內部 ID 俾引擎, 顯示照舊
        for _d, _lab in _DEPT_LABELS.items():
            if _lab and _lab != _d and _lab in q_input:
                q_input = q_input.replace(_lab, _d)
    # 真部門權限 (唔計查詢訂單/做賬呢類頁面權限): 薪金閘用呢個。
    _real_depts = [d for d in ("Sales", "Marketing", "Finance",
                               "Procurement", "HR", "Admin")
                   if _dept_perm(d) != "無"]
    _privileged = _is_admin or _demo_mode()
    if q_input:
        st.caption("今次查詢範圍："
                   + ("全部" if _q_scope == "以上全部"
                      else _scope_labels.get(_q_scope, _q_scope)))
    _asof = max(_WS_SAVED_AT.values()) if _WS_SAVED_AT else None
    _c1, _c2 = st.columns([4, 1])
    _c1.caption("資料截至：" + (__import__("datetime").datetime.fromtimestamp(_asof).strftime("%H:%M:%S") if _asof else "登入後載入版本")
                + "（開單後自動失效舊快取；跨用戶最多5分鐘）")
    if _c2.button("刷新資料", key="query_refresh"):
        for _k in [k for k in list(st.session_state.keys())
                   if k.startswith(("dept_", "_dept_ts_", "_dept_ver_")) or k == "ai_answer_cache"]:
            st.session_state.pop(_k, None)
        _WS_CACHE.clear()
        fetch_knowledge_from_drive.clear()
        st.rerun()
    # 路二查詢管線: 規則固定計算先行 (快取), 認唔出先經
    # aggregate_tools.answer_query_with_ai_fallback 用 AI 抽意圖、
    # 再固定規則計數; ans 有值 (答案/澄清/拒絕/降級) 直接顯示,
    # ans=None 先交下面文件檢索。敏感/薪金喺檢索同 AI 之前拒絕。
    _agg_sensitive_refusal = _fn("aggregate_tools", "sensitive_refusal")
    _agg_salary_refusal = _fn("aggregate_tools", "salary_refusal")
    if q_input:
        # 電話/密碼 + 薪金: aggregate 同 knowledge 兩層都行,
        # Shared 文件都唔出, 唔送 AI。
        _pre_refusal = (_agg_sensitive_refusal(q_input)
                        or sensitive_refusal(q_input)
                        or _agg_salary_refusal(q_input, _real_depts,
                                               privileged=_privileged)
                        or permission_refusal(q_input, [], _real_depts, {},
                                              privileged=_privileged))
        if _pre_refusal:
            st.markdown("**回答**")
            st.warning(_pre_refusal)
            q_input = ""
    if q_input:
        needed_tables = _fn("aggregate_tools", "needed_tables")
        TABLE_DEPT = _fn("aggregate_tools", "TABLE_DEPT")
        _agg_tables = needed_tables(q_input)
        _bare_name = _fn("aggregate_tools", "is_bare_name_query")(q_input)
        if _bare_name and _q_scope not in ("以上全部", "Sales", "Finance"):
            _agg_tables = []  # 展覽會/其他範圍裸關鍵字照查文件
        _looks_numeric = _fn("aggregate_tools",
                             "looks_like_numeric_query")(q_input)
        # 入口: 規則認到要用邊啲表, 或者似數字題但口語講法規則認唔出
        # (交 AI 理解); 純文件題唔入, 直接文件檢索, 唔燒 AI 額度唔載表。
        # 展覽會/其他範圍冇數字表, 口語數字題都照查文件, 唔跨範圍。
        _enter_agg = bool(_agg_tables) or (
            _looks_numeric and not _bare_name
            and _q_scope not in ("展覽會", "其他"))
        # 權限閘喺檢索/AI 之前: 薪金只俾 Finance; 冇權嘅數字問題
        # 明確拒絕, 唔跌去 AI 估、唔用「暫時不可用」含糊帶過。
        _refusal = permission_refusal(q_input, _agg_tables, _real_depts,
                                      TABLE_DEPT, privileged=_privileged) \
            if _enter_agg else None
        if _refusal:
            st.markdown("**回答**")
            st.warning(_refusal)
            q_input = ""
            _agg_tables = []
            _enter_agg = False
        if _q_scope != "以上全部" and _agg_tables:
            # 範圍保留成組相依表 (訂單+收款紀錄一齊計), 唔斬表:
            # Sales 未付要扣部分收款, Finance 收入/未付要有訂單表,
            # 數先同「以上全部」一致。
            _in_scope = scope_agg_tables(_agg_tables, _q_scope, TABLE_DEPT)
            if not _in_scope:
                st.info(f"「{_scope_labels.get(_q_scope, _q_scope)}」範圍冇呢條問題"
                        "嘅數據，我唔會跌去其他範圍答。")
                if st.button("轉去「以上全部」再查", key="scope_to_all_num"):
                    st.session_state["query_scope"] = "以上全部"
                    st.session_state["query_submitted_state"] = {
                        "q": q_input, "scope": "以上全部"}
                    st.rerun()
                q_input = ""
                _enter_agg = False
            _agg_tables = _in_scope
        _agg_allowed = list(_real_depts)
        if _perm("查詢訂單") != "無" and "Sales" not in _agg_allowed:
            _agg_allowed.append("Sales")
        # 表按權限載入: 有權先俾 key (冇紀錄俾 []), 冇權唔俾 key,
        # 引擎見缺 key 就明確拒絕, 唔靠提示詞自律。訂單組
        # (Sales/Sales棺材/收款紀錄) Sales 或 Finance 任一權限都用得,
        # 同 agg_permission_ok 一致; CRM 嚴格 Sales, 唔藉整合放寬。
        _order_group = ("Sales", "Sales棺材", "收款紀錄")
        def _table_allowed(_nm):
            return (_privileged
                    or TABLE_DEPT.get(_nm) in _agg_allowed
                    or (_nm in _order_group
                        and bool(set(_agg_allowed) & {"Sales", "Finance"})))
        if _enter_agg and q_input:
            if _q_scope == "以上全部":
                # AI 意圖未抽之前唔知要用邊張表: 有權嘅表全部載入,
                # 意圖去到冇權部門就因缺 key 拒絕。
                _load_tables = [_nm for _nm in TABLE_DEPT
                                if _table_allowed(_nm)]
            elif _agg_tables:
                _load_tables = [_nm for _nm in _agg_tables
                                if _table_allowed(_nm)]
            else:
                # 口語數字題 + 指定部門範圍: 只載嗰個部門嘅表加訂單
                # 相依組, AI 意圖去到範圍外部門會缺 key 拒絕, 唔跨範圍答。
                _load_tables = [
                    _nm for _nm in TABLE_DEPT
                    if _table_allowed(_nm)
                    and (TABLE_DEPT.get(_nm) == _q_scope
                         or (_q_scope in ("Sales", "Finance")
                             and _nm in _order_group))]
            if _load_tables and (not _agg_tables or _privileged
                                 or agg_permission_ok(_agg_tables,
                                                      _agg_allowed,
                                                      TABLE_DEPT)):
                _agg_data = {}
                _sync_due = _fn("payment_tools", "sync_due_alias")
                _ord_amt = _fn("payment_tools", "order_amount")
                for _nm in _load_tables:
                    _df = load_dept_df(_nm)
                    _recs = (_df.to_dict("records")
                             if _df is not None else [])
                    if _nm in ("Sales", "Sales棺材"):
                        # 表單保存嘅 Payment due 補齊付款到期日/到期日
                        # 別名，查詢引擎認邊個名都唔會空白；Amt 空白
                        # 用數量×單價補，唔好答 0。
                        _recs = [_sync_due(r) for r in _recs]
                        for _r in _recs:
                            if not _safe_num(_r.get("Amt")) and _ord_amt(_r):
                                _r["Amt"] = f"{_ord_amt(_r):,.2f}"
                    if _recs and all(
                            not str(_v or "").strip()
                            for _r in _recs for _v in _r.values()):
                        _recs = []  # 有權冇紀錄: key 喺度, 值 []
                    _agg_data[_nm] = _recs
                _wants_demo = False
                try:
                    from dashboard_tools import (filter_demo_records as _fdr,
                                                 wants_demo_query as _wdq)
                    _wants_demo = _wdq(q_input)
                    _pending_q = any(k in q_input for k in (
                        "有咩要我批", "有咩要批", "等我批", "待批准",
                        "待批核"))
                    if not _demo_mode() and not _wants_demo:
                        _agg_data, _demo_excluded_q = _fdr(_agg_data)
                except Exception:
                    pass
                # 全 app 共享快取, 鍵綁每張表版本+載入表組 (權限)+範圍
                # +部門顯示名+示範旗: 數據一改版本 bump, 舊答案即刻
                # 失效; 唔同權限載入表組唔同, 唔會跨權限命中舊答案。
                answer_query_cached = _fn("aggregate_tools",
                                          "answer_query_cached")
                agg_cache_stats = _fn("aggregate_tools", "agg_cache_stats")
                _agg_vkey = (tuple(sorted((_nm, _WS_VERSION.get(_nm, 0))
                                          for _nm in _load_tables)),
                             tuple(sorted(_agg_allowed)), _privileged,
                             _demo_mode(), _q_scope,
                             bool(globals().get("_wants_demo")) if False else
                             ("DEMO" in q_input.upper() or "TEST" in q_input.upper() or "示範" in q_input),
                             tuple(sorted(_DEPT_LABELS.items())))
                _hits_before = agg_cache_stats().get("hit", 0)
                _t0 = _time.perf_counter()
                _agg_ans = answer_query_cached(q_input, _agg_data, _agg_vkey, allowed_depts=(["Sales","Marketing","Finance","Procurement","HR","Admin"] if _privileged else _real_depts))
                _agg_hit = agg_cache_stats().get("hit", 0) > _hits_before
                _agg_ai = False
                if not _agg_ans:
                    # 路二: 規則認唔出先 AI 抽意圖, 數字仍固定規則計;
                    # 澄清/拒絕/降級都係 ans 直接顯示, None 先文件檢索。
                    # 示範沙盒唔打真 AI, 回 None 交示範答案。
                    _fallback = _fn("aggregate_tools",
                                    "answer_query_with_ai_fallback")
                    if _demo_mode():
                        _agg_ans = _fallback(
                            q_input, _agg_data,
                            extract_fn=lambda _q: None,
                            on_ai_failure="none",
                            allowed_depts=(["Sales","Marketing","Finance","Procurement","HR","Admin"] if _privileged else _real_depts))
                    else:
                        _agg_ans = _fallback(q_input, _agg_data, allowed_depts=(["Sales","Marketing","Finance","Procurement","HR","Admin"] if _privileged else _real_depts))
                    _agg_ai = bool(_agg_ans)
                _agg_ms = int((_time.perf_counter() - _t0) * 1000)
                _log_action("查詢計時", f"數字 {_agg_ms}ms")
                try:
                    from perf_tools import record as _perf_rec
                    _perf_rec("numeric", ms=(_time.perf_counter()-_t0)*1000)
                except Exception:
                    pass
                if _agg_ans:
                    st.markdown("**回答**")
                    if not _demo_mode() and ("DEMO" in q_input.upper()
                                             or "TEST" in q_input.upper()
                                             or "示範" in q_input):
                        st.caption("以下包括示範（DEMO）數據。")
                    st.markdown(_clean_query_render(_agg_ans))
                    if st.session_state.get("_last_logged_query") != q_input:
                        st.session_state["_last_logged_query"] = q_input
                        _log_action("查詢", q_input)
                    q_input = ""
    if _demo_mode() and q_input:
        from demo_data import demo_answer
        st.markdown("**AI 回答（示範）**")
        st.write(_clean_query_render(demo_answer(q_input)))
        q_input = ""  # 示範模式唔行真搜尋/真知識庫/LLM
    if q_input and st.session_state.get("_last_logged_query") != q_input:
        st.session_state["_last_logged_query"] = q_input
        _log_action("查詢", q_input)
    # AI 上一條俾咗選擇嗰陣, 用戶打「1」/名稱或者撳掣揀, 要將原問題同選擇合埋
    # 先再查; 淨係送「1」入去會唔知原本問緊咩 (例如 show date)。
    q = q_input
    # 搜尋用原問題+選擇, 唔好用俾 AI 嘅指示句搜尋: 指示入面嘅中文會污染
    # 關鍵字排名, 揀完 IFA 搜到廢物管理嗰類唔關事文件。
    search_q = q_input
    _qa_pending = st.session_state.get("qa_pending") or {}
    _qa_resolved = st.session_state.get("qa_resolved") or {}
    if q_input and _qa_resolved.get("input_key") == q_input:
        q = _qa_resolved.get("effective") or q_input
        search_q = _qa_resolved.get("search_q") or q_input
    elif q_input and _qa_pending.get("choices") and q_input != _qa_pending.get("question"):
        _picked = resolve_choice_input(q_input, _qa_pending["choices"])
        if _picked:
            _effective = build_effective_question(_qa_pending["question"], _picked)
            search_q = f"{_qa_pending['question']} {_picked}"
            st.session_state["qa_resolved"] = {
                "input_key": q_input, "question": _qa_pending["question"],
                "choice": _picked, "effective": _effective,
                "search_q": search_q}
            q = _effective
    if q_input and q == q_input and _qa_pending.get("question") \
            and q_input != _qa_pending.get("question"):
        # 用戶轉問新問題: 舊選擇作廢, 之後打「1」唔會俾舊問題截走。
        st.session_state.pop("qa_pending", None)
        if q_input not in (_qa_resolved.get("input_key"), _qa_resolved.get("question")):
            st.session_state.pop("qa_resolved", None)
    # r28 AI 改寫: 口語問題先改寫成正式意思 (AI 只睇問題文字,
    # 零保留; 失敗跌返本地語義), 原題+改寫一齊搜本地索引。
    # Canonical/gate/清單判斷照用原題, 改寫唔可以改走數字/否定。
    _search_expanded = search_q
    if q and q == q_input and not is_list_question(search_q):
        try:
            _rw_fn = _fn("llm_qa", "rewrite_question")
            _exp_fn = _fn("llm_qa", "expanded_search_query")
            _rw = _rw_fn(search_q)
            _search_expanded = _exp_fn(search_q, _rw)
        except Exception:
            _search_expanded = search_q
    if q:
        _t_q0 = _time.perf_counter()
        conf_contexts = confidential_contexts()
        _allowed_levels_now = tuple(allowed_levels())
        _granted_folders_now = granted_folders()
        _scope_docs = (_qa_resolved.get("scope_docs")
                       if q != q_input else None)
        # 平行檢索: 索引元數據同知識 FTS 同時查, 唔串行等
        from concurrent.futures import ThreadPoolExecutor as _TPE
        with _TPE(max_workers=2) as _ex:
            _f_idx = _ex.submit(search_index_entries, _search_expanded)
            _f_res = _ex.submit(
                lambda: search(
                    _search_expanded, _allowed_levels_now, 20, DB_PATH,
                    _scope_docs,
                    None if _q_scope == "以上全部" else _q_scope,
                    allowed_depts=_real_depts,
                    privileged=_privileged,
                    granted_folders=_granted_folders_now))
            try:
                index_hits = _f_idx.result(timeout=20)
            except Exception:
                index_hits = []
            if _q_scope != "以上全部":
                from knowledge import doc_in_scope as _doc_in_scope
                index_hits = [h for h in index_hits
                              if _doc_in_scope(
                                  (h["entry"].splitlines() or [""])[0],
                                  _q_scope, h.get("entry", ""))]
                conf_contexts = [c for c in conf_contexts
                                 if _doc_in_scope(
                                     c.get("doc", ""), _q_scope,
                                     c.get("text", ""),
                                     source=c.get("folder", ""))]
            try:
                _parallel_results = _f_res.result(timeout=20)
            except Exception:
                _parallel_results = []
        # 顯示頭 5 個, 但送去 AI 嗰陣送頭 10 個 — 答案有時喺第 8、9 段,
        # 淨係送頭 5 段 AI 就會話搵唔到 (例如「幾時交圖」嘅日期喺第 8 段)
        results = _parallel_results
        # 薪金/出糧文件只俾 Finance: 全部範圍都要過濾, 唔入顯示、
        # 唔入候選選擇、唔送 AI。索引條目同 Confidential 段落一樣。
        from knowledge import doc_permitted as _doc_permitted
        results = [r for r in results
                   if _doc_permitted(r.get("doc", ""), _real_depts,
                                     privileged=_privileged,
                                     text=r.get("text", ""),
                                     source=r.get("level", ""),
                                     granted_folders=_granted_folders_now)]
        index_hits = [h for h in index_hits
                      if _doc_permitted(
                          (h["entry"].splitlines() or [""])[0],
                          _real_depts, privileged=_privileged,
                          text=h.get("entry", ""))]
        conf_contexts = [c for c in conf_contexts
                         if _doc_permitted(c.get("doc", ""), _real_depts,
                                           privileged=_privileged,
                                           text=c.get("text", ""),
                                           source=c.get("folder", ""),
                                           granted_folders=_granted_folders_now)]
        try:
            from perf_tools import record as _perf_rec2
            _perf_rec2("search", ms=(_time.perf_counter()-_t_q0)*1000)
        except Exception:
            pass
        _log_action("查詢計時",
                    f"檢索 {int((_time.perf_counter()-_t_q0)*1000)}ms"
                    f" 信心{assess_confidence(results, search_q)}"
                    f" 範圍{'收窄' if _scope_docs else '全庫'}")
        order_matches = search_orders_for_query(search_q) if _show(3) else pd.DataFrame()
        if not order_matches.empty:
            st.markdown("**訂單資料**")
            display_df(st, order_matches.map(
                lambda _v: _clean_query_render(_v)
                if isinstance(_v, str) else _v),
                use_container_width=True)
            for _, row in order_matches.iterrows():
                ctx = row_to_context(row)
                # 查詢頁唔出客戶電郵 (零容忍), 就算訂單表有都唔顯示
                st.write(f"{ctx['訂單編號']} — {ctx['客戶名稱']}，金額 ${ctx['金額']}，日期 {ctx['日期']}，狀態 {ctx['狀態']}")
            st.caption("詳細篩選、出件請去查詢訂單頁。")
            st.divider()
        _ws_hits=[]
        _ws_dept = {"Sales": "Sales", "Sales棺材": "Sales", "CRM": "Sales", "Finance": "Finance"}
        for _name in ("Sales","Sales棺材","CRM","Finance"):
            if _q_scope != "以上全部" and _ws_dept[_name] != _q_scope:
                continue  # 範圍外工作表唔查唔顯示
            if not (_is_admin or _demo_mode() or _dept_perm(_ws_dept[_name]) != "無"
                    or (_name in ("Sales", "Sales棺材") and _perm("查詢訂單") != "無")):
                continue  # 冇部門權限唔載入唔顯示, 唔靠提示詞
            # 版本檢查: 其他頁/用戶開刪改單或收款 save bump 之後，
            # session 舊表唔可以再拎嚟答查詢（新單唔見/刪咗仲喺度/
            # 已付金額舊數）。load_dept_df 會按版本/TTL 重載。
            if (f"dept_{_name}" not in st.session_state
                    or st.session_state.get(f"_dept_ver_{_name}", -1)
                    != _WS_VERSION.get(_name, 0)):
                load_dept_df(_name)
        for _dk,_label in (("dept_Sales","銷售 — 其他產品 / 服務"),("dept_Sales棺材","銷售 — 棺材"),("dept_CRM","客戶資料"),("dept_Finance","財務")):
            _sheet = _dk[len("dept_"):]
            if _q_scope != "以上全部" and _ws_dept[_sheet] != _q_scope:
                continue  # session 入面有舊表都唔可以跨範圍顯示
            if not (_privileged or _dept_perm(_ws_dept[_sheet]) != "無"
                    or (_sheet in ("Sales", "Sales棺材")
                        and _perm("查詢訂單") != "無")):
                continue
            _df=st.session_state.get(_dk)
            if _df is not None and len(_df):
                _kw=search_q.lower().replace("有冇"," ").replace("any order"," ").replace("order"," ").split()[0].strip("?？")
                _m=_df[_df.astype(str).apply(lambda r: _kw in " ".join(map(str,r)).lower(), axis=1)]
                if len(_m): _ws_hits.append((_label,_m))
        for _label,_m in _ws_hits:
            st.markdown(f"**{_label}**：{len(_m)} 行")
            _drop = [c for c in _m.columns if any(
                k in str(c).lower() for k in
                ("email", "電郵", "电话", "電話", "phone", "mobile",
                 "身份證", "身分證", "hkid", "護照", "passport",
                 "銀行戶口", "银行户口", "住址", "出生",
                 "whatsapp", "folder", "資料夾", "文件夾",
                 "文字來源", "訊息來源", "內部備註"))]
            _shown = _m.drop(columns=_drop) if _drop else _m
            display_df(st, _shown.map(
                lambda _v: _clean_query_render(_v)
                if isinstance(_v, str) else _v),
                use_container_width=True)
        if not results and order_matches.empty and not _ws_hits:
            if _q_scope != "以上全部":
                st.info(f"「{_scope_labels.get(_q_scope, _q_scope)}」範圍冇搵到"
                        "相關資料，我唔會跌去其他範圍答。")
                if st.button("轉去「以上全部」再查", key="scope_to_all"):
                    st.session_state["query_scope"] = "以上全部"
                    st.session_state["query_submitted_state"] = {
                        "q": q_input, "scope": "以上全部"}
                    st.rerun()
            else:
                st.info("找不到資料，請嘗試使用關鍵字，或先於「增加知識」頁匯入資料。")

        # 兩段式: 索引收窄範圍先。信心低 + 多個候選實體/文件嗰陣, 先俾用戶
        # 揀邊個範圍, 揀完先針對嗰個範圍查來源內容, 唔全庫估一個答。
        # 候選只嚟自用戶有權限嘅 results (allowed_levels 已過濾) 同 Shared 索引,
        # 唔會洩露冇權限嘅文件名。
        _scope_gate = False
        _gate_action = None
        _conf_level = assess_confidence(results, search_q)
        if q == q_input:
            # 展覽會資料範圍有兩個或以上候選展會而問題冇指明邊個,
            # 一律先俾選擇 (唔靠信心分級, 之前信心唔低就跳過揀選,
            # AI 再失敗就剩返原文片段); 其他範圍信心低先揀。
            _cand_names = [doc_display_name(_r["doc"]) for _r in results]
            _cand_names += [(_h["entry"].splitlines() or [""])[0].strip()
                            for _h in index_hits]
            if _q_scope == "以上全部" and is_exhibition_question(search_q):
                # 全部範圍問展覽: 候選只列展覽會文件, 唔好溝埋其他部門
                _cand_names = [n for n in _cand_names
                               if classify_doc(n) == "展覽會"]
            _cands = entity_candidates(search_q, _cand_names)
            _exh_scope = (_q_scope == "展覽會" or
                          (_q_scope == "以上全部"
                           and is_exhibition_question(search_q)))
            if _exh_scope and len(_cands) < 2 and \
                    _is_generic_exhibition_attr(search_q):
                # 檢索只中一場/冇中唔代表得一場: 問開放時間呢類通用
                # 屬性要由全部展覽會文件出選擇清單, 唔估邊場。
                try:
                    _all_names = [
                        (e.splitlines() or [""])[0].strip()
                        for e in all_index_entries()
                        if classify_doc((e.splitlines() or [""])[0])
                        == "展覽會"
                        and doc_visible_to(
                            (e.splitlines() or [""])[0], _real_depts,
                            privileged=_privileged)]
                except Exception:
                    _all_names = []
                _cands_all = entity_candidates(search_q, _all_names)
                if len(_cands_all) >= 2:
                    _cands = _cands_all
            _enum_q = any(k in search_q for k in
                          ("全部", "所有", "逐項", "列出", "list all", "every"))
            _gate = knowledge_gate(search_q, results, _cands, _q_scope, _conf_level)
            _gate_action = _gate.get("action")
            if _gate.get("action") == "choose" and not _enum_q \
                    and not is_list_question(search_q):
                _scope_gate = True
                st.markdown("**你問緊邊一個？揀咗我先針對嗰個範圍查，答得快啲準啲。**")
                _qid2 = hashlib.md5(q.encode("utf-8")).hexdigest()[:8]
                for _i, _cand in enumerate(_cands, 1):
                    if st.button(f"{_i}. {_clean_source_label(_cand)}", key=f"scope_{_qid2}_{_i}"):
                        _docs = [r["doc"] for r in results
                                 if doc_display_name(r["doc"]) == _cand
                                 or doc_display_name(r["doc"]).startswith(
                                     _cand + "_")]
                        st.session_state["qa_pending"] = {
                            "question": q, "choices": _cands}
                        st.session_state["qa_resolved"] = {
                            "input_key": q_input, "question": q,
                            "choice": _cand,
                            "effective": build_effective_question(q, _cand),
                            "search_q": f"{q} {_cand}",
                            "scope_docs": _docs or None}
                        st.rerun()
        # 揀咗範圍但來源入面冇問緊嘅資料: 明講冇, 唔攞第二個實體嘅資料答。
        _scoped_choice = (_qa_resolved.get("choice") if q != q_input else None)
        if _scoped_choice and not results and not index_hits:
            _scope_gate = True
            st.info(f"「{_scoped_choice}」嘅資料入面冇你問緊嘅內容，"
                    "我唔會攞其他展會/文件嘅資料代替。")
            if st.button("查其他展會/文件", key="scope_other"):
                st.session_state.pop("qa_resolved", None)
                st.session_state.pop("qa_pending", None)
                st.rerun()
            st.caption("或者去「增加知識」頁上載補充文件，入庫後再問。")
        # AI 問答: Enter 就直接用 AI 答, 唔使再撳掣。答案 cache 住,
        # 同一條問題 rerun 唔會重問 (慳免費額度); 撳「再問一次」先重新問。
        _answer_label = st.empty()
        _answer_label.markdown("**回答**")
        if _scope_gate:
            st.caption("揀咗範圍先作答，唔會估。")
        elif is_list_question(search_q):
            _entries = list_knowledge_entries(
                DB_PATH, tuple(allowed_levels()),
                None if _q_scope == "以上全部" else _q_scope,
                _real_depts, privileged=_privileged)
            _answer_label.markdown("**知識庫清單**")
            try:
                _list_out = list_answer(_entries, search_q,
                                        scope=_q_scope)
            except TypeError:
                _list_out = list_answer(_entries, search_q)
            st.markdown(_clean_query_render(_list_out))
        elif _gate_action == "none" and not index_hits and not _ws_hits \
                and order_matches.empty:
            # 冇答案就一句明講冇: 唔彈候選、唔拎總數/無關段落代替、
            # 唔燒 AI 額度。索引/工作表有命中先至繼續下面流程。
            st.markdown("資料入面搵唔到相關內容。")
        else:
            # 後台摘要 memory 排最前: AI 先睇每份大文件嘅重點摘要,
            # 之後先係關鍵字段落、全部索引條目同對中條目全文 (完整性唔減)。
            # 相關性優先, 唔再塞晒全部入 AI: 之前 conf 全文+全部摘要+20段+
            # 全部索引+全部細檔一齊送, 又慢又答埋唔相關嘢 (ifa shell scheme
            # design 答埋場地交通垃圾)。而家只送對中查詢嘅段落, 有上限。
            _enum = any(k in search_q for k in ("全部", "所有", "逐項", "列出", "list all", "every"))
            _terms = [t for t in re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", search_q.lower())]
            def _rel(c):
                _t = (str(c.get("doc", "")) + " " + str(c.get("text", ""))).lower()
                return sum(_t.count(t) for t in _terms)
            contexts = []
            # 關鍵字段落: 分數門檻隔走弱命中, 原文優先過摘要
            _top = results[0]["score"] if results else 0
            _orig_docs = {r["doc"].replace("_Summary.txt", "") for r in results
                          if not r["doc"].endswith("_Summary.txt")}
            _picked = []
            for r in results:
                if r["score"] < _top * 0.35:
                    continue
                if r["doc"].endswith("_Summary.txt") and \
                        r["doc"].replace("_Summary.txt", "") in _orig_docs:
                    continue
                _picked.append(r)
            contexts += [{"doc": doc_display_name(r["doc"]), "text": r["text"]}
                         for r in _picked[:8]]
            # 索引: 只送對中條目 (逐項列出先送全部)
            if _enum:
                _entries = [e for e in all_index_entries()
                            if doc_visible_to((e.splitlines() or [""])[0],
                                              _real_depts,
                                              privileged=_privileged)]
                if _q_scope != "以上全部":
                    _entries = [e for e in _entries
                                if classify_doc((e.splitlines() or [""])[0])
                                == _q_scope]
                contexts += [{"doc": "知識文件", "text": e}
                             for e in _entries[:40]]
            contexts += [{"doc": "知識文件",
                          "text": get_detail_for_entry(hit["entry"])}
                         for hit in index_hits[:3]]
            contexts += [c for c in conf_contexts if _rel(c) > 0]
            # 細檔案/摘要: 只送對中嘅, 摘要有原文就唔重複
            _sf_sig = None
            try:
                _sf_sig = tuple(sorted(
                    (fn, os.path.getmtime(os.path.join("knowledge_docs", fn)))
                    for fn in os.listdir("knowledge_docs")))
            except Exception:
                pass
            _sf_cache = st.session_state.setdefault("_small_files_cache", {})
            if _sf_sig and _sf_sig in _sf_cache:
                small_files = _sf_cache[_sf_sig]
            else:
                small_files = []
            try:
                for fn in ([] if small_files or not _legacy_docs_on() else sorted(os.listdir("knowledge_docs"))):
                    if fn in ("2nd_Brain_Master_Index.txt", "2nd_Brain_Master_Full.txt",
                              "Raw_Space_Contractor_Training.txt",
                              "Raw_Space_Screenshot_Supplement.txt"):
                        continue
                    path = os.path.join("knowledge_docs", fn)
                    if os.path.getsize(path) <= 20000:
                        try:
                            from knowledge import is_code_doc as _icd_sf, strip_code_comments as _scc_sf
                            if _icd_sf(fn):
                                continue
                        except Exception:
                            _scc_sf = lambda t: t
                        with open(path, encoding="utf-8", errors="ignore") as f:
                            _txt = _scc_sf(f.read())
                        if _txt:
                            small_files.append({"doc": fn, "text": _txt})
            except Exception:
                pass
            if _sf_sig and small_files:
                _sf_cache.clear()
                _sf_cache[_sf_sig] = small_files
            _ctx_docs = {c["doc"] for c in contexts}
            for c in sorted((c for c in small_files if _rel(c) > 0
                             and doc_visible_to(c["doc"], _real_depts,
                                                privileged=_privileged)
                             and (_q_scope == "以上全部"
                                  or classify_doc(c["doc"]) == _q_scope)),
                            key=_rel, reverse=True):
                if c["doc"] in _ctx_docs:
                    continue
                if c["doc"].endswith("_Summary.txt") and \
                        c["doc"].replace("_Summary.txt", "") in _orig_docs:
                    continue
                contexts.append(c)
                if len(contexts) >= 8:
                    break
            try:
                from knowledge import is_code_doc as _icd_ctx, strip_code_comments as _scc_ctx
                contexts = [{"doc": c.get("doc", ""), "text": _scc_ctx(c.get("text", ""))}
                            for c in contexts if not _icd_ctx(c.get("doc", ""))]
                contexts = [c for c in contexts if c["text"]]
            except Exception:
                contexts = [c for c in contexts
                            if not str(c.get("doc", "")).lower().endswith(
                                (".py", ".js", ".ts", ".java", ".gs"))]
            if _q_scope != "以上全部":
                from knowledge import doc_in_scope as _doc_in_scope2
                contexts = [c for c in contexts
                            if _doc_in_scope2(
                                c.get("doc", ""), _q_scope,
                                c.get("text", ""),
                                source=c.get("folder") or c.get("level", ""))]
            if any(k in q for k in ("退貨","退货","退款","損壞","损坏","原訂單金額","return","refund")):
                try:
                    _topic_hits = search("退貨指引 退款 原訂單金額 完好", _allowed_levels_now, 5, DB_PATH, None, None if _q_scope == "以上全部" else _q_scope, allowed_depts=_real_depts, privileged=_privileged, granted_folders=_granted_folders_now)
                    _seen_ctx = {(c.get("doc"), c.get("text")) for c in contexts}
                    contexts = [{"doc": doc_display_name(r["doc"]), "text": r["text"]} for r in _topic_hits if (doc_display_name(r["doc"]), r["text"]) not in _seen_ctx] + contexts
                except Exception:
                    pass
            contexts = contexts[:8]
            _resolved_ctx = st.session_state.get("qa_resolved") or {}
            if q != q_input and _resolved_ctx.get("choice"):
                # 揀咗邊個, 提到嗰個名嘅段落排先 (全部照送, 唔減完整性),
                # 免得免費模型睇唔到後面先出現嘅後面段落就淨係答個名。
                _choice_low = str(_resolved_ctx["choice"]).lower()
                _choice_toks = [t for t in re.findall(r"[A-Za-z]{2,}|\d{4}", _choice_low)]
                def _ctx_rank(c):
                    _t = (str(c.get("doc", "")) + " " + str(c.get("text", ""))).lower()
                    return (0 if _choice_low in _t else
                            1 if _choice_toks and all(t in _t for t in _choice_toks) else 2)
                contexts = sorted(contexts, key=_ctx_rank)
            if not contexts and order_matches.empty:
                _answer_label.markdown("**回答**")
                st.info("沒有資料可供 AI 參考，請嘗試使用關鍵字。")
            else:
                # 快取鍵綁每張表版本 (唔用 sum, 避免唔同組合撞鍵);
                # 開新單/改表 bump 版本後舊 AI 答案即刻失效。
                try:
                    _kb_sig = str(os.path.getmtime(DB_PATH))
                except OSError:
                    _kb_sig = "0"
                _ai_key = (q + "|" + _lang + "|" + _q_scope + "|" + _kb_sig + "|"
                           + repr(tuple(sorted(_WS_VERSION.items()))))
                cache = st.session_state.setdefault("ai_answer_cache", {})
                _fb_cache = st.session_state.setdefault("_ai_fallback_cache", {})
                if st.button(T("ask_again"), key=f"ai_reask_{q}"):
                    cache.pop(_ai_key, None)
                    _fb_cache.pop(_ai_key, None)
                _streamed = False
                _ai_hit = _ai_key in cache
                _ai_ms = 0
                _fb_hit = _fb_cache.get(_ai_key)
                _canon_ans = None
                try:
                    _canon_fn = _fn("llm_qa", "canonical_document_answer")
                    _canon_ans = _canon_fn(q, contexts, scope=_q_scope)
                except Exception:
                    _canon_ans = None
                if _canon_ans:
                    answer, err = _canon_ans, None
                    _ai_hit = True
                elif not _ai_hit and _fb_hit and _time.time() - _fb_hit[0] < 300:
                    # 5 分鐘內失敗過: 用返降級片段, 唔好每次 rerun
                    # 都再打供應商燒免費額度; 撳「再問一次」先重試。
                    answer, err = _fb_hit[1], None
                    _ai_hit = True
                elif not _ai_hit:
                    _t_llm = _time.perf_counter()
                    if not get_api_key():
                        # 冇 key 都要俾檢索原文片段, 唔好淨係一句設定提示。
                        _ans = build_retrieval_fallback(
                            q, contexts, lang_override=LANGUAGES.get(_lang),
                            scope=_q_scope)
                        _err = None
                    else:
                        # 串流: 逐段出字, 唔使等成段答案生成先見到嘢
                        try:
                            # r22: 串流逐段經 _clean_query_render 先顯示,
                            # 降級摘錄/meta 行唔可以繞過清洗直接出街。
                            def _clean_stream():
                                for _piece in ask_llm_stream(
                                        q, contexts,
                                        lang_override=LANGUAGES.get(_lang)):
                                    _cleaned = _clean_query_render(_piece)
                                    if _cleaned:
                                        yield _cleaned + (
                                            "\n" if str(_piece).endswith("\n")
                                            else "")
                            with st.spinner("正在處理，請稍候…"):
                                _ans = st.write_stream(_clean_stream())
                            _streamed = True
                            _err = None
                            if isinstance(_ans, str) and _ans.startswith("⚠"):
                                _err, _ans = _ans, None
                                _streamed = False
                        except Exception:
                            _ans, _err = ask_llm(q, contexts, lang_override=LANGUAGES.get(_lang))
                    _ai_ms = int((_time.perf_counter() - _t_llm) * 1000)
                    _log_action("查詢計時",
                                f"模型 {_ai_ms}ms 段數{len(contexts)}")
                    try:
                        from perf_tools import record as _perf_rec3
                        _perf_rec3("ai", ok=not _err
                                   and not is_retrieval_fallback(_ans))
                    except Exception:
                        pass
                    _res_retry = st.session_state.get("qa_resolved") or {}
                    if (not _err and not is_retrieval_fallback(_ans)
                            and q != q_input and _res_retry.get("choice")
                            and is_incomplete_answer(_ans, _res_retry.get("question", ""), _res_retry["choice"])):
                        # 揀完淨係答個名/問日期冇日期: 重問一次, 都唔得就
                        # 明確講搵唔到, 唔好俾個名加錯圖當答案。
                        # AI 已失敗降級就唔好再重問燒額度。
                        _ans2, _err2 = ask_llm(
                            build_retry_question(_res_retry.get("question", ""), _res_retry["choice"]),
                            contexts, lang_override=LANGUAGES.get(_lang))
                        if (not _err2 and not is_retrieval_fallback(_ans2)
                                and not is_incomplete_answer(
                                    _ans2, _res_retry.get("question", ""), _res_retry["choice"])):
                            _ans = _ans2
                        else:
                            _ans = not_found_message(_res_retry.get("question", ""), _res_retry["choice"])
                    # 失敗降級答案唔入快取: 供應商恢復/冷卻完之後,
                    # 同一條問題要俾機會真 AI 答, 唔好永遠顯示舊片段。
                    if not _err and not is_retrieval_fallback(_ans):
                        cache[_ai_key] = (_ans, _err)
                        _fb_cache.pop(_ai_key, None)
                    elif is_retrieval_fallback(_ans):
                        _fb_cache[_ai_key] = (_time.time(), _ans)
                    answer, err = _ans, _err
                else:
                    answer, err = cache[_ai_key]
                if err or not str(answer or "").strip():
                    # AI 失敗/回空白: 出檢索片段+出處, 唔留白唔淨係警告句
                    answer = _local_retrieval_fallback(q, contexts)
                    err = None
                    _streamed = False
                _answer_label.markdown(T("ai_answer"))
                if err:
                    st.warning(err)
                else:
                    _choices = parse_clarification(answer, search_q)
                    _resolved_now = st.session_state.get("qa_resolved") or {}
                    if _choices and q == q_input:
                        # 記低原問題同選擇, 等用戶撳掣或者打編號/名稱都接到落去;
                        # 新一條含糊問題出現嗰陣, 舊選擇唔可以再用嚟截「1」。
                        if _resolved_now.get("question") != q:
                            st.session_state.pop("qa_resolved", None)
                        st.session_state["qa_pending"] = {
                            "question": q, "choices": _choices}
                        st.markdown(_clean_query_render(strip_clarification_marker(answer)))
                        _qid = hashlib.md5(q.encode("utf-8")).hexdigest()[:8]
                        for _i, _choice in enumerate(_choices, 1):
                            if st.button(f"{_i}. {_clean_source_label(_choice)}",
                                         key=f"qa_choice_{_qid}_{_i}"):
                                st.session_state["qa_resolved"] = {
                                    "input_key": q_input, "question": q,
                                    "choice": _choice,
                                    "effective": build_effective_question(q, _choice),
                                    "search_q": f"{q} {_choice}"}
                                st.rerun()
                        st.caption("請選擇其中一項，或輸入編號／名稱。")
                    else:
                        if q != q_input and _resolved_now.get("choice"):
                            st.caption(f"已選擇：{_clean_source_label(_resolved_now['choice'])}")
                            if q_input == _resolved_now.get("question"):
                                if st.button("重新選擇", key="qa_rechoose"):
                                    st.session_state.pop("qa_resolved", None)
                                    st.rerun()
                            else:
                                st.caption("如需更改，可輸入其他編號，或重新輸入原問題。")
                        if not _streamed:
                            st.markdown(_clean_query_render(strip_clarification_marker(answer)))
                        show_cited_page_images(answer, results, search_q)
                        # 「答錯咗」回饋: 入問題報告, 之後入測試集做回歸
                        if not _demo_mode() and st.button(
                                "答錯咗，報告俾管理員跟進",
                                key=f"wrong_{hashlib.md5(q.encode()).hexdigest()[:8]}"):
                            from problem_reports import (make_report as _mk,
                                                         append_report as _ap)
                            _row, _e = _mk(_current_email(), "查詢",
                                           f"查詢答錯回報｜問題：{q_input}｜"
                                           f"答案：{str(answer)[:300]}")
                            _rows, _ok = _load_problem_reports()
                            if _ok and _save_problem_reports(_ap(_rows, _row)):
                                st.success("已記錄，會加入測試集跟進，唔該。")
                            else:
                                st.warning("記錄失敗，請用左邊「報告問題」。")
    st.caption(T("enter_hint"))

if _show(2):
  with t2:
    st.subheader(T("add_knowledge"))
    level = st.selectbox(T("level"), ["Shared", "Confidential"])
    if level == "Confidential" and not is_unlocked():
        st.warning("查閱機密資料須先於「登入」頁以電郵及驗證碼解鎖，解鎖後再返回本頁。")
        level = "Shared"
    if level == "Confidential":
        _folders = granted_folders()
        if not _folders:
            st.warning("你個 email 未獲任何 Confidential folder 權限。")
            level = "Shared"
            _folders = ["confidential/orders"]
        level = st.selectbox(
            "Confidential folder",
            _folders,
            format_func=lambda f: "Confidential / " + f.split("/", 1)[1],
            index=_folders.index("confidential/whatsapp")
            if "confidential/whatsapp" in _folders else 0)
    target = st.selectbox(T("target"), ["Google Drive", "本機暫存（重新啟動後消失）"])
    if target == "Google Drive" and not drive_configured():
        st.warning("尚未設定 Apps Script（須於 Streamlit Secrets 加入 APPS_SCRIPT_UPLOAD_URL 及 APPS_SCRIPT_UPLOAD_TOKEN），目前只會存入本機索引，不會寫入 Drive。"
                   if _is_admin else "文件儲存服務暫時未完成設定，請通知管理員。")
    title = st.text_input(T("note_title"), value="會議重點")
    note = st.text_area("文字 Notes (直接輸入或貼上)", height=150)
    if st.button(T("save_note")):
        if note.strip():
            res = save_note(title, note, level=level, target=target)
            msg = f"已建立索引 | 切片 {res['chunks']} 段 | 摘要: {res['summary']}"
            if target == "Google Drive":
                import datetime as _dt
                fname = f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{title}.txt"
                fid, link = upload_to_drive(fname, note.encode("utf-8"), level=level)
                if fid:
                    msg += f" | 已寫入 Google Drive: {link}"
                else:
                    msg += f" | ⚠️ {link}"
            _log_action("增加知識（文字）", f"{title} | {level} | {target}")
            st.success(msg)
        else:
            st.error("請先輸入內容。")
    st.divider()
    ups = st.file_uploader("或上載檔案（可選擇多個；zip 將自動解壓；支援 PDF／Word／Excel／txt／csv）",
                           type=["pdf", "docx", "xlsx", "csv", "txt", "zip"],
                           accept_multiple_files=True)
    if ups:
        import io as _io2, zipfile as _zf
        _files = []
        # 安全修復 2026-12-31: zip 入面嘅檔案要同直接上載同一套限制 —
        # 只收支援格式 (唔俾 html/svg/exe 借 zip 入庫), 並限制數量同
        # 解壓後總大小, 防 zip bomb 一次過塞爆記憶體。
        _ZIP_OK_EXT = (".pdf", ".docx", ".xlsx", ".csv", ".txt")
        _ZIP_MAX_FILES = 100
        _ZIP_MAX_TOTAL = 100 * 1024 * 1024
        _zip_total = 0
        _zip_skipped = []
        for _up in ups:
            if _up.name.lower().endswith(".zip"):
                try:
                    with _zf.ZipFile(_io2.BytesIO(_up.getvalue())) as _z:
                        for _info in _z.infolist():
                            _n = _info.filename
                            if _n.endswith("/") or "__MACOSX" in _n:
                                continue
                            _base = _n.split("/")[-1]
                            if not _base.lower().endswith(_ZIP_OK_EXT):
                                _zip_skipped.append(_base)
                                continue
                            if (len(_files) >= _ZIP_MAX_FILES
                                    or _zip_total + _info.file_size > _ZIP_MAX_TOTAL):
                                _zip_skipped.append(_base + "（超出數量/大小上限）")
                                continue
                            _data = _z.read(_n)
                            _zip_total += len(_data)
                            _files.append((_base, _data))
                except Exception as _e:
                    st.warning(f"{_up.name} 解壓失敗: {_e}")
            else:
                _files.append((_up.name, _up.getvalue()))
        if _zip_skipped:
            st.warning("以下 zip 內檔案未入庫（只收 PDF／Word／Excel／txt／csv，"
                       "最多 100 個、解壓後合共 100MB）: "
                       + ", ".join(_zip_skipped[:20]))
        st.write(f"共 {len(_files)} 個檔案: " + ", ".join(_n for _n, _ in _files[:20]))
        if st.button("將上載檔案入庫"):
            _ok, _fail = 0, []
            for _name, _data in _files:
                class _F:
                    pass
                _f = _F(); _f.name = _name
                _f.read = lambda d=_data: d
                _f.getvalue = lambda d=_data: d
                _text = extract_text_from_upload(_f)
                if _text:
                    save_note(_name, _text, level=level, target=target)
                if target == "Google Drive":
                    _fid, _link = upload_to_drive(_name, _data, level=level)
                    if _fid:
                        _ok += 1
                    else:
                        _fail.append(_name)
                elif _text:
                    _ok += 1
                else:
                    _fail.append(_name)
            _log_action("增加知識（上載檔案）",
                        f"{level} | 成功 {_ok} 個: " + ", ".join(_n for _n, _ in _files[:20])
                        + (f" | 失敗: {', '.join(_fail)}" if _fail else ""))
            st.success(f"入庫完成: 成功 {_ok} 個" + (f", 失敗: {', '.join(_fail)}" if _fail else ""))
            # 上載後質量檢查: 亂碼/重複/版本/分類/缺欄位, 只俾報告同建議,
            # 刪除/覆蓋/搬移要人批准, 系統唔自動做。
            try:
                from quality_tools import (ai_restore_text as _ai_restore,
                                           assess_document as _assess,
                                           existing_docs as _existing,
                                           store_report as _store_q)
                _known = _existing(level=level)
                for _name, _data in _files:
                    class _F2:
                        pass
                    _f2 = _F2(); _f2.name = _name
                    _f2.read = lambda d=_data: d
                    _f2.getvalue = lambda d=_data: d
                    _txt = extract_text_from_upload(_f2) or ""
                    _rep = _assess(_name, _txt, level=level, existing=_known)
                    _store_q(_rep)
                    _known.append({"doc_name": _name, "hash": _rep["hash"]})
                    _icon = {"green": "🟢", "yellow": "🟡", "red": "🔴"}[_rep["grade"]]
                    st.markdown(f"{_icon} **{_name}**｜分類：{_rep['category']}"
                                f"｜文字 {_rep['chars']} 字")
                    for _iss in _rep["issues"]:
                        st.warning(_iss)
                    for _sug in _rep["suggestions"]:
                        st.caption("建議：" + _sug)
                    if _rep["needs_ai"] and _txt.strip():
                        _restored, _note = _ai_restore(_name, _txt, level=level)
                        st.caption(_note)
                        if _restored:
                            save_note(_name + "（AI還原）", _restored,
                                      level=level, target=target)
                            st.caption("AI 還原文字已入索引幫搜尋，原文保留，"
                                       "答案引用來源，數字請對照原文。")
            except Exception as _qe:
                st.warning(f"質量檢查未能完成：{_qe}")
    audio = st.audio_input("語音錄音 (錄完自動轉文字)")
    if audio:
        if st.button("轉文字"):
            _text = ""
            try:
                import io as _io
                import speech_recognition as _sr
                _r = _sr.Recognizer()
                with _sr.AudioFile(_io.BytesIO(audio.getvalue())) as _src:
                    _data = _r.record(_src)
                _text = _r.recognize_google(_data, language="zh-HK").strip()
            except Exception as _e:
                st.session_state["voice_err"] = str(_e)[:200]
            if _text:
                st.session_state["voice_text"] = _text
            else:
                st.warning("未能轉換為文字：" + st.session_state.get("voice_err", "錄音太短或音量太低"))
        if st.session_state.get("voice_text"):
            _vt = st.text_area("語音轉文字 (可改錯字)", value=st.session_state["voice_text"], height=120, key="voice_text_area")
            if st.button("將語音文字入庫"):
                res = save_note(title, _vt, level=level, target=target)
                msg = f"已建立索引 | 切片 {res['chunks']} 段"
                if target == "Google Drive":
                    import datetime as _dt
                    fname = f"{_dt.datetime.now():%Y%m%d_%H%M%S}_{title}.txt"
                    fid, link = upload_to_drive(fname, _vt.encode("utf-8"), level=level)
                    msg += f" | 已寫入 Google Drive: {link}" if fid else f" | ⚠️ {link}"
                _log_action("增加知識（語音）", f"{title} | {level} | {target}")
                st.success(msg)

    st.divider()
    st.markdown("**管理知識文件**")
    try:
        from knowledge import (delete_knowledge_doc as _del_kdoc,
                               list_knowledge_entries as _list_kdocs)
        _kentries = _list_kdocs(
            DB_PATH, tuple(allowed_levels()), None,
            globals().get("_real_depts") or
            [d for d in ("Sales", "Marketing", "Finance", "Procurement",
                         "HR", "Admin") if _dept_perm(d) != "無"],
            privileged=_is_admin or _demo_mode())
        _kdocs = sorted({e["doc"] for e in _kentries} |
                        {fn for fn in os.listdir(KNOWLEDGE_DOCS_DIR)
                         if fn.endswith(".txt")})
    except Exception:
        _kdocs = []
    if _kdocs and _perm("增加知識") == "可編輯":
        _kpick = st.selectbox("揀一份知識文件刪除", _kdocs,
                              key="knowledge_delete_pick")
        _kconfirm = st.checkbox("我確認刪除呢份知識文件索引，明白唔可以復原",
                                key="knowledge_delete_confirm")
        if st.button("確認刪除知識文件", key="knowledge_delete_go",
                     disabled=not _kconfirm):
            _n = _del_kdoc(_kpick, db_path=DB_PATH)
            try:
                os.remove(os.path.join(KNOWLEDGE_DOCS_DIR, _kpick))
            except OSError:
                pass
            _log_action("刪除知識文件", f"{_kpick} | 切片 {_n}")
            st.success(f"已刪除「{_kpick}」索引（{_n} 段）。")
            st.rerun()
    elif _kdocs:
        st.caption("刪除知識文件要「增加知識」可編輯權限。")
    else:
        st.caption("知識庫暫時冇可管理文件。")

if _show(3):
  # fragment: 揀行/篩選只重行查詢訂單呢版, sidebar 同導航唔重行,
  # 詳情即刻跟返勾選嗰行, 唔再灰住等其他頁。
  _fragment = getattr(st, "fragment", None) or getattr(st, "experimental_fragment", None) or (lambda f: f)
  @_fragment
  def _orders_page():
    st.subheader(T("orders"))
    _sel = st.radio("選擇", ["銷售 — 其他產品 / 服務", "銷售 — 棺材"], horizontal=True, key="query_orders_sel")
    _sd, _label = ("Sales", "銷售 — 其他產品 / 服務") if _sel == "銷售 — 其他產品 / 服務" else ("Sales棺材", "銷售 — 棺材")
    st.markdown("**" + _label + "**")
    # 用版本檢查載入: 開/刪單 save bump 版本後，查詢唔好讀 session
    # 舊表（新單唔見/刪咗仲喺度/到期日空白）；版本啱嘅 session 表
    # （含未儲存編輯）照用，唔俾 TTL 清走。
    _sdf = st.session_state.get(f"dept_{_sd}")
    if (_sdf is None or st.session_state.get(f"_dept_ver_{_sd}", -1)
            != _WS_VERSION.get(_sd, 0)):
        _sdf = load_dept_df(_sd)
    if _sdf is not None and len(_sdf) and any(
            str(v or "").strip() not in ("", "nan", "None")
            for r in _sdf.to_dict("records")
            for k, v in r.items() if k not in MANAGED_COLS):
        _sdf = _sdf.copy()
        # 到期日欄補齊 + 別名互補: 表單保存咗就要喺查詢見到
        for _dc in ("Payment due", "付款到期日"):
            if _dc not in _sdf.columns:
                _sdf[_dc] = ""
        _due_fill = [str(a or "").strip() or str(b or "").strip()
                     for a, b in zip(_sdf["Payment due"], _sdf["付款到期日"])]
        _sdf["Payment due"] = _due_fill
        _sdf["付款到期日"] = _due_fill
        _sdf = _sdf.drop(columns=["付款到期日"])  # 顯示只出一個到期日
        # Finance 要改到四項付款資料；舊表冇嘅欄位即時補上，儲存時一併寫回 Drive。
        _pay_schema = ({"status": "Status", "date": "Paid date", "amount": "Paid Amount", "method": "Payment Method"}
                       if _sd == "Sales" else
                       {"status": "Paid", "date": "付款日期", "amount": "付款金額", "method": "付款方法"})
        for _pc in _pay_schema.values():
            if _pc not in _sdf.columns:
                _sdf[_pc] = ""
        def _is_paid(_row):
            _status = str(_row.get(_pay_schema["status"], "") or "").strip().lower()
            _paid_date = str(_row.get(_pay_schema["date"], "") or "").strip()
            if _status in ("已付", "已付款", "paid", "y", "yes", "true"):
                return True
            if _status in ("未付", "未付款", "unpaid", "n", "no", "false"):
                return False
            return _paid_date not in ("", "None", "nan")
        from pivot_tools import enrich_payment as _enrich_pay
        # 傳訂單明細: Amt 空白跟明細合計補總額，狀態以成張 invoice 計，
        # 列表同下面詳情/明細合計同一口徑（唔好部分付款但總額空白）。
        _sdf = _enrich_pay(_sdf, receipts_df().to_dict("records"),
                           lines_df().to_dict("records")
                           if _sd == "Sales" else None)
        for _dc2 in ("Invoice Date", "Date of INV", "訂購日期", "Paid date", "付款日期"):
            if _dc2 in _sdf.columns:
                _sdf[_dc2] = [str(v)[:10] if str(v or "").strip() not in ("", "nan", "None") else "" for v in _sdf[_dc2]]
        _paid_mask = _sdf["付款狀態"] == "已付"
        _include_demo_orders = _demo_mode() or st.checkbox(
            "包括示範（DEMO）訂單", value=False, key=f"orders_demo_{_sd}",
            help="預設只顯示真訂單，同總覽及查詢一致。")
        _include_test_orders = st.checkbox(
            "包括測試（TEST）訂單（清理用）", value=False,
            key=f"orders_test_{_sd}",
            help="預設隱藏 TEST 合成訂單，唔計入真訂單；開嚟先搵得返嚟刪除清理。")
        if not _include_demo_orders or not _include_test_orders:
            try:
                from dashboard_tools import (is_demo_row as _is_demo_row,
                                             is_test_row as _is_test_row)
                _demo_mask = [(_is_demo_row(r) and not _is_test_row(r)
                               and not _include_demo_orders)
                              or (_is_test_row(r)
                                  and not _include_test_orders)
                              for r in _sdf.to_dict("records")]
                if any(_demo_mask):
                    st.caption(
                        f"已隱藏 {sum(_demo_mask)} 張示範／測試（DEMO／TEST）"
                        "訂單，唔計入真訂單；要清理 TEST 單就開上面"
                        "「包括測試（TEST）訂單」。")
                    _sdf = _sdf[[not x for x in _demo_mask]]
            except Exception:
                pass
        _f1, _f2, _f3, _f4 = st.columns(4)
        _pf = _f1.selectbox("篩選付款狀態", ["全部", "已付", "部分付款", "未付"], key=f"payfilter_{_sd}")
        _cust_col = "Customer" if "Customer" in _sdf.columns else "客戶"
        _companies = ["全部公司"] + sorted({str(v).strip() for v in _sdf.get(_cust_col, []) if str(v).strip()})
        _company = _f2.selectbox("公司名", _companies, key=f"qcompany_{_sd}")
        _keyword = _f3.text_input("關鍵字（單號／客戶／任何欄位）", key=f"qkw_{_sd}").strip().lower()
        _date_col = next((c for c in ["Invoice Date","訂購日期","Date of INV"] if c in _sdf.columns), None)
        _range = clearable_date_input(st, _f4, "日期範圍", value=(), key=f"qrange_{_sd}")
        _show_df = _sdf if _pf == "全部" else _sdf[_sdf["付款狀態"] == _pf]
        if _company != "全部公司":
            _show_df = _show_df[_show_df[_cust_col].astype(str).str.strip() == _company]
        if _keyword:
            _show_df = _show_df[_show_df.astype(str).apply(
                lambda r: _keyword in " ".join(str(v) for v in r.values).lower(), axis=1)]
        if _date_col and isinstance(_range, (list, tuple)) and len(_range) == 2:
            _dates = pd.to_datetime(_show_df[_date_col], errors="coerce").dt.date
            _show_df = _show_df[(_dates >= _range[0]) & (_dates <= _range[1])]
        st.caption(f"共 {len(_show_df)} 條；㩒表格其中一行，下面即顯示全部詳情。")
        # 同銷售表同一套欄位: 選擇器預設全部, 唔再淨係出子集
        _qlabels = {"Invoice Date": "發票日期", "Customer": "客戶", "Attn": "聯絡人",
                    "Tel": "電話", "Email": "電郵", "Address": "地址", "Address 2": "地址2",
                    "Country": "國家/地區", "Delivery Address": "送貨地址",
                    "Delivery Attn": "送貨聯絡人", "Invoice No.": "發票編號",
                    "Delivery Note No.": "送貨單編號", "PO No.": "採購單編號",
                    "General description": "一般描述", "Item": "項目",
                    "Description": "描述", "Unit Price": "單價", "Qty": "數量",
                    "Amt": "金額", "Currency": "貨幣", "Payment due": "付款到期日",
                    "Paid date": "已付日期", "Paid Amount": "已付金額",
                    "Status": "狀態", "Payment Method": "付款方法"}
        _show_df = _show_df.drop(columns=[c for c in ("Status", "Paid", "狀態")
                                          if c in _show_df.columns])
        _req = (["General description", "Item", "Description", "Unit Price",
                 "Qty", "Amt", "項目名稱"] if _sd == "Sales" else [])
        _cols, _event = show_table(st, _show_df, f"q_{_sd}",
                                   label_fn=lambda c: _qlabels.get(str(c), str(c)),
                                   required=_req, select=True)
        _clicked = None
        try:
            _sel_rows = _event.selection.rows
            if _sel_rows:
                _clicked = list(_show_df.index)[_sel_rows[0]]
        except Exception:
            pass
        if len(_show_df):
            def _row_label(_idx):
                _row = _sdf.loc[_idx]
                _who = str(_row.get("Customer", "") or _row.get("客戶", "") or "").strip()
                _inv = str(_row.get("Invoice No.", "") or _row.get("INV NO.", "") or "").strip()
                _no = str(_row.get("No.", "") or "").strip()
                return " · ".join(x for x in [f"No. {_no}" if _no else f"第 {_idx + 1} 列", _who, _inv] if x)
            _edit_idx = _clicked if _clicked is not None else list(_show_df.index)[0]
            with st.expander(f"📋 查看全部詳情（只讀）— {_row_label(_edit_idx)}", expanded=True):
                _detail = _sdf.loc[_edit_idx].drop(
                    labels=[c for c in ("Status", "Paid", "狀態")
                            if c in _sdf.columns])
                display_df(st, pd.DataFrame(
                    {"欄位": [_qlabels.get(str(c), str(c)) for c in _detail.index],
                     "內容": [str(v or "")[:10] if _qlabels.get(str(c), str(c)).endswith(("日期", "到期日"))
                              else str(v or "") for c, v in _detail.items()]}))
                if _sd == "Sales":
                    _collect_fn = _fn("order_lines", "collect_order_lines")
                    _ltotal = _fn("order_lines", "lines_total")
                    _lines, _ = _collect_fn(_sdf.loc[_edit_idx].to_dict(),
                                            lines_df().to_dict("records"),
                                            _sdf.to_dict("records"))
                    st.markdown("**訂單明細**")
                    display_df(st, pd.DataFrame([{"項目": l.get("Item", ""),
                                                "描述": l["Description"], "數量": l["Qty"],
                                                "單價": l["Unit Price"], "金額": l["Amt"]}
                                               for l in _lines]))
                    st.caption(f"明細合計：{_ltotal(_lines):,.2f}（訂單總額跟明細合計）")
                _attachment_downloads(_sd, _detail, f"qatt_{_sd}_{_edit_idx}")
            if _perm("查詢訂單") == "可編輯":
                st.markdown("**修改付款資料（收款紀錄明細）**")
                _inv_no = str(_sdf.at[_edit_idx, "Invoice No."] if "Invoice No." in _sdf.columns else _sdf.at[_edit_idx, "INV NO."] if "INV NO." in _sdf.columns else "").strip()
                _cust = str(_sdf.at[_edit_idx, "Customer"] if "Customer" in _sdf.columns else _sdf.at[_edit_idx, "客戶"] if "客戶" in _sdf.columns else "").strip()
                _pstate = _fn("payment_tools", "payment_state")
                _rmap_fn = _fn("payment_tools", "receipts_by_invoice")
                _rdf = receipts_df()
                # 詳情金額用列表 enrich 計好嘅成張 invoice 總額
                # （多行/明細合計），唔好淨用呢行 Amt，唔係列表
                # 部分付款、詳情又出已付/總額空白。
                _detail_row = _sdf.loc[_edit_idx].to_dict()
                if _safe_num(_detail_row.get("訂單總額")):
                    _detail_row = {**_detail_row,
                                   "Amt": _detail_row["訂單總額"]}
                # 累計已收喺列表只寫 invoice 第一行，撳第二行詳情
                # 都要出成張單累計（有收款明細嗰陣 payment_state
                # 以明細為準，呢個快取值唔會重複計）。
                _group_cum = [_safe_num(r.get("累計已收"))
                              for r in _sdf.to_dict("records")
                              if _inv_no and str(r.get("Invoice No.")
                                                 or r.get("INV NO.")
                                                 or "").strip() == _inv_no]
                if _group_cum and max(_group_cum):
                    _detail_row["Paid Amount"] = f"{max(_group_cum):,.2f}"
                _stt = _pstate(_detail_row, _rmap_fn(_rdf.to_dict("records")))
                _m1, _m2, _m3, _m4 = st.columns(4)
                _m1.metric("訂單金額", f"{_stt['amount']:,.2f}")
                _m2.metric("累計已收", f"{_stt['paid']:,.2f}")
                _m3.metric("剩餘", f"{_stt['remaining']:,.2f}")
                _m4.metric("付款狀態", _stt["status"])
                _mine = _rdf[_rdf["Invoice No."].astype(str).str.strip() == _inv_no] if _inv_no else _rdf.iloc[0:0]
                if len(_mine):
                    display_df(st, strip_date_times(_mine[["收款日期","收款金額","貨幣","付款方法","來源","備註"]]),
                                 use_container_width=True, hide_index=True)
                    _del_opts = {f"{r['收款日期']} · {r['收款金額']} · {r['付款方法']}": i
                                 for i, r in _mine.iterrows()}
                    _dc1, _dc2 = st.columns([3, 1])
                    _del_pick = _dc1.selectbox("刪除一筆收款（入錯先用）", list(_del_opts),
                                               key=f"pay_del_{_sd}_{_edit_idx}")
                    if _dc2.button("刪除呢筆", key=f"pay_del_btn_{_sd}"):
                        save_receipts(_rdf.drop(index=_del_opts[_del_pick]))
                        sync_order_payment(_sd, [_edit_idx], _inv_no)
                        _log_action("刪除收款紀錄", f"{_inv_no} · {_del_pick}")
                        st.success("已刪除，剩餘重新計算"); st.rerun()
                elif _stt["receipts"]:
                    st.caption("舊紀錄（未有明細）：" + "；".join(
                        f"{r['date']} {r['amount']:,.2f}" for r in _stt["receipts"])
                        + "。新增一筆收款嗰陣會自動遷移成明細。")
                else:
                    st.caption("未有收款紀錄。")
                st.markdown("**新增一筆收款**")
                _nc1, _nc2, _nc3, _nc4 = st.columns(4)
                _new_date = clearable_date_input(st, _nc1, "收款日期", value=None,
                                                 key=f"pay_date_{_sd}_{_edit_idx}")
                _new_amount = _nc2.text_input("收款金額", value="",
                                              key=f"pay_amount_{_sd}_{_edit_idx}").strip()
                _currencies = ["HKD", "USD", "RMB", "CNY", "JPY", "EUR"]
                _new_currency = _nc3.selectbox("貨幣", _currencies,
                                               key=f"pay_currency_{_sd}_{_edit_idx}")
                _new_method = _nc4.selectbox("付款方法",
                                             ["銀行轉賬", "FPS", "支票", "現金", "信用卡", "其他"],
                                             key=f"pay_method_{_sd}_{_edit_idx}")
                if st.button("新增收款並儲存", key=f"paysave_{_sd}"):
                    _amt = _safe_num(_new_amount)
                    if not _inv_no:
                        st.warning("呢行冇 Invoice No.，入唔到收款紀錄。")
                    elif _amt <= 0:
                        st.warning("入收款金額先。")
                    else:
                        if not len(_mine) and _stt["paid"]:
                            append_receipts([{"Invoice No.": _inv_no, "Customer": _cust,
                                              "收款日期": _stt["latest_date"],
                                              "收款金額": f"{_stt['paid']:,.2f}",
                                              "貨幣": _new_currency, "付款方法": "",
                                              "來源": "舊紀錄遷移", "備註": ""}])
                        append_receipts([{"Invoice No.": _inv_no, "Customer": _cust,
                                          "收款日期": str(_new_date or ""),
                                          "收款金額": f"{_amt:,.2f}",
                                          "貨幣": _new_currency,
                                          "付款方法": _new_method,
                                          "來源": "人手新增", "備註": ""}])
                        _new_stt = sync_order_payment(_sd, [_edit_idx], _inv_no)
                        _log_action("新增收款", f"{_inv_no} · {_amt:,.2f} · {_new_stt['status']} 剩餘 {_new_stt['remaining']:,.2f}")
                        st.success(f"已儲存：累計 {_new_stt['paid']:,.2f}，剩餘 {_new_stt['remaining']:,.2f}（{_new_stt['status']}）")
                        st.rerun()
  _orders_page()
if _show(4):
  with t4:
    st.subheader(T("login"))
    if not st.session_state.get("session_token") and not _demo_mode():
        st.markdown("**🎬 示範沙盒**：唔使登入，合成假數據任改（新增訂單／改金額／對賬／做賬），退出即還原，唔影響真資料。")
        if st.button("進入示範沙盒", key="enter_demo"):
            st.session_state["demo_mode"] = True
            st.session_state["demo_store"] = {}
            for _k in [k for k in list(st.session_state.keys())
                       if k.startswith(("dept_", "drive_loaded_", "att_cache_", "editor_", "vedit_", "clicked_row_", "attachments_", "att_uploaded_")) or k in ("acct_chart", "acct_manual", "company_package", "fin_page", "ai_answer_cache", "_ai_fallback_cache", "qa_pending", "qa_resolved", "query_submitted_state", "_desired_page", "_desired_dept", "_desired_fin", "_widget_snapshot", "_small_files_cache", "_conf_indexed")]:
                st.session_state.pop(_k, None)
            st.session_state["active_page"] = 1
            st.rerun()
        st.divider()
    email = st.text_input("Email", value=st.session_state.email or "", key="confidential_email")
    st.caption(_tr("驗證成功後，可使用所有已授權資料夾。"))
    if st.button(T("send_code")):
        res = request_otp(email, demo_mode=True, lang=_lang)
        _log_action("索取登入驗證碼" if res.get("ok") else "索取驗證碼失敗",
                    "", email=email.strip().lower() or None)
        if res.get("ok"):
            st.session_state.otp_pending = True
            st.session_state.pending_email = email
            st.session_state.pending_folder = "confidential"
            if res.get("emailed"):
                st.success(_tr("驗證碼已寄去你 email，10 分鐘內有效。"))
            else:
                st.warning(f"示範模式驗證碼：{res['demo_code']}（尚未設定寄信，正式版不會顯示）")
        else:
            st.error(res.get("error"))
    if st.session_state.get("session_token"):
        if st.button(T("logout")):
            _do_logout()
    if st.session_state.get("otp_pending"):
        code = st.text_input(T("enter_code"), max_chars=6)
        if st.button(T("unlock")):
            res = verify_otp(st.session_state.pending_email, code, st.session_state.pending_folder)
            if res.get("ok"):
                _log_action("登入成功", "解鎖 60 分鐘", email=res["email"])
                st.session_state.session_token = res["session_token"]
                st.session_state.email = res["email"]
                # cookie 由頁頂 bridge 每 rerun 重寫, 唔使排 pending 動作
                st.session_state.pop("blocked_cookie_token", None)
                st.session_state.pop("_cleared_bad_cookie", None)
                st.session_state.otp_pending = False
                st.success(f"{_tr('已解鎖 60 分鐘')}: {res['folders']}")
                st.rerun()
            else:
                _log_action("登入失敗", res.get("error", ""),
                            email=(st.session_state.pending_email or "").strip().lower() or None)
                st.error(res.get("error"))
    if st.session_state.get("session_token"):
        chk = check_session(st.session_state.session_token)
        if chk.get("ok"):
            st.success(f"{_tr('已登入')}: {chk['email']} | {_tr('剩')} {max(1, (chk['seconds_left'] + 59) // 60)} {_tr('分鐘')}")

if _show(7):
    with t7:
        _dept_pages = {
            # Service: 一行一個 item, 同 Invoice No. 嘅行生成時自動合併一張單
            "Sales": ("Sales — 其他產品 / 服務", ["Invoice Date","Customer","Sub","Address","Address 2","Country","Tel","Email","Attn","Delivery Address","Delivery Attn","Invoice No.","Delivery Note No.","PO No.","General description","Item","Description","Unit Price","Qty","Amt","Currency","Payment due","Paid date","Paid Amount","Status"]),
            # 棺材: 欄位跟棺checklist, 單價/總額由 price list 公式自動計
            "Sales棺材": ("Sales — 棺材", ["訂購日期","客戶","Sub","聯絡人","電話","款式","數量","箱形","尺寸","把手","瞻仰鏡架","名牌","襯布","棺材保護套","先人名字","轉運站/送貨","中轉站","送貨日期","時間","送貨地址","提貨日期","Date of INV","INV NO.","單價(自動)","總額(自動)","生產單編號","Remarks","Paid"]),
            "CRM": ("客戶資料", CRM_COLS),
            "價格表": ("價格表", ["類別","項目","價錢"]), "中轉站": ("中轉站", ["名稱","地址","電話","開放時間","備註"]), "月結": ("月結表", ["客戶","發票單號","訂單日期","發票日期","貨幣","金額","發貨日期","已付/未付","備註"]),
            "Marketing": ("Marketing 工作台 — 活動 / 名單 / 成效", ["宣傳活動", "日期", "渠道", "名單來源", "查詢數", "成交數", "成本", "備註"]),
            "Finance": ("報表", _fn("finance_tools", "FINANCE_COLS")),
            "Procurement": ("Procurement 工作台 — 供應商 / 採購 / 收貨", ["供應商", "項目", "報價", "採購單", "收貨狀態", "交貨日期", "付款狀態"]),
            "HR": ("HR 工作台 — 員工 / 考勤 / 假期 / MPF", ["員工", "部門", "出勤日數", "假期", "加班時數", "MPF", "通知會計出糧"]),
            "Admin": ("Admin 工作台 — 合約 / 審批 / 到期提醒", ["事項", "類別", "到期日", "負責人", "狀態", "提醒", "備註"]),
        }

        # 欄位顯示名跟介面語言統一（繁/簡/英/日/韓）；內部欄名同 CSV 欄名不變，唔影響舊檔同台頭
        _COL_LABELS = {
            "Invoice Date": ("發票日期","发票日期","Invoice Date","請求日","청구일"),
            "訂購日期": ("訂購日期","订购日期","Order Date","注文日","주문일"),
            "訂單日期": ("訂單日期","订单日期","Order Date","注文日","주문일"),
            "Customer": ("客戶","客户","Customer","顧客","고객"),
            "客戶": ("客戶","客户","Customer","顧客","고객"),
            "Sub": ("Sub","Sub","Sub","Sub","Sub"),
            "Attn": ("聯絡人","联系人","Attn","担当者","담당자"),
            "聯絡人": ("聯絡人","联系人","Attn","担当者","담당자"),
            "Tel": ("電話","电话","Tel","電話","전화"),
            "電話": ("電話","电话","Tel","電話","전화"),
            "Email": ("電郵","电邮","Email","メール","이메일"),
            "電郵": ("電郵","电邮","Email","メール","이메일"),
            "Address": ("地址","地址","Address","住所","주소"),
            "地址": ("地址","地址","Address","住所","주소"),
            "Address 2": ("地址2","地址2","Address 2","住所2","주소2"),
            "地址2": ("地址2","地址2","Address 2","住所2","주소2"),
            "Country": ("國家/地區","国家/地区","Country","国/地域","국가/지역"),
            "國家/地區": ("國家/地區","国家/地区","Country","国/地域","국가/지역"),
            "Delivery Address": ("送貨地址","送货地址","Delivery Address","配送先住所","배송 주소"),
            "送貨地址": ("送貨地址","送货地址","Delivery Address","配送先住所","배송 주소"),
            "Delivery Attn": ("送貨聯絡人","送货联系人","Delivery Attn","配送担当者","배송 담당자"),
            "Invoice No.": ("發票編號","发票编号","Invoice No.","請求書番号","청구서 번호"),
            "INV NO.": ("發票編號","发票编号","Invoice No.","請求書番号","청구서 번호"),
            "Delivery Note No.": ("送貨單編號","送货单编号","Delivery Note No.","納品書番号","배송서 번호"),
            "PO No.": ("採購單編號","采购单编号","PO No.","注文書番号","구매주문 번호"),
            "General description": ("一般描述","一般描述","General Description","概要","일반 설명"),
            "Item": ("項目","项目","Item","品目","항목"),
            "項目": ("項目","项目","Item","品目","항목"),
            "Description": ("描述","描述","Description","説明","설명"),
            "Unit Price": ("單價","单价","Unit Price","単価","단가"),
            "Qty": ("數量","数量","Qty","数量","수량"),
            "數量": ("數量","数量","Qty","数量","수량"),
            "Amt": ("金額","金额","Amount","金額","금액"),
            "金額": ("金額","金额","Amount","金額","금액"),
            "Currency": ("貨幣","货币","Currency","通貨","통화"),
            "貨幣": ("貨幣","货币","Currency","通貨","통화"),
            "Payment due": ("付款到期日","付款到期日","Payment Due","支払期限","결제 기한"),
            "Paid date": ("已付日期","已付日期","Paid Date","支払日","결제일"),
            "Paid Amount": ("已付金額","已付金额","Paid Amount","支払額","결제 금액"),
            "Status": ("付款狀態","付款状态","Payment Status","支払状況","결제 상태"),
            "狀態": ("狀態","状态","Status","状態","상태"),
            "款式": ("款式","款式","Style","様式","스타일"),
            "箱形": ("箱形","箱形","Box Shape","箱形","상자 형태"),
            "尺寸": ("尺寸","尺寸","Size","サイズ","크기"),
            "把手": ("把手","把手","Handle","取っ手","손잡이"),
            "瞻仰鏡架": ("瞻仰鏡架","瞻仰镜架","Viewing Frame","閲覧フレーム","관람 프레임"),
            "名牌": ("名牌","名牌","Nameplate","名札","명패"),
            "襯布": ("襯布","衬布","Lining","裏地","안감"),
            "棺材保護套": ("棺材保護套","棺材保护套","Casket Cover","棺カバー","관 보호 커버"),
            "先人名字": ("先人名字","先人名字","Deceased Name","故人名","고인 이름"),
            "轉運站/送貨": ("轉運站/送貨","转运站/送货","Transfer/Delivery","中継/配送","환승/배송"),
            "送貨日期": ("送貨日期","送货日期","Delivery Date","配送日","배송일"),
            "時間": ("時間","时间","Time","時間","시간"),
            "提貨日期": ("提貨日期","提货日期","Pickup Date","引取日","픽업일"),
            "Date of INV": ("發票日期","发票日期","Invoice Date","請求日","청구일"),
            "單價(自動)": ("單價（自動）","单价（自动）","Unit Price (Auto)","単価（自動）","단가（자동）"),
            "總額(自動)": ("總額（自動）","总额（自动）","Total (Auto)","合計（自動）","합계（자동）"),
            "生產單編號": ("生產單編號","生产单编号","Production No.","生産番号","생산 번호"),
            "Remarks": ("備註","备注","Remarks","備考","비고"),
            "備註": ("備註","备注","Remarks","備考","비고"),
            "Paid": ("付款狀態","付款状态","Payment Status","支払状況","결제 상태"),
            "簡稱": ("簡稱","简称","Short Name","略称","약칭"),
            "客戶名稱": ("客戶名稱","客户名称","Customer Name","顧客名","고객명"),
            "中文公司名稱": ("中文公司名稱","中文公司名称","Chinese Company Name","中国語会社名","중국어 회사명"),
            "聯絡電話": ("聯絡電話","联系电话","Contact Tel","連絡電話","연락 전화"),
            "送貨時間": ("送貨時間","送货时间","Delivery Time","配送時間","배송 시간"),
            "公司簡稱": ("公司簡稱","公司简称","Company Short Name","会社略称","회사 약칭"),
            "付款條款": ("付款條款","付款条款","Payment Terms","支払条件","결제 조건"),
            "類別": ("類別","类别","Category","分類","분류"),
            "價錢": ("價錢","价钱","Price","価格","가격"),
            "發票單號": ("發票單號","发票单号","Invoice No.","請求書番号","청구서 번호"),
            "發票日期": ("發票日期","发票日期","Invoice Date","請求日","청구일"),
            "發貨日期": ("發貨日期","发货日期","Delivery Date","出荷日","출고일"),
            "已付/未付": ("已付/未付","已付/未付","Paid/Unpaid","支払済/未払","결제/미결제"),

            # Finance 跟 Excel 欄名：只改顯示名（繁/簡/英/日/韓），內部欄名同 CSV 不變，對數照舊
            "yy": ("年","年","Year","年","연도"),
            "mm": ("月","月","Month","月","월"),
            "dd": ("日","日","Day","日","일"),
            "p/r": ("收/付","收/付","P/R","入金/出金","입금/출금"),
            "balance": ("結餘","结余","Balance","残高","잔액"),
            "company name": ("公司名稱","公司名称","Company Name","会社名","회사명"),
            "description": ("描述","描述","Description","説明","설명"),
            "invoice no.": ("發票編號","发票编号","Invoice No.","請求書番号","청구서 번호"),
            "supplier invoice no.": ("供應商發票編號","供应商发票编号","Supplier Invoice No.","仕入先請求書番号","공급업체 청구서 번호"),
            "cheque no.": ("支票編號","支票编号","Cheque No.","小切手番号","수표 번호"),
            "Director RMB": ("董事人民幣","董事人民币","Director RMB","取締役 人民元","이사 인민폐"),
            "Director HKD": ("董事港幣","董事港币","Director HKD","取締役 香港ドル","이사 홍콩달러"),
            "Director USD": ("董事美元","董事美元","Director USD","取締役 米ドル","이사 미국달러"),
            "Staff account": ("員工帳戶","员工账户","Staff Account","スタッフ口座","직원 계좌"),
            "Cash HKD": ("現金港幣","现金港币","Cash HKD","現金 香港ドル","현금 홍콩달러"),
            "Cash RMB": ("現金人民幣","现金人民币","Cash RMB","現金 人民元","현금 인민폐"),
            "Bank Saving/Current JPY": ("銀行儲蓄/往來日圓","银行储蓄/往来日圆","Bank Saving/Current JPY","銀行普通/当座 円","은행 저축/당좌 엔화"),
            "Bank Saving/Current USD": ("銀行儲蓄/往來美元","银行储蓄/往来美元","Bank Saving/Current USD","銀行普通/当座 米ドル","은행 저축/당좌 미국달러"),
            "Bank Saving/Current RMB": ("銀行儲蓄/往來人民幣","银行储蓄/往来人民币","Bank Saving/Current RMB","銀行普通/当座 人民元","은행 저축/당좌 인민폐"),
            "Bank Saving HKD": ("銀行儲蓄港幣","银行储蓄港币","Bank Saving HKD","銀行普通 香港ドル","은행 저축 홍콩달러"),
            "Bank Saving/Current AUD": ("銀行儲蓄/往來澳元","银行储蓄/往来澳元","Bank Saving/Current AUD","銀行普通/当座 豪ドル","은행 저축/당좌 호주달러"),
            "Bank Saving/Current GBP": ("銀行儲蓄/往來英鎊","银行储蓄/往来英镑","Bank Saving/Current GBP","銀行普通/当座 ポンド","은행 저축/당좌 파운드"),
            "Bank Saving/Current CAD": ("銀行儲蓄/往來加元","银行储蓄/往来加元","Bank Saving/Current CAD","銀行普通/当座 カナダドル","은행 저축/당좌 캐나다달러"),
            "Bank Saving/Current EUR": ("銀行儲蓄/往來歐元","银行储蓄/往来欧元","Bank Saving/Current EUR","銀行普通/当座 ユーロ","은행 저축/당좌 유로"),
            "Bank Current HKD": ("銀行往來港幣","银行往来港币","Bank Current HKD","銀行当座 香港ドル","은행 당좌 홍콩달러"),
            "Bank Time USD": ("銀行定期美元","银行定期美元","Bank Time Deposit USD","銀行定期 米ドル","은행 정기예금 미국달러"),
            "currency adjustment": ("匯率調整","汇率调整","Currency Adjustment","為替調整","환율 조정"),
            "Accomodation": ("住宿","住宿","Accommodation","宿泊","숙박"),
            "Meal": ("膳食","膳食","Meal","食事","식사"),
            "Transportation": ("交通","交通","Transportation","交通","교통"),
            "Entertainment (incl. gifts)": ("應酬（包括禮品）","应酬（包括礼品）","Entertainment (incl. Gifts)","交際費（贈答含む）","접대비(선물 포함)"),
            "IT / Tel / Comm": ("資訊科技/電話/通訊","资讯科技/电话/通讯","IT / Tel / Comm","IT/電話/通信","IT/전화/통신"),
            "Office Equipment": ("辦公室設備","办公室设备","Office Equipment","事務機器","사무 장비"),
            "Rent": ("租金","租金","Rent","賃料","임대료"),
            "Medical": ("醫療","医疗","Medical","医療","의료"),
            "Bank charge / interest": ("銀行收費/利息","银行收费/利息","Bank Charge / Interest","銀行手数料/利息","은행 수수료/이자"),
            "salary": ("薪金","薪金","Salary","給与","급여"),
            "MPF": ("強積金","强积金","MPF","MPF","MPF"),
            "Mis": ("雜項","杂项","Miscellaneous","雑費","기타"),
            "Project Name": ("項目名稱","项目名称","Project Name","プロジェクト名","프로젝트명"),
            "Project Income": ("項目收入","项目收入","Project Income","プロジェクト収入","프로젝트 수입"),
            "Expenses - participation fee": ("開支－參展費","开支－参展费","Expenses - Participation Fee","経費－参加費","비용-참가비"),
            "Expenses - temp staff": ("開支－臨時員工","开支－临时员工","Expenses - Temp Staff","経費－臨時スタッフ","비용-임시 직원"),
            "Expenses - Accomodation": ("開支－住宿","开支－住宿","Expenses - Accommodation","経費－宿泊","비용-숙박"),
            "Expenses - Meal": ("開支－膳食","开支－膳食","Expenses - Meal","経費－食事","비용-식사"),
            "Expenses - Transport": ("開支－交通","开支－交通","Expenses - Transport","経費－交通","비용-교통"),
            "Expenses - Telecom": ("開支－電訊","开支－电讯","Expenses - Telecom","経費－通信","비용-통신"),
            "Expenses - Gifts": ("開支－禮品","开支－礼品","Expenses - Gifts","経費－贈答","비용-선물"),
            "Expenses - Others": ("開支－其他","开支－其他","Expenses - Others","経費－その他","비용-기타"),
            "Production": ("製作","制作","Production","制作","제작"),
            # 其他部門頁欄位
            "宣傳活動": ("宣傳活動","宣传活动","Campaign","キャンペーン","캠페인"),
            "日期": ("日期","日期","Date","日付","날짜"),
            "渠道": ("渠道","渠道","Channel","チャネル","채널"),
            "名單來源": ("名單來源","名单来源","Lead Source","リード元","리드 출처"),
            "查詢數": ("查詢數","查询数","Enquiries","問い合わせ数","문의 수"),
            "成交數": ("成交數","成交数","Conversions","成約数","전환 수"),
            "成本": ("成本","成本","Cost","コスト","비용"),
            "供應商": ("供應商","供应商","Supplier","仕入先","공급업체"),
            "報價": ("報價","报价","Quotation","見積","견적"),
            "採購單": ("採購單","采购单","Purchase Order","発注書","구매 주문"),
            "收貨狀態": ("收貨狀態","收货状态","Delivery Status","納品状況","배송 상태"),
            "交貨日期": ("交貨日期","交货日期","Delivery Date","納品日","납품일"),
            "付款狀態": ("付款狀態","付款状态","Payment Status","支払状況","결제 상태"),
            "員工": ("員工","员工","Staff","スタッフ","직원"),
            "部門": ("部門","部门","Department","部門","부서"),
            "出勤日數": ("出勤日數","出勤日数","Attendance Days","出勤日数","출근일수"),
            "假期": ("假期","假期","Leave","休暇","휴가"),
            "加班時數": ("加班時數","加班时数","Overtime Hours","残業時間","초과근무 시간"),
            "通知會計出糧": ("通知會計出糧","通知会计出粮","Notify Accounting for Payroll","経理へ給与通知","회계 급여 알림"),
            "事項": ("事項","事项","Item","事項","사항"),
            "到期日": ("到期日","到期日","Due Date","期限","기한"),
            "負責人": ("負責人","负责人","Owner","担当者","담당자"),
            "提醒": ("提醒","提醒","Reminder","リマインダー","알림"),
        }
        def _col_label(c):
            _t = _COL_LABELS.get(str(c))
            return _t[_LANG_IDX.get(_lang, 0)] if _t else str(c)
        _UI = {
            "sort": ("排序","排序","Sort","並び替え","정렬"),
            "asc": ("升序","升序","Ascending","昇順","오름차순"),
            "desc": ("降序","降序","Descending","降順","내림차순"),
            "gen_docs": ("生成文件","生成文件","Generate Documents","書類生成","문서 생성"),
            "dl_invoice": ("下載發票","下载发票","Download Invoice","請求書ダウンロード","청구서 다운로드"),
            "dl_delivery": ("下載送貨單","下载送货单","Download Delivery Note","納品書ダウンロード","배송서 다운로드"),
            "dl_production": ("下載生產單/送貨清單","下载生产单/送货清单","Download Production/Delivery List","生産/配送リスト","생산/배송 목록"),
            "total": ("總額","总额","Total","合計","합계"),
            "sales_service": ("銷售 — 其他產品 / 服務","销售 — 其他产品 / 服务","Sales — Other Products / Services","販売 — その他製品/サービス","판매 — 기타 제품/서비스"),
            "sales_casket": ("銷售 — 棺材","销售 — 棺材","Sales — Caskets","販売 — 棺","판매 — 관"),
            "finance": ("財務 — 入數對單","财务 — 入数对单","Finance — Entries & Reconciliation","財務 — 入力・照合","재무 — 입력 및 대조"),
            "marketing": ("市場推廣工作台 — 活動 / 名單 / 成效","市场推广工作台 — 活动 / 名单 / 成效","Marketing Workbench — Campaigns / Leads / Results","マーケティング — キャンペーン/リード/成果","마케팅 — 캠페인/리드/성과"),
            "procurement": ("採購工作台 — 入貨批核 / 出貨備貨 / 合約報價","采购工作台 — 供应商 / 采购 / 收货","Procurement Workbench — Suppliers / Orders / Delivery","調達 — 仕入先/発注/納品","구매 — 공급업체/주문/납품"),
            "hr": ("人力資源工作台 — 入職流程 / 員工 / 考勤","人力资源工作台 — 员工 / 考勤 / 假期 / 强积金","HR Workbench — Staff / Attendance / Leave / MPF","人事 — スタッフ/勤怠/休暇/MPF","인사 — 직원/근태/휴가/MPF"),
            "admin_dept": ("行政工作台 — 合約管理 / 到位安排 / 到期提醒","行政工作台 — 合约 / 审批 / 到期提醒","Admin Workbench — Contracts / Approvals / Expiry Reminders","管理 — 契約/承認/期限リマインダー","행정 — 계약/승인/만기 알림"),
        }
        def _ui(k):
            return _UI[k][_LANG_IDX.get(_lang, 0)]
        _show_depts = [_dept_view]
        if _dept_view == "Finance":
            _fin_opts = ((["待確認收款","待付款","錄入報表"] if _demo_mode() else ["交易的附件上傳","待確認收款","待付款","錄入報表"]) if _dept_perm("Finance") != "無" else []) + \
                        (["做賬"] if _perm("做賬") != "無" and (_pkg_has("bookkeeping") or _demo_mode()) else [])
            if st.session_state.get("fin_page") not in _fin_opts:
                st.session_state["fin_page"] = _fin_opts[0] if _fin_opts else "錄入報表"
            st.radio("財務工作台", _fin_opts, horizontal=True, key="fin_page", on_change=_keep_workbench_page)
            if _logged_ok_now or _is_admin:
                st.session_state["_desired_fin"] = st.session_state.get("fin_page")
        if _dept_view == "Sales":
            # 棺材係 Sales 入面第二個工作台, 唔係獨立部門 (部門權限照舊)
            _sales_kind = st.radio(_tr("銷售工作台"), ["其他產品 / 服務", "棺材", "客戶資料", "月結表", "價格表", "中轉站"],
                                   horizontal=True, key="sales_kind", format_func=_tr, on_change=_keep_workbench_page)
            _show_depts = [{"其他產品 / 服務": "Sales", "棺材": "Sales棺材",
                            "客戶資料": "CRM", "月結表": "月結", "價格表": "價格表", "中轉站": "中轉站"}[_sales_kind]]
        # 跨部門流程子頁：入貨/出貨/HR入職/Admin合約用專用流程頁，
        # 原有通用表保留做紀錄頁，唔會冇咗舊數據。
        if _dept_view in ("Procurement", "HR", "Admin"):
            _wf_contracts = _fn("workflow_ui", "render_contracts")
            _wf_inbound = _fn("workflow_ui", "render_inbound")
            _wf_onboard = _fn("workflow_ui", "render_onboard")
            _wf_outbound = _fn("workflow_ui", "render_outbound")
            if _dept_view == "Procurement":
                _wf_page = st.radio("採購", ["入貨流程", "出貨備貨", "合約Quotation",
                                             "供應商/採購紀錄"],
                                    horizontal=True, key="proc_page", on_change=_keep_workbench_page)
                if _wf_page == "入貨流程":
                    _wf_inbound(_wf_ctx()); _show_depts = []
                elif _wf_page == "出貨備貨":
                    _wf_outbound(_wf_ctx()); _show_depts = []
                elif _wf_page == "合約Quotation":
                    _wf_contracts(_wf_ctx(), quotation_view=True); _show_depts = []
            elif _dept_view == "HR":
                _hr_opts = ["入職流程"] + (["員工/考勤/假期/MPF"]
                                           if _dept_perm("HR") != "無" or _is_admin else [])
                _wf_page = st.radio("人力資源", _hr_opts, horizontal=True, key="hr_page", on_change=_keep_workbench_page)
                if _wf_page == "入職流程":
                    _wf_onboard(_wf_ctx()); _show_depts = []
            else:
                _wf_page = st.radio("行政", ["合約管理", "新員工到位安排", "事項跟進"],
                                    horizontal=True, key="admin_page", on_change=_keep_workbench_page)
                if _wf_page == "合約管理":
                    _wf_contracts(_wf_ctx()); _show_depts = []
                elif _wf_page == "新員工到位安排":
                    _wf_onboard(_wf_ctx(), admin_view=True); _show_depts = []
        for _dept_idx, _d in enumerate(_show_depts):
            _title, _cols = _dept_pages[_d]
            if _d == "Sales": _title = _ui("sales_service")
            if _d == "Sales棺材": _title = _ui("sales_casket")
            if _d in ("Finance","Marketing","Procurement","HR","Admin"): _title = _ui({"Finance":"finance","Marketing":"marketing","Procurement":"procurement","HR":"hr","Admin":"admin_dept"}[_d])
            _title = _labels_text(_title)
            _fin_page = st.session_state.get("fin_page", "錄入報表") if _d == "Finance" else ""
            _fin_report = _d != "Finance" or _fin_page == "錄入報表"
            if _d != "Finance":
                st.subheader(_title)
            _key = f"dept_{_d}"
            # 版本失效（其他頁/用戶 save bump）: 清走舊 session 表重載，
            # 自己 save 嗰陣版本已同步，唔會清走啱啱開嘅單。
            if (_key in st.session_state
                    and st.session_state.get(f"_dept_ver_{_d}", -1)
                    != _WS_VERSION.get(_d, 0)
                    and st.session_state.get(f"drive_loaded_{_d}") is True):
                st.session_state.pop(_key, None)
                st.session_state.pop(f"drive_loaded_{_d}", None)
            if _key not in st.session_state or st.session_state.get(f"drive_loaded_{_d}") is not True:
                st.session_state[f"drive_loaded_{_d}"] = True
                _drive = _drive_worksheet("get_worksheet", _d)
                if _drive and _drive.get("csv"):
                    import io as _io
                    st.session_state[_key] = pd.read_csv(_io.StringIO(_drive["csv"]), dtype=str).fillna("")
                elif _d == "中轉站":
                    st.session_state[_key] = pd.DataFrame([DEFAULT_TRANSFER_STATION])
                elif _d == "價格表":
                    _rows=[]
                    for _cat,_opts in [("款式",STYLE_PRICE),("箱形",BOX_PRICE),("尺寸",SIZE_PRICE),("瞻仰鏡架",MIRROR_PRICE),("棺材保護套",COVER_PRICE)]:
                        for _item,_price in _opts.items(): _rows.append({"類別":_cat,"項目":_item,"價錢":_price})
                    _rows += [{"類別":"名牌","項目":"要","價錢":150},{"類別":"名牌","項目":"不要","價錢":0},{"類別":"把手","項目":"要","價錢":0},{"類別":"把手","項目":"不要","價錢":0}]
                    _rows += [{"類別":"襯布","項目":c,"價錢":0} for c in ["白色","香檳色","黃色","白色 / 香檳色"]]
                    st.session_state[_key] = pd.DataFrame(_rows)
                else:
                    st.session_state[_key] = pd.DataFrame([{c: "" for c in _cols}])
                st.session_state[f"_dept_ver_{_d}"] = _WS_VERSION.get(_d, 0)
                st.session_state[f"_dept_ts_{_d}"] = _time.time()
            if _d == "CRM" and "客戶名稱" not in st.session_state[_key].columns:
                _crm_map = {"Customer":"客戶名稱","Address":"地址","Address 2":"地址2","Country":"國家/地區","Tel":"電話","Email":"電郵","Attn":"聯絡人"}
                _cdf = st.session_state[_key].rename(columns=_crm_map)
                for _c in CRM_COLS:
                    if _c not in _cdf.columns: _cdf[_c] = ""
                _keep = [NO, TX_ID] + CRM_COLS + [ATTACHMENT]
                for _c in _keep:
                    if _c not in _cdf.columns: _cdf[_c] = ""
                st.session_state[_key] = ensure_workbench(_cdf[_keep])
            if _d == "CRM":
                _cdf2 = st.session_state[_key].copy()
                for _c in CRM_COLS:
                    if _c not in _cdf2.columns: _cdf2[_c] = ""
                if "Sub" not in _cdf2.columns: _cdf2.insert(2, "Sub", "")
                _counts = {}
                for _i, _r in enumerate(_cdf2.to_dict("records")):
                    _base = str(_r.get("簡稱") or _r.get("客戶名稱") or "").strip()
                    if not _base or _base in ("None","nan"): continue
                    _counts[_base] = _counts.get(_base, 0) + 1
                    if not str(_r.get("Sub") or "").strip() or str(_r.get("Sub")).strip() in ("None","nan"):
                        _cdf2.iat[_i, _cdf2.columns.get_loc("Sub")] = f"{_base}_{_counts[_base]}"
                _subs = [str(v).strip() for v in _cdf2["Sub"] if str(v).strip() not in ("","None","nan")]
                _dup_subs = sorted({v for v in _subs if _subs.count(v) > 1})
                if _dup_subs: st.warning("Sub 重複：" + ", ".join(_dup_subs))
                st.session_state[_key] = ensure_workbench(_cdf2)
            st.session_state[_key] = ensure_workbench(st.session_state[_key])
            _up = None
            _bank_top = None
            if _fin_report:
                _top1, _top2, _top3 = st.columns(3)
                _up = None if _demo_mode() else _top1.file_uploader(_tr("上載 CSV"), type=["csv"], key=f"upload_{_d}")
                _top2.markdown("　")
                _top2.download_button("⬇ " + _tr("下載 CSV") + " (" + _DL_NAME.get(_d, "worksheet") + ")", use_container_width=True, data=csv_download_bytes(strip_date_times(st.session_state[_key])),
                                      file_name=_dl_file(_d), mime="text/csv", key=f"dl_top_{_d}",
                                      on_click=_log_action, args=(f"下載 {_d} CSV", f"{_d}.csv"))
                if _d == "Finance":
                    _bank_top = None if _demo_mode() else _top3.file_uploader(_tr("上載銀行月結單 (PDF)"), type=["pdf"], key=f"bank_top_{_d}")
            if _up is None:
                st.session_state.pop(f"upload_seen_{_d}", None)
            if _bank_top is not None and st.session_state.get("bank_seen") != (_bank_top.name, _bank_top.size):
                st.session_state.bank_seen = (_bank_top.name, _bank_top.size)
                try:
                    parse_bank_statement_pdf = _fn("finance_tools", "parse_bank_statement_pdf")
                    st.session_state[_key] = ensure_workbench(parse_bank_statement_pdf(_bank_top.getvalue()))
                    _drive_worksheet("save_worksheet", _d, st.session_state[_key].to_csv(index=False))
                    _log_action("上載 bank statement PDF",
                                f"{_bank_top.name} | {len(st.session_state[_key])} 行")
                    st.success(f"{_bank_top.name}: {len(st.session_state[_key])} rows"); st.rerun()
                except Exception as _e:
                    st.error(str(_e))
            if _up is not None and st.session_state.get(f"upload_seen_{_d}") != (_up.name, _up.size, _up.file_id if hasattr(_up,"file_id") else ""):
                st.session_state[f"upload_seen_{_d}"] = (_up.name, _up.size, _up.file_id if hasattr(_up,"file_id") else "")
                _expect = _DL_NAME.get(_d)
                _prefix = _up.name.lower().rsplit(".",1)[0].split("_")[0].split("-")[0].split(" ")[0]
                if _expect and _prefix in set(_DL_NAME.values()) and _prefix != _expect:
                    st.error(f"呢個檔案係 {_prefix} 嘅，唔係呢頁（{_expect}）。冇入錯頁，請去返 {_prefix} 嗰頁上載。")
                try:
                    if _expect and _prefix in set(_DL_NAME.values()) and _prefix != _expect:
                        raise ValueError("upload page mismatch")
                    # 全部欄以文字讀入: 數量/單價等數字欄若讀成 integer,
                    # data_editor 嘅 TextColumn 會唔相容而出 StreamlitAPIException
                    # (上載後出 error、refresh 由 Drive 以文字讀返就冇事, 就係呢個原因)
                    _new = unguard_df(pd.read_csv(_up, dtype=str).fillna("")) if _up.name.lower().endswith(".csv") else unguard_df(pd.read_excel(_up, dtype=str).fillna(""))
                    # 上載完全取代原有: 唔合併、唔保留舊行、系統有但 CSV 冇嘅欄唔保留
                    st.session_state[_key] = replace_from_upload(_new); st.session_state.pop(f"editor_{_d}", None)
                    _saved = _drive_worksheet("save_worksheet", _d, st.session_state[_key].to_csv(index=False))
                    if _d == "Sales":
                        # 上載完全取代: 明細跟上載行重新遷移, 唔留舊明細對錯數
                        _legacy_up = _fn("order_lines", "legacy_line")
                        _lrows_up = _fn("order_lines", "line_rows_for_table")
                        _all_lines = []
                        for _orow in st.session_state[_key].to_dict("records"):
                            _all_lines += _lrows_up(_orow, [_legacy_up(_orow)], "CSV上載遷移")
                        save_lines(pd.DataFrame(_all_lines))
                    _log_action(f"上載 {_d} CSV（完全取代）", f"{_up.name} | {len(st.session_state[_key])} 行")
                    if _saved and _saved.get("ok"):
                        st.success(f"{_up.name}: 已完全取代，共 {len(st.session_state[_key])} 行")
                    else:
                        st.warning(f"{_up.name}: 已取代畫面資料，但未確認存入 Drive，請再撳儲存。")
                except ValueError:
                    pass
                except Exception as _e:
                    st.error(str(_e))
            if _d != "月結" and _fin_report:
                with st.form(key=f"addcol_form_{_d}"):
                    _new_col = st.text_input(_tr("新增欄位"), placeholder=_tr("欄位名"))
                    if st.form_submit_button(_tr("＋ 加欄")) and _new_col.strip():
                        if _new_col.strip() not in st.session_state[_key].columns:
                            _df_new = st.session_state[_key].copy()
                            _df_new[_new_col.strip()] = ""
                            st.session_state[_key] = _df_new
                            _log_action(f"{_d} 新增欄位", _new_col.strip())
                        st.rerun()
                _rm1, _rm2 = st.columns([3, 1])
                # 刪除欄下拉只列畫面見到嘅欄: 供應商表隱藏咗嘅出貨
                # 欄位唔好喺下拉出現俾人誤刪/混淆。
                if _d == "Procurement":
                    _sup_map0 = {"Supplier":"供應商","供應商名稱":"供應商","Item":"項目","項目名稱":"項目","Quote":"報價","報價金額":"報價","PO No.":"採購單","採購單編號":"採購單","收貨":"收貨狀態","Delivery Date":"交貨日期","Payment Status":"付款狀態"}
                    _sdf0 = st.session_state[_key].rename(columns={k:v for k,v in _sup_map0.items() if k in st.session_state[_key].columns and v not in st.session_state[_key].columns})
                    for _c0 in _cols:
                        if _c0 not in _sdf0.columns: _sdf0[_c0] = ""
                    st.session_state[_key] = ensure_workbench(_sdf0)
                _rm_opts = [c for c in st.session_state[_key].columns
                            if c not in MANAGED_COLS
                            and (_d != "Procurement" or c in _cols)]
                _rm_col = _rm1.selectbox(_tr("刪除欄位"), _rm_opts or ["（冇）"], key=f"rmcol_{_d}", format_func=_col_label)
                _rm2.markdown("　")
                if _rm2.button(_tr("刪除欄"), key=f"rmbtn_{_d}", use_container_width=True) and _rm_col in st.session_state[_key].columns:
                    st.session_state[_key] = st.session_state[_key].drop(columns=[_rm_col])
                    _log_action(f"{_d} 刪除欄位", _rm_col)
                    st.rerun()
                st.session_state[_key] = ensure_workbench(st.session_state[_key])
            _cols_order = ["No.", TX_ID] + [c for c in st.session_state[_key].columns if c not in ("No.", TX_ID)]
            st.session_state[_key] = st.session_state[_key][_cols_order]
            if _d == "Sales棺材":
                # 舊欄名遷移 + price list 自動計單價/總額 (唔使人手填)
                _mig = {"箱形$": "箱形", "尺寸$": "尺寸", "瞻仰鏡架$": "瞻仰鏡架",
                        "名牌$": "名牌", "保護套$": "棺材保護套"}
                _dfm = st.session_state[_key].copy()
                for _old, _new in _mig.items():
                    if _old in _dfm.columns and _new not in _dfm.columns:
                        _dfm = _dfm.rename(columns={_old: _new})
                for _c in _dept_pages["Sales棺材"][1]:
                    if _c not in _dfm.columns:
                        _dfm[_c] = ""
                _prices = [casket_total(_r) for _r in _dfm.to_dict("records")]
                _dfm["單價(自動)"] = [f"{u:,.0f}" if u else "" for u, _, _ in _prices]
                _dfm["總額(自動)"] = [f"{t:,.0f}" if t else "" for _, t, _ in _prices]
                # INV NO. 2026_1201_LAHK_GL / 生產單 HK26GL0057, 只填空白, 已有唔改
                _crm_abbr = {}
                if "dept_CRM" in st.session_state:
                    for _r in st.session_state["dept_CRM"].to_dict("records"):
                        _nm = str(_r.get("客戶名稱") or _r.get("中文公司名稱") or _r.get("簡稱") or "").strip()
                        _ab = str(_r.get("簡稱") or _r.get("公司簡稱") or "").strip()
                        if _nm and _ab: _crm_abbr[_nm] = _ab.upper()
                _month_seq, _year_seq = {}, {}
                for _i, _r in enumerate(_dfm.to_dict("records")):
                    _dt = pd.to_datetime(_r.get("訂購日期"), errors="coerce")
                    _cust = str(_r.get("客戶") or "").strip()
                    if pd.isna(_dt) or not _cust or _cust == "None": continue
                    _mk, _yk = (_dt.year, _dt.month), _dt.year
                    _month_seq[_mk] = _month_seq.get(_mk, 0) + 1
                    _year_seq[_yk] = _year_seq.get(_yk, 0) + 1
                    _abbr = "".join(ch for ch in (_crm_abbr.get(_cust) or "".join(w[0] for w in _cust.split() if w)) if ch.isalpha())[:2].upper() or "XX"
                    if not str(_r.get("INV NO.") or "").strip() or str(_r.get("INV NO.")).strip() == "None" or "(" in str(_r.get("INV NO.")) or "GLP" in str(_r.get("INV NO.")):
                        _dfm.iat[_i, _dfm.columns.get_loc("INV NO.")] = f"{_dt.year}_{_dt.month:02d}{_month_seq[_mk]:02d}_LAHK_{_abbr}"
                    if not str(_r.get("生產單編號") or "").strip() or str(_r.get("生產單編號")).strip() == "None" or "(" in str(_r.get("生產單編號")) or "GLP" in str(_r.get("生產單編號")):
                        _dfm.iat[_i, _dfm.columns.get_loc("生產單編號")] = f"HK{str(_dt.year)[-2:]}{_abbr}{_year_seq[_yk]:04d}"
                    if not str(_r.get("Date of INV") or "").strip() or str(_r.get("Date of INV")).strip() == "None":
                        _dfm.iat[_i, _dfm.columns.get_loc("Date of INV")] = _dt.strftime("%Y-%m-%d")
                st.session_state[_key] = ensure_workbench(_dfm)
                for _w in sorted({w for _, _, ws in _prices for w in ws}):
                    st.warning(_w)
            if _d != "月結" and _fin_report:
                _f1, _f2, _f3 = st.columns([1, 2, 1])
                _fcol = _f1.selectbox(_tr("公式欄位"), list(st.session_state[_key].columns), key=f"filtercol_{_d}", format_func=_col_label)
                _fexpr = _f2.text_input("公式（例：Bank Saving HKD * -1）", key=f"fexpr_{_d}")
                if _f3.button(_tr("套用公式"), key=f"fapply_{_d}") and _fexpr.strip():
                    try:
                        _dfx = st.session_state[_key].copy()
                        for _c in _dfx.columns:
                            _dfx[_c] = pd.to_numeric(_dfx[_c], errors="ignore")
                        st.session_state[_key][_fcol] = _dfx.eval(_fexpr)
                        _log_action(f"{_d} 套用公式", f"{_fcol} = {_fexpr}")
                        st.success("公式已套用"); st.rerun()
                    except Exception as _e:
                        st.error(str(_e))
            if _d == "Sales":
                # 必需欄補齊（包 Payment due/Currency/Invoice Date 等）:
                # 上載表缺欄嗰陣表單冇嗰格填，填咗都存唔入（到期日未保存）。
                # 選擇器/表格/表單同一套欄位, 唔可以唔見。
                st.session_state[_key] = ensure_workbench(ensure_columns(
                    st.session_state[_key],
                    _dept_pages["Sales"][1] + ["項目名稱"]))
                # 列表金額唔好出 0: Amt 空白/0 但明細合計或數量×單價有數，
                # 回填快取顯示（真源明細唔郁，儲存嗰陣一齊存返）。
                _amt_zero = [i for i, r in enumerate(
                    st.session_state[_key].to_dict("records"))
                    if not _safe_num(r.get("Amt"))]
                if _amt_zero:
                    try:
                        _lmap_amt = _fn("order_lines", "lines_by_tx")
                        _lt_amt = _fn("order_lines", "lines_total")
                        _ml_amt = _fn("order_lines", "meaningful_lines")
                        _lmap = _lmap_amt(lines_df().to_dict("records"))
                    except Exception:
                        _lmap = {}
                    _df_amt = st.session_state[_key]
                    for _i in _amt_zero:
                        _r = _df_amt.iloc[_i].to_dict()
                        _calc = _lt_amt(_ml_amt(
                            _lmap.get(str(_r.get(TX_ID) or "").strip(), []))) \
                            or round(_safe_num(_r.get("Qty")) *
                                     _safe_num(_r.get("Unit Price")), 2)
                        if _calc:
                            _set_cell(_df_amt, _i, "Amt", f"{_calc:,.2f}")
                    st.session_state[_key] = _df_amt
            if _d == "Sales棺材":
                st.session_state[_key] = ensure_workbench(ensure_columns(
                    st.session_state[_key],
                    _dept_pages["Sales棺材"][1] + ["項目名稱", "Payment due",
                                                   "單價（自動）", "總額（自動）",
                                                   # 部分付款要入到金額+日期，
                                                   # 唔好得返 Paid 狀態一格
                                                   "付款金額", "付款日期"]))
                # 總額半形/全形括號欄同步，邊邊有數列表都唔出 0
                _df_c = st.session_state[_key]
                for _i, _r in enumerate(_df_c.to_dict("records")):
                    _half = _safe_num(_r.get("總額(自動)"))
                    _full = _safe_num(_r.get("總額（自動）"))
                    if _half and not _full:
                        _set_cell(_df_c, _i, "總額（自動）", f"{_half:,.2f}")
                    elif _full and not _half:
                        _set_cell(_df_c, _i, "總額(自動)", f"{_full:,.2f}")
                st.session_state[_key] = _df_c
            if _d in ("Sales", "Sales棺材") and len(st.session_state[_key]):
                from pivot_tools import enrich_payment as _enrich_wb
                # 傳訂單明細 + 狀態/已付金額/日期/Amt 一齊抄返列表:
                # 以成張 invoice 計部分付款，Amt 空白跟明細合計補，
                # 唔好列表狀態部分付款但已付金額/總額空白、詳情又另一套。
                _enriched = _enrich_wb(
                    st.session_state[_key],
                    receipts_df().to_dict("records"),
                    lines_df().to_dict("records") if _d == "Sales" else None)
                for _sc in ("Status", "Paid", "狀態", "Paid Amount",
                            "付款金額", "已收金額", "Paid date", "付款日期",
                            "Amt", "總額(自動)", "總額（自動）"):
                    if _sc in st.session_state[_key].columns \
                            and _sc in _enriched.columns:
                        st.session_state[_key][_sc] = _enriched[_sc].values
                # 只保留一個付款狀態: 虛擬欄唔入儲存表, 舊欄顯示名已改付款狀態
                st.session_state[_key] = st.session_state[_key].drop(
                    columns=[c for c in ("付款狀態", "累計已收", "剩餘金額",
                                         "訂單總額")
                             if c in st.session_state[_key].columns])
            if _d == "Procurement":
                # 供應商/採購紀錄只顯示採購欄位: 舊表混入出貨單欄位
                # (出貨編號/客戶/送貨...) 唔好出街; 同義欄映射返標準欄,
                # 原始其他欄保留喺 session 表唔刪數據, 只收窄顯示/編輯欄。
                _sup_map = {"Supplier":"供應商","供應商名稱":"供應商","Item":"項目","項目名稱":"項目","Quote":"報價","報價金額":"報價","PO No.":"採購單","採購單編號":"採購單","收貨":"收貨狀態","Delivery Date":"交貨日期","Payment Status":"付款狀態"}
                _sdf = st.session_state[_key].rename(columns={k:v for k,v in _sup_map.items() if k in st.session_state[_key].columns and v not in st.session_state[_key].columns})
                for _c in _cols:
                    if _c not in _sdf.columns: _sdf[_c]=""
                st.session_state[_key] = ensure_workbench(_sdf)
            _all_cols = list(st.session_state[_key].columns)
            if _d == "Procurement":
                _all_cols = [c for c in _all_cols if c in ([NO,TX_ID]+_cols+[ATTACHMENT])]
            if _d == "CRM":
                _lang_view = st.radio(_tr("內容語言"), ["繁中", "簡中", "英文"], horizontal=True, key="crm_lang_view")
                _hide = {"繁中": ["英文公司名稱","英文地址","簡體公司名稱","簡體地址"],
                         "簡中": ["客戶名稱","地址","地址2","中文公司名稱","英文公司名稱","英文地址"],
                         "英文": ["客戶名稱","地址","地址2","中文公司名稱","簡體公司名稱","簡體地址"]}[_lang_view]
                st.session_state["crm_hide_cols"] = _hide
                _all_cols = [c for c in _all_cols if c not in _hide]
            _show_cols = (st.multiselect(_tr("顯示欄位"), _all_cols,
                                        default=_all_cols, key=f"showcols_{_d}_{abs(hash(tuple(_all_cols)))%999999}", format_func=_col_label)
                          if _fin_report else list(_all_cols))
            if _d == "Finance" and _fin_page == "交易的附件上傳":
                _inv_info = _fn("finance_tools", "invoice_info")
                st.markdown("**入 Invoice No.，附件入返嗰張訂單**")
                st.caption("入 Invoice No. 後會顯示對應訂單；上載嘅附件會出現喺嗰張訂單嗰行 Attachment，"
                           "喺下面點擊檔名即可查看／下載。附件檔案本身目前只存於本次登入，"
                           "重新整理後檔案消失（訂單行嘅檔名記錄會保留）。")
                _att_inv = st.text_input("Invoice No.", key="fin_att_inv",
                                         placeholder="例：2026_1201_LAHK_GL").strip()
                if _att_inv:
                    _info = _inv_info(order_dfs(), _att_inv)
                    if not _info:
                        st.warning(f"搵唔到 Invoice No.「{_att_inv}」嘅訂單，請檢查編號；未搵到之前唔會上載去任何訂單。")
                    else:
                        st.caption(f"訂單：{_info['invoice']}｜客戶：{_info['customer'] or '（未填）'}｜"
                                   f"金額：{_info['currency']} {_info['amount']:,.2f}｜"
                                   f"{'棺材' if _info['dept'] == 'Sales棺材' else '其他產品 / 服務'}")
                        _odf = load_dept_df(_info["dept"])
                        _tx_id = str(_odf.loc[_info["index"][0], TX_ID])
                        _store = st.session_state.setdefault(f"attachments_{_info['dept']}", {})
                        _seen_key = f"att_seen_{_info['dept']}_{_tx_id}"
                        _att_files = st.file_uploader("為此訂單加入附件（可多份，任何檔案類型）",
                                                      accept_multiple_files=True,
                                                      key=f"attup_inv_{_tx_id}")
                        if _att_files:
                            _seen = st.session_state.setdefault(_seen_key, set())
                            _fresh = [(f.name, f.getvalue()) for f in _att_files
                                      if file_key(f.name, f.getvalue()) not in _seen]
                            for _fn, _fb in _fresh:
                                _seen.add(file_key(_fn, _fb))
                            if _fresh:
                                _store[_tx_id], _added = merge_attachments(_store.get(_tx_id, []), _fresh)
                                import base64 as _b64u
                                for _fn, _fb in _fresh:
                                    _drive_attachment("upload_tx_attachment", _info["dept"], _tx_id,
                                                      filename=_fn, content_b64=_b64u.b64encode(_fb).decode())
                                for _idx in _info["index"]:
                                    _odf.at[_idx, ATTACHMENT] = attachment_names(_store[_tx_id])
                                st.session_state[f"dept_{_info['dept']}"] = ensure_workbench(_odf)
                                _drive_worksheet("save_worksheet", _info["dept"],
                                                 st.session_state[f"dept_{_info['dept']}"].to_csv(index=False))
                                _log_action("附件入訂單", f"{_att_inv} | " + ", ".join(_fn for _fn, _ in _fresh))
                                st.success(f"{_att_inv}：已加入 {_added} 份附件，訂單嗰行 Attachment 已更新")
                        else:
                            st.session_state.pop(_seen_key, None)
                        if _store.get(_tx_id):
                            st.caption("此訂單附件（點擊查看／下載）：")
                            for _fn, _fb in list(_store[_tx_id]):
                                _dl_col, _rm_col = st.columns([5, 1])
                                _dl_col.download_button(_fn, data=_fb, file_name=_fn,
                                                        key=f"attdl_inv_{_tx_id}_{file_key(_fn, _fb)[:12]}")
                                if _rm_col.button(T("remove"), key=f"attrm_inv_{_tx_id}_{file_key(_fn, _fb)[:12]}"):
                                    _store[_tx_id] = [(n, b) for n, b in _store[_tx_id]
                                                      if file_key(n, b) != file_key(_fn, _fb)]
                                    for _idx in _info["index"]:
                                        _odf.at[_idx, ATTACHMENT] = attachment_names(_store[_tx_id])
                                    st.session_state[f"dept_{_info['dept']}"] = ensure_workbench(_odf)
                                    _drive_worksheet("save_worksheet", _info["dept"],
                                                     st.session_state[f"dept_{_info['dept']}"].to_csv(index=False))
                                    st.rerun()
                        elif clean_att := str(_odf.loc[_info["index"][0], ATTACHMENT] or "").strip():
                            st.caption(f"訂單行已有附件記錄：{clean_att}（檔案本身不在本次登入，需重新上載先睇到）")
            elif _d not in ("CRM","月結","價格表","Sales","Sales棺材","Finance"):
                st.markdown("**" + T("tx_attachments") + "**")
                st.caption(T("tx_attachments_note"))
                _att1, _att2 = st.columns([1, 3])
                _att_row = _att1.number_input(T("tx_row"), min_value=1, value=1, key=f"attrow_{_d}")
                if int(_att_row) > len(st.session_state[_key]):
                    st.session_state[_key] = pad_rows(st.session_state[_key], int(_att_row))
                _att_pos = int(_att_row) - 1
                _tx_id = str(st.session_state[_key].iloc[_att_pos][TX_ID])
                _store = st.session_state.setdefault(f"attachments_{_d}", {})
                _seen_key = f"att_seen_{_d}_{_tx_id}"
                _att_files = _att2.file_uploader(T("tx_add_attachment"), accept_multiple_files=True, key=f"attup_{_d}_{_tx_id}")
                if _att_files:
                    _seen = st.session_state.setdefault(_seen_key, set())
                    _fresh = [(f.name, f.getvalue()) for f in _att_files if file_key(f.name, f.getvalue()) not in _seen]
                    for _fn, _fb in _fresh:
                        _seen.add(file_key(_fn, _fb))
                    if _fresh:
                        _store[_tx_id], _added = merge_attachments(_store.get(_tx_id, []), _fresh)
                        _df_att = st.session_state[_key].copy()
                        _set_cell(_df_att, _att_pos, ATTACHMENT, attachment_names(_store[_tx_id]))
                        st.session_state[_key] = _df_att
                        _log_action(f"{_d} 加 transaction 附件",
                                    f"No. {int(_att_row)} | " + ", ".join(_fn for _fn, _ in _fresh))
                        st.success(f"No. {int(_att_row)}: +{_added}")
                else:
                    st.session_state.pop(_seen_key, None)
                if _store.get(_tx_id):
                    st.caption(T("tx_attachment_list").format(row=int(_att_row)))
                    for _fn, _fb in list(_store[_tx_id]):
                        _dl_col, _rm_col = st.columns([5, 1])
                        _dl_col.download_button(_fn, data=_fb, file_name=_fn, key=f"attdl_{_d}_{_tx_id}_{file_key(_fn, _fb)[:12]}",
                                                on_click=_log_action,
                                                args=(f"下載 {_d} transaction 附件", f"No. {int(_att_row)} | {_fn}"))
                        if _rm_col.button(T("remove"), key=f"attrm_{_d}_{_tx_id}_{file_key(_fn, _fb)[:12]}"):
                            _store[_tx_id] = [(n, b) for n, b in _store[_tx_id] if file_key(n, b) != file_key(_fn, _fb)]
                            _df_att = st.session_state[_key].copy()
                            _set_cell(_df_att, _att_pos, ATTACHMENT, attachment_names(_store[_tx_id]))
                            st.session_state[_key] = _df_att
                            _log_action(f"{_d} 刪除 transaction 附件", f"No. {int(_att_row)} | {_fn}")
                            st.rerun()
            if _d in ("Sales", "Sales棺材"):
                if "dept_CRM" not in st.session_state:
                    _crm_drive = _drive_worksheet("get_worksheet", "CRM")
                    if _crm_drive and _crm_drive.get("csv"):
                        import io as _io2
                        st.session_state["dept_CRM"] = ensure_workbench(pd.read_csv(_io2.StringIO(_crm_drive["csv"]), dtype=str).fillna(""))
                    else:
                        st.session_state["dept_CRM"] = ensure_workbench(pd.DataFrame([{c: "" for c in CRM_COLS}]))
                _cust_opts = customer_options(
                    st.session_state["dept_CRM"].to_dict("records"))
            if _d in ("Sales","Sales棺材","CRM") and len(st.session_state[_key]):
                _cp1,_cp2=st.columns(2)
                _cp_row=_cp1.number_input("複製邊一行做新訂單",min_value=1,max_value=len(st.session_state[_key]),value=1,key=f"copyrow_{_d}")
                if _cp2.button("複製成行",key=f"copybtn_{_d}"):
                    # 同表格下「複製成行」同一路徑: duplicate_row 俾新
                    # Transaction ID（舊做法原樣 concat 連 TX 都複製，
                    # 明細/附件綁錯單），即刻儲存 bump 版本清查詢快取，
                    # 唔好淨係改 session 令查詢答舊數、refresh 又唔見。
                    _src_idx_cp = int(_cp_row) - 1
                    _copied_cp, _new_idx_cp = duplicate_row(
                        st.session_state[_key], _src_idx_cp)
                    if _new_idx_cp >= 0:
                        _src_cp = st.session_state[_key].iloc[_src_idx_cp].to_dict()
                        st.session_state[_key] = _copied_cp
                        _drive_worksheet("save_worksheet", _d,
                                         _copied_cp.to_csv(index=False))
                        if _d == "Sales":
                            _lmap_cp2 = _fn("order_lines", "lines_by_tx")
                            _ol_cp2 = _fn("order_lines", "order_lines")
                            replace_order_lines(
                                _copied_cp.iloc[_new_idx_cp].to_dict(),
                                _ol_cp2(_src_cp, _lmap_cp2(
                                    lines_df().to_dict("records"))),
                                "複製訂單")
                        _log_action(f"{_d} 複製成行",
                                    f"第 {_src_idx_cp + 1} 行 -> 第 {_new_idx_cp + 1} 行")
                        st.session_state[f"clicked_row_{_d}"] = _new_idx_cp + 1
                    st.rerun()
            if _d == "月結":
                _rows=[]
                for _r in (st.session_state.get("dept_Sales", pd.DataFrame()).to_dict("records") if "dept_Sales" in st.session_state else []):
                    if str(_r.get("Customer") or "").strip() in ("","None"): continue
                    _rows.append({"客戶":_r.get("Customer"),"發票單號":_r.get("Invoice No."),"訂單日期":_r.get("Invoice Date"),"發票日期":_r.get("Invoice Date"),"貨幣":_r.get("Currency"),"金額":_r.get("Amt"),"發貨日期":"","已付/未付":_fn("payment_tools", "payment_state")(_r, _fn("payment_tools", "receipts_by_invoice")(receipts_df().to_dict("records")))["status"],"聯絡人":_r.get("Attn"),"備註":""})
                for _r in (st.session_state.get("dept_Sales棺材", pd.DataFrame()).to_dict("records") if "dept_Sales棺材" in st.session_state else []):
                    if str(_r.get("客戶") or "").strip() in ("","None"): continue
                    _rows.append({"客戶":_r.get("客戶"),"發票單號":_r.get("INV NO."),"訂單日期":_r.get("訂購日期"),"發票日期":_r.get("Date of INV"),"貨幣":"HKD","金額":_r.get("總額(自動)"),"發貨日期":_r.get("送貨日期"),"已付/未付":_fn("payment_tools", "payment_state")(_r, _fn("payment_tools", "receipts_by_invoice")(receipts_df().to_dict("records")))["status"],"聯絡人":_r.get("聯絡人"),"備註":_r.get("Remarks")})
                if _rows: st.session_state[_key]=ensure_workbench(pd.DataFrame(_rows))
                _m1,_m2,_m3,_m4 = st.columns(4)
                _m_companies = sorted({str(v).strip() for v in (st.session_state["dept_CRM"].get("客戶名稱", []) if "dept_CRM" in st.session_state else []) if str(v).strip() not in ("","None","nan")} | {str(v).strip() for v in st.session_state[_key].get("客戶", []) if str(v).strip() not in ("","None","nan")})
                _m_sel = _m1.multiselect("選公司（可多選）", _m_companies, key="monthly_companies")
                _m_dates = clearable_date_input(st, _m2, "開單日期範圍", value=(), key="monthly_dates")
                _m_contacts = sorted({str(v).strip() for v in st.session_state[_key].get("聯絡人", []) if str(v).strip() not in ("","None","nan")})
                _m_contact = _m4.multiselect(_tr("選聯絡人（可多選）"), _m_contacts, key="monthly_contacts")
                _m_paid = _m3.selectbox(_tr("付款狀態"), ["全部","已付","部分付款","未付"], key="monthly_paid", format_func=_tr)
                st.session_state["monthly_filter"] = (_m_sel, _m_dates, _m_paid, _m_contact)
                _mdf = st.session_state[_key].copy()
                if _m_sel: _mdf = _mdf[_mdf["客戶"].fillna("").astype(str).isin(_m_sel)]
                if isinstance(_m_dates,(list,tuple)) and len(_m_dates)==2:
                    _od = pd.to_datetime(_mdf.get("訂單日期"), errors="coerce")
                    _mdf = _mdf[(_od >= pd.Timestamp(_m_dates[0])) & (_od <= pd.Timestamp(_m_dates[1]))]
                if _m_paid != "全部":
                    _mdf = _mdf[_mdf.get("已付/未付", pd.Series("",index=_mdf.index)).fillna("").astype(str).str.strip() == _m_paid]
            _fcol, _fvals, _filt = _tr("全部欄位"), [], ""
            if _fin_report:
                _fc1,_fc2,_fc3,_fc4 = st.columns([2,2,2,1])
                _fcol = _fc1.selectbox(_tr("篩選欄位"), [_tr("全部欄位")]+list(st.session_state[_key].columns), key=f"xfiltercol_{_d}", format_func=lambda c: c if c == _tr("全部欄位") else _col_label(c))
                if _fcol != _tr("全部欄位"):
                    _opts = sorted({str(v) for v in st.session_state[_key][_fcol].fillna("") if str(v).strip() not in ("","None","nan")})
                    _fvals = _fc2.multiselect(_tr("篩選值（可多選）"), _opts, key=f"filtervals_{_d}_{_fcol}")
                _filt = _fc3.text_input(_tr("篩選關鍵字"), key=f"filter_{_d}", placeholder=_tr("輸入關鍵字篩選"))
                def _clear_filter(_dd=_d):
                    for _k in list(st.session_state.keys()):
                        if _k.startswith((f"xfiltercol_{_dd}", f"filtervals_{_dd}", f"filter_{_dd}")):
                            del st.session_state[_k]
                _fc4.markdown("　")
                _fc4.button(_tr("取消篩選"), key=f"clearfilter_{_d}", on_click=_clear_filter, use_container_width=True)
            _full_df = st.session_state[_key].copy()
            _mask = pd.Series(True, index=_full_df.index)
            if _fvals:
                _mask &= _full_df[_fcol].fillna("").astype(str).isin(_fvals)
            if _filt.strip():
                _cols_f = list(_full_df.columns) if _fcol==_tr("全部欄位") else [_fcol]
                _mask &= _full_df[_cols_f].fillna("").astype(str).apply(lambda r: any(_filt.strip().lower() in str(v).lower() for v in r), axis=1)
            if _d == "月結" and "monthly_filter" in st.session_state:
                _ms,_md,_mp,_mc = st.session_state["monthly_filter"]
                if _mc: _mask &= _full_df["聯絡人"].fillna("").astype(str).isin(_mc)
                if _ms: _mask &= _full_df["客戶"].fillna("").astype(str).isin(_ms)
                if isinstance(_md,(list,tuple)) and len(_md)==2:
                    _od = pd.to_datetime(_full_df.get("訂單日期"), errors="coerce")
                    _mask &= (_od >= pd.Timestamp(_md[0])) & (_od <= pd.Timestamp(_md[1]))
                if _mp != "全部":
                    _mask &= _full_df.get("已付/未付", pd.Series("",index=_full_df.index)).fillna("").astype(str).str.contains("已付" if _mp=="已付款" else "未付")
            _visible_idx = list(_full_df.index[_mask])
            if len(_visible_idx) < len(_full_df):
                st.caption(f"篩選中：顯示 {len(_visible_idx)} / {len(_full_df)} 行")
            _editor_df = (_full_df.loc[_visible_idx, _show_cols] if _show_cols else _full_df.loc[_visible_idx]).copy()
            _editor_df = strip_date_times(_editor_df)
            _sub_names = []
            if "dept_CRM" in st.session_state and "Sub" in st.session_state["dept_CRM"].columns:
                _sub_names = [str(v).strip() for v in st.session_state["dept_CRM"]["Sub"] if str(v).strip() not in ("","None","nan")]
            _cust_names = []
            if any(c in _editor_df.columns for c in ("客戶", "Customer")):
                if "dept_CRM" not in st.session_state:
                    _crm_drive2 = _drive_worksheet("get_worksheet", "CRM")
                    if _crm_drive2 and _crm_drive2.get("csv"):
                        import io as _io3
                        st.session_state["dept_CRM"] = ensure_workbench(pd.read_csv(_io3.StringIO(_crm_drive2["csv"]), dtype=str).fillna(""))
                    else:
                        st.session_state["dept_CRM"] = ensure_workbench(pd.DataFrame([{c: "" for c in CRM_COLS}]))
                _cust_names = []
                for _o in customer_options(st.session_state["dept_CRM"].to_dict("records")):
                    _nm = _o[0].split(" — ")[-1].strip()
                    if _nm and _nm not in _cust_names: _cust_names.append(_nm)
                for _cc in ("客戶", "Customer"):
                    if _cc in _editor_df.columns:
                        for _v in _editor_df[_cc].fillna("").astype(str):
                            _v = _v.strip()
                            if _v and _v not in ("None", "nan", "NaT") and _v not in _cust_names:
                                _cust_names.append(_v)
            _editor_df = _editor_df.loc[:, ~_editor_df.columns.duplicated()].replace({"None": "", "nan": "", "NaT": ""})
            # 除 No.(整數,已 disabled) 同日期欄外, 全部轉文字先入 data_editor:
            # 上載/Excel/舊 session 可能留低 integer/float 欄 (數量、單價、總額),
            # TextColumn 撞 integer 會出 StreamlitAPIException, 之後垂直填寫
            # 同計價都唔會再行。4300.0 顯示返 4300, 唔出小數尾。
            for _c in _editor_df.columns:
                if _c == NO or any(k in str(_c).lower() for k in ("date", "日期", "due")):
                    continue
                if not pd.api.types.is_object_dtype(_editor_df[_c]) and not pd.api.types.is_string_dtype(_editor_df[_c]):
                    _editor_df[_c] = _editor_df[_c].map(
                        lambda v: "" if pd.isna(v) else (f"{v:,.2f}" if isinstance(v,(float,int)) else str(v)))
            _copy_clicked = False
            if _fin_report:
                _tc1, _tc2, _tc3 = st.columns([4, 1, 1])
                _tc1.caption("㩒表格邊一行，下面修改內容就顯示嗰一行：")
                _copy_clicked = _tc2.button("📋 複製成行", key=f"copyrowbtn_{_d}_{_dept_idx}",
                                            help="複製已揀嗰一行做新行，再入去改") if _can_edit_dept and _d != "月結" else False
                _trash_clicked = _tc3.button("🗑️", key=f"trash_{_d}_{_dept_idx}", help="刪除已揀嗰一行") if _can_edit_dept else False
                _main_event = display_df(st, _editor_df, label_fn=_col_label,
                                           on_select="rerun", selection_mode="single-row",
                                           key=f"maintable_{_d}_{_dept_idx}")
                try:
                    _sel_rows = _main_event.selection.rows
                except Exception:
                    _sel_rows = []
                if _sel_rows:
                    # 篩選後嘅位置要對返原表行號
                    _pos = int(_sel_rows[0])
                    _sel_label = _visible_idx[_pos] if _pos < len(_visible_idx) else _pos
                    _sel_pos = list(_full_df.index).index(_sel_label) if _sel_label in list(_full_df.index) else _pos
                    st.session_state[f"clicked_row_{_d}"] = _sel_pos + 1
                    st.session_state[f"clicked_tx_{_d}"] = str(_full_df.iloc[_sel_pos].get(TX_ID,"") or "") if _sel_pos < len(_full_df) else ""
            if _fin_report and _trash_clicked:
                if not st.session_state.get(f"clicked_row_{_d}"):
                    st.warning("先㩒表格揀一行，再撳刪除。")
                else:
                    _del_tx = str(st.session_state.get(f"clicked_tx_{_d}") or "")
                    _del_idx = int(st.session_state[f"clicked_row_{_d}"]) - 1
                    if not _del_tx and 0 <= _del_idx < len(st.session_state[_key]):
                        _del_tx = str(st.session_state[_key].iloc[_del_idx].get(TX_ID, "") or "")
                    # 篩選中刪除: 確認面板即刻喺表格下方顯示, 唔受篩選隱藏;
                    # 用 Transaction ID 鎖定嗰行, 篩選位置變都唔會刪錯行。
                    if _del_tx:
                        st.session_state[f"pending_delete_{_d}"] = _del_tx
            # 刪除訂單/一行：兩步確認 + 權限再驗 + audit 連明細，唔一撳即刪
            _pending_tx = st.session_state.get(f"pending_delete_{_d}")
            if _fin_report and _pending_tx:
                _can_del = _fn("order_lines", "can_delete_order")
                _del_audit = _fn("order_lines", "delete_order_audit")
                _del_rows = _fn("order_lines", "delete_order_rows")
                _del_match = [i for i, r in enumerate(
                    st.session_state[_key].to_dict("records"))
                    if str(r.get(TX_ID) or "").strip() == str(_pending_tx).strip()]
                if not _del_match:
                    st.session_state.pop(f"pending_delete_{_d}", None)
                else:
                    _del_row = st.session_state[_key].iloc[_del_match[0]].to_dict()
                    _del_lines = []
                    if _d == "Sales":
                        _collect_del = _fn("order_lines",
                                           "collect_order_lines")
                        _del_lines, _merged_del = _collect_del(
                            _del_row, lines_df().to_dict("records"),
                            st.session_state[_key].to_dict("records"))
                    _del_lines_n = len(_del_lines)
                    _del_label = "訂單" if _d in ("Sales", "Sales棺材") else "一行"
                    st.warning(
                        f"確認刪除呢張{_del_label}？"
                        + _del_audit(_d, _del_row, _del_lines)
                        + "。刪除後表頭同明細一齊刪，唔可以復原。")
                    _dc1, _dc2, _dc3 = st.columns([2, 1, 1])
                    _del_confirm = _dc1.checkbox(
                        "我確認刪除，明白唔可以復原",
                        key=f"del_confirm_{_d}_{_pending_tx}")
                    if _dc2.button(f"確認刪除{_del_label}",
                                   key=f"del_go_{_d}_{_pending_tx}",
                                   disabled=not _del_confirm):
                        if not _can_del(_dept_perm(_dept_view)
                                        if _d in ("Sales", "Sales棺材") else
                                        ("可編輯" if _can_edit_dept else "只讀"),
                                        _is_admin):
                            st.error("你冇呢個部門嘅可編輯權限，唔可以刪除訂單。")
                        else:
                            _kept, _kept_lines, _deleted, _deleted_lines = \
                                _del_rows(st.session_state[_key].to_dict("records"),
                                          lines_df().to_dict("records")
                                          if _d == "Sales" else [],
                                          _pending_tx)
                            if _deleted is None:
                                st.error("搵唔到呢張訂單，未刪除。")
                            else:
                                st.session_state[_key] = ensure_workbench(
                                    pd.DataFrame(_kept,
                                                 columns=st.session_state[_key].columns))
                                _save_res = _drive_worksheet(
                                    "save_worksheet", _d,
                                    st.session_state[_key].to_csv(index=False))
                                if _d == "Sales":
                                    save_lines(pd.DataFrame(
                                        _kept_lines,
                                        columns=lines_df().columns))
                                _log_action(f"{_d} 刪除{_del_label}",
                                            _del_audit(_d, _deleted, _deleted_lines))
                                st.session_state.pop(f"pending_delete_{_d}", None)
                                st.session_state.pop(f"clicked_row_{_d}", None)
                                if _save_res and _save_res.get("ok"):
                                    st.success(f"已刪除{_del_label}（連明細 "
                                               f"{len(_deleted_lines)} 行）")
                                else:
                                    st.warning("已喺畫面刪除，但未確認存入 Drive，"
                                               "請再儲存一次。")
                                st.rerun()
                    if _dc3.button("取消刪除", key=f"del_cancel_{_d}_{_pending_tx}"):
                        st.session_state.pop(f"pending_delete_{_d}", None)
                        st.rerun()
            if _fin_report and _copy_clicked:
                if not st.session_state.get(f"clicked_row_{_d}"):
                    st.warning("先㩒表格揀一行，再撳複製成行。")
                else:
                    _src_idx = int(st.session_state[f"clicked_row_{_d}"]) - 1
                    _copied, _new_idx = duplicate_row(st.session_state[_key], _src_idx)
                    if _new_idx >= 0:
                        _src_order = st.session_state[_key].iloc[_src_idx].to_dict()
                        st.session_state[_key] = _copied
                        _drive_worksheet("save_worksheet", _d, _copied.to_csv(index=False))
                        if _d == "Sales":
                            _lmap_cp = _fn("order_lines", "lines_by_tx")
                            _ol_cp = _fn("order_lines", "order_lines")
                            replace_order_lines(_copied.iloc[_new_idx].to_dict(),
                                                _ol_cp(_src_order, _lmap_cp(lines_df().to_dict("records"))),
                                                "複製訂單")
                        _log_action(f"{_d} 複製成行", f"第 {_src_idx + 1} 行 -> 第 {_new_idx + 1} 行")
                        # 跳去新行垂直修改, 清走舊表單暫存避免顯示舊值
                        st.session_state[f"clicked_row_{_d}"] = _new_idx + 1
                        st.session_state[f"vmode_{_d}"] = "修改"
                        for _k in [k for k in list(st.session_state.keys())
                                   if k.startswith((f"vedit_{_d}_", f"editor_{_d}", f"maintable_{_d}"))]:
                            st.session_state.pop(_k, None)
                        st.success(f"已複製做第 {_new_idx + 1} 行，喺下面改完撳儲存修改。")
                        st.rerun()
            _edited_raw = _editor_df
            _cell_changes = count_cell_changes(
                _editor_df.fillna("").astype(str).values.tolist(),
                _edited_raw.fillna("").astype(str).values.tolist())
            if _cell_changes:
                _log_action(f"{_d} 表格修改", f"改咗 {_cell_changes} 格")
            if len(_visible_idx) < len(_full_df):
                _merged = _full_df.copy()
                for _pos, _idx in enumerate(_visible_idx):
                    if _pos < len(_edited_raw):
                        for _c in _edited_raw.columns:
                            _merged.at[_idx, _c] = _edited_raw.iloc[_pos][_c]
                if len(_edited_raw) > len(_visible_idx):
                    _merged = pd.concat([_merged, _edited_raw.iloc[len(_visible_idx):]], ignore_index=True)
                st.session_state[_key] = ensure_workbench(_merged)
            else:
                st.session_state[_key] = sync_editor(st.session_state[_key], _edited_raw)
            _edited = st.session_state[_key]
            if _d in ("Sales", "Sales棺材") and "項目名稱" not in _edited.columns:
                _edited["項目名稱"] = ""
                st.session_state[_key] = _edited
            if _d == "Finance" and "balance" in _edited:
                for _i,_r in _edited.iterrows():
                    _edited.at[_i,"balance"]=str(round(sum(_safe_num(_r.get(_c)) for _c in _edited.columns[12:] if _c != "Project Name"), 2))
                st.session_state[_key]=_edited
                if _cell_changes: _drive_worksheet("save_worksheet",_d,_edited.to_csv(index=False))
            if _d == "CRM":
                _prev = st.session_state.get("crm_prev_names", {})
                _now = {str(r[TX_ID]): str(r.get("客戶名稱") or r.get("中文公司名稱") or r.get("簡稱") or "").strip() for r in _edited.to_dict("records")}
                for _tx, _old in _prev.items():
                    _new_nm = _now.get(_tx, "")
                    if _old and _new_nm and _old != _new_nm:
                        for _dk, _col in (("dept_Sales","Customer"),("dept_Sales棺材","客戶"),("dept_月結","客戶")):
                            if _dk in st.session_state and _col in st.session_state[_dk].columns:
                                st.session_state[_dk][_col] = st.session_state[_dk][_col].replace({_old: _new_nm})
                        _log_action("客戶改名同步訂單", f"{_old} -> {_new_nm}")
                st.session_state["crm_prev_names"] = _now
            _att_rows = [i for i, r in _edited.iterrows()
                         if str(r.get(ATTACHMENT, "") or "").strip()]
            if _att_rows and _fin_report and _d not in ("Sales","Sales棺材"):
                with st.expander("📎 附件下載（揀邊一行）", expanded=True):
                    _att_idx = st.selectbox("邊一行嘅附件", _att_rows,
                        format_func=lambda i: f"No. {_edited.at[i, NO]} · {str(_edited.at[i, ATTACHMENT])[:60]}",
                        key=f"attdlrow_{_d}")
                    _attachment_downloads(_d, _edited.loc[_att_idx], f"attdl_{_d}_{_att_idx}")
            if _d not in ("CRM","Sales","Sales棺材","月結") and _fin_report:
                st.download_button(f"{_d} {T('download_csv')}", data=csv_download_bytes(strip_date_times(_edited)),
                                   file_name=_dl_file(_d), mime="text/csv", key=f"dl_{_d}_csv",
                                   on_click=_log_action, args=(f"下載 {_d} CSV", f"{_d}.csv"))
            # 每個工作頁做完都有儲存：儲存此工作頁 = 以而家張表為準（修改/刪除都反映）；
            # 加入已儲存紀錄之後 = 新行順序加入、舊行更新（import bank statement 用）
            if _can_edit_dept and _d != "月結" and _fin_report and st.button(_tr("儲存"), key=f"savepage_{_d}", use_container_width=True):
                _saved_key = f"saved_{_d}"
                st.session_state[_saved_key], _blank_n = save_snapshot(_edited)
                _drive_worksheet("save_worksheet", _d, st.session_state[_saved_key].to_csv(index=False))
                _log_action(f"{_d} 儲存此工作頁",
                            f"共 {len(st.session_state[_saved_key])} 行 | 空白行剔走 {_blank_n}")
                st.success(f"已儲存此工作頁，共 {len(st.session_state[_saved_key])} 行"
                           + (f"（空白行剔走 {_blank_n}）" if _blank_n else ""))
                st.caption("已儲存版本暫存喺今次使用期間；要長遠保留，請下載已儲存 CSV，"
                           "下次上載返。未駁 Drive 永久保存，重新整理頁面會冇。")
            if _fin_report:
                _s1, _s2, _s3 = st.columns(3)
                _sort_cols = _show_cols if _d == "Procurement" else list(_edited.columns)
                _sort_col = _s1.selectbox(_ui("sort"), _sort_cols, key=f"sort_{_d}", format_func=_col_label)
                _sort_dir = _s2.selectbox(_ui("sort"), [_ui("asc"), _ui("desc")], key=f"sortdir_{_d}")
                if _s3.button(_ui("sort"), key=f"sortbtn_{_d}"):
                    st.session_state[_key] = _edited.sort_values(_sort_col, ascending=(_sort_dir == _ui("asc")), na_position="last").reset_index(drop=True)
                    _log_action(f"{_d} 排序", _sort_col)
                    st.rerun()
            if _demo_mode() and _fin_report:
                st.caption("🎬 示範沙盒：下面可以修改／新增一列，改完撳儲存；只存今次示範，退出即還原。")
            if _d != "月結" and _fin_report:
                with st.expander(_tr("修改 / 新增一列（垂直填寫）"), expanded=True):
                    _vmode = st.radio(_tr("模式"), ["修改", "新增"], horizontal=True, key=f"vmode_{_d}", format_func=_tr, on_change=_keep_workbench_page)
                    _row_no = st.number_input(_tr("第幾列"), min_value=1, max_value=max(len(_edited),1), value=min(st.session_state.get(f"clicked_row_{_d}",1), max(len(_edited),1)), key=f"editrow_{_d}_{st.session_state.get(f'clicked_row_{_d}',1)}") if _vmode == "修改" else 1
                    _row_idx = int(_row_no) - 1
                    if _d in ("Sales", "Sales棺材") and _vmode == "修改" and len(_edited) and _can_edit_dept and not _demo_mode():
                        _att_tx = str(_edited.iloc[_row_idx].get(TX_ID, "") or "")
                        st.caption(f"📎 呢行現有附件：{str(_edited.iloc[_row_idx].get(ATTACHMENT,'') or '無')}")
                        _sales_files = st.file_uploader("上載附件去呢行訂單（可多份，任何檔案類型）",
                                                        accept_multiple_files=True, key=f"sales_att_up_{_d}_{_att_tx}")
                        if _sales_files:
                            import base64 as _b64s
                            _store = st.session_state.setdefault(f"attachments_{_d}", {})
                            _done_key = f"att_uploaded_{_d}_{_att_tx}"
                            _done = st.session_state.setdefault(_done_key, set())
                            _fresh = [(f.name, f.getvalue()) for f in _sales_files
                                      if file_key(f.name, f.getvalue()) not in _done]
                            _done.update(file_key(n, b) for n, b in _fresh)
                            _store[_att_tx], _added = merge_attachments(_store.get(_att_tx, []), _fresh)
                            for _fn, _fb in _fresh:
                                _drive_attachment("upload_tx_attachment", _d, _att_tx,
                                                  filename=_fn, content_b64=_b64s.b64encode(_fb).decode())
                            _set_cell(st.session_state[_key], _row_idx, ATTACHMENT, attachment_names(_store[_att_tx]))
                            _drive_worksheet("save_worksheet", _d, st.session_state[_key].to_csv(index=False))
                            _log_action(f"{_d} 上載訂單附件", f"第 {_row_no} 行")
                            if _fresh:
                                st.success("已上載，查詢訂單㩒嗰行就睇到附件。")
                    if len(_edited) or _vmode == "新增":
                        _vals = {}
                        _dd = {"中轉站":["", DEFAULT_TRANSFER_STATION["名稱"]],"款式":list(STYLE_PRICE),"箱形":list(BOX_PRICE),"尺寸":list(SIZE_PRICE),"瞻仰鏡架":list(MIRROR_PRICE),"棺材保護套":list(COVER_PRICE),"名牌":["要","不要"],"把手":["要","不要"],"襯布":["白色","香檳色","黃色","白色 / 香檳色"]}
                        _ORDER = {
                            "Sales": ["Invoice Date","Customer","Sub","Attn","Tel","Email","Address","Address 2","Country","Delivery Attn","Delivery Address","Invoice No.","Delivery Note No.","PO No.","General description","Item","Description","Unit Price","Qty","Amt","Currency","Payment due","Paid date","Paid Amount","Status"],
                            "Sales棺材": ["訂購日期","客戶","Sub","聯絡人","電話","款式","箱形","尺寸","把手","瞻仰鏡架","名牌","襯布","棺材保護套","數量","單價(自動)","單價（自動）","總額(自動)","總額（自動）","先人名字","轉運站/送貨","中轉站","送貨地址","送貨日期","時間","提貨日期","Date of INV","INV NO.","生產單編號","Remarks","Payment due","付款日期","付款金額","Paid"],
                        }.get(_d, [])
                        # widget key 綁 Transaction ID：排序/刪除後同一行號換咗
                        # 另一張單，舊值（尤其到期日）唔會黐住新單儲存。
                        _row_tx = "" if _vmode == "新增" or not len(_edited) else str(_edited.iloc[int(_row_idx)].get(TX_ID, "") or "")
                        _vk_base = f"vedit_{_d}_{_vmode}_{_row_idx}_{_row_tx}"
                        _sel_cust = st.session_state.get(f"{_vk_base}_Customer") or st.session_state.get(f"{_vk_base}_客戶") or ""
                        _stored_sub = "" if _vmode == "新增" or not len(_edited) or "Sub" not in _edited.columns else str(_edited.iloc[int(_row_idx)]["Sub"]).strip()
                        if _stored_sub in ("None","nan","NaT"): _stored_sub = ""
                        _sel_sub = st.session_state.get(f"{_vk_base}_Sub") or _stored_sub
                        _crm_rows_v = st.session_state["dept_CRM"].to_dict("records") if "dept_CRM" in st.session_state else []
                        _crm_match = {}
                        for _r in _crm_rows_v:
                            if _sel_sub and str(_r.get("Sub","")).strip() == str(_sel_sub).strip():
                                _crm_match = _r; break
                        # Sub 選項只出揀咗嗰間公司嘅人（linkage 跟 Sub，唔係靠打名）
                        _sub_opts = [""]
                        _sub_person = {}
                        for _r in _crm_rows_v:
                            _co = str(_r.get("客戶名稱") or _r.get("簡稱") or "").strip()
                            _sb = str(_r.get("Sub") or "").strip()
                            if _sb and _sb not in ("None","nan") and (not _sel_cust or _co == str(_sel_cust).strip() or str(_r.get("中文公司名稱") or "").strip() == str(_sel_cust).strip()):
                                if _sb not in _sub_opts: _sub_opts.append(_sb)
                                _sub_person[_sb] = str(_r.get("聯絡人") or "").strip()
                        if _stored_sub and _stored_sub not in _sub_opts: _sub_opts.append(_stored_sub)
                        # 新增：跟揀咗嘅 Sub 自動填；修改：只喺用戶轉咗 Sub 先更新聯絡資料，
                        # 客戶資料頁之後改咗唔會自動改現有訂單（快照，要手動更新）
                        _autofill = bool(_crm_match) and (_vmode == "新增" or str(_sel_sub).strip() != _stored_sub)
                        _field_src = {"Address":"地址","Address 2":"地址2","Country":"國家/地區","Tel":"電話","Email":"電郵","Attn":"聯絡人","Delivery Address":"送貨地址","Delivery Attn":"聯絡人","聯絡人":"聯絡人","電話":"聯絡電話","送貨地址":"送貨地址"}
                        _FIN_GROUPS = {
                            "銀行賬戶": ["Bank Saving/Current JPY","Bank Saving/Current USD","Bank Saving/Current RMB","Bank Saving HKD","Bank Saving/Current AUD","Bank Saving/Current GBP","Bank Saving/Current CAD","Bank Saving/Current EUR","Bank Current HKD","Bank Time USD"],
                            "一般開支": ["Accomodation","Meal","Transportation","Entertainment (incl. gifts)","IT / Tel / Comm","Office Equipment","Rent","Medical","Bank charge / interest","salary","MPF","Mis"],
                            "項目相關": ["Project Name","Project Income","Expenses - participation fee","Expenses - temp staff","Expenses - Accomodation","Expenses - Meal","Expenses - Transport","Expenses - Telecom","Expenses - Gifts","Expenses - Others","Production"],
                        } if _d == "Finance" else {}
                        _grouped = {c for cols in _FIN_GROUPS.values() for c in cols}
                        _groups_done = set()
                        _crm_hide = set(st.session_state.get("crm_hide_cols", [])) if _d == "CRM" else set()
                        # 表單欄序跟 _ORDER（到期日等唔好跌去表尾搵唔到），其餘欄跟後
                        _form_source = (_show_cols if _d == "Procurement"
                                        else list(_edited.columns))
                        _form_cols = [c for c in _ORDER if c in _form_source] + \
                            [c for c in _form_source
                             if c not in _ORDER and c not in _crm_hide]
                        for _c in _form_cols:
                            _cur = "" if _vmode == "新增" or not len(_edited) else str(_edited.iloc[int(_row_idx)][_c])
                            if _autofill and _c in _field_src:
                                _cur = str(_crm_match.get(_field_src[_c]) or "")
                            if _cur in ("None","nan","NaT"): _cur = ""
                            if _c in MANAGED_COLS or (_d == "Finance" and _c == "balance"):
                                # 管理欄/結餘同表格同一套欄位顯示, 只讀唔改
                                _vals[_c] = _cur
                                st.text_input(_col_label(_c), value=_cur,
                                              key=f"vedit_ro_{_vk_base}_{_c}",
                                              disabled=True)
                                continue
                            if _d == "Sales" and _c in ("Item", "Description", "Unit Price", "Qty", "Amt"):
                                _vals[_c] = _cur  # 明細行編輯器為準, 唔重複入
                                continue
                            if (_d in ("Sales", "Sales棺材")
                                    and _c in ("Paid Amount", "Paid date",
                                               "付款金額", "付款日期")
                                    and _vmode == "修改" and len(_edited)):
                                # 已有收款明細: 累計/最新日期係推導值，
                                # 人手改呢格儲存嗰陣會俾明細覆寫，
                                # 索性只讀顯示，改收款去查詢訂單頁
                                # 「修改付款資料」加/刪每筆明細。
                                _inv_form = str(_edited.iloc[int(_row_idx)].get(
                                    "Invoice No.", "") or _edited.iloc[int(_row_idx)].get(
                                    "INV NO.", "") or "").strip()
                                _rmap_form = _fn("payment_tools",
                                                 "receipts_by_invoice")(
                                    receipts_df().to_dict("records"))
                                if _inv_form and _rmap_form.get(_inv_form):
                                    _st_form = _fn("payment_tools",
                                                   "payment_state")(
                                        _edited.iloc[int(_row_idx)].to_dict(),
                                        _rmap_form)
                                    _derived_pay = (
                                        f"{_st_form['paid']:,.2f}"
                                        if _c in ("Paid Amount", "付款金額")
                                        else _st_form["latest_date"])
                                    _vals[_c] = _derived_pay
                                    st.text_input(
                                        _col_label(_c) + "（自動，收款明細累計）",
                                        value=_derived_pay,
                                        key=f"vedit_ro_{_vk_base}_{_c}_{_derived_pay}",
                                        disabled=True)
                                    continue
                            if _d in ("Sales", "Sales棺材") and _c in ("Status", "Paid"):
                                # 付款狀態由收款累計推導, 只讀顯示一個, 唔俾人手改到不一致。
                                # 金額用成張 invoice 總額（多行加總/明細合計），
                                # 唔好淨用呢行 Amt: 列表部分付款、表單出已付。
                                _ps_form = _fn("payment_tools", "payment_state")
                                _rm_form = _fn("payment_tools", "receipts_by_invoice")
                                _form_row = (_edited.iloc[int(_row_idx)].to_dict()
                                             if len(_edited) and _vmode == "修改"
                                             else {})
                                if _form_row:
                                    _inv_f = str(_form_row.get("Invoice No.")
                                                 or _form_row.get("INV NO.")
                                                 or "").strip()
                                    _sibs = [r for r in _edited.to_dict("records")
                                             if _inv_f and str(
                                                 r.get("Invoice No.")
                                                 or r.get("INV NO.")
                                                 or "").strip() == _inv_f] \
                                        or [_form_row]
                                    _oa_form = _fn("payment_tools",
                                                   "order_amount")
                                    _group_amt = sum(_oa_form(r) for r in _sibs)
                                    if _d == "Sales":
                                        _lr_form = lines_df().to_dict("records")
                                        _txs_f = {str(r.get(TX_ID) or "").strip()
                                                  for r in _sibs} - {""}
                                        _blank_f = _fn("order_lines",
                                                       "is_blank_line")
                                        if any(isinstance(l, dict)
                                               and not _blank_f(l) and (
                                                   (_inv_f and str(
                                                       l.get("Invoice No.")
                                                       or "").strip() == _inv_f)
                                                   or str(l.get(
                                                       "訂單Transaction ID")
                                                       or "").strip() in _txs_f)
                                               for l in _lr_form):
                                            _group_amt = _fn(
                                                "order_lines", "lines_total")(
                                                _fn("order_lines",
                                                    "collect_order_lines")(
                                                    _form_row, _lr_form,
                                                    _sibs)[0])
                                    _cum_f = max(
                                        [_safe_num(r.get("Paid Amount"))
                                         or _safe_num(r.get("付款金額"))
                                         or _safe_num(r.get("已收金額"))
                                         for r in _sibs] or [0])
                                    _form_row = {
                                        **_form_row,
                                        "Amt": _group_amt
                                               or _form_row.get("Amt", ""),
                                        "Paid Amount": (
                                            f"{_cum_f:,.2f}" if _cum_f
                                            else _form_row.get(
                                                "Paid Amount", ""))}
                                _derived = _ps_form(
                                    _form_row,
                                    _rm_form(receipts_df().to_dict("records")))["status"] \
                                    if _vmode == "修改" else "未付"
                                _vals[_c] = _derived
                                st.text_input("付款狀態（自動）", value=_derived,
                                              key=f"vedit_ro_{_vk_base}_{_c}_{_derived}",
                                              disabled=True)
                                continue
                            if _c in _grouped:
                                _gname = next(g for g, cols in _FIN_GROUPS.items() if _c in cols)
                                if _gname in _groups_done:
                                    _vals[_c] = _cur
                                    continue
                                _groups_done.add(_gname)
                                _gcols = [c for c in _FIN_GROUPS[_gname] if c in _edited.columns]
                                for _gc in _gcols:
                                    _vals[_gc] = "" if _vmode == "新增" or not len(_edited) else str(_edited.iloc[int(_row_idx)][_gc])
                                    if _vals[_gc] in ("None","nan","NaT"): _vals[_gc] = ""
                                _filled = [c for c in _gcols if str(_vals[c]).strip()]
                                _g1, _g2 = st.columns([2, 1])
                                _pick = _g1.selectbox(_gname, [""] + _gcols,
                                                      index=([""] + _gcols).index(_filled[0]) if _filled else 0,
                                                      format_func=lambda c: _col_label(c) if c else "（唔填）",
                                                      key=f"fingroup_{_vmode}_{_row_idx}_{_gname}")
                                if _pick:
                                    _amt = _g2.text_input("金額／內容", value=_vals.get(_pick, ""),
                                                          key=f"fingroup_amt_{_vmode}_{_row_idx}_{_gname}_{_pick}")
                                    _vals[_pick] = _amt
                                continue
                            _vk = f"{_vk_base}_{_c}_{_sel_sub}" if _c in _field_src else f"{_vk_base}_{_c}"
                            if _c == "Sub" and _d in ("Sales","Sales棺材"):
                                if st.session_state.get(_vk) not in _sub_opts:
                                    st.session_state[_vk] = _cur if _cur in _sub_opts else ""
                                _vals[_c] = st.selectbox("Sub", _sub_opts,
                                    index=_sub_opts.index(_cur) if _cur in _sub_opts else 0,
                                    format_func=lambda v: v if not v else (f"{v} — {_sub_person[v]}" if _sub_person.get(v) else v),
                                    key=_vk)
                            elif _c in _dd and _d == "Sales棺材":
                                _opts = [""] + [o for o in _dd[_c] if o]
                                _vals[_c] = st.selectbox(_col_label(_c), _opts, index=_opts.index(_cur) if _cur in _opts else 0, key=_vk)
                            elif _c in ("客戶","Customer") and _cust_names:
                                _opts = [""] + _cust_names
                                if _cur and _cur not in _opts:
                                    _opts.append(_cur)
                                try:
                                    _vals[_c] = st.selectbox(
                                        _col_label(_c), _opts,
                                        index=_opts.index(_cur)
                                        if _cur in _opts else 0, key=_vk,
                                        accept_new_options=True,
                                        help="可以揀現有客戶，或者直接打新客戶名；儲存訂單時會同步建立客戶資料。")
                                except TypeError:
                                    _vals[_c] = st.text_input(
                                        _col_label(_c), value=_cur, key=_vk,
                                        help="現有客戶：" + "、".join(_cust_names[:20]))
                            elif any(k in str(_c).lower() for k in ("date","日期","due")):
                                _dv = pd.to_datetime(_cur, errors="coerce")
                                if _c == "Payment due" and _cur.strip() and pd.isna(_dv):
                                    # 到期欄存緊條款文字（如「30日」）唔係日期:
                                    # 用文字格原樣保留/編輯，唔好俾日期格解析唔到就清空未保存。
                                    # 想改做真日期就直接打 YYYY-MM-DD。
                                    _vals[_c] = st.text_input(
                                        _col_label(_c) + "（日期或條款，如 30日）",
                                        value=_cur, key=_vk + "_terms")
                                else:
                                    _picked = clearable_date_input(st, st, _col_label(_c), value=None if pd.isna(_dv) else _dv.date(), key=_vk)
                                    _vals[_c] = _picked.isoformat() if _picked else ""
                            elif _d == "Sales棺材" and _c in ("單價(自動)","總額(自動)","單價（自動）","總額（自動）"):
                                # 上載 CSV 欄名可能係全形括號, 半形/全形都要認, 唔係計價格會空白
                                _u,_t,_w = casket_total(_vals)
                                _vals[_c] = st.text_input(_col_label(_c), value=f"{(_u if _c.startswith('單價') else _t):,.0f}" if _u else "", key=_vk+f"_{_u}_{_t}")
                            else:
                                _vals[_c] = st.text_input(_col_label(_c), value=_cur, key=_vk)
                        if _d == "Sales棺材":
                            _u,_t,_w = casket_total(_vals)
                            if _u: st.caption(f"單價（自動）: {_u:,.0f}　總額（自動）: {_t:,.0f}")
                        _line_records = None
                        _merged_siblings = False
                        if _d == "Sales":
                            _collect2 = _fn("order_lines", "collect_order_lines")
                            _is_blank2 = _fn("order_lines", "is_blank_line")
                            _lt2 = _fn("order_lines", "lines_total")
                            _nl2 = _fn("order_lines", "normalize_line")
                            st.markdown("**訂單明細（每行一個 description，自己價錢）**")
                            st.caption("逐行填描述、數量、單價，金額即刻自動計（數量 × 單價）；訂單總額 = 明細合計，唔使再打 total。")
                            _cur_order = {} if _vmode == "新增" or not len(_edited) else _edited.iloc[int(_row_idx)].to_dict()
                            _init_fn = _fn("order_lines", "initial_editor_lines")
                            if _vmode == "新增":
                                _init_lines = _init_fn(
                                    _vals,
                                    header_amount=_safe_num(_vals.get("Amt")),
                                    header_unit_price=_safe_num(
                                        _vals.get("Unit Price")))
                            else:
                                _init_lines, _merged_siblings = _collect2(
                                    _cur_order, lines_df().to_dict("records"),
                                    _edited.to_dict("records"))
                            import hashlib as _hl_lines
                            _init_sig = _hl_lines.md5(
                                repr(_init_lines).encode()).hexdigest()[:10]
                            _line_key = (f"lines_{_vmode}_"
                                         f"{_cur_order.get(TX_ID, 'new')}_"
                                         f"{_row_idx}_{_init_sig}")
                            _count_key = _line_key + "_count"
                            if _count_key not in st.session_state:
                                st.session_state[_count_key] = max(
                                    1, len(_init_lines))
                            _n_lines = int(st.session_state[_count_key])
                            st.caption(f"呢張單共 {_n_lines} 項明細")
                            _raw_lines = []
                            for _li in range(_n_lines):
                                _base = (_init_lines[_li]
                                         if _li < len(_init_lines) else {})
                                _c1, _c2, _c3, _c4 = st.columns(
                                    [3, 1, 1.4, 1.4])
                                with _c1:
                                    _desc = st.text_input(
                                        f"描述（第{_li + 1}行）",
                                        value=str(_base.get(
                                            "Description") or ""),
                                        key=f"{_line_key}_desc_{_li}",
                                        disabled=not _can_edit_dept)
                                with _c2:
                                    _qty = st.number_input(
                                        f"數量（第{_li + 1}行）",
                                        min_value=0.0, step=1.0,
                                        value=float(_safe_num(
                                            _base.get("Qty")) or 1),
                                        key=f"{_line_key}_qty_{_li}",
                                        disabled=not _can_edit_dept)
                                with _c3:
                                    _price = st.number_input(
                                        f"單價（第{_li + 1}行）",
                                        min_value=0.0, step=1.0,
                                        value=float(_safe_num(
                                            _base.get("Unit Price"))),
                                        key=f"{_line_key}_price_{_li}",
                                        disabled=not _can_edit_dept)
                                _amt = round((_qty or 1) * _price, 2) \
                                    if _price else _safe_num(
                                        _base.get("Amt"))
                                with _c4:
                                    st.number_input(
                                        f"金額（第{_li + 1}行，自動）",
                                        value=float(_amt), disabled=True,
                                        key=f"{_line_key}_amt_{_li}_"
                                            f"{_amt}")
                                _raw_lines.append({
                                    "Item": _base.get("Item", ""),
                                    "Description": _desc,
                                    "Qty": _qty or 1,
                                    "Unit Price": _price,
                                    "Amt": _amt})
                            _lc1, _lc2 = st.columns(2)
                            with _lc1:
                                if st.button("＋ 加一行明細",
                                             key=_line_key + "_add",
                                             disabled=not _can_edit_dept):
                                    st.session_state[_count_key] = \
                                        _n_lines + 1
                                    st.rerun()
                            with _lc2:
                                if st.button("－ 刪最後一行",
                                             key=_line_key + "_del",
                                             disabled=not _can_edit_dept
                                             or _n_lines <= 1):
                                    st.session_state[_count_key] = \
                                        _n_lines - 1
                                    st.rerun()
                            _line_records = [_nl2(r, i + 1) for i, r in
                                             enumerate(_raw_lines)
                                             if not _is_blank2(r)]
                            if not _line_records:
                                _line_records = [_nl2(
                                    {"Description": _vals.get("Description")
                                     or _vals.get("Item") or "其他",
                                     "Qty": _safe_num(_vals.get("Qty")) or 1,
                                     "Unit Price": _safe_num(
                                         _vals.get("Unit Price"))
                                     or _safe_num(_vals.get("Amt"))}, 1)]
                            display_df(st, pd.DataFrame(
                                [{"項目": l.get("Item", ""),
                                  "描述": l["Description"],
                                  "數量": l["Qty"],
                                  "單價": l["Unit Price"],
                                  "金額": l["Amt"]}
                                 for l in _line_records]))
                            st.caption(f"明細合計（訂單總額）：{_lt2(_line_records):,.2f}")
                        if st.button(_tr("儲存新增") if _vmode == "新增" else _tr("儲存修改"), key=f"vsave_{_d}"):
                            if _d == "Sales" and _line_records is not None:
                                _apply_lines = _fn("order_lines", "apply_lines_to_order")
                                _vals, _line_records, _ltotal = _apply_lines(_vals, _line_records)
                            if _d in ("Sales", "Sales棺材"):
                                # 付款狀態/已付金額/日期儲存嗰刻一齊推導
                                # 同步: 表單入部分付款金額+日期，狀態即刻
                                # 變「部分付款」；已有收款明細就跟累計/
                                # 最新日期。唔好存低狀態未付但已收有數
                                # 嗰種不一致（r6）。只寫返表本身有嘅欄，
                                # 唔俾棺材表多咗 Paid Amount 等新欄。
                                _sync_pay = _fn("payment_tools",
                                                "sync_payment_fields")
                                _rmap_save = _fn("payment_tools",
                                                 "receipts_by_invoice")(
                                    receipts_df().to_dict("records"))
                                _synced = _sync_pay(dict(_vals), _rmap_save)
                                if isinstance(_synced, dict):
                                    for _pc in ("Status", "Paid", "狀態",
                                                "Paid Amount", "付款金額",
                                                "已收金額", "Paid date",
                                                "付款日期"):
                                        if _pc in _vals and _pc in _synced:
                                            _vals[_pc] = _synced[_pc]
                                            if _pc == "Paid":
                                                # Paid 欄係付款狀態顯示欄，
                                                # 寫狀態文字唔係 Y/空白
                                                _vals[_pc] = _synced.get(
                                                    "Status", _vals[_pc])
                            if _vmode == "新增":
                                st.session_state[_key] = ensure_workbench(pd.concat([st.session_state[_key], pd.DataFrame([_vals])], ignore_index=True))
                                _saved_idx = len(st.session_state[_key]) - 1
                            else:
                                # 改已付金額等字串寫入數字欄: _set_cell
                                # 先轉 object，唔好 LossySetitemError。
                                for _c, _v in _vals.items():
                                    if _c in st.session_state[_key].columns:
                                        _set_cell(st.session_state[_key],
                                                  int(_row_idx), _c, _v)
                                _saved_idx = int(_row_idx)
                            _drive_worksheet("save_worksheet", _d, st.session_state[_key].to_csv(index=False))
                            # 新客戶自由輸入: 同步建立 CRM, 唔好訂單有客名
                            # 但客戶資料冇, 之後查詢/下拉搵唔返。
                            if _d in ("Sales", "Sales棺材"):
                                _new_cust = str(_vals.get("Customer")
                                                or _vals.get("客戶")
                                                or "").strip()
                                if _new_cust and "dept_CRM" in st.session_state:
                                    _crm_df2 = st.session_state["dept_CRM"]
                                    _known_cust = {
                                        str(r.get(c) or "").strip()
                                        for r in _crm_df2.to_dict("records")
                                        for c in ("客戶名稱", "簡稱",
                                                  "中文公司名稱",
                                                  "英文公司名稱")}
                                    if _new_cust not in _known_cust:
                                        _crm_row = {c: "" for c in _crm_df2.columns}
                                        for _cc in ("客戶名稱", "簡稱",
                                                    "中文公司名稱"):
                                            if _cc in _crm_row:
                                                _crm_row[_cc] = _new_cust
                                        for _src, _dst in (
                                                ("Attn", "聯絡人"),
                                                ("Tel", "電話"),
                                                ("Email", "電郵"),
                                                ("Address", "地址")):
                                            if _dst in _crm_row:
                                                _crm_row[_dst] = str(
                                                    _vals.get(_src) or "")
                                        st.session_state["dept_CRM"] = \
                                            ensure_workbench(pd.concat(
                                                [_crm_df2,
                                                 pd.DataFrame([_crm_row])],
                                                ignore_index=True))
                                        _drive_worksheet(
                                            "save_worksheet", "CRM",
                                            st.session_state["dept_CRM"]
                                            .to_csv(index=False))
                                        _log_action("新增客戶資料", _new_cust)
                            if _d == "Sales" and _line_records is not None:
                                replace_order_lines(st.session_state[_key].iloc[_saved_idx].to_dict(),
                                                    _line_records)
                                if _merged_siblings and _vmode == "修改":
                                    # 明細嚟自同單號幾行: 合併成一行表頭, 其他行刪走唔重複計
                                    _inv_saved = str(st.session_state[_key].iloc[_saved_idx].get("Invoice No.", "") or "").strip()
                                    if _inv_saved:
                                        _df_now = st.session_state[_key]
                                        _keep_mask = [i == _saved_idx or str(r.get("Invoice No.", "") or "").strip() != _inv_saved
                                                      for i, r in enumerate(_df_now.to_dict("records"))]
                                        if not all(_keep_mask):
                                            st.session_state[_key] = ensure_workbench(
                                                _df_now[_keep_mask].reset_index(drop=True))
                                            _drive_worksheet("save_worksheet", _d,
                                                             st.session_state[_key].to_csv(index=False))
                            _log_action(f"{_d} 垂直{_vmode}一列", "")
                            st.session_state.pop(f"editor_{_d}", None)
                            for _lk in [k for k in list(st.session_state.keys())
                                        if k.startswith("lines_新增_")]:
                                st.session_state.pop(_lk, None)
                            st.success("已儲存"); st.rerun()
                        if _d in ("Sales", "Sales棺材") and _vmode == "修改" \
                                and len(_edited) and _can_edit_dept:
                            if st.button("🗑️ 刪除呢張訂單（連明細）",
                                         key=f"vdel_{_d}_{_row_tx}"):
                                st.session_state[f"pending_delete_{_d}"] = _row_tx
                                st.rerun()
                            st.caption("撳刪除後會喺上面表格下出確認面板，"
                                       "剔確認先真刪，audit 會記錄單號/客戶/金額/明細行數。")
            if _d in ("Sales", "Sales棺材") and len(_edited):
                st.markdown("**" + _ui("gen_docs") + "**")
                _inv_key = "Invoice No." if _d == "Sales" else "INV NO."
                _inv_input = st.text_input(_tr("輸入 Invoice No. 轉呢張單"), key=f"docinv_{_d}").strip()
                _match = _edited[_edited[_inv_key].astype(str).str.strip() == _inv_input] if _inv_input and _inv_key in _edited.columns else _edited.iloc[[]]
                if _inv_input and not len(_match):
                    st.warning(_tr("搵唔到呢張 Invoice"))
                _sel = _match.iloc[0] if len(_match) else _edited.iloc[0]
                _doc_row = int(_match.index[0]) + 1 if len(_match) else 1
                _inv_val = str(_sel.get(_inv_key, "")).strip()
                if _inv_val and _inv_key in _edited.columns:
                    _group = _edited[_edited[_inv_key].astype(str).str.strip() == _inv_val]
                else:
                    _group = _edited.iloc[[int(_doc_row) - 1]]
                _rows = _group.to_dict("records")
                if _d == "Sales":
                    # 成張 invoice 明細 collect 一次先展開，唔好逐行
                    # expand: 明細掛喺第一行、其他行又合成一行，
                    # 其他行會重複計入總額（invoice/template 總數錯）。
                    # collect 同詳情表單同一口徑（明細表/同單號其他行）。
                    _collect3 = _fn("order_lines", "collect_order_lines")
                    _expand3 = _fn("order_lines", "expand_order_rows")
                    _doc_lines, _doc_merged = _collect3(
                        _sel.to_dict(), lines_df().to_dict("records"), _rows)
                    _rows = _expand3(_sel.to_dict(), _doc_lines)
                st.caption(f"此訂單共 {len(_rows)} 行明細（與 {_inv_key} 自動合併）"
                           if _inv_val else "未填單號，只使用已選擇的一行")
                if _d == "Sales棺材":
                    # 中轉站資料入埋 invoice 行, 唔好淨係送貨單先有
                    _st_name = str(_rows[0].get("中轉站") or "").strip() if _rows else ""
                    if _st_name:
                        _stations = [DEFAULT_TRANSFER_STATION]
                        if "dept_中轉站" in st.session_state:
                            _stations = st.session_state["dept_中轉站"].to_dict("records") or _stations
                        else:
                            _st_drive = _drive_worksheet("get_worksheet", "中轉站")
                            if _st_drive and _st_drive.get("csv"):
                                import io as _io_st
                                _stations = pd.read_csv(_io_st.StringIO(_st_drive["csv"]), dtype=str).fillna("").to_dict("records") or _stations
                        _sr = next((r for r in _stations if str(r.get("名稱") or "").strip() == _st_name), DEFAULT_TRANSFER_STATION)
                        for _rr in _rows:
                            _rr["中轉站地址"] = f"{_st_name} {_sr.get('地址','')}".strip()
                            _rr["中轉站開放時間"] = _sr.get("開放時間", "")
                _order_doc_total = 0
                try:
                    _oa = _fn("payment_tools", "order_amount")
                    if _d == "Sales":
                        _lt_doc = _fn("order_lines", "lines_total")
                        _order_doc_total = _lt_doc(_doc_lines) or _oa(_sel.to_dict())
                    else:
                        _order_doc_total = sum(
                            _oa(_r) for _r in _rows)
                except Exception:
                    _order_doc_total = 0
                if _d == "Sales":
                    _inv_html, _total = service_invoice_html(
                        _rows, order_total=_order_doc_total or None)
                    _del_html = service_delivery_html(_rows)
                else:
                    _inv_html, _total = casket_invoice_html(_rows)
                    _del_html = casket_production_html(_rows)
                st.caption(f"{_ui('total')}: {_total:,.2f}")
                # 跟用戶 template 出 Excel + PDF: template 上載一次存 Drive
                # Confidential (有銀行資料, 唔入公開 repo), 之後自動載入。
                # 冇 template 就唔出原始行列 Excel 扮 invoice。
                import base64 as _b64_tpl
                _tpl_key = "invoice_template_Sales"  # Sales 同棺材共用同一份 template, 邊個 staff 入都記住
                _tpl = None if _demo_mode() else st.file_uploader(_tr("上載 Invoice Template Excel（上載一次會存起，之後自動用）"),
                                        type=["xlsx"], key=f"tpl_{_d}")
                if _tpl is not None:
                    _tpl_bytes = _tpl.getvalue()
                    if st.session_state.get(_tpl_key) != _tpl_bytes:
                        st.session_state[_tpl_key] = _tpl_bytes
                        _drive_template("save_template", "Sales", _b64_tpl.b64encode(_tpl_bytes).decode())
                        _log_action(f"上載 {_d} Invoice Template", _tpl.name)
                elif _tpl_key not in st.session_state:
                    _saved_tpl = _drive_template("get_template", "Sales")
                    if not ((_saved_tpl or {}).get("content_b64")):
                        _saved_tpl = _drive_template("get_template", "Sales棺材")
                    _saved_b64 = (_saved_tpl or {}).get("content_b64") or ""
                    st.session_state[_tpl_key] = _b64_tpl.b64decode(_saved_b64) if _saved_b64 else b""
                _tpl_bytes = st.session_state.get(_tpl_key) or b""
                _dc1, _dc2, _dc3 = st.columns(3)
                if _tpl_bytes:
                    # CRM 客戶資料補 template 抬頭 (地址/國家/電郵等)
                    _customer = {}
                    _crm_df = st.session_state.get("dept_CRM")
                    if _crm_df is None:
                        _crm_drive = _drive_worksheet("get_worksheet", "CRM")
                        if _crm_drive and _crm_drive.get("csv"):
                            import io as _io_crm
                            _crm_df = pd.read_csv(_io_crm.StringIO(_crm_drive["csv"]), dtype=str).fillna("")
                            st.session_state["dept_CRM"] = ensure_workbench(_crm_df)
                            _crm_df = st.session_state["dept_CRM"]
                    if _crm_df is not None and len(_crm_df):
                        _want = {str(_rows[0].get(k) or "").strip() for k in ("客戶", "Customer", "Sub")} - {""}
                        for _cr in _crm_df.to_dict("records"):
                            _names = {str(_cr.get(k) or "").strip() for k in
                                      ("簡稱", "Sub", "客戶名稱", "中文公司名稱", "英文公司名稱", "公司簡稱")} - {""}
                            if _want & _names:
                                _customer = _cr
                                break
                    try:
                        _xl_bytes, _tpl_total = fill_invoice_template(_tpl_bytes, _rows, _customer, _d, order_total=_order_doc_total or None)
                        _pdf_bytes = workbook_to_pdf(_xl_bytes)
                        _dc1.download_button("下載 Invoice (Excel)", data=_xl_bytes,
                                             file_name=f"invoice_{_inv_val or int(_doc_row)}.xlsx",
                                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                             key=f"dlxl_{_d}", on_click=_log_action,
                                             args=(f"生成 {_d} Invoice Excel", _inv_val))
                        _dc2.download_button("下載 Invoice (PDF)", data=_pdf_bytes,
                                             file_name=f"invoice_{_inv_val or int(_doc_row)}.pdf",
                                             mime="application/pdf", key=f"dlpdf_{_d}",
                                             on_click=_log_action,
                                             args=(f"生成 {_d} Invoice PDF", _inv_val))
                    except Exception as _tpl_err:
                        st.error(f"Template 生成失敗: {_tpl_err}")
                else:
                    st.warning(_tr("未有 template：上載一次你份 Invoice Template Excel，之後 Excel 同 PDF 都跟嗰個版式出。"))
                _ptpl = None if _demo_mode() else st.file_uploader("上載生產訂單 Template Excel（上載一次 keep 起）", type=["xlsx"], key=f"ptpl_{_d}")
                if _ptpl:
                    _drive_template("save_template", _d+"_production", _b64_tpl.b64encode(_ptpl.getvalue()).decode())
                    st.session_state[f"ptpl_bytes_{_d}"] = _ptpl.getvalue()
                elif f"ptpl_bytes_{_d}" not in st.session_state:
                    _sp = _drive_template("get_template", _d+"_production")
                    st.session_state[f"ptpl_bytes_{_d}"] = _b64_tpl.b64decode((_sp or {}).get("content_b64") or "") if (_sp or {}).get("content_b64") else b""
                _ptpl_bytes = st.session_state.get(f"ptpl_bytes_{_d}") or b""
                if _ptpl_bytes:
                    try:
                        _pxl, _ = fill_invoice_template(_ptpl_bytes, _rows, _customer if _tpl_bytes else {}, _d, order_total=_order_doc_total or None)
                        _dc3.download_button("下載生產訂單 (Excel)", data=_pxl, file_name=f"production_{_inv_val or int(_doc_row)}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"dlpxl_{_d}")
                        st.download_button("下載生產訂單 (PDF)", data=workbook_to_pdf(_pxl), file_name=f"production_{_inv_val or int(_doc_row)}.pdf", mime="application/pdf", key=f"dlppdf_{_d}")
                    except Exception as _pe:
                        st.error(f"生產訂單 Template 生成失敗: {_pe}")
            if _d == "Finance":
                if _fin_page=="待付款":
                    _wf_payables = _fn("workflow_ui", "render_payables")
                    _wf_payables(_wf_ctx())
                if _fin_page=="待確認收款":
                    _pend = st.session_state.get("dept_待確認收款")
                    if (_pend is not None and st.session_state.get(
                            "_dept_ver_待確認收款", -1)
                            != _WS_VERSION.get("待確認收款", 0)):
                        _pend = None  # 版本失效，唔好用舊表
                    if _pend is None:
                        _drp = _drive_worksheet("get_worksheet", "待確認收款")
                        import io as _iop
                        _pend = ensure_workbench(pd.read_csv(_iop.StringIO(_drp["csv"]), dtype=str).fillna("")) if _drp and _drp.get("csv") else ensure_workbench(pd.DataFrame(columns=["客戶","單號","金額","貨幣","日期","方法","狀態","配對銀行紀錄","備註"]))
                        st.session_state["dept_待確認收款"] = _pend
                        st.session_state["_dept_ver_待確認收款"] = \
                            _WS_VERSION.get("待確認收款", 0)
                    for _pc in ("客戶", "單號", "金額", "貨幣", "日期",
                                "方法", "狀態", "配對銀行紀錄", "備註"):
                        if _pc not in _pend.columns:
                            _pend[_pc] = ""
                    _pend_show = _pend[_pend["狀態"] != "已確認"] \
                        if "狀態" in _pend else _pend
                    _pend_show = _pend_show[[
                        any(str(r.get(c) or "").strip() not in
                            ("", "nan", "None")
                            for c in ("客戶", "單號", "金額", "日期"))
                        for r in _pend_show.to_dict("records")]]
                    if len(_pend_show):
                        display_df(st, strip_date_times(_pend_show),
                                   use_container_width=True, hide_index=True)
                    else:
                        st.info("冇待確認收款紀錄。")
                    # 孤兒紀錄（單號喺訂單表搵唔到/空白，永遠配唔到）:
                    # 兩步確認 + Finance 可編輯權限 + audit，先俾刪。
                    _orphans_fn = _fn("payment_tools", "pending_orphans")
                    _can_del_pend = _fn("payment_tools", "can_delete_pending")
                    _pend_audit = _fn("payment_tools", "delete_pending_audit")
                    _known_invs = []
                    for _odf in order_dfs().values():
                        for _icol in ("Invoice No.", "INV NO."):
                            if _icol in _odf.columns:
                                _known_invs += [str(v).strip()
                                                for v in _odf[_icol]]
                    _orphans = _orphans_fn(_pend.to_dict("records"),
                                           _known_invs)
                    # 空白行唔算孤兒，唔好俾人刪空氣
                    _orphans = [(i, r) for i, r in _orphans if any(
                        str(r.get(c) or "").strip()
                        for c in ("客戶", "單號", "金額", "日期"))]
                    if _orphans:
                        st.warning(f"有 {len(_orphans)} 筆孤兒待確認收款"
                                   "（單號喺訂單表搵唔到，可能訂單已刪或"
                                   "入錯單號），配唔到銀行紀錄。")
                        if _can_del_pend(_dept_perm("Finance"), _is_admin):
                            _orph_opts = {
                                _pend_audit(r): i for i, r in _orphans}
                            _orph_pick = st.selectbox(
                                "揀一筆孤兒紀錄刪除", list(_orph_opts),
                                key="pend_orphan_pick")
                            _orph_idx = _orph_opts[_orph_pick]
                            _orph_tx = str(_pend.iloc[_orph_idx].get(
                                TX_ID, "") or "")
                            _oc1, _oc2 = st.columns([2, 1])
                            _orph_confirm = _oc1.checkbox(
                                "我確認刪除呢筆孤兒紀錄，明白唔可以復原",
                                key=f"pend_orphan_confirm_{_orph_tx}")
                            if _oc2.button(
                                    "確認刪除孤兒紀錄",
                                    key=f"pend_orphan_del_{_orph_tx}",
                                    disabled=not _orph_confirm):
                                # 撳掣嗰刻再驗權限 + 仍然係孤兒
                                _still = [i for i, r in _orphans_fn(
                                    _pend.to_dict("records"), _known_invs)
                                    if i == _orph_idx]
                                if not _can_del_pend(
                                        _dept_perm("Finance"), _is_admin):
                                    st.error("你冇 Finance 可編輯權限，"
                                             "唔可以刪除待確認收款。")
                                elif not _still:
                                    st.error("呢筆已經唔係孤兒（訂單搵得返"
                                             "或已確認），未刪除。")
                                else:
                                    _deleted_pend = _pend.iloc[
                                        _orph_idx].to_dict()
                                    _pend = ensure_workbench(
                                        _pend.drop(
                                            index=_pend.index[_orph_idx])
                                        .reset_index(drop=True))
                                    st.session_state["dept_待確認收款"] = _pend
                                    _sv_pend = _drive_worksheet(
                                        "save_worksheet", "待確認收款",
                                        _pend.to_csv(index=False))
                                    _log_action(
                                        "刪除待確認收款孤兒紀錄",
                                        _pend_audit(_deleted_pend))
                                    if _sv_pend and _sv_pend.get("ok"):
                                        st.success("已刪除孤兒紀錄，"
                                                   "audit 已記錄。")
                                    else:
                                        st.warning("已喺畫面刪除，但未確認"
                                                   "存入 Drive，請再儲存。")
                                    st.rerun()
                            # 一鍵清理全部孤兒: 同一權限+確認，逐筆 audit，
                            # 已確認/有一張單號搵得返嘅永遠唔清。
                            _cleanup_fn = _fn("payment_tools",
                                              "cleanup_pending_orphans")
                            _bc1, _bc2 = st.columns([2, 1])
                            _bulk_confirm = _bc1.checkbox(
                                f"我確認一次過刪除全部 {len(_orphans)} 筆孤兒紀錄，"
                                "明白唔可以復原",
                                key="pend_orphan_bulk_confirm")
                            if _bc2.button("一鍵清理全部孤兒",
                                           key="pend_orphan_bulk_del",
                                           disabled=not _bulk_confirm):
                                if not _can_del_pend(_dept_perm("Finance"),
                                                     _is_admin):
                                    st.error("你冇 Finance 可編輯權限，"
                                             "唔可以刪除待確認收款。")
                                else:
                                    _kept_p, _removed_p = _cleanup_fn(
                                        _pend.to_dict("records"),
                                        _known_invs)
                                    if not _removed_p:
                                        st.error("已經冇孤兒紀錄，未刪除。")
                                    else:
                                        _pend = ensure_workbench(pd.DataFrame(
                                            _kept_p, columns=_pend.columns))
                                        st.session_state["dept_待確認收款"] = _pend
                                        _sv_bulk = _drive_worksheet(
                                            "save_worksheet", "待確認收款",
                                            _pend.to_csv(index=False))
                                        for _rp in _removed_p:
                                            _log_action(
                                                "刪除待確認收款孤兒紀錄",
                                                _pend_audit(_rp))
                                        if _sv_bulk and _sv_bulk.get("ok"):
                                            st.success(
                                                f"已清理 {len(_removed_p)} 筆"
                                                "孤兒紀錄，audit 已記錄。")
                                        else:
                                            st.warning("已喺畫面刪除，但未確認"
                                                       "存入 Drive，請再儲存。")
                                        st.rerun()
                        else:
                            st.caption("刪除孤兒紀錄要 Finance 可編輯權限"
                                       "或管理員。")
                    with st.expander("入 Invoice No. 搜尋訂單，再入待確認", expanded=True):
                        _inv_info2 = _fn("finance_tools", "invoice_info")
                        _split_inv = _fn("finance_tools", "split_invoice_nos")
                        _gen = st.session_state.get("pend_search_gen", 0)
                        _p_inv = st.text_input(
                            "Invoice No.（幾張一齊入數就用逗號分隔，例：A1, A2, A3）",
                            key=f"pend_inv_search_{_gen}",
                            placeholder="入完按 Enter，客戶名同總額即刻出").strip()
                        _invs = _split_inv(_p_inv)
                        _infos = [i for i in (_inv_info2(order_dfs(), v) for v in _invs) if i]
                        _missing = [v for v in _invs if v not in {i["invoice"] for i in _infos}]
                        _found_cust = "、".join(dict.fromkeys(i["customer"] for i in _infos if i["customer"]))
                        _found_total = sum(i["amount"] for i in _infos)
                        _found_cur = _infos[0]["currency"] if _infos else "HKD"
                        if _infos:
                            for _i in _infos:
                                st.caption(f"{_i['invoice']}｜客戶：{_i['customer'] or '（未填）'}｜"
                                           f"{_i['currency']} {_i['amount']:,.2f}")
                            if len(_infos) > 1:
                                st.caption(f"合共 {len(_infos)} 張，總額 {_found_cur} {_found_total:,.2f}"
                                           "（之後配對銀行一筆總額，明細會逐張分攤）")
                        if _missing:
                            st.warning("搵唔到訂單：" + "、".join(_missing))
                        _tag = abs(hash(_p_inv)) % 999999
                        with st.form(key=f"pend_form_{_gen}", clear_on_submit=True):
                            _pc1,_pc2,_pc3 = st.columns(3)
                            _p_cust=_pc1.text_input("客戶",value=_found_cust,key=f"pend_cust_{_tag}")
                            _p_amt=_pc2.text_input("金額（總額）",
                                                   value=f"{_found_total:,.2f}" if _infos else "",
                                                   key=f"pend_amt_{_tag}")
                            _cur_opts=["HKD","USD","RMB","JPY","EUR"]
                            _p_cur=_pc3.selectbox("貨幣",_cur_opts,
                                                  index=_cur_opts.index(_found_cur) if _found_cur in _cur_opts else 0,
                                                  key=f"pend_cur_{_tag}")
                            _p_date=clearable_date_input(st,_pc1,"日期",value=None,key="pend_date",clear_mode="checkbox")
                            _p_m=_pc2.selectbox("方法",["銀行轉賬","FPS","支票","現金","其他"],key="pend_m")
                            if st.form_submit_button("Save"):
                                if not _invs:
                                    st.warning("請先入 Invoice No.")
                                elif _missing:
                                    # 單號搵唔到就入待確認 = 即刻變孤兒，
                                    # 之後永遠配唔到銀行紀錄。先開訂單/
                                    # 改啱單號先入，唔好製造新孤兒。
                                    st.warning(
                                        "搵唔到訂單：" + "、".join(_missing)
                                        + "。請先開訂單或改啱單號，未入待確認。")
                                else:
                                    _pend.loc[len(_pend)] = {"客戶":_p_cust,"單號":", ".join(_invs),"金額":_p_amt,"貨幣":_p_cur,"日期":str(_p_date or ""),"方法":_p_m,"狀態":"待確認","配對銀行紀錄":"","備註":""}
                                    st.session_state["dept_待確認收款"]=ensure_workbench(_pend)
                                    _drive_worksheet("save_worksheet","待確認收款",st.session_state["dept_待確認收款"].to_csv(index=False))
                                    st.session_state["pend_search_gen"] = _gen + 1
                                    st.rerun()
                    if len(_pend) and len(_edited):
                        def _clean(v):
                            s=str(v or "").strip()
                            return "" if s in ("nan","NaT","None") else s
                        def _num(v):
                            return _safe_num(v)
                        # 已配對過的銀行紀錄不再出現，避免同一筆入賬配兩次。
                        # 新格式存「Transaction ID | 顯示文字」；舊格式只有顯示文字，一併排除。
                        _used_bank={_clean(v) for v in _pend.get("配對銀行紀錄",[]) if _clean(v)}
                        _used_tid={v.split("|")[0].strip() for v in _used_bank if "|" in v}
                        _pend_opts={}
                        for i,r in _pend.iterrows():
                            if _clean(r.get("狀態"))=="已確認": continue
                            if not any(_clean(r.get(c)) for c in
                                       ("客戶", "單號", "金額", "日期")):
                                continue
                            _label=" | ".join(x for x in [_clean(r.get("客戶")),_clean(r.get("單號")),f"{_clean(r.get('貨幣'))} {_clean(r.get('金額'))}".strip(),_clean(r.get("日期")),_clean(r.get("方法"))] if x) or "（未填資料的已知付款）"
                            _base=_label; _n=2
                            while _label in _pend_opts: _label=f"{_base}（第{_n}筆）"; _n+=1
                            _pend_opts[_label]=i
                        _bank_cols=["Bank Saving HKD","Bank Current HKD","Bank Saving/Current USD","Bank Saving/Current RMB","Bank Saving/Current JPY","Bank Saving/Current AUD","Bank Saving/Current GBP","Bank Saving/Current CAD","Bank Saving/Current EUR","Bank Time USD","Cash HKD","Cash RMB"]
                        _bank_opts={}
                        for i,r in _edited.iterrows():
                            _tid=_clean(r.get(TX_ID))
                            if _tid and _tid in _used_tid: continue
                            if _clean(r.get("p/r")).lower()=="p": continue
                            _amts=[f"{c} {_num(r.get(c)):,.2f}" for c in _bank_cols if _num(r.get(c))>0]
                            if not _amts: continue
                            _yy,_mm,_dd=_clean(r.get("yy")),_clean(r.get("mm")),_clean(r.get("dd"))
                            _months={"Jan":1,"Feb":2,"Mar":3,"Apr":4,"May":5,"Jun":6,"Jul":7,"Aug":8,"Sep":9,"Oct":10,"Nov":11,"Dec":12}
                            _mmn=_months.get(_mm[:3],int(_num(_mm)) if _num(_mm) else 0)
                            _date=f"{int(_num(_yy)):04d}-{_mmn:02d}-{int(_num(_dd)):02d}" if _num(_yy) and _mmn and _num(_dd) else ""
                            _who=" ".join(x for x in [_clean(r.get("company name")),_clean(r.get("description")),_clean(r.get("invoice no."))] if x)
                            _label=" | ".join(x for x in [_date,_who,"；".join(_amts),f"結餘 {_num(r.get('balance')):,.2f}" if _clean(r.get("balance")) else ""] if x)
                            if not _label or _label in _used_bank: continue
                            _base=_label; _n=2
                            while _label in _bank_opts: _label=f"{_base}（第{_n}筆）"; _n+=1
                            _bank_opts[_label]=(_tid or _label, max(_num(r.get(c)) for c in _bank_cols))
                        if _pend_opts:
                            st.caption("配對方法：① 揀上面一筆待確認的已知付款；② 揀 bank statement 入面實際收到嗰筆（扣咗銀行 charges，金額可以唔完全相同）；③ 按「確認入賬」。空白行、支出同已配對紀錄唔會出現。")
                            _selp=st.selectbox("① 已知付款（待確認）",list(_pend_opts),key="pend_sel")
                            if _bank_opts:
                                _target=_num(_pend.at[_pend_opts[_selp],"金額"]) if "金額" in _pend else 0
                                _kw=st.text_input("銀行紀錄關鍵字",key="pend_kw")
                                _sorted=sorted([k for k in _bank_opts if _kw.lower() in k.lower()], key=lambda k: abs(_bank_opts[k][1]-_target))
                                _selb=st.selectbox("② 銀行紀錄（最接近金額排先）",_sorted,key="pend_bank")
                                if st.button("③ 確認入賬",key="pend_confirm"):
                                    _pi=_pend_opts[_selp]
                                    _bank_amt = _bank_opts[_selb][1]
                                    # 入賬前先驗全部單號搵得返: 有一張
                                    # 搵唔到就成筆停，唔好入咗部分收款
                                    # 先發現，更加唔可以標已確認又綁走
                                    # 銀行紀錄令筆錢唔見去向。
                                    _inv_info3 = _fn("finance_tools",
                                                     "invoice_info")
                                    _split3 = _fn("finance_tools",
                                                  "split_invoice_nos")
                                    _missing3 = [
                                        v for v in _split3(
                                            _pend.at[_pi, "單號"])
                                        if not _inv_info3(order_dfs(), v)]
                                    if _missing3:
                                        st.error(
                                            "以下單號搵唔到訂單，未確認入賬："
                                            + "、".join(_missing3)
                                            + "。請先開訂單或改啱單號。")
                                        st.stop()
                                    _detail = mark_invoices_paid(
                                        _pend.at[_pi,"單號"], _bank_amt,
                                        str(_pend.at[_pi,"貨幣"] or "HKD"),
                                        str(_pend.at[_pi,"日期"] or ""))
                                    _bank_tid = _bank_opts[_selb][0]
                                    for _fi, _fr in _edited.iterrows():
                                        if _clean(_fr.get(TX_ID)) == _bank_tid:
                                            _edited.at[_fi, "invoice no."] = str(_pend.at[_pi,"單號"] or "")
                                            _projs = [d.get("項目名稱","") for d in _detail if d.get("項目名稱")]
                                            if _projs:
                                                _edited.at[_fi, "Project Name"] = ", ".join(dict.fromkeys(_projs))
                                            _edited.at[_fi, "Project Income"] = f"{-_bank_amt:,.2f}"
                                            break
                                    st.session_state[_key] = ensure_workbench(_edited)
                                    _ = _drive_worksheet("save_worksheet", _d, st.session_state[_key].to_csv(index=False))
                                    _pend.at[_pi,"狀態"]="已確認"
                                    _pend.at[_pi,"配對銀行紀錄"]=f"{_bank_opts[_selb][0]} | {_selb}" if _bank_opts[_selb][0]!=_selb else _selb
                                    st.session_state["dept_待確認收款"]=_pend
                                    _ = _drive_worksheet("save_worksheet","待確認收款",_pend.to_csv(index=False))
                                    st.success(f"已確認入賬：銀行總額 {_bank_amt:,.2f}，分攤明細如下")
                                    display_df(st, pd.DataFrame(_detail), use_container_width=True, hide_index=True)
                            else:
                                st.info("暫時未有可配對的銀行入賬紀錄：請先在上面上載／填入 bank statement 的收款行，之後再返嚟配對。")
                _receivables = _fn("finance_tools", "receivables")
                _payroll_calc = _fn("finance_tools", "payroll")
                if _fin_page=="錄入報表":
                    _balance_summary = _fn("finance_tools", "balance_summary")
                    st.subheader(T("balance_sheet"))
                    _c1, _c2 = st.columns(2)
                    _from = clearable_date_input(st, _c1, T("from_date"), value=None, key="bs_from")
                    _to = clearable_date_input(st, _c2, T("to_date"), value=None, key="bs_to")
                    _bs, _sum = _balance_summary(_edited, _from, _to)
                    _m1, _m2, _m3 = st.columns(3)
                    _m1.metric(T("income"), f"HK${_sum['收入']:,.0f}")
                    _m2.metric(T("expense"), f"HK${_sum['支出']:,.0f}")
                    _m3.metric(T("balance"), f"HK${_sum['結餘']:,.0f}")
                    _bs["配對待確認"]=_bs.get("invoice no.", "")
                    _bs["配對供應商發票"]=_bs.get("supplier invoice no.", "")
                    st.caption("配對方法：客人入賬喺「配對待確認」入 Invoice No.；公司付款俾供應商，"
                               "喺「配對供應商發票」入 supplier invoice no.。一筆金額 settle 多張 invoice，"
                               "兩邊都用逗號分隔（例：A1, A2, A3）。客人嗰邊系統會用銀行嗰行實際入賬金額同貨幣，"
                               "按每張訂單金額分攤，明細總和等於銀行總額；供應商嗰邊會將幾張 supplier invoice "
                               "一齊寫返入 supplier invoice no.，明細列明銀行總額同每張單號。")
                    _bs=strip_date_times(_bs)
                    _bs_edit=st.data_editor(_bs, use_container_width=True, key="bs_editor", column_config=_table_column_config(st, list(_bs.columns), _col_label), disabled=True if not _can_edit_dept else (["balance"] if "balance" in _bs else []))
                    if _can_edit_dept and st.button("配對並儲存（客人改已付／供應商記錄）",key="bs_match"):
                        _rac = _fn("finance_tools", "report_amount_currency")
                        _all_detail = []
                        _supplier_detail = []
                        _split_invs = _fn("finance_tools", "split_invoice_nos")
                        for i,r in _bs_edit.iterrows():
                            _sup_text = str(r.get("配對供應商發票","") or "").strip()
                            if _sup_text:
                                _sup_list = _split_invs(_sup_text)
                                _amt_s, _ccy_s, _acct_s = _rac(r)
                                for _sup in _sup_list:
                                    _supplier_detail.append({"Supplier Invoice No.": _sup,
                                                             "銀行總額": _amt_s, "貨幣": _ccy_s,
                                                             "出賬戶口欄": _acct_s,
                                                             "同筆 settle 張數": len(_sup_list)})
                                if i in _edited.index and "supplier invoice no." in _edited.columns:
                                    _edited.at[i, "supplier invoice no."] = ", ".join(_sup_list)
                            _inv_text = str(r.get("配對待確認","") or "").strip()
                            if not _inv_text:
                                continue
                            _amt, _ccy, _acct = _rac(r)
                            _yy = str(r.get("yy","") or "").strip()
                            _mm = str(r.get("mm","") or "").strip()
                            _dd = str(r.get("dd","") or "").strip()
                            _months={"Jan":"01","Feb":"02","Mar":"03","Apr":"04","May":"05","Jun":"06",
                                     "Jul":"07","Aug":"08","Sep":"09","Oct":"10","Nov":"11","Dec":"12"}
                            _mm = _months.get(_mm[:3], _mm.zfill(2) if _mm.isdigit() else _mm)
                            _paid_date = f"{_yy}-{_mm}-{_dd.zfill(2) if _dd.isdigit() else _dd}"
                            _detail = mark_invoices_paid(_inv_text, _amt, _ccy, _paid_date)
                            for _drow in _detail:
                                _drow["銀行總額"] = _amt
                                _drow["入賬戶口欄"] = _acct
                            _all_detail += _detail
                            if i in _edited.index and "invoice no." in _edited.columns:
                                _edited.at[i, "invoice no."] = _inv_text
                                _projs = [d.get("項目名稱","") for d in _detail if d.get("項目名稱")]
                                if _projs and "Project Name" in _edited.columns:
                                    _edited.at[i, "Project Name"] = ", ".join(dict.fromkeys(_projs))
                                if "Project Income" in _edited.columns:
                                    _edited.at[i, "Project Income"] = f"{-_amt:,.2f}"
                        if _all_detail or _supplier_detail:
                            st.session_state[_key] = ensure_workbench(_edited)
                            _drive_worksheet("save_worksheet", _d,
                                             st.session_state[_key].to_csv(index=False))
                            if _all_detail:
                                st.success("已配對，invoice 改已付；分攤明細（總和等於銀行總額）：")
                                display_df(st, pd.DataFrame(_all_detail), use_container_width=True, hide_index=True)
                            if _supplier_detail:
                                st.success("已記錄供應商付款：一筆金額 settle 多張 supplier invoice，明細如下：")
                                display_df(st, pd.DataFrame(_supplier_detail), use_container_width=True, hide_index=True)
                        else:
                            st.warning("未有入 Invoice No.，冇配對到任何單")
                    st.download_button(f"報表 {T('download_csv')}",
                                       data=csv_download_bytes(strip_date_times(_bs)),
                                       file_name="balance_sheet.csv", mime="text/csv", key="dl_bs_csv",
                                       on_click=_log_action, args=("下載報表 CSV", "balance_sheet.csv"))
                    st.subheader(T("receivables"))
                    _orders_src = st.session_state.get("orders_df")
                    if _orders_src is None or _orders_src.empty:
                        _orders_src = load_orders(SAMPLE_EXCEL)
                    _rec = _receivables(_orders_src)
                    display_df(st, _rec[["訂單編號", "客戶名稱", "金額", "日期", "收款狀態", "已過日數"]],
                                 use_container_width=True)
                    st.metric(T("unpaid_total"),
                              f"HK${_rec.loc[_rec['收款狀態'] == '未收', '金額'].sum():,.0f}")
                    st.download_button(f"{T('receivables')} {T('download_csv')}",
                                       data=csv_download_bytes(strip_date_times(_rec)),
                                       file_name="receivables.csv", mime="text/csv", key="dl_rec_csv",
                                       on_click=_log_action, args=("下載應收 CSV", "receivables.csv"))
                    st.subheader(T("payroll"))
                    st.caption(T("payroll_note"))
                    _pay = st.data_editor(pd.DataFrame([{"員工": "", "基本薪金": 0, "Bonus": 0, "Commission": 0,
                                                         "Special allowance": 0, "扣減": 0}]),
                                          num_rows="dynamic", use_container_width=True, key="payroll_editor")
                    if not _pay.empty:
                        _p = _payroll_calc(_pay)
                        display_df(st, _p, use_container_width=True)
                        st.download_button(f"{T('payroll')} {T('download_csv')}",
                                           data=csv_download_bytes(_p),
                                           file_name="payroll.csv", mime="text/csv", key="dl_pay_csv",
                                           on_click=_log_action, args=("下載出糧 CSV", "payroll.csv"))
                        if st.button("儲存出糧表", key="save_payroll"):
                            st.session_state["saved_payroll"] = _pay.copy()
                            _log_action("儲存出糧表", f"共 {len(_pay)} 行")
                            st.success(f"已儲存出糧表，共 {len(_pay)} 行")
                        if "saved_payroll" in st.session_state:
                            st.download_button("下載已儲存出糧表 CSV",
                                               data=csv_download_bytes(st.session_state["saved_payroll"]),
                                               file_name="payroll_saved.csv", mime="text/csv",
                                               key="dl_saved_payroll",
                                               on_click=_log_action,
                                               args=("下載已儲存出糧表 CSV", "payroll_saved.csv"))

                if _fin_page=="做賬" and _perm("做賬") != "無":
                    from accounting_tools import (DEFAULT_CHART as _chart_def,
                        journals_from_orders as _j_orders, journals_from_finance as _j_fin,
                        manual_journal as _j_manual, validate_journals as _j_valid,
                        trial_balance as _tb, profit_and_loss as _pl,
                        balance_sheet as _bs_acct, JOURNAL_COLS as _jcols)
                    _acct_edit = _perm("做賬") == "可編輯"
                    st.subheader("做賬")
                    st.caption("分錄自動由 Sales 訂單（出 invoice 借應收／貸銷售、已付借銀行／貸應收）"
                               "同 Finance 報表（開支、銀行入出賬）生成；手動分錄同科目表存入 Drive。"
                               "呢度係會計師可用嘅賬目記錄，唔代替核數／報稅。")
                    # 科目表 (Drive worksheet 做賬科目, 冇就用預設)
                    if "acct_chart" not in st.session_state:
                        _drc = _drive_worksheet("get_worksheet", "做賬科目")
                        if _drc and _drc.get("csv"):
                            import io as _ioc
                            st.session_state["acct_chart"] = pd.read_csv(
                                _ioc.StringIO(_drc["csv"]), dtype=str).fillna("").to_dict("records")
                        else:
                            st.session_state["acct_chart"] = [
                                {"科目編號": c, "科目名稱": n, "類別": ty} for c, n, ty in _chart_def]
                    _chart = st.session_state["acct_chart"]
                    _acct_names = [str(c.get("科目名稱") or "").strip() for c in _chart if str(c.get("科目名稱") or "").strip()]
                    with st.expander("科目表", expanded=False):
                        display_df(st, pd.DataFrame(_chart), use_container_width=True, hide_index=True)
                        if _acct_edit:
                            with st.form(key="acct_add_chart", clear_on_submit=True):
                                _ac1, _ac2, _ac3 = st.columns(3)
                                _new_code = _ac1.text_input("科目編號")
                                _new_name = _ac2.text_input("科目名稱")
                                _new_type = _ac3.selectbox("類別", ["資產","負債","權益","收入","開支"])
                                if st.form_submit_button("新增科目"):
                                    if _new_name.strip() and _new_name.strip() not in _acct_names:
                                        _chart.append({"科目編號": _new_code.strip(),
                                                       "科目名稱": _new_name.strip(), "類別": _new_type})
                                        _sv = _drive_worksheet("save_worksheet", "做賬科目",
                                                               pd.DataFrame(_chart).to_csv(index=False))
                                        _log_action("做賬新增科目", _new_name.strip())
                                        st.success("已新增科目" + ("" if (_sv or {}).get("ok") else "（未確認存入 Drive）"))
                                        st.rerun()
                                    else:
                                        st.warning("科目名稱唔可以空白或重複")
                    # 手動分錄 (Drive worksheet 做賬分錄)
                    if "acct_manual" not in st.session_state:
                        _drm = _drive_worksheet("get_worksheet", "做賬分錄")
                        if _drm and _drm.get("csv"):
                            import io as _iom
                            st.session_state["acct_manual"] = pd.read_csv(
                                _iom.StringIO(_drm["csv"]), dtype=str).fillna("").to_dict("records")
                        else:
                            st.session_state["acct_manual"] = []
                    if _acct_edit:
                        with st.expander("新增手動分錄", expanded=False):
                            with st.form(key="acct_add_journal", clear_on_submit=True):
                                _jc1, _jc2, _jc3 = st.columns(3)
                                _j_date = clearable_date_input(st, _jc1, "日期", value=None, key="acct_journal_date", clear_mode="checkbox")
                                _j_debit = _jc2.selectbox("借方科目", _acct_names)
                                _j_credit = _jc3.selectbox("貸方科目", _acct_names)
                                _j_amt = _jc1.text_input("金額")
                                _j_memo = _jc2.text_input("摘要")
                                if st.form_submit_button("儲存分錄"):
                                    _rows_new, _err = _j_manual(str(_j_date or ""), _j_debit, _j_credit, _j_amt, _j_memo)
                                    if _err:
                                        st.error(_err)
                                    else:
                                        st.session_state["acct_manual"] = st.session_state["acct_manual"] + _rows_new
                                        _sv = _drive_worksheet("save_worksheet", "做賬分錄",
                                                               pd.DataFrame(st.session_state["acct_manual"]).to_csv(index=False))
                                        _log_action("做賬手動分錄", f"{_j_debit} / {_j_credit} {_j_amt}")
                                        st.success("已儲存分錄" + ("" if (_sv or {}).get("ok") else "（未確認存入 Drive）"))
                                        st.rerun()
                    _manual_rows = []
                    for _r in st.session_state["acct_manual"]:
                        _manual_rows.append({c: _r.get(c, "") for c in _jcols})
                    _all_rows = _j_orders(order_dfs(), receipts_df().to_dict("records")) + _j_fin(_edited) + _manual_rows
                    _ok_bal, _td, _tc = _j_valid(_all_rows)
                    st.caption(f"分錄共 {len(_all_rows)} 行｜借方總額 {_td:,.2f}｜貸方總額 {_tc:,.2f}｜"
                               + ("借貸平衡 ✓" if _ok_bal else "借貸唔平衡，請檢查手動分錄"))
                    _jdf = pd.DataFrame(_all_rows, columns=_jcols)
                    st.markdown("**分錄日記賬**")
                    display_df(st, strip_date_times(_jdf), use_container_width=True, hide_index=True)
                    st.download_button("⬇ 下載分錄 CSV", data=csv_download_bytes(strip_date_times(_jdf)),
                                       file_name="journal.csv", mime="text/csv", key="dl_journal_csv",
                                       on_click=_log_action, args=("下載做賬分錄 CSV", "journal.csv"))
                    _led, _tb_d, _tb_c = _tb(_all_rows, _chart)
                    st.markdown("**總賬／試算表**")
                    display_df(st, pd.DataFrame(_led), use_container_width=True, hide_index=True)
                    st.caption(f"試算表借方 {_tb_d:,.2f}｜貸方 {_tb_c:,.2f}")
                    _inc, _exp, _tinc, _texp, _profit = _pl(_all_rows, _chart)
                    st.markdown("**損益表**")
                    display_df(st, pd.DataFrame(_inc + _exp), use_container_width=True, hide_index=True)
                    _pm1, _pm2, _pm3 = st.columns(3)
                    _pm1.metric("收入總額", f"HK${_tinc:,.2f}")
                    _pm2.metric("開支總額", f"HK${_texp:,.2f}")
                    _pm3.metric("盈餘／（虧損）", f"HK${_profit:,.2f}")
                    _assets, _liab, _equity, _bs_profit, _ta, _tl, _te = _bs_acct(_all_rows, _chart)
                    st.markdown("**資產負債表**")
                    display_df(st, pd.DataFrame(_assets + _liab + _equity), use_container_width=True, hide_index=True)
                    _bm1, _bm2, _bm3 = st.columns(3)
                    _bm1.metric("資產總額", f"HK${_ta:,.2f}")
                    _bm2.metric("負債總額", f"HK${_tl:,.2f}")
                    _bm3.metric("權益（含本期盈餘）", f"HK${_te:,.2f}")
                    st.caption("資產 = 負債 + 權益" + (" ✓" if abs(_ta - _tl - _te) < 0.005 else "（未平衡：可能未入期初結餘／股本，可用手動分錄補）"))
                    _rep_df = pd.DataFrame(_led)
                    st.download_button("⬇ 下載試算表／總賬 CSV", data=csv_download_bytes(_rep_df),
                                       file_name="trial_balance.csv", mime="text/csv", key="dl_tb_csv",
                                       on_click=_log_action, args=("下載試算表 CSV", "trial_balance.csv"))
                st.divider()

if _show(6):
    with t6:
        st.subheader(T("dashboard"))
        from pivot_tools import (AGG_LABELS as _PV_AGG, DEFAULT_VIEWS as _PV_DEF,
                                 NONE as _PV_NONE, TABLE_DEPT as _PV_TDEPT,
                                 TABLE_LABELS as _PV_TLAB, apply_filters as _pv_filter,
                                 enrich_dates as _pv_enrich, numeric_cols as _pv_numcols,
                                 order_metrics as _pv_metrics, pivot as _pv_pivot,
                                 views_from_csv as _pv_from_csv,
                                 views_to_csv as _pv_to_csv)
        from pivot_tools import (combined_orders as _pv_combined,
                                 pivot_basis as _pv_basis)
        from datetime import date as _date_cls
        _pv_tables = [t for t in _PV_TDEPT
                      if _is_admin or _demo_mode() or _dept_perm(_PV_TDEPT[t]) != "無"]
        # 預設儀表板: 市面 SME ERP/會計常用 widget, 真數據直接計
        from dashboard_tools import build_dashboard as _build_dash
        from dashboard_tools import filter_demo_tables as _filter_demo
        _include_demo = st.toggle(
            "包括示範（DEMO）數據", value=_demo_mode(),
            key="dash_include_demo",
            help="預設剔走 DEMO／示範行，總覽只計真數據；開先一齊計。")
        _dash_tables = {t: load_dept_df(t) for t in _pv_tables
                        if t != "全部訂單"}  # 合併表只俾樞紐，唔係真 worksheet
        _dash_tables, _demo_excluded = _filter_demo(
            _dash_tables, include_demo=_include_demo)
        if _demo_excluded:
            st.caption(f"已剔走 {_demo_excluded} 行示範（DEMO）數據，"
                       "下面數字只計真數據；開上面開關先包括。")
        elif _include_demo:
            st.caption("而家包括示範（DEMO）數據。")
        _dash = _build_dash(_dash_tables, _date_cls.today())
        st.caption(f"訂單 {_dash['order_count']} 張｜客戶 {_dash['customer_count']} 個｜"
                   f"平均訂單 HK${_dash['avg_order']:,.0f}")
        # 張數口徑拆開講明: 銷售 + 棺材 = 總數，唔好同產品透視對唔上
        _comb_dash = _pv_combined(_dash_tables.get("Sales"),
                                  _dash_tables.get("Sales棺材"),
                                  _filter_demo({"_": receipts_df()},
                                               _include_demo)[0]["_"]
                                  .to_dict("records"),
                                  _filter_demo({"_": lines_df()},
                                               _include_demo)[0]["_"]
                                  .to_dict("records"))
        if len(_comb_dash):
            _src_counts = _comb_dash["來源表"].value_counts().to_dict()
            st.caption("訂單口徑：銷售訂單 "
                       f"{_src_counts.get('銷售訂單', 0)} 張＋棺材訂單 "
                       f"{_src_counts.get('棺材訂單', 0)} 張＝"
                       f"{len(_comb_dash)} 張（產品透視揀「全部訂單」"
                       "就係呢個口徑；揀單一表就只計嗰張表）。")
        st.caption(_dash.get("basis", ""))
        for _row_start in (0, 4):
            _kcols = st.columns(4)
            for _kcol, (_klabel, _kval, _kdelta, _kunit) in zip(
                    _kcols, _dash["kpis"][_row_start:_row_start + 4]):
                _kcol.metric(_klabel,
                             f"{_kval:,.1f}%" if _kunit == "%" else f"HK${_kval:,.0f}",
                             delta=(f"{_kdelta:+.1f}% 較上月" if _kdelta is not None else None))
        if _dash["alerts"]:
            st.markdown("**待辦提醒**")
            for _alert in _dash["alerts"]:
                st.warning(_alert)
        st.markdown("**近 12 個月：開單／已收款／支出／淨現金流**")
        _trend_df = pd.DataFrame(_dash["trend"]).set_index("月份")
        st.bar_chart(_trend_df[["開單", "已收款", "支出"]])
        st.line_chart(_trend_df[["淨現金流"]])
        _d1, _d2 = st.columns(2)
        with _d1:
            st.markdown("**應收賬齡（未收款）**")
            _aging_df = pd.DataFrame(_dash["aging"])
            display_df(st, _aging_df, use_container_width=True, hide_index=True)
            st.bar_chart(_aging_df.set_index("賬齡")[["金額"]])
            st.markdown("**訂單狀態分佈**")
            display_df(st, pd.DataFrame(_dash["status"]), use_container_width=True,
                         hide_index=True)
        with _d2:
            st.markdown("**Top 10 客戶（開單總額）**")
            display_df(st, pd.DataFrame(_dash["top_customers"]),
                         use_container_width=True, hide_index=True)
            st.markdown("**支出分類（近 12 個月）**")
            if _dash["expenses"]:
                _exp_df = pd.DataFrame(_dash["expenses"])
                display_df(st, _exp_df, use_container_width=True, hide_index=True)
                st.bar_chart(_exp_df.set_index("分類")[["金額"]])
            else:
                st.caption("未有支出紀錄（Finance 報表入咗開支先會顯示）。")
        st.markdown("**逾期發票（金額最大先跟進）**")
        if _dash["overdue"]:
            display_df(st, pd.DataFrame(_dash["overdue"]), use_container_width=True,
                         hide_index=True)
        else:
            st.success("冇逾期發票。")
        _d3, _d4 = st.columns(2)
        with _d3:
            st.markdown("**待付款清單**")
            if _dash["payables"]:
                display_df(st, pd.DataFrame(
                    [{k: v for k, v in _p.items() if not k.startswith("_")}
                     for _p in _dash["payables"]]),
                    use_container_width=True, hide_index=True)
            else:
                st.caption("暫時未有待付款。")
        with _d4:
            st.markdown("**最近訂單**")
            display_df(st, pd.DataFrame(_dash["recent"]), use_container_width=True,
                         hide_index=True)
        st.divider()
        st.markdown("### 自訂樞紐分析（自己揀欄）")
        # 已儲存總覽 (Drive「總覽設定」; 未儲存過用預設總覽)
        if "pivot_views" not in st.session_state:
            _dr_pv = _drive_worksheet("get_worksheet", "總覽設定")
            _saved = _pv_from_csv((_dr_pv or {}).get("csv") or "")
            st.session_state["pivot_views"] = _saved or [dict(v) for v in _PV_DEF]
        _views = st.session_state["pivot_views"]
        _can_save_pv = _is_admin or _demo_mode() or _perm("Dashboard") == "可編輯"
        _names = [v["name"] for v in _views] + ["＋ 新增總覽"]
        if st.session_state.get("_pv_pending_pick") in _names:
            st.session_state["pv_pick"] = st.session_state.pop("_pv_pending_pick")
        elif st.session_state.get("pv_pick") not in _names:
            st.session_state.pop("pv_pick", None)
        _pick = st.selectbox("總覽", _names, key="pv_pick")
        _is_new = _pick == "＋ 新增總覽"
        _cfg = ({"name": "", "table": _pv_tables[0] if _pv_tables else "Sales",
                 "row": "", "col": _PV_NONE, "value": "", "agg": "sum", "filters": []}
                if _is_new else dict(next(v for v in _views if v["name"] == _pick)))
        _vk = re.sub(r"\W+", "_", _pick)  # 換總覽即換 widget key, 載入該設定
        if not _pv_tables:
            st.info("你未有任何部門權限，未能建立總覽。")
        else:
            _t1, _t2 = st.columns([2, 3])
            _table = _t1.selectbox(
                "資料表", _pv_tables,
                index=_pv_tables.index(_cfg["table"]) if _cfg.get("table") in _pv_tables else 0,
                format_func=lambda t: _PV_TLAB.get(t, t), key=f"pv_table_{_vk}")
            if _table == "全部訂單":
                # 銷售＋棺材統一口徑，產品透視唔再漏棺材嗰幾張
                _df = _pv_enrich(_pv_combined(
                    load_dept_df("Sales"), load_dept_df("Sales棺材"),
                    receipts_df().to_dict("records"),
                    lines_df().to_dict("records")))
            else:
                _df = _pv_enrich(load_dept_df(_table))
                if _table in ("Sales", "Sales棺材"):
                    from pivot_tools import enrich_payment as _pv_pay
                    _df = _pv_pay(_df, receipts_df().to_dict("records"),
                                  lines_df().to_dict("records")
                                  if _table == "Sales" else None)
            _df, _pv_demo_n = _filter_demo({"_": _df},
                                           include_demo=_include_demo)
            _df = _df["_"]
            st.caption(_pv_basis(_table, len(_df))
                       + (f"（已剔走 {_pv_demo_n} 行示範數據）"
                          if _pv_demo_n else ""))
            _cols = [c for c in _df.columns if c not in ("Transaction ID", "Attachment")]
            _numcols = _pv_numcols(_df)
            def _idx(opts, val, default=0):
                return opts.index(val) if val in opts else default
            _r1, _r2, _r3, _r4 = st.columns(4)
            _row = _r1.selectbox("行（分組）", _cols, index=_idx(_cols, _cfg.get("row")),
                                 key=f"pv_row_{_vk}_{_table}")
            _col_opts = [_PV_NONE] + [c for c in _cols if c != _row]
            _col = _r2.selectbox("列（分組）", _col_opts,
                                 index=_idx(_col_opts, _cfg.get("col")),
                                 key=f"pv_col_{_vk}_{_table}")
            _agg = _r3.selectbox("計算", list(_PV_AGG), index=_idx(list(_PV_AGG), _cfg.get("agg")),
                                 format_func=lambda a: _PV_AGG[a], key=f"pv_agg_{_vk}")
            _value = _r4.selectbox("數值欄", _numcols or _cols,
                                   index=_idx(_numcols or _cols, _cfg.get("value")),
                                   key=f"pv_value_{_vk}_{_table}",
                                   disabled=(_agg == "count"))
            # 篩選: 最多兩個, 揀欄再揀值 (多選)
            _filters = []
            _cfg_filters = _cfg.get("filters") or []
            for _fi in range(2):
                _fc = _cfg_filters[_fi] if _fi < len(_cfg_filters) else {}
                _f1, _f2 = st.columns([1, 2])
                _fopts = [_PV_NONE] + _cols
                _fcol = _f1.selectbox(f"篩選欄 {_fi + 1}", _fopts,
                                      index=_idx(_fopts, _fc.get("col")),
                                      key=f"pv_fcol{_fi}_{_vk}_{_table}")
                if _fcol != _PV_NONE:
                    _vals = sorted({str(v).strip() for v in _df[_fcol]
                                    if str(v).strip() not in ("", "nan", "None")})[:300]
                    _sel = _f2.multiselect(
                        f"篩選值 {_fi + 1}（唔揀 = 全部）", _vals,
                        default=[v for v in (_fc.get("values") or []) if v in _vals],
                        key=f"pv_fval{_fi}_{_vk}_{_table}_{_fcol}")
                    if _sel:
                        _filters.append({"col": _fcol, "values": _sel})
            _out = _pv_pivot(_pv_filter(_df, _filters), _row, _col, _value, _agg)
            if _out is None or not len(_out):
                st.info("呢個組合未有數據：換行／列欄位，或者放寬篩選。")
            else:
                display_df(st, strip_date_times(_out), use_container_width=True,
                             hide_index=True)
                if len(_out.columns) == 2 and len(_out) > 2:
                    try:
                        st.bar_chart(_out.iloc[:-1].set_index(_out.columns[0]))
                    except Exception:
                        pass
                st.download_button(
                    "下載呢個總覽 CSV",
                    data=csv_download_bytes(strip_date_times(_out)),
                    file_name=f"{_pick if not _is_new else '總覽'}.csv", mime="text/csv",
                    key=f"dl_pv_{_vk}",
                    on_click=_log_action, args=("下載總覽 CSV", _pick))
            # 儲存 / 修改 / 刪除總覽
            if _can_save_pv:
                _s1, _s2, _s3 = st.columns([3, 1, 1])
                _vname = _s1.text_input("總覽名稱", value=_cfg.get("name", ""),
                                        key=f"pv_name_{_vk}")
                def _save_views(views):
                    st.session_state["pivot_views"] = views
                    _sv = _drive_worksheet("save_worksheet", "總覽設定",
                                           _pv_to_csv(views))
                    return bool(_sv and _sv.get("ok"))
                if _s2.button("儲存總覽", key=f"pv_save_{_vk}"):
                    if not _vname.strip():
                        st.warning("俾個名稱先儲存。")
                    else:
                        _new_cfg = {"name": _vname.strip(), "table": _table,
                                    "row": _row, "col": _col, "value": _value,
                                    "agg": _agg, "filters": _filters}
                        _rest = [v for v in _views if v["name"] != _pick
                                 and v["name"] != _vname.strip()]
                        _ok = _save_views(_rest + [_new_cfg])
                        _log_action("儲存總覽", _vname.strip())
                        st.success("已儲存總覽" + ("" if _ok else "（未確認存入 Drive）"))
                        st.session_state["_pv_pending_pick"] = _vname.strip()
                        st.rerun()
                if not _is_new and _s3.button("刪除總覽", key=f"pv_del_{_vk}"):
                    _ok = _save_views([v for v in _views if v["name"] != _pick])
                    _log_action("刪除總覽", _pick)
                    st.success("已刪除" + ("" if _ok else "（未確認存入 Drive）"))
                    st.session_state["_pv_pending_pick"] = _names[0] if len(_names) > 1 else "＋ 新增總覽"
                    st.rerun()
            else:
                st.caption("只讀權限：可以揀欄分析同下載，唔可以儲存／刪除總覽。")

if _show(5):
    with t5:
        st.subheader(T("admin"))
        st.caption(f"版本 VERSION：{VERSION}｜部署標記：{DEPLOY_MARKER}")
        if _IMP_DEGRADED:
            st.error(_version_warning()
                     + f"（現時版本 {VERSION}；如標記唔係最新部署，"
                       "即係仲行緊舊快取，等部署完成再重新整理。）")
        else:
            st.caption("模組完整：冇降級，版本一致。")
        _mv_rows = _module_version_report()
        _mv_bad = [r for r in _mv_rows if r["狀態"] != "一致"]
        if _mv_bad:
            st.warning("⚠ 模組版本未完全一致（混版或未標記 MODULE_VERSION）："
                       + "、".join(f"{r['模組']}={r['模組版本']}"
                                   f"（{r['狀態']}）" for r in _mv_bad)
                       + f"。app 版本係 {VERSION}；推送時各模組要一齊更新"
                         " MODULE_VERSION，等部署完成後重新整理再檢查。")
        st.dataframe(pd.DataFrame(_mv_rows), hide_index=True,
                     use_container_width=True)
        st.markdown("### 🧾 操作紀錄")
        st.caption("記錄每位用戶的登入、查詢、上載、修改、儲存及下載。只有管理員可檢視。"
                   "操作紀錄會自動備份去公司 Drive「操作紀錄」工作頁永久保存，"
                   "唔使人手處理；app restart / redeploy 唔會清空 Drive 嗰份。")
        if st.button("🔄 自動備份：立即備份一次", key="audit_backup_now"):
            st.success("已自動備份去公司 Drive「操作紀錄」。"
                       if _flush_audit_to_drive(force=True)
                       else "暫時未能備份，系統會自動再試；紀錄仍保留喺伺服器。")
        else:
            _flush_audit_to_drive(force=True)
        # 操作紀錄按檔案 mtime 快取, 唔好每次 rerun 讀晒成個 log 檔
        try:
            _log_sig = (os.path.getmtime(ACTION_LOG_PATH), os.path.getsize(ACTION_LOG_PATH))
        except Exception:
            _log_sig = None
        if st.session_state.get("_log_cache_sig") != _log_sig:
            try:
                from action_log import merge_records as _merge_logs
                from action_log import records_from_csv as _logs_csv
                _dr_logs = _drive_worksheet("get_worksheet", "操作紀錄")
                _drive_logs = _logs_csv((_dr_logs or {}).get("csv") or "")
            except Exception:
                _drive_logs = []
            _merged_logs = _merge_logs(
                _drive_logs, read_records(ACTION_LOG_PATH, limit=0))
            st.session_state["_log_cache"] = list(
                reversed(_merged_logs))[:2000]
            st.session_state["_log_cache_sig"] = _log_sig
        _all_logs = st.session_state.get("_log_cache", [])
        _log_emails = sorted({r["email"] for r in _all_logs})
        _log_who = st.selectbox("邊個人", ["全部人"] + _log_emails, key="action_log_who")
        _shown_logs = [r for r in _all_logs if _log_who == "全部人" or r["email"] == _log_who][:500]
        if _shown_logs:
            display_df(st, pd.DataFrame(_shown_logs), use_container_width=True)
            st.download_button("⬇ 下載操作紀錄 CSV",
                               data=csv_download_bytes(pd.DataFrame(_shown_logs)),
                               file_name="action_log.csv", mime="text/csv", key="dl_action_log",
                               on_click=_log_action, args=("下載操作紀錄 CSV", _log_who))
        else:
            st.caption("未有紀錄")
        st.divider()
        # 上載質量待處理清單 (admin only): 重複/版本/亂碼建議, 刪除要人批准
        if _pkg_has("quality_check"):
            st.markdown("### 📋 上載質量待處理")
            try:
                from quality_tools import list_pending as _q_pending
                _q_rows = _q_pending()
                if _q_rows:
                    st.caption(f"共 {len(_q_rows)} 份文件有質量問題。系統只俾建議，"
                               "刪除／覆蓋／搬移要管理員逐項批准，唔會自動做。")
                    display_df(st, pd.DataFrame(_q_rows),
                               use_container_width=True, hide_index=True)
                else:
                    st.caption("未有質量問題文件。")
            except Exception as _qe:
                st.warning(f"質量清單未能載入：{_qe}")
        else:
            _pkg_locked("文件質量檢查", "Growth")
        st.divider()
        # 問題報告 (admin only, 呢頁本身已限 admin)
        from problem_reports import STATUSES as _pr_statuses, update_status as _pr_update, pending_count as _pr_pending
        st.markdown("### 🛠 問題報告")
        _pr_rows_admin, _pr_load_ok = _load_problem_reports()
        if not _pr_load_ok:
            st.error("未能由 Drive 讀取問題報告，請稍後 refresh 再試。")
        elif not _pr_rows_admin:
            st.caption("未有問題報告。用戶喺左邊欄「報告問題」提交之後會喺度出現。")
        else:
            st.caption(f"共 {len(_pr_rows_admin)} 個報告，待處理 {_pr_pending(_pr_rows_admin)} 個。最新喺最底。")
            display_df(st, pd.DataFrame(_pr_rows_admin), use_container_width=True, hide_index=True)
            _pr_labels = [f"{i + 1}. {_r['時間']}｜{_r['用戶']}｜{_r['頁面／部門']}｜{_r['狀態']}｜{_r['問題描述'][:40]}"
                          for i, _r in enumerate(_pr_rows_admin)]
            _pr_pick = st.selectbox("揀報告改狀態", _pr_labels, key="pr_admin_pick")
            _pr_idx = _pr_labels.index(_pr_pick)
            _pr_new_status = st.selectbox("新狀態", _pr_statuses,
                                          index=_pr_statuses.index(_pr_rows_admin[_pr_idx]["狀態"]),
                                          key="pr_admin_status")
            if st.button("儲存報告狀態", key="pr_admin_save"):
                _pr_updated, _pr_uerr = _pr_update(_pr_rows_admin, _pr_idx, _pr_new_status)
                if _pr_uerr:
                    st.error(_pr_uerr)
                elif _save_problem_reports(_pr_updated):
                    _log_action("更新問題報告狀態", f"第 {_pr_idx + 1} 個 -> {_pr_new_status}")
                    st.success("已儲存到 Drive。")
                    st.rerun()
                else:
                    st.error("儲存失敗，未能存入 Drive，請稍後再試。")
        st.divider()
        # 公司 Package 設定 (admin only, 呢頁本身已限 admin)
        _PKGS = _fn("package_settings", "PACKAGES")
        _CAPS = _fn("package_settings", "CAPS")
        _ADDONS = _fn("package_settings", "ADDONS")
        _trial_status = _fn("package_settings", "trial_status")
        _pkg_rows = _fn("package_settings", "to_rows")
        _cp = st.session_state.get("company_package") or {}
        st.markdown("### 📦 公司 Package")
        st.caption(f"現時: {_cp.get('package','Free')}（年 invoice 上限 HK${_CAPS.get(_cp.get('package','Free'),50000):,}）"
                   f"｜{_trial_status(_cp)}"
                   f"｜Add-on: {', '.join(a for a in _ADDONS if (_cp.get('addons') or {}).get(a)) or '無'}"
                   + ("" if _cp.get("configured") else "｜未設定過，現時全部部門開放，儲存後先按購買執行"))
        _pkg_choice = st.selectbox("Package", _PKGS,
            index=_PKGS.index(_cp.get("package")) if _cp.get("package") in _PKGS else 0, key="pkg_choice")
        import datetime as _dt_pkg
        _trial_default = None
        try:
            _trial_default = _dt_pkg.date.fromisoformat(_cp.get("trial_start") or "")
        except Exception:
            _trial_default = None
        _trial_date = clearable_date_input(st, st, "試用開始日期（3 個月免費試用）", value=_trial_default, key="pkg_trial_start")
        _addon_choices = {}
        _acols = st.columns(4)
        for _i, _a in enumerate(_ADDONS):
            _addon_choices[_a] = _acols[_i].checkbox(
                f"{_a} add-on", value=bool((_cp.get("addons") or {}).get(_a, True)), key=f"pkg_addon_{_a}")
        # 年 invoice 總額 (admin 資訊, 唔阻核心工作)
        try:
            _inv_total = 0.0
            for _odf in order_dfs().values():
                for _c in ("Amt", "總額(自動)", "總額（自動）", "金額", "Total"):
                    if _c in _odf.columns:
                        _inv_total += pd.to_numeric(_odf[_c].astype(str).str.replace(",", ""), errors="coerce").fillna(0).sum()
                        break
            _pkg_usage = _fn("package_settings", "usage")
            _u = _pkg_usage(_cp, _inv_total)
            st.markdown("**用量（客人 admin 可睇）**")
            _uc = st.columns(4)
            _uc[0].metric("Package", _u["package"])
            _uc[1].metric("已用年 invoice", f"HK${_u['used']:,.0f}")
            _uc[2].metric("剩餘用量", f"HK${_u['remaining']:,.0f}")
            _uc[3].metric("上限", f"HK${_u['cap']:,}")
            st.progress(_u["pct"] / 100)
            st.caption(f"已用 {_u['pct']:.1f}%｜{_u['trial']}｜Add-on: {', '.join(_u['addons']) or '無'}"
                       + ("｜已過上限，建議升級；唔會阻核心工作" if _u["over"] else ""))
        except Exception:
            pass
        if st.button("儲存公司 Package 設定", key="pkg_save"):
            _new_pkg = {"package": _pkg_choice,
                        "trial_start": _trial_date.isoformat() if _trial_date else "",
                        "configured": True, "addons": _addon_choices}
            _sv_pkg = _drive_worksheet("save_worksheet", "公司Package",
                                       pd.DataFrame(_pkg_rows(_new_pkg)).to_csv(index=False))
            st.session_state["company_package"] = _new_pkg
            _log_action("儲存公司 Package 設定", f"{_pkg_choice} addons={[a for a,v in _addon_choices.items() if v]}")
            if _sv_pkg and _sv_pkg.get("ok"):
                st.success("已儲存到 Drive。未買嘅 add-on 部門，非管理員用戶會睇唔到。")
            else:
                st.warning("已喺今次 session 生效，但未確認存入 Drive，請再試儲存。")
            st.rerun()
        # 人手開通升級申請管理加搬雲端設定匯出/匯入核對
        st.markdown("### ⬆️ 升級申請（人手開通）")
        try:
            _ua_lr = _fn("access_settings", "load_reserved")
            _ua_sr = _fn("access_settings", "save_reserved")
            _ua_ls = _fn("access_settings", "load_settings")
            from upgrade_tools import (RESERVED_KEY as _UA_KEY, issue_invoice as _ua_inv,
                confirm_and_activate as _ua_act, cancel_request as _ua_cancel,
                suggested_amount as _ua_amt, export_settings as _ua_export,
                verify_export as _ua_verify)
            _ua_badge = _fn("package_settings", "badge_html")
            _ua_rows = _fn("package_settings", "to_rows")
            _ua_store = dict(_ua_lr().get(_UA_KEY) or {})
            _ua_reqs = _ua_store.get("requests") or []
            if not _ua_reqs:
                st.caption("未有升級申請。客喺左邊欄「Package 同申請升級」申請，呢度開 invoice、確認收款、開通。")
            for _r in _ua_reqs:
                st.markdown(f"**{_r['id']}** {_r['requester']} 申請升級去 "
                            + _ua_badge({"package": _r["target_package"], "configured": True,
                                         "addons": {a: True for a in _r.get("addons") or []}})
                            + f" 狀態：{_r['status']}", unsafe_allow_html=True)
                if _r["status"] == "待開 invoice":
                    _c1, _c2, _c3 = st.columns(3)
                    _inv_no = _c1.text_input("Invoice 編號", key=f"ua_inv_{_r['id']}")
                    _inv_amt = _c2.number_input("金額 HK$（每月）", 0.0,
                        value=float(_ua_amt(_r["target_package"], _r.get("addons"))),
                        key=f"ua_amt_{_r['id']}")
                    if _c3.button("開 invoice", key=f"ua_issue_{_r['id']}"):
                        _ns, _e = _ua_inv(_ua_store, _r["id"], _inv_no, _inv_amt, _current_email)
                        if _e:
                            st.error(_e)
                        elif _ua_sr(_UA_KEY, _ns):
                            _log_action("升級開 invoice", _r["id"]); st.rerun()
                elif _r["status"] == "待付款":
                    st.caption(f"Invoice {_r['invoice_no']} HK${_r['amount']:,.0f}，等客俾錢。")
                    if st.button("確認收款並開通", key=f"ua_act_{_r['id']}"):
                        _ns, _newpkg, _e = _ua_act(_ua_store, _r["id"], _current_email)
                        if _e:
                            st.error(_e)
                        elif _ua_sr(_UA_KEY, _ns):
                            _drive_worksheet("save_worksheet", "公司Package",
                                pd.DataFrame(_ua_rows(_newpkg)).to_csv(index=False))
                            st.session_state["company_package"] = _newpkg
                            _log_action("確認收款並開通升級", _r["id"])
                            st.success("已開通，功能即刻解鎖，數據原地不動。"); st.rerun()
                if _r["status"] in ("待開 invoice", "待付款"):
                    if st.button("取消申請", key=f"ua_cancel_{_r['id']}"):
                        _ns, _e = _ua_cancel(_ua_store, _r["id"], _current_email)
                        if not _e and _ua_sr(_UA_KEY, _ns):
                            st.rerun()
            st.markdown("#### 搬雲端設定匯出/匯入核對")
            st.caption("搬程式唔搬數據：數據喺公司 Drive。匯出設定加核對數，搬前搬後對數，唔吻合唔好切換。")
            _counts = {"users": len(_ua_ls() or {})}
            try:
                _counts["order_rows"] = int(sum(len(_d) for _d in order_dfs().values()))
            except Exception:
                pass
            import json as _ua_json
            _exp = _ua_export(st.session_state.get("company_package") or {},
                              dict((_lr_labels().get("_org") or {})),
                              {k: {"admin": bool(v.get("admin"))} for k, v in (_ua_ls() or {}).items()},
                              _counts)
            st.download_button("匯出設定核對檔", _ua_json.dumps(_exp, ensure_ascii=False, indent=1),
                               file_name="alldesk-settings-export.json", key="ua_export_btn")
            _up_exp = st.file_uploader("匯入前核對設定檔", type=["json"], key="ua_import_file")
            if _up_exp is not None:
                try:
                    _ok, _msg = _ua_verify(_ua_json.loads(_up_exp.getvalue().decode("utf-8")), _counts)
                    (st.success if _ok else st.error)(_msg)
                except Exception:
                    st.error("檔案讀唔到，唔好匯入。")
        except Exception as _ua_e:
            st.caption(f"升級申請區載入失敗：{_ua_e}")
        st.divider()
        # 每日待處理電郵摘要 (admin 開關/時間/測試/紀錄)
        if _pkg_has("daily_digest"):
            st.markdown("### 📧 每日待處理電郵提醒")
            try:
                _dg_lr2 = _fn("access_settings", "load_reserved")
                _dg_sr2 = _fn("access_settings", "save_reserved")
                from digest_tools import get_config as _dg_cfg2, \
                    send_test_email as _dg_test, RESERVED_KEY as _DG_KEY2
                _dg_r = dict(_dg_lr2().get(_DG_KEY2) or {})
                _dg_c = _dg_cfg2(_dg_r)
                _dg_on = st.checkbox("開啟每日電郵提醒（每人每日最多一封，冇待處理唔寄）",
                                     value=_dg_c["enabled"], key="digest_enabled")
                _dg_cols = st.columns(3)
                _dg_hour = _dg_cols[0].number_input(
                    "寄出時間（香港時間，時）", 0, 23, _dg_c["hour"], key="digest_hour")
                _dg_min = _dg_cols[1].number_input(
                    "分", 0, 59, _dg_c["minute"], key="digest_minute")
                _dg_stagger = _dg_cols[2].number_input(
                    "錯峰窗口（分鐘）", 0, 120,
                    _dg_c.get("stagger_window_minutes", 30), key="digest_stagger",
                    help="每位同事喺寄出時間起計窗口內分散寄出，避免同一時間集中寄送。")
                st.caption(f"寄送安排：由 {_dg_hour:02d}:{_dg_min:02d} 起，"
                           f"{int(_dg_stagger)} 分鐘窗口內逐位分散寄出，"
                           "每人每日最多一封。")
                st.caption("摘要由 AllDesk 按每人權限計，只寄本人、唔 Cc、金額唔入電郵。"
                           "實際寄出要 Apps Script 定時觸發器（Code.gs 更新後喺 Apps Script "
                           "執行一次 setupDigestTrigger）；未部署之前唔會寄，站內提醒照舊。")
                if st.button("儲存電郵提醒設定", key="digest_save"):
                    _dg_r["config"] = {"enabled": bool(_dg_on),
                                       "hour": int(_dg_hour), "minute": int(_dg_min),
                                       "stagger_window_minutes": int(_dg_stagger)}
                    _ok_dg, _err_dg = _dg_sr2(_DG_KEY2, _dg_r)
                    st.success("已儲存。") if _ok_dg else st.error(f"儲存失敗: {_err_dg}")
                if st.button("寄測試電郵俾我自己", key="digest_test"):
                    _ok_t, _err_t = _dg_test(_current_email() or "")
                    st.success("測試電郵已寄，請查收件箱。") if _ok_t else \
                        st.error(f"未寄出: {_err_t}")
                _dg_log = (_dg_r.get("log") or [])[-10:]
                if _dg_log:
                    st.caption("最近寄送紀錄：")
                    for _e in reversed(_dg_log):
                        st.caption(f"・{_e.get('date', '')} {_e.get('email', '')} "
                                   f"{_e.get('status', '')} {_e.get('detail', '')}")
                else:
                    st.caption("未有寄送紀錄（觸發器未部署或者未到寄出時間）。")
            except Exception as _dge:
                st.warning(f"電郵提醒設定未能載入：{_dge}")
        else:
            _pkg_locked("每日電郵摘要", "Growth")
        st.divider()
        # 效能統計 (Eric 每日睇佔用/流量, 判斷開新 app/搬雲端)
        st.markdown("### 📊 效能統計（每日流量同容量佔用）")
        try:
            _pf_lr2 = _fn("access_settings", "load_reserved")
            _pf_sr2 = _fn("access_settings", "save_reserved")
            from perf_tools import (flush_into as _pf_flush2,
                capacity_report as _pf_report, RESERVED_KEY as _PF_KEY2)
            try:
                _pf_cs2 = _fn("aggregate_tools", "agg_cache_stats")
                _pf_cache2 = _pf_cs2()
            except Exception:
                _pf_cache2 = None
            _pf_store = _pf_flush2(dict(_pf_lr2().get(_PF_KEY2) or {}),
                                   cache_stats=_pf_cache2)
            _pf_sr2(_PF_KEY2, _pf_store)
            _pf_mail = None
            try:
                import datetime as _pf_dt
                _dg_log2 = ((_pf_lr2().get("_digest") or {}).get("log") or [])
                _pf_today = _pf_dt.datetime.now(
                    _pf_dt.timezone(_pf_dt.timedelta(hours=8))).date().isoformat()
                _pf_mail = sum(1 for _e in _dg_log2
                               if str(_e.get("date", "")).startswith(_pf_today)
                               and _e.get("status") == "sent")
            except Exception:
                pass
            _r = _pf_report(_pf_store, mail_recipients_today=_pf_mail)
            _labels = {"ai_quota": "AI 每日額度", "sessions": "同時使用",
                       "memory_est": "記憶體（估算）",
                       "query_throughput": "查詢並行（估算下限）",
                       "mail_quota": "寄件配額"}
            _c = st.columns(4)
            _c[0].metric("今日查詢", _r["today"]["queries"],
                         f"尋日 {_r['yesterday']['queries']}")
            _c[1].metric("過去 7 日查詢", _r["week"]["queries"])
            _c[2].metric("今日 AI 呼叫", _r["today"]["ai_calls"],
                         f"失敗 {_r['today']['ai_failures']}")
            _c[3].metric("同時使用峰值（估算）", _r["today"]["sessions_peak"],
                         f"登入 {_r['today']['logins']} 次")
            _c2 = st.columns(4)
            _c2[0].metric("平均查詢時間",
                          f"{_r['today_avg_ms']}ms" if _r["today_avg_ms"] else "未有")
            _c2[1].metric("快取命中率",
                          f"{_r['cache_hit_rate_today']}%" if _r["cache_hit_rate_today"] is not None else "未有")
            _c2[2].metric("今日錯誤", _r["today"]["errors"])
            _c2[3].metric("最緊指標佔用", f"{_r['worst_pct']}%",
                          _labels.get(_r["worst_key"], _r["worst_key"]))
            for _k, _v in sorted(_r["pct"].items(), key=lambda x: -x[1]):
                st.progress(min(_v, 100) / 100,
                            text=f"{_labels.get(_k, _k)}：{_v}%")
            (st.success if _r["level"] == "夠用" else
             st.warning if _r["level"] == "留意" else st.error)(
                f"{_r['level']} — {_r['advice']}")
            st.caption("100% 定義：AI 免費每日 50 次、同時使用 50 人、記憶體保守 "
                       "690MB（每 session 估 8MB）、查詢並行約 8/秒、寄件每日 100 人。"
                       "Streamlit 本身冇俾流量/CPU/記憶體數字，以上係 app 自己量度"
                       "（查詢/AI 次數同時間）加估算（記憶體/並行），唔係精確值。"
                       "只記彙總數字，唔記問題內容同個人資料，保留 30 日。"
                       "新客一律開新 app，唔塞入現有 app。")
        except Exception as _pfe:
            st.caption(f"效能統計未能載入：{_pfe}")
        st.divider()
        load_settings = _fn("access_settings", "load_settings")
        save_settings = _fn("access_settings", "save_settings")
        settings = load_settings()  # 唔好每下 rerun force 去 Drive 拎 (成頁灰); 60秒快取, 自己儲存即更新
        st.caption("只有機密資料夾須逐一授權；其他資料夾（Shared、2ndBrain_Attachments_ToProcess、2nd_Brain_Master）不設限制。獲授權用戶驗證後可搜尋該機密資料夾，未獲授權者不會看到相關內容。修改後請按「儲存」。")
        FOLDER_LABELS = [
            ("confidential/orders", "Confidential / orders"),
            ("confidential/contracts", "Confidential / contracts"),
            ("confidential/whatsapp", "Confidential / whatsapp"),
        ]
        # 由現有設定出發, 逐 folder 收集剔選
        granted = {em: set(rights.get("folders", [])) for em, rights in settings.items()}
        admin_flags = {em: bool(rights.get("admin")) for em, rights in settings.items()}
        for folder_key, folder_label in FOLDER_LABELS:
            st.markdown(f"### 📁 {folder_label}")
            for em in sorted(settings):
                checked = st.checkbox(em, value=(folder_key in granted[em]),
                                      key=f"acc_{folder_key}_{em}")
                if checked:
                    granted[em].add(folder_key)
                else:
                    granted[em].discard(folder_key)
        st.divider()
        st.markdown("### 🔐 頁面權限（每個 email 逐頁設定）")
        st.caption("每頁可揀：無（睇唔到）／只讀（睇到唔改得）／可編輯。"
                   "部門工作台逐個部門分開設定，員工可以同時有兩個或以上部門，"
                   "每個部門權限可以唔同，唔使全部部門。")
        PAGES = _fn("access_settings", "PAGES")
        WORKBENCH_DEPTS = _fn("access_settings", "WORKBENCH_DEPTS")
        _migrate = _fn("access_settings", "_migrate")
        page_choices, dept_page_choices = {}, {}
        for em in sorted(settings):
            _r = _migrate(settings[em])
            with st.expander(f"👤 {em}", expanded=False):
                st.markdown("**一般頁面**")
                _pc = st.columns(4)
                page_choices[em] = {}
                for _i, _pg in enumerate(PAGES):
                    _cur = _r.get("pages", {}).get(_pg, "無")
                    page_choices[em][_pg] = _pc[_i % 4].selectbox(
                        T("dashboard") if _pg == "Dashboard" else _pg, ["無", "只讀", "可編輯"],
                        index=["無", "只讀", "可編輯"].index(_cur) if _cur in ["無","只讀","可編輯"] else 0,
                        key=f"acc_page_{em}_{_pg}")
                st.markdown("**部門工作台（逐部門）**")
                _dc = st.columns(3)
                dept_page_choices[em] = {}
                for _i, _dp in enumerate(WORKBENCH_DEPTS):
                    _cur = _r.get("dept_pages", {}).get(_dp, "無")
                    _dp_label = {"Sales": T("dept_sales"), "Marketing": T("dept_marketing"), "Finance": T("dept_finance"), "Procurement": T("dept_procurement"), "HR": T("dept_hr"), "Admin": T("dept_admin")}.get(_dp, _dp)
                    dept_page_choices[em][_dp] = _dc[_i % 3].selectbox(
                        f"{_dp_label} 工作台", ["無", "只讀", "可編輯"],
                        index=["無", "只讀", "可編輯"].index(_cur) if _cur in ["無","只讀","可編輯"] else 0,
                        key=f"acc_deptpage_{em}_{_dp}")
                _adm = st.selectbox(
                    "管理員（Admin 設定頁；揀可編輯即全部頁面同部門都開晒，唔使再逐頁 set）",
                    ["無", "可編輯"],
                    index=1 if settings[em].get("admin") else 0,
                    key=f"acc_admin_{em}")
                admin_flags[em] = (_adm == "可編輯")
        st.divider()
        # ---- 30 人公司組織架構: 角色模板/批量入職/離職交接/權限矩陣 ----
        st.markdown("### 🏢 組織架構（30 人基準）")
        if _pkg_has("org_chart"):
            try:
                from org_tools import (ROLE_TEMPLATES as _ORG_TPL,
                                       apply_template as _org_apply,
                                       bulk_add as _org_bulk,
                                       offboard as _org_off,
                                       permission_matrix as _org_matrix,
                                       review_due as _org_review_due)
                _org_lr = _fn("access_settings", "load_reserved")
                _org_sr = _fn("access_settings", "save_reserved")
                _org_res = dict(_org_lr().get("_org") or {})
                _matrix = _org_matrix(settings)
                st.caption(f"權限矩陣：共 {len(_matrix)} 人。"
                           "「⚠已微調」= 套咗模板之後逐人改過，套新模板唔會自動覆蓋。")
                if _matrix:
                    _mdf = pd.DataFrame(_matrix).rename(
                        columns={d: _dl(d) for d in
                                 ("Sales","Marketing","Finance","Procurement",
                                  "HR","Admin")})
                    _mdf["模板"] = _mdf["模板"].map(lambda x: _labels_text(x))
                    st.dataframe(_mdf, hide_index=True, use_container_width=True)
                if _org_review_due(_org_res.get("last_review")):
                    st.warning("季度權限覆核到期：請檢查上面矩陣，確認每人權限仍然啱。")
                if st.button("標記今季已覆核權限", key="org_review_done"):
                    import datetime as _dt_org
                    _org_res["last_review"] = _dt_org.date.today().isoformat()
                    _ok_r, _err_r = _org_sr("_org", _org_res)
                    st.success("已記錄覆核日期。") if _ok_r else \
                        st.error(f"儲存失敗: {_err_r}")
                st.markdown("**批量入職**（每行：email,姓名,部門,職位；部門/職位可留空）")
                _bulk_text = st.text_area(
                    "員工清單", key="org_bulk_text", height=120,
                    placeholder="may@company.com,May Chan,Sales,Sales Executive")
                _bulk_tpl = st.selectbox("套用角色模板", list(_ORG_TPL),
                                         key="org_bulk_tpl",
                                         format_func=lambda t: _labels_text(t))
                if st.button("批量加入並建立入職清單", key="org_bulk_go"):
                    _ns, _added, _skip, _inv, _rows = _org_bulk(
                        settings, _bulk_text, _bulk_tpl)
                    if _added:
                        _ok_b, _err_b = save_settings(_ns)
                        if _ok_b and _rows:
                            # 入職清單入 HR入職表, 接現有 Head/HR/Admin alert
                            import io as _io_org
                            from workflow_tools import ONBOARD_COLS as _OC
                            _cur = _drive_worksheet("get_worksheet", "HR入職")
                            _df = (pd.read_csv(_io_org.StringIO(_cur["csv"]),
                                               dtype=str).fillna("")
                                   if _cur and _cur.get("csv")
                                   else pd.DataFrame(columns=_OC))
                            for _c in _OC:
                                if _c not in _df.columns:
                                    _df[_c] = ""
                            _df = pd.concat([_df, pd.DataFrame(_rows)],
                                            ignore_index=True)
                            _drive_worksheet("save_worksheet", "HR入職",
                                             _df.to_csv(index=False))
                        _log_action("批量入職", f"模板 {_bulk_tpl} 新增 {len(_added)} 人")
                        if _ok_b:
                            st.success(f"已加入 {len(_added)} 人（模板：{_bulk_tpl}），"
                                       "入職清單已建立，HR/Admin 會收到提醒。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err_b}")
                    if _skip:
                        st.warning(f"已存在唔覆蓋：{', '.join(_skip)}")
                    if _inv:
                        st.warning(f"格式唔啱跳過：{'; '.join(_inv)}")
                    if not _added and not _skip and not _inv:
                        st.info("未輸入員工清單。")
                st.markdown("**套用角色模板到現有員工**")
                _tpl_user = st.selectbox("員工", sorted(settings),
                                         key="org_tpl_user")
                _tpl_name = st.selectbox("角色模板", list(_ORG_TPL),
                                         key="org_tpl_name",
                                         format_func=lambda t: _labels_text(t))
                _tpl_force = st.checkbox(
                    "強制覆蓋（呢位員工已微調過權限先需要剔）", key="org_tpl_force")
                if st.button("套用模板", key="org_tpl_go"):
                    _ns2, _status = _org_apply(settings, _tpl_user, _tpl_name,
                                               force=_tpl_force)
                    if _status == "applied":
                        _ok_a, _err_a = save_settings(_ns2)
                        _log_action("套用角色模板", f"{_tpl_user} -> {_tpl_name}")
                        if _ok_a:
                            st.success(f"已套用「{_tpl_name}」俾 {_tpl_user}。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err_a}")
                    elif _status == "skipped_customised":
                        st.warning("呢位員工權限已微調過，唔自動覆蓋。"
                                   "確認要覆蓋請剔「強制覆蓋」再㩒。")
                    elif _status == "protected_admin":
                        st.warning("強制管理員帳戶唔可以套非管理員模板降級。")
                    else:
                        st.error("模板唔存在。")
                st.markdown("**離職交接**（即撤銷權限，唔刪任何數據）")
                _off_user = st.selectbox(
                    "離職員工",
                    [e for e in sorted(settings)
                     if settings[e].get("status") != "已離職"],
                    key="org_off_user")
                _off_succ = st.selectbox(
                    "接手人", ["（未指定）"] + sorted(settings),
                    key="org_off_succ")
                if st.button("標記離職並撤銷權限", key="org_off_go"):
                    import io as _io_off
                    _sheets = {}
                    for _sn in ("Procurement入貨", "HR入職", "Admin合約"):
                        _w = _drive_worksheet("get_worksheet", _sn)
                        _sheets[_sn] = (
                            pd.read_csv(_io_off.StringIO(_w["csv"]),
                                        dtype=str).fillna("").to_dict("records")
                            if _w and _w.get("csv") else [])
                    _ns3, _check = _org_off(
                        settings, _off_user,
                        successor="" if _off_succ == "（未指定）" else _off_succ,
                        sheets=_sheets)
                    if _check.get("error"):
                        st.error(_check["error"])
                    else:
                        _ok_o, _err_o = save_settings(_ns3)
                        if _ok_o:
                            _org_res.setdefault("offboards", []).append(_check)
                            _org_sr("_org", _org_res)
                            _log_action("離職撤權",
                                        f"{_off_user} 接手 {_check['successor'] or '未指定'}"
                                        f" 未完成 {len(_check['pending'])} 項")
                            st.success("權限已撤銷。交接清單：")
                            for _it in _check["items"]:
                                st.caption(f"・{_it}")
                            for _p in _check["pending"]:
                                st.caption(f"・待交接 {_p['表']} {_p['編號/名稱']}"
                                           f"（{_p['狀態']}）")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err_o}")
                for _i, _ob in enumerate(_org_res.get("offboards") or []):
                    if not _ob.get("confirmed"):
                        st.caption(f"待確認交接：{_ob.get('email')} → "
                                   f"{_ob.get('successor') or '未指定'}"
                                   f"（{_ob.get('date')}，未完成 "
                                   f"{len(_ob.get('pending') or [])} 項）")
                        if st.button(f"確認 {_ob.get('email')} 交接完成",
                                     key=f"org_off_confirm_{_i}"):
                            _ob["confirmed"] = True
                            _org_sr("_org", _org_res)
                            _log_action("離職交接確認", str(_ob.get("email")))
                            st.rerun()
                # ---- Org Chart 編輯器 + 部門改名 ----
                from org_tools import (default_org as _org_default,
                                       add_department as _org_add_dept,
                                       add_position as _org_add_pos,
                                       set_reports_to as _org_set_rep,
                                       assign_employee as _org_assign,
                                       add_employee as _org_add_emp,
                                       org_tree_text as _org_tree,
                                       draft_from_pdf_bytes as _org_pdf,
                                       confirm_draft as _org_confirm,
                                       validate_dept_labels as _org_val_labels,
                                       apply_labels_text as _org_labels_text,
                                       DEPTS as _ORG_DEPTS, LEVELS as _ORG_LEVELS)
                _chart = _org_res.get("chart") or _org_default()
                st.markdown("**部門顯示名稱**（改名適應公司語言，內部 ID 同權限唔變）")
                _label_inputs = {}
                _lc = st.columns(3)
                for _i, _d in enumerate(_ORG_DEPTS):
                    _label_inputs[_d] = _lc[_i % 3].text_input(
                        f"{_d} 顯示名稱", value=_DEPT_LABELS.get(_d, _d),
                        key=f"org_label_{_d}")
                if st.button("儲存部門名稱", key="org_labels_save"):
                    _new_labels = {d: v.strip() for d, v in _label_inputs.items()
                                   if v.strip() and v.strip() != d}
                    _err_l = _org_val_labels(_new_labels)
                    if _err_l:
                        st.error(_err_l)
                    else:
                        _org_res["dept_labels"] = _new_labels
                        _ok_l, _err_l2 = _org_sr("_org", _org_res)
                        _log_action("部門改名", str(_new_labels))
                        if _ok_l:
                            st.success("部門名稱已儲存，全系統跟住變。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err_l2}")
                st.markdown("**Org Chart**（權限跟部門加層級，轉部門/升職改呢度即更新）")
                st.code(_org_labels_text(_chart and _org_tree(_chart, settings),
                                         _DEPT_LABELS))
                _oc1, _oc2 = st.columns(2)
                _new_dept = _oc1.text_input("新增部門名稱", key="org_new_dept",
                                            placeholder="例如 營運部")
                _new_dept_sys = _oc2.selectbox("映射系統部門", _ORG_DEPTS,
                                               key="org_new_dept_sys",
                                               format_func=lambda d: _dl(d))
                if st.button("新增部門", key="org_add_dept_go"):
                    _chart, _err_d = _org_add_dept(_chart, _new_dept,
                                                   _new_dept_sys)
                    if _err_d:
                        st.error(_err_d)
                    else:
                        _org_res["chart"] = _chart
                        _org_sr("_org", _org_res)
                        st.success(f"部門「{_new_dept}」已加入。")
                        st.rerun()
                _pos_titles = {p["id"]: f"{p['title']}（{_dl(p['dept'])}・{p['level']}）"
                               for p in _chart["positions"]}
                _pc1, _pc2, _pc3 = st.columns(3)
                _np_title = _pc1.text_input("新增職位", key="org_np_title",
                                            placeholder="例如 高級營業主任")
                _np_dept = _pc2.selectbox(
                    "職位部門", [d["name"] for d in _chart["departments"]],
                    key="org_np_dept", format_func=lambda d: _dl(d))
                _np_level = _pc3.selectbox("層級", _ORG_LEVELS, key="org_np_level")
                _np_rep = st.selectbox("匯報俾", list(_pos_titles),
                                       key="org_np_rep",
                                       format_func=lambda pid: _pos_titles[pid])
                if st.button("新增職位", key="org_add_pos_go"):
                    _chart, _pos, _err_p = _org_add_pos(
                        _chart, _np_title, _np_dept, _np_level, _np_rep)
                    if _err_p:
                        st.error(_err_p)
                    else:
                        _org_res["chart"] = _chart
                        _org_sr("_org", _org_res)
                        st.success(f"職位「{_np_title}」已加入。")
                        st.rerun()
                st.markdown("**員工放落職位 / 轉部門 / 升職**")
                _as_user = st.selectbox("員工", sorted(settings), key="org_as_user")
                _as_pos = st.selectbox("職位", list(_pos_titles), key="org_as_pos",
                                       format_func=lambda pid: _pos_titles[pid])
                _as_force = st.checkbox("強制覆蓋已微調權限", key="org_as_force")
                if st.button("指派職位並更新權限", key="org_assign_go"):
                    _ns4, _st4 = _org_assign(settings, _chart, _as_user, _as_pos,
                                             force=_as_force)
                    if _st4 == "applied":
                        _ok4, _err4 = save_settings(_ns4)
                        _log_action("Org Chart 指派", f"{_as_user} -> {_as_pos}")
                        if _ok4:
                            st.success("權限已跟 Org Chart 更新，舊部門權限已收回。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err4}")
                    elif _st4 == "skipped_customised":
                        st.warning("呢位員工權限已微調過，剔強制覆蓋先更新。")
                    else:
                        st.error(f"指派失敗: {_st4}")
                st.markdown("**新增員工**（揀部門、職位、層級，自動開權限）")
                _ae1, _ae2 = st.columns(2)
                _ae_email = _ae1.text_input("員工電郵", key="org_ae_email")
                _ae_name = _ae2.text_input("姓名", key="org_ae_name")
                _ae3, _ae4, _ae5 = st.columns(3)
                _ae_dept = _ae3.selectbox(
                    "部門", [d["name"] for d in _chart["departments"]],
                    key="org_ae_dept", format_func=lambda d: _dl(d))
                _ae_title = _ae4.text_input("職位", key="org_ae_title")
                _ae_level = _ae5.selectbox("層級", _ORG_LEVELS, key="org_ae_level")
                if st.button("新增員工並開權限", key="org_add_emp_go"):
                    _ns5, _chart, _row5, _err5 = _org_add_emp(
                        settings, _chart, _ae_email, _ae_name, _ae_dept,
                        _ae_title, _ae_level)
                    if _err5:
                        st.error(_err5)
                    else:
                        _ok5, _err5b = save_settings(_ns5)
                        if _ok5:
                            _org_res["chart"] = _chart
                            _org_sr("_org", _org_res)
                            import io as _io_ae
                            from workflow_tools import ONBOARD_COLS as _OC2
                            _cur2 = _drive_worksheet("get_worksheet", "HR入職")
                            _df2 = (pd.read_csv(_io_ae.StringIO(_cur2["csv"]),
                                                dtype=str).fillna("")
                                    if _cur2 and _cur2.get("csv")
                                    else pd.DataFrame(columns=_OC2))
                            for _c2 in _OC2:
                                if _c2 not in _df2.columns:
                                    _df2[_c2] = ""
                            _df2 = pd.concat([_df2, pd.DataFrame([_row5])],
                                             ignore_index=True)
                            _drive_worksheet("save_worksheet", "HR入職",
                                             _df2.to_csv(index=False))
                            _log_action("新增員工", f"{_ae_email} {_ae_dept} {_ae_level}")
                            st.success("員工已新增，權限已開，入職清單已建立。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err5b}")
                st.markdown("**PDF Org Chart 匯入**（草稿，確認先生效，唔自動開權限）")
                _pdf_up = st.file_uploader("上載 Org Chart PDF", type=["pdf"],
                                           key="org_pdf_up")
                if _pdf_up is not None and st.button("抽取草稿", key="org_pdf_go"):
                    _res_pdf = _org_pdf(_pdf_up.getvalue())
                    if _res_pdf["status"] != "draft":
                        st.warning(_res_pdf.get("error", "抽取失敗"))
                    else:
                        _org_res["draft"] = _res_pdf["draft"]
                        _org_sr("_org", _org_res)
                        st.success("草稿已生成，未生效。請檢查下面內容再確認。")
                        st.rerun()
                _draft = _org_res.get("draft")
                if _draft:
                    st.caption(f"草稿：部門 {len(_draft.get('departments') or [])}、"
                               f"職位 {len(_draft.get('positions') or [])}、"
                               f"指派 {len(_draft.get('assignments') or [])}；"
                               "未確認之前唔會開任何權限。")
                    for _dp in _draft.get("positions") or []:
                        st.caption(f"・職位 {_dp.get('title')}（{_dp.get('dept')}・"
                                   f"{_dp.get('level')}）")
                    for _da in _draft.get("assignments") or []:
                        st.caption(f"・指派 {_da.get('email')} → "
                                   f"{_da.get('position_title')}")
                    for _du in _draft.get("uncertain") or []:
                        st.warning(f"抽唔準要人改：{_du}")
                    if st.button("確認草稿並生效", key="org_draft_confirm"):
                        _ns6, _chart, _applied, _skipped6 = _org_confirm(
                            settings, _chart, _draft)
                        _ok6, _err6 = save_settings(_ns6)
                        if _ok6:
                            _org_res["chart"] = _chart
                            _org_res.pop("draft", None)
                            _org_sr("_org", _org_res)
                            _log_action("PDF Org Chart 確認",
                                        f"指派 {len(_applied)} 跳過 {len(_skipped6)}")
                            st.success(f"草稿已生效：{len(_applied)} 人已指派職位開權限。")
                            st.rerun()
                        else:
                            st.error(f"儲存失敗: {_err6}")
                    if st.button("棄置草稿", key="org_draft_drop"):
                        _org_res.pop("draft", None)
                        _org_sr("_org", _org_res)
                        st.rerun()
            except Exception as _org_e:
                st.warning(f"組織架構功能未能載入：{_org_e}")
        elif _pkg_has("role_templates"):
            st.caption("Standard 版：角色模板可用。Org Chart、批量入職、離職清單、部門改名、權限矩陣係 Growth 或以上。")
            try:
                from org_tools import ROLE_TEMPLATES as _RT, apply_template as _rt_apply
                _rt_user = st.selectbox("員工", sorted(settings), key="std_tpl_user")
                _rt_name = st.selectbox("角色模板", list(_RT), key="std_tpl_name")
                _rt_force = st.checkbox("強制覆蓋已微調權限", key="std_tpl_force")
                if st.button("套用模板", key="std_tpl_go"):
                    _ns3, _st3 = _rt_apply(settings, _rt_user, _rt_name, force=_rt_force)
                    if _st3 == "applied":
                        _ok3, _e3 = save_settings(_ns3)
                        st.success("已套用模板。") if _ok3 else st.error(f"儲存失敗: {_e3}")
                    elif _st3 == "skipped_customised":
                        st.warning("已微調過，唔自動覆蓋；剔強制覆蓋先套用。")
                    else:
                        st.warning(_st3)
            except Exception as _rt_e:
                st.warning(f"角色模板未能載入：{_rt_e}")
        else:
            _pkg_locked("組織架構（角色模板/Org Chart/批量入職/離職清單）", "Standard")

        st.divider()
        st.markdown("### ✅ 批核流程圖")
        if _pkg_has("approval_flow"):
            try:
                _APR_TYPES = _fn("approval_tools", "REQUEST_TYPES")
                _apr_html = _fn("approval_tools", "flow_html")
                _apr_text = _fn("approval_tools", "flow_text")
                _apr_rules = _fn("approval_tools", "rules_for")
                _apr_set = _fn("approval_tools", "set_rule")
                _apr_elig = _fn("approval_tools", "eligible_approvers")
                _apr_suggest = _fn("approval_tools", "suggest_approver")
                _apr_vac = _fn("approval_tools", "vacation_map")
                from org_tools import default_org as _apr_default_org
                _apr_lr = _fn("access_settings", "load_reserved")
                _apr_org = dict(_apr_lr().get("_org") or {}).get("chart") or _apr_default_org()
                _apr_c1, _apr_c2, _apr_c3 = st.columns(3)
                _apr_default_fn = _fn("approval_tools",
                                      "default_simulation_applicant")
                _apr_notice_fn = _fn("approval_tools", "simulation_notice")
                if not st.session_state.get("_apr_seeded"):
                    st.session_state["_apr_seeded"] = True
                    _def_apr = _apr_default_fn(settings)
                    if _def_apr in settings:
                        st.session_state["apr_applicant"] = _def_apr
                if st.session_state.get("apr_applicant") not in settings:
                    st.session_state["apr_applicant"] = \
                        _apr_default_fn(settings)
                _apr_applicant = _apr_c1.selectbox("模擬申請人", sorted(settings), key="apr_applicant")
                _apr_notice = _apr_notice_fn(settings, _apr_applicant)
                if _apr_notice:
                    st.warning(_apr_notice)
                _apr_type = _apr_c2.selectbox("申請類型", _APR_TYPES, key="apr_type")
                _apr_amt = _apr_c3.number_input("金額 HK$", 0.0, value=20000.0, key="apr_amt")
                _apr_leave = sorted(_apr_vac(settings))
                if _apr_leave:
                    st.caption("放假中：" + ", ".join(_apr_leave) + "（default approver 會自動轉委派/上一層）")
                _apr_def, _apr_note, _ = _apr_suggest(settings, _apr_org, _apr_applicant, _apr_type, _apr_amt)
                st.markdown(_apr_html(settings, _apr_org, _apr_applicant, _apr_type, _apr_amt),
                            unsafe_allow_html=True)
                st.caption(_apr_text(settings, _apr_org, _apr_applicant, _apr_type, _apr_amt))
                if _apr_def:
                    st.caption(f"Default approver：{_apr_def}"
                               + (f"（{_apr_note}）" if _apr_note else "")
                               + "。提交前後（未批之前）可改 approver，要填原因，通知新舊 approver，催辦由更改日起重新計；已批核要撤回重交。")
                else:
                    st.warning("暫時未有 Default approver"
                               + (f"：{_apr_note}" if _apr_note else "")
                               + "。管理員唔可以批自己嘅申請（自批政策不變）；"
                                 "新增員工或多一位管理員之後，員工申請會自動"
                                 "去管理員／上一層批核。想睇員工流程，揀一位"
                                 "非管理員員工做模擬申請人。")
                _apr_elig_list = _apr_elig(settings, _apr_org, _apr_applicant)
                st.caption("合資格 approver："
                           + (", ".join(_apr_elig_list)
                              or "暫時未有（申請人係唯一管理員或未有上一層；"
                                 "新增員工／多一位管理員後會自動出現）"))
                _apr_r = _apr_rules(_apr_org, _apr_type)
                st.caption(f"門檻：經理批到 HK${_apr_r['manager_up_to']:,.0f}，"
                           f"Head 批到 HK${_apr_r['head_up_to']:,.0f}，之上老闆；催辦 {_apr_r['chase_days']} 日。")
                if _pkg_has("approval_thresholds"):
                    st.markdown("**自訂門檻（Pro）**")
                    _apr_nc1, _apr_nc2, _apr_nc3 = st.columns(3)
                    _apr_nm = _apr_nc1.number_input("經理門檻", 0.0, value=float(_apr_r["manager_up_to"]), key="apr_nm")
                    _apr_nh = _apr_nc2.number_input("Head 門檻", 0.0, value=float(_apr_r["head_up_to"]), key="apr_nh")
                    _apr_nch = _apr_nc3.number_input("催辦日數", 1, 30, int(_apr_r["chase_days"]), key="apr_nch")
                    if st.button("儲存批核門檻", key="apr_save_rule"):
                        _apr_sr = _fn("access_settings", "save_reserved")
                        _apr_res = dict(_apr_lr().get("_org") or {})
                        _new_chart, _apr_err = _apr_set(_apr_org, _apr_type, _apr_nm, _apr_nh, _apr_nch)
                        if _apr_err:
                            st.error(_apr_err)
                        else:
                            _apr_res["chart"] = _new_chart
                            _ok_apr, _e_apr = _apr_sr("_org", _apr_res)
                            st.success("已儲存，流程圖即刻跟新門檻。") if _ok_apr else st.error(f"儲存失敗: {_e_apr}")
                            st.rerun()
                else:
                    st.caption("自訂逐類門檻/委派係 Pro 功能；Growth 用預設門檻。")
            except Exception as _apr_e:
                st.warning(f"批核流程圖未能載入：{_apr_e}")
        else:
            _pkg_locked("批核流程圖+模擬申請", "Growth")
            st.caption("基本批核（申請→經理→老闆、default approver、未批可改人要填原因）各版本都有。")
        st.divider()
        st.markdown("### ➕ 新增 / 刪除 email")
        new_email = st.text_input("新增電郵地址（預設授權 orders 及 contracts，whatsapp 須另行勾選）",
                                  key="acc_new_email",
                                  placeholder="例如 kamping.see@gmail.com")
        remove_emails = []
        for em in sorted(settings):
            if st.checkbox(f"刪除 {em}", value=False, key=f"acc_remove_{em}"):
                remove_emails.append(em)
        if st.button("儲存 access right 設定"):
            new_settings = {}
            for em in settings:
                if em in remove_emails:
                    continue
                new_settings[em] = {"folders": sorted(granted[em]),
                                    "admin": admin_flags[em],
                                    "pages": page_choices[em],
                                    "dept_pages": dept_page_choices[em],
                                    "digest_opt_out": bool(
                                        settings[em].get("digest_opt_out"))}
                # 保留組織欄位, 儲存權限唔好抹走模板/離職狀態
                for _k in ("role_template", "status", "main_dept",
                           "offboard_date", "successor", "handover_confirmed",
                           "org_position", "org_dept", "org_level"):
                    if _k in settings[em]:
                        new_settings[em][_k] = settings[em][_k]
            if new_email.strip():
                new_settings[new_email.strip().lower()] = {
                    "folders": ["confidential/orders", "confidential/contracts"],
                    "admin": False,
                    "pages": {"查詢": "只讀", "增加知識": "只讀", "查詢訂單": "無", "Dashboard": "無", "做賬": "無"},
                    "dept_pages": {}}
            ok, err = save_settings(new_settings)
            _log_action("儲存 access right 設定" if ok else "儲存 access right 失敗",
                        f"共 {len(new_settings)} 個 email"
                        + (f" | 新增 {new_email.strip().lower()}" if new_email.strip() else "")
                        + (f" | 刪除 {', '.join(remove_emails)}" if remove_emails else "")
                        + ("" if ok else f" | {err}"))
            if ok:
                st.success("已儲存。新電郵地址現可於「登入」頁索取驗證碼，驗證後即可搜尋獲授權的資料夾。")
                st.rerun()
            else:
                st.error(f"儲存失敗: {err}")

# 切頁保留 widget 值: 只存簡單型別 (文字/數字/日期/選擇), 唔存 DataFrame/檔案。
try:
    import datetime as _dt_snap
    _snap = {}
    for _k, _v in list(st.session_state.items()):
        if not isinstance(_k, str) or _k in ("active_page", "_widget_snapshot",
                "session_token", "email", "otp_pending", "pending_email",
                "pending_folder", "qa_pending", "qa_resolved",
                "_last_logged_query", "_log_cache", "_log_cache_sig",
                "ai_answer_cache", "orders_df", "company_package",
                "query_submitted_state", "_desired_page", "_desired_dept",
                "_desired_fin", "_restored_page_msg",
                "_conf_indexed", "seeded_knowledge", "demo_store"):
            continue
        if _k.startswith(("dept_", "att_cache_", "attachments_", "drive_loaded_",
                          "vmode_", "editrow_")):
            continue
        if _k in ("dept_view", "fin_page", "sales_kind", "proc_page",
                  "hr_page", "admin_page", "query_scope"):
            continue  # 導航/子頁/模式由 widget 本身保存, snapshot 唔覆寫
        # file_uploader 值唔俾 assign 還原（空值 None/[] 都爆
        # StreamlitValueAssignmentNotAllowedError），唔好 snapshot。
        if _is_file_uploader_key(_k):
            continue
        # bool 多數係按鈕值, assign 返入 session_state 會爆
        # StreamlitValueAssignmentNotAllowedError, 唔好 snapshot。
        if isinstance(_v, bool) or _k.endswith("__clear"):
            continue
        if isinstance(_v, (str, int, float, _dt_snap.date)) or _v is None:
            _snap[_k] = _v
        elif isinstance(_v, (list, tuple)) and all(
                isinstance(x, (str, int, float, _dt_snap.date))
                and not isinstance(x, bool) for x in _v):
            _snap[_k] = _v
    st.session_state["_widget_snapshot"] = _snap
except Exception:
    pass

# redeploy
