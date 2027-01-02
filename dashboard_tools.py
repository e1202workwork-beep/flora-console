"""總覽預設儀表板 (市面 SME ERP/會計常用 widget) 純邏輯。

KPI 卡、近12月趨勢、應收賬齡、Top 客戶、逾期清單、支出分類、
現金流、待辦提醒。全部由現有 CSV 表直接計, 唔經 AI。
定義（同查詢 aggregate_tools 一致）: 開單=發票總額按發票日期;
收入/已收款=每筆收款按收款日期; 支出=Finance 開支欄按報表日期;
逾期=未付清且過付款到期日（到期日欄有真日期用真日期，
條款如「30日」按開單+30日，冇填都按開單+30日）;
收款率=累計已收÷累計開單（全期，唔係本月）。
訂單金額: Amt/總額（全形半形括號都認），空白就數量×單價，
唔好列表/報表出 0 但剩餘金額又有數。
"""

MODULE_VERSION = "2027.01.03-r28"
REPORT_BASIS = ("口徑：開單按發票日期計發票總額；已收款按每筆收款日期；"
                "支出按 Finance 報表日期；收款率係累計已收÷累計開單；"
                "逾期係未付清且過付款到期日（冇到期日按開單＋30日）。")
import datetime
import re
from collections import defaultdict

from pivot_tools import num, _s

EXPENSE_COLS = {
    "Accomodation": "住宿", "Meal": "膳食", "Transportation": "交通",
    "Entertainment (incl. gifts)": "應酬（包括禮品）",
    "IT / Tel / Comm": "資訊科技／電話／通訊",
    "Office Equipment": "辦公室設備", "Rent": "租金", "Medical": "醫療",
    "Bank charge / interest": "銀行收費／利息", "salary": "薪金",
    "MPF": "強積金", "Mis": "雜項",
    "Expenses - participation fee": "項目－參展費",
    "Expenses - temp staff": "項目－臨時員工",
    "Expenses - Accomodation": "項目－住宿", "Expenses - Meal": "項目－膳食",
    "Expenses - Transport": "項目－交通", "Expenses - Telecom": "項目－電訊",
    "Expenses - Gifts": "項目－禮品", "Expenses - Others": "項目－其他",
    "Production": "製作",
}
_DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def _date(v):
    txt = _s(v)
    m = _DATE.match(txt)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)),
                                 int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", txt)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        # 畫面斜線日期月/日/年; 首段>12 先係日/月/年
        mo, d = (a, b) if a <= 12 else (b, a)
        try:
            return datetime.date(y, mo, d)
        except ValueError:
            return None
    return None


def _rows(df):
    if df is None or not len(df):
        return []
    return df.to_dict("records")


def _order_amount(row):
    """訂單金額統一口徑: Amt/總額(全形半形)/金額/Total，
    空白或 0 就數量×單價（同做賬 journals_from_orders 一致）。"""
    from payment_tools import order_amount
    amt = order_amount(row)
    if not amt:
        amt = round(num(row.get("Unit Price")) *
                    (num(row.get("Qty")) or num(row.get("數量")) or 1), 2)
    return amt


def _due_date(row, inv):
    """付款到期日: 欄位有真日期用真日期；條款「30日」/「Net 30」
    按開單+日數；冇填按開單+30日。"""
    for col in ("Payment due", "到期日", "付款到期日", "付款到期", "Due Date"):
        d = _date(row.get(col))
        if d:
            return d
    if not inv:
        return None
    terms = _s(row.get("Payment due")) or _s(row.get("付款到期"))
    m = re.search(r"(\d+)\s*(?:日|days?|天)", terms, flags=re.I) \
        or re.search(r"net\s*(\d+)", terms, flags=re.I)
    return inv + datetime.timedelta(days=int(m.group(1)) if m else 30)


