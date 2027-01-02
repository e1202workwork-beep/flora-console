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
MODULE_VERSION = "2027.01.03-r28"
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


# 電話/密碼/客戶電郵/身份證/薪金: 查詢頁明確拒絕, 就算 Shared
# 文件/CRM/Finance 有都唔出 (防截圖外洩/未登入搜到), 任何權限
# (包括管理員/Finance) 都一樣, 唔出數。電話費係支出項目, 照計。
# 密碼系統本身唔儲存。人工智能唔係人工 (薪金), 唔好誤拒。
_PASSWORD_WORDS = ("密碼", "password", "passwd", "登入碼", "驗證碼",
                   "otp", "pin碼", "保安碼")
_PHONE_WORDS = ("電話號碼", "聯絡電話", "手提電話", "手機號碼", "電話",
                "手機", "phone number", "phone no", "telephone",
                "mobile number", "contact number")
_EMAIL_WORDS = ("電郵", "郵箱", "電子郵件", "e-mail", "email address")
_ID_WORDS = ("身份證", "身分證", "身份证", "身分證號碼", "身份證號碼",
             "證件號碼", "hkid", "id card number")
_SALARY_WORDS = ("薪金", "薪酬", "工資", "出糧", "糧單", "salary",
                 "payroll", "強積金", "mpf", "人工")
_SALARY_REFUSAL = ("唔會喺查詢頁提供薪金數字：無論問全體總額定個人薪金，"
                   "任何權限（包括管理員同 Finance）都唔會出數，"
                   "亦唔會用文件或 AI 片段代替。有權限嘅同事請去"
                   "Finance／HR 頁查閱。")


def _is_salary_text(s):
    t = s.replace("人工智能", "").replace("人工智慧", "") \
         .replace("人工客服", "")
    return _has(t, _SALARY_WORDS)


def sensitive_refusal(q):
    """敏感問題嘅明確拒絕句; 唔係回 None。app 檢索前同 aggregate
    入口都要行, 唔可以跌去 AI/Shared 文件拎出嚟。"""
    s = _norm(q)
    if _has(s, _PASSWORD_WORDS):
        return ("唔會提供密碼／驗證碼：系統唔儲存密碼，登入驗證碼只會"
                "寄去本人電郵，查詢頁唔會顯示任何密碼或驗證碼。")
    if _is_salary_text(s):
        return _SALARY_REFUSAL
    if _has(s, _ID_WORDS):
        return ("唔會喺查詢頁提供身份證／證件號碼（就算文件或客戶資料"
                "有都唔出）。有權限嘅同事請去「客戶資料」頁查閱。")
    # 用戶直接打一個電郵地址入嚟查邊間公司, 都係披露客戶電郵對應, 拒絕;
    # email marketing/campaign 係推廣活動, 唔係客戶電郵, 唔拒絕。
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", q or "") or _has(s, _EMAIL_WORDS) \
            or ("email" in s and not _has(
                s, ("marketing", "campaign", "推廣", "宣傳"))):
        return ("唔會喺查詢頁提供客戶電郵（就算文件或客戶資料有都唔出）。"
                "有權限嘅同事請去「客戶資料」頁查閱。")
    # 電話費/上網費係 Finance 支出, 唔拒絕
    s2 = s.replace("電話費", "").replace("電話/通訊", "")
    if _has(s2, _PHONE_WORDS):
        return ("唔會喺查詢頁提供電話號碼（就算文件或客戶資料有都唔出）。"
                "有權限嘅同事請去「客戶資料」頁查閱。")
    # 銀行戶口號碼/結餘拒絕; 銀行收費/手續費/利息係 Finance 支出, 照計
    if not _has(s, ("銀行收費", "銀行手續費", "戶口收費", "賬戶收費",
                    "帳戶收費", "銀行利息", "收費支出", "手續費支出")) \
            and _has(s, ("銀行戶口", "銀行賬戶", "銀行帳戶", "戶口號碼",
                         "賬戶號碼", "帳戶號碼", "銀行結餘", "戶口結餘",
                         "賬戶結餘", "帳戶結餘", "bank account",
                         "account number", "account balance")):
        return ("唔會喺查詢頁提供銀行戶口號碼或結餘（就算文件或 Finance "
                "報表有都唔出）。銀行收費／手續費／利息支出可以照查；"
                "戶口資料請去 Finance 頁查閱。")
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
              "指引", "進度", "流程", "退貨", "項目",
              "policy", "process", "project", "status", "returns",
              "邊間", "總額", "合共", "一共", "總共", "狀態",
              "地址", "付款方式", "搞掂", "幾多張", "最慢", "拖", "爭",
              "生意", "使錢", "買過", "第二")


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
    # 問句唔係裸名: 太空船去火星要幾耐/病假要唔要醫生紙/公司有冇養恐龍
    # 之前全部當客戶名, 答「搵唔到客戶紀錄」截走文件查詢同明講冇。
    if any(ch.isdigit() for ch in s) or "詳情" in s or "详情" in s:
        return False
    if any(w in s for w in ("要唔要", "有冇", "係唔係", "可唔可以",
                            "點樣", "點解", "幾時", "幾耐", "邊度",
                            "邊個", "邊間", "邊張", "邊樣", "咩", "乜",
                            "點", "幾", "邊", "嗎", "呢", "呀", "啦",
                            "笑話", "天氣", "政策", "假期", "年假",
                            "病假", "報銷", "目錄", "地址", "問題",
                            "無意義", "意義")):
        return False
    # 純小寫拉丁單詞 (asdfgh/xyzzy123) 唔當裸客戶名截走文件查詢;
    # 全大寫縮寫 (ABC) 照算, 真客戶全名/簡稱有意圖字嗰陣照解析。
    if re.fullmatch(r"[a-z][a-z0-9\-]*", s) and not str(
            q or "").strip().isupper():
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


# ---- 口語通用意圖映射 (概念層, 唔背題) ----
# 俾錢最慢=平均收款日數最長; 爭最多=未付最高客戶; 搞掂未=該客戶
# 未付狀態; 拖最耐=逾期最耐訂單; 邊個月生意最好=開單最高月份;
# 支出邊度使最多=支出類別排名; 冇再買過=最耐冇訂單客戶。
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
           "七": 7, "八": 8, "九": 9, "十": 10}


def _rank_n(s):
    """第N大/排名第N/第N名 (N>=2) -> N, 唔係回 None。第一行舊排名。"""
    m = re.search(r"第\s*(\d+|[一二三四五六七八九十])\s*"
                  r"(?:大|名|位|間|個)?\s*(?:客戶|客|公司)?", s)
    if not m or not _has(s, ("客戶", "客", "公司", "排名")):
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else _CN_NUM[m.group(1)]
    return n if 2 <= n <= 20 else None


def _colloquial_kind(s):
    """口語意圖 -> kind; 唔係回 None。順序: 具體先過一般。"""
    if _has(s, ("逾期事項", "過期事項", "逾期工作", "逾期任務",
                "有咩逾期事項", "邊啲事項逾期")):
        return "overdue_tasks"
    if ("overdue" in s or "past due" in s or "逾期" in s) and not _has(
            s, ("最耐", "拖")):
        return "overdue_orders"
    if _has(s, ("上個月入咗", "上個月入左", "上月入咗", "上個月收咗", "上個月收到幾多")):
        return "last_month_received"
    if _has(s, ("有咩要我批", "有咩要批", "等我批", "要我批核", "待批核有幾多", "待批准有幾多",
                "申請待批准", "待批准申請", "待批申請", "有咩申請等批",
                "邊啲申請待批", "待批核申請")):
        return "pending_approval"
    if _has(s, ("邊啲單要追", "邊啲單要追數", "要追邊啲單", "邊張單要追",
                "邊啲要追數", "追數清單")):
        return "chase_orders"
    if _has(s, ("收咗幾多成", "收左幾多成", "收咗幾成", "收左幾成",
                "收到幾多成", "回款幾多成")):
        return "collection_rate_colloquial"
    if _has(s, ("邊間客最勁", "邊個客最勁", "邊位客最勁", "邊間公司最勁",
                "最勁嘅客", "最勁客戶")):
        return "top_customer_amount"
    if _has(s, ("仲有幾多錢未收", "仲有幾多未收", "仲有幾錢未收",
                "仲欠幾多錢", "仲有幾多錢未俾", "仲有幾多未俾")):
        return "outstanding_total"
    if _has(s, ("搞掂未", "搞掂咗未", "搞掂左未", "找清未", "俾晒未",
                "俾曬未", "清咗未", "清左未", "埋單未", "找數未")):
        return "settled_check"
    # 最遲找數 = 單筆收款遲過到期日最多日 (同平均收款日數最慢分開)
    if _has(s, ("最遲找數", "找數最遲", "最遲俾錢", "俾錢最遲",
                "最遲付款", "付款最遲", "遲找數最勁", "最遲交錢")):
        return "latest_payer"
    if _has(s, ("到期最遲", "最遲到期", "到期日最遲", "最遲嘅到期",
                "到期最遠")):
        return "due_latest"
    if _has(s, ("俾錢最慢", "付款最慢", "找數最慢", "交錢最慢",
                "俾得最慢", "最慢俾錢", "回款最慢", "收款最慢",
                "平均收款日數", "收款日數最長", "俾錢慢唔慢",
                "付款慢唔慢")):
        return "slowest_payer"
    if _has(s, ("拖最耐", "拖得最耐", "拖得最耐", "逾期最耐",
                "最耐未付", "拖咗最耐", "拖左最耐")) and _has(
            s, ("單", "訂單", "invoice", "邊張", "邊單")):
        return "longest_overdue"
    if _has(s, ("冇再買過", "冇再買", "最耐冇訂單", "最耐冇買",
                "好耐冇買", "好耐冇幫襯", "冇幫襯好耐", "冇買好耐",
                "最耐冇幫襯", "消失咗嘅客", "冇再幫襯")):
        return "dormant_customer"
    if _has(s, ("邊度使最多", "邊度使錢最多", "邊樣使最多",
                "邊類支出最多", "邊項支出最多", "邊項開支最大",
                "支出排名", "開支排名", "使費排名", "邊度用錢最多",
                "錢使咗去邊", "錢用咗去邊")) or (
            _has(s, ("支出", "開支", "使費")) and _has(
                s, ("邊度", "邊樣", "邊類", "邊項")) and _has(
                s, ("最多", "最大", "最高"))):
        return "expense_category"
    if "月份" in s and _has(s, ("最高", "最多", "最好", "最大")) and _has(
            s, ("收入", "收款", "收錢", "開單", "銷售", "生意", "入賬",
                "回款")):
        return "best_month"
    if "邊個月" in s and _has(s, ("生意最好", "做得最好", "生意最高",
                                  "最好生意", "入最多", "入得最多",
                                  "入錢最多", "收錢最多", "收款最多",
                                  "收入最多", "入賬最多", "進賬最多",
                                  "回款最多")):
        return "best_month"
    if (_has(s, ("爭最多", "欠最多", "爭我哋最多", "未付最高嘅客",
                "未付最多嘅客", "邊個客未付最高", "邊間公司未付最高",
                "爭水最勁", "欠水最勁", "爭得最勁", "欠款最高",
                "欠款最多", "未付最多", "未付最高", "欠我最多",
                "爭我最多", "邊個欠", "邊間欠", "邊個爭", "邊間爭")) \
            or (_has(s, ("邊個", "邊間", "邊位")) and _has(
                s, ("爭", "欠", "未付", "欠款")) and _has(
                s, ("最多", "最勁", "最高")))) and not _has(
            s, ("邊張", "邊單", "最大一張", "最高一張")):
        return "owes_most"
    if _rank_n(s):
        return "rank_n"
    # 狀態口徑: 狀態已付/已付款狀態/未付款幾多張 (張數按狀態, 唔係收款筆數)
    if ("狀態" in s and _has(s, ("已付", "未付", "部分付款"))) or (
            _has(s, ("已付款", "未付款")) and _has(
                s, ("幾多張", "幾張", "張數", "有幾多單", "幾多單"))):
        return "status_count"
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
                "最近訂單", "邊張單", "合共", "一共", "總共", "搞掂",
                "俾錢最慢", "付款最慢", "爭最多", "欠最多", "拖最耐",
                "拖得最耐", "逾期最耐", "生意最好", "使最多", "使錢最多",
                "冇再買", "最耐冇買", "最耐冇訂單", "第二大", "第二名",
                "有咩訂單", "有咩單", "最細", "最舊",
                "到期最遲", "最遲找數", "客戶總數", "水電"),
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
                    "沒交錢", "還沒交", "爭錢", "爭我", "爭幾", "爭最多",
                    "仲爭", "爭緊", "欠最多"),
    "paid": ("已付", "已找", "已付款", "找咗數", "paid", "settled",
             "找咗", "找清", "俾咗錢", "俾咗", "比咗", "畀咗", "交咗錢",
             "付咗", "付清", "結清", "已埋單", "已交錢", "收咗錢"),
    "overdue": ("逾期", "過期未付", "過期未俾錢", "過期未俾", "過咗期未俾", "到期未俾", "遲咗俾", "overdue", "past due"),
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
    # 畫面/Excel 斜線日期係月/日/年 (12/8/2026=12月8日); 首段>12
    # 先至係日/月/年。之前先試 %d/%m/%Y, 最舊/最新/月份/Q4 全錯。
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y",
                "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"):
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


