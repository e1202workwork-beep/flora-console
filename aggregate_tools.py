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

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.01-r3"
import math
import re
import re as _re
from collections import defaultdict, OrderedDict
import threading
from datetime import date, datetime, timedelta

# 關鍵相依防禦: 混版缺 payment_tools/order_lines 唔好成個查詢爆,
# 用基本後備計 (金額/已付快取), 唔估數。
try:
    from payment_tools import payment_state, receipts_by_invoice
except Exception:
    def receipts_by_invoice(rows):
        return {}
    def payment_state(row, receipts_map=None):
        amt = _num((row or {}).get("Amt") or (row or {}).get("總額(自動)"))
        paid = _num((row or {}).get("Paid Amount"))
        return {"amount": amt, "paid": paid,
                "remaining": max(amt - paid, 0.0),
                "status": "已付" if amt and paid >= amt else "未付",
                "receipts": [], "latest_date": ""}
try:
    from order_lines import product_sales
except Exception:
    def product_sales(orders, line_rows, period_ok=None):
        return {}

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
    "蓝": "藍", "桥": "橋", "远": "遠", "龙": "龍", "凤": "鳳", "云": "雲",
    "风": "風", "飞": "飛", "腾": "騰", "网": "網", "络": "絡", "软": "軟",
    "码": "碼", "环": "環", "绿": "綠", "节": "節", "创": "創", "维": "維",
    "护": "護", "装": "裝", "饰": "飾", "设": "設", "计": "計", "广": "廣",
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


# 電話/密碼: 查詢頁明確拒絕, 就算 Shared 文件/CRM 有都唔出 (防截圖外洩/
# 未登入搜到)。電話費係支出項目, 唔係號碼, 照計。密碼系統本身唔儲存。
_PASSWORD_WORDS = ("密碼", "password", "passwd", "登入碼", "驗證碼",
                   "otp", "pin碼", "保安碼")
_PHONE_WORDS = ("電話號碼", "聯絡電話", "手提電話", "手機號碼", "電話",
                "手機", "phone number", "phone no", "telephone",
                "mobile number", "contact number")


def sensitive_refusal(q):
    """電話號碼/密碼問題嘅明確拒絕句; 唔係回 None。app 檢索前同
    aggregate 入口都要行, 唔可以跌去 AI/Shared 文件拎出嚟。"""
    s = _norm(q)
    if _has(s, _PASSWORD_WORDS):
        return ("唔會提供密碼／驗證碼：系統唔儲存密碼，登入驗證碼只會"
                "寄去本人電郵，查詢頁唔會顯示任何密碼或驗證碼。")
    # 電話費/上網費係 Finance 支出, 唔拒絕
    s2 = s.replace("電話費", "").replace("電話/通訊", "")
    if _has(s2, _PHONE_WORDS):
        return ("唔會喺查詢頁提供電話號碼（就算文件或客戶資料有都唔出）。"
                "有權限嘅同事請去「客戶資料」頁查閱。")
    return None


_BARE_STOP = ("展覽", "展會", "交圖", "攤位", "合約", "合同", "訂單",
              "發票", "客戶", "員工", "部門", "產品", "貨品", "庫存",
              "收入", "支出", "開單", "收款", "未付", "已付", "幾多",
              "邊個", "邊間", "邊位", "排名", "第一", "最多", "電話",
              "密碼", "電郵", "聯絡", "資料", "查詢", "邊", "咩", "點",
              "彙總", "總結", "概覽", "銷售", "報告", "情況", "清單",
              "年", "月", "現金流", "收款率", "排名", "customer",
              "top", "largest", "biggest", "summary", "summarize",
              "sales", "order", "invoice", "最近", "最大", "最高",
              "一張", "邊張", "邊個", "賣", "政策", "假期",
              "policy", "邊間")


def is_bare_name_query(q):
    """裸名: 成條問題只係一個名, 冇意圖字 (藍天科技有限公司/星橋/火箭)。
    呢類要出客戶摘要或明講搵唔到, 唔好跌去 AI 估。文件關鍵字
    (展覽/交圖等) 唔算裸名, 照行文件查詢。"""
    s = _norm(q).strip(" ？?。．.，,、：:；;「」『』\"\'")
    if not (2 <= len(s) <= 16):
        return False
    if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9（）()·\- ]+", s):
        return False
    if any(w in s for w in _BARE_STOP):
        return False
    return True


_RANK_COUNT_WORDS = ("最多訂單", "訂單最多", "最多單", "單最多",
                     "訂單數量最多", "最多張單", "邊個最多單")
_RANK_AMOUNT_WORDS = ("買最多", "買得最多", "購買最多", "幫襯最多",
                      "排名第一", "第一名", "最大客戶", "客戶排名",
                      "邊個客戶最大", "邊個客最大", "邊位買最多",
                      "邊個客買最多", "邊間買最多", "largest customer",
                      "top customer", "biggest customer")


