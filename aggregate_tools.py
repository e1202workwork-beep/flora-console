"""查詢頁確定性計算引擎: AllDesk 所有 CSV 表嘅數字問題直接計, 唔經 AI。

全面覆蓋, 唔逐個字眼補:
- 講法: 同義詞/口語/中英/簡繁 (normalize 將簡體關鍵字轉繁體再配對)
- 表: 訂單(其他產品/棺材)、Finance、待確認收款、採購入貨/出貨、
  HR入職、Admin合約、CRM、部門通用表 (HR/Admin/Marketing/Procurement)
- 問法: 總額、筆數、未付、已付、逾期、待付款、到期、庫存/員工數、
  按月/客/部門/狀態/供應商/項目分組、最高/最低/平均、指定客/供應商
定義: 開單=發票總額(發票日期); 收入/收款=已收款(付款日期); 營業額兩者都列。
答唔到/唔係數字問題回 None 交返 AI 文件查詢。唔出相關段落。
"""
import math
import re
import re as _re
from collections import defaultdict, OrderedDict
import threading
from datetime import date, datetime, timedelta

# 簡體 -> 繁體 (只列查詢關鍵字會用到嘅字)
_S2T = str.maketrans({
    "开": "開", "发": "發", "营": "營", "额": "額", "总": "總", "客": "客",
    "户": "戶", "员": "員", "应": "應", "购": "購", "约": "約", "门": "門",
    "状": "狀", "态": "態", "库": "庫", "数": "數", "笔": "筆", "订": "訂",
    "单": "單", "货": "貨", "职": "職", "钱": "錢", "张": "張", "个": "個",
    "这": "這", "个": "個", "进": "進", "账": "賬", "务": "務", "销": "銷",
    "费": "費", "项": "項", "还": "還", "没": "沒", "过": "過", "迟": "遲",
    "项": "項", "录": "錄", "现": "現", "时": "時", "间": "間", "达": "達",
    "备": "備", "仓": "倉", "广": "廣", "线": "線", "索": "索", "场": "場",
    "摊": "攤", "览": "覽", "会": "會", "议": "議", "个": "個", "两": "兩",
    "几": "幾", "谁": "誰", "边": "邊", "为": "為", "与": "與", "对": "對",
    "帐": "賬", "付": "付", "清": "清", "结": "結", "余": "餘", "亏": "虧",
    "赚": "賺", "挣": "掙", "卖": "賣", "买": "買", "价": "價", "值": "值",
    "积": "積", "业": "業", "采": "採", "产": "產", "品": "品", "强": "強", "险": "險", "医": "醫", "疗": "療", "租": "租",
    "运": "運", "输": "輸", "电": "電", "讯": "訊", "办": "辦", "杂": "雜",
    "礼": "禮", "参": "參", "临": "臨", "产": "產", "制": "製", "项": "項",
    "实": "實", "国": "國", "际": "際", "团": "團", "东": "東", "恒": "恒",
    "贸": "貿", "华": "華", "兴": "興", "发": "發", "达": "達", "丰": "豐",
})


_POLITE_PREFIX = ("唔該晒", "唔該", "請問", "幫我計下", "幫我查下", "幫手計下",
                  "幫手計", "幫手查下", "幫手查", "幫手", "幫我", "我想知",
                  "我想問下", "我想問", "想問",
                  "麻煩你", "麻煩", "想知", "想問下", "check下", "查一查",
                  "查下", "勞煩", "查")


def _norm(q):
    t = str(q or "").lower().translate(_S2T).strip()
    # 禮貌前綴唔好黐住客戶名 (「唔該示範客戶31有限公司…」要認到全名)
    changed = True
    while changed:
        changed = False
        for p in _POLITE_PREFIX:
            if t.startswith(p):
                t = t[len(p):].lstrip(" ，,：:")
                changed = True
    return t


def _has(s, words):
    return any(k in s for k in words)


# ---- 同義詞組 (繁體, normalize 後配對) ----
W = {
    "numeric": ("幾錢", "幾多錢", "多少錢", "總額", "合計", "共", "多少",
                "幾多", "total", "sum", "幾張", "幾多張", "幾多單", "幾單",
                "幾多個", "幾多位", "幾多人", "幾多份", "幾多筆", "數量",
                "筆數", "count", "how many", "how much", "平均", "最高",
                "最低", "最大", "最小", "最多", "最少", "邊個", "邊張",
                "邊個月", "邊個部門", "average", "avg", "max", "min",
                "highest", "lowest", "largest", "smallest", "邊啲", "邊個",
                "分組", "每月", "金額", "列出", "list", "邊張", "邊單", "邊間",
                "邊幾間", "邊幾張", "邊幾單", "邊幾位", "邊位", "邊啲公司",
                "邊啲客", "哪家", "哪些", "哪個", "哪張", "哪間", "which",
                "who", "邊間公司", "邊個客", "邊啲單", "有邊啲", "有邊間"),
    "received": ("收入", "收款", "收錢", "收咗", "收左", "已收", "回款",
                 "入賬", "進賬", "收到錢", "收返", "返錢", "revenue",
                 "income", "received", "receipts", "collection", "collected"),
    "invoiced": ("開單", "開咗單", "開左單", "發票", "銷售額", "訂單總額",
                 "開單金額", "生意額", "銷售總額", "做咗幾多生意", "invoiced", "billing",
                 "sales amount", "invoice total"),
    "turnover": ("營業額", "turnover"),
    "outstanding": ("部分付款","部分收款","未付清","未收清","剩餘","仲欠","未付", "未收", "應收", "欠款", "欠幾", "拖數", "未找清",
                    "未清", "欠", "outstanding", "unpaid", "receivable",
                    "未找", "未俾", "未比", "未畀", "未交錢", "未交", "未付款",
                    "未俾錢", "未比錢", "未畀錢", "未收錢", "未收到錢",
                    "收唔到錢", "仲未找", "仲未俾", "仲未付", "仲未交",
                    "還未找", "還未俾", "還未付", "還沒付", "還沒找",
                    "仲欠", "還欠", "尚欠", "欠錢", "欠我錢", "拖欠",
                    "未結數", "未結賬", "未結帳", "未埋單", "未找尾數",
                    "未清數", "賒賬", "掛賬", "追數", "催款", "未找數",
                    "沒付", "沒找", "沒俾", "沒交", "沒付款", "沒收錢",
                    "沒交錢", "還沒交"),
    "paid": ("已付", "已找", "已付款", "找咗數", "paid", "settled",
             "找咗", "找清", "俾咗錢", "俾咗", "比咗", "畀咗", "交咗錢",
             "付咗", "付清", "結清", "已埋單", "已交錢", "收咗錢"),
    "overdue": ("逾期", "過期未付", "遲咗俾", "overdue", "past due"),
    "expense": ("支出", "開支", "使費", "費用", "成本", "expense", "spending",
                "costs", "outgoing"),
    "payable": ("待付款", "要找數", "應付", "payable", "要俾供應商",
                "我哋要找", "我哋未找", "我哋要俾", "未找供應商"),
    "pending_receipt": ("待確認收款", "待確認嘅收款"),
    "casket": ("棺材", "casket", "coffin"),
    "order": ("訂單", "order", "invoice", "發票", "開單"),
    "customer": ("客戶", "客人", "customer", "client", "邊個客", "邊啲客"),
    "supplier": ("供應商", "supplier", "vendor"),
    "procurement": ("採購", "入貨", "進貨", "procurement", "purchase",
                    "purchasing", "inbound"),
    "outbound": ("出貨", "送貨", "shipment", "delivery", "outbound",
                 "dispatch"),
    "contract": ("合約", "合同", "contract", "agreement"),
    "staff": ("員工", "同事", "人手", "staff", "employee", "headcount"),
    "onboarding": ("新員工", "入職", "onboarding", "new joiner"),
    "inventory": ("庫存", "存貨", "倉存", "inventory", "stock"),
    "marketing": ("市場推廣", "推廣活動", "campaign", "leads", "線索"),
    "expiry": ("到期", "expir", "續約"),
    "profit": ("利潤", "盈利", "賺幾", "賺咗", "profit", "margin"),
    "salary": ("薪金", "人工", "工資", "salary", "payroll", "糧"),
    "mpf": ("強積金", "mpf"),
    "rent": ("租金", "租幾", "rent"),
}