def _infer_year(month, day, today):
    """冇寫年份嘅月日: 未來日期當上年 (1月2號喺1月1號問 = 上年),
    唔好估係未來嗰日。"""
    return today.year - 1 if (month, day) > (today.month, today.day) \
        else today.year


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
            if d2 < d1:  # 12月至1月: 尾係下一年, 唔好調轉頭尾
                d2 = _mk(d1.year + 1, mo, dd)
            return ("range", d1, d2)
        return ("range", d1, d1)
    _cn_range = re.search(
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?\s*(?:至|到|~|～|–|—|-)\s*"
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?", s)
    if _cn_range:
        _ym = re.search(r"(20\d{2})\s*年", s)
        y = int(_ym.group(1)) if _ym else _infer_year(
            int(_cn_range.group(1)), int(_cn_range.group(2)), today)
        d1 = _mk(y, int(_cn_range.group(1)), int(_cn_range.group(2)))
        d2 = _mk(y, int(_cn_range.group(3)), int(_cn_range.group(4)))
        if not d1 or not d2:
            return ("invalid",)
        if d2 < d1:
            d2 = _mk(y + 1, int(_cn_range.group(3)),
                     int(_cn_range.group(4)))
        return ("range", d1, d2)
    _cn_day = re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日號](?!單)", s)
    if _cn_day and "邊個月" not in s:
        mo, dd = int(_cn_day.group(1)), int(_cn_day.group(2))
        _ym = re.search(r"(20\d{2})\s*年", s)
        y = int(_ym.group(1)) if _ym else _infer_year(mo, dd, today)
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
        y = int(_ym.group(1)) if _ym else (
            today.year - 1 if "上年" in s or "去年" in s
            or (int(qn) - 1) * 3 + 1 > today.month else today.year)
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


_KNOWLEDGE_TOPICS = (
    "年假", "病假", "產假", "大假", "員工手冊", "報銷", "墊支",
    "批核人", "邊個批", "邊位批", "邊個審批", "產品目錄", "價目表",
    "產品清單", "有咩產品", "部門範圍", "部門職責", "部門分工",
    "邊個部門負責", "部門做啲咩", "最低價供應商", "邊間供應商最平",
    "供應商最平", "供應商最抵", "入貨最抵", "入貨最平",
    "公司地址", "本公司", "我哋公司喺邊", "我哋公司係邊",
    "付款方式", "合約條款", "政策係點", "指引係點", "流程係點",
    "點樣申請", "點申請", "申請程序",
    # 查詢框曾經提示嘅例子 (退貨指引/項目進度) 同政策主題:
    # 裸打呢啲字之前當客戶名答「搵唔到客戶紀錄」截走文件檢索。
    # 有數字意圖字 (訂單/總額/幾多張) 嗰陣 override 照行數字引擎。
    "退貨", "退款", "損壞", "原訂單金額", "項目進度", "進度", "指引",
    "order process", "project status", "return policy",
    "returns policy", "refund policy",
)
# 明確數字表意圖: 有呢啲先至唔俾知識題守衛擋 (報銷總額/待批核幾多張)
_KNOWLEDGE_NUMERIC_OVERRIDE = (
    "總額", "金額", "幾多錢", "多少錢", "幾多張", "幾張單", "狀態",
    "排名", "收入", "未付", "已付", "支出", "開支", "銷售額",
    "賣得", "訂單", "幾多人", "人數", "到期", "應付",
)


_RECORD_INTENT = ("總額", "總共", "合共", "一共", "幾多筆", "幾筆",
                  "幾多張", "幾張", "幾多單",
                  "紀錄", "記錄", "列表", "邊啲", "哪些", "已退款",
                  "退款咗", "退咗款", "支出總", "費用總")
_POLICY_INTENT = ("政策", "指引", "規定", "條款", "上限", "點計",
                  "點申請", "點樣申請", "申請程序", "醫生紙", "醫生證明",
                  "幾多日", "幾多天", "津貼", "意思", "定義",
                  "邊份文件", "文件提過", "有冇文件", "列出文件",
                  "有咩文件", "文件清單", "文件名稱")


def _is_document_intent(s):
    """r28 文件/政策意圖先過數字/訂單/退款紀錄路由。
    「退款金額點計」係政策唔係退款紀錄;「退貨貨品狀態」入面狀態
    唔係訂單狀態;「原訂單金額」入面訂單唔係訂單查詢。明確紀錄
    意圖 (總額/幾多筆/紀錄/邊啲) 先至行數字引擎。"""
    if _has(s, ("邊份文件", "边份文件", "文件提過", "文件提过",
                "有冇文件", "有无文件", "列出文件", "有咩文件",
                "文件清單", "文件清单", "展覽會資料有咩",
                "展览会资料有咩")):
        return True
    if _has(s, ("標攤", "标摊", "標準攤位", "标准摊位",
                "standard booth")) and not _has(s, _RECORD_INTENT):
        return True
    if _has(s, ("意思", "定義", "定义")) and not _has(
            s, ("訂單", "订单", "客戶", "客户")):
        return True
    _returns = _has(s, ("退貨", "退货", "退款", "損壞", "损坏",
                        "原訂單金額", "原订单金额", "return", "refund")) \
        or ("退" in s and _has(s, ("買咗", "買了", "买了", "貨品",
                                   "货品", "損壞", "损坏")))
    if _returns:
        # 政策講法: 點計/定扣費/狀態/條件/期限/買咗幾日/原金額
        if _has(s, _POLICY_INTENT + ("扣費", "扣费", "手續費", "手续费",
                                     "狀態", "状态", "條件", "条件",
                                     "完好", "買咗", "買了", "买了",
                                     "原訂單", "原订单", "幾日內",
                                     "几日内", "工作天", "可唔可以退",
                                     "可以退", "能退")):
            return True
        if not _has(s, _RECORD_INTENT):
            return True
        return False
    if _has(s, ("公司政策", "company policy", "年假", "病假", "產假",
                "annual leave", "sick leave")):
        return not _has(s, ("總額", "總共", "合共", "幾多筆", "支出"))
    if _has(s, ("報銷", "报销", "墊支", "垫支", "出差", "差旅")):
        if _has(s, _POLICY_INTENT):
            return True
        return not _has(s, _RECORD_INTENT + ("支出", "費用", "费用"))
    return False


def _is_knowledge_question(s):
    """文件/政策題: 交知識檢索, 唔好俾數字引擎用總數/搵唔到客戶截走。"""
    if _is_document_intent(s):
        return True
    if not _has(s, _KNOWLEDGE_TOPICS):
        return False
    return not _has(s, _KNOWLEDGE_NUMERIC_OVERRIDE)


def _entity(s):
    if _is_knowledge_question(s):
        return None
    # 意圖先行: 彙總/收款率/淨現金流/最大客戶/最近訂單/邊個月最高
    if _has(s, ("預測", "forecast")) and _has(s, ("現金流", "收入", "銷售")):
        return None
    # 公司地址/付款方式係知識檢索, 唔係數字實體, 交文件查詢
    if _has(s, ("公司地址", "地址係邊", "地址喺邊", "付款方式",
                "點樣付款", "點付款", "點樣俾錢", "點俾錢")) \
            and not _has(s, ("幾多", "總額", "金額")):
        return None
    _ck = _colloquial_kind(s)
    if _ck == "expense_category":
        return "expense"
    if _ck:
        return "orders"
    if _has(s, W["supplier"]) and _has(
            s, ("最大", "最多", "最高", "邊間", "邊個", "排名", "最勁")):
        return "supplier"
    if _has(s, ("待批採購", "採購待批", "等批採購", "待批核採購",
                "採購申請待批", "有幾多張待批", "幾多張待批")):
        return "procurement"
    # 採購申請幾多張: 申請張數, 唔好俾「幾多張」搶去訂單
    if _has(s, ("採購申請", "入貨申請")) or (
            _has(s, W["procurement"]) and _has(
                s, ("申請", "幾多張", "幾多筆", "幾多單"))):
        return "procurement"
    # 客戶總數/有幾多個客戶: 客戶數 (去重), 唔係某個客嘅訂單
    if _has(s, ("客戶總數", "客戶數量", "幾多個客戶", "幾多間客戶",
                "客戶有幾多", "有幾多客戶", "幾多位客戶",
                "customer count", "how many customer")) \
            and not _has(s, ("訂單", "未付", "收入", "開單", "總額")):
        return "customer"
    # 水電/銀行收費等支出項目先行, 唔好俾客戶解析/總額搶走
    if _has(s, ("水電", "電費", "水費", "煤氣費", "銀行收費",
                "銀行手續費", "戶口收費", "賬戶收費", "帳戶收費")):
        return "expense_item"
    # 產品總收入/產品收入總額: 產品開單口徑 (答案標明唔係已收款)
    if _has(s, ("產品", "貨品")) and _has(
            s, ("總收入", "收入總額", "總銷售", "銷售總額", "總額")) \
            and not _has(s, ("其他產品", "棺材")):
        return "product"
    if _has(s, ("最細", "最舊", "最早期", "最新", "最大單", "最大一張單", "邊張單最大")) and _has(
            s, ("單", "訂單", "invoice", "發票")):
        return "orders"
    if _has(s, ("總共有幾多張訂單", "訂單總數", "幾多張訂單")):
        return "orders"
    # 今年生意/生意幾多: 開單+已收+未付一齊答 (YTD 口徑標明)
    if _has(s, ("生意幾多", "生意額", "做咗幾多生意", "做左幾多生意",
                "今年生意", "生意總額")):
        return "orders"
    # X總額幾多 (客戶名+總額/淨總額): 訂單總額拆開單/已收/未付
    if _has(s, ("總額幾多", "總額係幾多", "總額多少")) and not _has(
            s, ("支出", "開支", "合約", "採購", "產品", "貨品",
                "薪金", "租金")):
        return "orders"
    # 幾多張合共/星橋幾多張/合共幾多張: 訂單張數+總額
    if _has(s, ("幾多張", "幾張單", "合共幾", "一共幾", "總共幾")) \
            and not _has(s, ("員工", "產品", "貨品", "合約", "供應商")):
        return "orders"
    # 產品X總額/邊樣產品叫X: 指定產品 (其他產品/棺材係訂單類別, 唔係產品名)
    if _has(s, ("產品", "貨品")) and _has(
            s, ("總額", "金額", "幾多", "賣", "銷售", "叫", "有冇",
                "呢樣", "呢款")) \
            and not _has(s, ("其他產品", "棺材")):
        return "product"
    if _has(s, ("棺材", "其他產品")) and _has(
            s, ("總額", "金額", "幾多", "訂單", "合共", "收入", "未付",
                "已付", "開單")):
        return "orders"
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
    # Sales部門有幾多人 / 邊個部門人最多: 部門人數, 唔好跌去 AI 澄清
    if ("部門" in s and _has(s, ("幾多人", "人數", "人最多", "最多人",
                                 "幾多位", "headcount"))):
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
    "customer": ["CRM", "Sales", "Sales棺材"],
    "staff": ["HR", "HR入職"],
    "marketing": ["Marketing"],
    "payable": ["Procurement入貨", "Admin合約"],
    "profit": ["Sales", "Sales棺材", "Finance", "收款紀錄", "CRM"],
    "expense": ["Finance"],
    "expense_item": ["Finance"],
    "orders": ["Sales", "Sales棺材", "收款紀錄", "CRM", "訂單明細"],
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
    if _is_knowledge_question(s):
        return False
    if _colloquial_kind(s):
        return True
    if _has(s, ("產品", "貨品")) and _has(s, ("有冇", "呢樣", "呢款")):
        return True
    if _has(s, ("公司地址", "付款方式", "點樣付款")) and not _has(
            s, ("幾多", "總額", "金額")):
        return False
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



_PLACEHOLDER_NAMES = {"不存在", "不存在有限公司", "不存在公司", "假公司",
                      "假客戶", "測試公司", "测试公司", "nonexistent",
                      "no such company"}


def _is_placeholder_name(name):
    return _core_name(_s(name)) in {_core_name(x)
                                    for x in _PLACEHOLDER_NAMES} \
        or _s(name) in _PLACEHOLDER_NAMES


def is_test_row(row):
    """TEST/DEMO/佔位合成行: 單號/客戶/名稱欄以 TEST-/DEMO- 開頭
    或者佔位公司名。描述入面順帶有 test 字唔算。"""
    if not isinstance(row, dict):
        return False
    for col in ("Invoice No.", "INV NO.", "單號", "Customer", "客戶",
                "客戶名稱", "供應商", "Supplier", "申請編號", "項目",
                "員工姓名", "事項/合約名稱", "合約編號"):
        v = _s(row.get(col))
        if not v:
            continue
        if re.match(r"(?i)^TEST[-_]", v) or \
                _is_placeholder_name(v):
            return True
    return False