def _ranking_kind(s):
    """'count'=按訂單張數排名 / 'amount'=按開單金額 / None。"""
    if _has(s, ("產品", "貨品")) and not _has(s, ("客", "公司")):
        return None
    if _has(s, _RANK_COUNT_WORDS):
        return "count"
    if _has(s, _RANK_AMOUNT_WORDS):
        return "amount"
    if _has(s, ("客戶", "邊個客", "邊間公司", "邊位客")) and _has(
            s, ("最高", "最多", "最大", "排名")) and not _has(
            s, ("邊張", "邊單", "一張", "單張")):
        return "amount"
    return None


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
                "who", "邊間公司", "邊個客", "邊啲單", "有邊啲", "有邊間",
                "排名", "彙總", "總結", "summary", "summarize", "overview",
                "收款率", "回款率", "淨現金流", "最大客戶", "最近訂單",
                "排名第一", "第一名", "買最多", "買得最多", "最多訂單",
                "訂單最多", "最多單",
                "最新訂單", "付清", "結清", "最近一張", "最大一張",
                "最近訂單", "邊張單"),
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
    # 意圖先行: 明確日期範圍/精確日優先過年月, 唔好將
    # 2026-12-01至12-31 讀成 2026 年 1 月, 精確日唔好擴成全月
    _full = [(int(a), int(b), int(c)) for a, b, c in
             re.findall(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", s)]
    _full += [(int(a), int(b), int(c)) for a, b, c in
              re.findall(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]", s)]
    def _mk(y, mo, d):
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    if len(_full) >= 2:
        d1, d2 = _mk(*_full[0]), _mk(*_full[1])
        if not d1 or not d2:
            return ("invalid",)
        return ("range", min(d1, d2), max(d1, d2))
    if len(_full) == 1:
        d1 = _mk(*_full[0])
        if not d1:
            return ("invalid",)
        # 短寫尾: 至12-31 / 至12月31日 (繼承年份)
        _tail = re.search(
            r"(?:至|到|~|～|–|—)\s*(?:(\d{1,2})[-/](\d{1,2})"
            r"|(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?)", s)
        if _tail:
            mo = int(_tail.group(1) or _tail.group(3))
            dd = int(_tail.group(2) or _tail.group(4))
            d2 = _mk(d1.year, mo, dd)
            if not d2:
                return ("invalid",)
            return ("range", min(d1, d2), max(d1, d2))
        return ("range", d1, d1)
    _cn_range = re.search(
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?\s*(?:至|到|~|～|–|—|-)\s*"
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?", s)
    if _cn_range:
        _ym = re.search(r"(20\d{2})\s*年", s)
        y = int(_ym.group(1)) if _ym else (
            today.year - 1 if int(_cn_range.group(1)) > today.month
            else today.year)
        d1 = _mk(y, int(_cn_range.group(1)), int(_cn_range.group(2)))
        d2 = _mk(y, int(_cn_range.group(3)), int(_cn_range.group(4)))
        if not d1 or not d2:
            return ("invalid",)
        return ("range", min(d1, d2), max(d1, d2))
    _cn_day = re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日號](?!單)", s)
    if _cn_day and "邊個月" not in s:
        mo, dd = int(_cn_day.group(1)), int(_cn_day.group(2))
        _ym = re.search(r"(20\d{2})\s*年", s)
        y = int(_ym.group(1)) if _ym else (
            today.year - 1 if mo > today.month else today.year)
        d1 = _mk(y, mo, dd)
        return ("range", d1, d1) if d1 else ("invalid",)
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
        _em = re.search(r"\b" + _name + r"\b\s*(20\d{2})", s) or \
            re.search(r"(20\d{2})\s*\b" + _name + r"\b", s)
        if _em:
            return int(_em.group(1)), _mn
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
                  "邊個產品", "邊隻產品", "邊件產品", "產品賣得",
                  "邊樣貨", "邊種貨", "賣得最多", "賣得最好", "最好賣",
                  "按產品", "每樣產品", "每個產品", "產品排名", "貨品排名",
                  "description銷售", "按description", "每樣貨", "邊樣賣",
                  "product sales", "best selling", "best-selling",
                  "top product", "by product", "by description")


def _entity(s):
    # 意圖先行: 彙總/收款率/淨現金流/最大客戶/最近訂單/邊個月最高
    if _has(s, ("預測", "forecast")) and _has(s, ("現金流", "收入", "銷售")):
        return None
    if _has(s, ("收款率", "回款率", "collection rate", "淨現金流",
                "net cash", "cash flow", "彙總", "總結", "概覽",
                "summary", "summarize", "overview", "最大客戶",
                "客戶排名", "邊個客戶最大", "邊個客最大",
                "largest customer", "top customer", "biggest customer",
                "最近訂單", "最新訂單", "最近一張單", "最新一張單",
                "最後一張單", "最近嘅訂單", "最近一張訂單",
                "最大一張", "最高一張", "邊張單最大", "邊張單最高")) \
            or re.search(r"最近\s*\d+\s*[張單]", s):
        return "orders"
    if "邊個月" in s and _has(s, W["expense"] + W["salary"] + W["rent"]) \
            and not _has(s, W["received"] + W["invoiced"]):
        return "expense_item" if _has(
            s, W["salary"] + W["mpf"] + W["rent"]) else "expense"
    if "邊個月" in s and _has(s, ("最高", "最多", "最大", "收入", "開單",
                                  "銷售", "收款", "邊個月最好", "未付")):
        return "orders"
    if _has(s, _PRODUCT_WORDS):
        return "product"
    if _has(s, ("賣咗", "賣出", "銷售咗", "sold")) \
            and not _has(s, ("開單", "收入", "未付")):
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
        return "supplier" if _has(s, W["supplier"]) and _has(
            s, ("幾多個", "幾多間", "幾多位", "數量", "count",
                "how many supplier")) and not _has(
            s, ("幾多錢", "金額", "總額")) else "procurement"
    if _has(s, W["supplier"]) and _has(s, ("幾多", "多少", "數量", "count")):
        return "supplier"
    if _has(s, W["customer"]) and _has(s, ("幾多", "多少", "數量", "count")) \
            and not _has(s, W["received"] + W["invoiced"] + W["outstanding"] +
                         W["paid"] + W["order"] + ("單", "公司")):
        return "customer"
    if _ranking_kind(s):
        return "orders"
    if "定" in s and _has(s, ("邊個大", "邊間大", "邊個多", "邊間多",
                              "邊個勁", "邊間勁")):
        return "orders"
    # 員工薪金幾多 = 薪金支出 (Finance), 唔係員工數; 問人數先去 staff
    if _has(s, W["salary"] + W["mpf"]) and not _has(
            s, ("幾多員工", "幾多人", "人數", "幾多位員工", "headcount")):
        return "expense_item"
    if _has(s, W["staff"]) and (_has(s, ("幾多", "多少", "數量", "count"))
                                 or re.search(r"[\u4e00-\u9fff]{2,}部", s)):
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
    "product": ["Sales", "訂單明細", "CRM"],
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
    "profit": ["Sales", "Sales棺材", "Finance", "收款紀錄", "CRM"],
    "expense": ["Finance"],
    "expense_item": ["Finance"],
    "orders": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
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


# ---- 實體解析: 正規化去後綴 + 簡稱 + 相似澄清 + 不存在明講 ----
# 原則: 問題指名咗實體就只答嗰個; 解析唔到/相似就澄清或講搵唔到,
# 絕對唔可以用全體總額冒充指定實體嘅數字。
_NAME_SUFFIXES = ("股份有限公司", "有限公司", "集團公司", "集團", "公司",
                  "企業", "商行", "limited", "ltd.", "ltd", "co.")
_INDUSTRY_SUFFIXES = ("科技有限公司", "科技", "食品", "餐飲", "文具", "零售",
                      "物流", "貿易", "工程", "服務", "電子", "實業",
                      "發展", "投資", "管理", "設計", "印刷", "包裝",
                      "運輸", "建材", "醫療", "教育", "旅遊", "地產",
                      "物業", "機械", "化工", "紡織", "服裝", "傢俬",
                      "家具", "燈飾", "玩具", "禮品", "廣告", "傳媒",
                      "金融", "保險", "農業", "漁業", "礦業", "能源")


def _core_name(name):
    """公司名正規化: 去空白標點同公司後綴 (有限公司/集團/公司/Limited)。
    藍天科技有限公司->藍天科技; 海港零售集團有限公司->海港零售;
    示範貿易（香港）有限公司->示範貿易香港 (保留地區字眼分辨相似名)。"""
    n = re.sub(r"[\s（）()【】\[\]·・.,，、\-—_]+", "", _norm(name))
    changed = True
    while changed:
        changed = False
        for suf in _NAME_SUFFIXES:
            if n.endswith(suf) and len(n) > len(suf):
                n = n[:-len(suf)]
                changed = True
    return n


def _alias_forms(name, extra=()):
    """一個客戶所有可接受講法: 全名/去後綴/CRM簡稱/去行業字簡稱。
    藍天科技有限公司 -> {藍天科技有限公司, 藍天科技, 藍天}。"""
    forms = set()
    for raw in (name,) + tuple(extra):
        if not _s(raw):
            continue
        forms.add(re.sub(r"\s+", "", _norm(raw)))
        core = _core_name(raw)
        if len(core) >= 2:
            forms.add(core)
            for ind in _INDUSTRY_SUFFIXES:
                if core.endswith(ind) and len(core) - len(ind) >= 2:
                    forms.add(core[:-len(ind)])
    return {f for f in forms if len(f) >= 2}


def _customer_index(tables):
    """{canonical全名: set(forms)}: CRM 為準, 訂單表名按 core 合併
    (訂單寫簡稱、CRM 寫全名都係同一間)。"""
    index = {}
    core_to_canon = {}
    for r in tables.get("CRM") or []:
        canon = _s(_first(r, ("客戶名稱", "Customer")))
        if not canon:
            continue
        extra = [_s(r.get(c)) for c in
                 ("簡稱", "公司簡稱", "中文公司名稱", "英文公司名稱")]
        index.setdefault(canon, set()).update(_alias_forms(canon, extra))
        core_to_canon.setdefault(_core_name(canon), canon)
    for tname in ("Sales", "Sales棺材"):
        for r in tables.get(tname) or []:
            nm = _s(_first(r, ("Customer", "客戶", "客戶名稱")))
            if not nm:
                continue
            canon = core_to_canon.get(_core_name(nm), nm)
            index.setdefault(canon, set()).update(_alias_forms(nm))
            index[canon].update(_alias_forms(canon))
            core_to_canon.setdefault(_core_name(nm), canon)
    return index


_GENERIC_MENTION = {
    "邊間", "邊個", "邊啲", "邊張", "邊單", "邊位", "邊樣", "邊種", "邊款",
    "邊幾", "邊度", "哪家", "哪些", "哪個", "哪張", "邊個月", "邊個部門",
    "今個月", "上個月", "呢個月", "這個月", "今月", "上月", "今年", "上年",
    "去年", "本月", "本年", "今日", "今天", "全部", "所有", "全體", "總共",
    "合計", "一共", "最高", "最低", "最大", "最小", "最多", "最少", "平均",
    "最近", "最新", "最後", "收入", "支出", "開支", "費用", "成本", "開單",
    "收款", "回款", "營業額", "銷售額", "生意額", "訂單", "發票", "客戶",
    "客人", "公司", "部門", "產品", "貨品", "員工", "同事", "供應商",
    "合約", "合同", "庫存", "逾期", "部分", "付款", "未付", "已付", "未收",
    "已收", "應收", "應付", "欠款", "租金", "薪金", "人工", "工資", "醫療",
    "交通", "膳食", "住宿", "應酬", "雜項", "製作", "禮品", "參展", "強積金",
    "邊", "幾多", "多少", "幾錢", "邊幾間", "邊幾張", "邊幾單", "第一",
    "第二", "第三", "邊一間", "邊一個", "邊一張", "邊一單", "彙總", "總結",
    "銷售", "賬款", "帳款", "拖欠", "未結", "已結", "尾數", "生意", "貨款",
    "單據", "金額", "總額", "數量", "筆數", "邊幾位", "邊幾間公司",
    "概覽", "報告", "現金流", "淨現金流", "收款率", "回款率", "排名",
    "清單", "情況", "係邊個", "係邊間", "係邊張", "最大客戶",
    "港幣", "美元", "美金", "人民幣", "歐元", "日圓", "日元", "英鎊",
    "澳元", "台幣", "新加坡元", "澳門幣", "星元", "第一季", "第二季",
    "第三季", "第四季", "上半年", "下半年", "部分付款", "逾期",
}
_MENTION_TAIL = (r"(?:未付清|未收清|已付清|付清|結清|未付|未收|已收|已付|"
                 r"開單|收入|支出|收款|回款|訂單|銷售|賣咗|賣|欠|嘅|的|"
                 r"總額|金額|幾多|多少|係邊|邊|有幾|電郵|聯絡|資料)")


def _candidate_mention(s):
    """抽問題指名嘅實體候選 (未解析): 引號名 / X有限公司 / 開頭名+意圖字 /
    查客戶X。抽唔到回 '' (即冇指名, 可以答全體)。"""
    m = re.search(r"[「『\"]([^「『\"」』]{2,20})[」』\"]", s)
    if m:
        return m.group(1).strip()
    m = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,}(?:有限公司|公司))", s)
    if m and m.group(1) not in _GENERIC_MENTION \
            and not m.group(1).startswith(("邊", "哪")):
        return m.group(1)
    m = re.search(r"(?:查客戶|查公司|客戶|公司)[:：\s]*"
                  r"([\u4e00-\u9fff]{2,10}?)(?=" + _MENTION_TAIL + r"|$|[？?，。\s])", s)
    if m and m.group(1) not in _GENERIC_MENTION:
        return m.group(1)
    # 開頭指名: 先剝日期/禮貌字, 名+意圖字 (海港物流未付/火星貿易開單)
    t = re.sub(r"^(20\d{2}年)?(\d{1,2}月)?(\d{1,2}[日號])?", "", s)
    t = re.sub(r"^(20\d{2})[-/]\d{1,2}([-/]\d{1,2})?", "", t)
    m = re.match(r"([\u4e00-\u9fff]{2,10}?)(?=" + _MENTION_TAIL + r")", t)
    if m and m.group(1) not in _GENERIC_MENTION \
            and not any(m.group(1).startswith(g) for g in
                        ("邊", "哪", "今", "上", "呢", "這", "最", "幾")):
        return m.group(1)
    return ""


