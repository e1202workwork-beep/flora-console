"""Finance 工作台計算: 收款追蹤、出糧、balance sheet、bank statement 對欄。
純 pandas, 唔靠 Streamlit, 可以獨立測試。"""
import pandas as pd

FINANCE_COLS = ['yy', 'mm', 'dd', 'p/r', 'balance', 'company name', 'description', 'invoice no.', 'supplier invoice no.', 'cheque no.', 'Director RMB', 'Director HKD', 'Director USD', 'Staff account', 'Cash HKD', 'Cash RMB', 'Bank Saving/Current JPY', 'Bank Saving/Current USD', 'Bank Saving/Current RMB', 'Bank Saving HKD', 'Bank Saving/Current AUD', 'Bank Saving/Current GBP', 'Bank Saving/Current CAD', 'Bank Saving/Current EUR', 'Bank Current HKD', 'Bank Time USD', 'currency adjustment', 'Accomodation', 'Meal', 'Transportation', 'Entertainment (incl. gifts)', 'IT / Tel / Comm', 'Office Equipment', 'Rent', 'Medical', 'Bank charge / interest', 'salary', 'MPF', 'Mis', 'Project Name', 'Project Income', 'Expenses - participation fee', 'Expenses - temp staff', 'Expenses - Accomodation', 'Expenses - Meal', 'Expenses - Transport', 'Expenses - Telecom', 'Expenses - Gifts', 'Expenses - Others', 'Production']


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
    df = finance.copy()
    for c in FINANCE_COLS:
        if c not in df:
            df[c] = ""
    months = {m: i+1 for i, m in enumerate(["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"])}
    mm = df["mm"].apply(lambda x: months.get(str(x).strip()[:3], pd.to_numeric(pd.Series([x]), errors="coerce").iloc[0]))
    df["_date"] = pd.to_datetime(dict(year=pd.to_numeric(df["yy"], errors="coerce").fillna(2026),
                                      month=mm, day=pd.to_numeric(df["dd"], errors="coerce")), errors="coerce")
    if start is not None:
        df = df[df["_date"] >= pd.Timestamp(start)]
    if end is not None:
        df = df[df["_date"] <= pd.Timestamp(end)]
    amt = pd.to_numeric(df["Bank Saving HKD"], errors="coerce").fillna(0)
    income = float(amt[amt > 0].sum()); expense = float(-amt[amt < 0].sum())
    return df.drop(columns=["_date"]), {"收入": income, "支出": expense, "結餘": income - expense, "筆數": len(df)}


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
    merged=[]
    for row in out:
        found=None
        for m in merged:
            if m["yy"]==row["yy"] and m["mm"]==row["mm"] and m["dd"]==row["dd"]:
                for c in FINANCE_COLS[10:27]:
                    if row.get(c) not in ("",None):
                        for c2 in FINANCE_COLS[10:27]:
                            if m.get(c2) not in ("",None) and (abs(float(m[c2])+float(row[c]))<0.01 or float(m[c2])*float(row[c])<0):
                                found=m
        if found:
            for c in FINANCE_COLS[10:27]:
                if row.get(c) not in ("",None): found[c]=row[c]
            found["description"]=(str(found["description"])+" / "+str(row["description"])).strip(" /")
            found["balance"]=sum(float(found[c]) for c in FINANCE_COLS[10:] if str(found.get(c,"")).strip() not in ("","nan"))
        else:
            merged.append(row)
    return pd.DataFrame(merged, columns=FINANCE_COLS)


def parse_bank_statement_pdf(data):
    import io, re
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    _ym = re.search(r"Statement Date\s+\d{1,2}\s+\w+\s+(\d{4})", text)
    _year = int(_ym.group(1)) if _ym else 2026
    rows, cur = [], None
    account = "Bank Saving HKD"
    date_re = re.compile(r"^\s*(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b\s*(.*)")
    amt_re = re.compile(r"[\d,]+\.\d{2}")
    for line in text.splitlines():
        low=line.lower()
        for cur_code in ["JPY","USD","RMB","CNY","AUD","GBP","CAD","EUR","HKD"]:
            if cur_code.lower() in low and ("saving" in low or "current" in low or "statement" in low):
                account = "Bank Saving HKD" if cur_code=="HKD" and "current" not in low else "Bank Current HKD" if cur_code=="HKD" else f"Bank Saving/Current {'RMB' if cur_code=='CNY' else cur_code}"
        if "current" in low and "statement" not in low and not date_re.match(line):
            if "HKD" in account: account="Bank Current HKD"
        m = date_re.match(line)
        if m:
            if cur: rows.append(cur)
            cur = {"dd": int(m.group(1)), "mm": m.group(2), "desc": m.group(3).strip(), "amts": amt_re.findall(line), "account": account}
        elif cur is not None:
            cur["amts"] += amt_re.findall(line)
            t = line.strip()
            if t and not amt_re.fullmatch(t):
                cur["desc"] = (cur["desc"] + " " + t).strip()
    if cur: rows.append(cur)
    out, prev = [], None
    for r in rows:
        if not r["amts"]: continue
        balance = float(r["amts"][-1].replace(",", ""))
        if "B/F" in r["desc"] or "C/F" in r["desc"]:
            prev = balance; continue
        amt = balance - prev if prev is not None else 0
        prev = balance
        row = {c: "" for c in FINANCE_COLS}
        row.update({"yy": _year, "mm": {"Jan":1,"Feb":2,"Mar":3,"Apr":4,"May":5,"Jun":6,"Jul":7,"Aug":8,"Sep":9,"Oct":10,"Nov":11,"Dec":12}[r["mm"]], "dd": r["dd"], "p/r": "r" if amt >= 0 else "p",
                    "balance": round(amt,2), "description": re.sub(r"\s*[\d,]+\.\d{2}\s*"," ",r["desc"]).strip(), r.get("account","Bank Saving HKD"): round(amt,2)})
        out.append(row)
    merged=[]
    for row in out:
        found=None
        for m in merged:
            if m["yy"]==row["yy"] and m["mm"]==row["mm"] and m["dd"]==row["dd"]:
                for c in FINANCE_COLS[10:27]:
                    if row.get(c) not in ("",None):
                        for c2 in FINANCE_COLS[10:27]:
                            if m.get(c2) not in ("",None) and (abs(float(m[c2])+float(row[c]))<0.01 or float(m[c2])*float(row[c])<0):
                                found=m
        if found:
            for c in FINANCE_COLS[10:27]:
                if row.get(c) not in ("",None): found[c]=row[c]
            found["description"]=(str(found["description"])+" / "+str(row["description"])).strip(" /")
            found["balance"]=sum(float(found[c]) for c in FINANCE_COLS[10:] if str(found.get(c,"")).strip() not in ("","nan"))
        else:
            merged.append(row)
    return pd.DataFrame(merged, columns=FINANCE_COLS)
