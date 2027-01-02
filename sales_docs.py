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
    transfer = _s(row, "中轉站", "轉運站/送貨", "轉運站/送貨地址$", "轉運站")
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
        ("中轉站", transfer, TRANSFER_PRICE if transfer else 0),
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
    """行金額: 儲存 Amt 非零就係嗰行實際金額 (折扣/調整後),
    Amt 係 0.00 佔位先用 Qty x Unit Price。"""
    amt = _num(_s(row, "Amt", "Amount"))
    if amt:
        return round(amt, 2)
    return round(_num(_s(row, "Unit Price"))
                 * (_num(_s(row, "Qty"), 1) or 1), 2)


def document_total(rows, dept="Sales", order_total=None):
    """生成文件總額真源: 有訂單總額就跟訂單 (差額出調整行, 唔靜默
    改數); 冇就明細合計 / 棺材 casket_total。"""
    if order_total:
        return round(_num(order_total), 2)
    rows = list(rows or [])
    if dept == "Sales棺材":
        return round(sum(casket_total(r)[1] for r in rows), 2)
    return round(sum(service_line_amount(r) for r in rows), 2)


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


def service_invoice_html(rows, order_total=None):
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
    _order_total = document_total(rows, "Sales", order_total)
    if order_total and abs(_order_total - total) >= 0.005:
        _adj = round(_order_total - total, 2)
        body_rows.append(
            f"<tr><td></td><td>調整／折扣</td>"
            f"<td class='num'></td><td class='num'></td>"
            f"<td class='num'>{_money(_adj)}</td></tr>")
        total = _order_total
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


# --- 跟用戶 template 出 Excel + PDF ---
# 用戶 template (lahk_inv_template.xlsx) 冇 {{}} 標記, 入面係連去外部
# workbook 嘅 VLOOKUP/INDEX 公式 ([1]customer / [1]棺checklist), 喺
# AllDesk 下載落嚟會全部斷晒, 仲留住舊單號。呢度按 template 固定格位
# 將選中嗰張單嘅資料直接填入, 版式/字體/圖片/付款指示原封不動保留,
# 只清走外部公式同雜項格。Template 本身唔入公開 repo (有銀行資料),
# 由 app 上載一次存 Drive Confidential, 之後自動載入。

def _parse_date(value):
    import datetime as _dt
    text = _s({"v": value}, "v")
    if not text:
        return ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y"):
        try:
            return _dt.datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return text


