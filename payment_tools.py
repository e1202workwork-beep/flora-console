"""收款紀錄明細: 一張 invoice 多筆收款, 每筆獨立金額+日期。

訂單表 Paid Amount/Paid date 只係累計快取 (最新一筆日期),
真源係「收款紀錄」表。舊數據未有明細嗰陣, 用舊 Paid Amount/date
合成一筆 legacy 收款, 唔會重複計。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r15"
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
    row = row if isinstance(row, dict) else {}
    return clean(row.get("Invoice No.")) or clean(row.get("INV NO."))


def order_amount(row):
    """訂單金額統一口徑: 表頭 Amt/總額有數用表頭; 空白/0 就
    數量×單價（新單明細合計未回填表頭嗰陣列表唔好出 0）。"""
    row = row if isinstance(row, dict) else {}
    for c in ("Amt", "總額(自動)", "總額（自動）", "金額", "Total"):
        if num(row.get(c)):
            return round(num(row.get(c)), 2)
    qty = num(row.get("Qty")) or num(row.get("數量"))
    price = (num(row.get("Unit Price")) or num(row.get("單價(自動)"))
             or num(row.get("單價（自動）")) or num(row.get("單價")))
    if qty and price:
        return round(qty * price, 2)
    return 0.0


DUE_COLS = ("Payment due", "付款到期日", "到期日", "付款到期", "Due Date")


def due_date_text(row):
    """付款到期日/條款: 邊個欄名有值就用邊個（表單 Payment due、
    舊表付款到期日/到期日都認，查詢唔好空白）。"""
    row = row if isinstance(row, dict) else {}
    for c in DUE_COLS:
        if clean(row.get(c)):
            return clean(row.get(c))
    return ""


def sync_due_alias(row):
    """回傳 copy: Payment due/付款到期日/到期日 三個名互相補齊，
    俾查詢引擎（認唔同欄名）都搵到表單保存嘅到期日。"""
    out = dict(row) if isinstance(row, dict) else {}
    due = due_date_text(out)
    if due:
        for c in ("Payment due", "付款到期日", "到期日"):
            if not clean(out.get(c)):
                out[c] = due
    return out


def legacy_paid(row):
    row = row if isinstance(row, dict) else {}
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
        if not isinstance(r, dict):
            continue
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


def sync_payment_fields(row, receipts_map=None):
    """回傳 copy: Paid Amount/Paid date/Status 同收款明細一致。

    部分付款唔可以寫「已付」: 狀態一律按累計已收 vs 訂單金額推導;
    Paid Amount = 累計已收, Paid date = 最新一筆收款日期。
    已有嘅別名欄（付款金額/已收金額/付款日期/狀態）一併同步,
    冇嘅唔新增, 唔改表 schema。"""
    out = sync_due_alias(row)
    st = payment_state(out, receipts_map)
    paid_txt = f"{st['paid']:,.2f}" if st["paid"] else ""
    out["Paid Amount"] = paid_txt
    out["Paid date"] = st["latest_date"]
    out["Status"] = st["status"]
    for c in ("付款金額", "已收金額"):
        if c in out:
            out[c] = paid_txt
    if "付款日期" in out:
        out["付款日期"] = st["latest_date"]
    if "狀態" in out:
        out["狀態"] = st["status"]
    if "Paid" in out:
        out["Paid"] = "Y" if st["status"] == "已付" else ""
    return out


# ---------- 待確認收款孤兒紀錄 ----------
def split_pending_invoices(text):
    """待確認「單號」欄拆單號: 逗號/分號/頓號分隔。"""
    return [x.strip() for x in re.split(r"[,，;；、]", clean(text))
            if x.strip()]


def pending_orphans(rows, known_invoices):
    """孤兒 = 未確認 + 單號空白或全部單號喺訂單表搵唔到
    （訂單已刪/入錯單號，永遠配唔到銀行紀錄）。
    回傳 [(index, row), ...]，index 係 rows 入面位置。"""
    known = {clean(v) for v in (known_invoices or []) if clean(v)}
    out = []
    for i, r in enumerate(rows or []):
        if not isinstance(r, dict):
            continue
        if clean(r.get("狀態")) == "已確認":
            continue
        invs = split_pending_invoices(r.get("單號"))
        if not invs or not any(v in known for v in invs):
            out.append((i, r))
    return out


def cleanup_pending_orphans(rows, known_invoices):
    """清理待確認孤兒: 回傳 (kept, removed)，原順序、原 dict 唔改。

    只清未確認 + 單號空白/全部搵唔到 + 有實際內容嘅行；已確認永遠
    保留（就算單號之後搵唔到，入賬紀錄唔可以靜默消失），多單號
    有一張搵得返就保留，空白佔位行唔當孤兒刪（唔刪空氣）。
    caller 負責權限檢查、確認、audit 同儲存。"""
    orphan_idx = {i for i, r in pending_orphans(rows, known_invoices)
                  if any(clean(r.get(c)) for c in
                         ("客戶", "單號", "金額", "日期", "方法", "備註"))}
    kept = [r for i, r in enumerate(rows or []) if i not in orphan_idx]
    removed = [r for i, r in enumerate(rows or []) if i in orphan_idx]
    return kept, removed


def can_delete_pending(perm, is_admin=False):
    """刪待確認孤兒要 Finance「可編輯」或管理員；只讀/無唔俾。"""
    return bool(is_admin) or clean(perm) == "可編輯"


def delete_pending_audit(row):
    """刪除 audit 文字: 單號/客戶/金額/日期/方法/TX，刪完查得返。"""
    row = row if isinstance(row, dict) else {}
    return (f"單號 {clean(row.get('單號')) or '（空白）'}｜"
            f"客戶 {clean(row.get('客戶')) or '（未填）'}｜"
            f"{clean(row.get('貨幣')) or 'HKD'} {clean(row.get('金額')) or '0'}｜"
            f"日期 {clean(row.get('日期')) or '（未填）'}｜"
            f"方法 {clean(row.get('方法')) or '（未填）'}｜"
            f"TX {clean(row.get('Transaction ID')) or '（無）'}")
