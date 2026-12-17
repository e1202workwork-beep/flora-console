"""Finance 工作台計算: 收款追蹤、出糧、balance sheet、bank statement 對欄。
純 pandas, 唔靠 Streamlit, 可以獨立測試。"""
import pandas as pd

FINANCE_COLS = ["日期", "項目", "收入", "支出", "Invoice", "收款狀態", "到期日", "備註"]


def receivables(orders, today=None):
    df = orders.copy()
    df["金額"] = pd.to_numeric(df["金額"], errors="coerce").fillna(0)
    df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
    today = pd.Timestamp.today().normalize() if today is None else pd.Timestamp(today).normalize()
    df["已過日數"] = (today - df["日期"]).dt.days
    df["收款狀態"] = df["狀態"].apply(
        lambda x: "已收" if str(x) in ("已確認", "已收款", "已完成") else "未收")
    return df


def payroll(rows):
    p = rows.copy()
    for c in ["基本薪金", "Bonus", "Commission", "Special allowance", "扣減"]:
        if c not in p:
            p[c] = 0
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0)
    p["總收入"] = p[["基本薪金", "Bonus", "Commission", "Special allowance"]].sum(axis=1)
    p["僱員MPF"] = p["總收入"].apply(lambda x: 0 if x < 7100 else min(x * 0.05, 1500))
    p["僱主MPF"] = p["總收入"].apply(lambda x: min(x * 0.05, 1500))
    p["實收"] = p["總收入"] - p["扣減"] - p["僱員MPF"]
    return p


def balance_summary(finance, start=None, end=None):
    """由 Finance 表 (日期/收入/支出) 計期間收入、支出、結餘; 回傳 (明細, 摘要 dict)。"""
    df = finance.copy()
    for c in FINANCE_COLS:
        if c not in df:
            df[c] = ""
    df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
    for c in ["收入", "支出"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
    if start is not None:
        df = df[df["日期"] >= pd.Timestamp(start)]
    if end is not None:
        df = df[df["日期"] <= pd.Timestamp(end)]
    income = float(df["收入"].sum())
    expense = float(df["支出"].sum())
    return df, {"收入": income, "支出": expense, "結餘": income - expense, "筆數": len(df)}


def _find_col(cols, keywords):
    for c in cols:
        low = str(c).strip().lower()
        if any(k in low for k in keywords):
            return c
    return None


def map_bank_statement(raw):
    """銀行月結單 (Excel/CSV) 對欄入 Finance 表格式。
    認日期/date、金額/amount/balance變動、收入/credit/deposit、支出/debit/withdrawal、
    項目/description/details/備註。金額正數入收入, 負數入支出。"""
    cols = list(raw.columns)
    date_c = _find_col(cols, ["日期", "date"])
    desc_c = _find_col(cols, ["項目", "description", "details", "備註", "particular"])
    credit_c = _find_col(cols, ["收入", "credit", "deposit", "存入"])
    debit_c = _find_col(cols, ["支出", "debit", "withdrawal", "提取"])
    amount_c = _find_col(cols, ["金額", "amount"]) if not (credit_c or debit_c) else None
    out = []
    for _, r in raw.iterrows():
        income = expense = 0.0
        if credit_c is not None:
            income = pd.to_numeric(pd.Series([r[credit_c]]), errors="coerce").fillna(0).iloc[0]
        if debit_c is not None:
            expense = abs(pd.to_numeric(pd.Series([r[debit_c]]), errors="coerce").fillna(0).iloc[0])
        if amount_c is not None:
            amt = pd.to_numeric(pd.Series([r[amount_c]]), errors="coerce").fillna(0).iloc[0]
            income, expense = (amt, 0.0) if amt >= 0 else (0.0, -amt)
        out.append({
            "日期": r[date_c] if date_c else "",
            "項目": r[desc_c] if desc_c else "",
            "收入": float(income), "支出": float(expense),
            "Invoice": "", "收款狀態": "", "到期日": "", "備註": "",
        })
    return pd.DataFrame(out, columns=FINANCE_COLS)


def parse_bank_statement_pdf(data):
    """PDF bank statement: extract text lines with date + amount into Finance rows."""
    import io, re
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    rows = []
    date_re = re.compile(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})")
    amt_re = re.compile(r"-?[\d,]+\.\d{2}")
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            dm = date_re.search(line)
            amts = amt_re.findall(line)
            if not dm or not amts:
                continue
            amt = float(amts[0].replace(",", ""))
            desc = line.replace(dm.group(0), "").strip()
            for a in amts:
                desc = desc.replace(a, "").strip()
            rows.append({"日期": dm.group(0), "項目": desc,
                         "收入": amt if amt >= 0 else 0,
                         "支出": -amt if amt < 0 else 0,
                         "Invoice": "", "收款狀態": "", "到期日": "", "備註": "bank statement PDF"})
    return pd.DataFrame(rows, columns=FINANCE_COLS)