def _common_prefix(a, b):
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _resolve_customer(s, tables):
    """回 (status, value):
    ok->[canonical...] / ambiguous->[canonical...] /
    similar->(candidate,[canonical...]) / notfound->candidate / none->None
    """
    index = _customer_index(tables)
    if not index:
        return "none", None
    s_flat = re.sub(r"\s+", "", s)
    hits = []  # (form_len, canonical, form)
    for canon, forms in index.items():
        core = _core_name(canon)
        for f in forms:
            if not f or f not in s_flat:
                continue
            idx = s_flat.index(f)
            nxt = s_flat[idx + len(f):idx + len(f) + 2]
            # 簡稱後面跟住另一行業字 (海港物流 vs 海港零售/青山食品 vs
            # 青山餐飲) 係相似名, 要澄清, 唔好當命中
            if f != core and nxt in _INDUSTRY_SUFFIXES \
                    and not core.startswith(f + nxt):
                continue
            hits.append((len(f), canon, f))
    if hits:
        hits.sort(key=lambda x: -x[0])
        longest = hits[0][0]
        # 最長講法命中嘅客戶; 較短但唔同客戶又唔係最長講法一部分 = 多客戶
        canons, seen_forms = [], []
        for ln, canon, f in hits:
            if any(f in sf or sf in f for sf in seen_forms):
                continue
            seen_forms.append(f)
            if canon not in canons:
                canons.append(canon)
        if len(canons) == 1:
            canon, form = canons[0], hits[0][2]
            # 講法同時係另一間 core 嘅開頭 (示範貿易 vs 示範貿易香港)
            # 而問題冇寫嗰間更長講法 -> 歧義, 要揀
            others = [c for c in index if c != canon
                      and _core_name(c).startswith(form)
                      and _core_name(c) != form
                      and not any(len(f2) > len(form) and f2 in s_flat
                                  for f2 in index[c])]
            if others:
                return "ambiguous", [canon] + sorted(others)
            return "ok", canons
        # 同一講法對多間 (簡稱撞名) -> 歧義; 唔同講法各一間 -> 多客戶
        top = [c for ln, c, f in hits if ln == longest]
        if len(set(top)) > 1 and len(seen_forms) == 1:
            return "ambiguous", sorted(set(top))
        return "ok", canons
    cand = _candidate_mention(s)
    # 候選含意圖字眼 (收咗/拖數/收唔到錢) 唔係公司名, 唔好誤判不存在
    if not cand or cand in _GENERIC_MENTION or cand.startswith(
            ("按", "每", "逐", "各")) or any(
            cand.startswith(g) for g in _GENERIC_MENTION if len(g) >= 2) \
            or cand.endswith("咗") or _has(cand, (
                "拖數", "收唔到", "未付", "未收", "已收", "已付", "開單",
                "收入", "支出", "幾多", "最勁", "最多", "最高", "欠款",
                "訂單", "發票", "邊間", "邊個", "部分", "逾期", "仲欠",
                "拖", "季", "港幣", "美元", "人民幣", "歐元", "日圓")):
        return "none", None
    cand_core = _core_name(cand)
    similar = []
    for canon in index:
        core = _core_name(canon)
        pref = _common_prefix(cand_core, core)
        if pref >= 2 and cand_core != core:
            similar.append((pref, canon))
    if similar:
        similar.sort(key=lambda x: (-x[0], x[1]))
        return "similar", (cand, [c for _, c in similar[:5]])
    return "notfound", cand


def _customer_block_message(status, value):
    """ambiguous/similar/notfound 嘅回覆; ok/none 回 None。"""
    if status == "ambiguous":
        return ("【需要揀選】\n你指邊一間？\n" +
                "\n".join(f"{i+1}. {h}" for i, h in enumerate(value)))
    if status == "similar":
        cand, sims = value
        return (f"資料入面搵唔到「{cand}」嘅紀錄。你係咪指以下邊一間？\n" +
                "\n".join(f"{i+1}. {h}" for i, h in enumerate(sims)) +
                "\n【需要揀選】請揀一間，我唔會用全體數字代替。")
    if status == "notfound":
        return (f"資料入面搵唔到「{value}」嘅紀錄，"
                "唔會用全體數字代替。")
    return None


def _customer_summary(name, tables):
    """裸名/查客戶摘要: 聯絡人/電郵/訂單數/開單/未付/最近訂單。
    唔出電話 (查詢頁拒絕政策)。"""
    crm = tables.get("CRM") or []
    orders = (tables.get("Sales") or []) + (tables.get("Sales棺材") or [])
    rows = [r for r in crm
            if _core_name(_s(_first(r, ("客戶名稱", "Customer"))))
            == _core_name(name)]
    r = rows[0] if rows else {}
    mine = [o for o in orders
            if _core_name(_s(_first(o, ("客戶", "Customer", "客戶名稱"))))
            == _core_name(name)]
    pass  # payment_tools 頂層防禦 import
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    total = sum(payment_state(o, rmap)["amount"] for o in mine)
    remain = sum(payment_state(o, rmap)["remaining"] for o in mine)
    invs = [_s(_first(o, ("Invoice No.", "INV NO.", "單號"))) for o in mine]
    cur = _currency(mine[0]) if mine else "HKD"
    parts = [name]
    if _s(r.get("聯絡人")):
        parts.append(f"聯絡人 {_s(r.get('聯絡人'))}")
    if _s(r.get("Email") or r.get("電郵")):
        parts.append(f"電郵 {_s(r.get('Email') or r.get('電郵'))}")
    parts.append(f"訂單 {len(mine)} 張"
                 + (f"（{'、'.join(i for i in invs if i)}）" if mine else ""))
    if mine:
        parts.append(f"開單總額 {_fmt(cur, total)}")
        parts.append(f"未付 {_fmt(cur, remain)}")
    return parts[0] + "：" + "，".join(parts[1:]) + "。（由客戶資料同訂單表直接查，唔經 AI。）"


_DEMONSTRATIVE_ORDER = ("那個訂單", "呢個訂單", "這個訂單", "嗰個訂單",
                        "那張訂單", "呢張訂單", "這張訂單", "嗰張訂單",
                        "那張單", "呢張單", "這張單", "嗰張單",
                        "那個單", "呢個單", "這個單", "嗰個單")


