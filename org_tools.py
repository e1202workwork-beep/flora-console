"""30 人公司組織架構工具：角色模板、批量入職、離職交接、權限矩陣。

設計基準 (Eric 2027-01-01): 30 人、4-6 個部門、老闆/部門經理/員工三層。
原則: 模板套用唔自動覆蓋已微調嘅人; 離職即撤權但唔刪任何數據;
權限逐頁/部門 無/只讀/可編輯, 跟 access_settings 同一口徑。
純邏輯, 唔掂 Streamlit/Drive, 方便測試。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r24"
import copy
import datetime
import re

PAGES = ["查詢", "增加知識", "查詢訂單", "Dashboard", "做賬"]
DEPTS = ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]
NONE, READ, EDIT = "無", "只讀", "可編輯"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _rights(pages, depts, folders=(), admin=False, main_dept=""):
    return {
        "folders": list(folders), "admin": admin,
        "pages": dict(zip(PAGES, pages)),
        "dept_pages": dict(zip(DEPTS, depts)),
        "main_dept": main_dept,
    }


# pages: 查詢/增加知識/查詢訂單/Dashboard/做賬
# depts: Sales/Marketing/Finance/Procurement/HR/Admin
ROLE_TEMPLATES = {
    "老闆/管理員": _rights(
        [EDIT] * 5, [EDIT] * 6,
        folders=["confidential/orders", "confidential/contracts",
                 "confidential/whatsapp"], admin=True),
    "Sales經理": _rights(
        [EDIT, EDIT, EDIT, READ, NONE],
        [EDIT, READ, READ, NONE, NONE, READ],
        folders=["confidential/orders"], main_dept="Sales"),
    "Sales員工": _rights(
        [EDIT, EDIT, EDIT, NONE, NONE],
        [EDIT, NONE, NONE, NONE, NONE, NONE], main_dept="Sales"),
    "Marketing": _rights(
        [EDIT, EDIT, READ, READ, NONE],
        [READ, EDIT, NONE, NONE, NONE, NONE], main_dept="Marketing"),
    "Finance經理": _rights(
        [EDIT, EDIT, EDIT, READ, EDIT],
        [READ, NONE, EDIT, READ, NONE, READ],
        folders=["confidential/orders", "confidential/contracts"],
        main_dept="Finance"),
    "Finance員工": _rights(
        [EDIT, EDIT, READ, NONE, EDIT],
        [NONE, NONE, EDIT, NONE, NONE, NONE], main_dept="Finance"),
    "Procurement": _rights(
        [EDIT, EDIT, READ, NONE, NONE],
        [NONE, NONE, READ, EDIT, NONE, READ], main_dept="Procurement"),
    "HR": _rights(
        [EDIT, EDIT, NONE, READ, NONE],
        [NONE, NONE, NONE, NONE, EDIT, READ], main_dept="HR"),
    "Admin": _rights(
        [EDIT, EDIT, READ, READ, NONE],
        [NONE, NONE, NONE, READ, READ, EDIT], main_dept="Admin"),
    "唯讀/外判會計": _rights(
        [READ, NONE, READ, READ, READ],
        [READ, NONE, READ, NONE, NONE, NONE], main_dept="Finance"),
    "一般員工": _rights(
        [READ, EDIT, NONE, NONE, NONE],
        [NONE] * 6),
}


def template_rights(name):
    """回傳模板權限深拷貝; 未知模板回 None。"""
    tpl = ROLE_TEMPLATES.get(name)
    return copy.deepcopy(tpl) if tpl else None


def is_customised(rights):
    """已套模板但現權限同模板唔同 = 已微調 (例外)。"""
    tpl_name = (rights or {}).get("role_template")
    tpl = ROLE_TEMPLATES.get(tpl_name or "")
    if not tpl:
        return False
    cur_pages = (rights.get("pages") or {})
    cur_depts = (rights.get("dept_pages") or {})
    return (any(cur_pages.get(p, NONE) != tpl["pages"][p] for p in PAGES)
            or any(cur_depts.get(d, NONE) != tpl["dept_pages"][d] for d in DEPTS)
            or bool(rights.get("admin")) != bool(tpl["admin"]))


def apply_template(settings, email, template_name, force=False):
    """套模板到一個員工。已微調嘅人唔 force 就唔覆蓋, 回 (settings, status)。
    status: applied / skipped_customised / unknown_template / protected_admin
    強制管理員帳戶唔俾降級 (跟 access_settings 規則)。"""
    email = (email or "").strip().lower()
    tpl = template_rights(template_name)
    if tpl is None:
        return settings, "unknown_template"
    settings = copy.deepcopy(settings or {})
    cur = settings.get(email) or {}
    from company_config import protected_admin_email
    if email and email == protected_admin_email(settings) and not tpl["admin"]:
        return settings, "protected_admin"
    if cur and is_customised(cur) and not force:
        return settings, "skipped_customised"
    keep = {k: cur[k] for k in ("digest_opt_out",) if k in cur}
    tpl.update(keep)
    tpl["role_template"] = template_name
    tpl["status"] = "在職"
    settings[email] = tpl
    return settings, "applied"


def parse_bulk(text):
    """解析批量入職輸入: 每行 email[,姓名[,部門[,職位]]], 逗號/Tab/空格分隔。
    回 (entries, invalid): entries=[{email,name,dept,title}]"""
    entries, invalid = [], []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"[,\t，]", line) if p.strip()]
        if not parts:
            continue
        email = parts[0].lower()
        if not _EMAIL_RE.match(email):
            invalid.append(line)
            continue
        entries.append({
            "email": email,
            "name": parts[1] if len(parts) > 1 else email.split("@")[0],
            "dept": parts[2] if len(parts) > 2 else "",
            "title": parts[3] if len(parts) > 3 else "",
        })
    return entries, invalid


def bulk_add(settings, text, template_name):
    """批量加員工套同一模板。已存在嘅唔覆蓋。
    回 (settings, added, skipped_existing, invalid, onboard_rows)
    onboard_rows 跟 HR入職表欄位, 接現有入職 alert 流程。"""
    settings = copy.deepcopy(settings or {})
    entries, invalid = parse_bulk(text)
    tpl = template_rights(template_name)
    if tpl is None:
        return settings, [], [], invalid + [f"未知模板: {template_name}"], []
    added, skipped, rows = [], [], []
    for e in entries:
        if e["email"] in settings:
            skipped.append(e["email"])
            continue
        rights = copy.deepcopy(tpl)
        rights["role_template"] = template_name
        rights["status"] = "在職"
        if e["dept"] in DEPTS:
            rights["main_dept"] = e["dept"]
        settings[e["email"]] = rights
        added.append(e["email"])
        rows.append({
            "員工姓名": e["name"], "部門": rights.get("main_dept", ""),
            "職位": e["title"], "到位日期": "", "部門Head": "",
            "Head通知狀態": "未通知",
            "所需Access Right": template_name,
            "Head確認日期": "", "HR開權限狀態": "未開",
            "開權限日期": "", "Admin通知狀態": "未通知",
            "Cleaning安排": "", "Stationery安排": "", "Training安排": "",
            "流程狀態": "", "備註": f"批量入職 {e['email']}",
        })
    return settings, added, skipped, invalid, rows


def permission_matrix(settings):
    """30 人權限矩陣: 每人一行, 標示模板/例外/管理員/離職。"""
    rows = []
    for email in sorted(settings or {}):
        if email.startswith("_") or not isinstance(settings[email], dict):
            continue
        r = settings[email]
        pages = r.get("pages") or {}
        depts = r.get("dept_pages") or {}
        row = {
            "email": email,
            "模板": r.get("role_template", "（未套模板）"),
            "狀態": r.get("status", "在職"),
            "管理員": "是" if r.get("admin") else "",
            "例外": "⚠已微調" if is_customised(r) else "",
        }
        for d in DEPTS:
            row[d] = EDIT if r.get("admin") else depts.get(d, NONE)
        for p in PAGES:
            row[p] = EDIT if r.get("admin") else pages.get(p, NONE)
        rows.append(row)
    return rows


def pending_for_person(email, sheets):
    """喺各表搵同呢個人有關嘅未完成事項 (任何欄位含 email 或 email 前綴)。
    sheets: {表名: [row,...]}。只列出, 唔改數據。"""
    email = (email or "").strip().lower()
    local = email.split("@")[0]
    out = []
    done_words = ("已付款", "已出貨", "入職安排完成", "不續約", "老闆不批核")
    for sheet, rows in (sheets or {}).items():
        for r in rows or []:
            vals = [str(v) for v in r.values() if v not in (None, "")]
            joined = " ".join(vals).lower()
            if email not in joined and local not in joined.split():
                # 申請人欄常用 email 前綴
                if not any(str(r.get(k, "")).strip().lower() == local
                           for k in ("申請人", "負責人", "部門Head")):
                    continue
            status = str(r.get("流程狀態", ""))
            if any(w in status for w in done_words):
                continue
            label = next((str(r[k]) for k in
                          ("申請編號", "合約編號", "出貨編號", "員工姓名",
                           "Sales訂單/Invoice No.") if r.get(k)), "")
            out.append({"表": sheet, "編號/名稱": label,
                        "狀態": status or "未完成"})
    return out


def offboard(settings, email, successor="", sheets=None, on=None):
    """離職: 即撤權 (全部無/folders 清/admin 取消), 唔刪數據, 唔刪帳戶紀錄。
    回 (settings, checklist): checklist 俾接手人/HR/老闆跟進, 確認交接先完成。"""
    email = (email or "").strip().lower()
    settings = copy.deepcopy(settings or {})
    from company_config import protected_admin_email
    if email and email == protected_admin_email(settings):
        return settings, {"error": "第一位管理員帳戶唔可以離職撤權"}
    if email not in settings:
        return settings, {"error": f"搵唔到 {email}"}
    on = on or datetime.date.today()
    pending = pending_for_person(email, sheets or {})
    cur = settings[email]
    cur.update({
        "folders": [], "admin": False,
        "pages": {p: NONE for p in PAGES},
        "dept_pages": {d: NONE for d in DEPTS},
        "status": "已離職", "offboard_date": on.isoformat(),
        "successor": (successor or "").strip().lower(),
        "handover_confirmed": False,
    })
    checklist = {
        "email": email, "successor": cur["successor"],
        "date": on.isoformat(), "pending": pending,
        "items": [
            "權限已撤銷（部門/頁面/機密資料夾全部無）",
            f"未完成事項 {len(pending)} 項交俾接手人 {cur['successor'] or '（未指定）'}",
            "公司電郵停用（IT/Admin 處理）",
            "接手人確認交接後喺 Admin 設定標記完成",
        ],
        "confirmed": False,
    }
    return settings, checklist


def review_due(last_review_iso, on=None, months=3):
    """季度權限覆核: 上次覆核超過 3 個月 (或未覆核) 就到期。"""
    on = on or datetime.date.today()
    if not last_review_iso:
        return True
    try:
        last = datetime.date.fromisoformat(str(last_review_iso)[:10])
    except ValueError:
        return True
    return (on - last).days >= months * 30


# ---------- Org Chart (30 人基準, 每間公司可自訂) ----------
# 部門名/層級/批核門檻可自訂; 自訂部門映射去現有系統部門工作台,
# 唔寫死 Eric 公司架構。權限跟 Org Chart: 部門+層級 -> 角色模板。
LEVELS = ["老闆", "經理", "員工", "唯讀"]
_DEPT_TEMPLATE = {
    ("Sales", "經理"): "Sales經理", ("Sales", "員工"): "Sales員工",
    ("Marketing", "經理"): "Marketing", ("Marketing", "員工"): "Marketing",
    ("Finance", "經理"): "Finance經理", ("Finance", "員工"): "Finance員工",
    ("Procurement", "經理"): "Procurement", ("Procurement", "員工"): "Procurement",
    ("HR", "經理"): "HR", ("HR", "員工"): "HR",
    ("Admin", "經理"): "Admin", ("Admin", "員工"): "Admin",
}


def default_org():
    depts = [{"name": d, "system_dept": d} for d in DEPTS]
    positions = [
        {"id": "boss", "title": "老闆/總經理", "dept": "Admin",
         "level": "老闆", "reports_to": "", "template": "老闆/管理員"},
    ]
    for d in DEPTS:
        positions.append({"id": f"{d.lower()}-mgr", "title": f"{d}經理",
                          "dept": d, "level": "經理", "reports_to": "boss",
                          "template": _DEPT_TEMPLATE.get((d, "經理"), "一般員工")})
        positions.append({"id": f"{d.lower()}-staff", "title": f"{d}員工",
                          "dept": d, "level": "員工",
                          "reports_to": f"{d.lower()}-mgr",
                          "template": _DEPT_TEMPLATE.get((d, "員工"), "一般員工")})
    return {"departments": depts, "positions": positions,
            "approval_thresholds": {"boss_amount_hkd": 50000,
                                    "manager_amount_hkd": 10000}}


def template_for(dept, level, system_dept=None):
    if level == "老闆":
        return "老闆/管理員"
    if level == "唯讀":
        return "唯讀/外判會計"
    return _DEPT_TEMPLATE.get((system_dept or dept, level), "一般員工")


def _pos(org, pid):
    return next((p for p in (org or {}).get("positions", [])
                 if p.get("id") == pid), None)


def _dept_system(org, dept_name):
    for d in (org or {}).get("departments", []):
        if d.get("name") == dept_name:
            return d.get("system_dept") or dept_name
    return dept_name if dept_name in DEPTS else "Admin"


def add_department(org, name, system_dept="Admin"):
    org = copy.deepcopy(org or default_org())
    name = (name or "").strip()
    if not name:
        return org, "部門名唔可以空"
    if any(d["name"] == name for d in org["departments"]):
        return org, "部門已存在"
    if system_dept not in DEPTS:
        system_dept = "Admin"
    org["departments"].append({"name": name, "system_dept": system_dept})
    return org, ""


def add_position(org, title, dept, level="員工", reports_to="boss"):
    org = copy.deepcopy(org or default_org())
    title = (title or "").strip()
    if not title:
        return org, None, "職位名唔可以空"
    if level not in LEVELS:
        level = "員工"
    pid = re.sub(r"[^a-z0-9]+", "-", f"{dept}-{title}".lower()).strip("-") \
        or f"pos{len(org['positions'])+1}"
    base, n = pid, 2
    while _pos(org, pid):
        pid = f"{base}-{n}"; n += 1
    pos = {"id": pid, "title": title, "dept": dept, "level": level,
           "reports_to": reports_to or "",
           "template": template_for(dept, level, _dept_system(org, dept))}
    org["positions"].append(pos)
    return org, pos, ""


def _has_cycle(org, pid, reports_to):
    seen, cur = set(), reports_to
    while cur:
        if cur == pid or cur in seen:
            return True
        seen.add(cur)
        p = _pos(org, cur)
        cur = p.get("reports_to") if p else ""
    return False


def set_reports_to(org, pid, reports_to):
    org = copy.deepcopy(org or default_org())
    p = _pos(org, pid)
    if not p:
        return org, "搵唔到職位"
    if reports_to and not _pos(org, reports_to):
        return org, "匯報對象唔存在"
    if _has_cycle(org, pid, reports_to):
        return org, "匯報關係唔可以循環"
    p["reports_to"] = reports_to
    return org, ""


def assign_employee(settings, org, email, position_id, force=False):
    """員工放落職位/轉部門/升職: 權限跟 Org Chart 更新, 舊部門權限收回。
    已微調嘅人唔 force 就唔覆蓋 (提示 admin)。回 (settings, status)。"""
    email = (email or "").strip().lower()
    pos = _pos(org, position_id)
    if not pos:
        return settings, "unknown_position"
    tpl_name = pos.get("template") or template_for(
        pos.get("dept"), pos.get("level"), _dept_system(org, pos.get("dept")))
    settings, status = apply_template(settings, email, tpl_name, force=force)
    if status == "applied":
        settings[email]["org_position"] = position_id
        settings[email]["org_dept"] = pos.get("dept", "")
        settings[email]["org_level"] = pos.get("level", "")
        settings[email]["main_dept"] = _dept_system(org, pos.get("dept"))
    return settings, status


def add_employee(settings, org, email, name="", dept="Sales", title="",
                 level="員工"):
    """admin/HR 直接新增員工揀部門/職位/層級, 按模板開權限+入職清單行。
    回 (settings, org, onboard_row, error)"""
    email = (email or "").strip().lower()
    if not _EMAIL_RE.match(email):
        return settings, org, None, "電郵格式唔啱"
    if email in (settings or {}):
        return settings, org, None, "員工已存在, 唔覆蓋"
    org = copy.deepcopy(org or default_org())
    if not any(d["name"] == dept for d in org["departments"]):
        org, err = add_department(org, dept,
                                  dept if dept in DEPTS else "Admin")
        if err:
            return settings, org, None, err
    title = title or f"{dept}{level}"
    pos = next((p for p in org["positions"]
                if p["dept"] == dept and p["title"] == title
                and p["level"] == level), None)
    if not pos:
        mgr = next((p["id"] for p in org["positions"]
                    if p["dept"] == dept and p["level"] == "經理"), "boss")
        org, pos, err = add_position(org, title, dept, level,
                                     reports_to="" if level == "老闆" else mgr)
        if err:
            return settings, org, None, err
    settings, status = assign_employee(settings, org, email, pos["id"],
                                       force=True)
    if status != "applied":
        return settings, org, None, f"開權限失敗: {status}"
    row = {"員工姓名": name or email.split("@")[0], "部門": dept,
           "職位": title, "到位日期": "", "部門Head": "",
           "Head通知狀態": "未通知", "所需Access Right": pos["template"],
           "Head確認日期": "", "HR開權限狀態": "未開", "開權限日期": "",
           "Admin通知狀態": "未通知", "Cleaning安排": "",
           "Stationery安排": "", "Training安排": "", "流程狀態": "",
           "備註": f"Org Chart 新增 {email}"}
    return settings, org, row, ""


def org_tree_text(org, settings=None):
    """Org Chart 文字樹: 職位 + 匯報 + 在職員工。"""
    org = org or default_org()
    by_parent = {}
    for p in org["positions"]:
        by_parent.setdefault(p.get("reports_to") or "", []).append(p)
    members = {}
    for email, r in (settings or {}).items():
        if isinstance(r, dict) and r.get("org_position") \
                and r.get("status") != "已離職":
            members.setdefault(r["org_position"], []).append(email)
    lines = []

    def walk(pid, depth):
        for p in by_parent.get(pid, []):
            who = "、".join(sorted(members.get(p["id"], []))) or "（空缺）"
            lines.append(f"{'  ' * depth}- {p['title']}（{p['dept']}・"
                         f"{p['level']}・模板 {p.get('template','')}）: {who}")
            walk(p["id"], depth + 1)
    walk("", 0)
    return "\n".join(lines)


# ---------- PDF Org Chart 匯入 (草稿, 確認先生效) ----------
def _garble_ratio(text):
    if not text:
        return 1.0
    bad = sum(1 for c in text if c == "\ufffd" or ord(c) < 9)
    return bad / max(len(text), 1)


def parse_orgchart_text(text):
    """由抽取文字啟發式抽部門/職位/姓名/電郵, 標示唔肯定項。
    唔自動開權限; 草稿俾 admin 逐項確認。"""
    draft = {"departments": [], "positions": [], "assignments": [],
             "uncertain": []}
    dept_kw = DEPTS + ["營運", "Operations", "IT", "資訊科技", "客戶服務"]
    title_kw = ["經理", "Manager", "主任", "Supervisor", "員工", "Staff",
                "總經理", "老闆", "Director", "會計", "Accountant"]
    seen_dept = set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        emails = re.findall(r"[^@\s]+@[^@\s]+\.[^@\s]+", line)
        dept = next((d for d in dept_kw if d in line), "")
        title = next((t for t in title_kw if t in line), "")
        if dept and dept not in seen_dept:
            seen_dept.add(dept)
            draft["departments"].append(
                {"name": dept,
                 "system_dept": dept if dept in DEPTS else "Admin"})
        if title or emails:
            level = "老闆" if title in ("總經理", "老闆", "Director") else \
                "經理" if title in ("經理", "Manager", "主任", "Supervisor") \
                else "員工"
            pos_title = f"{dept}{title}".strip() or title or "員工"
            if not any(p["title"] == pos_title and p["dept"] == (dept or "Admin")
                       for p in draft["positions"]):
                draft["positions"].append(
                    {"title": pos_title, "dept": dept or "Admin",
                     "level": level, "reports_to_title": ""})
            for em in emails:
                draft["assignments"].append(
                    {"email": em.lower(), "position_title": pos_title,
                     "dept": dept or "Admin"})
            if not dept or not title:
                draft["uncertain"].append(line)
    if not draft["positions"]:
        draft["uncertain"].append("抽唔到職位, 請人手建立或上載文字版 PDF")
    return draft


def draft_from_pdf_bytes(data, confidential=False):
    """PDF -> 草稿。原生文字抽取; 掃描件抽唔到文字就明講要 OCR (第二期),
    唔扮抽到。Confidential 唔經 AI; 本函數只做本地抽取, 唔送外。"""
    text = ""
    try:
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
    except Exception as e:
        return {"status": "extract_failed", "error": str(e), "draft": None}
    if len(text.strip()) < 20 or _garble_ratio(text) > 0.05:
        return {"status": "needs_ocr",
                "error": "PDF 抽唔到可用文字（疑似掃描件/亂碼），"
                         "要 OCR 服務或上載文字版；未開任何權限",
                "draft": None}
    draft = parse_orgchart_text(text)
    return {"status": "draft", "draft": draft,
            "confidential": bool(confidential),
            "note": "草稿未生效, admin 逐項確認後先建立職位同開權限"}


def confirm_draft(settings, org, draft):
    """admin 確認草稿先生效: 建部門/職位, 有電郵嘅指派職位開權限。
    回 (settings, org, applied_assignments, skipped)"""
    org = copy.deepcopy(org or default_org())
    settings = copy.deepcopy(settings or {})
    for d in (draft or {}).get("departments", []):
        org, _ = add_department(org, d["name"], d.get("system_dept", "Admin"))
    title_to_id = {}
    for p in (draft or {}).get("positions", []):
        existing = next((x for x in org["positions"]
                         if x["title"] == p["title"] and x["dept"] == p["dept"]),
                        None)
        if existing:
            title_to_id[p["title"]] = existing["id"]
            continue
        mgr = next((x["id"] for x in org["positions"]
                    if x["dept"] == p["dept"] and x["level"] == "經理"), "boss")
        org, pos, err = add_position(org, p["title"], p["dept"],
                                     p.get("level", "員工"),
                                     reports_to=mgr)
        if pos:
            title_to_id[p["title"]] = pos["id"]
    applied, skipped = [], []
    for a in (draft or {}).get("assignments", []):
        pid = title_to_id.get(a.get("position_title"))
        if not pid:
            skipped.append(a.get("email", ""))
            continue
        settings, status = assign_employee(settings, org, a["email"], pid,
                                           force=True)
        (applied if status == "applied" else skipped).append(a["email"])
    return settings, org, applied, skipped


# ---------- 部門顯示名稱 (內部 ID 不變) ----------
def dept_label(labels, dept):
    return (labels or {}).get(dept) or dept


def validate_dept_labels(labels):
    """改名驗證: 非空、唔重複、唔同其他部門內部名撞。回 error 或 ''。"""
    seen = {}
    for dept in DEPTS:
        name = str((labels or {}).get(dept) or dept).strip()
        if not name:
            return f"{dept} 顯示名稱唔可以空"
        if name in seen:
            return f"顯示名稱「{name}」重複（{seen[name]} 同 {dept}）"
        if name in DEPTS and name != dept:
            return f"顯示名稱「{name}」同其他部門內部名撞"
        seen[name] = dept
    return ""


def apply_labels_text(text, labels):
    """顯示文字入面部門名換做公司自訂名 (alert/摘要/模板/Org Chart)。
    只改顯示, 唔改數據。長名先換避免部分取代。"""
    out = str(text or "")
    for dept in sorted(DEPTS, key=len, reverse=True):
        label = dept_label(labels, dept)
        if label != dept:
            out = out.replace(dept, label)
    return out


def resolve_dept_name(text, labels):
    """查詢問法新舊名都認: 文字含自訂名或內部名 -> 內部部門 ID。"""
    t = str(text or "")
    for dept in DEPTS:
        label = dept_label(labels, dept)
        if label != dept and label in t:
            return dept
    for dept in DEPTS:
        if dept in t:
            return dept
    return ""