def _fill_casket_sheet(ws, row, customer):
    customer = customer or {}
    def c(*keys):
        return _s(customer, *keys)
    lines, unit, _warnings = casket_breakdown(row)
    price = {label: p for label, _choice, p in lines}
    qty = _num(_s(row, "數量"), 1) or 1
    station = _s(row, "中轉站")
    station_addr = _s(row, "中轉站地址")
    station_hours = _s(row, "中轉站開放時間")
    delivery_addr = station_addr.lstrip("YN ").strip() if station_addr else ""
    delivery_addr = delivery_addr or _s(row, "送貨地址") or c("送貨地址", "地址")
    if station and station_hours:
        delivery_addr = f"{delivery_addr}（開放時間：{station_hours}）"
    deceased = _s(row, "先人名字")
    values = {
        "D9": c("英文公司名稱", "客戶名稱") or _s(row, "客戶", "Customer"),
        "D10": c("英文地址", "地址") or _s(row, "Address", "地址"),
        "L9": _parse_date(_s(row, "Date of INV", "訂購日期")),
        "L10": _s(row, "INV NO.", "Invoice No."),
        "D12": c("國家/地區") or _s(row, "Country"),
        "D13": _s(row, "電話", "聯絡電話", "Tel") or c("電話", "聯絡電話"),
        "D14": c("電郵") or _s(row, "Email"),
        "D15": _s(row, "聯絡人", "Attn") or c("聯絡人"),
        "L16": qty,
        "C20": _s(row, "款式"),
        "H20": f"先人名: {deceased}" if deceased else "",
        "K20": unit,
        "L20": qty,
        "C22": _s(row, "箱形", "箱形$"),
        "D22": _s(row, "尺寸", "尺寸$"),
        "E22": _s(row, "把手"),
        "F22": _s(row, "瞻仰鏡架", "瞻仰鏡架$"),
        "G22": _s(row, "名牌", "名牌$"),
        "I22": _s(row, "襯布"),
        "C25": _s(row, "款式"),
        "E25": f"HKD {price.get(_s(row, '款式'), 0):,.0f}" if price.get(_s(row, "款式")) else "不適用",
        "E26": f"HKD {price.get('箱形', 0):,.0f}" if price.get("箱形") else "不適用",
        "E27": f"HKD {price.get('尺寸', 0):,.0f}" if price.get("尺寸") else "不適用",
        "E28": f"HKD {price.get('瞻仰鏡架', 0):,.0f}" if price.get("瞻仰鏡架") else "不適用",
        # 名牌跟系統實際計價 (100), 唔跟 template 原公式寫死嘅 150,
        # 免明細同總額對唔上; 要改 150 係價格決定, 待用戶確認。
        "E29": f"HKD {price.get('名牌', 0):,.0f}" if price.get("名牌") else "不適用",
        "E30": f"HKD {TRANSFER_PRICE:,.0f}" if station else "不適用",
        "E31": "不適用",  # 加急收費方式未定, 唔擅自計
        "E32": "不適用",
        "C34": "提貨資料" if station else "送貨資料",
        "H34": "提貨日期" if station else "送貨日期",
        "D35": c("中文公司名稱", "客戶名稱") or _s(row, "客戶", "Customer"),
        "H35": _parse_date(_s(row, "提貨日期") if station and _s(row, "提貨日期") else _s(row, "送貨日期")),
        "D36": _s(row, "聯絡人") or c("聯絡人") or "後補",
        "D37": _s(row, "電話", "聯絡電話") or c("聯絡電話", "電話") or "後補",
        "D38": delivery_addr,
        "C39": "時間:" if _s(row, "時間", "時間 (如有)") else "",
        "D39": _s(row, "時間", "時間 (如有)"),
        # 清走外部公式雜項格, 唔好留舊單資料
        "K29": "", "L29": "", "C33": "", "D33": "", "E33": "", "F33": "",
        "G33": "", "I33": "", "N36": "", "N37": "", "N39": "", "D41": "", "H36": _s(row, "時間", "時間 (如有)"),
    }
    for coord, value in values.items():
        ws[coord] = value
    # template 殘留 {{...}} 標記一律清走, 唔好出街俾客睇到
    for _row in ws.iter_rows():
        for _cell in _row:
            if isinstance(_cell.value, str) and "{{" in _cell.value and "}}" in _cell.value:
                _cell.value = ""
    ws["M20"] = "=K20*L20"
    ws["M40"] = unit * qty
    return unit * qty