def normalize_orders(sales_df, casket_df, receipts_df=None):
    """統一訂單清單: 客戶/單號/開單日/金額/狀態/付款日/已收/到期日。"""
    from payment_tools import payment_state, receipts_by_invoice
    rmap = receipts_by_invoice(_rows(receipts_df))
    out = []
    for r in _rows(sales_df):
        amt = _order_amount(r)
        _st = payment_state({**r, "Amt": amt}, rmap)
        inv = _date(r.get("Invoice Date"))
        out.append({"客戶": _s(r.get("Customer")), "單號": _s(r.get("Invoice No.")),
                    "開單日": inv, "金額": amt,
                    "狀態": _st["status"], "付款日": _date(_st["latest_date"]),
                    "已收": _st["paid"], "剩餘": _st["remaining"],
                    "收款明細": _st["receipts"], "到期日": _due_date(r, inv),
                    "貨幣": _s(r.get("Currency")) or "HKD"})
    for r in _rows(casket_df):
        inv = _date(r.get("Date of INV")) or _date(r.get("訂購日期"))
        amt = _order_amount(r)
        _st = payment_state({**r, "Amt": amt}, rmap)
        status = _st["status"]
        out.append({"客戶": _s(r.get("客戶")), "單號": _s(r.get("INV NO.")),
                    "開單日": inv, "金額": amt, "狀態": status,
                    "付款日": _date(_st["latest_date"]) or (inv if status == "已付" else None),
                    "已收": _st["paid"], "剩餘": _st["remaining"],
                    "收款明細": _st["receipts"],
                    "到期日": _due_date(r, inv),
                    "貨幣": "HKD"})
    return [o for o in out if o["單號"] or o["金額"]]


def _month_key(d):
    return f"{d.year}-{d.month:02d}"


def _last_months(today, n=12):
    y, m = today.year, today.month
    keys = []
    for i in range(n - 1, -1, -1):
        mm, yy = m - i, y
        while mm <= 0:
            mm += 12
            yy -= 1
        keys.append(f"{yy}-{mm:02d}")
    return keys


def finance_expenses(finance_df):
    """回傳 [(日期, 分類, 金額)]，金額取絕對值。"""
    out = []
    for r in _rows(finance_df):
        try:
            d = datetime.date(int(num(r.get("yy"))), int(num(r.get("mm"))),
                              int(num(r.get("dd"))) or 1)
        except (ValueError, OverflowError):
            d = None
        for col, label in EXPENSE_COLS.items():
            v = num(r.get(col)) if col in (finance_df.columns if finance_df is not None else []) else 0
            if v:
                out.append((d, label, abs(v)))
    return out


