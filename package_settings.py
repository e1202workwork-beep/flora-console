"""公司 Package 設定: 核心 Sales/Finance/lookup, add-on 部門另購。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
from datetime import date, timedelta

PACKAGES = ["Free", "Standard", "Growth", "Pro"]
CAPS = {"Free": 50000, "Standard": 500000, "Growth": 2000000, "Pro": 5000000}
ADDONS = ["Procurement", "HR", "Admin", "Plus"]
ADDON_DEPTS = ["Procurement", "HR", "Admin"]

# 未設定過: 全部開, 唔影響現有用戶; Admin 儲存後先按購買執行
DEFAULT_PACKAGE = {"package": "Free", "trial_start": "", "configured": False,
                   "addons": {a: True for a in ADDONS}}


def normalize(raw):
    out = {"package": "Free", "trial_start": "", "configured": False,
           "addons": {a: True for a in ADDONS}}
    if isinstance(raw, dict):
        if raw.get("package") in PACKAGES:
            out["package"] = raw["package"]
        out["trial_start"] = str(raw.get("trial_start") or "")[:10]
        out["configured"] = bool(raw.get("configured"))
        addons = raw.get("addons") or {}
        for a in ADDONS:
            if a in addons:
                out["addons"][a] = bool(addons[a])
            elif out["configured"]:
                out["addons"][a] = False
    return out


def dept_allowed(pkg, dept, is_admin):
    """未買 add-on 部門: 非 admin 隱藏; admin 全見; 核心部門不受影響。"""
    if is_admin or dept not in ADDON_DEPTS:
        return True
    pkg = normalize(pkg)
    if not pkg["configured"]:
        return True
    return bool(pkg["addons"].get(dept))


def trial_status(pkg, today=None):
    pkg = normalize(pkg)
    if not pkg["trial_start"]:
        return "未設定試用開始日期"
    try:
        start = date.fromisoformat(pkg["trial_start"])
    except ValueError:
        return "試用開始日期格式錯誤"
    end = start + timedelta(days=90)
    today = today or date.today()
    if today < start:
        return f"試用未開始（{start} 至 {end}）"
    if today <= end:
        return f"試用中，至 {end}（剩 {(end - today).days} 日）"
    return f"試用已完結（{end}）"


def to_rows(pkg):
    pkg = normalize(pkg)
    rows = [{"項目": "package", "值": pkg["package"]},
            {"項目": "trial_start", "值": pkg["trial_start"]},
            {"項目": "configured", "值": "1" if pkg["configured"] else "0"}]
    rows += [{"項目": f"addon_{a}", "值": "1" if pkg["addons"][a] else "0"}
             for a in ADDONS]
    return rows


def from_rows(rows):
    raw = {"addons": {}}
    for r in rows or []:
        k, v = str(r.get("項目", "")), str(r.get("值", ""))
        if k == "package":
            raw["package"] = v
        elif k == "trial_start":
            raw["trial_start"] = v
        elif k == "configured":
            raw["configured"] = v == "1"
        elif k.startswith("addon_"):
            raw["addons"][k[6:]] = v == "1"
    return normalize(raw)


def usage(pkg, invoiced_total):
    pkg = normalize(pkg)
    cap = CAPS[pkg["package"]]
    used = max(float(invoiced_total or 0), 0)
    return {"package": pkg["package"], "cap": cap, "used": used,
            "remaining": max(cap - used, 0),
            "pct": min(used / cap * 100, 100) if cap else 0,
            "over": used > cap,
            "addons": [a for a in ADDONS if pkg["addons"].get(a)],
            "trial": trial_status(pkg)}

# 功能開關層: 30 人完整版拆開, tier 係開關組合; 降級關功能唔刪數據
PRICES = {"Free": 0, "Standard": 299, "Growth": 599, "Pro": 999}
LIMITS = {"Free": {"users": 5, "depts": 2, "cap": 50000},
          "Standard": {"users": 15, "depts": 4, "cap": 500000},
          "Growth": {"users": 30, "depts": 6, "cap": 2000000},
          "Pro": {"users": 50, "depts": 6, "cap": 5000000}}
FEATURES = {
    "lookup": "查詢（全部範圍一齊查）", "sales_finance": "Sales 訂單/invoice + Finance 對數（唔包做賬）",
    "basic_permissions": "基本權限（無/只讀/可編輯）",
    "bookkeeping": "做賬", "role_templates": "角色模板",
    "station_alerts": "站內 alert", "scope_selector": "查詢範圍選擇",
    "org_chart": "Org Chart", "dept_rename": "部門改名",
    "bulk_onboard": "批量入職", "offboard": "離職清單",
    "daily_digest": "每日電郵摘要", "quality_check": "文件質量檢查",
    "basic_approval": "基本批核（申請→經理→老闆）",
    "approval_flow": "批核流程圖+模擬申請",
    "approval_thresholds": "自訂批核門檻/委派（逐類申請）", "permission_matrix": "權限矩陣（一頁睇晒）",
    "permission_review": "權限覆核報告（季度覆核紀錄）",
}
TIER_FEATURES = {
    "Free": ["lookup", "sales_finance", "basic_permissions", "basic_approval"],
    "Standard": ["lookup", "sales_finance", "basic_permissions", "basic_approval", "bookkeeping",
                 "role_templates", "station_alerts", "scope_selector"],
    "Growth": ["lookup", "sales_finance", "basic_permissions", "basic_approval", "bookkeeping",
               "role_templates", "station_alerts", "scope_selector",
               "org_chart", "dept_rename", "bulk_onboard", "offboard",
               "daily_digest", "quality_check", "permission_matrix", "approval_flow"],
    "Pro": list(FEATURES),
}
# 顏色加文字雙標示, 色盲友善對比
PACKAGE_COLORS = {"Free": ("#6B7280", "#FFFFFF"), "Standard": ("#1D4ED8", "#FFFFFF"),
                  "Growth": ("#15803D", "#FFFFFF"), "Pro": ("#7C3AED", "#FFFFFF")}


def features_for(package):
    return list(TIER_FEATURES.get(package, TIER_FEATURES["Free"]))


def has_feature(pkg, feature):
    pkg = normalize(pkg)
    if not pkg["configured"]:
        return True  # 未設定過全部開, 唔影響現有用戶
    return feature in features_for(effective_package(pkg))


def limits_for(package):
    return dict(LIMITS.get(package, LIMITS["Free"]))


# 逐項寫明基本版同完整版差邊度, 唔用含糊「基本」
FEATURE_DETAILS = {
    "lookup": "全部範圍一齊查；冇查詢範圍選擇、冇展覽會兩段式選擇",
    "scope_selector": "查詢前揀部門/展覽會/其他/全部，展覽會先揀場次先答",
    "sales_finance": "Sales 開單/invoice、Finance 待確認收款/待付款/對數；唔包做賬分錄同科目表",
    "bookkeeping": "科目表、手動分錄、做賬 CSV 匯出",
    "basic_permissions": "逐頁/部門無/只讀/可編輯，Email+OTP 登入；四個版本都有，唔限保安",
    "role_templates": "11 個角色模板一揀套用權限，個人例外微調唔自動覆蓋",
    "station_alerts": "站內跨部門提醒、催辦標示，撳入嗰筆處理",
    "org_chart": "部門/職位/層級/匯報關係編輯，權限跟 Org Chart，PDF 草稿匯入確認先生效",
    "dept_rename": "部門顯示名稱改做公司自己語言，全系統跟住變，查詢新舊名都認",
    "bulk_onboard": "貼 email 清單一次加多個員工加入職清單",
    "offboard": "離職一鍵撤權、未完成事項交接清單，唔刪數據",
    "daily_digest": "每日一次待處理電郵摘要（要部署 Apps Script 觸發器先寄出）",
    "quality_check": "上載文件綠黃紅質量報告、重複/版本/亂碼標示，刪除要人批准",
    "permission_matrix": "一頁睇晒全公司邊個邊部門咩權限，標示管理員/例外/離職",
    "basic_approval": "申請去直屬經理，金額大去老闆，唔可以批自己；四個版本都有",
    "approval_flow": "跟 Org Chart 生成批核流程圖，模擬申請預覽邊條鏈邊啲人收到 alert",
    "approval_thresholds": "逐類申請自訂經理/Head 金額門檻、委派人、催辦日數",
    "permission_review": "季度權限覆核到期提醒同覆核紀錄",
}
TIER_SUMMARY = {
    "Free": "HK$0/公司/月，5 人、2 部門、年開單上限 HK$50,000",
    "Standard": "HK$299/公司/月，15 人、年開單上限 HK$500,000",
    "Growth": "HK$599/公司/月，30 人、年開單上限 HK$2,000,000",
    "Pro": "HK$999/公司/月，50 人、年開單上限 HK$5,000,000；50 人以上企業版另議",
}
NOT_INCLUDED_NOTE = "文件入件匣/三單比對未推出，唔包喺任何版本；推出後先另行公佈。"


def effective_package(pkg, today=None):
    """試用期內用 Growth 全功能; 到期自動降返原本 package, 數據唔刪。"""
    pkg = normalize(pkg)
    if not pkg["configured"] or not pkg["trial_start"]:
        return pkg["package"]
    try:
        start = date.fromisoformat(pkg["trial_start"])
    except ValueError:
        return pkg["package"]
    today = today or date.today()
    if start <= today <= start + timedelta(days=90):
        return "Growth" if PACKAGES.index(pkg["package"]) < PACKAGES.index("Growth") else pkg["package"]
    return pkg["package"]


def comparison_rows():
    """功能對比表: 逐格同 TIER_FEATURES 一致, UI 同文件共用。"""
    rows = []
    for f, label in FEATURES.items():
        row = {"功能": label, "說明": FEATURE_DETAILS.get(f, "")}
        for t in PACKAGES:
            row[t] = "✓" if f in TIER_FEATURES[t] else "—"
        rows.append(row)
    return rows


def badge_html(pkg):
    """標題徽章: package 名加顏色, add-on 細徽章, 試用剩餘日數。"""
    pkg = normalize(pkg)
    bg, fg = PACKAGE_COLORS.get(pkg["package"], PACKAGE_COLORS["Free"])
    price = PRICES[pkg["package"]]
    label = pkg["package"] + (f" HK${price}/月" if price else " 免費")
    html = (f'<span style="background:{bg};color:{fg};padding:2px 10px;'
            f'border-radius:10px;font-weight:700;font-size:0.85em">{label}</span>')
    for a in ADDONS:
        if pkg["configured"] and pkg["addons"].get(a):
            html += (f' <span style="background:#374151;color:#FFFFFF;padding:2px 8px;'
                     f'border-radius:10px;font-size:0.75em">{a}</span>')
    trial = trial_status(pkg)
    if "試用中" in trial:
        html += (f' <span style="background:#B45309;color:#FFFFFF;padding:2px 8px;'
                 f'border-radius:10px;font-size:0.75em">{trial}</span>')
    return html