def _lookup_answer(q, tables):
    """單一訂單/客戶/電郵查詢 + 歧義 + 冇答案。回 None 表示唔係呢類問題。"""
    s = _norm(q)
    _sens = sensitive_refusal(q)
    if _sens:
        return _sens
    if _has(s, _DEMONSTRATIVE_ORDER) and not re.search(
            r"[A-Za-z]{2,}-\d{3,}|\d{4,}", q or ""):
        _recent = []
        for _o in (tables.get("Sales") or []) + \
                (tables.get("Sales棺材") or []):
            _inv = _s(_first(_o, ("Invoice No.", "INV NO.", "單號")))
            _d = _parse_date(_first(
                _o, ("Invoice Date", "發票日期", "訂購日期",
                     "Date of INV")))
            if _inv:
                _recent.append((_d or date.min, _inv,
                                _s(_first(_o, ("客戶", "Customer",
                                                "客戶名稱")))))
        _recent.sort(reverse=True)
        if len(_recent) >= 2:
            return ("【需要揀選】\n你指邊一張訂單？最近幾張係：\n" +
                    "\n".join(
                        f"{i+1}. {inv}（{cust}，{d.isoformat()}）"
                        for i, (d, inv, cust) in enumerate(_recent[:5])) +
                    "\n揀一張，或者俾訂單號／客戶名，我先查到嗰張單，"
                    "唔會估。")
        return ("【需要揀選】\n你指邊一張訂單？請俾訂單號（例如 INV-1001）"
                "或者客戶名，我先查到嗰張單，唔會估。")
    if s.strip(" ？?。．.，,") in ("邊間公司", "邊個客戶", "邊個客",
                                   "邊間", "邊一間公司", "邊一個客戶"):
        _names = sorted({_s(_first(r, ("客戶名稱", "Customer")))
                         for r in tables.get("CRM") or []} - {""})
        return ("【需要揀選】\n你指邊一間公司？請俾公司名" +
                ("，或者喺下面揀：\n" + "\n".join(
                    f"{i+1}. {n}" for i, n in enumerate(_names[:10]))
                 if len(_names) >= 2 else "，我先查到，唔會估。"))
    orders = (tables.get("Sales") or []) + (tables.get("Sales棺材") or [])
    crm = tables.get("CRM") or []
    names = sorted({_s(_first(r, ("客戶名稱", "Customer", "簡稱"))) for r in crm} - {""})
    # 實體解析先行: 指名客戶要解析到唯一一間先計數; 相似/歧義要澄清,
    # 不存在要明講搵唔到, 唔可以跌去答全體總數。訂單號/電郵查詢優先。
    _has_inv = any(_s(_first(o, ("Invoice No.", "INV NO.", "單號")))
                   and _s(_first(o, ("Invoice No.", "INV NO.", "單號"))).lower()
                   in (q or "").lower() for o in orders)
    # 分組/排名字眼入面嘅「客戶」唔係指名客戶 (按客戶/客戶排名/邊個客戶)
    _s_nogrp = s
    for _g in ("按客戶", "每個客戶", "每間公司", "客戶排名", "最大客戶",
               "邊個客戶", "邊啲客戶", "邊間公司", "客戶未付排名",
               "按月", "每月", "逐月"):
        _s_nogrp = _s_nogrp.replace(_g, "")
    _cust_q = not _has(s, ("賣", "產品", "貨品", "供應商", "採購", "入貨",
                           "合約", "合同", "庫存", "員工", "入職", "部門",
                           "推廣", "campaign", "淨現金流", "收款率",
                           "支出", "開支", "費用", "薪金", "租金",
                           "待確認收款", "未出貨", "出貨", "假期", "政策",
                           "回款率", "彙總", "總結", "summary",
                           "summarize", "最大客戶", "客戶排名",
                           "最近訂單", "最新訂單", "邊個月")
                       + _EXPENSE_ALIAS) \
        or "客戶" in _s_nogrp or "查客戶" in s
    _status, _value = _resolve_customer(s, tables) if _cust_q else ("none", None)
    if not _has_inv and not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", q or ""):
        _block = _customer_block_message(_status, _value)
        if _block and (_status in ("ambiguous", "similar")
                       or _intent(s, q)
                       or _has(s, ("查", "訂單", "電郵", "聯絡",
                                   "客戶", "公司"))):
            return _block
    # 裸名 (冇意圖字): 解析到出摘要, 相似/歧義上面已澄清,
    # 完全搵唔到明講 (火箭), 唔跌去 AI 估一個答案出嚟。
    if is_bare_name_query(q):
        if _status == "ok":
            return "\n".join(_customer_summary(n, tables) for n in _value)
        if _status in ("ambiguous", "similar"):
            return _customer_block_message(_status, _value)
        return (f"資料入面搵唔到「{_norm(q).strip()}」嘅客戶紀錄。"
                "如係查文件，請加多啲關鍵字；如係查客戶，請檢查名稱。")
    # 彙總數字問題唔好俾客戶資料查詢截走 (「查下X收入幾多」要計數,
    # aggregate 會按解析到嘅客戶篩選); 電郵/聯絡/查客戶先係資料查詢
    if _status == "ok" and not _has(s, ("電郵", "email", "聯絡", "查客戶")) \
            and _has(s, W["numeric"] + W["received"] + W["invoiced"] +
                     W["outstanding"] + W["paid"] + W["overdue"] +
                     ("排名", "最大", "彙總", "總結", "summary")):
        return None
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
                pass  # payment_tools 頂層防禦 import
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
            if _s(r.get("Email") or r.get("電郵")).lower() == em.group(0).lower():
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
    # 客戶查詢 (全名/去後綴/簡稱都認, 繁簡通用)
    if _status == "ok" and (_has(s, ("電郵", "email", "聯絡", "查客戶",
                                     "資料", "訂單", "订单", "嘅單"))
                             or _has(q or "", ("查客戶", "查下", "查吓"))):
        n = _value[0]
        r = next((x for x in crm
                  if _core_name(_s(_first(x, ("客戶名稱", "Customer"))))
                  == _core_name(n)), {})
        mine = [o for o in orders
                if _core_name(_s(_first(o, ("客戶", "Customer", "客戶名稱"))))
                == _core_name(n)]
        return _customer_summary(n, tables)
    return None


def needed_tables(q):
    if sensitive_refusal(q):
        return []  # app 先出拒絕句, 唔載表唔檢索
    if _has(_norm(q), _DEMONSTRATIVE_ORDER) or is_bare_name_query(q):
        return ["Sales", "Sales棺材", "CRM", "收款紀錄"]
    if re.search(r"[A-Za-z]{2,}-\d{3,}|[\w.+-]+@[\w-]+\.[\w.]+|查客戶|查訂單|號單", q or ""):
        return ["Sales", "Sales棺材", "CRM", "收款紀錄"]
    s = _norm(q)
    if not _intent(s, q):
        return []
    # 多意圖/彙總要齊訂單+收款+Finance+CRM, 唔好只拎一半表答一半
    if _has(s, ("淨現金流", "net cash", "cash flow", "彙總", "總結",
                "概覽", "summary", "summarize", "overview")) or (
            _has(s, W["expense"]) and _has(s, W["received"] + W["invoiced"])):
        return ["Sales", "Sales棺材", "收款紀錄", "CRM", "Finance"]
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
    pass  # payment_tools 頂層防禦 import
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


def _is_settled_phrase(s):
    # 已付清/付清咗/結清 = 累計已收 >= 訂單金額; 未付清係 outstanding 唔算
    if _has(s, ("已付清", "付清咗", "付清晒", "全部付清", "已結清",
                "結清咗", "找清咗", "已找清", "fully paid", "paid in full")):
        return True
    return bool(re.search(r"(?<!未)(?<!未收)付清(?!楚)", s)) and \
        not _has(s, ("未付清", "未收清"))


def _modes_mentioned(s):
    """多意圖偵測: 問題同時問邊幾種數 (開單/已收/未收/逾期/部分/付清)。"""
    modes = []
    if _has(s, ("開單", "發票總額", "銷售額", "訂單總額", "生意額",
                "invoiced", "billing")):
        modes.append("invoiced")
    if _has(s, ("收入", "已收", "收款", "回款", "收咗", "收左", "revenue",
                "received", "collected")) and not _has(
            s, ("收款率", "回款率", "待確認收款")):
        modes.append("received")
    if _has(s, ("部分付款", "部分收款", "partially paid")):
        modes.append("partial")
    elif _has(s, W["overdue"]):
        modes.append("overdue")
    elif _has(s, ("未付", "未收", "應收", "欠款", "仲欠", "拖數",
                  "outstanding", "unpaid", "receivable")):
        modes.append("outstanding")
    if _is_settled_phrase(s):
        modes.append("settled")
    return modes


def _order_mode(s):
    if _has(s, ("部分付款", "部分收款", "付咗一部分", "俾咗一部分", "找咗一部分",
                "partially paid", "partial payment")):
        return "partial"
    if _is_settled_phrase(s):
        return "settled"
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
    pass  # payment_tools 頂層防禦 import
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
            elif mode == "settled":
                if st["amount"] <= 0 or st["remaining"] > 0.005:
                    continue
                d, amt = _inv_date(row, kind), st["amount"]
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


def _filter_customer_items(s, tables, items):
    """按解析到嘅客戶篩選; 回 (items, who_label, block_message)。"""
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return items, "", block
    if status != "ok":
        return items, "", None
    cores = {_core_name(c) for c in value}
    kept = [it for it in items
            if _core_name(_s(_first(it[3], ("Customer", "客戶", "客戶名稱"))))
            in cores]
    return kept, "、".join(value), None


def _single_order_answer(q, tables, period, today, recent=False):
    """最高/最低一張單、最近訂單: 答嗰一張 (或最近 N 張), 唔係客戶合計/全部。"""
    s = _norm(q)
    mode = _order_mode(s)
    if mode in ("turnover", "received"):
        mode = "invoiced"
    items, _fb = _order_items(q, tables, mode, period, today)
    items, who, block = _filter_customer_items(s, tables, items)
    if block:
        return block
    if not items:
        return (f"{_period_label(period)}{who + ' ' if who else ''}"
                "訂單：HK$0.00（訂單表入面冇紀錄）。（直接計算，唔經 AI。）")
    pass  # payment_tools 頂層防禦 import
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    def _line(it):
        d, amt, cur, row, _lab = it
        st = payment_state(row, rmap)
        inv = _s(_first(row, ("Invoice No.", "INV NO.", "單號")))
        cust = _s(_first(row, ("Customer", "客戶", "客戶名稱")))
        return (f"{inv}：客戶 {cust}，金額 {_fmt(cur, st['amount'])}"
                + (f"，剩餘 {_fmt(cur, st['remaining'])}"
                   if mode in ("outstanding", "overdue", "partial") else "")
                + f"，已收 {_fmt(cur, st['paid'])}，狀態 {st['status']}，"
                f"發票日期 {d.isoformat() if d else '冇日期'}")
    if recent:
        m = re.search(r"最近\s*(\d+)\s*[張單]", s)
        n = int(m.group(1)) if m else (5 if "幾張" in s or "幾單" in s else 1)
        items.sort(key=lambda it: (it[0] or date.min, it[1]), reverse=True)
        picked = items[:n] if n > 1 else \
            [it for it in items if it[0] == items[0][0]][:5]
        head = (f"最近訂單（發票日期 {picked[0][0].isoformat()}）"
                if n == 1 else f"最近 {len(picked)} 張訂單（按發票日期新至舊）")
        return head + "：\n" + "\n".join(f"- {_line(it)}" for it in picked) + \
            "\n（由訂單表直接計算，唔經 AI。）"
    want_min = _has(s, ("最低", "最小", "smallest", "lowest"))
    extreme = (min if want_min else max)(it[1] for it in items)
    picked = [it for it in items if abs(it[1] - extreme) < 0.005][:5]
    word = "最低" if want_min else "最高"
    basis = "剩餘金額" if mode in ("outstanding", "overdue", "partial") \
        else "訂單金額"
    return (f"{_period_label(period)}{who + ' ' if who else ''}"
            f"{word}一張單（按{basis}）：\n" +
            "\n".join(f"- {_line(it)}" for it in picked) +
            f"\n（共 {len(items)} 張入面揀一張，唔係客戶合計；"
            "由訂單表直接計算，唔經 AI。）")


