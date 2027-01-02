"""總覽樞紐分析: 自己揀表/行/列/數值/計算/篩選, 儲存命名總覽。

純邏輯, 唔掂 Streamlit/Drive: app 負責拎表同存設定。
日期欄自動加「·年月」「·年」虛擬欄, 方便按月/按年分析。
"""
import json
import math
import re

AGG_LABELS = {"sum": "合計", "count": "筆數", "mean": "平均",
              "max": "最高", "min": "最低"}
NONE = "（無）"

# 表 -> 需要邊個部門權限
TABLE_DEPT = {
    "全部訂單": "Sales",
    "Sales": "Sales", "Sales棺材": "Sales", "CRM": "Sales",
    "Finance": "Finance", "待確認收款": "Finance",
    "Procurement入貨": "Procurement", "Procurement出貨": "Procurement",
    "Procurement": "Procurement", "HR入職": "HR", "HR": "HR",
    "Admin合約": "Admin", "Admin": "Admin", "Marketing": "Marketing",
    "收款紀錄": "Finance",
}
TABLE_LABELS = {
    "全部訂單": "全部訂單（銷售＋棺材）",
    "Sales": "銷售訂單（其他產品／服務）", "Sales棺材": "棺材訂單", "CRM": "客戶 CRM",
    "Finance": "財務報表", "待確認收款": "待確認收款",
    "Procurement入貨": "採購入貨", "Procurement出貨": "採購出貨",
    "Procurement": "採購紀錄", "HR入職": "HR 入職", "HR": "員工／考勤",
    "Admin合約": "行政合約", "Admin": "行政事項", "Marketing": "市場推廣", "收款紀錄": "收款紀錄（每筆）",
}

DEFAULT_VIEWS = [
    {"name": "每月開單金額", "table": "Sales", "row": "Invoice Date·年月",
     "col": NONE, "value": "Amt", "agg": "sum", "filters": []},
    {"name": "客戶未收款", "table": "Sales", "row": "Customer",
     "col": NONE, "value": "剩餘金額", "agg": "sum", "filters": []},
    {"name": "付款狀態分佈", "table": "Sales", "row": "付款狀態",
     "col": "Currency", "value": "Amt", "agg": "sum", "filters": []},
    {"name": "每月已收款", "table": "收款紀錄", "row": "收款日期·年月",
     "col": NONE, "value": "收款金額", "agg": "sum", "filters": []},
    {"name": "產品透視（全部訂單）", "table": "全部訂單", "row": "產品/項目",
     "col": NONE, "value": "金額", "agg": "sum", "filters": []},
]

_DATE_RE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def _s(v):
    t = str(v if v is not None else "").strip()
    return "" if t in ("nan", "NaT", "None") else t