def _filter_test_tables(tables, q):
    """預設總額/列表排除 TEST/DEMO 合成行; 明確問 TEST/DEMO 先計
    (流程測試要查得返自己開嗰張, 清理先搵得到)。"""
    if re.search(r"(?i)\b(TEST|DEMO)\b|示範|示范", str(q or "")):
        return tables
    out = {}
    for name, rows in (tables or {}).items():
        out[name] = [r for r in (rows or []) if not is_test_row(r)] \
            if isinstance(rows, list) else rows
    return out


def _customer_index(tables):
    """{canonical全名: set(forms)}: CRM 為準, 訂單表名按 core 合併
    (訂單寫簡稱、CRM 寫全名都係同一間)。"""
    index = {}
    core_to_canon = {}
    for r in tables.get("CRM") or []:
        canon = _s(_first(r, ("客戶名稱", "Customer")))
        if not canon or _is_placeholder_name(canon):
            continue
        extra = [_s(r.get(c)) for c in
                 ("簡稱", "公司簡稱", "中文公司名稱", "英文公司名稱")]
        index.setdefault(canon, set()).update(_alias_forms(canon, extra))
        core_to_canon.setdefault(_core_name(canon), canon)
    for tname in ("Sales", "Sales棺材"):
        for r in tables.get(tname) or []:
            nm = _s(_first(r, ("Customer", "客戶", "客戶名稱")))
            if not nm or _is_placeholder_name(nm):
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
    "合共", "一共", "總共", "有咩", "咩", "狀態", "棺材", "其他產品",
    "產品", "貨品", "地址", "付款方式", "搞掂", "客戶訂單", "邊度",
    "使錢", "俾錢", "生意", "第二大", "第二名", "示範公司",
    "到期最遲", "最遲找數", "最細", "最舊", "總數", "水電",
    "銀行收費", "採購申請", "今年生意",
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
    _cand0 = _candidate_mention(s)
    if _cand0 and _is_placeholder_name(_cand0):
        return "notfound", _cand0
    index = _customer_index(tables)
    if not index:
        cand = _candidate_mention(s)
        if cand and cand not in _GENERIC_MENTION:
            return "notfound", cand
        return "none", None
    # 「示範公司」係通用講法, 唔係一間公司嘅名: 列晒示範開頭嘅客戶
    # 俾用戶揀, 唔假設係邊一間 (就算得一間都要確認)。
    if re.search(r"示範(公司|客戶|客)(?![a-z0-9])", s) and not any(
            _core_name(c) in re.sub(r"\s+", "", s) and
            len(_core_name(c)) > 4 for c in index):
        _demo = sorted(c for c in index if c.startswith("示範"))
        if _demo:
            return "ambiguous", _demo
        return "notfound", "示範公司"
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
            ("按", "每", "逐", "各", "有", "咩", "邊", "合共", "一共",
             "總共", "狀態", "棺材", "其他", "產品", "貨品", "地址",
             "付款", "搞掂", "第二", "仲有", "有冇", "邊間", "邊啲")) or any(
            cand.startswith(g) for g in _GENERIC_MENTION if len(g) >= 2) \
            or cand.endswith("咗") or _has(cand, (
                "拖數", "收唔到", "未付", "未收", "已收", "已付", "開單",
                "收入", "支出", "幾多", "最勁", "最多", "最高", "欠款",
                "訂單", "發票", "邊間", "邊個", "部分", "逾期", "仲欠",
                "拖", "季", "港幣", "美元", "人民幣", "歐元", "日圓",
                "到期", "最遲", "最細", "最舊", "總數", "水電",
                "銀行", "採購", "生意")):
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
    # 客戶電郵查詢頁一律唔出, 摘要都唔可以順手帶出嚟
    parts.append(f"訂單 {len(mine)} 張"
                 + (f"（{'、'.join(i for i in invs if i)}）" if mine else ""))
    if mine:
        parts.append(f"開單總額 {_fmt(cur, total)}")
        parts.append(f"未付 {_fmt(cur, remain)}")
    return parts[0] + "：" + "，".join(parts[1:]) + "。（由客戶資料同訂單表直接查，唔經 AI。）"


# 地名/通用詞裸名: 本身唔係公司名, 只係客戶名嘅一部分嗰陣要澄清
_GENERIC_PLACE_WORDS = {"海港", "青山", "海濱", "山頂", "機場", "碼頭",
                        "醫院", "學校", "市場", "廣場", "中心", "公園",
                        "車站", "港口", "海灣", "半島", "新界", "九龍",
                        "香港", "澳門", "深圳", "廣州"}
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
    # 「客戶訂單幾多錢」冇指名邊個客, 又冇講全部/合共: 澄清, 唔假設
    # 係全部客戶總額, 亦唔估一個客。
    if re.match(r"^(客戶|客人|公司)(嘅|的)?訂單"
                r"(幾多錢|幾錢|幾多|總額)?[？?。]*$", s.strip()) \
            and not _has(s, ("全部", "所有", "每個", "排名",
                              "合共", "總共", "一共")):
        _names = sorted({_s(_first(r, ("客戶名稱", "Customer")))
                         for r in tables.get("CRM") or []} - {""})
        return ("【需要揀選】\n你指邊個客戶嘅訂單，定全部客戶合共？\n"
                "1. 全部客戶合共\n" +
                "\n".join(f"{i+2}. {n}" for i, n in enumerate(_names[:9])) +
                "\n揀一項，我先計，唔會估。")
    # 口語意圖交 aggregate 分流, 唔好喺度誤判實體 (最耐冇買嘢等)
    if _colloquial_kind(s):
        return None
    if _has(s, ("第一張真訂單", "第一张真订单", "列表第一張",
                "列表第一张", "第一張訂單詳情", "第一张订单详情",
                "第一張單詳情", "第一张单详情")):
        _orders0 = [o for o in (tables.get("Sales") or []) +
                    (tables.get("Sales棺材") or [])
                    if not is_test_row(o) and _s(_first(
                        o, ("Invoice No.", "INV NO.", "單號")))]
        if not _orders0:
            return "資料入面冇真訂單紀錄。"
        _o0 = _orders0[0]
        _inv0 = _s(_first(_o0, ("Invoice No.", "INV NO.", "單號")))
        _st0 = payment_state(
            _o0, receipts_by_invoice(tables.get("收款紀錄") or []))
        return (f"{_inv0}：客戶 {_s(_first(_o0, ('客戶', 'Customer', '客戶名稱')))}，"
                f"金額 {_fmt(_currency(_o0), _st0['amount'])}，"
                f"已收 {_fmt(_currency(_o0), _st0['paid'])}，"
                f"剩餘 {_fmt(_currency(_o0), _st0['remaining'])}，"
                f"狀態 {_st0['status']}，貨幣 {_currency(_o0)}，"
                f"發票日期 {_s(_first(_o0, ('Invoice Date', '發票日期', '訂購日期')))}，"
                f"到期日 {_s(_first(_o0, ('付款到期日', '到期日', 'Due Date')))}。")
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
    # TEST-E 呢類大楷單號 (尾唔係數字都係單號): 表入面冇就明講,
    # 唔好跌去答全體總額/未付冒充嗰張單
    _inv_tok = re.search(r"(?<![A-Z0-9-])[A-Z]{2,}-[A-Z0-9]+(?:-[A-Z0-9]+)*(?![A-Z0-9-])",
                         q or "")
    if _inv_tok and not _has_inv and _has(
            s, W["numeric"] + W["outstanding"] + W["received"] +
            ("查", "總額", "金額", "狀態")):
        return (f"資料入面搵唔到訂單 {_inv_tok.group(0)} 嘅紀錄，"
                "唔會用全體數字代替。")
    # 分組/排名字眼入面嘅「客戶」唔係指名客戶 (按客戶/客戶排名/邊個客戶)
    _s_nogrp = s
    for _g in ("按客戶", "每個客戶", "每間公司", "客戶排名", "最大客戶",
               "邊個客戶", "邊啲客戶", "邊間公司", "客戶未付排名",
               "按月", "每月", "逐月", "客戶總數", "客戶數量"):
        _s_nogrp = _s_nogrp.replace(_g, "")
    _cust_q = not _has(s, ("賣", "產品", "貨品", "供應商", "採購", "入貨",
                           "合約", "合同", "庫存", "員工", "入職", "部門",
                           "推廣", "campaign", "淨現金流", "收款率",
                           "支出", "開支", "費用", "薪金", "租金",
                           "待確認收款", "未出貨", "出貨", "假期", "政策",
                           "回款率", "彙總", "總結", "summary",
                           "summarize", "最大客戶", "客戶排名",
                           "最近訂單", "最新訂單", "邊個月", "棺材",
                           "其他產品", "狀態", "地址", "付款方式",
                           "合共", "有咩訂單", "有咩單", "第二大",
                           "第二名", "俾錢最慢", "拖最耐", "生意最好",
                           "使錢最多", "冇再買", "總數", "水電",
                           "銀行收費", "銀行手續費", "採購申請",
                           "最細", "最舊", "到期最遲", "最遲找數",
                           "今年生意", "邊個月入", "客戶總數")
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
        # 裸名係地名/通用詞 (海港/青山呢類) 而只係某客戶嘅行業剝離
        # 簡稱: 可能指地方/文件實體, 唔假設就係嗰間公司, 先澄清。
        # 有意圖字嗰陣 (海港未付幾多) 唯一簡稱照答, 唔受影響。
        _bare = re.sub(r"\s+", "", s.strip(" ？?。．.，,"))
        if _status == "ok" and _bare in _GENERIC_PLACE_WORDS:
            return ("【需要揀選】\n「" + _bare + "」可以指地方或其他"
                    "資料，你係咪指以下客戶？\n" +
                    "\n".join(f"{i+1}. {n}" for i, n in enumerate(_value)) +
                    "\n揀一間，我先查，唔會假設。")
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
    bare = None if re.search(r"\d{4}\s*年\s*\d{1,2}\s*月", q or "") \
        else re.search(
        r"(?:查訂單|訂單|invoice|查|#)\s*(\d{3,})"
        r"|(\d{3,})\s*(?:號單|号单|詳情|详情)", str(q or "") + " " + s)
    inv = None
    if m: inv = m.group(1).upper()
    elif bare:
        num = bare.group(1) or bare.group(2)
        def _inv_match(_o):
            _inv = _s(_first(_o, ("Invoice No.", "INV NO.", "單號")))
            _digits = re.sub(r"\D", "", _inv)
            return (_inv == num or _inv.endswith("-" + num)
                    or _inv.upper().endswith(num)
                    or (_digits and _digits.endswith(num)
                        and len(num) >= 4))
        cands = [o for o in orders if _inv_match(o)]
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
    # 電郵: 查詢頁一律拒絕 (sensitive_refusal 已擋, 呢度防禦層)
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", q or ""):
        return sensitive_refusal(q)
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
    _s0 = _norm(q)
    try:
        from knowledge import exact_phrase_from_question as _exact_q
        if _exact_q(q):
            return []  # exact phrase 係文件原文題, 唔入數字引擎
    except Exception:
        pass
    if _is_knowledge_question(_s0):
        return []  # 文件/政策題, 唔載數字表
    if _has(_s0, ("公司地址", "付款方式", "點樣付款")) and not _has(
            _s0, ("幾多", "總額", "金額")):
        return []  # 知識檢索題, 唔載數字表
    _ck = _colloquial_kind(_s0)
    if _ck == "expense_category":
        return ["Finance"]
    if _ck in ("pending_approval", "overdue_tasks"):
        return ["Procurement入貨", "HR入職", "Admin合約"]
    if _ck == "top_customer_amount":
        return ["Sales", "Sales棺材", "收款紀錄", "CRM", "訂單明細"]
    if _ck or re.search(r"示範(公司|客戶|客)(?![a-z0-9])", _s0):
        return ["Sales", "Sales棺材", "收款紀錄", "CRM", "訂單明細"]
    if _has(_norm(q), _DEMONSTRATIVE_ORDER) or is_bare_name_query(q):
        return ["Sales", "Sales棺材", "CRM", "收款紀錄"]
    if re.search(r"[A-Za-z]{2,}-\d{3,}|[A-Z]{2,}-[A-Z0-9]+(?:-[A-Z0-9]+)*|[\w.+-]+@[\w-]+\.[\w.]+|查客戶|查訂單|號單|(?:查|訂單|#)\s*\d{3,}|\d{3,}\s*(?:詳情|详情)|第一張真訂單|第一张真订单", q or ""):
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
    # 幾多張合共/合共幾多張: 張數同總額一齊答 (total 摘要含張數)
    if _has(s, ("合共", "一共", "總共")) and _has(
            s, ("幾多張", "幾張", "幾多單", "幾單")):
        return "total"
    if _has(s, ("平均", "average", "avg", "mean")):
        return "avg"
    if _has(s, ("最高", "最大", "最多", "max", "highest", "largest")):
        return "max"
    if _has(s, ("最低", "最小", "最少", "最細", "min", "lowest", "smallest")):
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
                "結清咗", "找清咗", "已找清", "fully paid", "paid in full",
                "已全數付款", "全數付款", "全部付款", "已全部付款",
                "付晒", "俾晒", "已付晒", "已俾晒", "全數付清")) \
            and not _has(s, ("未全數", "未付晒", "未俾晒")):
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
        # 邊個月最高: 冇日期嘅單唔可以當一個「月份」贏出, 排除先揀;
        # 全部冇日期就明講無法按月判斷, 唔估月份。
        _dated = [r for r in rows if r[0] != "冇日期"] \
            if group == "month" else rows
        if not _dated:
            return "冇日期紀錄，無法按月判斷邊個月最高，唔會估月份。"
        pick = _dated[0] if metric == "max" else _dated[-1]
        word = "最高" if metric == "max" else "最低"
        _nodate = [r for r in rows if r[0] == "冇日期"]
        _note = (f"（另有 {_nodate[0][2]} 張冇日期，唔計入月份比較。）"
                 if group == "month" and _nodate else "")
        _all = "\n".join(f"- {k}：{seg}" for k, _, _, seg in rows)
        return f"{word}係 {pick[0]}：{pick[3]}。{_note}\n全部：\n{_all}"
    return "\n".join(f"- {k}：{seg}" for k, _, _, seg in rows)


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
                "訂單共 0 張，金額 HK$0.00（訂單表入面冇紀錄，判斷唔到邊張）。")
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
    if _has(s, ("最舊", "最早期", "最早一張", "最早嘅單")):
        dated = [it for it in items if it[0]]
        if not dated:
            return ("訂單冇發票日期紀錄，判斷唔到邊張最舊，唔會估。"
                    "（由訂單表直接查，唔經 AI。）")
        oldest = min(it[0] for it in dated)
        picked = [it for it in dated if it[0] == oldest]
        return (f"{_period_label(period)}{who + ' ' if who else ''}"
                f"最舊一張單（口徑：發票日期最早，{oldest.isoformat()}）：\n" +
                "\n".join(f"- {_line(it)}" for it in picked) +
                f"\n（共 {len(items)} 張入面揀，冇日期嘅唔計入比較；"
                "由訂單表直接計算，唔經 AI。）")
    want_min = _has(s, ("最低", "最小", "最細", "smallest", "lowest"))
    extreme = (min if want_min else max)(it[1] for it in items)
    picked = [it for it in items if abs(it[1] - extreme) < 0.005]
    word = "最細" if "最細" in s else ("最低" if want_min else "最高")
    basis = "剩餘金額" if mode in ("outstanding", "overdue", "partial") \
        else "訂單金額"
    return (f"{_period_label(period)}{who + ' ' if who else ''}"
            f"{word}一張單（口徑：按{basis}）：\n" +
            "\n".join(f"- {_line(it)}" for it in picked) +
            f"\n（共 {len(items)} 張入面揀一張，唔係客戶合計；"
            "由訂單表直接計算，唔經 AI。）")


