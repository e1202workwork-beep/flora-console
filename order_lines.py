"""Sales order 明細行: 一張單多行 description, 每行自己價錢。

訂單表 (Sales) 係表頭, Amt 係明細合計快取, 查詢/總覽/收款照舊用 Amt,
總額唔變。真源係 Drive「訂單明細」表, 以訂單 Transaction ID 綁定
(改 Invoice No. 唔會甩), Invoice No./Customer/日期/貨幣係快取方便查詢。
舊單未有明細: 用舊 Description/Item + Qty + Unit Price 合成一行,
冇 description 就「其他」帶原總額, 唔會唔見數; 儲存嗰陣自動遷移成明細。
"""
import math
import re

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
from collections import defaultdict

LINE_TABLE = "訂單明細"
LINE_COLS = ["訂單Transaction ID", "Invoice No.", "Customer", "Invoice Date",
             "Currency", "行號", "Item", "Description", "Qty", "Unit Price",
             "Amt", "來源", "備註"]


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


def fmt(v):
    return f"{round(num(v), 2):,.2f}"


def qty_fmt(v):
    q = num(v)
    return f"{q:g}" if q else ""


def line_amount(line):
    """每行金額 = Qty x Unit Price; 冇單價先用儲存 Amt (舊單遷移)。"""
    qty, price = num(line.get("Qty")), num(line.get("Unit Price"))
    if price:
        return round((qty or 1) * price, 2)
    return round(num(line.get("Amt")), 2)


def is_blank_line(line):
    """空白明細行: 冇 item、冇真 description（空或佔位「其他」）、
    冇單價、金額 0。呢啲行係表單加行/舊數據留低嘅空行，
    唔可以當「其他 1 x 0.00」計入合計覆寫訂單金額。
    有真 description 嘅 0 元行（免費項目）唔算空白，保留。"""
    if not isinstance(line, dict):
        return True
    desc = clean(line.get("Description")) or clean(line.get("描述"))
    item = clean(line.get("Item")) or clean(line.get("項目"))
    if item or (desc and desc != "其他"):
        return False
    return not num(line.get("Unit Price")) and not line_amount(line)


def meaningful_lines(lines):
    """剔走空白行後 normalize，行號重排。"""
    kept = [l for l in (lines or []) if not is_blank_line(l)]
    return [normalize_line(l, i + 1) for i, l in enumerate(kept)]


def normalize_line(line, idx=1):
    qty = num(line.get("Qty")) or 1
    price = num(line.get("Unit Price"))
    amt = line_amount(line)
    if not price and amt:
        price = round(amt / qty, 2)
    return {
        "行號": str(idx),
        "Item": clean(line.get("Item")) or clean(line.get("項目")),
        "Description": clean(line.get("Description")) or clean(line.get("描述"))
                       or clean(line.get("Item")) or clean(line.get("項目"))
                       or "其他",
        "Qty": qty_fmt(qty),
        "Unit Price": fmt(price) if price else "",
        "Amt": fmt(amt) if amt else "0.00",
    }


def legacy_line(order):
    """舊單一行遷移: 有 description 用返, 冇就「其他」帶原總額。"""
    desc = clean(order.get("Description")) or clean(order.get("Item")) \
        or clean(order.get("General description")) or "其他"
    item = clean(order.get("Item"))
    qty = num(order.get("Qty")) or 1
    price = num(order.get("Unit Price"))
    amt = num(order.get("Amt")) or num(order.get("金額")) or num(order.get("Total"))
    if not amt and price:
        amt = round(qty * price, 2)
    if not price and amt:
        price = round(amt / qty, 2)
    return normalize_line({"Item": item, "Description": desc, "Qty": qty,
                           "Unit Price": price, "Amt": amt}, 1)


def lines_by_tx(rows):
    out = defaultdict(list)
    for r in rows or []:
        tx = clean(r.get("訂單Transaction ID")) or clean(r.get("Transaction ID"))
        if not tx:
            continue
        out[tx].append(r)
    for tx in out:
        out[tx].sort(key=lambda r: num(r.get("行號")) or 999)
    return dict(out)


def order_lines(order, lines_map=None):
    """回傳呢張單嘅明細 (normalized); 未有明細就舊單合成一行。"""
    tx = clean(order.get("Transaction ID"))
    rows = list((lines_map or {}).get(tx) or [])
    kept = meaningful_lines(rows)
    if kept:
        return kept
    # 明細表只有空白行 = 未有真明細，用舊單金額合成一行，唔好出「其他 0.00」
    return [legacy_line(order)]


