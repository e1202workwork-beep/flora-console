"""批核流程圖: 跟 Org Chart 匯報線自動生成批核鏈。
申請人 -> 直屬經理 -> 部門 Head -> 老闆, 按金額門檻決定去到邊層。
批核人離職/缺席自動升級上一層 (或委派人), 唔可以批自己申請。
基本批核所有版本; 流程圖+模擬 Growth; 自訂門檻/委派 Pro。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
import copy


def _num(v, default=0.0):
    try:
        return float(str(v).replace(",", "").replace("HK$", "").strip())
    except (TypeError, ValueError, AttributeError):
        return default


def _dict(v):
    return v if isinstance(v, dict) else {}


def _email(v):
    return str(v or "").strip().lower()


def _store(store):
    import copy as _c
    out = _c.deepcopy(store) if isinstance(store, dict) else {}
    for k in ("requests", "audit", "notifications"):
        if not isinstance(out.get(k), list):
            out[k] = []
    out["requests"] = [r for r in out["requests"] if isinstance(r, dict)]
    return out

REQUEST_TYPES = ["採購", "付款", "假期", "報銷", "其他"]
DEFAULT_RULES = {
    # manager_up_to: 經理批到呢個金額; head_up_to: Head 批到; 之上老闆
    t: {"manager_up_to": 10000, "head_up_to": 50000,
        "chase_days": 3, "delegates": {}}
    for t in REQUEST_TYPES
}
DEFAULT_RULES["假期"] = {"manager_up_to": 0, "head_up_to": 0,
                         "chase_days": 2, "delegates": {}}


def rules_for(org, req_type):
    rules = copy.deepcopy(DEFAULT_RULES.get(req_type, DEFAULT_RULES["其他"]))
    custom = _dict(_dict(_dict(org).get("approval_rules")).get(req_type))
    for k in ("manager_up_to", "head_up_to", "chase_days"):
        if custom.get(k) is not None:
            try:
                rules[k] = float(custom[k]) if "up_to" in k else int(custom[k])
            except (TypeError, ValueError):
                pass
    if isinstance(custom.get("delegates"), dict):
        rules["delegates"] = dict(custom["delegates"])
    return rules


def set_rule(org, req_type, manager_up_to=None, head_up_to=None,
             chase_days=None, delegates=None):
    org = copy.deepcopy(_dict(org))
    org.setdefault("approval_rules", {})
    cur = rules_for(org, req_type)
    if manager_up_to is not None:
        cur["manager_up_to"] = _num(manager_up_to)
    if head_up_to is not None:
        cur["head_up_to"] = _num(head_up_to)
    if chase_days is not None:
        cur["chase_days"] = int(_num(chase_days, cur["chase_days"]))
    if delegates is not None:
        cur["delegates"] = dict(delegates) if isinstance(delegates, dict) else {}
    if cur["head_up_to"] < cur["manager_up_to"]:
        return org, "Head 門檻唔可以低過經理門檻"
    org["approval_rules"][req_type] = cur
    return org, ""


def _positions(org):
    return {p["id"]: p for p in _dict(org).get("positions", [])
            if isinstance(p, dict) and p.get("id")}


def _holders(settings):
    """position_id -> [email] (在職)"""
    out = {}
    for em, r in _dict(settings).items():
        r = _dict(r)
        if r.get("status") == "離職":
            continue
        pid = r.get("org_position")
        if pid:
            out.setdefault(pid, []).append(em)
    return out


def _is_absent(settings, email, absent):
    r = _dict(_dict(settings).get(email))
    try:
        _absent = email in (absent or set())
    except TypeError:
        _absent = False
    return _absent or r.get("status") == "離職"


def default_simulation_applicant(settings):
    """模擬申請人預設揀非管理員員工: 預設用管理員自己會即刻撞
    「唔可以批自己」, 用戶以為批核壞咗。冇非管理員先回管理員。"""
    settings = _dict(settings)
    emails = sorted(settings.keys(), key=str)
    non_admin = [em for em in emails
                 if not (settings[em] or {}).get("admin")
                 and (settings[em] or {}).get("status") != "離職"]
    if non_admin:
        return non_admin[0]
    return emails[0] if emails else ""


def simulation_notice(settings, applicant):
    """唯一管理員/申請人係管理員嗰陣講明點解冇批核人 (自批政策不變)。"""
    settings = _dict(settings)
    admins = [em for em, r in settings.items() if (r or {}).get("admin")]
    non_admin = [em for em, r in settings.items()
                 if not (r or {}).get("admin")]
    if len(admins) == 1 and not non_admin:
        return ("而家係唯一管理員、未有其他員工：管理員唔可以批自己嘅"
                "申請，所以未有批核人。新增員工（或多一位管理員）之後，"
                "員工申請就會自動去管理員批核。自批政策不變。")
    if _dict(settings.get(applicant)).get("admin") and non_admin:
        return ("模擬申請人而家係管理員本人：管理員申請要由另一位"
                "管理員批，唔可以自批。想睇員工申請流程，揀一位"
                "非管理員員工做模擬申請人。")
    return ""


def approval_chain(settings, org, applicant, req_type="採購", amount=0,
                   absent=None):
    """回 (chain, error)。chain 每站: {email,title,level,role,threshold,chase_days,note}
    role: 直屬經理/部門Head/老闆。金額決定去到邊層; 缺席/離職升級; 唔批自己。"""
    applicant = _email(applicant)
    settings = {str(k).lower(): _dict(v)
                for k, v in _dict(settings).items()}
    if applicant not in settings:
        return [], "申請人唔存在"
    rules = rules_for(org, req_type)
    amount = _num(amount)
    pos_map = _positions(org)
    holders = _holders(settings)
    my_pos = pos_map.get(_dict(settings[applicant]).get("org_position"))
    if not my_pos:
        # 冇 Org Chart 職位: 基本批核去老闆/管理員
        bosses = [em for em, r in settings.items()
                  if r.get("admin") and em != applicant
                  and not _is_absent(settings, em, absent)]
        if not bosses:
            return [], ("你係唯一管理員、未有其他員工，唔可以批自己嘅申請，"
             "所以未有批核人；新增員工或多一位管理員後再試"
             "（自批政策不變）"
             if _dict(settings.get(applicant)).get("admin")
             else "冇可批核嘅管理員（唔可以批自己）")
        return [{"email": bosses[0], "title": "老闆/管理員", "level": "老闆",
                 "role": "老闆", "threshold": None,
                 "chase_days": rules["chase_days"], "note": "冇 Org Chart 職位，直接去老闆"}], ""
    # 沿匯報線向上收集批核站
    stations, seen, cur = [], set(), my_pos.get("reports_to")
    while cur and cur not in seen:
        seen.add(cur)
        p = pos_map.get(cur)
        if not p:
            break
        stations.append(p)
        cur = p.get("reports_to")
    if not stations:
        return [], "申請人上面冇匯報線，冇人可以批（唔可以批自己）"
    # 金額決定要去到邊層: <=經理門檻只去第一站; <=Head門檻去到 Head; 之上老闆
    if req_type == "假期" or amount <= rules["manager_up_to"]:
        need = 1
    elif amount <= rules["head_up_to"]:
        need = min(2, len(stations))
    else:
        need = len(stations)
    chain = []
    for i, p in enumerate(stations[:need]):
        role = "老闆" if p.get("level") == "老闆" else \
            ("直屬經理" if i == 0 else "部門Head")
        threshold = rules["manager_up_to"] if i == 0 else \
            (rules["head_up_to"] if role == "部門Head" else None)
        candidates = [em for em in holders.get(p["id"], [])
                      if em != applicant]
        note = ""
        approver = None
        for em in candidates:
            if not _is_absent(settings, em, absent):
                approver = em
                break
        if approver is None and candidates:
            # 全部缺席/離職: 先睇委派, 冇就升級上一層
            for em in candidates:
                d = rules["delegates"].get(em)
                if d and d != applicant and not _is_absent(settings, d, absent):
                    approver, note = d, f"原批核人 {em} 缺席/離職，委派俾 {d}"
                    break
            if approver is None:
                note = f"{p.get('title')} 缺席/離職/冇人，自動升級上一層"
                continue
        if approver is None:
            note = f"{p.get('title')} 冇人擔任，自動升級上一層"
            continue
        chain.append({"email": approver, "title": p.get("title", ""),
                      "level": p.get("level", ""), "role": role,
                      "threshold": threshold,
                      "chase_days": rules["chase_days"], "note": note})
    if not chain:
        # 全部站缺席: 升級到老闆/管理員
        bosses = [em for em, r in settings.items()
                  if r.get("admin") and em != applicant
                  and not _is_absent(settings, em, absent)]
        if not bosses:
            return [], ("所有批核人缺席/離職，又冇其他管理員可以升級；"
             "唯一管理員唔可以批自己（自批政策不變）")
        chain = [{"email": bosses[0], "title": "老闆/管理員", "level": "老闆",
                  "role": "老闆", "threshold": None,
                  "chase_days": rules["chase_days"],
                  "note": "批核鏈全部缺席，自動升級老闆"}]
    # 去重保序 (同一人唔使批兩次), 自己永遠唔入鏈
    dedup, seen_em = [], set()
    for s in chain:
        if s["email"] != applicant and s["email"] not in seen_em:
            seen_em.add(s["email"])
            dedup.append(s)
    return dedup, ""


def can_approve(settings, org, applicant, approver, req_type="採購",
                amount=0, absent=None):
    """實際批核檢查: 批核人必須喺鏈入面, 自己批自己擋住。"""
    if _email(approver) == _email(applicant):
        return False, "唔可以批自己嘅申請"
    chain, err = approval_chain(settings, org, applicant, req_type, amount,
                                absent=absent)
    if err:
        return False, err
    if _email(approver) in [s["email"] for s in chain]:
        return True, ""
    return False, "你唔喺呢條批核鏈入面"


def flow_text(settings, org, applicant, req_type="採購", amount=0, absent=None):
    chain, err = approval_chain(settings, org, applicant, req_type, amount,
                                absent=absent)
    if err:
        return f"⚠ {err}"
    parts = [f"申請人 {applicant}"]
    for s in chain:
        th = f"（批到 HK${s['threshold']:,.0f}）" if s["threshold"] else "（最終批核）"
        parts.append(f"{s['role']} {s['email']} {th} 催辦 {s['chase_days']} 日"
                     + (f" [{s['note']}]" if s["note"] else ""))
    return " → ".join(parts)


def flow_html(settings, org, applicant, req_type="採購", amount=0, absent=None):
    chain, err = approval_chain(settings, org, applicant, req_type, amount,
                                absent=absent)
    if err:
        return f'<div style="color:#B91C1C;font-weight:700">⚠ {err}</div>'
    box = ('display:inline-block;background:{bg};color:#fff;padding:8px 12px;'
           'border-radius:10px;margin:2px;font-size:0.85em;text-align:center')
    html = f'<span style="{box.format(bg="#374151")}">申請人<br>{applicant}</span>'
    colors = {"直屬經理": "#1D4ED8", "部門Head": "#15803D", "老闆": "#7C3AED"}
    for s in chain:
        th = f"批到 HK${s['threshold']:,.0f}" if s["threshold"] else "最終批核"
        html += ' <span style="font-weight:700">→</span> '
        html += (f'<span style="{box.format(bg=colors.get(s["role"], "#374151"))}">'
                 f'{s["role"]} {s["title"]}<br>{s["email"]}<br>{th}｜催辦 {s["chase_days"]} 日'
                 + (f'<br>{s["note"]}' if s["note"] else "") + "</span>")
    return html


# ---- 申請生命週期: default approver, 提交後可改, 放假自動轉 ----
def eligible_approvers(settings, org, applicant):
    """合資格 approver: 同部門經理/Head/老闆/管理員, 唔包自己同離職者。"""
    applicant = _email(applicant)
    settings = {str(k).lower(): _dict(v)
                for k, v in _dict(settings).items()}
    my_dept = _dict(settings.get(applicant)).get("org_dept") or \
        _dict(settings.get(applicant)).get("main_dept")
    out = []
    for em, r in settings.items():
        if em == applicant or r.get("status") == "離職":
            continue
        if r.get("admin") or r.get("org_level") in ("經理", "老闆") or \
                (my_dept and (r.get("org_dept") == my_dept
                              or r.get("main_dept") == my_dept)
                 and r.get("org_level") in ("經理", "老闆")):
            out.append(em)
    return sorted(out)


def vacation_map(settings, on_leave=None):
    """放假中員工: settings 標記 on_leave 或傳入集合。"""
    try:
        out = set(on_leave or set())
    except TypeError:
        out = set()
    for em, r in _dict(settings).items():
        if _dict(r).get("on_leave"):
            out.add(em)
    return out


def suggest_approver(settings, org, applicant, req_type="採購", amount=0,
                     on_leave=None):
    """default approver: 批核鏈第一站; 佢放假就自動建議委派/上一層並講明。"""
    absent = vacation_map(settings, on_leave)
    chain, err = approval_chain(settings, org, applicant, req_type, amount,
                                absent=absent)
    if err:
        return None, err, []
    first = chain[0]
    note = first.get("note") or ""
    on_leave_names = sorted(absent)
    return first["email"], note, on_leave_names


def create_request(store, settings, org, applicant, req_type, amount=0,
                   approver=None, on_leave=None):
    """提交申請: approver 留空用 default; 揀咗要合資格兼唔係自己。"""
    import copy as _c
    from datetime import date as _d
    store = _store(store)
    applicant = _email(applicant)
    default, note, _ = suggest_approver(settings, org, applicant, req_type,
                                        amount, on_leave=on_leave)
    if approver:
        approver = _email(approver)
        if approver == applicant:
            return store, None, "唔可以揀自己做 approver"
        if approver not in eligible_approvers(settings, org, applicant):
            return store, None, "呢個人唔係合資格 approver（要同部門經理/上一層/管理員）"
    else:
        if not default:
            return store, None, note or "冇 default approver"
        approver = default
    rid = f"APR-{len(store['requests'])+1:04d}"
    req = {"id": rid, "applicant": applicant, "type": req_type,
           "amount": _num(amount), "approver": approver,
           "default_approver": default, "status": "待批核",
           "created": _d.today().isoformat(),
           "chase_from": _d.today().isoformat(), "history": []}
    store["requests"].append(req)
    store.setdefault("notifications", []).append(
        {"to": approver, "msg": f"{rid} {req_type} HK${req['amount']:,.0f} 待你批核"
         + (f"（{note}）" if note else "")})
    store.setdefault("audit", []).append(
        {"action": "提交申請", "id": rid, "actor": applicant,
         "detail": f"approver={approver} default={default}"})
    return store, req, ""


def change_approver(store, settings, org, rid, new_approver, reason, actor):
    """提交後未批之前可改 approver: 要原因, 通知新舊, 催辦計時由更改日起重新計。
    已批核唔俾改, 要撤回重交。"""
    import copy as _c
    from datetime import date as _d
    store = _store(store)
    if not str(reason or "").strip():
        return store, "更改 approver 要填原因"
    for r in store["requests"]:
        if r.get("id") == rid:
            if r.get("status") != "待批核":
                return store, f"狀態係「{r.get('status')}」，已批核唔可以改 approver，要撤回重交"
            new_approver = _email(new_approver)
            if new_approver == r["applicant"]:
                return store, "唔可以揀自己做 approver"
            if new_approver not in eligible_approvers(settings, org, r["applicant"]):
                return store, "呢個人唔係合資格 approver"
            old = r["approver"]
            r["approver"] = new_approver
            r["chase_from"] = _d.today().isoformat()  # 催辦重新計, 唔好一改人就即刻催
            r.setdefault("history", []).append(
                {"from": old, "to": new_approver, "reason": reason,
                 "actor": actor, "date": _d.today().isoformat()})
            for to, msg in [(old, f"{rid} approver 已由你改為 {new_approver}，原因：{reason}"),
                            (new_approver, f"{rid} 改由你批核，原因：{reason}")]:
                store.setdefault("notifications", []).append({"to": to, "msg": msg})
            store.setdefault("audit", []).append(
                {"action": "更改 approver", "id": rid, "actor": actor,
                 "detail": f"{old} -> {new_approver}：{reason}"})
            return store, ""
    return store, "搵唔到申請"


def decide_request(store, rid, approver, approve=True):
    import copy as _c
    store = _store(store)
    for r in store["requests"]:
        if r.get("id") == rid:
            if r.get("status") != "待批核":
                return store, f"狀態係「{r.get('status')}」"
            if _email(approver) != _email(r.get("approver")):
                return store, "你唔係呢張申請嘅 approver"
            if _email(approver) == _email(r.get("applicant")):
                return store, "唔可以批自己嘅申請"
            r["status"] = "已批核" if approve else "不批核"
            store.setdefault("notifications", []).append(
                {"to": r["applicant"], "msg": f"{rid} {r['status']}"})
            store.setdefault("audit", []).append(
                {"action": r["status"], "id": rid, "actor": approver, "detail": ""})
            return store, ""
    return store, "搵唔到申請"


def withdraw_request(store, rid, applicant):
    import copy as _c
    store = _store(store)
    for r in store["requests"]:
        if r.get("id") == rid and _email(r.get("applicant")) == _email(applicant):
            if r.get("status") == "已批核":
                r["status"] = "已撤回"
                store.setdefault("audit", []).append(
                    {"action": "撤回已批申請重交", "id": rid, "actor": applicant, "detail": ""})
                return store, ""
            r["status"] = "已撤回"
            return store, ""
    return store, "搵唔到申請或唔係你嘅申請"


# ---- r26 待批核單一真源 ----
# Query「有咩要我批」、採購待批計數、之後 dashboard/digest 都用呢度,
# 唔再各處複製狀態判斷 (之前兩處邏輯唔同, 數就唔一致)。
def _first(row, keys):
    for k in keys:
        v = str((row or {}).get(k) or "").strip()
        if v and v not in ("nan", "NaT", "None"):
            return v
    return ""


def _is_demo_row(row):
    import re as _re
    hay = " ".join(str(v or "") for v in (row or {}).values())
    return bool(_re.search(r"DEMO[-_]|示範|示范|demo[^\s]*@example\.com|\bdemo\b",
                           hay, _re.I))


def is_pending_approval_status(status, boss=""):
    """狀態係咪待批核 (單一判斷): 已批/已完成/待付款/待收貨唔算;
    空狀態+空批核 = 未批 (新申請預設待批)。"""
    st, bs = str(status or ""), str(boss or "")
    both = st + bs
    if any(k in st for k in ("已完成", "已拒絕", "已拒绝", "已取消",
                             "已付款", "不批核")):
        return False
    if any(k in st for k in ("待付款", "待收貨", "待收货", "待出貨",
                             "待出货", "備貨", "备货", "待落PO",
                             "待Supplier", "待改單", "待改单")):
        return False
    if any(k in both for k in ("待", "等", "未批", "審批中", "审批中",
                               "批核中")) and any(
            k in both for k in ("批核", "批准", "確認", "确认", "審批",
                                "审批")):
        return True
    if any(k in st for k in ("已批核", "已批准")):
        return False
    if bs in ("已批核", "已批准"):
        return False
    return not st.strip() and not bs.strip()


def pending_approvals(tables):
    """回 {items, counts:{申請,採購}, total}。申請=HR入職+Admin合約+
    通用申請; 採購=Procurement入貨。兩類永遠有 count (0 都出),
    demo 行標 demo=True 俾答案標明 DEMO, 唔靜默溝入真數。"""
    tables = tables or {}
    items = []
    for r in tables.get("Procurement入貨") or []:
        if not _first(r, ("申請編號", "項目", "供應商", "Supplier")):
            continue
        status = _first(r, ("流程狀態", "狀態"))
        boss = _first(r, ("老闆批核", "老闆Approval", "部門Head批核",
                          "Head批核", "老闆付款批核"))
        derived = ""
        try:
            from workflow_tools import inbound_status
            derived = inbound_status(r)
        except Exception:
            derived = ""
        # 衍生狀態係採購流程真源: 待老闆/Head批核先算待批,
        # 待落PO/待收貨/待付款唔算等批。
        if derived:
            pending = derived.startswith("待") and "批核" in derived
            status = derived
        else:
            pending = is_pending_approval_status(status, boss)
        if pending:
            items.append({
                "category": "採購", "label": "採購申請",
                "ref": _first(r, ("申請編號", "項目")),
                "who": _first(r, ("供應商", "Supplier")),
                "amount": _num(_first(r, ("申請金額", "Invoice金額",
                                          "應付金額"))),
                "status": status or boss or "待批核",
                "demo": _is_demo_row(r), "row": r})
    for r in tables.get("HR入職") or []:
        status = _first(r, ("流程狀態", "狀態", "批核狀態"))
        if _first(r, ("員工姓名", "姓名")) and status and \
                is_pending_approval_status(status):
            items.append({
                "category": "申請", "label": "入職申請",
                "ref": _first(r, ("員工姓名", "姓名")), "who": "",
                "amount": 0.0, "status": status,
                "demo": _is_demo_row(r), "row": r})
    for r in tables.get("Admin合約") or []:
        status = _first(r, ("流程狀態", "狀態", "批核狀態", "老闆批核"))
        if _first(r, ("合約編號", "事項/合約名稱")) and status and \
                is_pending_approval_status(status):
            items.append({
                "category": "申請", "label": "合約申請",
                "ref": _first(r, ("合約編號", "事項/合約名稱")),
                "who": "", "amount": _num(_first(
                    r, ("應付金額", "Quotation金額"))),
                "status": status, "demo": _is_demo_row(r), "row": r})
    for r in tables.get("_approval_requests") or []:
        status = _first(r, ("status", "狀態", "流程狀態"))
        if is_pending_approval_status(status or "待批核"):
            items.append({
                "category": "申請",
                "label": _first(r, ("type", "申請類型")) or "申請",
                "ref": _first(r, ("id", "申請編號", "title", "事項")),
                "who": _first(r, ("applicant", "申請人")),
                "amount": _num(_first(r, ("amount", "申請金額"))),
                "status": status or "待批核",
                "demo": _is_demo_row(r), "row": r})
    counts = {"申請": sum(1 for i in items if i["category"] == "申請"),
              "採購": sum(1 for i in items if i["category"] == "採購")}
    return {"items": items, "counts": counts, "total": len(items)}


def validate_rejection(reason):
    """不批核理由必填 (單一驗證): 回錯誤訊息或空字串。"""
    if not str(reason or "").strip():
        return "請填寫不批核理由，申請人先知點改再交。未不批核，仲喺呢頁。"
    return ""