def _customer_ranking_answer(q, tables, period, today, kind, rank=None, mode_override=None):
    """客戶排名: kind=count 按訂單張數, amount 按開單金額 (未付/收入
    講明就跟嗰個模式)。第一/邊個買最多只答第一 (同分列晒),
    淨講排名就列全表。"""
    s = _norm(q)
    # 結構化 metric: 欠款排名明確用未付, 唔靠喺問題後面加字推斷,
    # 唔俾開單金額排名搶走 (邊個欠我最多錢 != 邊個買最多)。
    mode = mode_override or _order_mode(s)
    if mode_override is None and _has(s, ("欠", "爭", "欠款")) and _has(
            s, ("最多", "最高", "最勁")):
        mode = "outstanding"
    if mode in ("turnover", "received") and not _has(
            s, ("收入", "已收", "收款", "回款")):
        mode = "invoiced"
    items, _fb = _order_items(q, tables, mode, period, today)
    label = {"invoiced": "開單金額", "received": "已收款",
             "outstanding": "欠款（未付金額）", "overdue": "逾期未付",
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
    if rank:
        if rank > len(ranked):
            return (f"{_period_label(period)}客戶排名（按{basis}）只有 "
                    f"{len(ranked)} 間，冇第 {rank} 名。"
                    "（由訂單表直接計算，唔經 AI。）")
        co, e = ranked[rank - 1]
        return (f"{_period_label(period)}排名第 {rank}（按{basis}）：\n"
                f"- {co}：{e['n']} 張單，{label} "
                f"{_fmt(e['cur'], e['total'])}\n"
                "（由訂單表直接計算，唔經 AI。）")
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
    for i, (co, e) in enumerate(ranked, 1):
        lines.append(f"{i}. {co}：{e['n']} 張單，{label} "
                     f"{_fmt(e['cur'], e['total'])}")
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


def _ytd_period(today):
    return ("range", date(today.year, 1, 1), today)


def _total_breakdown_answer(q, tables, period, today, head_word="總額"):
    """X總額/今年生意: 開單+已收+未付三個口徑一齊標明, 唔淨俾一個
    冇標籤嘅數。已收=呢批單累計已收, 未付=剩餘。"""
    s = _norm(q)
    items, _fb = _order_items(q, tables, "invoiced", period, today)
    items, who, block = _filter_customer_items(s, tables, items)
    if block:
        return block
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    by_cur = {}
    for _d, amt, cur, row, _lab in items:
        st = payment_state(row, rmap)
        e = by_cur.setdefault(cur, {"inv": 0.0, "paid": 0.0,
                                    "remain": 0.0, "n": 0})
        e["inv"] += amt
        e["paid"] += st["paid"]
        e["remain"] += st["remaining"]
        e["n"] += 1
    kind_label = ""
    if _has(s, W["casket"]) and not _has(s, ("其他產品", "服務訂單")):
        kind_label = "棺材 "
    elif _has(s, ("其他產品", "服務訂單")) and not _has(s, W["casket"]):
        kind_label = "其他產品／服務 "
    head = (f"{_period_label(period)}{who + ' ' if who else ''}"
            f"{kind_label}{head_word}")
    if not items:
        return (f"{head}：開單（發票總額）{_fmt('HKD', 0)}、"
                f"已收款（累計）{_fmt('HKD', 0)}、未付 {_fmt('HKD', 0)}"
                "（訂單表入面冇紀錄）。（口徑：開單按發票日期；"
                "直接計算，唔經 AI。）")
    lines = [f"{head}（{len(items)} 張單）："]
    for cur in sorted(by_cur):
        e = by_cur[cur]
        lines.append(f"- 開單總額（發票總額）：{_fmt(cur, e['inv'])}")
        lines.append(f"- 已收款（呢批單累計已收）：{_fmt(cur, e['paid'])}")
        lines.append(f"- 未付（剩餘，部分付款只計未收部分）："
                     f"{_fmt(cur, e['remain'])}")
    lines.append("（口徑：開單按發票日期入期間；已收/未付係呢批單"
                 "累計狀態，唔係期間收款。由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _orders_answer(q, tables, period, today):
    s = _norm(q)
    if "定" in s and _has(s, ("邊個大", "邊間大", "邊個多", "邊間多",
                              "邊個勁", "邊間勁")):
        return _compare_customers_answer(q, tables, period, today)
    # 指定日期有咩訂單: 列嗰日嘅單, 冇就明講嗰日冇, 唔好誤判實體
    if period and period[0] == "range" and period[1] == period[2] \
            and _has(s, ("有咩", "邊啲", "有邊啲", "列出", "咩訂單",
                         "咩單")) and _has(s, ("訂單", "單", "invoice")):
        items, _fb = _order_items(q, tables, "invoiced", period, today)
        items, who, block = _filter_customer_items(s, tables, items)
        if block:
            return block
        _day = period[1].isoformat()
        if not items:
            return (f"{_day} 冇訂單紀錄"
                    f"{'（' + who + '）' if who else ''}。"
                    "（由訂單表直接查，唔經 AI。）")
        rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
        lines = [f"{_day} 有 {len(items)} 張訂單"
                 f"{'（' + who + '）' if who else ''}，"
                 f"合共 {_summarize(items, 'total')}："]
        for d, amt, cur, row, _lab in sorted(items, key=lambda x: -x[1]):
            st = payment_state(row, rmap)
            lines.append(
                f"- {_s(_first(row, ('Invoice No.', 'INV NO.', '單號')))}"
                f"：{_s(_first(row, ('Customer', '客戶', '客戶名稱')))}，"
                f"{_fmt(cur, amt)}，狀態 {st['status']}"
                + (f"，剩餘 {_fmt(cur, st['remaining'])}"
                   if st["remaining"] else ""))
        lines.append("（按發票日期由訂單表直接查，唔經 AI。）")
        return "\n".join(lines)
    mode = _order_mode(s)
    metric = _metric(s)
    if _has(s, ("幾多張訂單", "訂單總數", "總共有幾多張")):
        metric = "count"
    group = _group_by(s)
    # 今年生意: YTD (1月1日至今日), 開單/已收/未付標明, 唔用上年代替
    if _has(s, ("今年生意", "本年生意")) and not _has(
            s, ("邊個月", "最好", "最高", "最多")):
        return _total_breakdown_answer(
            q, tables, _ytd_period(today), today,
            head_word="今年至今生意（YTD）")
    if _has(s, ("生意幾多", "做咗幾多生意", "做左幾多生意",
                "生意總額")) and not _has(s, ("邊個月", "最好")):
        return _total_breakdown_answer(q, tables, period, today,
                                       head_word="生意")
    # X總額幾多: 冇講明開單/收入/未付就三個口徑一齊答
    if _has(s, ("總額",)) and not _has(
            s, ("開單", "收入", "已收", "未付", "未收", "逾期",
                "部分付款", "已付清", "邊個月", "按月", "按客",
                "排名", "最高", "最大", "最低", "最小", "最細",
                "幾多張", "幾張")):
        return _total_breakdown_answer(q, tables, period, today)
    # 最近訂單 / 最高單張: 意圖先行, 唔好列全部/答客戶合計
    if _has(s, ("最近訂單", "最新訂單", "最近一張單", "最新一張單",
                "最後一張單", "最近嘅訂單", "最近幾張單", "最近幾單",
                "最近一張訂單", "最新一張訂單", "最近一張",
                "最新一張")) \
            or re.search(r"最近\s*\d+\s*[張單]", s):
        return _single_order_answer(q, tables, period, today, recent=True)
    _single = (_has(s, ("最高", "最大", "最低", "最小", "最多", "最少",
                        "最細", "最舊", "最早期",
                        "highest", "largest", "lowest", "smallest"))
               and _has(s, ("一張", "單張", "邊張", "邊單", "邊一張",
                            "邊一單", "訂單", "invoice", "發票"))
               and not (_ranking_kind(s) and not _has(
                   s, ("一張", "邊張", "邊單"))))
    if _single:
        return _single_order_answer(q, tables, period, today)
    # 最大客戶/排名第一/邊位買最多/最多訂單客戶: 按客戶排名, 唔係單張
    _rk = _ranking_kind(s)
    if _rk or _has(s, ("最大嘅客戶", "客戶開單排名", "按客戶排名",
                       "客戶排名")):
        return _customer_ranking_answer(q, tables, period, today,
                                        _rk or "amount")
    # 第二大客戶/排名第二: 按開單金額 (講明未付/張數就跟嗰個口徑)
    _rn = _rank_n(s)
    if _rn:
        _kind = "count" if _has(s, ("張數", "最多單", "訂單數量")) \
            else "amount"
        return _customer_ranking_answer(q, tables, period, today,
                                        _kind, rank=_rn)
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
    # 棺材/其他產品指定類別: 標籤講明, 唔好扮全部訂單
    _kind_label = ""
    if _has(s, W["casket"]) and not _has(s, ("其他產品", "服務訂單")):
        _kind_label = "棺材"
    elif _has(s, ("其他產品", "服務訂單")) and not _has(s, W["casket"]):
        _kind_label = "其他產品／服務"
    head = (f"{_period_label(period)}{who + ' ' if who else ''}"
            f"{_kind_label + ' ' if _kind_label else ''}{label}")
    basis = {"invoiced": "按發票日期", "received": "按付款日期、已收金額",
             "outstanding": "已開單未收清（部分付款只計剩餘）",
             "partial": "已收一部分、未收清，只計剩餘",
             "settled": "累計已收達到訂單金額先算付清，部分付款唔計",
             "overdue": "未付而且過咗付款到期日（冇到期日紀錄按開單後 30 日計）"}[mode]
    note = "棺材單冇付款日期紀錄嗰陣按發票日期計。" if fallback else ""
    if not items:
        _empty_note = ("冇符合呢個口徑嘅訂單" if mode in
                       ("outstanding", "overdue", "partial", "settled")
                       else "訂單表入面冇紀錄")
        return f"{head}共 0 張，金額 {_fmt(_cur or 'HKD', 0)}（{_empty_note}）。（{basis}。{note}）"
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
                              key=lambda kv: -sum(x[1] for x in kv[1])):
            lines.append(f"- {co}：{_summarize(its, 'total')}")
            for d, amt, cur, row, _lab in sorted(its, key=lambda x: -x[1]):
                inv = _s(_first(row, ("Invoice No.", "INV NO.", "單號")))
                _extra = ""
                if mode in ("outstanding", "overdue", "partial"):
                    _st = payment_state(row, receipts_by_invoice(tables.get("收款紀錄") or []))
                    if _st["paid"]:
                        _extra = f"（已收 {_fmt(cur, _st['paid'])}／總額 {_fmt(cur, _st['amount'])}，部分付款）"
                lines.append(f"  - {inv} 剩餘 {_fmt(cur, amt)}{_extra}" if mode in ("outstanding","overdue","partial") else f"  - {inv} {_fmt(cur, amt)}"
                             f"{'（' + d.isoformat() + '）' if d else ''}")
                shown += 1
        lines.append(f"（口徑：{basis}；由訂單表直接計算，唔經 AI。{note}）")
        return "\n".join(lines)
    if group:
        body = _group_answer(items, group, metric,
                             "筆" if mode == "received" else "張")
        return f"{head}分組：\n{body}\n（口徑：{basis}；由訂單表直接計算，唔經 AI。{note}）"
    verb = {"total": "共", "count": "共", "avg": "平均每張",
            "max": "最高一張", "min": "最低一張"}[metric]
    if metric == "count" and mode != "received":
        # 問幾多張同時俾合共金額, 唔使追問
        lines = [f"{head}共 {len(items)} 張，"
                 f"合共 {_summarize(items, 'total')}。"]
    else:
        lines = [f"{head}{verb} {_summarize(items, metric, '筆' if mode=='received' else '張')}。"]
    labels = {lab for *_, lab in items}
    if len(labels) > 1 and metric == "total":
        for lab in sorted(labels):
            sub = [it for it in items if it[4] == lab]
            lines.append(f"- {lab}：{_summarize(sub, metric)}")
    lines.append(f"（口徑：{basis}；由訂單表直接計算，唔經 AI。{note}）")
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
    "水電": ("Utilities", "Utility", "水電", "水電費"),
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
            if only == "水電" and not amt:
                # 冇水電專欄嗰陣睇描述/公司名 (水電/電費/水費/煤氣),
                # 金額用嗰行開支欄, 唔好答全部支出冒充水電
                _txt = _norm(" ".join(_s(row.get(c)) for c in (
                    "description", "描述", "company name", "公司",
                    "項目", "備註")))
                if _has(_txt, ("水電", "電費", "水費", "煤氣",
                               "utilities", "utility", "electricity",
                               "water bill")):
                    amt = sum(max(_num(row.get(c)), 0.0)
                              for k, cols in _EXPENSE_COLS.items()
                              if k != "水電" for c in cols)
                    if not amt and _s(row.get("p/r")).upper() == "P":
                        amt = sum(abs(min(_num(row.get(c)), 0.0))
                                  for c in _BANK_COLS)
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
                  "水電", "水電費", "電費", "水費", "煤氣費",
                  "銀行收費", "銀行手續費", "戶口收費", "賬戶收費",
                  "雜費", "展覽費", "參展", "臨時工", "禮物")