def collect_order_lines(order, line_rows=None, sibling_orders=None):
    """表單載入一張單全部明細, 唔好只出第一項。

    次序: (1) 明細表跟呢行 Transaction ID; (2) 明細表跟同一 Invoice No.
    (舊數據明細可能掛住同單另一行嘅 ID); (3) 同一 Invoice No. 喺訂單表
    有幾行 (舊做法一行一項), 每行合成一項; (4) 舊單合成一行。
    回傳 (lines, merged_siblings): merged_siblings=True 代表明細嚟自
    同單其他行, 儲存嗰陣要合併成一行表頭, 唔好重複計總額。
    """
    tx = clean(order.get("Transaction ID"))
    inv = clean(order.get("Invoice No."))
    rows = list(line_rows or [])
    by_tx = [r for r in rows
             if clean(r.get("訂單Transaction ID")) == tx and tx]
    siblings = [o for o in (sibling_orders or [])
                if inv and clean(o.get("Invoice No.")) == inv]
    # 空白明細行（其他/0.00 佔位）唔算真明細，先剔走再判斷來源，
    # 唔係兩行空行會遮住舊單金額，合計變 0 覆寫 Amt。
    by_tx = [r for r in by_tx if not is_blank_line(r)]
    if len(by_tx) > 1 or (by_tx and len(siblings) <= 1):
        by_tx.sort(key=lambda r: num(r.get("行號")) or 999)
        return meaningful_lines(by_tx), False
    if inv:
        by_inv = [r for r in rows if clean(r.get("Invoice No.")) == inv
                  and not is_blank_line(r)]
        if len(by_inv) > len(by_tx):
            by_inv.sort(key=lambda r: (num(r.get("行號")) or 999,
                                       clean(r.get("訂單Transaction ID"))))
            return meaningful_lines(by_inv), len(siblings) > 1
    if len(siblings) > 1:
        kept = meaningful_lines([legacy_line(o) for o in siblings])
        if kept:
            return kept, True
    if by_tx:
        return meaningful_lines(by_tx[:1]), False
    return [legacy_line(order)], False


def lines_total(lines):
    return round(sum(line_amount(l) for l in lines or []), 2)


def apply_lines_to_order(order, lines):
    """明細合計寫返表頭快取: Amt=合計, Description/Qty/Unit Price=第一行
    (兼容舊查詢/CSV), General description 冇就用第一行。回傳新 dict。"""
    # 空白/佔位行唔計入合計；全部係空行就用舊單金額合成一行，
    # 唔好用合計 0 覆寫表頭 Amt（用戶真係填咗免費項目 description 先尊重 0）。
    lines = meaningful_lines(lines) or [legacy_line(order)]
    out = dict(order)
    total = lines_total(lines)
    out["Amt"] = fmt(total)
    first = lines[0]
    out["Description"] = first["Description"]
    out["Item"] = first.get("Item") or first["Description"]
    out["Qty"] = first["Qty"]
    out["Unit Price"] = first["Unit Price"]
    if not clean(out.get("General description")):
        out["General description"] = first["Description"]
    return out, lines, total


def line_rows_for_table(order, lines, source="手動輸入"):
    """明細寫入「訂單明細」表嘅行 (連表頭快取)。"""
    tx = clean(order.get("Transaction ID"))
    rows = []
    for i, l in enumerate(meaningful_lines(lines)):
        n = l
        rows.append({
            "訂單Transaction ID": tx,
            "Invoice No.": clean(order.get("Invoice No.")),
            "Customer": clean(order.get("Customer")) or clean(order.get("客戶")),
            "Invoice Date": clean(order.get("Invoice Date"))[:10],
            "Currency": clean(order.get("Currency")) or "HKD",
            **n, "來源": source, "備註": "",
        })
    return rows


def expand_order_rows(order, lines):
    """Invoice/送貨單用: 表頭欄位 + 每行明細欄位, 一行一個 item。"""
    out = []
    for i, l in enumerate(meaningful_lines(lines) or [legacy_line(order)]):
        n = l
        row = dict(order)
        row.update({"Item": n.get("Item") or f"{i + 1}.",
                    "Description": n["Description"],
                    "Qty": n["Qty"], "Unit Price": n["Unit Price"],
                    "Amt": n["Amt"]})
        out.append(row)
    return out or [dict(order)]


def product_sales(orders, line_rows, period_ok=None):
    """按 Description 彙總銷售: {desc: {amount, qty, orders, currency}}。
    未有明細嘅舊單用合成一行計, 總額同訂單表對得返。"""
    lmap = lines_by_tx(line_rows)
    agg = {}
    for order in orders or []:
        if period_ok is not None and not period_ok(order):
            continue
        cur = (clean(order.get("Currency")) or "HKD").upper()
        for l in order_lines(order, lmap):
            desc = l["Description"]
            a = agg.setdefault(desc, {"amount": 0.0, "qty": 0.0, "lines": 0,
                                      "currency": cur, "invoices": set()})
            a["amount"] = round(a["amount"] + line_amount(l), 2)
            a["qty"] += num(l["Qty"]) or 1
            a["lines"] += 1
            inv = clean(order.get("Invoice No."))
            if inv:
                a["invoices"].add(inv)
    for a in agg.values():
        a["orders"] = len(a.pop("invoices"))
    return agg


