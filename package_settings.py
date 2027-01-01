"""公司 Package 設定: 核心 Sales/Finance/lookup, add-on 部門另購。"""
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
    "lookup": "查詢", "sales_finance": "Sales/Finance 基本",
    "basic_permissions": "基本權限（無/只讀/可編輯）",
    "bookkeeping": "做賬", "role_templates": "角色模板",
    "station_alerts": "站內 alert", "scope_selector": "查詢範圍選擇",
    "org_chart": "Org Chart", "dept_rename": "部門改名",
    "bulk_onboard": "批量入職", "offboard": "離職清單",
    "daily_digest": "每日電郵摘要", "quality_check": "文件質量檢查",
    "approval_thresholds": "批核門檻/委派", "permission_review": "權限覆核報告",
}
TIER_FEATURES = {
    "Free": ["lookup", "sales_finance", "basic_permissions"],
    "Standard": ["lookup", "sales_finance", "basic_permissions", "bookkeeping",
                 "role_templates", "station_alerts", "scope_selector"],
    "Growth": ["lookup", "sales_finance", "basic_permissions", "bookkeeping",
               "role_templates", "station_alerts", "scope_selector",
               "org_chart", "dept_rename", "bulk_onboard", "offboard",
               "daily_digest", "quality_check"],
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
    return feature in features_for(pkg["package"])


def limits_for(package):
    return dict(LIMITS.get(package, LIMITS["Free"]))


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