_EXPENSE_ALIAS_MAP = {"醫療費": "醫療", "睇醫生": "醫療", "交通費": "交通",
                      "車費": "交通", "膳食費": "膳食", "住宿費": "住宿",
                      "酒店費": "住宿", "應酬費": "應酬", "電話費": "資訊科技",
                      "上網費": "資訊科技", "銀行利息": "銀行收費",
                      "雜費": "雜項", "展覽費": "參展費", "參展": "參展費",
                      "臨時工": "臨時員工", "禮物": "禮品", "水電": "水電",
                      "水電費": "水電", "電費": "水電", "水費": "水電",
                      "煤氣費": "水電", "銀行收費": "銀行收費",
                      "銀行手續費": "銀行收費", "戶口收費": "銀行收費",
                      "賬戶收費": "銀行收費", "帳戶收費": "銀行收費"}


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
    _basis = {"水電": "Finance 水電專欄，冇專欄就描述含水電/電費/水費字眼嘅行",
              "銀行收費": "Finance「Bank charge / interest／銀行收費/利息」欄，唔係銀行戶口結餘"}.get(
                  only, "Finance 報表開支欄")
    metric, group = _metric(s), _group_by(s)
    if not items:
        return (f"{_period_label(period)}{label}：HK$0.00"
                f"（Finance 報表冇{only or ''}紀錄，唔會用全部支出代替）。"
                f"（口徑：{_basis}；直接計算，唔經 AI。）")
    if group == "month":
        return (f"{_period_label(period)}{label}按月：\n"
                f"{_group_answer(items, 'month', metric, '筆')}\n"
                f"（口徑：{_basis}；直接計算，唔經 AI。）")
    verb = {"total": "共", "count": "共", "avg": "平均每筆",
            "max": "最高一筆", "min": "最低一筆"}[metric]
    return (f"{_period_label(period)}{label}{verb} "
            f"{_summarize(items, metric, '筆')}。\n"
            f"（口徑：{_basis}；直接計算，唔經 AI。）")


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
    head = (f"{_period_label(period)}{who}產品開單總額"
            "（口徑：按訂單明細 Description 逐行開單金額，唔係已收款收入）")
    if not agg:
        _cm = re.search(r"(?:產品|貨品)叫?\s*[「『\"]?"
                        r"([\u4e00-\u9fffA-Za-z0-9]{2,20})", s)
        if _cm and _cm.group(1) not in ("銷售", "排名", "總額"):
            return (f"資料入面冇「{_cm.group(1)}」呢樣產品，"
                    "搵唔到佢嘅銷售紀錄，唔會用全部產品銷售代替。")
        return f"{head}：HK$0（訂單明細冇紀錄）。（直接計算，唔經 AI。）"
    # 指定某個 description 就只答佢 (全名/部分名都認)
    hit = [d for d in agg if len(d) >= 2 and _norm(d) in s]
    ranked = sorted(agg.items(), key=lambda kv: -kv[1]["amount"])
    if hit:
        desc = max(hit, key=len)
        a = agg[desc]
        return (f"{_period_label(period)}{who}「{desc}」開單金額 "
                f"{_fmt(a['currency'], a['amount'])}，"
                f"數量 {a['qty']:g}，涉及 {a['orders']} 張單。\n"
                "（口徑：訂單明細逐行開單金額，唔係已收款收入；"
                "舊單冇明細用原 description／「其他」計，唔經 AI。）")
    # 指名產品但搵唔到: 明講, 唔好答全部產品冒充
    cand = ""
    _qm = re.search(r"[「『\"]([^「『\"」』]{2,20})[」』\"]", s)
    _pm = re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,}?)(?:產品|貨品)"
                    r"(?:賣|銷售|幾多|多少|總額|金額|排名|$)", s)
    # 產品叫火箭 / 邊樣產品叫火箭 / 產品火箭總額 / 火箭呢樣產品
    _pm2 = re.search(r"(?:產品|貨品)叫\s*([\u4e00-\u9fffA-Za-z0-9]{2,20}?)"
                     r"(?:賣|銷售|幾多|多少|總額|金額|[？?。]|$)", s) or \
        re.search(r"(?:產品|貨品)([\u4e00-\u9fffA-Za-z0-9]{2,20}?)"
                  r"(?:賣|銷售|幾多|多少|總額|金額|排名)", s) or \
        re.search(r"([\u4e00-\u9fffA-Za-z0-9]{2,20}?)(?:呢樣|呢款|呢種)"
                  r"(?:產品|貨品)", s)
    if _qm:
        cand = _qm.group(1).strip()
    elif _pm2 and _pm2.group(1) not in ("銷售", "排名", "總額", "邊樣",
                                         "賣咗", "賣出", "幾多", "金額"):
        cand = _pm2.group(1)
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
    while cand.startswith(("產品", "貨品", "有冇")) and len(cand) > 2:
        cand = cand[2:]
    if cand in ("總收入", "收入", "收入總額", "總銷售", "銷售總額",
                "總額", "金額", "銷售", "排名"):
        cand = ""
    if cand and _st != "ok":
        sub = [d for d in agg if cand in _norm(d) or _norm(d) in cand]
        if len(sub) == 1:
            desc, a = sub[0], agg[sub[0]]
            return (f"{_period_label(period)}「{desc}」開單金額 "
                    f"{_fmt(a['currency'], a['amount'])}，數量 {a['qty']:g}，"
                    f"涉及 {a['orders']} 張單。\n"
                    "（口徑：訂單明細逐行開單金額，唔係已收款收入；唔經 AI。）")
        if len(sub) > 1:
            return ("【需要揀選】\n你指邊樣產品？\n" + "\n".join(
                f"{i+1}. {d}：{_fmt(agg[d]['currency'], agg[d]['amount'])}"
                for i, d in enumerate(sorted(sub))))
        sims = [d for d in agg if _common_prefix(cand, _norm(d)) >= 2]
        return (f"資料入面冇「{cand}」呢樣產品，搵唔到佢嘅銷售紀錄，"
                "唔會用全部產品銷售代替。"
                + (f"你係咪指：{'、'.join(sorted(sims)[:5])}？" if sims else ""))
    _tot = sum(a["amount"] for _, a in ranked)
    lines = [f"{head}：{_fmt(ranked[0][1]['currency'], _tot)}，"
             f"賣得最多係「{ranked[0][0]}」"
             f"（{_fmt(ranked[0][1]['currency'], ranked[0][1]['amount'])}）："]
    for desc, a in ranked:
        lines.append(f"- {desc}：{_fmt(a['currency'], a['amount'])}"
                     f"（數量 {a['qty']:g}，{a['orders']} 張單）")
    lines.append("（口徑：訂單明細逐行開單金額，唔係已收款收入；舊單冇明細用原 description／「其他」計，唔經 AI。）")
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


# ---- 口語意圖執行 (固定規則計數) ----
def _all_order_states(q, tables, period=None):
    """[(row, kind, label, state, inv_date, due_date)] 全部訂單+付款狀態。"""
    s = _norm(q)
    rmap = receipts_by_invoice(tables.get("收款紀錄") or [])
    out = []
    for kind, label, rows in _order_kinds(s, tables):
        for row in rows:
            d = _inv_date(row, kind)
            if period and not _in_period(d, period):
                continue
            out.append((row, kind, label, payment_state(row, rmap),
                        d, _due_date(row, kind)))
    return out


def _cust_of(row):
    return _s(_first(row, ("Customer", "客戶", "客戶名稱"))) or "（未填客戶）"