# ---------- 刪除訂單（表頭 + 明細一齊刪，權限 + audit） ----------
def can_delete_order(perm, is_admin=False):
    """刪除訂單要部門「可編輯」或管理員；只讀/無權限唔俾刪。"""
    return bool(is_admin) or clean(perm) == "可編輯"


def delete_order_rows(orders, line_rows, tx):
    """按 Transaction ID 刪一張訂單表頭同佢全部明細。
    回傳 (kept_orders, kept_lines, deleted_order, deleted_lines)；
    搵唔到 deleted_order=None，原表原樣回傳，唔會誤刪其他單。"""
    tx = clean(tx)
    orders = list(orders or [])
    line_rows = list(line_rows or [])
    deleted = next((o for o in orders
                    if tx and clean(o.get("Transaction ID")) == tx), None)
    if deleted is None:
        return orders, line_rows, None, []
    kept_orders = [o for o in orders
                   if clean(o.get("Transaction ID")) != tx]
    deleted_lines = [r for r in line_rows
                     if clean(r.get("訂單Transaction ID")) == tx]
    kept_lines = [r for r in line_rows
                  if clean(r.get("訂單Transaction ID")) != tx]
    return kept_orders, kept_lines, deleted, deleted_lines


def delete_order_audit(dept, order, deleted_lines):
    """audit 明細：邊張單、邊個客、幾多錢、刪咗幾多行明細。"""
    order = order or {}
    inv = clean(order.get("Invoice No.")) or clean(order.get("INV NO.")) \
        or "（未填單號）"
    cust = clean(order.get("Customer")) or clean(order.get("客戶")) or "（未填客戶）"
    amt = num(order.get("Amt")) or num(order.get("總額(自動)")) \
        or num(order.get("總額（自動）"))
    if not amt and deleted_lines:
        amt = lines_total(meaningful_lines(deleted_lines))
    cur = clean(order.get("Currency")) or "HKD"
    _meaningful = meaningful_lines(deleted_lines or [])
    _count = len(_meaningful) if _meaningful else len(deleted_lines or [])
    return (f"{dept} 刪除訂單 {inv}｜客戶 {cust}｜{cur} {fmt(amt)}"
            f"｜明細 {_count} 行"
            f"｜Transaction ID {clean(order.get('Transaction ID'))}")


def delete_line_count(order, line_rows=None, sibling_orders=None):
    """刪除確認明細行數真源: 同表單載入 collect_order_lines 一致
    (TX 明細/同 Invoice 明細/同單多行/舊單合成一行), 空白行唔計。"""
    lines, _merged = collect_order_lines(order, line_rows or [],
                                         sibling_orders or [])
    return len(meaningful_lines(lines))


def initial_editor_lines(order=None, line_rows=None, sibling_orders=None,
                         header_amount=None, header_unit_price=None):
    """開單表單明細初始行: 新增嗰陣單價預填表頭金額/單價 (有就用),
    數量預設 1, 金額即刻 = 數量 x 單價, 唔好初始 HK$0 又填唔入。
    修改嗰陣跟 collect_order_lines。回 normalized lines。"""
    order = order or {}
    if line_rows is not None or sibling_orders is not None:
        lines, _merged = collect_order_lines(
            order, line_rows or [], sibling_orders or [])
        return meaningful_lines(lines) or [normalize_line(
            {"Description": clean(order.get("Description")) or "其他",
             "Qty": 1, "Unit Price": num(header_unit_price)
             or num(header_amount) or num(order.get("Unit Price"))
             or num(order.get("Amt"))}, 1)]
    price = (num(header_unit_price) or num(header_amount)
             or num(order.get("Unit Price")) or num(order.get("Amt")))
    qty = num(order.get("Qty")) or 1
    if price and header_amount and not header_unit_price and qty > 1:
        price = round(num(header_amount) / qty, 2)
    return [normalize_line(
        {"Item": clean(order.get("Item")),
         "Description": clean(order.get("Description")),
         "Qty": qty, "Unit Price": price,
         "Amt": round(qty * price, 2) if price else 0}, 1)]


def editor_line_amount(qty, unit_price):
    """表單即時金額: 數量 x 單價, 數量空白當 1。"""
    return round((num(qty) or 1) * num(unit_price), 2)
