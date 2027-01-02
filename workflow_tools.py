"""跨部門流程（Procurement / HR / Admin / Finance 待付款）純邏輯。

Eric 2026-12-30 定案：
- 入貨：申請 → 老闆批核 → PO → Supplier Invoice → 收貨部門
  (Admin/Procurement/Finance) 確認全部/部分 → 部分按實際數量計應付、
  差額等下批；真係冇貨就改單 (revised invoice / credit note)
  → 部門 Head 批核 → 老闆批核 → Finance「待付款」。
- 出貨同入貨分開：Sales 訂單帶入備貨/出貨通知。
- HR 入職：部門 Head 只睇自己部門、mark access right；HR 開權限；
  通知 Admin 到位日期安排 cleaning/stationery/training。
- Admin 合約：到期先提醒 Admin；續約或經 Procurement 拎 quotation；
  Admin review → 老闆 approval → Finance 找錢
  (即時 / milestone / monthly / 完工後)。
流程狀態由欄位自動推導，唔靠人手打，狀態一眼睇明。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r27"
import datetime

DEPARTMENTS = ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]
RECEIVING_DEPTS = ["Admin", "Procurement", "Finance"]
PAYMENT_TERMS = ["即時", "Milestone", "Monthly", "完工後"]

INBOUND_COLS = ["申請編號", "申請日期", "申請人", "申請部門", "供應商", "項目",
                "規格/備註", "數量", "單位", "單價", "貨幣", "申請金額",
                "老闆批核", "批核人/日期", "批核理由", "PO編號", "PO日期",
                "Supplier Invoice No.", "Invoice金額", "收貨部門", "收貨日期",
                "收貨數量", "收貨狀態", "應付金額", "差額待下批", "改單方式",
                "Revised/Credit Note No.", "部門Head批核",
                "部門Head批核人/日期", "老闆付款批核", "老闆付款批核人/日期",
                "付款方式", "付款到期/里程碑", "付款日期", "流程狀態", "備註"]
OUTBOUND_COLS = ["出貨編號", "Sales訂單/Invoice No.", "客戶", "項目", "數量",
                 "要求出貨日期", "備貨狀態", "出貨日期", "物流/送貨方式",
                 "流程狀態", "備註"]
ONBOARD_COLS = ["員工姓名", "部門", "職位", "到位日期", "部門Head",
                "Head通知狀態", "所需Access Right", "Head確認日期",
                "HR開權限狀態", "開權限日期", "Admin通知狀態",
                "Cleaning安排", "Stationery安排", "Training安排",
                "流程狀態", "備註"]
CONTRACT_COLS = ["合約編號", "事項/合約名稱", "供應商", "類別", "開始日",
                 "到期日", "負責人", "續約決定", "需要Quotation",
                 "Quotation供應商", "Quotation金額", "Quotation日期",
                 "Admin Review", "Admin Review人/日期",
                 "老闆Approval", "老闆Approval人/日期", "付款方式",
                 "付款到期/里程碑", "應付金額", "貨幣", "付款日期",
                 "流程狀態", "備註"]


def _row(row):
    return row if isinstance(row, dict) else {}


def _rows(rows):
    return [r for r in (rows or []) if isinstance(r, dict)] \
        if isinstance(rows, (list, tuple)) else []


def s(v):
    t = str(v if v is not None else "").strip()
    return "" if t in ("nan", "NaT", "None") else t


def num(v):
    try:
        return float(s(v).replace(",", "").replace("HK$", "") or 0)
    except (TypeError, ValueError):
        return 0.0


def fmt(v):
    return f"{v:,.2f}"


def today():
    return datetime.date.today().isoformat()


def parse_date(v):
    t = s(v)[:10]
    try:
        return datetime.date.fromisoformat(t)
    except ValueError:
        return None


# ---------- Procurement 入貨 ----------
def inbound_amounts(row):
    """回傳 (申請金額, 應付金額, 差額待下批)。
    部分收貨：應付 = 實際收貨數量 × 單價（冇單價就按 Invoice 金額比例）；
    差額 = Invoice 金額 − 應付，等下批到貨先付，唔使 supplier 改單。
    改單（revised invoice / credit note）後應付跟改單後 Invoice 金額。"""
    row = _row(row)
    qty, price = num(row.get("數量")), num(row.get("單價"))
    inv = num(row.get("Invoice金額"))
    applied = qty * price if qty and price else num(row.get("申請金額")) or inv
    recv = num(row.get("收貨數量"))
    revised = s(row.get("改單方式")) in ("Revised Invoice", "Credit Note")
    if revised and s(row.get("Revised/Credit Note No.")):
        payable, diff = inv, 0.0
    elif recv and qty and recv < qty:
        payable = recv * price if price else (inv * recv / qty if inv else 0.0)
        diff = max(inv - payable, 0.0) if inv else max(applied - payable, 0.0)
    elif s(row.get("收貨狀態")) == "全部收到" or (recv and qty and recv >= qty):
        payable, diff = (inv or applied), 0.0
    else:
        payable, diff = 0.0, 0.0
    return applied, payable, diff


def inbound_status(row):
    row = _row(row)
    if s(row.get("付款日期")):
        return "已付款"
    if s(row.get("老闆付款批核")) == "已批核":
        return "待付款（Finance）"
    if s(row.get("部門Head批核")) == "已批核":
        return "待老闆批核付款"
    if s(row.get("收貨狀態")) in ("全部收到", "部分收到"):
        if s(row.get("改單方式")) and not s(row.get("Revised/Credit Note No.")):
            return "待改單（Revised/Credit Note）"
        return "待部門Head批核"
    if s(row.get("Supplier Invoice No.")):
        return "待收貨確認"
    if s(row.get("PO編號")):
        return "待Supplier Invoice"
    if s(row.get("老闆批核")) == "已批核":
        return "待落PO"
    if s(row.get("老闆批核")) == "不批核":
        return "老闆不批核"
    return "待老闆批核"


def refresh_inbound(row):
    row = dict(_row(row))
    applied, payable, diff = inbound_amounts(row)
    if applied:
        row["申請金額"] = fmt(applied)
    row["應付金額"] = fmt(payable) if payable else ""
    row["差額待下批"] = fmt(diff) if diff else ""
    row["流程狀態"] = inbound_status(row)
    return row


# ---------- Procurement 出貨 ----------
def outbound_status(row):
    row = _row(row)
    if s(row.get("出貨日期")) or s(row.get("備貨狀態")) == "已出貨":
        return "已出貨"
    if s(row.get("備貨狀態")) == "備貨中":
        return "備貨中"
    return "待備貨"


# ---------- HR 入職 ----------
def onboard_status(row):
    row = _row(row)
    done = [s(row.get("所需Access Right")), s(row.get("HR開權限狀態")) == "已開",
            s(row.get("Cleaning安排")), s(row.get("Stationery安排")),
            s(row.get("Training安排"))]
    if all(done):
        return "入職安排完成"
    if not s(row.get("所需Access Right")):
        return "待部門Head確認Access Right"
    if s(row.get("HR開權限狀態")) != "已開":
        return "待HR開權限"
    return "待Admin安排（Cleaning/Stationery/Training）"


def onboard_alerts(rows, dept=None):
    """部門 Head alert：自己部門未 mark access right 嘅新員工。"""
    return [r for r in _rows(rows) if s(r.get("員工姓名"))
            and not s(r.get("所需Access Right"))
            and (dept is None or s(r.get("部門")) == dept)]


# ---------- Admin 合約 ----------
def contract_status(row, on=None):
    row = _row(row)
    if s(row.get("付款日期")):
        return "已付款"
    if s(row.get("老闆Approval")) == "已批核":
        return "待付款（Finance）"
    if s(row.get("Admin Review")) == "已Review":
        return "待老闆Approval"
    if s(row.get("需要Quotation")) == "是" and not s(row.get("Quotation金額")):
        return "待Procurement拎Quotation"
    if s(row.get("需要Quotation")) == "是" and s(row.get("Quotation金額")):
        return "待Admin Review Quotation"
    if s(row.get("續約決定")) == "續約":
        return "待Admin Review"
    if s(row.get("續約決定")) == "不續約":
        return "不續約"
    due = parse_date(row.get("到期日"))
    on = on if isinstance(on, datetime.date) else datetime.date.today()
    if due and due < on:
        return "已到期（待Admin決定）"
    if due and (due - on).days <= 30:
        return "30日內到期（提醒Admin）"
    return "生效中"


def contract_alerts(rows, on=None):
    on = on if isinstance(on, datetime.date) else datetime.date.today()
    out = []
    for r in _rows(rows):
        due = parse_date(r.get("到期日"))
        if due and (due - on).days <= 30 and s(r.get("續約決定")) not in ("續約", "不續約"):
            out.append(r)
    return out


# ---------- Finance 待付款（由入貨 + 合約自動彙集，唔使人手抄） ----------
def payable_rows(inbound, contracts):
    out = []
    for r in _rows(inbound):
        if inbound_status(r) == "待付款（Finance）":
            out.append({"來源": "Procurement入貨",
                        "編號": s(r.get("申請編號")) or s(r.get("PO編號")),
                        "對象": s(r.get("供應商")), "項目": s(r.get("項目")),
                        "單號": s(r.get("Supplier Invoice No.")),
                        "貨幣": s(r.get("貨幣")) or "HKD",
                        "應付金額": fmt(num(r.get("應付金額"))),
                        "付款方式": s(r.get("付款方式")) or "即時",
                        "付款到期/里程碑": s(r.get("付款到期/里程碑")),
                        "部門Head批核人/日期": s(r.get("部門Head批核人/日期")),
                        "老闆付款批核人/日期": s(r.get("老闆付款批核人/日期")),
                        "_tx": s(r.get("Transaction ID"))})
    for r in _rows(contracts):
        if contract_status(r) == "待付款（Finance）":
            out.append({"來源": "Admin合約",
                        "編號": s(r.get("合約編號")),
                        "對象": s(r.get("供應商")) or s(r.get("Quotation供應商")),
                        "項目": s(r.get("事項/合約名稱")), "單號": "",
                        "貨幣": s(r.get("貨幣")) or "HKD",
                        "應付金額": fmt(num(r.get("應付金額")) or num(r.get("Quotation金額"))),
                        "付款方式": s(r.get("付款方式")) or "即時",
                        "付款到期/里程碑": s(r.get("付款到期/里程碑")),
                        "Admin Review人/日期": s(r.get("Admin Review人/日期")),
                        "老闆Approval人/日期": s(r.get("老闆Approval人/日期")),
                        "_tx": s(r.get("Transaction ID"))})
    return out


# ---------- Alert 第一批 (2027-01-01 Eric 批准, 預設值可改) ----------
# 催辦間隔預設 3 日 (待處理超過就升級俾 Head/老闆), 差額待下批 30 日彙總,
# 合約提醒 90/60/30 日分級。站內 sidebar 為主, 唔寄電郵 (未決定)。
ALERT_ESCALATE_DAYS = 3
DIFF_AGING_DAYS = 30
CONTRACT_REMIND_DAYS = (90, 60, 30)


def _age_days(date_str, on):
    d = parse_date(date_str)
    return (on - d).days if d else None


def build_alerts(inbound, onboard, contracts, my_depts, admin=False,
                 email="", on=None):
    """回傳 alert groups: [{title, items:[{detail,dept,sub_key,sub_value,sheet,row}]}]
    只俾有權處理嘅人: 部門權限過濾, 申請人通知只俾申請人本人 (email 配對) 或 admin。"""
    on = on if isinstance(on, datetime.date) else datetime.date.today()
    inbound, onboard, contracts = _rows(inbound), _rows(onboard), _rows(contracts)
    my = {my_depts} if isinstance(my_depts, str) else set(my_depts or [])
    groups = []

    def add(title, items):
        if items:
            groups.append({"title": title, "items": items})

    def item(detail, dept, sub_key, sub_value, sheet, row):
        return {"detail": detail, "dept": dept, "sub_key": sub_key,
                "sub_value": sub_value, "sheet": sheet, "row": row}

    def esc(date_str):
        age = _age_days(date_str, on)
        return f"｜⚠已等 {age} 日，請跟進" if age is not None and age >= ALERT_ESCALATE_DAYS else ""

    # HR 入職: Head 標權限 (自己部門), HR 開權限, Admin 提早安排
    mine = [r for r in onboard_alerts(onboard) if s(r.get("部門")) in my]
    if mine and not admin:
        add(f"🔔 HR入職待確認 Access Right：{len(mine)} 位", [
            item(f"入職｜{s(r.get('員工姓名'))}（{s(r.get('部門'))} {s(r.get('職位'))}）"
                 f"｜到位 {s(r.get('到位日期')) or '未定'}{esc(r.get('到位日期'))}",
                 "HR", "hr_page", "入職流程", "HR入職", r) for r in mine])
    if "HR" in my or admin:
        hr_tasks = [r for r in onboard if onboard_status(r) == "待HR開權限"]
        add(f"🔔 待 HR 開權限：{len(hr_tasks)} 位", [
            item(f"開權限｜{s(r.get('員工姓名'))}（{s(r.get('部門'))}）"
                 f"｜所需 {s(r.get('所需Access Right'))}｜到位 {s(r.get('到位日期')) or '未定'}"
                 f"{esc(r.get('Head確認日期'))}",
                 "HR", "hr_page", "入職流程", "HR入職", r) for r in hr_tasks])
    if "Admin" in my or admin:
        # Admin 提早安排: 新員工一建立就通知, 唔等權限開完
        admin_tasks = [r for r in onboard if s(r.get("員工姓名"))
                       and onboard_status(r) != "入職安排完成"
                       and not (s(r.get("Cleaning安排")) and s(r.get("Stationery安排"))
                                and s(r.get("Training安排")))]
        add(f"🔔 新員工到位待 Admin 安排：{len(admin_tasks)} 位", [
            item(f"到位安排｜{s(r.get('員工姓名'))}（{s(r.get('部門'))} {s(r.get('職位'))}）"
                 f"｜到位 {s(r.get('到位日期')) or '未定'}",
                 "Admin", "admin_page", "新員工到位安排", "HR入職", r)
            for r in admin_tasks])
        # 合約分級提醒 90/60/30
        for days in CONTRACT_REMIND_DAYS:
            exp = []
            for r in contracts:
                due = parse_date(r.get("到期日"))
                if not due or s(r.get("續約決定")) in ("續約", "不續約"):
                    continue
                left = (due - on).days
                lo = 0 if days == 30 else (31 if days == 60 else 61)
                if lo <= left <= days or (days == 30 and left < 0):
                    exp.append(r)
            add(f"🔔 Admin合約 {days} 日內到期：{len(exp)} 張", [
                item(f"合約到期｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                     f"｜{s(r.get('供應商'))}｜到期 {s(r.get('到期日'))}",
                     "Admin", "admin_page", "合約管理", "Admin合約", r) for r in exp])
        # Quotation 拎到通知 Admin review
        qdone = [r for r in contracts if contract_status(r) == "待Admin Review Quotation"]
        add(f"🔔 Quotation 已拎到待 Admin Review：{len(qdone)} 項", [
            item(f"Quotation到｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                 f"｜{s(r.get('Quotation供應商'))}｜金額 {s(r.get('Quotation金額'))}"
                 f"{esc(r.get('Quotation日期'))}",
                 "Admin", "admin_page", "合約管理", "Admin合約", r) for r in qdone])
    if "Procurement" in my or admin:
        quotes = [r for r in contracts if contract_status(r) == "待Procurement拎Quotation"]
        add(f"🔔 合約 Quotation 待拎報價：{len(quotes)} 項", [
            item(f"Quotation｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                 f"｜{s(r.get('供應商'))}｜到期 {s(r.get('到期日')) or '未定'}",
                 "Procurement", "proc_page", "合約Quotation", "Admin合約", r)
            for r in quotes])
        # 差額待下批 aging
        diffs = []
        for r in inbound:
            _, _, diff = inbound_amounts(r)
            age = _age_days(r.get("收貨日期"), on)
            if diff and age is not None and age >= DIFF_AGING_DAYS:
                diffs.append((r, diff, age))
        add(f"🔔 差額待下批超過 {DIFF_AGING_DAYS} 日：{len(diffs)} 筆", [
            item(f"差額待下批｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
                 f"｜差額 {fmt(diff)}｜已等 {age} 日",
                 "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
            for r, diff, age in diffs])
    # 採購鏈中間兩站: 收貨部門確認, 部門 Head 批核
    recv = [r for r in inbound if inbound_status(r) == "待收貨確認"
            and (admin or (s(r.get("收貨部門")) or "Admin") in my)]
    add(f"🔔 待收貨確認：{len(recv)} 筆", [
        item(f"收貨確認｜{s(r.get('申請編號'))} {s(r.get('項目'))}｜{s(r.get('供應商'))}"
             f"｜Invoice {s(r.get('Supplier Invoice No.'))}｜收貨部門 {s(r.get('收貨部門')) or 'Admin'}"
             f"{esc(r.get('申請日期'))}",
             "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
        for r in recv])
    head = [r for r in inbound if inbound_status(r) == "待部門Head批核"
            and (admin or s(r.get("申請部門")) in my)]
    add(f"🔔 待部門 Head 批核：{len(head)} 筆", [
        item(f"Head批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
             f"｜申請部門 {s(r.get('申請部門'))}｜應付 {s(r.get('應付金額')) or '未定'}"
             f"{esc(r.get('收貨日期'))}",
             "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
        for r in head])
    # 申請人狀態通知: 批准 (待落PO) / 不批核 (附理由), 只俾申請人本人或 admin
    def _is_applicant(r):
        a = s(r.get("申請人")).lower()
        e = (email or "").lower()
        return bool(a and e and (a == e or a == e.split("@")[0]))
    notices = [r for r in inbound
               if inbound_status(r) in ("待落PO", "老闆不批核")
               and (admin or _is_applicant(r))]
    add(f"🔔 申請狀態通知：{len(notices)} 筆", [
        item((f"申請已批准｜{s(r.get('申請編號'))} {s(r.get('項目'))}｜下一步落 PO"
              if inbound_status(r) == "待落PO" else
              f"申請不批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
              f"｜理由：{s(r.get('批核理由')) or '未填寫'}"),
             "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
        for r in notices])
    if "Finance" in my or admin:
        pays = payable_rows(inbound, contracts)
        src = {s(r.get("Transaction ID")): r for r in inbound + contracts}
        add(f"🔔 Finance待付款：{len(pays)} 筆", [
            item(f"待付款（{p['來源']}）｜{p['編號']} {p['項目']}｜{p['對象']}"
                 f"｜{p['貨幣']} {p['應付金額']}｜{p['付款方式']}"
                 f"｜到期 {p['付款到期/里程碑'] or '—'}",
                 "Finance", "fin_page", "待付款", "Finance待付款",
                 src.get(p["_tx"], {"Transaction ID": p["_tx"]}))
            for p in pays])
    if admin:
        items = []
        for r in inbound:
            st = inbound_status(r)
            if st == "待老闆批核":
                items.append(item(
                    f"入貨申請批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
                    f"｜{s(r.get('供應商'))}｜申請人 {s(r.get('申請人')) or '—'}"
                    f"（{s(r.get('申請部門'))}）{esc(r.get('申請日期'))}",
                    "Procurement", "proc_page", "入貨流程", "Procurement入貨", r))
            elif st == "待老闆批核付款":
                items.append(item(
                    f"入貨付款批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
                    f"｜應付 {s(r.get('應付金額')) or '未定'}{esc(r.get('收貨日期'))}",
                    "Procurement", "proc_page", "入貨流程", "Procurement入貨", r))
        for r in contracts:
            if contract_status(r) == "待老闆Approval":
                items.append(item(
                    f"合約批核｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                    f"｜{s(r.get('供應商')) or s(r.get('Quotation供應商'))}",
                    "Admin", "admin_page", "合約管理", "Admin合約", r))
        add(f"🔔 待老闆批核：{len(items)} 筆（撳入去批核）", items)
    return groups


# ---- r26 供應商表欄位真源 ----
SUPPLIER_COLS = ["供應商", "項目", "報價", "採購單", "收貨狀態",
                 "交貨日期", "付款狀態"]
SUPPLIER_ALIASES = {"Supplier": "供應商", "供應商名稱": "供應商",
                    "Item": "項目", "項目名稱": "項目", "Quote": "報價",
                    "報價金額": "報價", "PO No.": "採購單",
                    "採購單編號": "採購單", "收貨": "收貨狀態",
                    "Delivery Date": "交貨日期",
                    "Payment Status": "付款狀態"}


def normalize_supplier_columns(columns):
    """供應商欄別名 -> 標準欄, 再補齊可見欄。刪除欄下拉同顯示表
    用同一結果, 唔會下拉得「項目」但畫面見到成排欄。"""
    out = []
    for c in columns or []:
        name = SUPPLIER_ALIASES.get(str(c), str(c))
        if name not in out:
            out.append(name)
    for c in SUPPLIER_COLS:
        if c not in out:
            out.append(c)
    return out


def delete_column_options(columns, dept, visible_cols=None,
                          managed_cols=()):
    """刪除欄下拉選項 = 畫面可見欄 (供應商先正規化別名)。"""
    cols = list(columns or [])
    if dept == "Procurement":
        cols = normalize_supplier_columns(cols)
        visible = list(visible_cols or SUPPLIER_COLS)
        return [c for c in visible if c in cols
                and c not in set(managed_cols or ())]
    return [c for c in cols if c not in set(managed_cols or ())]