def _slowest_payer_answer(q, tables, period, today):
    """俾錢最慢: 按平均收款日數 (發票日->收款日, 金額加權) 排名,
    附逾期最耐資料。冇收款日期紀錄就按逾期日數講明。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    per = {}
    for row, kind, _lab, st, d, due in _all_order_states(q, tables, period):
        co = _cust_of(row)
        e = per.setdefault(co, {"w_days": 0.0, "w_amt": 0.0, "n": 0,
                                "overdue_days": 0, "remaining": 0.0})
        if d:
            for rec in st["receipts"]:
                rd = _parse_date(rec["date"])
                if rd and rec["amount"]:
                    e["w_days"] += max((rd - d).days, 0) * rec["amount"]
                    e["w_amt"] += rec["amount"]
                    e["n"] += 1
        if st["remaining"] > 0:
            e["remaining"] += st["remaining"]
            if due and due < today:
                e["overdue_days"] = max(e["overdue_days"],
                                        (today - due).days)
    if status == "ok":
        per = {k: v for k, v in per.items()
               if _core_name(k) in {_core_name(c) for c in value}}
    ranked = [(co, e, e["w_days"] / e["w_amt"])
              for co, e in per.items() if e["w_amt"] > 0]
    if not ranked:
        od = sorted(((co, e) for co, e in per.items()
                      if e["overdue_days"] > 0),
                    key=lambda kv: -kv[1]["overdue_days"])
        if od:
            co, e = od[0]
            return (f"冇收款日期紀錄計平均收款日數；按逾期計，"
                    f"{co} 逾期最耐 {e['overdue_days']} 日，"
                    f"未付 {_fmt('HKD', e['remaining'])}。"
                    "（由訂單表直接計算，唔經 AI。）")
        return ("冇收款日期紀錄，計唔到邊個客俾錢最慢，唔會估。"
                "（由訂單表直接查，唔經 AI。）")
    ranked.sort(key=lambda x: -x[2])
    co, e, avg = ranked[0]
    lines = [f"{_period_label(period)}俾錢最慢係 {co}："
             f"平均收款日數 {avg:.1f} 日（{e['n']} 筆收款，"
             f"發票日至收款日、金額加權）"
             + (f"，現時逾期最耐 {e['overdue_days']} 日、"
                f"未付 {_fmt('HKD', e['remaining'])}"
                if e["overdue_days"] else
                f"，現時未付 {_fmt('HKD', e['remaining'])}") + "。"]
    for co2, e2, avg2 in ranked[1:]:
        lines.append(f"- {co2}：平均 {avg2:.1f} 日（{e2['n']} 筆收款）")
    lines.append("（平均收款日數=每筆收款(收款日-發票日)按金額加權，"
                 "由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _longest_overdue_answer(q, tables, period, today):
    """拖最耐: 逾期日數最長嗰張未付單; 冇逾期就講明+最耐未付嗰張。"""
    rows = [(row, st, d, due) for row, _k, _l, st, d, due
            in _all_order_states(q, tables, period)
            if st["remaining"] > 0]
    if not rows:
        return "冇未付訂單，冇單拖緊。（由訂單表直接查，唔經 AI。）"
    overdue = [(row, st, d, due, (today - due).days)
               for row, st, d, due in rows if due and due < today]
    if overdue:
        overdue.sort(key=lambda x: -x[4])
        lines = ["拖最耐（逾期最耐）嘅訂單："]
        for row, st, d, due, days in overdue:
            lines.append(
                f"- {_s(_first(row, ('Invoice No.', 'INV NO.', '單號')))}"
                f"：{_cust_of(row)}，剩餘 {_fmt(_currency(row), st['remaining'])}，"
                f"到期日 {due.isoformat()}，逾期 {days} 日")
        lines.append("（逾期日數=今日-付款到期日，由訂單表直接計算，唔經 AI。）")
        return "\n".join(lines)
    rows.sort(key=lambda x: (x[2] or date.max))
    row, st, d, due = rows[0]
    age = (today - d).days if d else 0
    return (f"冇逾期訂單。最耐未付嗰張係 "
            f"{_s(_first(row, ('Invoice No.', 'INV NO.', '單號')))}"
            f"：{_cust_of(row)}，剩餘 {_fmt(_currency(row), st['remaining'])}，"
            f"發票日期 {d.isoformat() if d else '冇日期'}（{age} 日），未到期。"
            "（由訂單表直接計算，唔經 AI。）")


def _dormant_customer_answer(q, tables, period, today):
    """冇再買過: 最後一張訂單日期最舊嘅客戶排先。"""
    last = {}
    for row, _k, _l, _st, d, _due in _all_order_states(q, tables):
        if not d:
            continue
        co = _cust_of(row)
        prev_d, prev_n = last.get(co, (d, 0))
        last[co] = (max(prev_d, d), prev_n + 1)
    if not last:
        return "訂單表冇有日期嘅訂單，計唔到邊個客最耐冇買，唔會估。"
    ranked = sorted(last.items(), key=lambda kv: kv[1][0])
    co, (d, n) = ranked[0]
    lines = [f"最耐冇訂單係 {co}：最後一張訂單 {d.isoformat()}"
             f"（{(today - d).days} 日前，共 {n} 張）。"]
    for co2, (d2, n2) in ranked[1:]:
        lines.append(f"- {co2}：最後訂單 {d2.isoformat()}"
                     f"（{(today - d2).days} 日前，共 {n2} 張）")
    _no_order = sorted({_s(_first(r, ("客戶名稱", "Customer")))
                        for r in tables.get("CRM") or []}
                       - {""} - set(last))
    if _no_order:
        lines.append(f"（另有 CRM 客戶未有訂單紀錄："
                     f"{'、'.join(_no_order)}，唔計入排名。）")
    lines.append("（按每間客戶最後發票日期，由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _settled_check_answer(q, tables, period, today):
    """X搞掂未: 該客戶未付狀態; 冇指名就澄清邊間。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    if status != "ok":
        _names = sorted({_s(_first(r, ("客戶名稱", "Customer")))
                         for r in tables.get("CRM") or []} - {""})
        return ("【需要揀選】\n你問邊間公司搞掂未？\n" +
                "\n".join(f"{i+1}. {n}" for i, n in enumerate(_names[:10])) +
                "\n揀一間，我先查佢未付狀態，唔會估。")
    lines = []
    for canon in value:
        mine = [(row, st) for row, _k, _l, st, _d, _due
                in _all_order_states(q, tables, period)
                if _core_name(_cust_of(row)) == _core_name(canon)]
        unpaid = [(row, st) for row, st in mine if st["remaining"] > 0]
        if not mine:
            lines.append(f"{canon}：冇訂單紀錄，冇未付數。")
        elif not unpaid:
            total = sum(st["amount"] for _r, st in mine)
            lines.append(f"{canon} 已搞掂：{len(mine)} 張訂單全部付清，"
                         f"合共 {_fmt('HKD', total)}，未付 HK$0.00。")
        else:
            remain = sum(st["remaining"] for _r, st in unpaid)
            invs = "、".join(
                _s(_first(r, ("Invoice No.", "INV NO.", "單號")))
                for r, _st in unpaid)
            lines.append(f"{canon} 未搞掂：仲有 {len(unpaid)} 張未付清"
                         f"（{invs}），未付 {_fmt('HKD', remain)}。")
    lines.append("（按訂單付款狀態直接計算，唔經 AI。）")
    return "\n".join(lines)


