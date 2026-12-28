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