def fill_invoice_template(template_bytes, rows, customer=None, dept="Sales棺材", order_total=None):
    """回傳 (xlsx_bytes, total)。棺材 template 一頁一副棺, 多行自動開多頁。"""
    import io as _io
    import openpyxl as _op
    wb = _op.load_workbook(_io.BytesIO(template_bytes))
    total = 0.0
    if dept == "Sales棺材":
        base = wb.active
        sheets = [base]
        for _ in rows[1:]:
            sheets.append(wb.copy_worksheet(base))
        for i, (ws, row) in enumerate(zip(sheets, rows)):
            if i:
                ws.title = f"{base.title}-{i + 1}"[:31]
            total += _fill_casket_sheet(ws, row, customer)
    else:
        # 其他部門 template: {{欄名}} 同常用別名標記填入第一行資料
        row = rows[0] if rows else {}
        aliases = dict(row)
        _total_lines = document_total(rows, dept, order_total)
        _detail_text = "\n".join(
            f"{i}. {_s(r, 'Description')}  x{_s(r, 'Qty') or '1'}  "
            f"@ {_money(_num(_s(r, 'Unit Price')))}  = {_money(service_line_amount(r))}"
            for i, r in enumerate(rows, 1))
        aliases.update({"客戶": _s(row, "Customer", "客戶"),
                        "發票編號": _s(row, "Invoice No.", "INV NO."),
                        "發票日期": _s(row, "Invoice Date", "Date of INV"),
                        "明細": _detail_text, "明細行": _detail_text,
                        "訂單明細": _detail_text, "Description明細": _detail_text,
                        "總額": f"{_total_lines:,.2f}", "Total": f"{_total_lines:,.2f}",
                        "Amt": f"{_total_lines:,.2f}"})
        for i, r in enumerate(rows, 1):
            for _k in ("Description", "Qty", "Unit Price", "Item"):
                aliases[f"{_k}{i}"] = _s(r, _k)
                aliases[f"{_k}_{i}"] = _s(r, _k)
            aliases[f"Amt{i}"] = f"{service_line_amount(r):,.2f}"
            aliases[f"Amt_{i}"] = f"{service_line_amount(r):,.2f}"
        for ws in wb.worksheets:
            for cells in ws.iter_rows():
                for cell in cells:
                    if isinstance(cell.value, str) and "{{" in cell.value:
                        text = cell.value
                        for key, value in aliases.items():
                            text = text.replace("{{" + str(key) + "}}", str(value or ""))
                        cell.value = text
                        if "\n" in text:
                            from copy import copy as _copy
                            _al = _copy(cell.alignment)
                            _al.wrap_text = True
                            _al.vertical = "top"
                            cell.alignment = _al
        total = document_total(rows, dept, order_total)
    out = _io.BytesIO()
    wb.save(out)
    return out.getvalue(), total


def _format_value(value, fmt):
    """跟 Excel number_format 顯示 (日期/金額/編號), 唔好自己發明格式。"""
    import datetime as _dt
    import re as _re
    fmt = str(fmt or "General")
    if isinstance(value, (_dt.datetime, _dt.date)):
        if "yyyy" in fmt and "年" in fmt:
            return value.strftime("%Y年%m月%d日")
        if "mmm" in fmt:
            return value.strftime("%-d-%b-%Y")
        if "yyyy" in fmt or "yy" in fmt:
            out = fmt
            out = _re.sub(r"\[\$[^\]]*\]", "", out)
            out = out.replace("yyyy", "%Y").replace("yy", "%y")
            out = out.replace("mm", "%m").replace("m", "%-m")
            out = out.replace("dd", "%d").replace("d", "%-d")
            out = out.replace("\\", "").replace('"', "")
            try:
                return value.strftime(out)
            except Exception:
                return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "#,##0.00" in fmt:
            text = f"{abs(value):,.2f}"
            if "$" in fmt:
                text = "$    " + text
            return f"({text})" if value < 0 else text
        if "#,##0" in fmt:
            return f"{value:,.0f}"
        if fmt.strip() == "0.":
            return f"{value:.0f}."
        if fmt.strip() in ("0", "0.0", "0.00"):
            dec = len(fmt.strip().split(".")[1]) if "." in fmt else 0
            return f"{value:.{dec}f}"
        if "%" in fmt:
            return f"{value * 100:.0f}%"
        if value == int(value):
            return f"{value:,.0f}" if abs(value) >= 10000 else f"{value:.0f}"
        return f"{value:g}"
    return str(value).replace("\\n", "\n")