def build_dashboard(tables, today=None):
    """tables: {表名: DataFrame}，只傳有權限嘅表。回傳 dict 俾 UI 顯示。"""
    today = today or datetime.date.today()
    orders = normalize_orders(tables.get("Sales"), tables.get("Sales棺材"), tables.get("收款紀錄"))
    expenses = finance_expenses(tables.get("Finance"))
    cur, prev = _month_key(today), _last_months(today, 2)[0]
    invoiced_cur = sum(o["金額"] for o in orders if o["開單日"] and _month_key(o["開單日"]) == cur)
    invoiced_prev = sum(o["金額"] for o in orders if o["開單日"] and _month_key(o["開單日"]) == prev)
    def _rec_in(mk):
        total = 0.0
        for o in orders:
            for rec in o.get("收款明細") or []:
                d = _date(rec["date"]) or o["開單日"]
                if d and _month_key(d) == mk:
                    total += rec["amount"]
        return total
    received_cur = _rec_in(cur)
    received_prev = _rec_in(prev)
    expense_cur = sum(v for d, _, v in expenses if d and _month_key(d) == cur)
    expense_prev = sum(v for d, _, v in expenses if d and _month_key(d) == prev)
    unpaid = [o for o in orders if o.get("剩餘", 0) > 0]
    overdue = [o for o in unpaid if o["到期日"] and o["到期日"] < today]
    total_invoiced = sum(o["金額"] for o in orders)
    total_received = sum(o["已收"] for o in orders)

    def pct(a, b):
        return ((a - b) / b * 100) if b else None

    # 待付款 (入貨+合約批核完)
    payables, payable_total = [], 0.0
    try:
        from workflow_tools import payable_rows
        payables = payable_rows(_rows(tables.get("Procurement入貨")),
                                _rows(tables.get("Admin合約")))
        payable_total = sum(num(p["應付金額"]) for p in payables)
    except Exception:
        pass

    kpis = [
        ("本月開單", invoiced_cur, pct(invoiced_cur, invoiced_prev), "HK$"),
        ("本月已收款", received_cur, pct(received_cur, received_prev), "HK$"),
        ("本月支出", expense_cur, pct(expense_cur, expense_prev), "HK$"),
        ("本月淨現金流", received_cur - expense_cur, None, "HK$"),
        ("未收款", sum(o["剩餘"] for o in unpaid), None, "HK$"),
        ("逾期金額", sum(o["剩餘"] for o in overdue), None, "HK$"),
        ("待付款", payable_total, None, "HK$"),
        ("收款率（累計）", (total_received / total_invoiced * 100 if total_invoiced else 0), None, "%"),
    ]

    # 近12月趨勢: 開單 / 已收款 / 支出 / 淨現金流
    months = _last_months(today, 12)
    trend = []
    for mk in months:
        inv = sum(o["金額"] for o in orders if o["開單日"] and _month_key(o["開單日"]) == mk)
        rec = _rec_in(mk)
        exp = sum(v for d, _, v in expenses if d and _month_key(d) == mk)
        trend.append({"月份": mk, "開單": round(inv, 2), "已收款": round(rec, 2),
                      "支出": round(exp, 2), "淨現金流": round(rec - exp, 2)})

    # 應收賬齡
    buckets = [("未到期", 0, 0.0), ("逾期 1–30 日", 0, 0.0), ("逾期 31–60 日", 0, 0.0),
               ("逾期 61–90 日", 0, 0.0), ("逾期 90 日以上", 0, 0.0)]
    aging = [[b[0], 0, 0.0] for b in buckets]
    for o in unpaid:
        days = (today - o["到期日"]).days if o["到期日"] else 0
        i = 0 if days <= 0 else 1 if days <= 30 else 2 if days <= 60 else 3 if days <= 90 else 4
        aging[i][1] += 1
        aging[i][2] += o["剩餘"]
    aging_rows = [{"賬齡": a[0], "張數": a[1], "金額": round(a[2], 2)} for a in aging]

    # Top 客戶 (開單 + 未收)
    cust = defaultdict(lambda: [0.0, 0.0, 0])
    for o in orders:
        c = cust[o["客戶"] or "（未填客戶）"]
        c[0] += o["金額"]
        c[2] += 1
        c[1] += o.get("剩餘", 0)
    top_customers = [{"客戶": k, "開單總額": round(v[0], 2), "未收款": round(v[1], 2),
                      "訂單數": v[2]}
                     for k, v in sorted(cust.items(), key=lambda x: -x[1][0])[:10]]

    overdue_rows = [{"客戶": o["客戶"], "單號": o["單號"],
                     "開單日": o["開單日"].isoformat() if o["開單日"] else "",
                     "到期日": o["到期日"].isoformat() if o["到期日"] else "",
                     "逾期日數": (today - o["到期日"]).days if o["到期日"] else 0,
                     "金額": round(o["剩餘"], 2), "已收": round(o["已收"],2), "總額": round(o["金額"],2), "狀態": o["狀態"]}
                    for o in sorted(overdue, key=lambda x: -x["剩餘"])[:15]]

    # 支出分類 (近12個月)
    cutoff = today - datetime.timedelta(days=365)
    exp_cat = defaultdict(float)
    for d, label, v in expenses:
        if d is None or d >= cutoff:
            exp_cat[label] += v
    expense_rows = [{"分類": k, "金額": round(v, 2)}
                    for k, v in sorted(exp_cat.items(), key=lambda x: -x[1])]

    # 訂單狀態分佈
    status = defaultdict(lambda: [0, 0.0])
    for o in orders:
        s = status[o["狀態"] or "（未填）"]
        s[0] += 1
        s[1] += o["金額"]
    status_rows = [{"狀態": k, "張數": v[0], "金額": round(v[1], 2)}
                   for k, v in sorted(status.items(), key=lambda x: -x[1][1])]

    # 待辦提醒
    alerts = []
    pending = _rows(tables.get("待確認收款"))
    # 空白行 (只有 No./Transaction ID) 唔係待確認收款, 唔好計入筆數
    pending = [r for r in pending if _s(r.get("狀態")) in ("待確認", "")
               and any(_s(r.get(c)) for c in ("客戶", "單號", "金額", "日期"))]
    if pending:
        alerts.append(f"待確認收款 {len(pending)} 筆，合共 HK${sum(num(r.get('金額')) for r in pending):,.0f}")
    if overdue:
        alerts.append(f"逾期發票 {len(overdue)} 張，剩餘合共 HK${sum(o['剩餘'] for o in overdue):,.0f}，要跟進追數")
    if payables:
        alerts.append(f"待付款 {len(payables)} 筆，合共 HK${payable_total:,.0f}")
    try:
        from workflow_tools import (contract_alerts, inbound_status,
                                    onboard_status, outbound_status)
        expiring = contract_alerts(_rows(tables.get("Admin合約")), today)
        if expiring:
            alerts.append(f"Admin 合約 {len(expiring)} 張 30 日內到期／已到期，待決定續約")
        inbound = [r for r in _rows(tables.get("Procurement入貨"))
                   if inbound_status(r) not in ("已付款", "待付款（Finance）", "老闆不批核")
                   and _s(r.get("申請編號"))]
        if inbound:
            alerts.append(f"採購入貨 {len(inbound)} 筆流程未完成（批核／收貨中）")
        outbound = [r for r in _rows(tables.get("Procurement出貨"))
                    if outbound_status(r) != "已出貨" and _s(r.get("出貨編號"))]
        if outbound:
            alerts.append(f"採購出貨 {len(outbound)} 筆待備貨／備貨中")
        onboard = [r for r in _rows(tables.get("HR入職"))
                   if onboard_status(r) != "入職安排完成" and _s(r.get("員工姓名"))]
        if onboard:
            alerts.append(f"HR 入職 {len(onboard)} 位安排未完成")
    except Exception:
        pass

    recent = [{"客戶": o["客戶"], "單號": o["單號"],
               "開單日": o["開單日"].isoformat() if o["開單日"] else "",
               "金額": round(o["金額"], 2), "狀態": o["狀態"]}
              for o in sorted([o for o in orders if o["開單日"]],
                              key=lambda x: x["開單日"], reverse=True)[:10]]

    return {"basis": REPORT_BASIS,
            "kpis": kpis, "trend": trend, "aging": aging_rows,
            "top_customers": top_customers, "overdue": overdue_rows,
            "expenses": expense_rows, "status": status_rows,
            "alerts": alerts, "recent": recent, "payables": payables,
            "order_count": len(orders), "customer_count": len(cust),
            "avg_order": (total_invoiced / len(orders) if orders else 0)}


