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
import datetime

DEPARTMENTS = ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]
RECEIVING_DEPTS = ["Admin", "Procurement", "Finance"]
PAYMENT_TERMS = ["即時", "Milestone", "Monthly", "完工後"]

INBOUND_COLS = ["申請編號", "申請日期", "申請人", "申請部門", "供應商", "項目",
                "規格/備註", "數量", "單位", "單價", "貨幣", "申請金額",
                "老闆批核", "批核人/日期", "PO編號", "PO日期",
                "Supplier Invoice No.", "Invoice金額", "收貨部門", "收貨日期",
                "收貨數量", "收貨狀態", "應付金額", "差額待下批", "改單方式",
                "Revised/Credit Note No.", "部門Head批核", "老闆付款批核",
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
                 "Admin Review", "老闆Approval", "付款方式",
                 "付款到期/里程碑", "應付金額", "貨幣", "付款日期",
                 "流程狀態", "備註"]


def s(v):
    t = str(v if v is not None else "").strip()
    return "" if t in ("nan", "NaT", "None") else t


def num(v):
    try:
        return float(s(v).replace(",", "").replace("HK$", "") or 0)
    except ValueError:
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
    applied, payable, diff = inbound_amounts(row)
    if applied:
        row["申請金額"] = fmt(applied)
    row["應付金額"] = fmt(payable) if payable else ""
    row["差額待下批"] = fmt(diff) if diff else ""
    row["流程狀態"] = inbound_status(row)
    return row


# ---------- Procurement 出貨 ----------
def outbound_status(row):
    if s(row.get("出貨日期")) or s(row.get("備貨狀態")) == "已出貨":
        return "已出貨"
    if s(row.get("備貨狀態")) == "備貨中":
        return "備貨中"
    return "待備貨"


# ---------- HR 入職 ----------
def onboard_status(row):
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
    return [r for r in rows if s(r.get("員工姓名"))
            and not s(r.get("所需Access Right"))
            and (dept is None or s(r.get("部門")) == dept)]


# ---------- Admin 合約 ----------
def contract_status(row, on=None):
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
    on = on or datetime.date.today()
    if due and due < on:
        return "已到期（待Admin決定）"
    if due and (due - on).days <= 30:
        return "30日內到期（提醒Admin）"
    return "生效中"


def contract_alerts(rows, on=None):
    on = on or datetime.date.today()
    out = []
    for r in rows:
        due = parse_date(r.get("到期日"))
        if due and (due - on).days <= 30 and s(r.get("續約決定")) not in ("續約", "不續約"):
            out.append(r)
    return out


# ---------- Finance 待付款（由入貨 + 合約自動彙集，唔使人手抄） ----------
def payable_rows(inbound, contracts):
    out = []
    for r in inbound:
        if inbound_status(r) == "待付款（Finance）":
            out.append({"來源": "Procurement入貨",
                        "編號": s(r.get("申請編號")) or s(r.get("PO編號")),
                        "對象": s(r.get("供應商")), "項目": s(r.get("項目")),
                        "單號": s(r.get("Supplier Invoice No.")),
                        "貨幣": s(r.get("貨幣")) or "HKD",
                        "應付金額": fmt(num(r.get("應付金額"))),
                        "付款方式": s(r.get("付款方式")) or "即時",
                        "付款到期/里程碑": s(r.get("付款到期/里程碑")),
                        "_tx": s(r.get("Transaction ID"))})
    for r in contracts:
        if contract_status(r) == "待付款（Finance）":
            out.append({"來源": "Admin合約",
                        "編號": s(r.get("合約編號")),
                        "對象": s(r.get("供應商")) or s(r.get("Quotation供應商")),
                        "項目": s(r.get("事項/合約名稱")), "單號": "",
                        "貨幣": s(r.get("貨幣")) or "HKD",
                        "應付金額": fmt(num(r.get("應付金額")) or num(r.get("Quotation金額"))),
                        "付款方式": s(r.get("付款方式")) or "即時",
                        "付款到期/里程碑": s(r.get("付款到期/里程碑")),
                        "_tx": s(r.get("Transaction ID"))})
    return out
