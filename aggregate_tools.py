"""查詢頁確定性計算: 開單/發票金額按月合計, 直接由 Sales CSV 計, 唔經 AI。
AI 模型唔可用 (例如零保留 endpoint 冇貨) 都答到呢類數字問題。"""
import math
import re
from datetime import date, datetime

_AGG_WORDS = ("開單", "開咗單", "發票", "invoice", "銷售額", "營業額", "訂單總額", "開單金額")
_TOTAL_WORDS = ("幾錢", "幾多錢", "總額", "合計", "共", "多少", "幾多", "total", "幾多張", "幾張")


def _num(v):
    try:
        x = float(str(v if v is not None else "").replace(",", "").replace("HK$", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def _parse_date(v):
    s = str(v or "").strip()
    if not s or s.lower() in ("none", "nan", "nat"):
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).date()
        except ValueError:
            continue
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse_month_query(q, today=None):
    """回傳 (year, month) 或 None。冇寫年份: 未來月份當上年 (1月問12月)。"""
    today = today or date.today()
    s = str(q or "")
    if any(k in s for k in ("上個月", "上月")):
        y, m = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        return y, m
    if any(k in s for k in ("今個月", "本月", "今月", "呢個月")):
        return today.year, today.month
    m = re.search(r"(20\d{2})\s*年?\s*(\d{1,2})\s*月", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(?<!\d)(\d{1,2})\s*月", s)
    if m and 1 <= int(m.group(1)) <= 12:
        month = int(m.group(1))
        return (today.year - 1 if month > today.month else today.year), month
    m = re.search(r"(20\d{2})[-/](\d{1,2})(?![-/]\d)", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    return None


def is_aggregate_query(q):
    s = str(q or "").lower()
    return (any(k in s for k in _AGG_WORDS)
            and any(k in s for k in _TOTAL_WORDS)
            and parse_month_query(q) is not None)


def _first(row, cols):
    for c in cols:
        v = row.get(c)
        if v is not None and str(v).strip() not in ("", "None", "nan"):
            return v
    return ""


def _paid(row, kind):
    if kind == "casket":
        return str(row.get("Paid") or "").strip() in ("已付", "Paid", "Y", "paid")
    if str(row.get("Paid date") or "").strip() not in ("", "None", "nan"):
        return True
    return str(row.get("Status") or "").strip() in ("已付", "Paid")


def monthly_invoice_total(q, sales_rows, casket_rows, today=None):
    """sales_rows/casket_rows: list[dict]。回傳答案文字, 唔係呢類問題回 None。"""
    if not is_aggregate_query(q):
        return None
    year, month = parse_month_query(q, today=today)
    s = str(q)
    want_casket = "棺材" in s
    want_sales = any(k in s for k in ("其他產品", "服務訂單"))
    kinds = []
    if not want_casket or want_sales:
        kinds.append(("sales", "其他產品／服務", sales_rows or [],
                      ("Invoice Date", "訂購日期", "發票日期"),
                      ("Amt", "金額", "Total", "總額(自動)", "總額（自動）")))
    if not want_sales or want_casket:
        kinds.append(("casket", "棺材", casket_rows or [],
                      ("Date of INV", "訂購日期", "發票日期"),
                      ("總額(自動)", "總額（自動）", "金額", "Amt")))
    paid_filter = None
    if any(k in s for k in ("未付", "未收", "未找")):
        paid_filter = False
    elif "已付" in s or "已收" in s:
        paid_filter = True
    totals, counts, breakdown = {}, {}, []
    for kind, label, rows, date_cols, amt_cols in kinds:
        sub, sub_n = {}, 0
        for row in rows:
            d = _parse_date(_first(row, date_cols))
            if not d or (d.year, d.month) != (year, month):
                continue
            amt = _num(_first(row, amt_cols))
            if amt == 0:
                continue
            if paid_filter is not None and _paid(row, kind) != paid_filter:
                continue
            cur = str(_first(row, ("Currency", "貨幣")) or "HKD").strip().upper() or "HKD"
            sub[cur] = sub.get(cur, 0.0) + amt
            totals[cur] = totals.get(cur, 0.0) + amt
            counts[cur] = counts.get(cur, 0) + 1
            sub_n += 1
        if sub_n:
            breakdown.append((label, sub, sub_n))
    scope = {True: "已付", False: "未付", None: ""}[paid_filter]
    head = f"{year} 年 {month} 月{scope}開單"
    if not totals:
        return f"{head}：HK$0（訂單表入面呢個月冇{scope}訂單紀錄）。"
    parts = []
    for cur in sorted(totals):
        sym = "HK$" if cur == "HKD" else cur + " "
        parts.append(f"{sym}{totals[cur]:,.2f}（{counts[cur]} 張）")
    lines = [f"{head}共 " + "、".join(parts) + "。"]
    if len(breakdown) > 1:
        for label, sub, n in breakdown:
            seg = "、".join(
                f"{'HK$' if c == 'HKD' else c + ' '}{v:,.2f}" for c, v in sorted(sub.items()))
            lines.append(f"- {label}：{seg}（{n} 張）")
    lines.append("（按發票日期由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)