def num(v):
    try:
        x = float(str(v if v is not None else "").replace(",", "")
                  .replace("HK$", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def enrich_dates(df):
    """日期欄加虛擬欄: <欄>·年月 (YYYY-MM)、<欄>·年 (YYYY)。"""
    out = df.copy()
    for col in list(df.columns):
        vals = [_s(v) for v in df[col]]
        hits = [v for v in vals if _DATE_RE.match(v)]
        if not hits or len(hits) < max(1, len([v for v in vals if v]) // 2):
            continue
        out[f"{col}·年月"] = [
            (f"{m.group(1)}-{int(m.group(2)):02d}" if (m := _DATE_RE.match(v)) else "")
            for v in vals]
        out[f"{col}·年"] = [
            (m.group(1) if (m := _DATE_RE.match(v)) else "") for v in vals]
    return out


def numeric_cols(df):
    cols = []
    for col in df.columns:
        vals = [_s(v) for v in df[col] if _s(v)]
        if not vals:
            continue
        ok = sum(1 for v in vals
                 if re.fullmatch(r"-?[\d,]+(\.\d+)?", v.replace("HK$", "").strip()))
        if ok >= max(1, len(vals) * 0.8):
            cols.append(col)
    return cols


def apply_filters(df, filters):
    out = df
    for f in filters or []:
        col, values = f.get("col"), [str(v) for v in f.get("values") or []]
        if col in out.columns and values:
            out = out[out[col].astype(str).str.strip().isin(values)]
    return out


def pivot(df, row, col, value, agg):
    """回傳樞紐 DataFrame (含總計) 或 None。"""
    import pandas as pd
    if df is None or not len(df) or row not in df.columns:
        return None
    work = df.copy()
    work[row] = work[row].astype(str).str.strip().replace(
        {"": "（空白）", "nan": "（空白）", "None": "（空白）"})
    work = work[work[row] != "（空白）"] if "·" in row else work
    if not len(work):
        return None
    kwargs = {"index": row, "aggfunc": agg, "margins": True,
              "margins_name": "總計", "fill_value": 0}
    if col and col != NONE and col in work.columns and col != row:
        work[col] = work[col].astype(str).str.strip().replace(
            {"": "（空白）", "nan": "（空白）", "None": "（空白）"})
        kwargs["columns"] = col
    if agg == "count":
        work["筆數"] = 1
        kwargs["values"] = "筆數"
        kwargs["aggfunc"] = "sum"
    else:
        if value not in work.columns:
            return None
        work[value] = work[value].map(num)
        kwargs["values"] = value
    try:
        out = pd.pivot_table(work, **kwargs)
    except Exception:
        return None
    out = out.reset_index()
    out.columns = [str(c) for c in out.columns]
    # 總計行置底 (pivot margins 已置底), 數值四捨五入 2 位
    for c in out.columns[1:]:
        out[c] = out[c].map(lambda v: round(float(v), 2))
    return out


def views_to_csv(views):
    import pandas as pd
    rows = [{"名稱": v.get("name", ""),
             "設定JSON": json.dumps(v, ensure_ascii=False)} for v in views]
    return pd.DataFrame(rows, columns=["名稱", "設定JSON"]).to_csv(index=False)


def views_from_csv(csv_text):
    if not csv_text:
        return []
    import io
    import pandas as pd
    try:
        df = pd.read_csv(io.StringIO(csv_text), dtype=str).fillna("")
    except Exception:
        return []
    views = []
    for _, r in df.iterrows():
        try:
            v = json.loads(r.get("設定JSON") or "{}")
        except Exception:
            continue
        if isinstance(v, dict) and v.get("name") and v.get("table"):
            v.setdefault("col", NONE)
            v.setdefault("agg", "sum")
            v.setdefault("filters", [])
            views.append(v)
    return views


def order_metrics(sales_df, casket_df, today):
    """頂部指標真數據: 訂單總額/未收款/逾期張數/近3個月已收款。"""
    total = unpaid = received_3m = 0.0
    overdue = 0
    cutoff = today.fromordinal(today.toordinal() - 92)
    for df, amt_col, status_col, inv_col, paid_col, paid_amt_col in (
            (sales_df, "Amt", "Status", "Invoice Date", "Paid date", "Paid Amount"),
            (casket_df, "總額(自動)", "Paid", "Date of INV", None, None)):
        if df is None or not len(df):
            continue
        for _, r in df.iterrows():
            amt = num(r.get(amt_col)) if amt_col in df.columns else 0.0
            total += amt
            status = _s(r.get(status_col)) if status_col in df.columns else ""
            if "未付" in status:
                unpaid += amt
                m = _DATE_RE.match(_s(r.get(inv_col))) if inv_col in df.columns else None
                if m:
                    from datetime import date, timedelta
                    inv = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    if inv + timedelta(days=30) < today:
                        overdue += 1
            if paid_col and paid_col in df.columns:
                m = _DATE_RE.match(_s(r.get(paid_col)))
                if m:
                    from datetime import date
                    pd_ = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    if pd_ >= cutoff:
                        received_3m += num(r.get(paid_amt_col))
    return {"total": total, "unpaid": unpaid, "overdue": overdue,
            "received_3m": received_3m}


def _invoice_group_states(records, rmap, line_rows=None):
    """逐行回傳以成張 invoice 為單位嘅付款狀態（唔係逐行 Amt）。

    同一 Invoice No. 多行（舊做法一行一項）: 訂單總額 = 明細合計
    （有訂單明細嗰陣，跟詳情 collect_order_lines 同一口徑）或各行
    Amt 加總；累計收款係成張單嘅數，唔可以逐行同嗰行 Amt 比——
    唔係第二行會誤出「已付」、剩餘計少、列表同詳情唔一致。
    表頭 Amt 空白但有明細: 總額跟明細合計，唔好出空白/剩餘 0
    但狀態「部分付款」。
    累計已收/剩餘金額只寫 invoice 第一行（同 Paid Amount 累計
    只寫第一行一致），逐行重複寫樞紐加總會重複計。
    """
    from payment_tools import clean, num as _pnum, order_amount, payment_state
    records = list(records or [])
    groups, order = {}, []
    for i, r in enumerate(records):
        inv = clean(r.get("Invoice No.")) or clean(r.get("INV NO."))
        key = ("inv", inv) if inv else ("row", i)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(i)
    # 明細真源檢查: 有真明細（唔係空白佔位）先用 collect 合計做總額，
    # 冇明細就用各行 Amt 加總（表頭 Amt 可能係總額快取，唔好俾
    # 第一行數量×單價遮住）。
    collect = lines_total = is_blank = None
    if line_rows is not None:
        try:
            from order_lines import (collect_order_lines as collect,
                                     is_blank_line as is_blank,
                                     lines_total)
        except Exception:
            collect = lines_total = is_blank = None
    states = [None] * len(records)
    for key in order:
        idxs = groups[key]
        rows = [records[i] for i in idxs]
        inv = key[1] if key[0] == "inv" else ""
        row_amts = [order_amount(r) for r in rows]
        amount = round(sum(row_amts), 2)
        if collect is not None:
            txs = {clean(r.get("Transaction ID")) for r in rows} - {""}
            has_lines = any(
                isinstance(l, dict) and not is_blank(l) and (
                    (inv and clean(l.get("Invoice No.")) == inv)
                    or clean(l.get("訂單Transaction ID")) in txs)
                for l in (line_rows or []))
            if has_lines:
                lines, _merged = collect(rows[0], line_rows, rows)
                amount = lines_total(lines)
        receipts = list((rmap or {}).get(inv) or []) if inv else []
        explicit = [round(_pnum(r.get("Paid Amount"))
                          or _pnum(r.get("付款金額"))
                          or _pnum(r.get("已收金額")), 2) for r in rows]
        own_dates = [(clean(r.get("Paid date"))
                      or clean(r.get("付款日期")))[:10] for r in rows]
        if receipts:
            stt = payment_state({**rows[0], "Amt": amount,
                                 "Invoice No.": inv}, rmap)
            paid, latest = stt["paid"], stt["latest_date"]
            paid_txt = [f"{paid:,.2f}" if paid and j == 0 else ""
                        for j in range(len(rows))]
        elif max(explicit or [0]) > 0:
            # 累計快取只寫一行（sync_order_payment 慣例）: 取最大嗰筆
            # 做成張單累計，唔逐行加總重複計；各行原填值保留顯示。
            paid = max(explicit)
            latest = max([d for d, e in zip(own_dates, explicit) if e]
                         or [""])
            paid_txt = [f"{e:,.2f}" if e else "" for e in explicit]
        else:
            paid_rows = [j for j, r in enumerate(rows)
                         if (clean(r.get("Status")) or clean(r.get("Paid"))
                             or clean(r.get("狀態")))
                         in ("已付", "已付款", "Paid", "paid", "Y", "y")]
            if paid_rows:
                paid = amount if len(paid_rows) == len(rows) else round(
                    sum(row_amts[j] for j in paid_rows), 2)
                latest = max([own_dates[j] for j in paid_rows] or [""])
                paid_txt = [f"{row_amts[j]:,.2f}"
                            if j in paid_rows and row_amts[j] else ""
                            for j in range(len(rows))]
            else:
                paid, latest = 0.0, ""
                paid_txt = [""] * len(rows)
        if amount and paid >= amount - 0.005:
            status = "已付"
        elif paid > 0:
            status = "部分付款"
        else:
            status = "未付"
        remaining = round(max(amount - paid, 0.0), 2) if amount else 0.0
        # Amt 空白回填: 數量×單價有數用嗰個；單行表頭用訂單總額；
        # 多行得一行空白就用總額減其他行（嗰行應佔金額）。
        blank = [j for j, a in enumerate(row_amts) if not a]
        for j, i in enumerate(idxs):
            fill = row_amts[j]
            if not fill and amount:
                if len(rows) == 1:
                    fill = amount
                elif len(blank) == 1:
                    fill = round(amount - sum(row_amts), 2)
                    fill = fill if fill > 0 else 0.0
            states[i] = {
                "amount": amount, "paid": paid, "remaining": remaining,
                "status": status, "latest_date": latest,
                "row_amount": row_amts[j], "display_amount": fill,
                "paid_txt": paid_txt[j],
                "date_txt": latest or own_dates[j],
                "first": j == 0,
            }
    return states


def enrich_payment(df, receipts_rows=None, line_rows=None):
    """訂單表加虛擬欄: 訂單總額/累計已收/剩餘金額/付款狀態。

    狀態以成張 invoice 計（見 _invoice_group_states），列表同
    詳情同一口徑；line_rows 傳訂單明細嗰陣 Amt 空白都補到總額。
    """
    if df is None or not len(df):
        return df
    from payment_tools import receipts_by_invoice
    rmap = receipts_by_invoice(receipts_rows or [])
    out = df.copy()
    states = _invoice_group_states(out.to_dict("records"), rmap, line_rows)
    out["訂單總額"] = [s["amount"] for s in states]
    out["累計已收"] = [s["paid"] if s["first"] else 0.0 for s in states]
    out["剩餘金額"] = [s["remaining"] if s["first"] else 0.0
                       for s in states]
    out["付款狀態"] = [s["status"] for s in states]
    # 列表金額唔好出空白/0: Amt/總額空白回填推導金額（明細合計/
    # 數量×單價），有數嘅原值唔郁。
    for _amt_col in ("Amt", "總額(自動)", "總額（自動）"):
        if _amt_col in out.columns:
            out[_amt_col] = [
                v if num(v) else (f"{(s['display_amount'] or s['amount']):,.2f}"
                                  if (s["display_amount"] or s["amount"]) else v)
                for v, s in zip(out[_amt_col], states)]
    # 舊狀態欄唔再信舊值: 一律覆寫做推導付款狀態, 全 app 一致唔重複唔矛盾
    for _legacy in ("Status", "Paid", "狀態"):
        if _legacy in out.columns:
            out[_legacy] = out["付款狀態"]
    # 已付金額/日期一齊同步推導值: 唔好狀態寫「部分付款」但
    # Paid Amount 出 0/舊數、Paid date 空白（r6 實測不一致）。
    for _amt_col in ("Paid Amount", "付款金額", "已收金額"):
        if _amt_col in out.columns:
            out[_amt_col] = [s["paid_txt"] for s in states]
    for _date_col in ("Paid date", "付款日期"):
        if _date_col in out.columns:
            out[_date_col] = [s["date_txt"] for s in states]
    return out


def pivot_basis(table, row_count=None):
    """樞紐口徑標示: 揀邊張表就計邊張，唔好同總訂單數對唔上
    又唔知差邊度（例：銷售表唔包棺材，張數自然少棺材嗰幾張）。"""
    scope = {
        "全部訂單": "全部訂單（銷售訂單＋棺材訂單合計）",
        "Sales": "只計銷售訂單（其他產品／服務），唔包棺材訂單；"
                 "要兩邊一齊計揀「全部訂單（銷售＋棺材）」",
        "Sales棺材": "只計棺材訂單，唔包銷售訂單（其他產品／服務）；"
                     "要兩邊一齊計揀「全部訂單（銷售＋棺材）」",
    }.get(table, f"只計「{TABLE_LABELS.get(table, table)}」呢張表")
    n = f"，共 {row_count} 行" if row_count is not None else ""
    return f"口徑：{scope}{n}。"


def combined_orders(sales_df, casket_df, receipts_rows=None,
                    line_rows=None):
    """銷售＋棺材統一成一張訂單表俾樞紐用: 同一口徑計產品/客戶/
    狀態，唔會漏棺材嗰幾張。金額 Amt/總額空白用明細合計/數量×單價補；
    狀態/累計/剩餘以成張 invoice 計，同列表 enrich_payment 一致，
    累計/剩餘只寫第一行，樞紐加總唔重複計。"""
    import pandas as pd
    from payment_tools import due_date_text, receipts_by_invoice
    rmap = receipts_by_invoice(receipts_rows or [])
    rows = []
    for source, df in (("銷售訂單", sales_df), ("棺材訂單", casket_df)):
        if df is None or not len(df):
            continue
        records = df.to_dict("records")
        states = _invoice_group_states(
            records, rmap, line_rows if source == "銷售訂單" else None)
        for r, stt in zip(records, states):
            inv = _s(r.get("Invoice No.")) or _s(r.get("INV NO."))
            amt = stt["display_amount"]
            if not inv and not amt:
                continue  # 空白行唔計張數
            rows.append({
                "來源表": source,
                "客戶": _s(r.get("Customer")) or _s(r.get("客戶")),
                "單號": inv,
                "開單日": (_s(r.get("Invoice Date"))
                           or _s(r.get("Date of INV"))
                           or _s(r.get("訂購日期")))[:10],
                "產品/項目": (_s(r.get("Item")) or _s(r.get("Description"))
                              or _s(r.get("General description"))
                              or _s(r.get("款式")) or _s(r.get("項目名稱"))),
                "金額": amt,
                "貨幣": _s(r.get("Currency")) or "HKD",
                "累計已收": stt["paid"] if stt["first"] else 0.0,
                "剩餘金額": stt["remaining"] if stt["first"] else 0.0,
                "付款狀態": stt["status"],
                "付款到期日": due_date_text(r),
            })
    cols = ["來源表", "客戶", "單號", "開單日", "產品/項目", "金額",
            "貨幣", "累計已收", "剩餘金額", "付款狀態", "付款到期日"]
    return pd.DataFrame(rows, columns=cols)
