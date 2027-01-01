"""收款紀錄明細: 一張 invoice 多筆收款, 每筆獨立金額+日期。

訂單表 Paid Amount/Paid date 只係累計快取 (最新一筆日期),
真源係「收款紀錄」表。舊數據未有明細嗰陣, 用舊 Paid Amount/date
合成一筆 legacy 收款, 唔會重複計。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.01-r4"
import math
import re
from collections import defaultdict

RECEIPT_TABLE = "收款紀錄"
RECEIPT_COLS = ["Invoice No.", "Customer", "收款日期", "收款金額",
                "貨幣", "付款方法", "來源", "備註"]


def clean(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() in ("nan", "nat", "none", "<na>") else s


def num(v):
    s = clean(v).replace(",", "")
    s = re.sub(r"^(HKD|USD|RMB|CNY|JPY|EUR|HK\$|\$)\s*", "", s, flags=re.I)
    try:
        x = float(s or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def invoice_no(row):
    return clean(row.get("Invoice No.")) or clean(row.get("INV NO."))


def order_amount(row):
    for c in ("Amt", "總額(自動)", "總額（自動）", "金額", "Total"):
        if num(row.get(c)):
            return round(num(row.get(c)), 2)
    return 0.0


def legacy_paid(row):
    amt = num(row.get("Paid Amount")) or num(row.get("付款金額")) \
        or num(row.get("已收金額"))
    date = clean(row.get("Paid date")) or clean(row.get("付款日期"))
    status = clean(row.get("Status")) or clean(row.get("Paid")) \
        or clean(row.get("狀態"))
    if amt == 0 and status in ("已付", "Paid", "Y", "paid"):
        amt = order_amount(row)
    return round(amt, 2), date[:10]


def receipts_by_invoice(rows):
    """rows: 收款紀錄 dict list -> {invoice: [{date,amount,currency,method,customer}]}"""
    out = defaultdict(list)
    for r in rows or []:
        inv = clean(r.get("Invoice No.")) or clean(r.get("單號")) \
            or clean(r.get("invoice no."))
        amt = num(r.get("收款金額")) or num(r.get("金額")) \
            or num(r.get("Paid Amount"))
        if not inv or amt == 0:
            continue
        out[inv].append({
            "date": (clean(r.get("收款日期")) or clean(r.get("日期"))
                     or clean(r.get("Paid date")))[:10],
            "amount": round(amt, 2),
            "currency": clean(r.get("貨幣")) or clean(r.get("Currency")) or "HKD",
            "method": clean(r.get("付款方法")) or clean(r.get("方法")),
            "customer": clean(r.get("Customer")) or clean(r.get("客戶")),
            "source": clean(r.get("來源")),
        })
    for inv in out:
        out[inv].sort(key=lambda x: x["date"])
    return dict(out)


def payment_state(row, receipts_map=None):
    """回傳 dict: amount, paid(累計), remaining, status, receipts, latest_date。
    status: 已付 / 部分付款 / 未付 (按累計 vs 訂單金額推導, 唔信舊 Status)。"""
    amt = order_amount(row)
    inv = invoice_no(row)
    receipts = list((receipts_map or {}).get(inv) or [])
    if receipts:
        paid = round(sum(r["amount"] for r in receipts), 2)
    else:
        legacy_amt, legacy_date = legacy_paid(row)
        paid = legacy_amt
        if paid:
            receipts = [{"date": legacy_date, "amount": paid,
                         "currency": clean(row.get("Currency")) or "HKD",
                         "method": clean(row.get("Payment Method"))
                         or clean(row.get("付款方法")),
                         "customer": clean(row.get("Customer"))
                         or clean(row.get("客戶")), "source": "舊紀錄"}]
    remaining = round(max(amt - paid, 0.0), 2) if amt else 0.0
    if amt and paid >= amt - 0.005:
        status = "已付"
    elif paid > 0:
        status = "部分付款"
    else:
        status = "未付"
    dates = [r["date"] for r in receipts if r["date"]]
    return {"amount": amt, "paid": paid, "remaining": remaining,
            "status": status, "receipts": receipts,
            "latest_date": max(dates) if dates else ""}