def _num(v):
    try:
        x = float(str(v if v is not None else "").replace(",", "")
                  .replace("HK$", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def _s(v):
    t = str(v if v is not None else "").strip()
    return "" if t in ("nan", "NaT", "None") else t


def _parse_date(v):
    s = _s(v)
    if not s:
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


def parse_period(q, today=None):
    """(year, month|None) / ('range', from, to) / None=全部期間。"""
    today = today or date.today()
    s = _norm(q)
    # 無效日期 (13月/2月30日) 要明講, 唔好靜靜跌去全年/嗰個月
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]", s)
    if m:
        try:
            date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return ("invalid",)
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", s)
    if m and not 1 <= int(m.group(2)) <= 12:
        return ("invalid",)
    m = re.search(r"最近\s*(\d+)\s*(日|天|個月|月)", s)
    if m:
        n = int(m.group(1))
        days = n if m.group(2) in ("日", "天") else n * 30
        return ("range", today - timedelta(days=days), today)
    if _has(s, ("今個星期", "今星期", "本週", "this week")):
        return ("range", today - timedelta(days=today.weekday()), today)
    if _has(s, ("今日", "今天", "today")):
        return ("range", today, today)
    if _has(s, ("上個月", "上月", "last month")):
        return (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    if _has(s, ("今個月", "本月", "今月", "呢個月", "這個月", "this month")):
        return today.year, today.month
    m = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    _cn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
           "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
    m = re.search(r"(十一|十二|十|[一二三四五六七八九])\s*月", s)
    if m:
        month = _cn[m.group(1)]
        return (today.year - 1 if month > today.month else today.year), month
    m = re.search(r"(?<!\d)(\d{1,2})\s*月", s)
    if m and 1 <= int(m.group(1)) <= 12:
        month = int(m.group(1))
        return (today.year - 1 if month > today.month else today.year), month
    m = re.search(r"(20\d{2})[-/](\d{1,2})(?![-/]\d)", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    _en_months = {m: i + 1 for i, m in enumerate(
        ("january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"))}
    _en_months.update({m[:3]: i for m, i in list(_en_months.items())})
    for _name, _mn in _en_months.items():
        if re.search(r"\b" + _name + r"\b", s):
            return (today.year - 1 if _mn > today.month else today.year), _mn
    qm = re.search(r"第\s*([1-4一二三四])\s*季|q([1-4])", s)
    if qm:
        qn = qm.group(1) or qm.group(2)
        qn = {"一": 1, "二": 2, "三": 3, "四": 4}.get(qn, qn)
        _ym = re.search(r"(20\d{2})\s*年", s)
        y = int(_ym.group(1)) if _ym else (today.year - 1 if "上年" in s or "去年" in s else today.year)
        start = date(y, (int(qn) - 1) * 3 + 1, 1)
        end_m = int(qn) * 3
        end = date(y, end_m, 28) + timedelta(days=4)
        return ("range", start, end.replace(day=1) - timedelta(days=1))
    if _has(s, ("上年", "去年", "last year")):
        return today.year - 1, None
    if _has(s, ("今年", "本年", "this year")):
        return today.year, None
    m = re.search(r"(20\d{2})\s*年", s)
    if m:
        return int(m.group(1)), None
    return None


def _in_period(d, period):
    if period is None:
        return True
    if d is None:
        return False
    if period[0] == "range":
        return period[1] <= d <= period[2]
    y, m = period
    return d.year == y and (m is None or d.month == m)


def _period_label(period):
    if period is None:
        return "全部期間"
    if period[0] == "range":
        return f"{period[1].isoformat()} 至 {period[2].isoformat()} "
    y, m = period
    return f"{y} 年 {m} 月" if m else f"{y} 年"


def _first(row, cols):
    for c in cols:
        v = row.get(c)
        if _s(v):
            return v
    return ""


def _currency(row):
    return (_s(_first(row, ("Currency", "貨幣"))) or "HKD").upper()


def _fmt(cur, v):
    return f"{'HK$' if cur == 'HKD' else cur + ' '}{v:,.2f}"


# ---- 分類 ----
_PRODUCT_WORDS = ("產品銷售", "貨品銷售", "邊樣產品", "邊種產品", "邊款產品",
                  "邊樣貨", "邊種貨", "賣得最多", "賣得最好", "最好賣",
                  "按產品", "每樣產品", "每個產品", "產品排名", "貨品排名",
                  "description銷售", "按description", "每樣貨", "邊樣賣",
                  "product sales", "best selling", "best-selling",
                  "top product", "by product", "by description")


def _entity(s):
    if _has(s, _PRODUCT_WORDS):
        return "product"
    if _has(s, W["pending_receipt"]):
        return "pending_receipt"
    if _has(s, W["inventory"]):
        return "inventory"
    if _has(s, W["onboarding"]):
        return "onboarding"
    if _has(s, W["contract"]):
        return "contract"
    if _has(s, W["outbound"]) and not _has(s, W["procurement"]):
        return "outbound"
    if _has(s, W["procurement"]):
        return "supplier" if _has(s, W["supplier"]) and \
            _has(s, ("幾多", "多少", "數量", "count")) else "procurement"
    if _has(s, W["supplier"]) and _has(s, ("幾多", "多少", "數量", "count")):
        return "supplier"
    if _has(s, W["customer"]) and _has(s, ("幾多", "多少", "數量", "count")) \
            and not _has(s, W["received"] + W["invoiced"] + W["outstanding"] +
                         W["paid"] + W["order"] + ("單", "公司")):
        return "customer"
    if _has(s, W["staff"]) and _has(s, ("幾多", "多少", "數量", "count")):
        return "staff"
    if _has(s, W["marketing"]):
        return "marketing"
    # 未找/未俾 分流: 供應商/採購/合約/我哋要找 -> 待付款;
    # 公司/客/單/邊間 -> 客人未付訂單 (唔好跌去 AI, 亦唔好誤去待付款)
    _supplier_ctx = _has(s, W["supplier"] + W["procurement"] + W["contract"]) \
        or _has(s, ("我哋要找", "我哋未找", "我哋要俾", "要俾供應商"))
    _customer_ctx = _has(s, ("公司", "客", "邊間", "邊個", "邊啲", "邊張",
                             "邊單", "單", "invoice", "發票"))
    if _has(s, W["outstanding"] + W["paid"]) and _supplier_ctx \
            and not _has(s, ("邊間公司", "邊個客", "邊啲客", "邊啲公司")):
        return "payable"
    if _has(s, W["outstanding"] + W["paid"]) and _customer_ctx:
        return "orders"
    if _has(s, W["payable"]):
        return "payable"
    if _has(s, W["profit"]):
        return "profit"
    if _has(s, W["salary"]) or _has(s, W["mpf"]) or _has(s, W["rent"]) \
            or any(k in s for k in _EXPENSE_COLS) \
            or _has(s, _EXPENSE_ALIAS):
        return "expense_item"
    if _has(s, W["expense"]) and not _has(s, W["order"]):
        return "expense"
    if _has(s, W["turnover"] + W["received"] + W["invoiced"] +
            W["outstanding"] + W["overdue"] + W["order"] + W["casket"] +
            W["paid"]):
        return "orders"
    if "單" in s and _has(s, W["numeric"] + W["outstanding"] + W["paid"]):
        return "orders"
    if _has(s, ("公司", "客")) and _has(s, W["outstanding"] + W["paid"] +
                                        W["received"] + W["invoiced"]):
        return "orders"
    if _has(s, W["expense"]):
        return "expense"
    return None


_TABLES = {
    "product": ["Sales", "訂單明細"],
    "pending_receipt": ["待確認收款"],
    "inventory": ["Procurement", "Procurement入貨"],
    "onboarding": ["HR入職"],
    "contract": ["Admin合約"],
    "outbound": ["Procurement出貨"],
    "procurement": ["Procurement入貨"],
    "supplier": ["Procurement入貨", "Procurement"],
    "customer": ["CRM"],
    "staff": ["HR", "HR入職"],
    "marketing": ["Marketing"],
    "payable": ["Procurement入貨", "Admin合約"],
    "profit": ["Sales", "Sales棺材", "Finance", "收款紀錄"],
    "expense": ["Finance"],
    "expense_item": ["Finance"],
    "orders": ["Sales", "Sales棺材", "收款紀錄"],
}

# 表 -> 需要邊個部門權限 (app 用)
TABLE_DEPT = {
    "Sales": "Sales", "Sales棺材": "Sales", "CRM": "Sales",
    "Finance": "Finance", "待確認收款": "Finance",
    "Procurement入貨": "Procurement", "Procurement出貨": "Procurement",
    "Procurement": "Procurement", "HR入職": "HR", "HR": "HR",
    "Admin合約": "Admin", "Admin": "Admin", "Marketing": "Marketing",
    "收款紀錄": "Finance", "訂單明細": "Sales",
}


def _intent(s, q):
    if _has(s, W["numeric"]) or parse_period(q) is not None:
        return True
    if _has(s, ("點", "點樣", "如何", "點解", "why", "how to", "流程", "指引",
                "條款", "寫咩", "內容係", "講咩", "點寫", "邊度寫")):
        return False
    return _has(s, W["received"] + W["invoiced"] + W["turnover"] +
                W["outstanding"] + W["paid"] + W["expense"] +
                W["procurement"] + W["payable"] + W["pending_receipt"] +
                W["salary"] + W["mpf"] + W["rent"] + W["profit"] +
                W["contract"] + W["inventory"] + W["onboarding"] +
                tuple(_EXPENSE_COLS) + _EXPENSE_ALIAS +
                W["outbound"] + W["marketing"] + W["staff"] +
                W["customer"] + W["supplier"] + W["casket"] +
                _PRODUCT_WORDS)


def filter_tables_by_permission(tables, allowed_depts):
    """按部門權限過濾表清單: 冇權嘅表唔入查詢, 唔靠提示詞自律。"""
    return [t for t in (tables or []) if TABLE_DEPT.get(t, "") in (allowed_depts or set())]


def _lookup_answer(q, tables):
    """單一訂單/客戶/電郵查詢 + 歧義 + 冇答案。回 None 表示唔係呢類問題。"""
    s = _norm(q)
    orders = (tables.get("Sales") or []) + (tables.get("Sales棺材") or [])
    crm = tables.get("CRM") or []
    names = sorted({_s(_first(r, ("客戶名稱", "Customer", "簡稱"))) for r in crm} - {""})
    # 彙總數字問題唔好俾客戶資料查詢截走 (「查下X有限公司收入幾多」要計數);
    # 但不存在公司要照講搵唔到, 唔可以跌去答全公司總數
    if _has(s, ("開單幾多", "收入幾多", "未付幾多", "逾期未付", "部分付款",
                "仲欠幾多", "開單幾錢", "收入幾錢")) \
            and not _re.search(r"demo-?\d|inv[- ]?\d", s) \
            and any(_norm(n) in s for n in names):
        return None
    # 歧義: 問題提到嘅簡稱同時係多間公司名嘅開頭, 又冇寫全名 -> 列選擇
    # 已經寫咗任何一間全名就唔係歧義 (全名優先, 唔好俾其他相似名誤殺)
    if any(_norm(n) in s for n in names):
        pass
    else:
     for n in names:
        for L in range(4, len(n)):
            pref = n[:L]
            if pref in q and n not in q:
                hits = [x for x in names if x.startswith(pref)]
                if len(hits) >= 2:
                    return ("【需要揀選】\n你指邊一間？\n" +
                            "\n".join(f"{i+1}. {h}" for i, h in enumerate(hits)))
    # 訂單號: 先同表入面實際單號全字配對, 未來任何格式 (INV/2027/001 等) 都認得
    _inv_all = sorted({_s(_first(o, ("Invoice No.", "INV NO.", "單號"))) for o in orders} - {""},
                      key=len, reverse=True)
    for _cand in _inv_all:
        if _cand and _cand.lower() in (q or "").lower():
            m = type("M", (), {"group": lambda self, i=1, c=_cand: c})()
            break
    else:
        m = re.search(r"([A-Za-z]{1,}[\-/]\d[\w\-/]*\d|[A-Za-z]{2,}-\d{3,}|\d{4}-\d{3,})", q or "")
    bare = re.search(r"(?:查訂單|訂單|invoice)\s*(\d{4,})|(\d{4,})\s*號單", s)
    inv = None
    if m: inv = m.group(1).upper()
    elif bare:
        num = bare.group(1) or bare.group(2)
        cands = [o for o in orders if _s(_first(o, ("Invoice No.", "INV NO.", "單號"))).endswith("-" + num)
                 or _s(_first(o, ("Invoice No.", "INV NO.", "單號"))) == num]
        if len(cands) == 1: inv = _s(_first(cands[0], ("Invoice No.", "INV NO.", "單號")))
        elif len(cands) > 1:
            return ("【需要揀選】\n你指邊一張單？\n" + "\n".join(
                f"{i+1}. {_s(_first(o, ('Invoice No.', 'INV NO.', '單號')))}" for i, o in enumerate(cands)))
        else:
            return f"資料入面搵唔到訂單號 {num} 嘅紀錄。"
    if inv:
        for o in orders:
            if _s(_first(o, ("Invoice No.", "INV NO.", "單號"))).upper() == inv:
                from payment_tools import payment_state, receipts_by_invoice
                st = payment_state(o, receipts_by_invoice(tables.get("收款紀錄") or []))
                return (f"{inv}：客戶 {_s(_first(o, ('客戶', 'Customer', '客戶名稱')))}，"
                        f"金額 {_fmt(_currency(o), st['amount'])}，已收 {_fmt(_currency(o), st['paid'])}，"
                        f"剩餘 {_fmt(_currency(o), st['remaining'])}，狀態 {st['status']}，"
                        f"貨幣 {_currency(o)}，"
                        f"發票日期 {_s(_first(o, ('Invoice Date', '發票日期', '訂購日期')))}，"
                        f"到期日 {_s(_first(o, ('付款到期日', '到期日', 'Due Date')))}。"
                        "（由訂單表直接查，唔經 AI。）")
        return f"資料入面搵唔到訂單 {inv} 嘅紀錄。"
    # 電郵
    em = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", q or "")
    if em:
        for r in crm:
            if _s(r.get("Email")).lower() == em.group(0).lower():
                return (f"{em.group(0)} 係 {_s(_first(r, ('客戶名稱', 'Customer')))}，"
                        f"聯絡人 {_s(r.get('聯絡人'))}。（由客戶資料表直接查，唔經 AI。）")
        return f"資料入面搵唔到電郵 {em.group(0)} 嘅客戶紀錄。"
    # 英文客戶簡稱 (ABC Trading) 唯一命中 -> 當該客戶
    for n in names:
        _words = [w for w in re.findall(r"[A-Za-z]{2,}", n)]
        if len(_words) >= 2:
            _short = " ".join(_words[:2]).lower()
            if _short in s and sum(1 for x in names if " ".join(re.findall(r"[A-Za-z]{2,}", x)[:2]).lower() == _short) == 1:
                mine = [o for o in orders if _s(_first(o, ("客戶", "Customer", "客戶名稱"))) == n]
                _lst = "、".join(_s(_first(o, ("Invoice No.", "單號"))) for o in mine) or "冇訂單"
                return f"{n}：訂單 {len(mine)} 張（{_lst}）。（由客戶資料同訂單表直接查，唔經 AI。）"
    # 客戶全名查詢 (繁簡通用: 問題同公司名都 normalize 先比)
    for n in names:
        if _norm(n) in s and (_has(s, ("電郵", "email", "聯絡", "查客戶", "資料", "訂單", "订单")) or _has(q or "", ("查客戶", "查下", "查吓"))):
            r = next((x for x in crm if _s(_first(x, ("客戶名稱", "Customer"))) == n), {})
            mine = [o for o in orders if _s(_first(o, ("客戶", "Customer", "客戶名稱"))) == n]
            _lst = "、".join(_s(_first(o, ("Invoice No.", "單號"))) for o in mine)
            return (f"{n}：電郵 {_s(r.get('Email'))}，聯絡人 {_s(r.get('聯絡人'))}，"
                    f"訂單 {len(mine)} 張" + (f"（{_lst}）" if _lst else "") +
                    "。（由客戶資料同訂單表直接查，唔經 AI。）")
    # 唔存在嘅公司名
    cm = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,}(?:有限公司|公司))", s)
    if cm and not cm.group(1).startswith(("邊", "哪", "哪些")) and _norm(cm.group(1)) not in [_norm(n) for n in names] and not any(_norm(cm.group(1)) in _norm(n) for n in names):
        return f"資料入面搵唔到「{cm.group(1)}」嘅紀錄。"
    return None


def needed_tables(q):
    if re.search(r"[A-Za-z]{2,}-\d{3,}|[\w.+-]+@[\w-]+\.[\w.]+|查客戶|查訂單|號單", q or ""):
        return ["Sales", "Sales棺材", "CRM", "收款紀錄"]
    s = _norm(q)
    if not _intent(s, q):
        return []
    e = _entity(s)
    return list(_TABLES.get(e, [])) if e else []


def is_aggregate_query(q):
    return bool(needed_tables(q))


def _metric(s):
    if _has(s, ("幾多單錢", "幾單錢", "幾多張單錢")):
        return "total"
    if _has(s, ("平均", "average", "avg", "mean")):
        return "avg"
    if _has(s, ("最高", "最大", "最多", "max", "highest", "largest")):
        return "max"
    if _has(s, ("最低", "最小", "最少", "min", "lowest", "smallest")):
        return "min"
    if _has(s, ("幾多張", "幾張", "幾多單", "幾單", "幾多個", "幾多位",
                "幾多人", "幾多份", "幾多筆", "筆數", "數量", "count",
                "how many")) and not _has(s, ("幾錢", "幾多錢", "多少錢",
                                             "總額", "金額")):
        return "count"
    return "total"


def _group_by(s):
    if _has(s, ("按月", "每月", "逐月", "邊個月", "by month", "monthly")):
        return "month"
    if _has(s, ("按客", "每個客", "邊個客", "by customer", "per customer",
                "按公司", "每間公司", "邊間公司", "邊啲公司", "邊啲客",
                "邊間", "哪家公司", "by company", "per company")):
        return "customer"
    if _has(s, ("按部門", "每個部門", "邊個部門", "by department")):
        return "dept"
    if _has(s, ("按狀態", "by status")):
        return "status"
    if _has(s, ("按供應商", "每個供應商", "邊個供應商", "by supplier")):
        return "supplier"
    if _has(s, ("按項目", "每個項目", "by project")):
        return "project"
    if _has(s, ("按貨幣", "by currency")):
        return "currency"
    return None


# ---- 訂單 ----
def _order_kinds(s, tables):
    want_casket = _has(s, W["casket"])
    want_sales = _has(s, ("其他產品", "服務訂單"))
    kinds = []
    if not want_casket or want_sales:
        kinds.append(("sales", "其他產品／服務", tables.get("Sales") or []))
    if not want_sales or want_casket:
        kinds.append(("casket", "棺材", tables.get("Sales棺材") or []))
    return kinds


def _inv_date(row, kind):
    cols = ("Invoice Date", "訂購日期", "發票日期") if kind == "sales" \
        else ("Date of INV", "訂購日期", "發票日期")
    return _parse_date(_first(row, cols))


def _inv_amt(row, kind):
    cols = ("Amt", "金額", "Total", "總額(自動)", "總額（自動）") if kind == "sales" \
        else ("總額(自動)", "總額（自動）", "金額", "Amt")
    return _num(_first(row, cols))


def _is_paid(row):
    from payment_tools import payment_state
    return payment_state(row)["status"] == "已付"


def _due_date(row, kind):
    d = _parse_date(_first(row, ("Due Date", "到期日", "付款到期日", "付款到期")))
    if d:
        return d
    inv = _inv_date(row, kind)
    if not inv:
        return None
    m = re.search(r"(\d+)", _s(row.get("Payment due")))
    return inv + timedelta(days=int(m.group(1)) if m else 30)


def _order_mode(s):
    if _has(s, ("部分付款", "部分收款", "付咗一部分", "俾咗一部分", "找咗一部分",
                "partially paid", "partial payment")):
        return "partial"
    if _has(s, W["overdue"]):
        return "overdue"
    if _has(s, W["outstanding"]):
        return "outstanding"
    if _has(s, W["turnover"]):
        return "turnover"
    if _has(s, W["received"]):
        return "received"
    if _has(s, W["paid"]):
        return "received"
    return "invoiced"


def _order_items(q, tables, mode, period, today):
    """收入按每筆收款日期入月; 未付/逾期計剩餘金額 (partial 只計未收部分)。"""
    from payment_tools import payment_state, receipts_by_invoice
    s = _norm(q)
    items, casket_fallback = [], False
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    for kind, label, rows in _order_kinds(s, tables):
        for row in rows:
            st = payment_state(row, rmap)
            if mode == "received":
                for rec in st["receipts"]:
                    d = _parse_date(rec["date"])
                    if d is None:
                        d = _inv_date(row, kind)
                        if _in_period(d, period):
                            casket_fallback = True
                    if _in_period(d, period) and rec["amount"]:
                        items.append((d, rec["amount"], rec["currency"] or _currency(row), row, label))
                continue
            elif mode in ("outstanding", "overdue", "partial"):
                if st["remaining"] <= 0:
                    continue
                if mode == "partial" and not (0 < st["paid"] < st["amount"] - 0.005):
                    continue
                d, amt = _inv_date(row, kind), st["remaining"]
                if mode == "overdue":
                    due = _due_date(row, kind)
                    if not due or due >= today:
                        continue
            else:
                d, amt = _inv_date(row, kind), st["amount"]
            if not _in_period(d, period) or amt == 0:
                continue
            items.append((d, amt, _currency(row), row, label))
    return items, casket_fallback


def _name_filter(s, items, name_cols):
    """問題入面提到某個客/供應商名就只計佢。"""
    names = {_s(_first(r, name_cols)) for _, _, _, r, _ in items}
    hit = [n for n in names if n and len(n) >= 2 and _norm(n) in s]
    if not hit:
        return items, ""
    name = max(hit, key=len)
    return [it for it in items if _s(_first(it[3], name_cols)) == name], name


def _summarize(items, metric, unit="張"):
    """items: [(date, amt, cur, row, label)] -> 答案主句片段"""
    if not items:
        return None
    by_cur = defaultdict(list)
    for _, amt, cur, _, _ in items:
        by_cur[cur].append(amt)
    parts = []
    for cur in sorted(by_cur):
        vals = by_cur[cur]
        if metric == "count":
            parts.append(f"{len(vals)} {unit}")
        elif metric == "avg":
            parts.append(f"{_fmt(cur, sum(vals) / len(vals))}（{len(vals)} {unit}）")
        elif metric == "max":
            parts.append(f"{_fmt(cur, max(vals))}（共 {len(vals)} {unit}）")
        elif metric == "min":
            parts.append(f"{_fmt(cur, min(vals))}（共 {len(vals)} {unit}）")
        else:
            parts.append(f"{_fmt(cur, sum(vals))}（{len(vals)} {unit}）")
    return "、".join(parts)


def _group_answer(items, group, metric, unit="張"):
    groups = defaultdict(list)
    for it in items:
        d, amt, cur, row, label = it
        if group == "month":
            key = f"{d.year}-{d.month:02d}" if d else "冇日期"
        elif group == "customer":
            key = _s(_first(row, ("Customer", "客戶", "客戶名稱"))) or "（未填客戶）"
        elif group == "supplier":
            key = _s(_first(row, ("供應商", "Supplier"))) or "（未填供應商）"
        elif group == "dept":
            key = _s(_first(row, ("部門", "申請部門", "Department"))) or label
        elif group == "status":
            key = _s(_first(row, ("付款狀態", "流程狀態", "備貨狀態"))) or "（未填狀態）"
        elif group == "project":
            key = _s(_first(row, ("項目名稱", "項目", "Project Name"))) or "（未填項目）"
        elif group == "currency":
            key = cur
        else:
            key = label
        groups[key].append(it)
    rows = []
    for key, its in groups.items():
        total = sum(a for _, a, _, _, _ in its)
        seg_metric = "total" if metric in ("max", "min") else metric
        rows.append((key, total, len(its), _summarize(its, seg_metric, unit)))
    rows.sort(key=lambda x: -x[1])
    if metric in ("max", "min") and rows:
        pick = rows[0] if metric == "max" else rows[-1]
        word = "最高" if metric == "max" else "最低"
        return f"{word}係 {pick[0]}：{pick[3]}。"
    lines = [f"- {k}：{seg}" for k, _, _, seg in rows[:20]]
    if len(rows) > 20:
        lines.append(f"- （其餘 {len(rows) - 20} 組略）")
    return "\n".join(lines)


def _orders_answer(q, tables, period, today):
    s = _norm(q)
    mode = _order_mode(s)
    metric = _metric(s)
    group = _group_by(s)
    if mode == "turnover":
        return (_orders_answer_mode(q, tables, "invoiced", period, today, metric, group)
                + "\n" + _orders_answer_mode(q, tables, "received", period, today, metric, group))
    return _orders_answer_mode(q, tables, mode, period, today, metric, group)


_CUR_WORDS = {"HKD": ("港幣", "hkd", "hk$"), "USD": ("美元", "美金", "usd"),
              "CNY": ("人民幣", "cny", "rmb"), "EUR": ("歐元", "eur"),
              "JPY": ("日圓", "日元", "jpy"), "GBP": ("英鎊", "gbp"),
              "AUD": ("澳元", "aud"), "SGD": ("新加坡元", "星元", "sgd"),
              "TWD": ("台幣", "twd"), "MOP": ("澳門幣", "mop")}

def _currency_filter(s):
    """問題指定咗貨幣就只答嗰種, 唔好答埋其他貨幣 (答多)。"""
    for cur, words in _CUR_WORDS.items():
        if _has(s, words):
            return cur
    return None

def _orders_answer_mode(q, tables, mode, period, today, metric, group):
    s = _norm(q)
    label = {"invoiced": "開單（發票總額）", "received": "收入（已收款）",
             "outstanding": "未付訂單", "overdue": "逾期未付訂單",
             "partial": "部分付款訂單仲欠"}[mode]
    items, fallback = _order_items(q, tables, mode, period, today)
    items, who = _name_filter(s, items, ("Customer", "客戶", "客戶名稱"))
    _cur = _currency_filter(s)
    if _cur:
        items = [it for it in items if it[2] == _cur]
    head = f"{_period_label(period)}{who + ' ' if who else ''}{label}"
    basis = {"invoiced": "按發票日期", "received": "按付款日期、已收金額",
             "outstanding": "已開單未收清（部分付款只計剩餘）",
             "partial": "已收一部分、未收清，只計剩餘",
             "overdue": "未付而且過咗付款到期日（冇到期日紀錄按開單後 30 日計）"}[mode]
    note = "棺材單冇付款日期紀錄嗰陣按發票日期計。" if fallback else ""
    if not items:
        return f"{head}：{_fmt(_cur or 'HKD', 0)}（訂單表入面冇紀錄）。（{basis}，直接計算唔經 AI。{note}）"
    _wants_list = _has(s, ("邊間", "邊個", "邊啲", "邊張", "邊單", "邊幾",
                           "邊位", "列出", "list", "哪家", "哪些", "哪個",
                           "which", "who", "有邊"))
    if _wants_list and metric in ("total", "count"):
        # 邊間公司/邊個客/邊啲單: 列公司小計 + 每張單 + 金額
        by_co = defaultdict(list)
        for it in items:
            by_co[_s(_first(it[3], ("Customer", "客戶", "客戶名稱")))
                  or "（未填客戶）"].append(it)
        lines = [f"{head}共 {_summarize(items, 'total')}，"
                 f"涉及 {len(by_co)} 間公司："]
        shown = 0
        for co, its in sorted(by_co.items(),
                              key=lambda kv: -sum(x[1] for x in kv[1]))[:20]:
            lines.append(f"- {co}：{_summarize(its, 'total')}")
            for d, amt, cur, row, _lab in sorted(its, key=lambda x: -x[1]):
                if shown >= 30:
                    break
                inv = _s(_first(row, ("Invoice No.", "INV NO.", "單號")))
                _extra = ""
                if mode in ("outstanding", "overdue", "partial"):
                    from payment_tools import payment_state as _ps, receipts_by_invoice as _rm
                    _st = _ps(row, _rm(tables.get("收款紀錄") or []))
                    if _st["paid"]:
                        _extra = f"（已收 {_fmt(cur, _st['paid'])}／總額 {_fmt(cur, _st['amount'])}，部分付款）"
                lines.append(f"  - {inv} 剩餘 {_fmt(cur, amt)}{_extra}" if mode in ("outstanding","overdue","partial") else f"  - {inv} {_fmt(cur, amt)}"
                             f"{'（' + d.isoformat() + '）' if d else ''}")
                shown += 1
        if len(items) > shown:
            lines.append(f"- （其餘 {len(items) - shown} 張略）")
        lines.append(f"（{basis}由訂單表直接計算，唔經 AI。{note}）")
        return "\n".join(lines)
    if group:
        body = _group_answer(items, group, metric)
        return f"{head}分組：\n{body}\n（{basis}由訂單表直接計算，唔經 AI。{note}）"
    verb = {"total": "共", "count": "共", "avg": "平均每張",
            "max": "最高一張", "min": "最低一張"}[metric]
    lines = [f"{head}{verb} {_summarize(items, metric, '筆' if mode=='received' else '張')}。"]
    labels = {lab for *_, lab in items}
    if len(labels) > 1 and metric == "total":
        for lab in sorted(labels):
            sub = [it for it in items if it[4] == lab]
            lines.append(f"- {lab}：{_summarize(sub, metric)}")
    lines.append(f"（{basis}由訂單表直接計算，唔經 AI。{note}）")
    return "\n".join(lines)


# ---- Finance ----
_EXPENSE_COLS = {
    "住宿": ("Accomodation", "住宿"), "膳食": ("Meal", "膳食"),
    "交通": ("Transportation", "交通"),
    "應酬": ("Entertainment (incl. gifts)", "應酬（包括禮品）"),
    "資訊科技": ("IT / Tel / Comm", "資訊科技/電話/通訊"),
    "辦公室設備": ("Office Equipment", "辦公室設備"),
    "租金": ("Rent", "租金"), "醫療": ("Medical", "醫療"),
    "銀行收費": ("Bank charge / interest", "銀行收費/利息"),
    "薪金": ("salary", "薪金"), "強積金": ("MPF", "強積金"),
    "雜項": ("Mis", "雜項"),
    "參展費": ("Expenses - participation fee", "開支－參展費"),
    "臨時員工": ("Expenses - temp staff", "開支－臨時員工"),
    "禮品": ("Expenses - Gifts", "開支－禮品"),
    "製作": ("Production", "製作"),
}
_BANK_COLS = ("Director RMB", "Director HKD", "Director USD", "Staff account",
              "Cash HKD", "Cash RMB", "Bank Saving/Current JPY",
              "Bank Saving/Current USD", "Bank Saving/Current RMB",
              "Bank Saving HKD", "Bank Saving/Current AUD",
              "Bank Saving/Current GBP", "Bank Saving/Current CAD",
              "Bank Saving/Current EUR", "Bank Current HKD", "Bank Time USD")


def _fin_date(row):
    d = _parse_date(_first(row, ("日期", "Date", "交易日期")))
    if d:
        return d
    y, m, dd = _num(row.get("yy")), _num(row.get("mm")), _num(row.get("dd"))
    if y and m:
        try:
            return date(int(y), int(m), int(dd) or 1)
        except ValueError:
            return None
    return None


def _expense_items(tables, period, only=None):
    items = []
    for row in tables.get("Finance") or []:
        d = _fin_date(row)
        if not _in_period(d, period):
            continue
        if only:
            amt = sum(max(_num(row.get(c)), 0.0) for c in _EXPENSE_COLS[only])
        else:
            amt = sum(max(_num(row.get(c)), 0.0)
                      for cols in _EXPENSE_COLS.values() for c in cols)
            if amt == 0 and _s(row.get("p/r")).upper() == "P":
                amt = sum(abs(min(_num(row.get(c)), 0.0)) for c in _BANK_COLS)
        if amt:
            items.append((d, amt, "HKD", row, "Finance"))
    return items


_EXPENSE_ALIAS = ("醫療費", "睇醫生", "交通費", "車費", "膳食費", "住宿費",
                  "酒店費", "應酬費", "電話費", "上網費", "銀行利息",
                  "雜費", "展覽費", "參展", "臨時工", "禮物")
_EXPENSE_ALIAS_MAP = {"醫療費": "醫療", "睇醫生": "醫療", "交通費": "交通",
                      "車費": "交通", "膳食費": "膳食", "住宿費": "住宿",
                      "酒店費": "住宿", "應酬費": "應酬", "電話費": "資訊科技",
                      "上網費": "資訊科技", "銀行利息": "銀行收費",
                      "雜費": "雜項", "展覽費": "參展費", "參展": "參展費",
                      "臨時工": "臨時員工", "禮物": "禮品"}


def _expense_answer(q, tables, period):
    s = _norm(q)
    only = None
    for alias, key in _EXPENSE_ALIAS_MAP.items():
        if alias in s:
            only = key
            break
    for key, words in (("薪金", W["salary"]), ("強積金", W["mpf"]),
                       ("租金", W["rent"])):
        if _has(s, words):
            only = key
            break
    if only is None:
        for key in _EXPENSE_COLS:
            if key in s:
                only = key
                break
    items = _expense_items(tables, period, only)
    label = f"{only}支出" if only else "支出"
    metric, group = _metric(s), _group_by(s)
    if not items:
        return f"{_period_label(period)}{label}：HK$0（Finance 報表冇紀錄）。（直接計算，唔經 AI。）"
    if group == "month":
        return (f"{_period_label(period)}{label}按月：\n"
                f"{_group_answer(items, 'month', metric, '筆')}\n"
                "（由 Finance 報表開支欄直接計算，唔經 AI。）")
    verb = {"total": "共", "count": "共", "avg": "平均每筆",
            "max": "最高一筆", "min": "最低一筆"}[metric]
    return (f"{_period_label(period)}{label}{verb} "
            f"{_summarize(items, metric, '筆')}。\n"
            "（由 Finance 報表開支欄直接計算，唔經 AI。）")


# ---- 通用表 ----
def _generic_items(rows, date_cols, amt_cols, period, keep=None):
    items = []
    for row in rows or []:
        if keep and not keep(row):
            continue
        d = _parse_date(_first(row, date_cols)) if date_cols else None
        if date_cols and period and not _in_period(d, period):
            continue
        amt = _num(_first(row, amt_cols)) if amt_cols else 0.0
        items.append((d, amt, _currency(row), row, ""))
    return items


def _detect_col(rows, keywords):
    cols = set()
    for r in rows or []:
        cols.update(r.keys())
    for c in cols:
        if any(k in _norm(c) for k in keywords):
            return c
    return None


def _product_answer(q, tables, period):
    """按訂單明細 Description 彙總: 邊樣賣得最多 / 指定產品賣咗幾多。"""
    from order_lines import product_sales
    s = _norm(q)
    orders = tables.get("Sales") or []
    agg = product_sales(
        orders, tables.get("訂單明細") or [],
        period_ok=lambda o: _in_period(_inv_date(o, "sales"), period))
    head = f"{_period_label(period)}產品銷售（按訂單明細 Description）"
    if not agg:
        return f"{head}：HK$0（訂單明細冇紀錄）。（直接計算，唔經 AI。）"
    # 指定某個 description 就只答佢
    hit = [d for d in agg if len(d) >= 2 and _norm(d) in s]
    ranked = sorted(agg.items(), key=lambda kv: -kv[1]["amount"])
    if hit:
        desc = max(hit, key=len)
        a = agg[desc]
        return (f"{_period_label(period)}「{desc}」賣咗 {_fmt(a['currency'], a['amount'])}，"
                f"數量 {a['qty']:g}，涉及 {a['orders']} 張單。\n"
                "（按訂單明細逐行計算，舊單冇明細用原 description／「其他」計，唔經 AI。）")
    lines = [f"{head}，賣得最多係「{ranked[0][0]}」"
             f"（{_fmt(ranked[0][1]['currency'], ranked[0][1]['amount'])}）："]
    for desc, a in ranked[:20]:
        lines.append(f"- {desc}：{_fmt(a['currency'], a['amount'])}"
                     f"（數量 {a['qty']:g}，{a['orders']} 張單）")
    if len(ranked) > 20:
        lines.append(f"- （其餘 {len(ranked) - 20} 樣略）")
    lines.append("（按訂單明細逐行計算，舊單冇明細用原 description／「其他」計，唔經 AI。）")
    return "\n".join(lines)


def answer_query(q, tables, today=None):
    """tables: {表名: list[dict]}。答唔到/唔係數字問題回 None。"""
    today = today or date.today()
    tables = tables or {}
    _lk = _lookup_answer(q, tables)
    if _lk:
        return _lk
    s = _norm(q)
    if not _intent(s, q):
        return None
    entity = _entity(s)
    if not entity:
        return None
    tables = tables or {}
    period = parse_period(q, today)
    if period == ("invalid",):
        return "日期無效：冇呢個日期，請檢查年月日再問。"
    metric, group = _metric(s), _group_by(s)

    if entity == "product":
        return _product_answer(q, tables, period)
    if entity == "orders":
        return _orders_answer(q, tables, period, today)
    if entity in ("expense", "expense_item"):
        return _expense_answer(q, tables, period)
    if entity == "profit":
        inc, _ = _order_items(q, tables, "received", period, today)
        exp = _expense_items(tables, period)
        inc_t = sum(a for _, a, c, _, _ in inc if c == "HKD")
        exp_t = sum(a for _, a, _, _, _ in exp)
        return (f"{_period_label(period)}已收款 HK${inc_t:,.2f}，"
                f"支出 HK${exp_t:,.2f}，差額 HK${inc_t - exp_t:,.2f}。\n"
                "（收款按訂單付款日期、支出按 Finance 報表，直接計算唔經 AI；"
                "未計未收款同存貨，唔係正式損益表。）")
    if entity == "pending_receipt":
        items = _generic_items(
            tables.get("待確認收款"), ("日期",), ("金額", "Amt"), period,
            keep=lambda r: _s(r.get("狀態")) in ("待確認", ""))
        items = [it for it in items if it[1]]
        if not items:
            return "待確認收款：HK$0（冇待確認紀錄）。（直接計算，唔經 AI。）"
        return f"待確認收款共 {_summarize(items, metric, '筆')}。（直接計算，唔經 AI。）"
    if entity == "payable":
        items = []
        for name in ("Procurement入貨", "Admin合約"):
            items += _generic_items(
                tables.get(name), None, ("應付金額",), None,
                keep=lambda r: not _s(r.get("付款日期")) and
                _s(r.get("老闆付款批核") or r.get("老闆Approval")) == "已批核")
        items = [it for it in items if it[1]]
        if not items:
            return "待付款：HK$0（冇已批核未付款紀錄）。（直接計算，唔經 AI。）"
        if _has(s, ("邊間", "邊啲", "邊個", "列出", "list", "which")) \
                and metric in ("total", "count"):
            lines = [f"待付款共 {_summarize(items, 'total', '筆')}："]
            for _d, amt, cur, row, _lab in sorted(items, key=lambda x: -x[1])[:20]:
                who2 = _s(_first(row, ("供應商", "Quotation供應商",
                                       "事項/合約名稱", "項目")))
                ref = _s(_first(row, ("申請編號", "合約編號")))
                lines.append(f"- {who2} {ref} {_fmt(cur, amt)}")
            lines.append("（已批核未付款，直接計算唔經 AI。）")
            return "\n".join(lines)
        return f"待付款共 {_summarize(items, metric, '筆')}。（已批核未付款，直接計算唔經 AI。）"
    if entity == "procurement":
        items = _generic_items(
            tables.get("Procurement入貨"), ("申請日期",),
            ("申請金額", "Invoice金額", "應付金額"), period)
        items, who = _name_filter(s, items, ("供應商", "Supplier"))
        items = [it for it in items if it[1]] if metric != "count" else items
        head = f"{_period_label(period)}{who + ' ' if who else ''}採購入貨"
        if not items:
            return f"{head}：HK$0（冇紀錄）。（直接計算，唔經 AI。）"
        if group:
            return f"{head}分組：\n{_group_answer(items, group, metric, '單')}\n（直接計算，唔經 AI。）"
        verb = {"total": "共", "count": "共", "avg": "平均每單",
                "max": "最高一單", "min": "最低一單"}[metric]
        return f"{head}{verb} {_summarize(items, metric, '單')}。（按申請日期、申請金額直接計算，唔經 AI。）"
    if entity == "supplier":
        names = set()
        for name in ("Procurement入貨", "Procurement"):
            for r in tables.get(name) or []:
                v = _s(_first(r, ("供應商", "Supplier", "供應商名稱")))
                if v:
                    names.add(v)
        return f"供應商共 {len(names)} 個。（由採購表直接計算，唔經 AI。）"
    if entity == "outbound":
        rows = [r for r in tables.get("Procurement出貨") or []
                if _s(_first(r, ("出貨編號", "客戶", "項目")))]
        items = _generic_items(rows, ("出貨日期", "要求出貨日期"),
                               ("數量",), period)
        pending = [it for it in items
                   if _s(it[3].get("備貨狀態")) in ("待備貨", "備貨中")]
        if _has(s, ("未出貨", "待出貨", "待備貨", "備貨中")):
            return f"未出貨共 {len(pending)} 單。（由採購出貨表直接計算，唔經 AI。）"
        return (f"{_period_label(period)}出貨共 {len(items)} 單，"
                f"其中未出貨 {len(pending)} 單。（直接計算，唔經 AI。）")
    if entity == "contract":
        rows = [r for r in tables.get("Admin合約") or []
                if _s(_first(r, ("合約編號", "事項/合約名稱")))]
        soon = [r for r in rows if (d := _parse_date(r.get("到期日")))
                and today <= d <= today + timedelta(days=30)]
        expired = [r for r in rows if (d := _parse_date(r.get("到期日")))
                   and d < today]
        if _has(s, ("金額", "幾錢", "多少錢", "總額", "應付")):
            items = _generic_items(rows, None, ("應付金額", "Quotation金額"), None)
            items = [it for it in items if it[1]]
            return f"合約應付金額共 {_summarize(items, metric, '份')}。（直接計算，唔經 AI。）"
        names = "、".join(_s(_first(r, ("事項/合約名稱", "合約編號")))
                          for r in soon[:5])
        return (f"合約共 {len(rows)} 份，30 日內到期 {len(soon)} 份"
                f"{'（' + names + '）' if names else ''}，"
                f"已到期 {len(expired)} 份。（由 Admin 合約表直接計算，唔經 AI。）")
    if entity == "customer":
        names = {_s(_first(r, ("客戶名稱", "Customer", "簡稱")))
                 for r in tables.get("CRM") or []}
        names.discard("")
        return f"客戶共 {len(names)} 個。（由客戶資料表直接計算，唔經 AI。）"
    if entity == "onboarding":
        rows = [r for r in tables.get("HR入職") or [] if _s(r.get("員工姓名"))]
        if period:
            rows = [r for r in rows
                    if _in_period(_parse_date(r.get("到位日期")), period)]
        if group == "dept":
            items = [(None, 0, "HKD", r, "") for r in rows]
            return f"新員工入職按部門：\n{_group_answer(items, 'dept', 'count', '位')}\n（直接計算，唔經 AI。）"
        return f"{_period_label(period)}新員工入職共 {len(rows)} 位。（由 HR 入職表直接計算，唔經 AI。）"
    if entity == "staff":
        rows = [r for r in tables.get("HR") or []
                if _s(_first(r, ("員工姓名", "姓名", "Name", "員工")))]
        if rows:
            if group == "dept":
                items = [(None, 0, "HKD", r, "") for r in rows]
                return f"員工按部門：\n{_group_answer(items, 'dept', 'count', '位')}\n（直接計算，唔經 AI。）"
            return f"員工共 {len(rows)} 位。（由 HR 表直接計算，唔經 AI。）"
        rows = [r for r in tables.get("HR入職") or [] if _s(r.get("員工姓名"))]
        return (f"HR 表未有員工名單；入職紀錄共 {len(rows)} 位。"
                "（由 HR 入職表直接計算，唔經 AI。）")
    if entity == "inventory":
        rows = tables.get("Procurement") or []
        qty_col = _detect_col(rows, ("庫存", "存貨", "inventory", "stock",
                                     "數量", "qty", "quantity"))
        name_col = _detect_col(rows, ("項目", "產品", "名稱", "item",
                                      "product", "name"))
        stock = [(r, _num(r.get(qty_col))) for r in rows if qty_col] \
            if qty_col else []
        stock = [(r, v) for r, v in stock if _s(_first(r, (name_col or "",)))]
        if not stock:
            return ("未有庫存表紀錄：採購表入面搵唔到庫存數量欄。"
                    "（直接查表，唔經 AI。）")
        total = sum(v for _, v in stock)
        low = [(r, v) for r, v in stock if v <= 0]
        return (f"庫存共 {total:,.0f} 件（{len(stock)} 項），"
                f"冇貨 {len(low)} 項。（由採購表直接計算，唔經 AI。）")
    if entity == "marketing":
        rows = [r for r in tables.get("Marketing") or []
                if any(_s(v) for k, v in r.items()
                       if k not in ("No.", "Transaction ID", "Attachment"))]
        amt_col = _detect_col(rows, ("金額", "費用", "成本", "amount",
                                     "cost", "budget", "預算"))
        if amt_col and _has(s, ("幾錢", "多少錢", "總額", "金額", "費用")):
            items = _generic_items(rows, None, (amt_col,), None)
            items = [it for it in items if it[1]]
            return f"市場推廣{amt_col}共 {_summarize(items, metric, '筆')}。（直接計算，唔經 AI。）"
        return f"市場推廣紀錄共 {len(rows)} 筆。（由 Marketing 表直接計算，唔經 AI。）"
    return None


def monthly_invoice_total(q, sales_rows, casket_rows, today=None):
    """舊介面保留。"""
    return answer_query(q, {"Sales": sales_rows, "Sales棺材": casket_rows},
                        today=today)


# ---- 彙總查詢快取 (2027-01-01 優化) ----
# 全 app 共享 (唔同 session 同一問題唔使重計), 鍵綁數據版本:
# 呼叫方傳入 version_key (表版本+範圍+部門顯示名), 數據一改版本變,
# 舊答案即刻唔會再命中, 唔會答舊數。LRU 上限防記憶體無限大。
_AGG_CACHE = OrderedDict()
_AGG_CACHE_LOCK = threading.Lock()
_AGG_CACHE_MAX = 512
_AGG_CACHE_STATS = {"hit": 0, "miss": 0}


def answer_query_cached(q, tables, version_key, today=None):
    """answer_query 快取版。version_key 必須能代表 tables 內容版本
    (例如 tuple(sorted(表版本.items())) + 範圍); 版本唔同就重計。"""
    today = today or date.today()
    key = (_norm(q), version_key, today.isoformat())
    with _AGG_CACHE_LOCK:
        if key in _AGG_CACHE:
            _AGG_CACHE.move_to_end(key)
            _AGG_CACHE_STATS["hit"] += 1
            return _AGG_CACHE[key]
        _AGG_CACHE_STATS["miss"] += 1
    ans = answer_query(q, tables, today=today)
    with _AGG_CACHE_LOCK:
        _AGG_CACHE[key] = ans
        _AGG_CACHE.move_to_end(key)
        while len(_AGG_CACHE) > _AGG_CACHE_MAX:
            _AGG_CACHE.popitem(last=False)
    return ans


def agg_cache_stats():
    with _AGG_CACHE_LOCK:
        return dict(_AGG_CACHE_STATS, size=len(_AGG_CACHE))


def agg_cache_clear():
    with _AGG_CACHE_LOCK:
        _AGG_CACHE.clear()
        _AGG_CACHE_STATS.update(hit=0, miss=0)
