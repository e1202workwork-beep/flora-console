"""做賬: 科目表、自動分錄、總賬、試算表、損益表、資產負債表。
純函數, 唔改 Sales / Finance 原有資料; 金額一律 float, 借貸必須平衡。"""
import math
import re

# (編號, 名稱, 類別) 類別: 資產 / 負債 / 權益 / 收入 / 開支
DEFAULT_CHART = [
    ("1000", "銀行存款", "資產"), ("1010", "現金", "資產"),
    ("1100", "應收賬款", "資產"), ("1200", "存貨", "資產"),
    ("2000", "應付賬款", "負債"), ("2100", "應付薪金及強積金", "負債"),
    ("3000", "股本", "權益"), ("3100", "保留盈利", "權益"),
    ("4000", "銷售收入", "收入"), ("4100", "項目收入", "收入"),
    ("4200", "其他收入", "收入"),
    ("5000", "採購及製作成本", "開支"), ("5100", "薪金", "開支"),
    ("5110", "強積金", "開支"), ("5200", "租金", "開支"),
    ("5300", "交通及膳食", "開支"), ("5400", "住宿及應酬", "開支"),
    ("5500", "資訊科技及通訊", "開支"), ("5600", "辦公室及醫療", "開支"),
    ("5700", "銀行收費及利息", "開支"), ("5800", "參展及項目開支", "開支"),
    ("5900", "雜項開支", "開支"),
]
ACCOUNT_TYPE = {name: typ for _, name, typ in DEFAULT_CHART}

BANK_COLS = ["Bank Saving HKD", "Bank Current HKD", "Bank Saving/Current USD",
             "Bank Saving/Current RMB", "Bank Saving/Current JPY",
             "Bank Saving/Current AUD", "Bank Saving/Current GBP",
             "Bank Saving/Current CAD", "Bank Saving/Current EUR", "Bank Time USD"]
CASH_COLS = ["Cash HKD", "Cash RMB"]
EXPENSE_MAP = {
    "Accomodation": "住宿及應酬", "Meal": "交通及膳食",
    "Transportation": "交通及膳食", "Entertainment (incl. gifts)": "住宿及應酬",
    "IT / Tel / Comm": "資訊科技及通訊", "Office Equipment": "辦公室及醫療",
    "Rent": "租金", "Medical": "辦公室及醫療",
    "Bank charge / interest": "銀行收費及利息", "salary": "薪金",
    "MPF": "強積金", "Mis": "雜項開支", "Production": "採購及製作成本",
    "Expenses - participation fee": "參展及項目開支",
    "Expenses - temp staff": "參展及項目開支",
    "Expenses - Accomodation": "參展及項目開支",
    "Expenses - Meal": "參展及項目開支",
    "Expenses - Transport": "參展及項目開支",
    "Expenses - Telecom": "參展及項目開支",
    "Expenses - Gifts": "參展及項目開支",
    "Expenses - Others": "參展及項目開支",
}
JOURNAL_COLS = ["日期", "分錄編號", "科目", "借方", "貸方", "摘要", "來源", "參考"]


def num(v):
    try:
        x = float(str(v if v is not None else "").replace(",", "").replace("HK$", "").strip() or 0)
    except Exception:
        return 0.0
    return x if math.isfinite(x) else 0.0


def clean(v):
    s = str(v or "").strip()
    return "" if s in ("nan", "NaT", "None") else s


def _date(*vals):
    for v in vals:
        s = clean(v)
        m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


def _entry(rows, date, ref, debit_acct, credit_acct, amount, memo, source):
    amount = round(float(amount or 0), 2)
    if amount <= 0 or debit_acct == credit_acct:
        return
    rows.append({"日期": date, "分錄編號": ref, "科目": debit_acct,
                 "借方": amount, "貸方": 0.0, "摘要": memo, "來源": source, "參考": ref})
    rows.append({"日期": date, "分錄編號": ref, "科目": credit_acct,
                 "借方": 0.0, "貸方": amount, "摘要": memo, "來源": source, "參考": ref})


def journals_from_orders(order_dfs):
    """訂單出 invoice: 借應收 / 貸銷售; 已付: 借銀行 / 貸應收。"""
    rows = []
    for dept, df in (order_dfs or {}).items():
        if df is None or not len(df):
            continue
        for _, r in df.iterrows():
            inv = clean(r.get("Invoice No.")) or clean(r.get("INV NO."))
            cust = clean(r.get("Customer")) or clean(r.get("客戶"))
            amt = num(r.get("Amt")) or num(r.get("總額(自動)")) or num(r.get("總額（自動）"))
            if amt <= 0:
                amt = num(r.get("Unit Price")) * (num(r.get("Qty")) or 1)
            if amt <= 0 or not (inv or cust):
                continue
            date = _date(r.get("Invoice Date"), r.get("Date of INV"), r.get("訂購日期"))
            ref = inv or cust
            _entry(rows, date, ref, "應收賬款", "銷售收入", amt,
                   f"銷售 {cust} {inv}".strip(), "Sales訂單")
            paid_amt = num(r.get("Paid Amount")) or num(r.get("付款金額"))
            is_paid = bool(clean(r.get("Paid date")) or clean(r.get("付款日期"))) or \
                clean(r.get("Paid")) in ("已付", "Paid", "Y") or \
                clean(r.get("Status")) in ("已付", "Paid")
            if is_paid:
                pdate = _date(r.get("Paid date"), r.get("付款日期")) or date
                _entry(rows, pdate, ref, "銀行存款", "應收賬款",
                       paid_amt or amt, f"收款 {cust} {inv}".strip(), "Sales已付")
    return rows