def _status_count_answer(q, tables, period, today):
    """狀態口徑: 已付/未付/部分付款張數+金額, 按訂單狀態計,
    唔係收款筆數。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    groups = {"已付": [], "未付": [], "部分付款": []}
    for row, _k, _l, st, _d, _due in _all_order_states(q, tables, period):
        if status == "ok" and _core_name(_cust_of(row)) not in {
                _core_name(c) for c in value}:
            continue
        if st["amount"] > 0:
            groups[st["status"]].append((row, st))
    who = "、".join(value) + " " if status == "ok" else ""
    want = []
    if _has(s, ("已付款", "狀態已付", "已付狀態")):
        want.append("已付")
    if _has(s, ("未付款", "狀態未付", "未付狀態")):
        want.append("未付")
    if "部分付款" in s:
        want.append("部分付款")
    if not want:
        want = ["已付", "未付", "部分付款"]
    lines = []
    for name in want:
        rows = groups[name]
        if name == "已付":
            amt = sum(st["amount"] for _r, st in rows)
            lines.append(f"{_period_label(period)}{who}狀態「已付」"
                         f"共 {len(rows)} 張，訂單金額合共 "
                         f"{_fmt('HKD', amt)}。")
        else:
            remain = sum(st["remaining"] for _r, st in rows)
            total = sum(st["amount"] for _r, st in rows)
            lines.append(f"{_period_label(period)}{who}狀態「{name}」"
                         f"共 {len(rows)} 張，未付金額 "
                         f"{_fmt('HKD', remain)}"
                         f"（訂單金額合共 {_fmt('HKD', total)}）。")
    _other = [n for n in groups if n not in want]
    if _other:
        lines.append("（" + "；".join(
            f"狀態「{n}」{len(groups[n])} 張" for n in _other) +
            "，唔計入上面張數。）")
    lines.append("（按訂單付款狀態計張數，唔係收款筆數；"
                 "部分付款唔當已付亦唔當未付。直接計算，唔經 AI。）")
    return "\n".join(lines)


def _expense_category_answer(q, tables, period):
    """支出邊度使最多: 按支出類別排名。薪金/強積金金額唔出
    (查詢頁薪金拒絕政策), 排除排名並講明, 唔用排名洩露金額。"""
    totals = {}
    for key, cols in _EXPENSE_COLS.items():
        amt = 0.0
        for row in tables.get("Finance") or []:
            if _in_period(_fin_date(row), period):
                amt += sum(max(_num(row.get(c)), 0.0) for c in cols)
        if amt:
            totals[key] = amt
    ranked = sorted(((k, v) for k, v in totals.items()
                     if k not in ("薪金", "強積金")),
                    key=lambda kv: -kv[1])
    if not ranked:
        return (f"{_period_label(period)}支出：Finance 報表冇"
                "（薪金／強積金以外）支出紀錄。（直接計算，唔經 AI。）")
    lines = [f"{_period_label(period)}支出使最多係「{ranked[0][0]}」："
             f"{_fmt('HKD', ranked[0][1])}。支出類別排名："]
    for i, (k, v) in enumerate(ranked, 1):
        lines.append(f"{i}. {k}：{_fmt('HKD', v)}")
    lines.append("（薪金／強積金唔會喺查詢頁顯示金額，排名唔計呢兩類；"
                 "由 Finance 報表開支欄直接計算，唔經 AI。）")
    return "\n".join(lines)


def _latest_payer_answer(q, tables, period, today):
    """最遲找數: 單筆收款遲過到期日最多日, 同「俾錢最慢」
    (平均收款日數) 係兩個口徑, 答案講明。完整排名列晒。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    rows = []
    for row, _k, _l, st, d, due in _all_order_states(q, tables, period):
        if status == "ok" and _core_name(_cust_of(row)) not in {
                _core_name(c) for c in value}:
            continue
        if not due:
            continue
        for rec in st["receipts"]:
            rd = _parse_date(rec["date"])
            if rd and rec["amount"]:
                rows.append(((rd - due).days, _cust_of(row),
                             _s(_first(row, ("Invoice No.", "INV NO.",
                                             "單號"))),
                             due, rd, rec["amount"], _currency(row)))
    if not rows:
        return ("冇收款日期同到期日紀錄，計唔到邊個最遲找數，唔會估。"
                "（口徑：單筆收款日減到期日；由訂單表直接查，唔經 AI。）")
    rows.sort(key=lambda x: (-x[0], x[1], x[2]))
    late, co, inv, due, rd, amt, cur = rows[0]
    if late > 0:
        head = (f"{_period_label(period)}最遲找數係 {co}：{inv} "
                f"到期日 {due.isoformat()}，收款日 {rd.isoformat()}，"
                f"遲咗 {late} 日（嗰筆 {_fmt(cur, amt)}）。")
    else:
        head = (f"{_period_label(period)}冇收款遲過到期日；最接近到期"
                f"先俾係 {co}：{inv} 到期日 {due.isoformat()}，"
                f"收款日 {rd.isoformat()}（早 {-late} 日）。")
    lines = [head, "全部收款按遲到期日數排名："]
    for late2, co2, inv2, due2, rd2, amt2, cur2 in rows:
        lines.append(f"- {co2} {inv2}：遲 {late2} 日"
                     f"（到期 {due2.isoformat()}，收款 {rd2.isoformat()}，"
                     f"{_fmt(cur2, amt2)}）")
    lines.append("（口徑：單筆收款遲過到期日日數，唔係平均收款日數；"
                 "冇到期日紀錄按開單後 30 日計。由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _due_latest_answer(q, tables, period, today):
    """到期最遲: 全部訂單同未付訂單分開標明, 唔混口徑。"""
    s = _norm(q)
    status, value = _resolve_customer(s, tables)
    block = _customer_block_message(status, value)
    if block:
        return block
    rows = []
    for row, _k, _l, st, d, due in _all_order_states(q, tables, period):
        if status == "ok" and _core_name(_cust_of(row)) not in {
                _core_name(c) for c in value}:
            continue
        if due:
            rows.append((due, row, st))
    if not rows:
        return ("訂單冇到期日紀錄，判斷唔到邊張到期最遲，唔會估。"
                "（由訂單表直接查，唔經 AI。）")

    def _fmt_row(due, row, st):
        return (f"{_s(_first(row, ('Invoice No.', 'INV NO.', '單號')))}"
                f"：{_cust_of(row)}，到期日 {due.isoformat()}，"
                f"金額 {_fmt(_currency(row), st['amount'])}，"
                f"剩餘 {_fmt(_currency(row), st['remaining'])}，"
                f"狀態 {st['status']}")
    latest = max(r[0] for r in rows)
    lines = [f"{_period_label(period)}到期最遲（口徑：全部訂單，"
             f"到期日 {latest.isoformat()}）："]
    lines += [f"- {_fmt_row(*r)}" for r in rows if r[0] == latest]
    unpaid = [r for r in rows if r[2]["remaining"] > 0]
    if unpaid:
        ulatest = max(r[0] for r in unpaid)
        if ulatest != latest or any(
                r[2]["remaining"] <= 0 for r in rows if r[0] == latest):
            lines.append(f"未付訂單入面到期最遲（{ulatest.isoformat()}）：")
            lines += [f"- {_fmt_row(*r)}" for r in unpaid
                      if r[0] == ulatest]
    else:
        lines.append("未付訂單：冇。")
    lines.append("（口徑：付款到期日，冇紀錄按開單後 30 日計；"
                 "由訂單表直接計算，唔經 AI。）")
    return "\n".join(lines)


def _colloquial_answer(kind, q, tables, period, today):
    if kind == "slowest_payer":
        return _slowest_payer_answer(q, tables, period, today)
    if kind == "longest_overdue":
        return _longest_overdue_answer(q, tables, period, today)
    if kind == "dormant_customer":
        return _dormant_customer_answer(q, tables, period, today)
    if kind == "settled_check":
        return _settled_check_answer(q, tables, period, today)
    if kind == "status_count":
        return _status_count_answer(q, tables, period, today)
    if kind == "expense_category":
        return _expense_category_answer(q, tables, period)
    if kind == "latest_payer":
        return _latest_payer_answer(q, tables, period, today)
    if kind == "due_latest":
        return _due_latest_answer(q, tables, period, today)
    if kind == "best_month":
        s = _norm(q)
        # 入最多/收錢最多 = 已收款 (按付款日期); 生意最好 = 開單
        mode = "received" if _has(s, ("收入", "收款", "已收", "入最多",
                                      "入得最多", "入錢最多", "收錢最多",
                                      "入賬最多", "進賬最多",
                                      "回款最多")) else "invoiced"
        if _has(s, ("今年", "本年")):
            period = _ytd_period(today)
            items, _fb = _order_items(q, tables, mode, period, today)
            if not items:
                _lab = "已收款" if mode == "received" else "開單"
                return (f"今年至今（{period[1].isoformat()} 至 "
                        f"{period[2].isoformat()}，YTD）冇{_lab}紀錄，"
                        "判斷唔到邊個月最好，唔會用上年數字代替。"
                        f"（口徑：{_lab}"
                        f"{'按付款日期' if mode == 'received' else '按發票日期'}；"
                        "直接計算，唔經 AI。）")
        return _orders_answer_mode(q, tables, mode, period, today,
                                   "max", "month")
    if kind == "owes_most":
        return _customer_ranking_answer(
            q, tables, period, today, "amount",
            mode_override="outstanding")
    if kind == "rank_n":
        _kind = "count" if _has(_norm(q), ("張數", "最多單", "訂單數量")) \
            else "amount"
        return _customer_ranking_answer(q, tables, period, today, _kind,
                                        rank=_rank_n(_norm(q)))
    if kind == "overdue_orders":
        return _orders_answer_mode("逾期訂單邊啲單", tables, "overdue", period, today, "total", None)
    if kind == "last_month_received":
        return _orders_answer_mode(q, tables, "received", period, today, "total", None)
    if kind == "outstanding_total":
        return _orders_answer_mode(q, tables, "outstanding", period, today,
                                   "total", None)
    if kind == "top_customer_amount":
        return _customer_ranking_answer(q, tables, period, today, "amount")
    if kind == "collection_rate_colloquial":
        return _collection_rate_answer(q, tables, period, today)
    if kind == "chase_orders":
        _od = _orders_answer_mode(q + "邊啲單", tables, "overdue", period,
                                  today, "total", None)
        _out = _orders_answer_mode(q + "邊啲單", tables, "outstanding",
                                   period, today, "total", None)
        return "要追嘅單（逾期優先，其次全部未付）：\n" + _od + "\n" + _out
    if kind == "pending_approval":
        from approval_tools import pending_approvals as _pending
        _res = _pending(tables)
        _counts, _items = _res["counts"], _res["items"]
        _head = (f"待批准申請共 {_res['total']} 筆：申請待批准 "
                 f"{_counts['申請']} 筆、採購待批准 {_counts['採購']} 筆。")
        if not _items:
            return _head + "冇嘢等你批。"
        _lines = [_head]
        for _it in _items:
            _lines.append(
                f"- {_it['label']} {_it['ref']}"
                + ("（DEMO）" if _it.get("demo") else "")
                + (f"（{_it['who']}）" if _it.get("who") else "")
                + (f"，{_fmt('HKD', _it['amount'])}"
                   if _it.get("amount") else "")
                + f"，狀態 {_it['status']}")
        return "\n".join(_lines)
    if kind == "overdue_tasks":
        _tasks = []
        for _r in tables.get("Admin合約") or []:
            _d = _parse_date(_first(_r, ("到期日", "跟進日期", "截止日期")))
            _st = _s(_first(_r, ("流程狀態", "狀態")))
            if _d and _d < today and not _has(
                    _st, ("已完成", "已續約", "已取消", "已終止")):
                _tasks.append(("合約到期", _s(_first(
                    _r, ("合約編號", "事項/合約名稱"))), _d))
        for _r in tables.get("Procurement入貨") or []:
            _d = _parse_date(_first(_r, ("截止日期", "跟進日期",
                                         "要求交貨日期")))
            _st = _s(_first(_r, ("流程狀態", "狀態")))
            if _d and _d < today and _has(
                    _st, ("待", "等", "未", "審批中", "批核中")):
                _tasks.append(("採購跟進", _s(_first(
                    _r, ("申請編號", "項目"))), _d))
        if not _tasks:
            return ("逾期事項共 0 項。呢個係工作事項口徑，"
                    "唔包括逾期未付訂單；逾期訂單請問「逾期訂單」。")
        _lines = [f"逾期事項共 {len(_tasks)} 項："]
        for _cat, _ref, _d in sorted(_tasks, key=lambda x: x[2]):
            _lines.append(f"- {_cat} {_ref}：到期 {_d.isoformat()}，"
                          f"逾期 {(today - _d).days} 日")
        return "\n".join(_lines)
    return None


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


def _answer_query_impl(q, tables, today=None, allowed_depts=None):
    """tables: {表名: list[dict]}。答唔到/唔係數字問題回 None。"""
    today = today or date.today()
    tables = tables or {}
    _sens = sensitive_refusal(q)
    if _sens:
        return _sens
    if _is_knowledge_question(_norm(q)):
        return None  # 交知識檢索, 唔用總數/搵唔到客戶代替
    tables = _filter_test_tables(tables, q)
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
                    if tb not in ("CRM", "收款紀錄", "Sales棺材", "訂單明細")
                    and not (tb == "Sales" and "Sales棺材" in tables)]
    if _missing == ["Finance"] and _has(
            s, ("彙總", "總結", "概覽", "summary", "summarize",
                "overview")):
        _missing = []
    if entity == "supplier" and any(
            tb in tables for tb in ("Procurement入貨", "Procurement")):
        _missing = []
    if entity == "customer" and any(
            tb in tables for tb in ("CRM", "Sales", "Sales棺材")):
        _missing = []  # 有邊張表就按邊張去重計, 答案標明來源
    if _missing:
        # r8: 表未載入唔等於冇權限。allowed_depts=None (舊呼叫/測試)
        # 按已載入表推斷權限; app 傳真權限, admin 傳全部部門。
        # 缺表部門真係冇權先拒絕, 有權但未載入回 None 交檢索講冇資料。
        _depts = sorted({TABLE_DEPT.get(tb, tb) for tb in _missing})
        _allowed = (set(allowed_depts) if allowed_depts is not None
                    else {TABLE_DEPT.get(tb, tb) for tb in tables
                      if tb not in ("收款紀錄", "CRM", "訂單明細")})
        if any(d not in _allowed for d in _depts):
            return (f"你冇權限查閱呢條問題涉及嘅部門資料"
                    f"（{'、'.join(_depts)}），所以唔會提供數字或文件內容。"
                    "如需查閱，請聯絡管理員開通權限。")
        return None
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
    # 口語通用意圖: 俾錢最慢/爭最多/搞掂未/拖最耐/生意最好/
    # 支出邊度使最多/冇再買過/第二大/狀態張數
    _ck = _colloquial_kind(s)
    if _ck:
        return _colloquial_answer(_ck, q, tables, period, today)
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
            keep=lambda r: _s(r.get("狀態")) in ("待確認", "")
            and any(_s(r.get(c)) for c in ("客戶", "單號", "金額", "日期")))
        if not items:
            return "待確認收款共 0 筆，金額 HK$0.00（冇待確認紀錄）。"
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
            for _d, amt, cur, row, _lab in sorted(items, key=lambda x: -x[1]):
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
                    _sm.group(1).startswith(("邊", "哪", "今", "上", "最",
                                             "有幾", "幾多", "待批", "申請")):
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
        # 申請張數: 有申請編號/項目/供應商先算一張, 空白行唔計
        items = [it for it in items if _s(_first(
            it[3], ("申請編號", "項目", "供應商", "Supplier")))]
        if _has(s, ("待批", "待批准", "等批", "未批核", "待批核")):
            def _is_pending_proc(r):
                from approval_tools import pending_approvals as _pend
                return bool(_pend({"Procurement入貨": [r]})["items"])
            _pend_items = [it for it in items if _is_pending_proc(it[3])]
            _plines = [f"待批採購申請共 {len(_pend_items)} 張，"
                       f"申請金額合共 "
                       f"{_summarize(_pend_items, 'total', '張') if _pend_items else 'HK$0.00（0 張）'}。"]
            for _d, _a, _c, _r, _l in sorted(_pend_items, key=lambda x: -x[1]):
                _plines.append(
                    f"- {_s(_first(_r, ('申請編號', '項目')))}："
                    f"{_s(_first(_r, ('供應商', 'Supplier')))}，"
                    f"{_fmt(_c, _a)}，狀態 "
                    f"{_s(_first(_r, ('流程狀態', '老闆批核'))) or '待批核'}")
            return "\n".join(_plines)
        head = (f"{_period_label(period)}{who + ' ' if who else ''}"
                f"{'採購申請' if '申請' in s else '採購入貨'}")
        if not items:
            return (f"{head}共 0 張，申請金額合共 HK$0.00（冇紀錄）。"
                    "（口徑：按申請日期、申請金額；直接計算，唔經 AI。）")
        if group:
            return (f"{head}分組：\n{_group_answer(items, group, metric, '張')}"
                    "\n（口徑：按申請日期、申請金額；直接計算，唔經 AI。）")
        if metric in ("count", "total") or "申請" in s:
            _states = {}
            for _d, _a, _c, _r, _l in items:
                _st = _s(_first(_r, ("流程狀態", "老闆批核"))) or "待批核"
                _states[_st] = _states.get(_st, 0) + 1
            _state_txt = "、".join(f"{k} {v} 張"
                                   for k, v in sorted(_states.items()))
            return (f"{head}共 {len(items)} 張，申請金額合共 "
                    f"{_summarize(items, 'total', '張')}。"
                    f"狀態：{_state_txt}。"
                    "（口徑：按申請日期入期間、申請金額；"
                    "直接計算，唔經 AI。）")
        verb = {"avg": "平均每張", "max": "最高一張",
                "min": "最低一張"}[metric]
        return (f"{head}{verb} {_summarize(items, metric, '張')}。"
                "（口徑：按申請日期、申請金額；直接計算，唔經 AI。）")
    if entity == "supplier":
        _by_sup = {}
        for name in ("Procurement入貨", "Procurement"):
            for r in tables.get(name) or []:
                v = _s(_first(r, ("供應商", "Supplier", "供應商名稱")))
                if not v:
                    continue
                if period and name == "Procurement入貨" and not _in_period(
                        _parse_date(_first(r, ("申請日期", "日期"))), period):
                    continue
                e = _by_sup.setdefault(v, {"total": 0.0, "n": 0})
                e["total"] += _num(_first(
                    r, ("申請金額", "Invoice金額", "應付金額", "金額", "Amt")))
                e["n"] += 1
        if _has(s, ("最大", "最多", "最高", "邊間", "邊個", "排名", "最勁")):
            if not _by_sup:
                return f"{_period_label(period)}供應商：冇採購紀錄。"
            _ranked = sorted(_by_sup.items(),
                              key=lambda kv: (-kv[1]["total"], -kv[1]["n"], kv[0]))
            _top = _ranked[0][1]["total"]
            _lines = [f"{_period_label(period)}最大供應商（按採購申請金額）："]
            for _nm, _e in _ranked:
                if abs(_e["total"] - _top) > 0.005:
                    break
                _lines.append(f"- {_nm}：{_fmt('HKD', _e['total'])}"
                              f"（{_e['n']} 張採購申請）")
            _lines.append("全部供應商排名：")
            for _i, (_nm, _e) in enumerate(_ranked, 1):
                _lines.append(f"{_i}. {_nm}：{_fmt('HKD', _e['total'])}"
                              f"（{_e['n']} 張）")
            return "\n".join(_lines)
        return f"供應商共 {len(_by_sup)} 個。"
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
        # 指名合約 (藍天合約月費) 而合約表冇嗰行: 交知識檢索/兩段式揀
        # 相似文件, 唔好答「合約共 0 份」總數代替嗰份合約。
        _cm = re.match(r"([\u4e00-\u9fffA-Za-z]{2,}?)(?:合約|合同)", s)
        if _cm and _cm.group(1) not in _GENERIC_MENTION and not any(
                _cm.group(1) in _s(_first(
                    r, ("事項/合約名稱", "合約編號", "供應商", "客戶")))
                for r in rows):
            return None
        _dm = re.search(r"(\d+)\s*(?:日|天)內", s)
        _days = int(_dm.group(1)) if _dm else 30
        soon = [r for r in rows if (d := _parse_date(r.get("到期日")))
                and today <= d <= today + timedelta(days=_days)]
        expired = [r for r in rows if (d := _parse_date(r.get("到期日")))
                   and d < today]
        if _has(s, ("金額", "幾錢", "多少錢", "總額", "應付")):
            items = _generic_items(rows, None, ("應付金額", "Quotation金額"), None)
            items = [it for it in items if it[1]]
            return f"合約應付金額共 {_summarize(items, metric, '份')}。（直接計算，唔經 AI。）"
        names = "、".join(_s(_first(r, ("事項/合約名稱", "合約編號")))
                          for r in soon[:5])
        return (f"合約共 {len(rows)} 份，{_days} 日內到期 {len(soon)} 份"
                f"{'（' + names + '）' if names else ''}，"
                f"已到期 {len(expired)} 份。（由 Admin 合約表直接計算，唔經 AI。）")
    if entity == "customer":
        # 去重: 全名/簡稱/去後綴同 core 當一間, CRM+訂單合併
        _by_core, _src = {}, []
        for _tb, _cols in (("CRM", ("客戶名稱", "Customer")),
                           ("Sales", ("Customer", "客戶", "客戶名稱")),
                           ("Sales棺材", ("客戶", "Customer", "客戶名稱"))):
            if _tb not in tables:
                continue
            _src.append(_tb)
            for r in tables.get(_tb) or []:
                nm = _s(_first(r, _cols))
                if not nm:
                    continue
                if nm.upper().startswith(("TEST-", "DEMO-")) and "TEST" not in q.upper() and "DEMO" not in q.upper():
                    continue
                core = _core_name(nm)
                # 保留最長講法 (全名優先過簡稱)
                if core not in _by_core or len(nm) > len(_by_core[core]):
                    _by_core[core] = nm
        _names = sorted(_by_core.values())
        return (f"客戶總數共 {len(_names)} 間"
                + (f"：{'、'.join(_names)}" if _names else "")
                + "。\n（口徑：客戶資料同訂單紀錄合併去重，"
                "全名、簡稱同公司後綴唔同但屬同一間只計一次。）")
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
                _raw = _dept[1] if _dept[1] in (
                    "Sales", "Marketing", "Finance", "Procurement",
                    "HR", "Admin") else _dept[2]
                _dn = _raw if _raw.endswith(("部", "部門")) else _raw + "部門"
                return (f"{_dn}員工共 {len(rows)} 位。"
                        "（由 HR 表直接計算，唔經 AI。）")
        if rows:
            if group == "dept" or _has(s, ("人最多", "最多人",
                                            "邊個部門")):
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



