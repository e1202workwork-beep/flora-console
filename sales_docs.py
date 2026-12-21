"""Sales 文件生成: Service invoice / 送貨單 / 棺材 invoice / 生產送貨清單。

版式跟 Eric 2026-12-18 上載嘅兩個 Excel:
- PNP_new_invoice__2.xlsx: inv_checklist (一行一張 invoice, Item 1..22),
  inv / delivery note 兩頁版式 (客戶抬頭、Item/Description/Unit Price/Qty/
  Amount、Sub-total/Total、Payment due; 送貨單冇價錢, 有 DE# 同簽收欄)。
  AllDesk 表格改為一行一個 item, 同一個 Invoice No. 嘅行自動合併成一張單,
  唔使開 22 組欄。
- LAHK_INVOICE-JOSIE_3.xlsx: 棺checklist 欄位、棺 price list (2025-04-01
  新價)、棺 invoice 明細、棺 生產單 (確認生產清單/送貨清單)。

計價公式跟棺checklist 原公式:
  unit price = (款式+箱形+尺寸+把手+瞻仰鏡架+名牌+襯布+保護套+轉運站
                - (款式價=2100 時扣返尺寸價)) * 數量
注意: price list 寫名牌要=150, 但 checklist 公式實際計 100
  (=IF(NOT(J="不要"),100,0))。呢度跟 checklist 實際計法 (100),
  唔擅自改價; 要改 150 話聲 Eric 決定。

公司銀行/付款指示唔寫入程式碼: repo 係公開, 銀行戶口唔可以入公開碼。
文件只出 Payment Terms / Payment due, 銀行資料等 Admin 設定可填先加。
所有用戶輸入一律 html.escape, 唔俾儲存格內容變成 HTML 注入。
"""
import html

# --- 棺 price list (2025-04-01 新價) ---
_STYLE_3400 = ["自然", "紅木", "榆木", "橡木", "桃木", "白蠟木", "樺木",
               "櫻桃木", "紅桃木", "柳木", "楓木", "核桃木", "潔白無瑕"]
_STYLE_4200 = ["指定顏色", "盎然玫瑰", "花團錦簇", "門庭蒂落", "金色十字架",
               "夕陽西下", "音之動感", "聖母之殤", "樹而靜息", "仙子百合",
               "水平如鏡", "自由音律", "水中花", "化蝶", "萬花之王",
               "水墨丹青", "駕鶴西遊", "杏之花", "八駿圖", "念佛往生", "萬壽無疆", "永生",
               "萬物之光", "睡蓮", "安詳泰然", "荷花仙子"]
_STYLE_3800 = ["秋菊綻放", "無言感激"]
_STYLE_2100 = ["蝶影飛舞", "長頸鹿之吻", "親親小熊", "小動物", "愛心小熊",
               "萬千寵愛", "安睡天使", "睡熊寶寶", "小百合", "嘟嘟小火車",
               "閃爍星光", "小山坡"]
STYLE_PRICE = {**{s: 3400 for s in _STYLE_3400},
               **{s: 4200 for s in _STYLE_4200},
               **{s: 3800 for s in _STYLE_3800},
               **{s: 2100 for s in _STYLE_2100},
               "個性化特製棺": 8200}
BOX_PRICE = {"日箱": 0, "欖箱": 200, "日箱 (加大)": 1100, "欖箱 (加大)": 1300}
SIZE_PRICE = {"中碼": 0, "大碼": 0, "加大碼": 1100, "加加大碼": 4000,
              "640*310*230mm": 2100, "1240*450*310mm": 4200,
              "300*240*240mm": 1800}
MIRROR_PRICE = {"要": 500, "加大": 500, "不要": 0}
COVER_PRICE = {"M": 300, "L": 300, "沒有": 0}
NAMEPLATE_PRICE = 100  # checklist 公式實際計法; price list 寫 150, 待 Eric 確認
TRANSFER_PRICE = 300   # 轉運站「需要」


def _s(row, *keys):
    for k in keys:
        v = row.get(k, "")
        if v is not None and str(v).strip() not in ("", "nan", "NaT", "None"):
            return str(v).strip()
    return ""


def _num(value, default=0.0):
    try:
        return float(str(value).replace(",", "").replace("HKD", "").strip())
    except (TypeError, ValueError):
        return default


def _money(value, currency=""):
    text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{currency} {text}".strip()