_DEMO_MARK = re.compile(r"DEMO[-_]|示範|demo\d*@example\.com|\bdemo\b", re.I)
_TEST_MARK = re.compile(r"^(TEST|DEMO)[-_]", re.I)
_PLACEHOLDER = {"不存在有限公司", "不存在公司", "假公司", "測試公司"}

def is_test_row(row):
    """TEST 合成行 (清理/排除用): 單號/客戶/名稱欄 TEST- 開頭。"""
    for col in ("Invoice No.", "INV NO.", "單號", "Customer", "客戶",
                "客戶名稱", "供應商", "申請編號", "員工姓名"):
        v = _s((row or {}).get(col))
        if v and (_TEST_MARK.match(v) or v in _PLACEHOLDER):
            return True
    return False

def is_demo_row(row):
    """DEMO/示範/TEST 合成行: 預設唔計入總覽/查詢總額。
    明確開 toggle/問 TEST 先顯示, 清理先搵得返。"""
    return is_test_row(row) or any(
        _DEMO_MARK.search(_s(v)) for v in (row or {}).values())

def filter_demo_tables(tables, include_demo=False):
    """總覽預設剔走 DEMO/示範行, 開 toggle 先計; 回 (tables, 剔走行數)。"""
    if include_demo:
        return dict(tables or {}), 0
    out, excluded = {}, 0
    for name, df in (tables or {}).items():
        if df is None or not len(df):
            out[name]=df; continue
        keep=[not is_demo_row(r) for r in df.to_dict("records")]
        excluded += keep.count(False)
        out[name]=df[keep].reset_index(drop=True) if hasattr(df,"iloc") else df
    return out, excluded


def wants_demo_query(question):
    return bool(re.search(r"\b(DEMO|TEST)\b|示範|示范",
                          str(question or ""), re.I))


def filter_demo_records(tables, include_demo=False):
    """查詢用 records 版: 預設剔 DEMO/示範行同總覽一致。"""
    if include_demo:
        return dict(tables or {}), 0
    out, excluded = {}, 0
    for name, rows in (tables or {}).items():
        kept = [r for r in (rows or []) if not is_demo_row(r)]
        excluded += len(rows or []) - len(kept)
        out[name] = kept
    return out, excluded