def _cell_display(ws, cell, depth=0):
    import re as _re
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith("="):
        if depth > 3:
            return ""
        expr = value[1:].strip()
        m = _re.fullmatch(r"([A-Z]+\d+)", expr)
        if m:
            return _cell_display(ws, ws[m.group(1)], depth + 1)
        m = _re.fullmatch(r"([A-Z]+\d+)\s*\*\s*([A-Z]+\d+)", expr)
        if m:
            a = _num(_cell_display(ws, ws[m.group(1)], depth + 1))
            b = _num(_cell_display(ws, ws[m.group(2)], depth + 1))
            return _format_value(a * b, cell.number_format)
        m = _re.fullmatch(r"SUM\(([A-Z]+)(\d+):([A-Z]+)(\d+)\)", expr, _re.I)
        if m:
            col, r1, r2 = m.group(1), int(m.group(2)), int(m.group(4))
            return _format_value(
                sum(_num(_cell_display(ws, ws[f"{col}{r}"], depth + 1))
                    for r in range(r1, r2 + 1)), cell.number_format)
        return ""
    return _format_value(value, cell.number_format)


def workbook_to_pdf(xlsx_bytes):
    """將填好嘅 template workbook 按原版式 (欄寬/行高/合併格/字體/
    對齊/邊框/圖片) 渲染成 PDF, 同 Excel 下載同一份內容。"""
    import io as _io
    import openpyxl as _op
    from openpyxl.utils import get_column_letter, range_boundaries
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas as _canvas
    # 內嵌繁中字型 (Noto Sans TC 子集, OFL), 唔靠睇 PDF 嗰部機有冇中文字型
    import os as _os
    font = "MSung-Light"
    _font_path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                               "fonts", "NotoSansTC-subset.ttf")
    try:
        if not _os.path.exists(_font_path):
            import urllib.request as _ur
            _os.makedirs(_os.path.dirname(_font_path), exist_ok=True)
            _ur.urlretrieve("https://github.com/google/fonts/raw/main/ofl/notosanstc/NotoSansTC%5Bwght%5D.ttf", _font_path)
        from reportlab.pdfbase.ttfonts import TTFont
        pdfmetrics.registerFont(TTFont("NotoSansTC", _font_path))
        font = "NotoSansTC"
    except Exception:
        try:
            pdfmetrics.registerFont(UnicodeCIDFont("MSung-Light"))
        except Exception:
            pass
    wb = _op.load_workbook(_io.BytesIO(xlsx_bytes))
    out = _io.BytesIO()
    page_w, page_h = A4
    pdf = _canvas.Canvas(out, pagesize=A4)
    for ws in wb.worksheets:
        min_col, min_row, max_col, max_row = 1, 1, 13, 63
        if ws.print_area:
            try:
                min_col, min_row, max_col, max_row = range_boundaries(
                    str(ws.print_area).split("!")[-1].replace("'", ""))
            except Exception:
                pass
        else:
            max_col, max_row = ws.max_column, ws.max_row
        widths = []
        for col in range(min_col, max_col + 1):
            dim = ws.column_dimensions.get(get_column_letter(col))
            # Excel 欄寬單位 -> pixel (寬*7+5) -> point (*72/96)
            widths.append(((dim.width if dim and dim.width else 8.43) * 7 + 5) * 0.75)
        heights = []
        for row in range(min_row, max_row + 1):
            dim = ws.row_dimensions.get(row)
            heights.append(dim.height if dim and dim.height else 15)
        # 跟 template 嘅列印設定: 邊界 (吋) 同縮放 %, 唔好自己 fit 到邊
        _m = ws.page_margins
        margin_l = (_m.left if _m and _m.left is not None else 0.7) * 72
        margin_r = (_m.right if _m and _m.right is not None else 0.7) * 72
        margin_t = (_m.top if _m and _m.top is not None else 0.75) * 72
        margin_b = (_m.bottom if _m and _m.bottom is not None else 0.75) * 72
        _ps = ws.page_setup
        if _ps and _ps.orientation == "landscape":
            page_w, page_h = A4[1], A4[0]
            pdf.setPageSize((page_w, page_h))
        scale = (_ps.scale / 100.0) if _ps and _ps.scale else 1.0
        scale = min(scale,
                    (page_w - margin_l - margin_r) / sum(widths),
                    (page_h - margin_t - margin_b) / sum(heights))
        x0 = margin_l + max(0, (page_w - margin_l - margin_r - sum(widths) * scale) / 2)
        y_top = page_h - margin_t
        xs = [x0]
        for w in widths:
            xs.append(xs[-1] + w * scale)
        ys = [y_top]
        for h in heights:
            ys.append(ys[-1] - h * scale)
        merged = {}
        covered = set()
        for rng in ws.merged_cells.ranges:
            merged[(rng.min_row, rng.min_col)] = rng
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    if (r, c) != (rng.min_row, rng.min_col):
                        covered.add((r, c))
        for img in getattr(ws, "_images", []):
            try:
                anchor = img.anchor._from
                data = img._data() if callable(getattr(img, "_data", None)) else None
                if data:
                    from reportlab.lib.utils import ImageReader
                    pdf.drawImage(ImageReader(_io.BytesIO(data)),
                                  xs[anchor.col] + anchor.colOff / 9525 * scale,
                                  ys[anchor.row] - anchor.rowOff / 9525 * scale - img.height * 0.75 * scale,
                                  width=img.width * 0.75 * scale, height=img.height * 0.75 * scale,
                                  mask="auto", preserveAspectRatio=True)
            except Exception:
                pass
        for r in range(min_row, max_row + 1):
            for c in range(min_col, max_col + 1):
                if (r, c) in covered:
                    continue
                cell = ws.cell(row=r, column=c)
                rng = merged.get((r, c))
                c2 = rng.max_col if rng else c
                r2 = rng.max_row if rng else r
                x, y = xs[c - min_col], ys[r2 - min_row + 1]
                w = xs[c2 - min_col + 1] - x
                h = ys[r - min_row] - y
                fill = getattr(cell.fill, "fgColor", None)
                if fill is not None and getattr(fill, "rgb", None) not in (None, "00000000"):
                    try:
                        rgb = str(fill.rgb)[-6:]
                        pdf.setFillColorRGB(int(rgb[0:2], 16) / 255,
                                            int(rgb[2:4], 16) / 255,
                                            int(rgb[4:6], 16) / 255)
                        pdf.rect(x, y, w, h, stroke=0, fill=1)
                    except Exception:
                        pass
                border = cell.border
                _bw = {"thin": 0.6, "medium": 1.6, "thick": 2.6,
                       "hair": 0.3, "dotted": 0.6, "dashed": 0.6,
                       "double": 1.2}
                for _side, _x1, _y1, _x2, _y2 in (
                        (border.left, x, y, x, y + h),
                        (border.right, x + w, y, x + w, y + h),
                        (border.top, x, y + h, x + w, y + h),
                        (border.bottom, x, y, x + w, y)):
                    if _side and _side.style:
                        pdf.setStrokeColorRGB(0, 0, 0)
                        try:
                            _brgb = str(_side.color.rgb)
                            if len(_brgb) == 8 and _brgb != "00000000":
                                pdf.setStrokeColorRGB(
                                    int(_brgb[2:4], 16) / 255,
                                    int(_brgb[4:6], 16) / 255,
                                    int(_brgb[6:8], 16) / 255)
                        except Exception:
                            pass
                        pdf.setLineWidth(_bw.get(_side.style, 0.6) * max(scale, 0.5))
                        pdf.line(_x1, _y1, _x2, _y2)
                text = _cell_display(ws, cell)
                if not text:
                    continue
                try:
                    if str(cell.font.color.rgb) == "FFFFFFFF":
                        continue  # 白字格 (template 內部數量格), 唔出 PDF
                except Exception:
                    pass
                size = (cell.font.size or 11) * scale if cell.font else 9 * scale
                pdf.setFont(font, size)
                _fc = (0, 0, 0)
                try:
                    _col = cell.font.color
                    if _col is not None and _col.type == "rgb" and _col.rgb:
                        _rgb = str(_col.rgb)
                        if len(_rgb) == 8 and _rgb != "00000000":
                            _fc = (int(_rgb[2:4], 16) / 255,
                                   int(_rgb[4:6], 16) / 255,
                                   int(_rgb[6:8], 16) / 255)
                    elif _col is not None and _col.theme == 10:
                        _fc = (0.02, 0.39, 0.75)  # hyperlink 藍
                except Exception:
                    pass
                pdf.setFillColorRGB(*_fc)
                # Excel 冇開自動換行嘅格, 文字會溢入右邊空格, PDF 照跟
                if not (cell.alignment and cell.alignment.wrap_text):
                    if cell.alignment and cell.alignment.horizontal == "right":
                        _ext = c
                        while _ext > min_col and not _cell_display(ws, ws.cell(row=r, column=_ext - 1)):
                            _ext -= 1
                        w = xs[c2 - min_col + 1] - xs[_ext - min_col]
                        x = xs[_ext - min_col]
                    else:
                        _ext = c2
                        while _ext < max_col and not _cell_display(ws, ws.cell(row=r, column=_ext + 1)):
                            _ext += 1
                        w = xs[_ext - min_col + 1] - x
                align = cell.alignment.horizontal if cell.alignment else None
                lines = []
                _wrap = bool(cell.alignment and cell.alignment.wrap_text)
                for part in text.split("\n"):
                    line = ""
                    for ch in part:
                        if pdfmetrics.stringWidth(line + ch, font, size) > w - 4 and line:
                            if _wrap:
                                lines.append(line)
                                line = ch
                            else:
                                break
                        else:
                            line += ch
                    lines.append(line)
                line_h = size * 1.25
                _vert = cell.alignment.vertical if cell.alignment else None
                if _vert == "center":
                    start_y = y + (h + len(lines) * line_h) / 2 - line_h
                elif _vert == "top":
                    start_y = y + h - size * 1.05
                else:  # Excel 預設靠底
                    start_y = y + size * 0.3 + (len(lines) - 1) * line_h
                for i, line in enumerate(lines[:max(1, int(h / line_h) + 1)]):
                    tw = pdfmetrics.stringWidth(line, font, size)
                    tx = x + 2
                    if line.strip() == "INVOICE":
                        tx = (page_w - tw) / 2
                    elif align == "center":
                        tx = x + (w - tw) / 2
                    elif align == "right":
                        tx = x + w - tw - 2
                    # 粗體用微移重印, 唔用 text object render mode
                    # (嗰個會漏色同描邊去之後所有字)
                    pdf.setFillColorRGB(*_fc)
                    if line.startswith("$") and align == "center":
                        pdf.drawString(x + 3, start_y - i * line_h, "$")
                        _amt = line[1:].strip()
                        pdf.drawString(x + w - pdfmetrics.stringWidth(_amt, font, size) - 3,
                                       start_y - i * line_h, _amt)
                    elif cell.font and cell.font.bold:
                        pdf.drawString(tx, start_y - i * line_h, line)
                        pass
                    else:
                        pdf.drawString(tx, start_y - i * line_h, line)
                    if cell.font and cell.font.underline:
                        pdf.setStrokeColorRGB(*_fc)
                        pdf.setLineWidth(max(0.4, size * 0.06))
                        pdf.line(tx, start_y - i * line_h - size * 0.12,
                                 tx + tw, start_y - i * line_h - size * 0.12)
        try:
            _foot = ws.oddFooter.right.text if ws.oddFooter else None
            if _foot:
                pdf.setFont(font, 7)
                pdf.setFillColorRGB(0, 0, 0)
                pdf.drawRightString(page_w - margin_r, margin_b * 0.55, _foot)
            _foot_c = ws.oddFooter.center.text if ws.oddFooter else None
            if _foot_c:
                pdf.setFont(font, 7)
                pdf.drawCentredString(page_w / 2, margin_b * 0.55, _foot_c)
        except Exception:
            pass
        pdf.showPage()
    pdf.save()
    return out.getvalue()