def casket_breakdown(row):
    """回傳 (明細 [(項目, 選擇, 金額)], 單價, 警告 list)。金額跟 checklist 公式。"""
    style = _s(row, "款式")
    box = _s(row, "箱形", "箱形$")
    size = _s(row, "尺寸", "尺寸$")
    mirror = _s(row, "瞻仰鏡架", "瞻仰鏡架$")
    plate = _s(row, "名牌", "名牌$")
    cover = _s(row, "棺材保護套", "保護套$", "棺材保護套$")
    transfer = _s(row, "轉運站/送貨", "轉運站/送貨地址$", "轉運站")
    warnings = []

    def price(table, choice, label):
        if not choice:
            return 0
        if choice not in table:
            warnings.append(f"{label}「{choice}」唔喺 price list, 計 0, 請人手核對")
            return 0
        return table[choice]

    style_p = price(STYLE_PRICE, style, "款式")
    size_p = price(SIZE_PRICE, size, "尺寸")
    lines = [
        (style or "款式", style, style_p),
        ("箱形", box, price(BOX_PRICE, box, "箱形")),
        ("尺寸", size, size_p),
        ("瞻仰鏡架", mirror, price(MIRROR_PRICE, mirror, "瞻仰鏡架")),
        ("名牌", plate, NAMEPLATE_PRICE if plate and plate != "不要" else 0),
        ("棺材保護套", cover, price(COVER_PRICE, cover, "保護套")),
        ("中轉站", transfer, TRANSFER_PRICE if transfer == "需要" else 0),
    ]
    unit = sum(p for _, _, p in lines)
    if style_p == 2100:
        # checklist 原公式: 2100 款 (寵物棺) 扣返尺寸價, 唔重複計
        unit -= size_p
    return lines, unit, warnings


def casket_total(row):
    _, unit, warnings = casket_breakdown(row)
    qty = _num(_s(row, "數量"), 1) or 1
    return unit, unit * qty, warnings


def service_line_amount(row):
    amt = _s(row, "Amt", "Amount")
    if amt:
        return _num(amt)
    return _num(_s(row, "Unit Price")) * (_num(_s(row, "Qty"), 1) or 1)


_CSS = """
<style>
@page { size: A4; margin: 18mm; }
body { font-family: "Noto Sans TC", "Microsoft JhengHei", sans-serif;
       color: #222; font-size: 14px; line-height: 1.5; }
h1 { text-align: center; letter-spacing: 4px; font-size: 26px; }
.head { display: flex; justify-content: space-between; }
.head table { border: none; } .head td { padding: 1px 8px 1px 0; }
table.items { width: 100%; border-collapse: collapse; margin-top: 16px; }
table.items th, table.items td { border: 1px solid #999; padding: 6px 8px;
  text-align: left; vertical-align: top; }
table.items td.num, table.items th.num { text-align: right; }
.total { text-align: right; margin-top: 10px; font-size: 16px; }
.sign { display: flex; justify-content: space-between; margin-top: 70px; }
.sign div { width: 42%; border-top: 1px solid #333; padding-top: 6px; }
.note { color: #555; font-size: 12px; }
</style>
"""


def _doc(title, body):
    return (f"<!DOCTYPE html><html lang='zh-Hant'><head><meta charset='utf-8'>"
            f"<title>{html.escape(title)}</title>{_CSS}</head>"
            f"<body>{body}</body></html>")


def _customer_head(row, date_label, date_value, inv_no, extra=""):
    e = html.escape
    left = "".join(
        f"<tr><td>{label}</td><td>{e(value)}</td></tr>"
        for label, value in [
            ("Customer:", _s(row, "Customer", "客戶")),
            ("Address:", " ".join(x for x in [_s(row, "Address", "地址"),
                                              _s(row, "Address 2")] if x)),
            ("Country:", _s(row, "Country")),
            ("Tel.:", _s(row, "Tel", "電話", "聯絡電話")),
            ("Email:", _s(row, "Email")),
            ("Attn:", _s(row, "Attn", "Attention", "聯絡人")),
        ] if value)
    right = (f"<tr><td>{e(date_label)}</td><td>{e(date_value)}</td></tr>"
             f"<tr><td>INV#:</td><td>{e(inv_no)}</td></tr>{extra}")
    return (f"<div class='head'><table>{left}</table>"
            f"<table>{right}</table></div>")


