"""人手開通升級流程 + 用量偵測 + 設定匯出/匯入核對。
升級唔搬屋只開鎖: package 只係功能開關, 數據原地不動, 降級唔刪數據。
申請狀態: 待開 invoice -> 待付款 -> 已開通 (或 已取消)。全程 audit。"""
import copy
import hashlib
import json
from datetime import date, timedelta

from package_settings import PACKAGES, PRICES, features_for, limits_for, normalize

RESERVED_KEY = "_upgrade"
STATUSES = ["待開 invoice", "待付款", "已開通", "已取消"]
GRACE_DAYS = 14


def empty_store():
    return {"requests": [], "audit": []}


def _audit(store, actor, action, detail=""):
    store.setdefault("audit", []).append(
        {"date": date.today().isoformat(), "actor": actor or "",
         "action": action, "detail": detail})


def request_upgrade(store, requester, target_package, addons=None, note=""):
    store = copy.deepcopy(store or empty_store())
    if target_package not in PACKAGES:
        return store, "目標 package 唔存在"
    for r in store["requests"]:
        if r["status"] in ("待開 invoice", "待付款") and \
                r["target_package"] == target_package:
            return store, "已有進行中嘅同級申請，唔使重複申請"
    rid = f"UPG-{len(store['requests']) + 1:04d}"
    store["requests"].append({
        "id": rid, "requester": requester or "", "target_package": target_package,
        "addons": list(addons or []), "note": note or "",
        "status": "待開 invoice", "created": date.today().isoformat(),
        "invoice_no": "", "amount": None, "invoice_date": "",
        "paid_date": "", "activated_date": "", "activated_by": ""})
    _audit(store, requester, "申請升級", f"{rid} -> {target_package}")
    return store, ""


def issue_invoice(store, rid, invoice_no, amount, actor):
    store = copy.deepcopy(store or empty_store())
    for r in store["requests"]:
        if r["id"] == rid:
            if r["status"] != "待開 invoice":
                return store, f"狀態係「{r['status']}」，唔可以開 invoice"
            if not str(invoice_no or "").strip():
                return store, "要填 invoice 編號"
            try:
                amt = float(amount)
            except (TypeError, ValueError):
                return store, "金額要係數字"
            if amt < 0:
                return store, "金額唔可以負數"
            r.update(status="待付款", invoice_no=str(invoice_no).strip(),
                     amount=amt, invoice_date=date.today().isoformat())
            _audit(store, actor, "開 invoice", f"{rid} {invoice_no} HK${amt:,.0f}")
            return store, ""
    return store, "搵唔到申請"


def confirm_and_activate(store, rid, actor):
    """確認收款並開通: 回傳新 package 設定, 由呼叫方儲存。"""
    store = copy.deepcopy(store or empty_store())
    for r in store["requests"]:
        if r["id"] == rid:
            if r["status"] != "待付款":
                return store, None, f"狀態係「{r['status']}」，未開 invoice 唔可以開通"
            r.update(status="已開通", paid_date=date.today().isoformat(),
                     activated_date=date.today().isoformat(),
                     activated_by=actor or "")
            _audit(store, actor, "確認收款並開通",
                   f"{rid} -> {r['target_package']} invoice {r['invoice_no']}")
            pkg = {"package": r["target_package"], "trial_start": "",
                   "configured": True,
                   "addons": {a: a in r["addons"] for a in
                              ("Procurement", "HR", "Admin", "Plus")}}
            return store, normalize(pkg), ""
    return store, None, "搵唔到申請"


def cancel_request(store, rid, actor):
    store = copy.deepcopy(store or empty_store())
    for r in store["requests"]:
        if r["id"] == rid and r["status"] in ("待開 invoice", "待付款"):
            r["status"] = "已取消"
            _audit(store, actor, "取消升級申請", rid)
            return store, ""
    return store, "申請唔存在或已完成，唔可以取消"


def suggested_amount(target_package, addons=None):
    addons = list(addons or [])
    dept = [a for a in addons if a in ("Procurement", "HR", "Admin")]
    total = PRICES.get(target_package, 0)
    total += 499 if len(dept) == 3 else 199 * len(dept)
    if "Plus" in addons:
        total += 200
    return total


def usage_check(pkg, user_count, dept_count, invoiced_total, over_since="",
                today=None):
    """用量偵測: 超限提示加寬限期, 限制新增, 唔鎖核心工作唔刪數據。"""
    pkg = normalize(pkg)
    lim = limits_for(pkg["package"])
    today = today or date.today()
    issues = []
    if user_count > lim["users"]:
        issues.append(f"用戶 {user_count} 人，超過 {pkg['package']} 上限 {lim['users']} 人")
    if dept_count > lim["depts"]:
        issues.append(f"部門 {dept_count} 個，超過上限 {lim['depts']} 個")
    if float(invoiced_total or 0) > lim["cap"]:
        issues.append(f"年開單 HK${float(invoiced_total):,.0f}，超過上限 HK${lim['cap']:,}")
    over = bool(issues)
    grace_end = ""
    in_grace = False
    if over and over_since:
        try:
            grace_end = (date.fromisoformat(over_since)
                         + timedelta(days=GRACE_DAYS)).isoformat()
            in_grace = today.isoformat() <= grace_end
        except ValueError:
            pass
    return {"over": over, "issues": issues, "limits": lim,
            "grace_end": grace_end, "in_grace": in_grace,
            "block_new_users": over and not in_grace,
            "core_work_blocked": False,
            "message": ("；".join(issues)
                        + (f"。寬限期至 {grace_end}，期間照常工作，請安排升級。"
                           if in_grace else
                           "。現有工作照常，新增用戶暫停，請申請升級。")
                        if over else "")}


def export_settings(package, org, access_users, counts):
    """搬雲端核對: 匯出設定加核對數, 搬前搬後對數。counts 由呼叫方計。"""
    payload = {"package": normalize(package), "org": org or {},
               "access_users": access_users or {}, "counts": counts or {}}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return {"format": "alldesk-settings-v1",
            "exported": date.today().isoformat(),
            "checksum": hashlib.sha256(canonical.encode()).hexdigest()[:16],
            "payload": payload}


def verify_export(exported, counts_now=None):
    if not isinstance(exported, dict) or exported.get("format") != "alldesk-settings-v1":
        return False, "格式唔啱，唔係 AllDesk 設定匯出檔"
    payload = exported.get("payload") or {}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if hashlib.sha256(canonical.encode()).hexdigest()[:16] != exported.get("checksum"):
        return False, "核對碼唔吻合，檔案可能損壞或俾人改過，唔好匯入"
    diffs = []
    if counts_now is not None:
        before = payload.get("counts") or {}
        for k in sorted(set(before) | set(counts_now)):
            if before.get(k) != counts_now.get(k):
                diffs.append(f"{k}: 匯出時 {before.get(k)}，而家 {counts_now.get(k)}")
    if diffs:
        return False, "數量唔吻合：" + "；".join(diffs)
    return True, "核對吻合"