def _customer_ranking_answer(q, tables, period, today, kind):
    """客戶排名: kind=count 按訂單張數, amount 按開單金額 (未付/收入
    講明就跟嗰個模式)。第一/邊個買最多只答第一 (同分列晒),
    淨講排名就列全表。"""
    s = _norm(q)
    mode = _order_mode(s)
    if mode in ("turnover", "received") and not _has(
            s, ("收入", "已收", "收款", "回款")):
        mode = "invoiced"
    items, _fb = _order_items(q, tables, mode, period, today)
    label = {"invoiced": "開單金額", "received": "已收款",
             "outstanding": "未付金額", "overdue": "逾期未付",
             "settled": "已付清金額", "partial": "部分付款仲欠"}.get(
                 mode, "開單金額")
    if not items:
        return (f"{_period_label(period)}客戶排名：冇訂單紀錄。"
                "（直接計算，唔經 AI。）")
    by_co = {}
    for d, amt, cur, row, _lab in items:
        co = _s(_first(row, ("Customer", "客戶", "客戶名稱"))) or "（未填客戶）"
        e = by_co.setdefault(co, {"total": 0.0, "n": 0, "cur": cur})
        e["total"] += amt
        e["n"] += 1
    ranked = sorted(by_co.items(),
                    key=lambda kv: (-(kv[1]["n"] if kind == "count"
                                      else kv[1]["total"]),
                                    -kv[1]["total"], kv[0]))
    basis = "訂單張數" if kind == "count" else label
    top_only = _has(s, ("第一", "邊位", "邊個", "邊間", "最多", "最大",
                        "top", "largest", "biggest"))
    if top_only:
        top_val = (ranked[0][1]["n"] if kind == "count"
                   else ranked[0][1]["total"])
        tops = [(co, e) for co, e in ranked
                if abs((e["n"] if kind == "count" else e["total"])
                       - top_val) < 0.005]
        lines = [f"{_period_label(period)}排名第一（按{basis}）："]
        for co, e in tops:
            lines.append(f"- {co}：{e['n']} 張單，{label} "
                         f"{_fmt(e['cur'], e['total'])}")
        lines.append("（由訂單表直接計算，唔經 AI。）")
        return "\n".join(lines)
    lines = [f"{_period_label(period)}客戶排名（按{basis}）："]
    for i, (co, e) in enumerate(ranked[:20], 1):
        lines.append(f"{i}. {co}：{e['n']} 張單，{label} "
                     f"{_fmt(e['cur'], e['total'])}")
    if len(ranked) > 20:
        lines.append(f"（其餘 {len(ranked) - 20} 間略）")
    lines.append("（由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _compare_customers_answer(q, tables, period, today):
    """X定Y邊個大啲: 兩間各自按同一口徑計, 答大嗰間連兩邊金額。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    if status != "ok" or len(value) < 2:
        return ("【需要揀選】\n你想比較邊兩間公司？請俾兩間公司名，"
                "我先計到，唔會估。")
    mode = _order_mode(s)
    if mode in ("turnover", "received") and not _has(
            s, ("收入", "已收", "收款", "回款")):
        mode = "invoiced"
    label = {"invoiced": "開單金額", "received": "已收款",
             "outstanding": "未付金額", "settled": "已付清金額"}.get(
                 mode, "開單金額")
    items, _fb = _order_items(q, tables, mode, period, today)
    totals = []
    for canon in value[:5]:
        mine = [a for _d, a, _c, r, _l in items
                if _core_name(_s(_first(
                    r, ("Customer", "客戶", "客戶名稱"))))
                == _core_name(canon)]
        totals.append((canon, sum(mine), len(mine)))
    totals.sort(key=lambda x: -x[1])
    lines = [f"{_period_label(period)}比較（按{label}），"
             f"{totals[0][0]} 較大："]
    for canon, total, n in totals:
        lines.append(f"- {canon}：{_fmt('HKD', total)}（{n} 張單）")
    lines.append("（由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _orders_answer(q, tables, period, today):
    s = _norm(q)
    if "定" in s and _has(s, ("邊個大", "邊間大", "邊個多", "邊間多",
                              "邊個勁", "邊間勁")):
        return _compare_customers_answer(q, tables, period, today)
    mode = _order_mode(s)
    metric = _metric(s)
    group = _group_by(s)
    # 最近訂單 / 最高單張: 意圖先行, 唔好列全部/答客戶合計
    if _has(s, ("最近訂單", "最新訂單", "最近一張單", "最新一張單",
                "最後一張單", "最近嘅訂單", "最近幾張單", "最近幾單",
                "最近一張訂單", "最新一張訂單", "最近一張",
                "最新一張")) \
            or re.search(r"最近\s*\d+\s*[張單]", s):
        return _single_order_answer(q, tables, period, today, recent=True)
    _single = (_has(s, ("最高", "最大", "最低", "最小", "最多", "最少",
                        "highest", "largest", "lowest", "smallest"))
               and _has(s, ("一張", "單張", "邊張", "邊單", "邊一張",
                            "邊一單")))
    if _single:
        return _single_order_answer(q, tables, period, today)
    # 最大客戶/排名第一/邊位買最多/最多訂單客戶: 按客戶排名, 唔係單張
    _rk = _ranking_kind(s)
    if _rk or _has(s, ("最大嘅客戶", "客戶開單排名", "按客戶排名",
                       "客戶排名")):
        return _customer_ranking_answer(q, tables, period, today,
                                        _rk or "amount")
    # 邊個月最高: 按月分組揀最高月 (冇指明模式當開單, 答案會寫明)
    if "邊個月" in s:
        metric = "max" if _has(s, ("最高", "最多", "最大", "最好")) else metric
        return _orders_answer_mode(q, tables, mode, period, today,
                                   metric, "month")
    if mode == "turnover":
        return (_orders_answer_mode(q, tables, "invoiced", period, today, metric, group)
                + "\n" + _orders_answer_mode(q, tables, "received", period, today, metric, group))
    # 多意圖答齊: 已收同未收 / 開單已收未收, 唔好只答一半
    modes = _modes_mentioned(s)
    if len(modes) >= 2 and not group:
        return "\n".join(_orders_answer_mode(
            q, tables, m, period, today,
            "count" if metric == "count" else "total", None) for m in modes)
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
             "settled": "已付清訂單",
             "partial": "部分付款訂單仲欠"}[mode]
    items, fallback = _order_items(q, tables, mode, period, today)
    items, who, _block = _filter_customer_items(s, tables, items)
    if _block:
        return _block
    _cur = _currency_filter(s)
    if _cur:
        items = [it for it in items if it[2] == _cur]
    head = f"{_period_label(period)}{who + ' ' if who else ''}{label}"
    basis = {"invoiced": "按發票日期", "received": "按付款日期、已收金額",
             "outstanding": "已開單未收清（部分付款只計剩餘）",
             "partial": "已收一部分、未收清，只計剩餘",
             "settled": "累計已收達到訂單金額先算付清，部分付款唔計",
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
                    _st = payment_state(row, receipts_by_invoice(tables.get("收款紀錄") or []))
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
    pass  # order_lines 頂層防禦 import
    s = _norm(q)
    orders = tables.get("Sales") or []
    # 指名客戶就只計佢嘅產品 (解析到先篩, 產品名唔好誤當客戶澄清)
    _st, _val = _resolve_customer(s, tables)
    who = ""
    if _st == "ok":
        cores = {_core_name(c) for c in _val}
        orders = [o for o in orders
                  if _core_name(_s(_first(o, ("Customer", "客戶",
                                              "客戶名稱")))) in cores]
        who = "、".join(_val) + " "
    agg = product_sales(
        orders, tables.get("訂單明細") or [],
        period_ok=lambda o: _in_period(_inv_date(o, "sales"), period))
    head = f"{_period_label(period)}{who}產品銷售（按訂單明細 Description）"
    if not agg:
        return f"{head}：HK$0（訂單明細冇紀錄）。（直接計算，唔經 AI。）"
    # 指定某個 description 就只答佢 (全名/部分名都認)
    hit = [d for d in agg if len(d) >= 2 and _norm(d) in s]
    ranked = sorted(agg.items(), key=lambda kv: -kv[1]["amount"])
    if hit:
        desc = max(hit, key=len)
        a = agg[desc]
        return (f"{_period_label(period)}{who}「{desc}」賣咗 {_fmt(a['currency'], a['amount'])}，"
                f"數量 {a['qty']:g}，涉及 {a['orders']} 張單。\n"
                "（按訂單明細逐行計算，舊單冇明細用原 description／「其他」計，唔經 AI。）")
    # 指名產品但搵唔到: 明講, 唔好答全部產品冒充
    cand = ""
    _qm = re.search(r"[「『\"]([^「『\"」』]{2,20})[」』\"]", s)
    _pm = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,}?)(?:產品|貨品)"
                    r"(?:賣|銷售|幾多|多少|總額|金額|排名|$)", s)
    if _qm:
        cand = _qm.group(1).strip()
    elif _pm and _pm.group(1) not in ("邊樣", "邊種", "邊款", "邊個",
                                       "邊隻", "邊件", "每個", "哪個",
                                       "每樣", "所有", "全部", "按"):
        cand = _pm.group(1)
    elif _has(s, ("賣咗", "賣出", "銷售咗")):
        cand = _candidate_mention(s)
        if cand in _GENERIC_MENTION or cand.startswith(
                ("邊", "今", "上", "呢", "這", "最")):
            cand = ""
    # 產品火箭/貨品火箭: 剝類別前綴先係產品名
    while cand.startswith(("產品", "貨品")) and len(cand) > 2:
        cand = cand[2:]
    if cand and _st != "ok":
        sub = [d for d in agg if cand in _norm(d) or _norm(d) in cand]
        if len(sub) == 1:
            desc, a = sub[0], agg[sub[0]]
            return (f"{_period_label(period)}「{desc}」賣咗 "
                    f"{_fmt(a['currency'], a['amount'])}，數量 {a['qty']:g}，"
                    f"涉及 {a['orders']} 張單。\n"
                    "（按訂單明細逐行計算，唔經 AI。）")
        if len(sub) > 1:
            return ("【需要揀選】\n你指邊樣產品？\n" + "\n".join(
                f"{i+1}. {d}：{_fmt(agg[d]['currency'], agg[d]['amount'])}"
                for i, d in enumerate(sorted(sub))))
        sims = [d for d in agg if _common_prefix(cand, _norm(d)) >= 2]
        return (f"資料入面搵唔到產品「{cand}」嘅銷售紀錄，"
                "唔會用全部產品銷售代替。"
                + (f"你係咪指：{'、'.join(sorted(sims)[:5])}？" if sims else ""))
    _tot = sum(a["amount"] for _, a in ranked)
    lines = [f"{head}共 {_fmt(ranked[0][1]['currency'], _tot)}，"
             f"賣得最多係「{ranked[0][0]}」"
             f"（{_fmt(ranked[0][1]['currency'], ranked[0][1]['amount'])}）："]
    for desc, a in ranked[:20]:
        lines.append(f"- {desc}：{_fmt(a['currency'], a['amount'])}"
                     f"（數量 {a['qty']:g}，{a['orders']} 張單）")
    if len(ranked) > 20:
        lines.append(f"- （其餘 {len(ranked) - 20} 樣略）")
    lines.append("（按訂單明細逐行計算，舊單冇明細用原 description／「其他」計，唔經 AI。）")
    return "\n".join(lines)



# ---- 部門解析 ----
_DEPT_ALIAS = {"sales": "Sales", "銷售": "Sales", "finance": "Finance",
               "財務": "Finance", "hr": "HR", "人事": "HR",
               "admin": "Admin", "行政": "Admin",
               "marketing": "Marketing", "市場推廣": "Marketing",
               "市場": "Marketing", "procurement": "Procurement",
               "採購": "Procurement", "銷售部": "Sales",
               "財務部": "Finance", "人事部": "HR", "行政部": "Admin",
               "採購部": "Procurement", "市場部": "Marketing"}
_DEPT_GENERIC = {"邊個", "每個", "各個", "所有", "全部", "哪個", "邊一",
                 "查詢", "邊", "各", "按"}


def _dept_mention(s, tables):
    """回 None / ('ok', internal, raw) / ('notfound', raw, [known])。
    指名部門唔存在要明講, 唔好答全體。"""
    m = re.search(r"([\u4e00-\u9fffA-Za-z]{2,12}?)部門", s)
    if not m:
        # 研發部員工 / 銷售部有幾多人: X部 + 員工/人手/幾多
        m2 = re.search(r"([\u4e00-\u9fff]{2,8}部)(?:員工|同事|人手|"
                       r"有幾|幾多|幾位|幾人|支出|開支|費用|收入|"
                       r"開單|未付|薪金|租金)", s)
        if not m2:
            return None
        raw = m2.group(1)
        for pref in ("邊個", "每個", "哪個", "查詢", "請問"):
            if raw.startswith(pref) and len(raw) > len(pref):
                raw = raw[len(pref):]
        if raw in ("部門",) or raw.endswith(("邊個", "每個")):
            return None
        return _dept_resolve(raw, tables)
    raw = m.group(1)
    for pref in ("邊個", "每個", "哪個", "邊一", "查詢", "請問", "幫我查"):
        if raw.startswith(pref) and len(raw) > len(pref):
            raw = raw[len(pref):]
    if raw in _DEPT_GENERIC or raw.endswith(("邊個", "每個", "哪個")):
        return None
    return _dept_resolve(raw, tables)


def _dept_resolve(raw, tables):
    known_vals = set()
    for tname in ("HR", "HR入職", "Procurement入貨", "Procurement出貨"):
        for r in tables.get(tname) or []:
            v = _s(_first(r, ("部門", "申請部門", "Department", "收貨部門")))
            if v:
                known_vals.add(v)
    if raw.lower() in _DEPT_ALIAS:
        return ("ok", _DEPT_ALIAS[raw.lower()], raw)
    if raw in known_vals:
        return ("ok", raw, raw)
    known = sorted(set(_DEPT_ALIAS.values()) | known_vals)
    return ("notfound", raw, known)


def _collection_rate_answer(q, tables, period, today):
    """收款率 = 期間開單訂單累計已收 / 期間開單總額, 連金額同 % 一齊答。"""
    s = _norm(q)
    items, _fb = _order_items(q, tables, "invoiced", period, today)
    items, who, block = _filter_customer_items(s, tables, items)
    if block:
        return block
    pass  # payment_tools 頂層防禦 import
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    invoiced = sum(a for _, a, c, _, _ in items if c == "HKD")
    paid = sum(min(payment_state(r, rmap)["paid"],
                   payment_state(r, rmap)["amount"])
               for _, _, c, r, _ in items if c == "HKD")
    rate = (paid / invoiced * 100) if invoiced else 0.0
    return (f"{_period_label(period)}{who + ' ' if who else ''}收款率 "
            f"{rate:.1f}%（期間開單 { _fmt('HKD', invoiced)}，"
            f"呢批單累計已收 {_fmt('HKD', paid)}，"
            f"仲欠 {_fmt('HKD', invoiced - paid)}，{len(items)} 張）。\n"
            "（收款率=期間開單訂單累計已收÷開單總額，直接計算唔經 AI。）")


def _summary_answer(q, tables, period, today, cashflow_only=False):
    """彙總/淨現金流/收入+支出: 金額答齊, 唔好漏一半。"""
    s = _norm(q)
    inv_items, _ = _order_items(q, tables, "invoiced", period, today)
    rec_items, _ = _order_items(q, tables, "received", period, today)
    inv_items, who, block = _filter_customer_items(s, tables, inv_items)
    if block:
        return block
    rec_items, _w, _b = _filter_customer_items(s, tables, rec_items)
    pass  # payment_tools 頂層防禦 import
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    invoiced = sum(a for _, a, c, _, _ in inv_items if c == "HKD")
    received = sum(a for _, a, c, _, _ in rec_items if c == "HKD")
    paid_on_inv = sum(min(payment_state(r, rmap)["paid"],
                          payment_state(r, rmap)["amount"])
                      for _, _, c, r, _ in inv_items if c == "HKD")
    outstanding = invoiced - paid_on_inv
    exp_items = _expense_items(tables, period)
    expense = sum(a for _, a, _, _, _ in exp_items)
    has_finance = "Finance" in tables
    head = f"{_period_label(period)}{who + ' ' if who else ''}"
    if cashflow_only:
        lines = [f"{head}淨現金流 {_fmt('HKD', received - expense)}：",
                 f"- 收入（已收款）{_fmt('HKD', received)}",
                 f"- 支出 {_fmt('HKD', expense)}"
                 + ("（全公司，冇按客戶拆）" if who else "")]
    elif _has(s, W["expense"]) and not _has(
            s, ("彙總", "總結", "概覽", "summary", "summarize", "overview")):
        lines = [f"{head}收入同支出：",
                 f"- 收入（已收款）{_fmt('HKD', received)}",
                 f"- 支出 {_fmt('HKD', expense)}"
                 + ("（全公司，冇按客戶拆）" if who else ""),
                 f"- 差額（淨現金流）{_fmt('HKD', received - expense)}"]
        if _has(s, ("開單", "銷售額", "發票總額")):
            lines.insert(1, f"- 開單（發票總額）{_fmt('HKD', invoiced)}"
                            f"（{len(inv_items)} 張）")
    else:
        rate = (paid_on_inv / invoiced * 100) if invoiced else 0.0
        lines = [f"{head}銷售彙總：",
                 f"- 開單（發票總額）{_fmt('HKD', invoiced)}"
                 f"（{len(inv_items)} 張）",
                 f"- 收入（已收款，按付款日期）{_fmt('HKD', received)}",
                 f"- 期間開單仲欠 {_fmt('HKD', outstanding)}",
                 f"- 收款率 {rate:.1f}%"
                 f"（期間開單累計已收 {_fmt('HKD', paid_on_inv)}）"]
        if has_finance:
            lines.append(f"- 支出 {_fmt('HKD', expense)}"
                         + ("（全公司，冇按客戶拆）" if who else ""))
            if not who:
                lines.append(f"- 淨現金流（收入-支出）"
                             f"{_fmt('HKD', received - expense)}")
        else:
            lines.append("- 支出：Finance 表未載入，今次唔計支出同淨現金流")
    lines.append("（開單按發票日期、收入按付款日期、支出按 Finance 報表，"
                 "直接計算唔經 AI。）")
    return "\n".join(lines)


def answer_query(q, tables, today=None):
    """tables: {表名: list[dict]}。答唔到/唔係數字問題回 None。"""
    today = today or date.today()
    tables = tables or {}
    _sens = sensitive_refusal(q)
    if _sens:
        return _sens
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
    _need = needed_tables(q) or list(_TABLES.get(entity, []))
    _missing = [tb for tb in _need if tb not in tables]
    # 相依表唔當冇權: CRM/收款紀錄係訂單組補充, Sales棺材同 Sales 互替;
    # 彙總冇 Finance 照答銷售部分並註明 (淨現金流/支出先拒絕)
    if "Sales" in tables or "Sales棺材" in tables:
        _missing = [tb for tb in _missing
                    if tb not in ("CRM", "收款紀錄", "Sales棺材")
                    and not (tb == "Sales" and "Sales棺材" in tables)]
    if _missing == ["Finance"] and _has(
            s, ("彙總", "總結", "概覽", "summary", "summarize",
                "overview")):
        _missing = []
    if _missing:
        _depts = sorted({TABLE_DEPT.get(tb, tb) for tb in _missing})
        return (f"你冇權限查閱呢條問題涉及嘅部門資料"
                f"（{'、'.join(_depts)}），所以唔會提供數字或文件內容。"
                "如需查閱，請聯絡管理員開通權限。")
    period = parse_period(q, today)
    if period == ("invalid",):
        return "日期無效：冇呢個日期，請檢查年月日再問。"
    metric, group = _metric(s), _group_by(s)

    # 部門指名: 唔存在明講; 存在但張表冇部門欄就講無法拆, 唔用全體冒充
    _dept = _dept_mention(s, tables)
    if _dept and _dept[0] == "notfound":
        _dn = _dept[1] if _dept[1].endswith(("部", "部門")) else _dept[1] + "部門"
        return (f"資料入面搵唔到「{_dn}」嘅紀錄。"
                f"現有部門：{'、'.join(_dept[2])}。唔會用全體數字代替。")
    if _dept and _dept[0] == "ok" and entity in ("orders", "expense",
                                                 "expense_item", "product"):
        _natural = {"orders": "Sales", "product": "Sales",
                    "expense": "Finance", "expense_item": "Finance"}[entity]
        if _dept[1] != _natural and not (
                entity == "orders" and _dept[1] == "Finance"):
            return (f"「{_dept[1]}部門」嘅數字無法由現有表拆出："
                    "訂單/Finance 表冇部門欄，我唔會用全體數字冒充"
                    f"{_dept[1]}部門。")
    # 意圖先行: 收款率/淨現金流/彙總/收入+支出 答齊金額
    _s_clean = re.sub(r"[（(]彙總\d*[）)]", "", s)
    if _has(_s_clean, ("收款率", "回款率", "collection rate")):
        return _collection_rate_answer(q, tables, period, today)
    if _has(_s_clean, ("淨現金流", "net cash flow", "cash flow")) \
            and not _has(_s_clean, ("預測", "forecast")):
        return _summary_answer(q, tables, period, today, cashflow_only=True)
    if _has(_s_clean, ("彙總", "總結", "概覽", "summary", "summarize",
                       "overview")) and entity in ("orders", "expense",
                                                  "expense_item", None):
        return _summary_answer(q, tables, period, today)
    if _has(s, W["expense"]) and _has(s, W["received"] + W["invoiced"]) \
            and entity in ("orders", "expense", "expense_item"):
        return _summary_answer(q, tables, period, today)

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
        _sup_names = {_s(_first(r, ("供應商", "Supplier")))
                      for r in tables.get("Procurement入貨") or []} - {""}
        if _sup_names and not any(
                f in re.sub(r"\s+", "", s)
                for n in _sup_names for f in _alias_forms(n)):
            _sm = re.match(r"([\u4e00-\u9fff]{2,}?)(?:供應商|採購|入貨)", s)
            if _sm and _sm.group(1) not in _GENERIC_MENTION and not \
                    _sm.group(1).startswith(("邊", "哪", "今", "上", "最")):
                _cand = _sm.group(1)
                _sims = [n for n in _sup_names
                         if _common_prefix(_core_name(_cand),
                                           _core_name(n)) >= 2]
                if _sims:
                    return (f"資料入面搵唔到供應商「{_cand}」嘅紀錄。"
                            f"你係咪指：{'、'.join(sorted(_sims)[:5])}？"
                            "【需要揀選】唔會用全部採購數字代替。")
                return (f"資料入面搵唔到供應商「{_cand}」嘅紀錄，"
                        "唔會用全部採購數字代替。")
        items = _generic_items(
            tables.get("Procurement入貨"), ("申請日期",),
            ("申請金額", "Invoice金額", "應付金額"), period)
        items, who = _name_filter(s, items, ("供應商", "Supplier"))
        if _dept and _dept[0] == "ok":
            items = [it for it in items if _s(_first(
                it[3], ("申請部門", "部門", "Department")))
                in (_dept[1], _dept[2])]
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
        if _dept and _dept[0] == "ok":
            rows = [r for r in rows if _s(_first(
                r, ("部門", "Department"))) in (_dept[1], _dept[2])]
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
        if _dept and _dept[0] == "ok" and rows:
            rows = [r for r in rows if _s(_first(
                r, ("部門", "Department"))) in (_dept[1], _dept[2])]
            if group != "dept":
                _dn = _dept[2] if _dept[2].endswith(("部", "部門")) else _dept[2] + "部門"
                return (f"{_dn}員工共 {len(rows)} 位。"
                        "（由 HR 表直接計算，唔經 AI。）")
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



# ---- 路二 AI 理解路徑: AI 只抽意圖, 呢度白名單驗證 + 固定規則執行 ----
# 鐵則: AI 輸出唔可信。intent/metric/group_by 白名單、日期有效、
# 客戶/部門對返真實名單 (相似/歧義澄清、不存在明講, 唔用全體頂替)、
# 任何金額欄位一律拒絕。驗證過先砌 canonical 問題交返 answer_query
# 固定規則計數, 數字永遠唔經 AI。
STRUCTURED_INTENTS = (
    "orders_total", "customer_ranking", "compare_customers",
    "single_order_max", "single_order_min", "recent_orders",
    "collection_rate", "net_cashflow", "summary", "expense_total",
    "product_sales", "staff_count", "customer_lookup", "unknown")
STRUCTURED_METRICS = (
    "invoiced", "received", "outstanding", "settled", "overdue",
    "partial", "expense", "count")
STRUCTURED_GROUP_BYS = ("month", "customer", "department", "status")
_STRUCTURED_KEYS = {"intent", "metric", "customer", "customers",
                    "product", "department", "date_from", "date_to",
                    "group_by", "limit"}
_METRIC_WORD = {"invoiced": "開單", "received": "收入",
                "outstanding": "未付", "settled": "已付清",
                "overdue": "逾期未付", "partial": "部分付款",
                "expense": "支出", "count": "訂單數量"}
_INTENT_TABLES = {
    "orders_total": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "customer_ranking": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "compare_customers": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "single_order_max": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "single_order_min": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "recent_orders": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "collection_rate": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "net_cashflow": ["Sales", "Sales棺材", "收款紀錄", "CRM", "Finance"],
    "summary": ["Sales", "Sales棺材", "收款紀錄", "CRM", "Finance"],
    "expense_total": ["Finance"],
    "product_sales": ["Sales", "訂單明細", "CRM"],
    "staff_count": ["HR", "HR入職"],
    "customer_lookup": ["Sales", "Sales棺材", "CRM", "收款紀錄"],
}
_CLARIFY_DEGRADE = (
    "今次未能理解呢條問題，唔會估數字。可以試下咁問：\n"
    "- 「藍天未付幾多錢」\n- 「2026年12月開單幾多」\n"
    "- 「最大客戶係邊個」\n- 「邊個月收入最高」")


def structured_query_tables(spec):
    """AI 意圖要用邊啲表 (app 按權限載入; 缺 key = 冇權, 引擎會拒絕)。"""
    if not isinstance(spec, dict):
        return []
    return list(_INTENT_TABLES.get(spec.get("intent"), []))


def _clean_name(v):
    if v is None:
        return None
    if not isinstance(v, str):
        return ""
    name = v.strip()
    # 名入面唔准有金額/長數字/指示句, 防 AI 塞答案入嚟
    if not name or len(name) > 40 or re.search(
            r"HK\$|\$|\d{5,}|幾多|總額|金額", name):
        return ""
    return name


def validate_structured_query(spec, tables=None, today=None):
    """驗證 AI 結構化查詢。回 (clean_spec, None) 或 (None, 用戶訊息);
    intent=unknown 回 (None, "unknown") 交返文件查詢, 唔當失敗。"""
    today = today or date.today()
    tables = tables or {}
    if not isinstance(spec, dict):
        return None, _CLARIFY_DEGRADE
    if set(spec) - _STRUCTURED_KEYS:
        return None, _CLARIFY_DEGRADE  # 有金額/答案等白名單外欄位: 拒絕
    intent = spec.get("intent")
    if intent == "unknown":
        return None, "unknown"
    if intent not in STRUCTURED_INTENTS:
        return None, _CLARIFY_DEGRADE
    metric = spec.get("metric")
    if metric is not None and metric not in STRUCTURED_METRICS:
        return None, _CLARIFY_DEGRADE
    group_by = spec.get("group_by")
    if group_by is not None and group_by not in STRUCTURED_GROUP_BYS:
        return None, _CLARIFY_DEGRADE
    _group_ok = {"orders_total": ("month", "customer", "status"),
                 "expense_total": ("month",),
                 "staff_count": ("department",)}
    if group_by and group_by not in _group_ok.get(intent, ()):
        return None, _CLARIFY_DEGRADE
    dates = {}
    for k in ("date_from", "date_to"):
        v = spec.get(k)
        if v is None:
            dates[k] = None
            continue
        d = _parse_date(v) if isinstance(v, str) else None
        if d is None or not (2000 <= d.year <= today.year + 2):
            return None, _CLARIFY_DEGRADE
        dates[k] = d
    if dates["date_from"] and dates["date_to"] \
            and dates["date_from"] > dates["date_to"]:
        dates["date_from"], dates["date_to"] = \
            dates["date_to"], dates["date_from"]
    limit = spec.get("limit")
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int):
            return None, _CLARIFY_DEGRADE
        limit = max(1, min(limit, 20))
    customer = _clean_name(spec.get("customer"))
    product = _clean_name(spec.get("product"))
    department = _clean_name(spec.get("department"))
    if customer == "" or product == "" or department == "":
        return None, _CLARIFY_DEGRADE
    customers = spec.get("customers")
    if customers is not None:
        if not isinstance(customers, list) or not (2 <= len(customers) <= 5):
            return None, _CLARIFY_DEGRADE
        customers = [_clean_name(c) for c in customers]
        if any(not c for c in customers):
            return None, _CLARIFY_DEGRADE
    # 實體對名單: 解析唔到/相似/歧義一律澄清或明講, 唔用全體頂替
    def _resolve_one(name):
        status, value = _resolve_customer(_norm(name), tables)
        block = _customer_block_message(status, value)
        if block:
            return None, block
        if status != "ok":
            # 裸名冇意圖字嗰陣 _resolve_customer 可能回 none;
            # 自己再掃相似名, 有就澄清, 冇先明講搵唔到
            cand_core = _core_name(name)
            sims = [c for c in _customer_index(tables)
                    if _common_prefix(cand_core, _core_name(c)) >= 2
                    and cand_core != _core_name(c)]
            if sims:
                return None, _customer_block_message(
                    "similar", (name, sorted(sims)[:5]))
            return None, (f"資料入面搵唔到「{name}」嘅紀錄，"
                          "唔會用全體數字代替。")
        return value[0], None
    if customer:
        customer, err = _resolve_one(customer)
        if err:
            return None, err
    if customers:
        resolved = []
        for c in customers:
            canon, err = _resolve_one(c)
            if err:
                return None, err
            resolved.append(canon)
        customers = resolved
    if department:
        raw = department if department.endswith("部") \
            else department + "部"
        dept = _dept_resolve(department, tables)
        if dept[0] != "ok":
            dept = _dept_resolve(raw, tables)
        if dept[0] != "ok":
            return None, (f"資料入面搵唔到「{raw}」嘅紀錄。"
                          f"現有部門：{'、'.join(dept[2])}。"
                          "唔會用全體數字代替。")
        department = dept[1]
    if intent == "customer_lookup" and not customer:
        return None, _CLARIFY_DEGRADE
    if intent == "compare_customers" and not customers:
        return None, _CLARIFY_DEGRADE
    clean = {"intent": intent, "metric": metric, "customer": customer,
             "customers": customers, "product": product,
             "department": department,
             "date_from": dates["date_from"], "date_to": dates["date_to"],
             "group_by": group_by, "limit": limit}
    return clean, None


def _canonical_question(clean):
    """已驗證 spec -> canonical 問題, 交 answer_query 固定規則計。"""
    intent, metric = clean["intent"], clean["metric"]
    cust = clean["customer"] or ""
    df, dt = clean["date_from"], clean["date_to"]
    rng = ""
    if df and dt:
        rng = f"{df.isoformat()}至{dt.isoformat()}"
    elif df:
        rng = df.isoformat()
    elif dt:
        rng = f"2000-01-01至{dt.isoformat()}"
    word = _METRIC_WORD.get(metric or "invoiced", "開單")
    if intent == "orders_total":
        if clean["group_by"] == "month":
            return f"{cust}按月{word}金額"
        if clean["group_by"] == "customer":
            return f"按客戶{word}金額"
        if clean["group_by"] == "status":
            return f"{cust}按狀態{word}幾多錢"
        if metric == "count":
            return f"{cust}{rng}訂單共幾多張"
        return f"{cust}{rng}{word}幾多錢"
    if intent == "customer_ranking":
        if metric == "count":
            return f"{rng}邊個客戶最多訂單"
        if clean["limit"] and clean["limit"] > 1:
            return f"{rng}客戶{word}排名"
        return f"{rng}邊個客戶{word}最多"
    if intent == "compare_customers":
        return f"{rng}{'定'.join(clean['customers'])}邊個大啲"
    if intent in ("single_order_max", "single_order_min"):
        extreme = "最高" if intent.endswith("max") else "最低"
        prefix = "" if metric in (None, "invoiced") else word
        return f"{cust}{rng}{prefix}{extreme}一張單係邊張"
    if intent == "recent_orders":
        return f"{cust}最近{clean['limit'] or 5}張訂單列出"
    if intent == "collection_rate":
        return f"{cust}{rng}收款率幾多"
    if intent == "net_cashflow":
        return f"{rng}淨現金流幾多"
    if intent == "summary":
        return f"{cust}{rng}銷售彙總"
    if intent == "expense_total":
        dept = f"{clean['department']}部門" if clean["department"] else ""
        if clean["group_by"] == "month":
            return f"{rng}邊個月支出最高"
        return f"{dept}{rng}支出幾多錢"
    if intent == "product_sales":
        if clean["product"]:
            return f"{cust}{clean['product']}賣咗幾多錢"
        return f"{cust}{rng}邊樣產品賣得最好"
    if intent == "staff_count":
        if clean["group_by"] == "department":
            return "按部門員工幾多"
        if clean["department"]:
            return f"{clean['department']}部門有幾多員工"
        return "員工共幾多位"
    if intent == "customer_lookup":
        return cust
    return ""


def answer_structured_query(spec, tables, today=None):
    """驗證 + 固定規則執行。unknown 回 None (交文件查詢);
    驗證唔過/實體唔肯定回澄清或明講搵唔到, 永遠唔答全體頂替。"""
    clean, err = validate_structured_query(spec, tables, today=today)
    if err == "unknown":
        return None
    if err:
        return err
    q = _canonical_question(clean)
    if not q:
        return _CLARIFY_DEGRADE
    ans = answer_query(q, tables, today=today)
    return ans if ans else _CLARIFY_DEGRADE


_NUMERIC_HINT = ("幾多", "幾錢", "多少", "總額", "金額", "收入", "支出",
                 "開單", "未付", "已收", "收款", "客戶", "訂單", "產品",
                 "部門", "員工", "排名", "最大", "最高", "最近", "邊個",
                 "邊間", "邊張", "邊樣", "total", "how much", "how many",
                 "revenue", "expense", "customer", "order", "sales")


def looks_like_numeric_query(q):
    """似唔似數字/業務問題 (AI 理解路徑閘; 文件題唔好入嚟燒額度)。"""
    s = _norm(q)
    if sensitive_refusal(q):
        return False
    return _has(s, _NUMERIC_HINT)


def salary_refusal(q, allowed_depts, privileged=False):
    """薪金問題冇 Finance 權限即拒絕 (app 喺 AI/檢索之前行)。"""
    if privileged or "Finance" in set(allowed_depts or []):
        return None
    if _has(_norm(q), W["salary"] + W["mpf"]):
        return ("你冇權限查閱薪金／出糧資料，所以唔會提供呢方面嘅"
                "數字或文件內容。如需查閱，請聯絡管理員開通 Finance 權限。")
    return None


def answer_query_with_ai_fallback(q, tables, today=None, extract_fn=None,
                                  on_ai_failure="clarify"):
    """路二管線: 規則先答 (毫秒/零成本); 認唔出先叫 AI 抽意圖。

    extract_fn(question)->dict|None, 預設 llm_qa.extract_query_intent
    (只送問題、零保留、一模型、短超時、冷卻)。AI 回 unknown 或問題
    唔似數字題回 None 交文件查詢; AI 失敗/驗證唔過降級澄清
    (on_ai_failure="none" 就回 None 由 app 決定)。
    """
    _sens = sensitive_refusal(q)
    if _sens:
        return _sens
    ans = answer_query(q, tables, today=today)
    if ans:
        return ans
    if not looks_like_numeric_query(q):
        return None
    if extract_fn is None:
        from llm_qa import extract_query_intent as extract_fn
    try:
        spec = extract_fn(q)
    except Exception:
        spec = None
    if not spec:
        return _CLARIFY_DEGRADE if on_ai_failure == "clarify" else None
    return answer_structured_query(spec, tables, today=today)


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