def service_invoice_html(rows):
    """rows: 同一個 Invoice No. 嘅所有 item 行 (dict list)。"""
    first = rows[0]
    currency = _s(first, "Currency") or "HKD"
    inv_no = _s(first, "Invoice No.")
    body_rows, total = [], 0.0
    for i, r in enumerate(rows, 1):
        amt = service_line_amount(r)
        total += amt
        desc = _s(r, "Description")
        general = _s(r, "General description", "General description of the inv")
        if general and i == 1:
            desc = f"{general}\n{desc}".strip()
        body_rows.append(
            f"<tr><td>{html.escape(_s(r, 'Item') or str(i) + '.')}</td>"
            f"<td>{html.escape(desc).replace(chr(10), '<br>')}</td>"
            f"<td class='num'>{_money(_num(_s(r, 'Unit Price')))}</td>"
            f"<td class='num'>{html.escape(_s(r, 'Qty') or '1')}</td>"
            f"<td class='num'>{_money(amt)}</td></tr>")
    due = _s(first, "Payment due", "Payment Terms", "Due Date")
    body = (
        _customer_head(first, "Date:", _s(first, "Invoice Date"), inv_no)
        + "<h1>Invoice</h1>"
        + "<table class='items'><tr><th>Item</th><th>Description</th>"
          f"<th class='num'>Unit Price ({html.escape(currency)})</th>"
          f"<th class='num'>Qty</th><th class='num'>Amount ({html.escape(currency)})</th></tr>"
        + "".join(body_rows) + "</table>"
        + f"<div class='total'>Sub-total: {_money(total, currency)}<br>"
          f"<strong>Total: {_money(total, currency)}</strong></div>"
        + (f"<p>Payment due on: {html.escape(due)}</p>" if due else "")
        + "<p>Payment Terms: Remit payment on specified date.</p>"
        + "<div class='sign'><div>Authorized Signature / Stamp</div><div></div></div>")
    return _doc(f"Invoice {inv_no}", body), total


def service_delivery_html(rows):
    """送貨單跟 Excel delivery note: 冇價錢, 有 DE# 同簽收欄。"""
    first = rows[0]
    inv_no = _s(first, "Invoice No.")
    de_no = _s(first, "Delivery Note No.", "DE#") or (f"DE_{inv_no}" if inv_no else "")
    extra = f"<tr><td>DE#:</td><td>{html.escape(de_no)}</td></tr>" if de_no else ""
    body_rows = []
    for i, r in enumerate(rows, 1):
        desc = _s(r, "Description")
        body_rows.append(
            f"<tr><td>{html.escape(_s(r, 'Item') or str(i) + '.')}</td>"
            f"<td>{html.escape(desc).replace(chr(10), '<br>')}</td>"
            f"<td class='num'>{html.escape(_s(r, 'Qty') or '1')}</td></tr>")
    body = (
        _customer_head(first, "Date:", _s(first, "Invoice Date"), inv_no, extra)
        + "<h1>Delivery Note 送貨單</h1>"
        + "<table class='items'><tr><th>Item</th><th>Description</th>"
          "<th class='num'>Qty</th></tr>"
        + "".join(body_rows) + "</table>"
        + "<div class='sign'><div>Authorized Signature / Stamp</div>"
          "<div>Goods received by<br><br>Signature / Stamp<br>Date:</div></div>")
    return _doc(f"Delivery Note {de_no or inv_no}", body)