def clean_answer_text(text):
    """面客答案清走內部講法, 保留必要口徑。"""
    if not isinstance(text, str):
        return text
    t = text
    t = re.sub(r"CRM\s*\+\s*Sales\s*\+\s*core", "客戶資料同訂單紀錄", t, flags=re.I)
    t = re.sub(r"CRM\+Sales[^，。；）)]*", "客戶資料同訂單紀錄", t, flags=re.I)
    t = t.replace("由訂單表直接計算，唔經 AI", "按訂單紀錄計算")
    t = t.replace("由訂單表直接查，唔經 AI", "按訂單紀錄查閱")
    t = t.replace("訂單表直接計算", "按訂單紀錄計算")
    t = t.replace("訂單表入面冇紀錄", "冇訂單紀錄")
    t = re.sub(r"[，；、]?直接計算[，、]?唔經 AI", "", t)
    t = re.sub(r"[，；、]?直接計算唔經 AI", "", t)
    t = re.sub(r"[，；、]?唔經 AI", "", t)
    t = re.sub(r"由(?:客戶資料同訂單表|採購表|採購出貨表|Admin 合約表|HR 入職表|HR 表|Marketing 表|Finance 報表開支欄)直接(?:計算|查)", "按相關紀錄計算", t)
    t = t.replace("（直接查表。）", "")
    t = re.sub(r"。（由[^）]*表。）$", "。", t)
    t = t.replace("。\n（。", "。")
    t = re.sub(r"（口徑：([^；）]+)；。）", r"（口徑：\1。）", t)
    t = re.sub(r"（([^）]*?)；。）", r"（\1。）", t)
    t = re.sub(r"（。", "（", t)
    t = t.replace("；）", "）").replace("，。", "。").replace("；。", "。")
    return t.strip()


def _apply_line_totals(tables):
    """訂單總額以明細合計為準 (同詳情頁一致), 表頭 Amt 只係快取。
    部分付款查詢之前用表頭 4,800、詳情用明細 3,800, 兩邊唔一致。"""
    lines = (tables or {}).get("訂單明細") or []
    if not lines:
        return tables
    try:
        from order_lines import is_blank_line, line_amount
    except Exception:
        return tables
    by_tx, by_inv = {}, {}
    for l in lines:
        if not isinstance(l, dict) or is_blank_line(l):
            continue
        amt = line_amount(l)
        tx = _s(l.get("訂單Transaction ID")) or _s(l.get("Transaction ID"))
        inv = _s(l.get("Invoice No."))
        if tx:
            by_tx[tx] = by_tx.get(tx, 0.0) + amt
        if inv:
            by_inv[inv] = by_inv.get(inv, 0.0) + amt
    if not by_tx and not by_inv:
        return tables
    out = dict(tables)
    for tname in ("Sales", "Sales棺材"):
        rows = tables.get(tname)
        if not rows:
            continue
        new_rows = []
        for r in rows:
            r2 = dict(r)
            tx = _s(r2.get("Transaction ID"))
            inv = _s(_first(r2, ("Invoice No.", "INV NO.", "單號")))
            total = by_tx.get(tx) or by_inv.get(inv)
            if total and total > 0:
                if "Amt" in r2 or tname == "Sales":
                    r2["Amt"] = f"{total:,.2f}"
                if "總額(自動)" in r2:
                    r2["總額(自動)"] = f"{total:,.2f}"
                if "總額（自動）" in r2:
                    r2["總額（自動）"] = f"{total:,.2f}"
            new_rows.append(r2)
        out[tname] = new_rows
    return out


def answer_query(q, tables, today=None, allowed_depts=None):
    return clean_answer_text(_answer_query_impl(
        q, _apply_line_totals(tables or {}), today=today,
        allowed_depts=allowed_depts))


# ---- 路二 AI 理解路徑: AI 只抽意圖, 呢度白名單驗證 + 固定規則執行 ----
# 鐵則: AI 輸出唔可信。intent/metric/group_by 白名單、日期有效、
# 客戶/部門對返真實名單 (相似/歧義澄清、不存在明講, 唔用全體頂替)、
# 任何金額欄位一律拒絕。驗證過先砌 canonical 問題交返 answer_query
# 固定規則計數, 數字永遠唔經 AI。
STRUCTURED_INTENTS = (
    "orders_total", "customer_ranking", "compare_customers",
    "single_order_max", "single_order_min", "recent_orders",
    "collection_rate", "net_cashflow", "summary", "expense_total",
    "product_sales", "staff_count", "customer_lookup",
    "slowest_payer", "longest_overdue", "dormant_customer",
    "settled_check", "status_count", "expense_category", "best_month",
    "unknown")
STRUCTURED_METRICS = (
    "invoiced", "received", "outstanding", "settled", "overdue",
    "partial", "expense", "count")
STRUCTURED_GROUP_BYS = ("month", "customer", "department", "status")
_STRUCTURED_KEYS = {"intent", "metric", "customer", "customers",
                    "product", "department", "date_from", "date_to",
                    "group_by", "limit", "rank"}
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
    "slowest_payer": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "longest_overdue": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "dormant_customer": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "settled_check": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "status_count": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
    "expense_category": ["Finance"],
    "best_month": ["Sales", "Sales棺材", "收款紀錄", "CRM"],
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
    rank = spec.get("rank")
    if rank is not None:
        if isinstance(rank, bool) or not isinstance(rank, int) \
                or not (1 <= rank <= 20):
            return None, _CLARIFY_DEGRADE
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
             "group_by": group_by, "limit": limit, "rank": rank}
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
        if clean.get("rank") and clean["rank"] >= 2:
            _w = "未付" if metric == "outstanding" else word
            return f"{rng}第{clean['rank']}大客戶{_w}係邊個"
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
    if intent == "slowest_payer":
        return f"{cust}{rng}邊個客俾錢最慢"
    if intent == "longest_overdue":
        return f"{rng}邊張單拖最耐"
    if intent == "dormant_customer":
        return "邊個客最耐冇訂單"
    if intent == "settled_check":
        return f"{cust}搞掂未"
    if intent == "status_count":
        _st = {"settled": "已付", "outstanding": "未付",
               "partial": "部分付款"}.get(metric, "已付")
        return f"{cust}{rng}狀態{_st}有幾多張"
    if intent == "expense_category":
        return f"{rng}支出邊度使最多"
    if intent == "best_month":
        return "邊個月生意最好" if metric != "received" \
            else "邊個月收入最高"
    return ""


def answer_structured_query(spec, tables, today=None, allowed_depts=None):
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
    ans = answer_query(q, tables, today=today, allowed_depts=allowed_depts)
    return ans if ans else _CLARIFY_DEGRADE


_NUMERIC_HINT = ("幾多", "幾錢", "多少", "總額", "金額", "收入", "支出",
                 "開單", "未付", "已收", "收款", "客戶", "訂單", "產品",
                 "部門", "員工", "排名", "最大", "最高", "最近", "邊個",
                 "邊間", "邊張", "邊樣", "total", "how much", "how many",
                 "revenue", "expense", "customer", "order", "sales",
                 # 口語業務講法: 規則認唔出都要真係去 AI 理解, 唔好
                 # 因為冇「幾多」呢類字就跌去文件檢索估答案
                 "合共", "一共", "總共", "搞掂", "俾錢", "爭錢", "爭我",
                 "拖數", "拖最耐", "使錢", "使最多", "生意", "買過",
                 "幫襯", "找數", "埋單", "欠錢", "狀態", "棺材",
                 "邊度使", "第二大", "第二名", "有咩訂單", "有咩單",
                 "最細", "最舊", "到期最遲", "最遲找數", "水電",
                 "銀行收費", "採購申請", "客戶總數", "總額")
_DOC_HINT = ("政策", "假期", "交圖", "展覽", "攤位", "地址", "付款方式",
             "點樣付款", "流程", "指引", "條款", "點寫", "內容係",
             "年假", "病假", "報銷", "批核人", "產品目錄", "價目表",
             "部門範圍", "部門職責", "本公司", "手冊")


def looks_like_numeric_query(q):
    """似唔似數字/業務問題 (AI 理解路徑閘; 文件題唔好入嚟燒額度)。"""
    s = _norm(q)
    if sensitive_refusal(q):
        return False
    if _is_knowledge_question(s):
        return False
    if _colloquial_kind(s):
        return True
    if _has(s, _DOC_HINT) and not _has(
            s, ("幾多", "總額", "金額", "排名", "最高", "最多")):
        return False
    return _has(s, _NUMERIC_HINT)


def salary_refusal(q, allowed_depts=None, privileged=False):
    """薪金問題任何人 (包括管理員/Finance) 都明確拒絕, 唔出數
    (app 喺 AI/檢索之前行)。allowed_depts/privileged 保留舊介面,
    唔再影響結果。"""
    if _is_salary_text(_norm(q)):
        return _SALARY_REFUSAL
    return None


def answer_query_with_ai_fallback(q, tables, today=None, extract_fn=None,
                                  on_ai_failure="clarify", allowed_depts=None):
    """路二管線: 規則先答 (毫秒/零成本); 認唔出先叫 AI 抽意圖。

    extract_fn(question)->dict|None, 預設 llm_qa.extract_query_intent
    (只送問題、零保留、一模型、短超時、冷卻)。AI 回 unknown 或問題
    唔似數字題回 None 交文件查詢; AI 失敗/驗證唔過降級澄清
    (on_ai_failure="none" 就回 None 由 app 決定)。
    """
    _sens = sensitive_refusal(q)
    if _sens:
        return _sens
    ans = answer_query(q, tables, today=today, allowed_depts=allowed_depts)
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
    ans = answer_structured_query(spec, tables, today=today, allowed_depts=allowed_depts)
    if ans is None:
        # AI 講 unknown 但問題似數字/業務題: 降級澄清, 唔好跌去
        # 文件檢索估一個數字出嚟 (答錯好過唔答)。
        return _CLARIFY_DEGRADE if on_ai_failure == "clarify" else None
    return ans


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


def answer_query_cached(q, tables, version_key, today=None, allowed_depts=None):
    """answer_query 快取版。version_key 必須能代表 tables 內容版本
    (例如 tuple(sorted(表版本.items())) + 範圍); 版本唔同就重計。"""
    today = today or date.today()
    key = (_norm(q), version_key, today.isoformat(), tuple(sorted(allowed_depts)) if allowed_depts is not None else None)
    with _AGG_CACHE_LOCK:
        if key in _AGG_CACHE:
            _AGG_CACHE.move_to_end(key)
            _AGG_CACHE_STATS["hit"] += 1
            return _AGG_CACHE[key]
        _AGG_CACHE_STATS["miss"] += 1
    ans = answer_query(q, tables, today=today, allowed_depts=allowed_depts)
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
