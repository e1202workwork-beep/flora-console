"""Finance 工作台計算: 收款追蹤、出糧、balance sheet、bank statement 對欄。
純 pandas, 唔靠 Streamlit, 可以獨立測試。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r18"
import math

import pandas as pd

FINANCE_COLS = ['yy', 'mm', 'dd', 'p/r', 'balance', 'company name', 'description', 'invoice no.', 'supplier invoice no.', 'cheque no.', 'Director RMB', 'Director HKD', 'Director USD', 'Staff account', 'Cash HKD', 'Cash RMB', 'Bank Saving/Current JPY', 'Bank Saving/Current USD', 'Bank Saving/Current RMB', 'Bank Saving HKD', 'Bank Saving/Current AUD', 'Bank Saving/Current GBP', 'Bank Saving/Current CAD', 'Bank Saving/Current EUR', 'Bank Current HKD', 'Bank Time USD', 'currency adjustment', 'Accomodation', 'Meal', 'Transportation', 'Entertainment (incl. gifts)', 'IT / Tel / Comm', 'Office Equipment', 'Rent', 'Medical', 'Bank charge / interest', 'salary', 'MPF', 'Mis', 'Project Name', 'Project Income', 'Expenses - participation fee', 'Expenses - temp staff', 'Expenses - Accomodation', 'Expenses - Meal', 'Expenses - Transport', 'Expenses - Telecom', 'Expenses - Gifts', 'Expenses - Others', 'Production']


def _finite_series(s):
    return pd.to_numeric(s, errors="coerce").replace([float("inf"), float("-inf")], 0).fillna(0)


def receivables(orders, today=None):
    df = orders.copy()
    df["金額"] = _finite_series(df["金額"])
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
        p[c] = _finite_series(p[c])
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
    df["_date"] = pd.to_datetime(dict(year=_finite_series(df["yy"]).replace(0, 2026),
                                      month=_finite_series(mm).replace(0, pd.NA), day=_finite_series(df["dd"]).replace(0, pd.NA)), errors="coerce")
    if start is not None:
        df = df[df["_date"] >= pd.Timestamp(start)]
    if end is not None:
        df = df[df["_date"] <= pd.Timestamp(end)]
    amt = _finite_series(df["Bank Saving HKD"])
    income = float(amt[amt > 0].sum()); expense = float(-amt[amt < 0].sum())
    return df.drop(columns=["_date"]), {"收入": income, "支出": expense, "結餘": income - expense, "筆數": len(df)}


def _find_col(cols, keywords):
    for c in cols:
        low = str(c).strip().lower()
        if any(k in low for k in keywords):
            return c
    return None



_BANK_COLS = [c for c in FINANCE_COLS if c.startswith("Bank ")]
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def _row_balance(row):
    """balance 欄 = 由 Director RMB 起加到尾 (Eric 2026-12-23), 唔係銀行結餘。"""
    total = 0.0
    for c in FINANCE_COLS[10:]:
        if c == "Project Name":
            continue
        total += to_num(row.get(c)) if "to_num" in globals() else 0.0
    return round(total, 2)


def _account_for(ccy, kind):
    ccy = "RMB" if ccy == "CNY" else ccy
    if ccy == "HKD":
        return "Bank Current HKD" if kind == "current" else "Bank Saving HKD"
    if ccy == "USD" and kind == "time":
        return "Bank Time USD"
    return f"Bank Saving/Current {ccy}"


def _merge_internal_transfers(rows):
    """同日、等額反向、唔同銀行欄、描述有共同字眼 = 內部轉賬, 合埋一行。
    同一欄嘅入/出 (例如支票入同出) 唔合併, 各自保留。"""
    import re
    merged, used = [], [False] * len(rows)
    for i, row in enumerate(rows):
        if used[i]:
            continue
        used[i] = True
        partner = None
        row_bank = [(c, float(row[c])) for c in _BANK_COLS
                    if str(row.get(c, "")).strip() not in ("", "nan")]
        if len(row_bank) == 1:
            col, amt = row_bank[0]
            words = {w for w in re.findall(r"[A-Za-z]{4,}", str(row.get("description", "")).upper())}
            for j in range(i + 1, len(rows)):
                if used[j]:
                    continue
                other = rows[j]
                if (other["yy"], other["mm"], other["dd"]) != (row["yy"], row["mm"], row["dd"]):
                    continue
                other_bank = [(c, float(other[c])) for c in _BANK_COLS
                              if str(other.get(c, "")).strip() not in ("", "nan")]
                if len(other_bank) != 1:
                    continue
                ocol, oamt = other_bank[0]
                if ocol == col or abs(amt + oamt) > 0.005:
                    continue
                owords = {w for w in re.findall(r"[A-Za-z]{4,}", str(other.get("description", "")).upper())}
                if words & owords:
                    partner = j
                    break
        if partner is not None:
            used[partner] = True
            other = rows[partner]
            for c in _BANK_COLS:
                if str(other.get(c, "")).strip() not in ("", "nan"):
                    row[c] = other[c]
            if other.get("description") and other["description"] not in str(row.get("description", "")):
                row["description"] = (str(row.get("description", "")) + " / " + other["description"]).strip(" /")
            row["balance"] = _row_balance(row)
        merged.append(row)
    return merged


def map_bank_statement(raw):
    """銀行月結單 (Excel/CSV) 對欄入 Finance 表格式 (FINANCE_COLS)。"""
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
        amt = round(float(income) - float(expense), 2)
        if amt == 0:
            continue
        when = pd.to_datetime(r[date_c], errors="coerce") if date_c else pd.NaT
        row = {c: "" for c in FINANCE_COLS}
        row.update({
            "yy": int(when.year) if pd.notna(when) else "",
            "mm": int(when.month) if pd.notna(when) else "",
            "dd": int(when.day) if pd.notna(when) else "",
            "p/r": "r" if amt >= 0 else "p",
            "description": str(r[desc_c]).strip() if desc_c else "",
            "Bank Saving HKD": amt,
        })
        row["balance"] = _row_balance(row)
        out.append(row)
    return pd.DataFrame(_merge_internal_transfers(out), columns=FINANCE_COLS)


def _parse_statement_lines(lines, stmt_year, stmt_month):
    """逐行讀月結單 (layout 文字, 保留欄位位置)。

    - 表頭定 currency/account: HKD Statement Savings -> Bank Saving HKD;
      之後 Current 冇寫 currency 就跟上一個表 (HKD -> Bank Current HKD)。
    - Foreign Currency Savings 之下每行開頭有 CCY (USD/CNY/...),
      入返 Bank Saving/Current <CCY> (CNY -> RMB); 冇 CCY 嘅行跟上一個 CCY。
    - Deposit/Withdrawal 欄位靠表頭位置分; Balance 欄金額唔入表。
    - 同日多筆各自一行, 唔再淨額合埋; B/F、C/F、Transaction Summary、
      Credit Interest Accrued 唔入表。
    """
    import re
    date_re = re.compile(r"^\s*(?:(JPY|USD|RMB|CNY|AUD|GBP|CAD|EUR|HKD)\s+)?"
                         r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b\s*(.*)")
    amt_re = re.compile(r"[\d,]+\.\d{2}")
    ccy_re = re.compile(r"\b(JPY|USD|RMB|CNY|AUD|GBP|CAD|EUR|HKD)\b")
    rows = []
    ccy, kind, account = "HKD", "saving", "Bank Saving HKD"
    foreign = False
    cur_date = None          # (yy, mm, dd)
    desc_parts = []
    col_pos = None           # (deposit_x, withdrawal_x, balance_x)
    in_activities = not any("ACTIVITIES" in ln.upper() for ln in lines)

    for line in lines:
        stripped = line.strip()
        low = stripped.lower()
        if not stripped:
            continue
        if "integrated account activities" in low:
            in_activities = True
            desc_parts = []
            continue
        if not in_activities:
            continue
        # 欄位表頭
        if "deposit" in low and "withdrawal" in low and "balance" in low:
            col_pos = (line.find("Deposit"), line.find("Withdrawal"), line.find("Balance"))
            desc_parts = []
            continue
        # 表頭 / 戶口段落
        if "foreign currency" in low and ("saving" in low or "current" in low):
            foreign = True
            kind = "current" if "current" in low and "saving" not in low else "saving"
            m = ccy_re.search(stripped.upper())
            if m:
                ccy = m.group(1)
                account = _account_for(ccy, kind)
            desc_parts = []
            continue
        if re.match(r"^(HKD|JPY|USD|RMB|CNY|AUD|GBP|CAD|EUR)?\s*(statement\s+)?(savings?|current|time deposit)\b", low) \
                and not date_re.match(stripped):
            m = ccy_re.search(stripped.upper())
            if m:
                ccy = m.group(1)          # 冇寫 currency 就跟上一個表
            kind = "current" if "current" in low else "time" if "time" in low else "saving"
            foreign = ccy != "HKD"
            account = _account_for(ccy, kind)
            desc_parts = []
            continue
        if low.startswith("transaction summary") or "credit interest accrued" in low:
            desc_parts = []
            continue
        if low.startswith("your total relationship") or low.startswith("*"):
            desc_parts = []
            continue

        m = date_re.match(line)
        text_end = col_pos[0] if col_pos else len(line)
        if m:
            if m.group(1):                # 外幣段每行開頭嘅 CCY
                ccy = m.group(1)
                foreign = ccy != "HKD"
                account = _account_for(ccy, "saving" if foreign else kind)
            mm = _MONTHS[m.group(3)]
            yy = stmt_year - 1 if (mm == 12 and stmt_month == 1) else stmt_year
            cur_date = (yy, mm, int(m.group(2)))
            desc_parts = []
            desc_text = line[:text_end]
            desc_text = date_re.sub(lambda mm_: mm_.group(4), desc_text, count=1) \
                if date_re.match(desc_text) else desc_text
        else:
            desc_text = line[:text_end]
        desc_text = amt_re.sub(" ", desc_text)
        desc_text = re.sub(r"\s+", " ", desc_text).strip(" /")
        # 描述入面嘅戶口號碼等唔郁; 只清走表頭殘字
        if desc_text and desc_text.lower() not in ("date", "ccy date"):
            desc_parts.append(desc_text)

        if cur_date is None or col_pos is None:
            continue
        if any(k in " ".join(desc_parts).upper() for k in ("B/F BALANCE", "C/F BALANCE")):
            if amt_re.search(line):
                desc_parts = []
            continue
        dep_x, wd_x, bal_x = col_pos
        for am in amt_re.finditer(line):
            start = am.start()
            if start < wd_x + (bal_x - wd_x) * 0.35:
                sign = 1
            elif start < bal_x + (bal_x - wd_x) * 0.35:
                sign = -1
            else:
                continue                  # Balance 欄: 唔入表
            amt = round(sign * float(am.group().replace(",", "")), 2)
            if amt == 0:
                continue
            row = {c: "" for c in FINANCE_COLS}
            row.update({"yy": cur_date[0], "mm": cur_date[1], "dd": cur_date[2],
                        "p/r": "r" if amt >= 0 else "p",
                        "description": " ".join(desc_parts).strip(),
                        account: amt})
            row["balance"] = _row_balance(row)
            rows.append(row)
            desc_parts = []
    return _merge_internal_transfers(rows)


def parse_bank_statement_pdf(data):
    import io, re
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    lines = []
    for page in reader.pages:
        try:
            text = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            text = page.extract_text() or ""
        lines.extend(text.splitlines())
    joined = "\n".join(lines)
    m = re.search(r"Statement Date\s+\d{1,2}\s+(\w{3})\w*\s+(\d{4})", joined)
    if not m:
        m = re.search(r"Statement Date.*?(\w{3})\w*\s+(\d{4})", joined)
    stmt_month = _MONTHS.get(m.group(1).title(), 12) if m else 12
    stmt_year = int(m.group(2)) if m else 2026
    rows = _parse_statement_lines(lines, stmt_year, stmt_month)
    return pd.DataFrame(rows, columns=FINANCE_COLS)


# --- 多張 invoice 一筆過入數 / 待確認 / 附件 lookup (2026-12-23) ---
import re as _re

ACCOUNT_CURRENCY = {
    "Director RMB": "RMB", "Director HKD": "HKD", "Director USD": "USD",
    "Cash HKD": "HKD", "Cash RMB": "RMB",
    "Bank Saving/Current JPY": "JPY", "Bank Saving/Current USD": "USD",
    "Bank Saving/Current RMB": "RMB", "Bank Saving HKD": "HKD",
    "Bank Saving/Current AUD": "AUD", "Bank Saving/Current GBP": "GBP",
    "Bank Saving/Current CAD": "CAD", "Bank Saving/Current EUR": "EUR",
    "Bank Current HKD": "HKD", "Bank Time USD": "USD",
}
INVOICE_COLS = ("Invoice No.", "INV NO.")
CUSTOMER_COLS = ("Customer", "客戶")


def clean_cell(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() in ("nan", "nat", "none", "inf", "-inf", "infinity", "-infinity", "<na>") else s


def to_num(v):
    try:
        x = float(clean_cell(v).replace(",", "").replace("$", "") or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def split_invoice_nos(text):
    """一格入幾張 invoice: 逗號/頓號/分號/斜線/換行分隔, 去重保序。"""
    parts = _re.split(r"[,，、;；/\n]+", clean_cell(text))
    out = []
    for p in parts:
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out


def find_invoice_orders(dfs, invoice):
    """dfs: {dept: DataFrame}; 回傳 [(dept, [index...], [row dict...])]。"""
    inv = clean_cell(invoice)
    hits = []
    if not inv:
        return hits
    for dept, df in (dfs or {}).items():
        if df is None or not len(df):
            continue
        for col in INVOICE_COLS:
            if col in df.columns:
                mask = df[col].fillna("").astype(str).str.strip() == inv
                if mask.any():
                    idx = list(df.index[mask])
                    hits.append((dept, idx, [df.loc[i].to_dict() for i in idx]))
                    break
    return hits


def invoice_info(dfs, invoice, receipts_rows=None):
    """一張 invoice 嘅客戶/金額/貨幣: Sales 多行 Amt 加總, 棺材總額。"""
    hits = find_invoice_orders(dfs, invoice)
    if not hits:
        return None
    dept, idx, rows = hits[0]
    customer = next((clean_cell(r.get(c)) for r in rows for c in CUSTOMER_COLS
                     if clean_cell(r.get(c))), "")
    # 金額口徑同 payment_tools.order_amount 一致: 表頭空白/0 就
    # 數量×單價，唔好 description 空白/明細未回填嗰陣總額出 0，
    # 之後部分付款剩餘/狀態全部跟住錯。
    from payment_tools import order_amount as _order_amount
    amount = sum(_order_amount(r) for r in rows)
    currency = next((clean_cell(r.get(c)) for r in rows
                     for c in ("Currency", "貨幣") if clean_cell(r.get(c))), "")
    from payment_tools import payment_state, receipts_by_invoice
    rmap = receipts_by_invoice(receipts_rows or [])
    # 多行同 invoice: 累計收款只計一次 (明細按 invoice), 唔逐行重複
    _st = payment_state({**rows[0], "Amt": amount, "Invoice No.": invoice}, rmap) if rows else {"paid":0,"remaining":amount,"status":"未付"}
    return {"invoice": clean_cell(invoice), "dept": dept, "index": idx,
            "rows": rows, "customer": customer, "amount": round(amount, 2),
            "paid": _st["paid"], "remaining": _st["remaining"],
            "status": _st["status"], "currency": currency or "HKD"}


def allocate_amount(total, infos):
    """銀行一筆總額分攤去每張 invoice: 跟訂單金額比例 (扣 charges 都對返總額),
    訂單金額未知就平均分; 四捨五入差額入最後一張, 總和必等於 total。"""
    total = round(to_num(total), 2)
    if not infos:
        return []
    weights = [max(to_num(i.get("remaining", i.get("amount"))), 0) for i in infos]
    if sum(weights) <= 0:
        weights = [1.0] * len(infos)
    alloc = [round(total * w / sum(weights), 2) for w in weights]
    alloc[-1] = round(alloc[-1] + (total - sum(alloc)), 2)
    return alloc


def report_amount_currency(row):
    """報表一行入賬金額+貨幣: 跟實際入賬嗰個戶口欄, 唔寫死 HKD/balance。"""
    best = None
    for col, ccy in ACCOUNT_CURRENCY.items():
        val = to_num(row.get(col))
        if val and (best is None or abs(val) > abs(best[0])):
            best = (val, ccy, col)
    if best:
        return round(abs(best[0]), 2), best[1], best[2]
    return round(abs(to_num(row.get("balance"))), 2), "HKD", "balance"