def casket_invoice_html(rows):
    """棺 invoice: 每行一副棺, 明細逐項列價, 加送貨資料。"""
    first = rows[0]
    inv_no = _s(first, "INV NO.", "Invoice No.")
    sections, total = [], 0.0
    for i, r in enumerate(rows, 1):
        lines, unit, _ = casket_breakdown(r)
        qty = _num(_s(r, "數量"), 1) or 1
        total += unit * qty
        detail = "".join(
            f"<tr><td>{html.escape(label)}</td><td>{html.escape(choice)}</td>"
            f"<td class='num'>{'HKD ' + _money(p) if p else '不適用'}</td></tr>"
            for label, choice, p in lines if choice or p)
        spec = " / ".join(x for x in [_s(r, "箱形", "箱形$"), _s(r, "尺寸", "尺寸$"),
                                       f"把手:{_s(r, '把手')}" if _s(r, "把手") else "",
                                       f"瞻仰鏡架:{_s(r, '瞻仰鏡架', '瞻仰鏡架$')}" if _s(r, "瞻仰鏡架", "瞻仰鏡架$") else "",
                                       f"名牌:{_s(r, '名牌', '名牌$')}" if _s(r, "名牌", "名牌$") else "",
                                       f"襯布:{_s(r, '襯布')}" if _s(r, "襯布") else ""] if x)
        deceased = _s(r, "先人名字")
        sections.append(
            f"<h3>{i}. {html.escape(_s(r, '款式'))} x {qty:g}"
            f"{'　' + html.escape(deceased) if deceased else ''}</h3>"
            f"<p class='note'>{html.escape(spec)}</p>"
            f"<table class='items'><tr><th>明細</th><th>選擇</th>"
            f"<th class='num'>金額</th></tr>{detail}"
            f"<tr><td colspan='2'>小計 (單價 {_money(unit, 'HKD')} x {qty:g})</td>"
            f"<td class='num'>{_money(unit * qty, 'HKD')}</td></tr></table>")
    delivery = "".join(
        f"<tr><td>{label}</td><td>{html.escape(value)}</td></tr>"
        for label, value in [
            ("公司名稱:", _s(first, "客戶", "Customer")),
            ("聯絡人:", _s(first, "聯絡人")),
            ("聯絡電話:", _s(first, "電話", "聯絡電話", "Tel")),
            ("送貨地址:", (_s(first,"中轉站地址") or _s(first, "送貨地址"))), ("開放時間:", _s(first,"中轉站開放時間")),
            ("送貨日期:", " ".join(x for x in [_s(first, "送貨日期"),
                                               _s(first, "時間 (如有)", "時間")] if x)),
            ("提貨日期:", _s(first, "提貨日期")),
        ] if value)
    body = (
        _customer_head(first, "Date:", _s(first, "Date of INV", "訂購日期"), inv_no)
        + "<h1>INVOICE</h1>" + "".join(sections)
        + f"<div class='total'><strong>Total: {_money(total, 'HKD')}</strong></div>"
        + (f"<h3>送貨資料</h3><table>{delivery}</table>" if delivery else "")
        + "<p>Payment Terms: Remit payment on specified date.</p>"
        + "<div class='sign'><div>Authorized Signature / Stamp</div><div></div></div>")
    return _doc(f"Invoice {inv_no}", body), total


def casket_production_html(rows):
    """棺 生產單: 確認生產清單/送貨清單, 冇價錢, 有簽收欄。"""
    first = rows[0]
    body_rows = []
    total_qty = 0.0
    for r in rows:
        qty = _num(_s(r, "數量"), 1) or 1
        total_qty += qty
        cells = [_s(r, "款式"), _s(r, "箱形", "箱形$"), _s(r, "瞻仰鏡架", "瞻仰鏡架$"),
                 _s(r, "把手"), _s(r, "襯布"), _s(r, "尺寸", "尺寸$"),
                 f"{qty:g}", _s(r, "名牌", "名牌$"),
                 " ".join(x for x in [_s(r, "先人名字"), _s(r, "Remarks")] if x)]
        body_rows.append("<tr>" + "".join(
            f"<td>{html.escape(c)}</td>" for c in cells) + "</tr>")
    head = "".join(
        f"<tr><td>{label}</td><td>{html.escape(value)}</td></tr>"
        for label, value in [
            ("確認日期:", _s(first, "訂購日期")),
            ("Order No.:", _s(first, "生產單編號")),
            ("送貨日期:", " ".join(x for x in [_s(first, "送貨日期"),
                                               _s(first, "時間 (如有)", "時間")] if x)),
            ("客戶:", _s(first, "客戶", "Customer")),
            ("聯絡人:", _s(first, "聯絡人")),
            ("聯絡電話:", _s(first, "電話", "聯絡電話", "Tel")),
            ("送貨地址:", (_s(first,"中轉站地址") or _s(first, "送貨地址"))), ("開放時間:", _s(first,"中轉站開放時間")),
            ("提貨日期:", _s(first, "提貨日期")),
        ] if value)
    body = (
        f"<table>{head}</table><h1>確認生產清單 / 送貨清單</h1>"
        "<table class='items'><tr><th>項目</th><th>箱形</th><th>瞻仰鏡架</th>"
        "<th>把手</th><th>襯布</th><th>尺寸</th><th>數量</th><th>名牌</th>"
        "<th>備註</th></tr>" + "".join(body_rows)
        + f"<tr><td colspan='6'>共</td><td>{total_qty:g}</td><td colspan='2'></td></tr></table>"
        "<p class='note'>* 客戶有責任在收貨時即時驗貨。</p>"
        "<div class='sign'><div>Authorized Signature / Stamp</div>"
        "<div>客人簽署及公司蓋印<br><br>收貨日期:</div></div>")
    return _doc("生產單 / 送貨清單", body)