def journals_from_finance(df):
    """Finance 報表行: 開支欄借開支/貸銀行; 銀行入賬(非已配對 invoice)借銀行/貸其他收入;
    銀行出賬而冇開支欄: 借雜項或採購/貸銀行。已配對 invoice 嘅收款唔重複入賬。"""
    rows = []
    if df is None or not len(df):
        return rows
    months = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
              "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
    for _, r in df.iterrows():
        yy, mm, dd = num(r.get("yy")), clean(r.get("mm")), num(r.get("dd"))
        mmn = months.get(mm[:3], int(num(mm)) if num(mm) else 0)
        date = f"{int(yy):04d}-{mmn:02d}-{int(dd):02d}" if yy and mmn and dd else ""
        ref = clean(r.get("invoice no.")) or clean(r.get("supplier invoice no.")) or \
            clean(r.get("description")) or clean(r.get("company name")) or "Finance"
        memo = " ".join(x for x in [clean(r.get("company name")),
                                    clean(r.get("description")),
                                    clean(r.get("Project Name"))] if x)
        expenses = [(acct, num(r.get(col))) for col, acct in EXPENSE_MAP.items()
                    if num(r.get(col)) > 0]
        for acct, amt in expenses:
            _entry(rows, date, ref, acct, "銀行存款", amt, memo or acct, "Finance報表")
        bank_in = sum(num(r.get(c)) for c in BANK_COLS + CASH_COLS if num(r.get(c)) > 0)
        bank_out = -sum(num(r.get(c)) for c in BANK_COLS + CASH_COLS if num(r.get(c)) < 0)
        if bank_in > 0 and not clean(r.get("invoice no.")):
            acct = "項目收入" if clean(r.get("Project Name")) else "其他收入"
            _entry(rows, date, ref, "銀行存款", acct, bank_in, memo or "銀行入賬", "Finance報表")
        if bank_out > 0 and not expenses:
            acct = "採購及製作成本" if clean(r.get("supplier invoice no.")) else "雜項開支"
            _entry(rows, date, ref, acct, "銀行存款", bank_out, memo or "銀行出賬", "Finance報表")
    return rows


def manual_journal(date, debit_acct, credit_acct, amount, memo):
    """手動分錄; 借貸科目唔同、金額>0 先成立, 回傳 (rows, error)。"""
    amount = round(num(amount), 2)
    if amount <= 0:
        return [], "金額要大過 0"
    if not debit_acct or not credit_acct:
        return [], "請揀借方同貸方科目"
    if debit_acct == credit_acct:
        return [], "借方同貸方科目唔可以相同"
    rows = []
    _entry(rows, clean(date), "手動", debit_acct, credit_acct, amount,
           clean(memo) or "手動分錄", "手動")
    return rows, ""


def validate_journals(rows):
    """每組分錄(日期+編號+摘要+來源)借貸平衡; 回傳 (ok, total_debit, total_credit)。"""
    td = round(sum(num(r.get("借方")) for r in rows), 2)
    tc = round(sum(num(r.get("貸方")) for r in rows), 2)
    return abs(td - tc) < 0.005, td, tc


def ledger(rows, chart=None):
    types = dict(ACCOUNT_TYPE)
    for c in chart or []:
        types[clean(c.get("科目名稱"))] = clean(c.get("類別")) or types.get(clean(c.get("科目名稱")), "開支")
    agg = {}
    for r in rows:
        a = agg.setdefault(clean(r.get("科目")), {"科目": clean(r.get("科目")),
                           "類別": types.get(clean(r.get("科目")), "開支"),
                           "借方": 0.0, "貸方": 0.0})
        a["借方"] += num(r.get("借方")); a["貸方"] += num(r.get("貸方"))
    out = []
    for a in agg.values():
        a["借方"], a["貸方"] = round(a["借方"], 2), round(a["貸方"], 2)
        a["餘額"] = round(a["借方"] - a["貸方"], 2)
        out.append(a)
    order = {"資產": 0, "負債": 1, "權益": 2, "收入": 3, "開支": 4}
    return sorted(out, key=lambda x: (order.get(x["類別"], 9), x["科目"]))


def trial_balance(rows, chart=None):
    led = ledger(rows, chart)
    return led, round(sum(x["借方"] for x in led), 2), round(sum(x["貸方"] for x in led), 2)


def profit_and_loss(rows, chart=None):
    led = ledger(rows, chart)
    income = [x for x in led if x["類別"] == "收入"]
    expense = [x for x in led if x["類別"] == "開支"]
    total_inc = round(sum(x["貸方"] - x["借方"] for x in income), 2)
    total_exp = round(sum(x["借方"] - x["貸方"] for x in expense), 2)
    return income, expense, total_inc, total_exp, round(total_inc - total_exp, 2)


def balance_sheet(rows, chart=None):
    led = ledger(rows, chart)
    assets = [x for x in led if x["類別"] == "資產"]
    liab = [x for x in led if x["類別"] == "負債"]
    equity = [x for x in led if x["類別"] == "權益"]
    _, _, _, _, profit = profit_and_loss(rows, chart)
    total_assets = round(sum(x["借方"] - x["貸方"] for x in assets), 2)
    total_liab = round(sum(x["貸方"] - x["借方"] for x in liab), 2)
    total_equity = round(sum(x["貸方"] - x["借方"] for x in equity) + profit, 2)
    return assets, liab, equity, profit, total_assets, total_liab, total_equity
