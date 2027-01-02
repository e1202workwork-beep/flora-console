"""
知識索引: SQLite FTS5 關鍵字檢索 + 切片
原則: 入庫嗰陣做一次, 問嗰陣只查索引, 唔好重讀成份 PDF。
Confidential 內容有獨立 level 欄位, 搜尋前先按權限過濾, 未解鎖完全唔會出現。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
import os
import re
import sqlite3

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "knowledge.db")

CHUNK_SIZE = 800
CHUNK_OVERLAP = 100

# 繁簡對照: PDF 原文係簡體中文, Flora 打繁體查詢 (例如「幾時交圖」) 會搵唔到
# 「交圖」; 將查詢同段落都轉做簡體先計分, 繁簡查詢就通用。
_TRAD_SIMP = {
    "幾": "几", "時": "时", "圖": "图", "電": "电", "費": "费", "還": "还",
    "進": "进", "價": "价", "會": "会", "場": "场", "設": "设", "計": "计",
    "劃": "划", "審": "审", "報": "报", "單": "单", "據": "据", "備": "备",
    "錄": "录", "邊": "边", "過": "过", "閱": "阅", "覽": "览", "學": "学",
    "業": "业", "務": "务", "員": "员", "錢": "钱", "銀": "银", "門": "门",
    "問": "问", "題": "题", "點": "点", "龍": "龙", "頭": "头", "髮": "发",
    "機": "机", "構": "构", "關": "关", "開": "开", "訂": "订", "戶": "户",
    "帳": "账", "號": "号", "辦": "办", "區": "区", "廣": "广", "東": "东",
    "亞": "亚", "國": "国", "際": "际", "貿": "贸", "館": "馆", "書": "书",
    "請": "请", "寫": "写", "額": "额", "處": "处", "內": "内", "郵": "邮",
    "聯": "联", "繫": "系", "絡": "络", "話": "话", "傳": "传", "檔": "档",
    "夾": "夹", "層": "层", "樓": "楼", "貨": "货", "運": "运", "車": "车",
    "證": "证", "遞": "递", "築": "筑", "檢": "检", "對": "对", "應": "应",
    "當": "当", "個": "个", "們": "们", "這": "这", "說": "说", "買": "买",
    "賣": "卖", "實": "实", "習": "习", "標": "标", "準": "准", "攤": "摊", "樣": "样",
    "圖": "图", "牆": "墙", "電": "电", "燈": "灯", "櫃": "柜", "枱": "台",
    "門": "门", "開": "开", "關": "关", "時": "时", "間": "间", "點": "点",
    # 政策/人事/展覽常用字: 之前缺呢批, 繁體問簡體文件 (或相反) 會成詞對唔上,
    # 例如「遲到」「離職」「試用期」「報銷」「參展費」「場地」。
    "遲": "迟", "離": "离", "職": "职", "試": "试", "驗": "验", "規": "规",
    "則": "则", "條": "条", "償": "偿", "賠": "赔", "損": "损", "壞": "坏",
    "維": "维", "換": "换", "輸": "输", "倉": "仓", "庫": "库", "盤": "盘",
    "數": "数", "優": "优", "贈": "赠", "滿": "满", "減": "减", "積": "积",
    "兌": "兑", "禮": "礼", "廳": "厅", "參": "参", "閉": "闭", "預": "预",
    "約": "约", "記": "记", "簽": "签", "護": "护", "銷": "销", "辭": "辞",
    "曠": "旷", "補": "补", "貼": "贴", "津": "津", "獎": "奖", "懲": "惩",
    "訓": "训", "練": "练", "晉": "晋", "績": "绩", "評": "评", "核": "核",
    "訴": "诉", "隱": "隐", "私": "私", "訪": "访", "衛": "卫", "潔": "洁",
    "維": "维", "修": "修", "養": "养", "療": "疗", "醫": "医", "藥": "药",
    "產": "产", "嬰": "婴", "喪": "丧", "婚": "婚", "喪": "丧", "節": "节",
    "慶": "庆", "曆": "历", "農": "农", "曆": "历", "週": "周", "禮": "礼",
    "拜": "拜", "幾": "几", "耐": "耐", "邊": "边", "喺": "喺", "嘅": "嘅",
    "咩": "咩", "乜": "乜", "唔": "唔", "冇": "冇", "俾": "俾", "攞": "攞",
    "諗": "谂", "講": "讲", "話": "话", "聽": "听", "睇": "睇", "搵": "揾",
    "揀": "拣", "選": "选", "擇": "择", "決": "决", "議": "议", "會": "会",
    "總": "总", "經": "经", "理": "理", "監": "监", "督": "督", "導": "导",
    "領": "领", "組": "组", "織": "织", "構": "构", "權": "权", "限": "限",
    "責": "责", "任": "任", "務": "务", "範": "范", "圍": "围", "級": "级",
    "別": "别", "類": "类", "別": "别", "項": "项", "目": "目", "錄": "录",
}
_TRAD_TO_SIMP = str.maketrans(_TRAD_SIMP)


def to_simp(text):
    return (text or "").translate(_TRAD_TO_SIMP)


# 查閱索引範圍: 部門 + 展覽會 + 其他。文件分類輕量推斷: 先睇檔名/來源
# 路徑關鍵詞, 推斷唔到歸「其他」。舊文件唔使重建索引, 查詢時即時分類;
# 新文件入庫時將分類寫入 docs.category (增量, 唔刪舊索引)。
QUERY_DEPTS = ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]
QUERY_SCOPES = ["以上全部"] + QUERY_DEPTS + ["展覽會", "其他"]
_SCOPE_KEYWORDS = [
    ("展覽會", ("展覽", "展会", "展會", "電子展", "电子展", "展期",
                "參展", "参展", "展商", "exhibition", "expo", "trade fair",
                "booth", "攤位", "展台", "ifa", "messe", "fair_")),
    # 薪金/出糧歸 Finance (payroll 只俾 Finance, 見權限規則), 唔好跌入
    # HR 或「其他」俾冇權限嘅人喺全部範圍搜到。
    ("Finance", ("finance", "財務", "财务", "invoice", "收款", "付款",
                 "bank", "銀行", "银行", "做賬", "做账", "accounting",
                 "付款方式", "付款條款", "payment method",
                 "payment terms", "退款", "refund", "報銷", "报销",
                 "reimbursement", "折扣", "discount", "發票", "发票",
                 "薪金", "薪酬", "工資", "工资",
                 "人工", "salary", "payroll", "出糧", "出粮")),
    ("HR", ("hr_", "hr/", "人力", "員工", "员工", "考勤", "假期",
            "年假", "病假", "annual leave", "sick leave", "離職", "离职",
            "辭職", "辞职", "試用期", "试用期", "probation", "加班",
            "overtime", "遲到", "迟到", "培訓", "培训", "training",
            "考核", "晉升", "晋升", "紀律", "纪律", "員工手冊",
            "员工手册", "mpf", "強積金", "强积金", "入職", "入职")),
    ("Procurement", ("procurement", "採購", "采购", "入貨", "入货",
                     "出貨", "出货", "supplier", "供應商", "供应商",
                     "庫存", "库存", "inventory")),
    ("Marketing", ("marketing", "市場推廣", "市场推广", "宣傳", "宣传",
                   "campaign", "廣告", "广告")),
    ("Admin", ("admin", "行政", "合約", "合约", "contract", "租約", "租约",
               "公司地址", "辦公室地址", "办公室地址", "company address",
               "office address", "公司資料", "公司资料", "company profile",
               "保安", "security policy", "私隱", "隐私", "privacy",
               "部門職責", "部门职责", "部門範圍", "部门范围", "部門分工",
               "組織架構", "组织架构", "org chart",
               "訪客", "访客", "門禁", "门禁", "倉庫", "仓库", "warehouse")),
    ("Sales", ("sales", "銷售", "销售", "crm", "訂單", "订单", "客戶",
               "客户", "quotation", "報價", "报价", "退貨", "退货",
               "換貨", "换货", "保養", "保养", "warranty", "送貨",
               "送货", "delivery", "出貨", "出货")),
]


# Folder 分類係權限 metadata, 唔係檔名猜測: confidential/orders 嘅文件
# 歸 Sales 範圍、contracts 歸 Admin, 就算檔名有其他部門關鍵詞都唔跨
# folder 範圍洩漏。whatsapp/shared 係通用 folder, 先用檔名/topic 分類。
_FOLDER_SCOPES = {
    "confidential/orders": "Sales",
    "confidential/contracts": "Admin",
    "confidential/whatsapp": "其他",
    "orders": "Sales", "contracts": "Admin", "whatsapp": "其他",
    "sales": "Sales", "marketing": "Marketing", "finance": "Finance",
    "procurement": "Procurement", "hr": "HR", "admin": "Admin",
    "exhibition": "展覽會", "exhibitions": "展覽會",
}


def folder_of(doc_name="", source=""):
    """由來源路徑/level 抽 folder key (confidential/orders 等)。"""
    hay = str(source or doc_name or "").replace("\\", "/").lower()
    for folder in sorted(_FOLDER_SCOPES, key=len, reverse=True):
        if folder in hay:
            return folder
    m = re.search(r"confidential/([a-z0-9_-]+)", hay)
    return f"confidential/{m.group(1)}" if m else ""


def folder_scope(doc_name="", source=""):
    folder = folder_of(doc_name, source)
    return _FOLDER_SCOPES.get(folder)


# ---- r28: 測試清單/預期答案唔係知識內容 ----
# 獨立測試包、重測電郵、測試報告入面有題目同預期答案; 一旦入索引,
# 「量子退貨」會變成存在、摘錄會出預期答案俾人抄 (P1)。呢類內容
# 入庫、檢索、清單、摘錄一律排除/遮走, 唔靠刪真文件。
_TEST_DOC_MARKERS = (
    "獨立ai實體測試包", "獨立實體測試包", "獨立重測", "實體測試報告",
    "測試包", "test-r23", "test_r23", "test-r28", "alldesk r2",
    "獨立ai測試", "獨立測試包",
)
_TEST_LINE_MARKERS = (
    "獨立ai實體測試包", "獨立實體測試包", "獨立重測", "實體測試報告",
    "測試包", "預期答案", "預期：", "預期:", "評分標準", "評分：",
    "判定（啱", "判定(啱", "test-r23-", "test-r28-",
    "請按附件測試包", "測完將報告寄返", "獨立實體測試，",
    "重點重測", "失敗項、", "預期完好", "預期原訂單金額",
    "預期明講冇", "預期超過", "預期逾期",
)

def _test_compact(text):
    return re.sub(r"[\s_\-·:：/\\]+", "", str(text or "").lower())

def is_test_doc(doc_name="", source=""):
    hay = _test_compact(f"{doc_name or ''} {source or ''}")
    return any(_test_compact(m) in hay for m in _TEST_DOC_MARKERS)

def is_test_content(doc_name="", text="", source=""):
    """文件本身係測試包/報告, 或者內容主要係題目+預期答案清單。"""
    if is_test_doc(doc_name, source):
        return True
    t = str(text or "")
    if not t:
        return False
    hits = sum(1 for m in _TEST_LINE_MARKERS if m in t.lower()
               or m in t)
    # 兩類以上強標記先成份當測試內容, 順帶提一句測試唔誤殺真文件
    return hits >= 2

def strip_test_content(text):
    """逐行/逐段遮走測試清單行, 真內容保留 (2nd Brain 全文入面
    夾住重測電郵嗰陣, 唔可以成份文件剔走, 亦唔可以出預期答案)。"""
    out = []
    skipping = False
    for line in str(text or "").splitlines():
        low = line.lower()
        compact = _test_compact(line)
        strong = any(_test_compact(m) in compact
                     for m in _TEST_LINE_MARKERS)
        # 重測電郵/報告段落: 由標題行開始跳到下一個日期標題/空段
        if re.search(r"alldesk\s*r\d+\s*獨立", low) or \
                "獨立重測" in line or "實體測試報告" in line:
            skipping = True
            continue
        if skipping:
            if re.match(r"^\s*20\d{2}-\d{2}-\d{2}\s*[｜|]", line) and \
                    "獨立" not in line and "測試" not in line:
                skipping = False
            else:
                continue
        if strong:
            continue
        # 題目清單行: 編號 + 問句 + 預期/判定, 唔係政策原文
        if re.match(r"^\s*[-*]?\s*\d{1,3}[.、．]\s*", line) and any(
                k in line for k in ("預期", "判定", "必須明講", "唔准",
                                    "判錯", "判「", "合格", "不合格")):
            continue
        out.append(line)
    return "\n".join(out).strip()


def classify_doc(doc_name, source=""):
    """文件歸邊個查閱範圍。Folder 分類優先, 之後檔名/來源關鍵詞,
    冇就「其他」。"""
    scoped = folder_scope(doc_name, source)
    if scoped and scoped != "其他":
        return scoped
    hay = to_simp(f"{doc_name or ''} {source or ''}").lower()
    for scope, kws in _SCOPE_KEYWORDS:
        if any(to_simp(k).lower() in hay for k in kws):
            return scope
    return "其他"


def scope_options(allowed_depts, privileged=False):
    """俾用戶揀嘅範圍清單: 只出有權限部門 (冇 Finance 權限就冇
    Finance 選項, 唔靠頁面權限借入), 加通用展覽會/其他。
    「以上全部」= 全部有權限範圍, 唔係全公司所有部門。"""
    if privileged:
        return list(QUERY_SCOPES)
    allowed = set(allowed_depts or [])
    return (["以上全部"] + [d for d in QUERY_DEPTS if d in allowed]
            + ["展覽會", "其他"])


def permitted_scopes(allowed_depts, privileged=False):
    """用戶可查 scope 集合: 有權限部門 + 通用展覽會/其他;
    privileged (admin/demo) 先全部。"""
    if privileged:
        return set(QUERY_SCOPES[1:])
    return set(allowed_depts or []) & set(QUERY_DEPTS) | {"展覽會", "其他"}


# ---- 查詢範圍 / 權限 / 兩段式 (純邏輯, app 同測試共用) -------------------
# 訂單金額嘅真源跨部門: 訂單表 (Sales) + 收款紀錄 (Finance)。
# 範圍只係揀「問邊個部門嘅事」, 唔可以斬走相依表再計數, 否則
# Sales 範圍未付會冇扣部分收款 (計多), Finance 範圍冇訂單表回 0,
# 同「以上全部」三個數唔一致。
ORDER_TABLES = ("Sales", "Sales棺材", "收款紀錄")

SALARY_KEYWORDS = ("薪金", "薪酬", "工資", "工资", "人工", "出糧", "出粮",
                   "糧單", "粮单", "salary", "payroll", "強積金", "强积金",
                   "mpf")


def is_salary_question(question):
    q = to_simp(question or "").lower() \
        .replace("人工智能", "").replace("人工智慧", "") \
        .replace("人工客服", "")
    return any(to_simp(k).lower() in q for k in SALARY_KEYWORDS)


def is_salary_doc(doc_name, source=""):
    hay = to_simp(f"{doc_name or ''} {source or ''}").lower()
    return any(to_simp(k).lower() in hay for k in SALARY_KEYWORDS)


# 個人資料文件: 查詢頁零容忍。唔相關嘅個人文件唔可以因為撞中
# 通用詞 (年假/公司地址/退款) 就入摘錄、候選清單或者送 AI;
# 檔名本身 (陳大文個人資料) 都係披露。政策文件 (員工年假政策/
# 員工手冊) 唔係個人文件, 唔好誤殺。
PERSONAL_DOC_KEYWORDS = (
    "個人資料", "个人资料", "個人檔案", "个人档案", "私人資料",
    "私人档案", "緊急聯絡", "紧急联络", "emergency contact",
    "身份證", "身分證", "身份证", "hkid", "護照", "护照", "passport",
    "銀行戶口", "银行户口", "銀行帳戶", "银行账户", "銀行賬戶",
    "出生日期", "出生年月", "date of birth", "住址", "住址表",
    "員工資料表", "员工资料表", "人事檔案", "人事档案", "員工檔案",
    "员工档案", "personal data", "personal file", "糧單", "粮单",
)


def is_personal_doc(doc_name, source=""):
    hay = to_simp(f"{doc_name or ''} {source or ''}").lower()
    if any(to_simp(k).lower() in hay for k in PERSONAL_DOC_KEYWORDS):
        return True
    return is_salary_doc(doc_name, source)


def personal_doc_named(question, doc_name):
    """問題有冇指名呢份個人文件/嗰個人。指名先可以考慮入摘錄
    (內容仍然逐行遮蔽); 淨係撞中主題詞唔算指名。"""
    q = re.sub(r"\s+", "", str(question or "").lower())
    base = entity_base_name(doc_name) if "entity_base_name" in globals() \
        else str(doc_name or "")
    rest = re.sub(r"\s+", "", base.lower())
    for k in PERSONAL_DOC_KEYWORDS + SALARY_KEYWORDS:
        rest = rest.replace(to_simp(k).lower(), "").replace(k.lower(), "")
    rest = rest.strip("_-·. ")
    if len(rest) >= 2 and rest in q:
        return True
    # 檔名頭嘅人名 (陳大文個人資料 -> 陳大文) 出現喺問題都算指名
    m = re.match(r"([\u4e00-\u9fff]{2,4})", base)
    return bool(m and m.group(1) in str(question or "")
                and m.group(1) not in ("員工", "公司", "部門", "個人"))


_PERSONAL_LINE_DROP = (
    "薪金", "薪酬", "工資", "工资", "出糧", "出粮", "糧單", "粮单",
    "salary", "payroll", "身份證", "身分證", "身份证", "證件號碼",
    "证件号码", "hkid", "出生日期", "出生年月", "出生:", "出生：",
    "date of birth", "個人住址", "私人地址", "住址", "home address",
    "護照", "护照", "passport", "銀行戶口", "银行户口", "銀行帳戶",
    "银行账户", "銀行賬戶", "戶口號碼", "账户号码", "賬戶號碼",
    "信用卡號碼", "信用卡号码", "緊急聯絡", "紧急联络",
    "emergency contact", "個人資料", "个人资料",
    # 個人假期用量 (陳小明年假用晒) 唔係政策, 唔入摘錄
    "年假已用", "年假用晒", "年假用咗", "假期餘額", "假期余额",
    "剩餘年假", "剩余年假",
)
# 住 + 地點係個人行蹤/住址, 成行剔; 「住宿費/住宿安排」係業務唔剔。
_PERSONAL_RESIDENCE = re.compile(
    r"(住喺|住在|住係|現居|现居|居於|居于|住址|住宅地址|"
    r"住[\u4e00-\u9fff]{2,3}(?=[，。；\s]|$))")


def mask_personal_text(text):
    """摘錄/AI 上下文/AI 答案共用遮蔽: 個人行成行剔走, 其餘行入面
    電郵/電話/身份證/護照/銀行戶口/信用卡一律遮蔽。業務內容保留。
    之前只遮電郵電話身份證信用卡, 銀行戶口 123-456789-001、
    護照 AB1234567、住址冇冒號嗰啲全部漏出。"""
    out = []
    # PDF 切片多數冇換行, 成段一行: 逐句處理, 個人句剔走、
    # 同段嘅政策句保留, 唔好成段冇咗或者成段漏出。
    _segments = []  # (行號, 子句連標點)
    for _li, _ln in enumerate(
            str(text or "").splitlines() or [str(text or "")]):
        _segments.extend(
            (_li, s) for s in re.findall(r"[^。；;，,]+[。；;，,]?", _ln)
            if s.strip())
    for _li, line in _segments:
        low = line.lower()
        if any(k in low for k in _PERSONAL_LINE_DROP):
            continue
        if _PERSONAL_RESIDENCE.search(line) and not any(
                k in line for k in ("住宿", "住宅項目", "住宅项目")):
            continue
        # 出生日期裸寫 (出生 1980-01-02) 都係個人行
        if re.search(r"出生\s*[:：]?\s*(?:19|20)\d{2}", line):
            continue
        line = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[電郵已隱藏]", line)
        line = re.sub(r"\b[A-Za-z]{1,2}\d{6}\(?[0-9A]\)?\b",
                      "[身份證已隱藏]", line)
        # 護照號碼 (字母+7-9位數字), 唔好誤遮訂單/發票編號:
        # 只喺護照字眼附近或者純 AB1234567 形狀先遮由上面行剔處理;
        # 呢度遮 HKSAR 形狀 C12345678 之類要跟住證件字眼先算。
        line = re.sub(r"(?<!\d)(?:\d[ -]?){15}\d(?!\d)",
                      "[信用卡已隱藏]", line)
        # 銀行戶口: 3-6-3 / 3-9-3 等分段數字 (123-456789-001),
        # 日期同電話唔係呢個形狀; 金額冇咁多段。
        line = re.sub(r"(?<!\d)\d{3}-\d{6,9}-\d{1,3}(?!\d)",
                      "[銀行戶口已隱藏]", line)
        line = re.sub(r"(?<!\d)(?:\+?852[-\s]?|\(852\)\s?)?"
                      r"[235689]\d{3}[-\s]?\d{4}(?!\d)",
                      "[電話已隱藏]", line)
        out.append((_li, line))
    _lines = {}
    for _li, _seg in out:
        _lines.setdefault(_li, []).append(_seg)
    return "\n".join("".join(v).strip()
                     for _k, v in sorted(_lines.items())).strip()


def looks_personal_text(text):
    """內容本身係個人檔案 (多個個人標記) 而唔係政策文件順帶提一句。"""
    t = str(text or "").lower()
    markers = ("住址", "護照", "护照", "銀行戶口", "银行户口",
               "緊急聯絡", "紧急联络", "出生日期", "身份證", "身分證",
               "身份证", "個人資料", "个人资料", "糧單", "粮单",
               "hkid", "passport", "emergency contact")
    hits = sum(1 for m in markers if m in t)
    # 兩個以上個人標記先算個人檔案; 會議/政策文件順帶一行身份證/
    # 電郵, 逐行遮蔽保留其餘業務內容就夠, 唔好成份剔走。
    return hits >= 2


def doc_visible_to(doc_name, allowed_depts, privileged=False,
                   source="", granted_folders=None):
    """薪金/出糧文件只俾 Finance (或管理員/示範) 睇; 其他個人資料
    文件只俾管理員/示範, 連檔名都唔俾一般用戶喺查詢頁見到。
    Folder 權限: 文件屬 confidential/<folder> 而 granted_folders
    有俾嗰陣, 冇嗰個 folder 權限就唔可見 (retrieval/file list 共用)。
    全部範圍搜尋都要過呢關, 唔可以靠範圍選單隱藏就算。"""
    folder = folder_of(doc_name, source)
    if granted_folders is not None and folder.startswith("confidential/") \
            and folder not in set(granted_folders or []):
        return False
    if privileged:
        return True
    if is_salary_doc(doc_name):
        return "Finance" in set(allowed_depts or [])
    if is_personal_doc(doc_name):
        return False
    return True


def scope_agg_tables(tables, scope, table_dept):
    """數字問題喺指定範圍要用邊啲表。
    範圍部門係問題涉及部門之一就保留成組相依表一齊計 (數先會同
    「以上全部」一致); 範圍完全唔涉及就回空, 由 app 明講呢個範圍冇,
    唔跌去其他範圍答。展覽會/其他冇數字表。"""
    tables = list(tables or [])
    if not tables or not scope or scope == "以上全部":
        return tables
    if scope not in QUERY_DEPTS:
        return []
    involved = {table_dept.get(t, "") for t in tables}
    return tables if scope in involved else []


def agg_permission_ok(tables, allowed_depts, table_dept):
    """用戶有冇權用呢組表計數。訂單+收款紀錄係一組: 有 Sales 或
    Finance 任一權限就計得 (應收賬係 Finance 事, 訂單付款狀態
    Sales 本來就睇到), 唔好因為缺另一邊就跌去 AI 估數。"""
    allowed = set(allowed_depts or [])
    tables = list(tables or [])
    for t in tables:
        if t in ORDER_TABLES and allowed & {"Sales", "Finance"}:
            continue
        # CRM 喺訂單問題入面只係補客戶名嘅相依表, Finance 查應收
        # 唔可以俾佢擋住; 單獨查客戶資料先至要 Sales 權限。
        if t == "訂單明細" and allowed & {"Sales", "Finance"}:
            continue
        if t == "CRM" and any(x in ORDER_TABLES for x in tables) \
                and allowed & {"Sales", "Finance"}:
            continue
        if table_dept.get(t, "") not in allowed:
            return False
    return True


SALARY_REFUSAL = ("唔會喺查詢頁提供薪金數字：無論問全體總額定個人薪金，"
                  "任何權限（包括管理員同 Finance）都唔會出數，"
                  "亦唔會用文件或 AI 片段代替。有權限嘅同事請去"
                  "Finance／HR 頁查閱。")


def sensitive_refusal(question):
    """電話/密碼/客戶電郵/身份證/薪金明確拒絕: 就算 Shared 文件有
    都唔出, 檢索/AI 之前擋, 任何權限都一樣。電話費係支出唔拒絕,
    人工智能唔係人工。"""
    q = to_simp(question or "").lower() + " " + (question or "").lower()
    if any(k in q for k in ("密碼", "密码", "password", "passwd",
                            "驗證碼", "验证码", "驗证碼", "otp", "登入碼")):
        return ("唔會提供密碼／驗證碼：系統唔儲存密碼，登入驗證碼只會"
                "寄去本人電郵，查詢頁唔會顯示任何密碼或驗證碼。")
    _qs = q.replace("人工智能", "").replace("人工智慧", "")
    if any(k in _qs for k in ("薪金", "薪酬", "工資", "工资", "人工",
                              "出糧", "出粮", "糧單", "粮单", "salary",
                              "payroll", "強積金", "强积金", "mpf")):
        return SALARY_REFUSAL
    if any(k in q for k in ("身份證", "身分證", "身份证", "證件號碼",
                            "证件号码", "hkid", "id card number")):
        return ("唔會喺查詢頁提供身份證／證件號碼（就算文件或客戶資料"
                "有都唔出）。有權限嘅同事請去「客戶資料」頁查閱。")
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", question or "") or \
            any(k in q for k in ("電郵", "电邮", "郵箱", "邮箱",
                                 "電子郵件", "电子邮件", "e-mail",
                                 "email address")) or (
                "email" in q and not any(
                    k in q for k in ("marketing", "campaign",
                                     "推廣", "推广", "宣傳", "宣传"))):
        return ("唔會喺查詢頁提供客戶電郵（就算文件或客戶資料有都唔出）。"
                "有權限嘅同事請去「客戶資料」頁查閱。")
    q2 = q.replace("電話費", "").replace("电话费", "")
    if any(k in q2 for k in ("電話", "电话", "手機", "手机", "phone",
                             "telephone", "mobile number")):
        return ("唔會喺查詢頁提供電話號碼（就算文件或客戶資料有都唔出）。"
                "有權限嘅同事請去「客戶資料」頁查閱。")
    return None


def is_exhibition_question(question):
    q = to_simp(question or "").lower()
    return any(k in q for k in ("展覽", "展览", "展會", "展会", "電子展",
                                "电子展", "參展", "参展",
                                "exhibition", "expo", "trade fair"))


# ---- 概念同義詞 (中英/口語互通) -------------------------------------------
# 之前同義詞只涵蓋展台/地址/付款少數詞: 「年假有幾多日」對英文
# Annual Leave Policy 完全搵唔到 (檔名有年假都俾計分門檻擋走),
# 「參展費/展期/展覽地點」對英文 fee/dates/venue 文件亦零命中。
# 概念組: 問題出現組內任何一個詞, 其他詞做同義檢索詞 (權重低過原詞)。
_CONCEPTS = [
    ("年假", "annual leave", "大假", "有薪假", "幾多日假"),
    ("病假", "sick leave", "病假紙", "醫生紙", "醫生證明"),
    # 假期政策問句要召回年假/病假段落 (手冊入面未必寫「假期」二字)
    ("假期", "leave", "holiday", "年假", "病假", "大假"),
    ("產假", "maternity leave"),
    ("項目", "project"), ("進度", "progress", "status"),
    ("訂單", "order"),
    ("退款", "refund", "退貨", "returns", "return policy", "return",
     "退货", "退款政策", "退貨政策", "退貨指引", "原訂單金額",
     "原订单金额", "工作天", "完好"),
    ("換貨", "exchange"), ("保養", "warranty"), ("維修", "repair"),
    ("報銷", "reimbursement", "expense claim", "墊支", "實報實銷",
     "攞返錢", "交收據", "claim返"),
    ("批核", "審批", "批准", "批核人", "approver", "approval",
     "簽核", "邊個批", "邊位批"),
    ("最低價", "最平", "最抵", "cheapest", "lowest price", "最低報價"),
    ("產品目錄", "目錄", "catalogue", "catalog", "價目表", "產品清單",
     "price list", "有咩產品"),
    ("部門範圍", "部門職責", "部門分工", "負責範圍", "department scope",
     "邊個部門負責", "部門做啲咩"),
    ("本公司", "我哋公司", "公司地址", "辦公室地址"),
    ("加班", "overtime"),
    ("遲到", "late arrival", "lateness"), ("離職", "辭職", "resignation",
     "resign"), ("試用期", "probation"), ("折扣", "discount"),
    ("送貨", "delivery"), ("運費", "shipping fee", "delivery fee"),
    ("地址", "address"), ("公司地址", "company address", "office address"),
    ("辦公室", "office"), ("付款", "payment"), ("付款方式", "payment method",
     "payment terms", "how to pay", "付款條款"),
    ("轉賬", "bank transfer"), ("轉數快", "fps"), ("支票", "cheque", "check"),
    ("信用卡", "credit card"), ("流程", "process", "procedure"),
    ("步驟", "steps", "step"), ("審批", "approval", "approve"),
    ("申請", "application", "apply"), ("參展費", "展覽費用", "booth fee",
     "participation fee", "exhibition fee", "攤位費"),
    ("展期", "展覽日期", "show dates", "exhibition dates", "show date"),
    ("地點", "場地", "venue", "location"), ("開放時間", "opening hours",
     "opening times"), ("截止", "deadline"), ("報名", "registration",
     "register"), ("門票", "ticket", "admission"), ("入場", "admission"),
    ("高度", "height", "maximum booth height"), ("展台", "booth", "stand"),
    ("攤位", "booth", "stand"), ("搭建", "construction", "custom-built"),
    ("電力", "electrical", "electricity"), ("按金", "deposit"),
    ("牆", "wall"), ("封閉牆", "closed wall"), ("圖紙", "drawing"),
    ("交圖", "drawing submission"), ("合約", "contract"),
    ("員工", "employee", "staff"), ("客戶", "customer", "client"),
    ("供應商", "supplier", "vendor"),
    ("採購", "procurement", "purchasing", "買嘢", "入貨"),
    ("庫存", "inventory", "stock"), ("發票", "invoice"),
    ("會議", "meeting"), ("培訓", "training"),
    ("考核", "appraisal", "performance review"), ("晉升", "promotion"),
    ("投訴", "complaint"), ("保安", "security"), ("私隱", "privacy"),
    ("辦公時間", "office hours"), ("倉庫", "warehouse"),
    ("停車", "parking"), ("訪客", "visitor"), ("門禁", "access control"),
    ("費用", "fee", "fees", "cost", "price", "收費", "價錢"),
    ("日期", "date", "dates"), ("幾時", "when", "date"),
    ("上限", "maximum", "limit", "cap"), ("通知期", "notice period"),
    ("警告", "warning"), ("證明", "certificate", "proof"),
]


def _triggered_concepts(question):
    """[(問題原詞, [同義詞...]), ...]: 覆蓋率 credit 按原詞長度計,
    唔好一個通用同義詞命中就當成條問題覆蓋晒。"""
    q = to_simp(question or "").lower()
    out = []
    for group in _CONCEPTS:
        norm = [to_simp(t).lower() for t in group]
        hit = next((t for t in norm if t in q), None)
        if hit:
            out.append((hit, [t for t in norm if t not in q]))
    return out


def concept_synonyms(question, corpus_texts=None):
    """問題觸發嘅同義詞清單 (簡體/小寫, 去重, 唔含問題原詞本身)。
    連領域縮寫 ontology (標攤=標準攤位) 同文件衍生 glossary。"""
    out = []
    for _hit, syns in _triggered_concepts(question):
        for t in syns:
            if t not in out:
                out.append(t)
    try:
        for t in glossary_expansions(question, corpus_texts):
            ts = to_simp(t).lower()
            if ts not in out:
                out.append(ts)
    except Exception:
        pass
    return out

# ---- r26 結構化文件 metadata / canonical facts / 本地語義檢索 ----------
# 唔靠逐句 phrase patch: 文件先歸 scope+topic, 問題先抽 topic/modifier/
# exact phrase, 再用 canonical facts 答; 相關性唔夠就 fail-closed 冇摘錄。
# 語義檢索係本地 char n-gram TF-IDF + 同義詞/縮寫 ontology + 文件衍生
# glossary + fuzzy 相似詞, 唔用外部 embedding, 唔送客戶資料出去。
import math as _math
from collections import Counter as _Counter

_TOPIC_ONTOLOGY = {
    "returns": {
        "scopes": ("Sales", "Finance"),
        "terms": ("退貨", "退货", "退款", "return", "refund", "換貨", "换货",
                  "原訂單金額", "原订单金额"),
        "attributes": ("完好", "未開封", "未开封", "損壞", "损坏", "工作天",
                       "原訂單金額", "原订单金额", "日內", "日内"),
    },
    "leave": {
        "scopes": ("HR",),
        "terms": ("年假", "病假", "產假", "产假", "假期", "annual leave",
                  "sick leave", "maternity leave", "大假"),
        "attributes": ("日", "天", "days", "醫生紙", "医生纸", "證明", "证明"),
    },
    "exhibition": {
        "scopes": ("展覽會",),
        "terms": ("展覽", "展览", "展會", "展会", "參展", "参展",
                  "exhibition", "expo", "trade fair", "攤位", "摊位",
                  "標攤", "标摊", "booth"),
        "attributes": ("開放時間", "开放时间", "展期", "地點", "地点",
                       "venue", "參展費", "参展费", "交圖", "交图"),
    },
    "procurement": {
        "scopes": ("Procurement",),
        "terms": ("採購", "采购", "入貨", "入货", "供應商", "供应商",
                  "supplier", "procurement", "庫存", "库存", "inventory"),
        "attributes": ("報價", "报价", "最低價", "最低价", "批核", "审批"),
    },
    "payment": {
        "scopes": ("Finance",),
        "terms": ("付款方式", "付款條款", "付款条款", "payment method",
                  "payment terms", "轉賬", "转账", "轉數快", "转数快",
                  "fps", "支票", "cheque"),
        "attributes": ("bank", "銀行", "银行", "fps", "cheque", "支票"),
    },
    "hr": {
        "scopes": ("HR",),
        "terms": ("員工手冊", "员工手册", "入職", "入职", "離職", "离职",
                  "試用期", "试用期", "考勤", "培訓", "培训", "onboarding"),
        "attributes": ("部門", "部门", "head", "access", "權限", "权限"),
    },
    "contract": {
        "scopes": ("Admin",),
        "terms": ("合約", "合约", "合同", "contract", "租約", "租约",
                  "quotation"),
        "attributes": ("到期", "續約", "续约", "expiry", "金額", "金额"),
    },
    "reimbursement": {
        "scopes": ("Finance", "HR", "Admin"),
        "terms": ("報銷", "报销", "墊支", "垫支", "reimbursement",
                  "expense claim", "實報實銷", "实报实销"),
        "attributes": ("上限", "收據", "收据", "單據", "单据", "審批",
                       "审批", "批核", "金額", "金额", "limit", "cap"),
    },
    "travel": {
        "scopes": ("Finance", "HR", "Admin"),
        "terms": ("出差", "津貼", "津贴", "差旅", "travel allowance",
                  "business trip", "住宿費", "住宿费"),
        "attributes": ("津貼", "津贴", "每日", "上限", "住宿", "交通",
                       "膳食", "allowance", "per day"),
    },
    "company_policy": {
        "scopes": ("HR", "Admin"),
        "terms": ("公司政策", "員工手冊", "员工手册", "company policy",
                  "staff handbook", "employee handbook"),
        "attributes": ("政策", "手冊", "手册", "規定", "规定"),
    },
    "sales": {
        "scopes": ("Sales",),
        "terms": ("訂單", "订单", "客戶", "客户", "報價", "报价",
                  "quotation", "產品目錄", "产品目录", "catalogue"),
        "attributes": ("金額", "金额", "hk$", "價", "价", "送貨", "送货"),
    },
}

# 領域縮寫 ontology (種子): 文件入面有定義嗰陣 derive_glossary 會再學,
# 冇定義都識常見簡稱。key 同 value 都可以互相擴展。
_DOMAIN_GLOSSARY = {
    "標攤": ("標準攤位", "标准摊位", "standard booth"),
    "标准摊位": ("標攤", "標準攤位", "standard booth"),
    "標準攤位": ("標攤", "标准摊位", "standard booth"),
    "光地": ("光地攤位", "raw space", "space only"),
    "交圖": ("圖紙提交", "图纸提交", "drawing submission"),
    "參展費": ("展覽費用", "展览费用", "booth fee", "participation fee"),
    "年假": ("annual leave", "大假"),
    "病假": ("sick leave",),
    "退貨": ("退款", "returns", "return policy"),
    "退款": ("退貨", "refund"),
    "入貨": ("採購", "采购", "procurement"),
    "出糧": ("薪金", "工资", "payroll"),
    "標展": ("標準展位", "标准展位"),
    "特裝": ("特裝攤位", "特装摊位", "custom-built booth"),
}


def _norm_text(text):
    return to_simp(str(text or "")).lower()


def _compact(text):
    return re.sub(r"[\s\W_]+", "", _norm_text(text), flags=re.UNICODE)


def question_topics(question):
    """問題涉及邊啲 topic (ontology 命中, 唔係逐字背題)。"""
    q = _norm_text(question)
    out = []
    for topic, spec in _TOPIC_ONTOLOGY.items():
        if any(_norm_text(t) in q for t in spec["terms"]):
            out.append(topic)
    return out


def document_metadata(doc_name, text="", source="", category=None):
    """結構化 metadata: primary scope + 全部 scopes + topics + facts。
    檔名權重高過內文 (內文順帶提一句唔改成份文件分類); topic 決定
    可查 scope, 例如退貨文件屬 Sales/Finance, 喺 HR/展覽會範圍查
    退貨就係冇, 唔出摘錄。"""
    doc_hay = _norm_text(f"{doc_name or ''} {source or ''}")
    text_hay = _norm_text(text)
    topics, scores = [], {}
    for topic, spec in _TOPIC_ONTOLOGY.items():
        score = 0
        for term in spec["terms"]:
            t = _norm_text(term)
            if t in doc_hay:
                score += 3
            elif t in text_hay:
                score += 1
        if score:
            topics.append(topic)
            scores[topic] = score
    topics.sort(key=lambda t: -scores[t])
    folder = folder_of(doc_name, source)
    fscope = _FOLDER_SCOPES.get(folder)
    primary = category or classify_doc(doc_name, source)
    if fscope and fscope != "其他":
        # Folder 分類強制: 唔俾 topic/檔名將文件擴去其他範圍。
        primary = fscope
        scopes = [fscope]
    else:
        scopes = []
        if primary and primary != "其他":
            scopes.append(primary)
        for topic in topics:
            # 只有檔名/主 topic 先擴 scope, 內文弱命中唔跨範圍洩漏
            if scores.get(topic, 0) >= 3 or (topics and topic == topics[0]):
                for scope in _TOPIC_ONTOLOGY[topic]["scopes"]:
                    if scope not in scopes:
                        scopes.append(scope)
        if not scopes:
            scopes = ["其他"]
            primary = "其他"
    return {"doc": doc_name, "scope": primary, "scopes": scopes,
            "folder": folder, "folder_scope": fscope,
            "required_folder": folder if folder.startswith(
                "confidential/") else "",
            "topics": topics, "topic_scores": scores,
            "facts": extract_document_facts(text),
            "personal": is_personal_doc(doc_name, source),
            "salary": is_salary_doc(doc_name, source),
            "code": is_code_doc(doc_name, source)}


def doc_in_scope(doc_name, scope, text="", source="", category=None):
    if not scope or scope == "以上全部":
        return True
    meta = document_metadata(doc_name, text, source, category)
    return scope in meta["scopes"]


def doc_permitted(doc_name, allowed_depts, privileged=False, text="",
                  source="", category=None, granted_folders=None):
    """Folder 權限 + topic/scope tag 權限一齊強制 (retrieval/file
    list/UI 共用真源): 文件 scopes 同用戶 permitted scopes 冇交集
    就唔可見, 「全部」都唔例外 (冇 Finance 權限睇唔到 Finance 文件)。
    個人/薪金再過 doc_visible_to。"""
    if is_test_doc(doc_name, source):
        return False
    if not doc_visible_to(doc_name, allowed_depts, privileged,
                          source=source, granted_folders=granted_folders):
        return False
    if privileged:
        return True
    meta = document_metadata(doc_name, text, source, category)
    return bool(set(meta["scopes"]) & permitted_scopes(allowed_depts))


_CN_DIGITS = {"一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
              "十四": 14, "十五": 15, "三十": 30}


def _fact_number(raw):
    raw = str(raw or "").strip()
    if raw.isdigit():
        return int(raw)
    return _CN_DIGITS.get(raw)


def extract_document_facts(text):
    """由來源原文抽 canonical facts (數字/條件/金額基準), 唔估。
    抽唔到就冇嗰個 fact, 答案層要明講冇, 唔可以用其他文件代替。"""
    raw = str(text or "")
    compact = re.sub(r"\s+", "", raw)
    facts = {}
    m = (re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*日內[^。；;]{0,20}退貨", raw)
         or re.search(r"退貨[^。；;]{0,20}?(\d+|[一二兩两三四五六七八九十]+)\s*日內", raw)
         or re.search(r"within\s+(\d+)\s+days[^.]{0,40}return", raw, re.I)
         or re.search(r"return[^.]{0,40}within\s+(\d+)\s+days", raw, re.I))
    if m and _fact_number(m.group(1)):
        facts["return_window_days"] = _fact_number(m.group(1))
        _pm = re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*日", raw)
        facts["return_window_phrase"] = (_pm.group(0) if _pm else
                                         f"{facts['return_window_days']}日")
    m = (re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*個工作天[^。；;]{0,20}退款", raw)
         or re.search(r"退款[^。；;]{0,20}?(\d+|[一二兩两三四五六七八九十]+)\s*個工作天", raw)
         or re.search(r"refund[^.]{0,40}?(\d+)\s+working\s+days", raw, re.I))
    if m and _fact_number(m.group(1)):
        facts["refund_working_days"] = _fact_number(m.group(1))
        _pm = re.search(r"(\d+|[一二兩两三四五六七八九十]+)\s*個工作天", raw)
        facts["refund_phrase"] = (_pm.group(0) if _pm else
                                  f"{facts['refund_working_days']}個工作天")
    if "原訂單金額" in compact or "原订单金额" in compact:
        facts["refund_basis"] = "原訂單金額"
    elif re.search(r"original\s+order\s+amount", raw, re.I):
        facts["refund_basis"] = "original order amount"
    if any(k in raw for k in ("保持完好", "貨品完好", "货品完好", "完好狀態",
                              "完好状态")):
        facts["return_condition"] = "完好"
    if any(k in raw for k in ("未開封", "未开封", "未拆封")):
        facts["return_condition"] = "未開封"
    if any(k in raw for k in ("損壞", "损坏", "已損壞", "已损坏")):
        facts["damaged_mentioned"] = True
    return facts


def derive_glossary(texts):
    """由文件本身學縮寫定義: 「標準攤位（標攤）」「標攤即標準攤位」
    「標攤＝標準攤位」「標攤是標準攤位的簡稱」等。回 {詞: {擴展...}}。
    只用已授權檢索到嘅文件文字, 本地計算, 唔外送。"""
    glossary = {k: set(v) for k, v in _DOMAIN_GLOSSARY.items()}
    for text in texts or []:
        raw = str(text or "")
        for full, abbr in re.findall(
                r"([\u4e00-\u9fff]{3,8})[（(]([\u4e00-\u9fff]{2,4})[）)]", raw):
            glossary.setdefault(abbr, set()).add(full)
            glossary.setdefault(full, set()).add(abbr)
        for abbr, full in re.findall(
                r"([\u4e00-\u9fff]{2,4})[（(]([\u4e00-\u9fff]{3,8})[）)]", raw):
            if len(full) > len(abbr):
                glossary.setdefault(abbr, set()).add(full)
                glossary.setdefault(full, set()).add(abbr)
        for abbr, full in re.findall(
                r"([\u4e00-\u9fff]{2,4})\s*(?:即係|即是|即|＝|=|是指|係|是)\s*"
                r"([\u4e00-\u9fff]{3,8})(?:嘅簡稱|的简称|簡稱|简称)?", raw):
            if abbr != full and len(full) > len(abbr):
                glossary.setdefault(abbr, set()).add(full)
                glossary.setdefault(full, set()).add(abbr)
        for abbr, full in re.findall(
                r"([\u4e00-\u9fff]{2,4})是([\u4e00-\u9fff]{3,8})的简称", raw):
            glossary.setdefault(abbr, set()).add(full)
            glossary.setdefault(full, set()).add(abbr)
        for full, abbr in re.findall(
                r"([A-Za-z][A-Za-z ]{3,40})[（(]([A-Z]{2,6})[）)]", raw):
            glossary.setdefault(abbr.lower(), set()).add(full.strip().lower())
            glossary.setdefault(full.strip().lower(), set()).add(abbr.lower())
    return {k: sorted(v) for k, v in glossary.items()}


def glossary_expansions(question, corpus_texts=None):
    """問題命中縮寫/全稱 -> 擴展詞 (ontology + 文件衍生 glossary)。"""
    q = _norm_text(question)
    glossary = derive_glossary(corpus_texts or [])
    out = []
    for term, expansions in glossary.items():
        if _norm_text(term) in q:
            for exp in expansions:
                if _norm_text(exp) not in q and exp not in out:
                    out.append(exp)
    return out


def _semantic_tokens(text):
    """Char n-gram token: CJK bigram/trigram + latin word + 數字單位。
    繁簡先統一, 標點/空白唔計。"""
    t = _norm_text(text)
    tokens = []
    for run in re.findall(r"[\u4e00-\u9fff]+", t):
        if len(run) == 1:
            tokens.append(run)
        for n in (2, 3):
            for i in range(len(run) - n + 1):
                tokens.append(run[i:i + n])
    tokens += re.findall(r"[a-z][a-z0-9_-]{1,}", t)
    tokens += [re.sub(r"\s+", "", x) for x in
               re.findall(r"\d+\s*(?:個工作天|个工作天|工作天|日|天|個月|个月|月|年|%)", t)]
    return tokens


def _tfidf_vectors(texts):
    docs = [_Counter(_semantic_tokens(t)) for t in texts]
    n = max(len(docs), 1)
    df = _Counter()
    for doc in docs:
        for tok in doc:
            df[tok] += 1
    vectors = []
    for doc in docs:
        vec = {}
        for tok, count in doc.items():
            idf = _math.log((n + 1) / (df[tok] + 0.5)) + 1.0
            vec[tok] = (1.0 + _math.log(count)) * idf
        norm = _math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vectors.append({k: v / norm for k, v in vec.items()})
    return vectors, df, n


def _fuzzy_expansions(question, corpus_texts):
    """相似詞 fuzzy: 問題 CJK 詞同文件詞彙 bigram Dice 高就擴展,
    例如「標準展位」對「標準攤位」、「標攤位」對「標準攤位」。"""
    q_runs = [r for r in re.findall(r"[\u4e00-\u9fff]{2,6}",
                                    _norm_text(question))]
    if not q_runs:
        return []
    vocab = set()
    for text in corpus_texts or []:
        for run in re.findall(r"[\u4e00-\u9fff]{2,8}", _norm_text(text)):
            for size in (2, 3, 4):
                for i in range(len(run) - size + 1):
                    vocab.add(run[i:i + size])
    def bigrams(word):
        return {word[i:i + 2] for i in range(len(word) - 1)} or {word}
    out = []
    for q in q_runs:
        qb = bigrams(q)
        scored = []
        for word in vocab:
            if word == q or word in q or q in word:
                continue
            wb = bigrams(word)
            dice = 2 * len(qb & wb) / (len(qb) + len(wb))
            if dice >= 0.5 and len(word) >= 3:
                scored.append((-dice, word))
        for _neg, word in sorted(scored)[:4]:
            if word not in out:
                out.append(word)
    return out


def semantic_scores(question, contexts):
    """本地 hybrid 語義分: char n-gram TF-IDF cosine 為主, 同義詞/
    縮寫/fuzzy 擴展入 query 向量。回同 contexts 等長嘅 0..1 分數。
    contexts 可以係 dict(doc/text) 或純文字。"""
    texts = []
    for c in contexts or []:
        if isinstance(c, dict):
            texts.append(f"{c.get('doc', '')} {c.get('text', '')}")
        else:
            texts.append(str(c or ""))
    if not texts:
        return []
    expansions = (concept_synonyms(question)
                  + glossary_expansions(question, texts)
                  + _fuzzy_expansions(question, texts))
    expanded_q = str(question or "") + " " + " ".join(expansions)
    vectors, df, n = _tfidf_vectors(texts + [expanded_q])
    qvec, doc_vecs = vectors[-1], vectors[:-1]
    scores = []
    for vec in doc_vecs:
        if len(qvec) < len(vec):
            score = sum(v * vec.get(k, 0.0) for k, v in qvec.items())
        else:
            score = sum(v * qvec.get(k, 0.0) for k, v in vec.items())
        scores.append(round(max(0.0, min(1.0, score)), 4))
    return scores


# 語義入圍門檻: 低過就 fail-closed 唔出摘錄。exact topic/同義詞命中
# 可以用較低語義分入圍, 純語義相似要高分先算 (防撞字)。
SEMANTIC_THRESHOLD = 0.04
SEMANTIC_ONLY_THRESHOLD = 0.18


def evaluate_semantic_retrieval(cases, threshold=SEMANTIC_THRESHOLD):
    """合成評估: cases=[{question, contexts, relevant:[index...]}]。
    回 precision/recall/F1, 俾測試同報告量化, 唔係生產準確率宣稱。"""
    tp = fp = fn = 0
    for case in cases or []:
        scores = semantic_scores(case["question"], case["contexts"])
        picked = {i for i, s in enumerate(scores) if s >= threshold}
        relevant = set(case.get("relevant") or [])
        tp += len(picked & relevant)
        fp += len(picked - relevant)
        fn += len(relevant - picked)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4), "f1": round(f1, 4),
            "threshold": threshold}


_MODIFIER_STOP = {
    "公司", "本公司", "我哋", "我们", "客戶", "客户", "貨品", "货品",
    "產品", "产品", "一般", "普通", "正常", "呢個", "这个", "嗰個",
    "那个", "有冇", "有无", "可唔可以", "可以", "點樣", "怎样",
    "政策", "指引", "規定", "规定", "條款", "条款", "文件", "資料",
    "资料", "內容", "内容", "問題", "问题", "相關", "相关",
}


def nonexistent_modifier(question, contexts):
    """不存在修飾詞偵測: 「量子退貨」入面量子唔喺任何來源出現,
    就係問緊唔存在嘅嘢, 要明講冇, 唔可以用普通退貨代替。
    回修飾詞或 None。通用詞/已知 topic 詞唔算修飾詞。"""
    q = str(question or "")
    corpus = _compact(" ".join(
        f"{c.get('doc', '')} {strip_test_content(c.get('text', ''))}"
        if isinstance(c, dict) and not is_test_doc(c.get("doc", ""))
        else "" if isinstance(c, dict)
        else strip_test_content(str(c or ""))
        for c in contexts or []))
    known = set()
    for spec in _TOPIC_ONTOLOGY.values():
        known.update(spec["terms"])
    known.update(_DOMAIN_GLOSSARY.keys())
    for expansions in _DOMAIN_GLOSSARY.values():
        known.update(expansions)
    # 修飾詞 + topic 名詞 (退貨/退款/政策/指引/攤位/假期...)
    pattern = (r"([\u4e00-\u9fff]{2,4}?)(退貨|退货|退款|換貨|换货|政策|"
               r"指引|攤位|摊位|假期|年假|病假|展覽|展览|產品|产品|"
               r"辦公室|办公室|公司政策|報銷|报销|津貼|津贴)")
    for modifier, _noun in re.findall(pattern, q):
        mod = modifier.strip()
        # 剝走疑問/通用前綴, 例如「有冇量子退貨」-> 量子
        for prefix in ("有冇", "有无", "公司", "本公司", "我哋", "请问",
                       "請問", "乜嘢係", "咩係", "乜嘢", "什麼是", "什么是",
                       "關於", "关于", "點解", "为什么", "點樣", "怎样",
                       "講下", "讲下", "講吓", "介绍一下", "介紹下"):
            if mod.startswith(prefix) and len(mod) > len(prefix):
                mod = mod[len(prefix):]
        if len(mod) < 2 or mod in _MODIFIER_STOP or mod in known:
            continue
        if any(k in mod for k in ("損壞", "损坏", "完好", "原訂單",
                                  "原订单", "工作天", "幾多", "几多",
                                  "日內", "日内", "期限", "可以", "要點",
                                  "要点", "狀態", "状态", "金額", "金额",
                                  "貨品", "货品", "已", "要", "幾", "几",
                                  "點", "点", "咩", "什么", "甚麼", "嘢",
                                  "係", "是", "可唔可以", "可以", "講下", "讲下",
                                  "講", "讲")):
            continue
        if any(mod.endswith(k) or k.endswith(mod) for k in known
               if len(k) >= 2):
            continue
        if _compact(mod) not in corpus:
            return mod
    return None


def exact_phrase_from_question(question):
    """Exact phrase 問題: 引號入面嘅片語, 或者「7日/3個工作天/
    原訂單金額」呢類原文值 + 問出處/邊份/原文。回片語或 None。"""
    q = str(question or "")
    m = re.search(r"[「『\"“]([^」』\"”]{2,30})[」』\"”]", q)
    if m:
        return m.group(1).strip()
    asks_source = any(k in q for k in (
        "邊份", "边份", "邊度寫", "边度写", "邊度有", "原文", "出處",
        "出处", "來源", "来源", "有冇寫", "有无写", "寫咗", "写了",
        "exact", "原句", "提過", "提过", "有冇文件", "有无文件"))
    compact_q = re.sub(r"\s+", "", q)
    for phrase in ("原訂單金額", "原订单金额", "3個工作天", "3个工作天",
                   "三個工作天", "三个工作天", "7日", "七日",
                   "保持完好", "貨品完好"):
        if phrase in compact_q and (asks_source or
                                    compact_q.strip("？?。") == phrase):
            return phrase
    # 通用 exact 值: 「邊份文件提過 X」X 係短片語 (2-12字) 照抽,
    # 唔使逐個值硬編; 問句外殼剝走先。
    m2 = re.search(r"(?:邊份文件|边份文件|有冇文件|有无文件|邊份|边份)"
                   r"(?:提過|提过|寫咗|写了|講|讲|有)?[「『\"]?"
                   r"([^，。？?「」『』\"]{2,12})", q)
    if m2 and asks_source:
        cand = m2.group(1).strip(" 嘅的")
        if cand and cand not in ("退貨", "退货", "退款", "政策", "指引"):
            return cand
    return None



def direct_answer_intent(question):
    """公司層面單一答案問題: 地址/付款方式/流程/列清單。
    呢類問題唔應該彈「你問緊邊一個」候選 (之前展覽會範圍問公司地址、
    Finance 範圍問付款方式都會彈); 有多個值就直接列晒標明係咩。
    展覽場地/展期/參展費唔係 direct: 多場展會未指明要先揀。"""
    # 繁簡都查: to_simp 會將邊/點/辦轉走, 淨查 simp 版會漏繁體講法
    q = to_simp(question or "").lower() + " " + (question or "").lower()
    raw = (question or "").lower()
    if is_list_question(question):
        return "list"
    if any(k in q for k in ("公司地址", "辦公室地址", "办公室地址",
                            "company address", "office address",
                            "本公司喺邊", "本公司係邊", "本公司地址",
                            "我哋公司喺邊", "我哋公司係邊", "公司喺邊度",
                            "公司係邊度", "倉庫地址", "仓库地址")) or (
            "地址" in q and not is_exhibition_question(question)):
        return "address"
    # 展覽專屬付款/流程每場唔同, 未指明邊場唔係公司單一答案。
    if is_exhibition_question(question) and "公司" not in q:
        return None
    # 公司層面政策單一答案: 批核人/報銷點做/產品目錄/部門範圍/
    # 最低價供應商。唔彈候選, 檢索冇就明講冇 (唔用總數代替)。
    if any(k in q for k in ("批核人", "邊個批", "邊位批", "邊個審批",
                            "邊個批准", "approver", "approval matrix",
                            "批核表", "審批表")):
        return "approver"
    if any(k in q for k in ("產品目錄", "产品目录", "價目表", "价目表",
                            "產品清單", "产品清单", "catalogue",
                            "catalog", "price list", "有咩產品",
                            "有咩貨賣")):
        return "catalogue"
    if any(k in q for k in ("部門範圍", "部门范围", "部門職責",
                            "部门职责", "部門分工", "邊個部門負責",
                            "哪个部门负责", "部門做啲咩", "部門負責咩",
                            "department scope")) or re.search(
            r"(sales|marketing|finance|procurement|hr|admin)\s*部門"
            r"(做|負責|管)", q):
        return "department"
    if any(k in q for k in ("最低價供應商", "最低价供应商",
                            "邊間供應商最平", "边间供应商最平",
                            "供應商最平", "供應商最抵",
                            "cheapest supplier",
                            "lowest price supplier")):
        return "supplier_price"
    if any(k in q for k in ("公司政策", "company policy", "員工手冊",
                            "员工手册", "年假", "病假", "annual leave",
                            "sick leave", "報銷上限", "报销上限",
                            "出差津貼", "出差津贴", "差旅津貼",
                            "travel allowance")):
        return "policy"
    if any(k in q for k in ("報銷點", "报销点", "報銷要點", "墊支",
                            "垫支", "攞返錢", "claim返")):
        return "process"
    if any(k in q for k in ("付款方式", "付款條款", "付款条款",
                            "點樣付款", "点样付款", "點付款", "點俾錢",
                            "点俾钱", "點畀錢", "payment method",
                            "payment terms", "how to pay",
                            "how do i pay", "點樣俾錢")):
        return "payment"
    if any(k in q for k in ("流程", "步驟", "步骤", "點申請", "点申请",
                            "點樣申請", "申請程序", "process",
                            "procedure", "how to apply")):
        return "process"
    return None


def is_list_question(question):
    """問知識庫有咩文件/條目清單 (唔係問內容): 應該直接列索引,
    唔好拎內容段落估, 亦唔好彈候選。"""
    q = to_simp(question or "").lower()
    if any(k in q for k in ("有咩文件", "有咩資料", "有咩條目", "有咩政策",
                            "文件清單", "資料清單", "條目清單", "政策清單",
                            "列出文件", "列出全部文件", "列出所有文件",
                            "知識庫有", "知识库有", "索引有咩",
                            "what documents", "list documents",
                            "list all documents", "what files",
                            "文件名稱", "文件名称", "有咩展覽",
                            "展覽會資料有咩", "展览会资料有咩")):
        # 「文件名稱」要連列出/有咩先係清單, 淨問名稱唔算
        if "文件名稱" in q or "文件名称" in q:
            return any(k in q for k in ("列出", "列晒", "有咩", "清單",
                                        "清单", "list"))
        return True
    return bool(re.search(r"(列出|列晒|list).{0,8}(文件|資料|條目|政策|名稱|名称|documents|files)", q))


_GENERIC_ATTR_WORDS = ("開放時間", "开放时间", "展期", "入場", "入场",
                       "門票", "门票", "參展費", "参展费", "攤位費",
                       "交圖", "交图", "展台", "攤位", "摊位",
                       "opening hours", "show dates", "admission")


def _is_generic_attr_question(question):
    """展覽通用屬性問題 (冇指明邊場): 開放時間/展期/入場嗰類。
    呢類先至喺檢索弱命中嗰陣都值得彈候選俾用戶揀邊場。"""
    q = to_simp(question or "").lower() + " " + (question or "").lower()
    return any(k in q for k in _GENERIC_ATTR_WORDS)


def results_have_answer(results):
    """檢索結果係咪真係有答到嘅嘢。冇/覆蓋太低 = 明講冇,
    唔好彈候選俾用戶揀一堆唔相關文件 (no-answer 唔係 ambiguous)。"""
    if not results:
        return False
    top = results[0]
    if top.get("score", 0) >= 1000:
        return True
    return top.get("coverage", 0) >= 0.34


def knowledge_gate(question, results, candidates, scope=None,
                   confidence="medium"):
    """查詢閘門: direct 直接答 / choose 先揀實體 / none 明講冇。
    app 應該用呢個結果決定彈唔彈候選, 唔好淨靠信心分級。"""
    if direct_answer_intent(question):
        if results_have_answer(results) or is_list_question(question):
            return {"action": "direct",
                    "reason": direct_answer_intent(question)}
        return {"action": "none", "reason": "no_answer"}
    if not results_have_answer(results):
        # 展覽通用屬性 (開放時間/展期) 檢索弱命中都可能係多場未指明,
        # 有候選就先揀; 其他 no-answer 直接講冇, 唔彈候選。
        # 淨係揀咗展覽會範圍唔夠: 無意義問題喺展覽會範圍都唔可以
        # 彈一堆展會候選出嚟 (nonsense 唔係 ambiguous)。
        if candidates and len(candidates) >= 2 and (
                is_exhibition_question(question)
                or _is_generic_attr_question(question)):
            return {"action": "choose", "reason": "exhibition_unnamed"}
        return {"action": "none", "reason": "no_answer"}
    if needs_two_stage(scope, question, candidates, confidence,
                       results=results):
        return {"action": "choose", "reason": "ambiguous_entity"}
    return {"action": "direct", "reason": "single_or_named"}


def permission_refusal(question, tables, allowed_depts, table_dept,
                       privileged=False):
    """權限唔夠嗰陣嘅明確拒絕句; 有權回 None。
    拒絕要喺檢索/AI 之前發生: 唔送資料去模型, 亦唔好等 AI 失敗
    先用「暫時不可用」含糊帶過, 用戶要知係權限問題。"""
    _sens = sensitive_refusal(question)
    if _sens:
        return _sens
    # 薪金任何人 (包括管理員/Finance) 都拒絕, 唔出數
    if is_salary_question(question):
        return SALARY_REFUSAL
    if privileged:
        return None
    allowed = set(allowed_depts or [])
    if tables and not agg_permission_ok(tables, allowed, table_dept):
        return ("你冇權限查閱呢條問題涉及嘅部門資料，所以唔會提供"
                "數字或文件內容。如需查閱，請聯絡管理員開通權限。")
    return None


_CAND_SUFFIXES = ("_Summary", "_Screenshot_Supplement", "_Supplement",
                  "_Full", " Summary")
_CAND_STOP_TOKENS = {"the", "and", "for", "show", "expo", "fair",
                     "exhibition", "global", "markets", "market",
                     "summary", "txt", "pdf", "hong", "kong", "trade",
                     "international", "centre", "center"}


def entity_base_name(name):
    """同一實體嘅摘要/補充檔/版本檔歸返同一個候選名, 唔好俾用戶揀兩次同一樣。
    年份保留 (IFA 2026 同 IFA 2027 係兩個實體, 唔可以合併);
    版本號/日期後綴剔走 (退款政策_v1/_v2 係同一政策嘅版本)。"""
    base = str(name or "").strip().replace("\\", "/")
    # r18: 候選/清單顯示名唔出內部資料夾/WhatsApp 路徑標籤
    if "/" in base:
        base = base.rsplit("/", 1)[-1].strip()
    for _pat in (r"whats\s*app", r"confidential", r"shared", r"folder",
                 r"資料夾", r"文件夾", r"檔案夾", r"文字來源",
                 r"訊息來源", r"內部(?:溝通|通訊|訊息|備註|文字|來源)?"):
        base = re.sub(_pat, " ", base, flags=re.I)
    base = re.sub(r"[\s\-–—/|:：()（）\[\]【】]+", " ", base).strip()
    if base.lower().endswith((".txt", ".pdf", ".md", ".docx")):
        base = base.rsplit(".", 1)[0]
    for suf in _CAND_SUFFIXES:
        if base.endswith(suf):
            base = base[: -len(suf)]
    base = re.sub(r"[\s_-]*v\d+(?:\.\d+)?$", "", base, flags=re.I)
    base = re.sub(r"[\s_-]*(?:新版|舊版|旧版|修訂版|修订版|final|draft)$",
                  "", base, flags=re.I)
    base = re.sub(r"[\s_-]*20\d{2}[-_]?\d{2}[-_]?\d{2}$", "", base)
    return base.strip(" _-")


def _candidate_named_in_question(question, candidate):
    q = (question or "").lower()
    cand = (candidate or "").lower()
    if cand and cand in q:
        return True
    # 年份分辨: 候選有年份而問題寫咗另一個年份, 呢個候選唔係被指明嗰個
    # (之前「IFA 2027」會令 IFA 2026 都算已指明, 直接答錯年份)。
    cand_years = set(re.findall(r"20\d{2}", cand))
    q_years = set(re.findall(r"20\d{2}", q))
    if cand_years and q_years and not (cand_years & q_years):
        return False
    tokens = [t for t in re.findall(r"[a-z]{2,}", cand)
              if t not in _CAND_STOP_TOKENS]
    # 問題寫咗候選嘅 distinctive 英文詞 (例如 IFA) 就算已指明;
    # 中文候選要成串或者頭 4 字出現先算, 避免「展覽」呢類通用詞誤判。
    if tokens and any(re.search(rf"\b{re.escape(t)}\b", q) for t in tokens):
        # 有年份候選: 問題冇寫年份嗰陣, 淨係品牌名唔算指明邊一年,
        # 要等 entity_candidates 睇埋有冇同品牌其他年份先決定。
        return True
    cn = re.sub(r"[^\u4e00-\u9fff]", "", candidate or "")
    return len(cn) >= 4 and cn[:4] in (question or "")


_GENERIC_CANDIDATES = ("2nd_brain", "2nd brain", "master_index",
                       "master index", "知識庫索引", "知识库索引",
                       "index.txt", "索引條目")


def entity_candidates(question, names, limit=6):
    """兩段式候選實體: 去重 (摘要/補充檔/版本合併), 剔走索引本身。
    問題已經指明其中一個候選就回空清單 (唔使再揀, 直接答嗰個),
    唔好剩低其他候選又逼用戶揀; 但同品牌唔同年份 (IFA 2026/2027)
    而問題冇寫年份嗰陣唔算指明, 要俾用戶揀年份。"""
    bases, seen = [], set()
    for name in names or []:
        base = entity_base_name(name)
        key = base.lower()
        if not base or key in seen or len(base) > 80:
            continue
        if any(g in key for g in _GENERIC_CANDIDATES):
            continue
        # 個人/薪金文件唔入候選: 檔名本身已經係披露, 唔相關更加唔出。
        # 問題指名嗰個人都唔出候選 (直接查嗰份, 唔使揀)。
        if is_personal_doc(base) or is_salary_doc(base) \
                or is_test_doc(base):
            continue
        seen.add(key)
        bases.append(base)
    # 相關性過濾: 候選要同問題有共同 distinctive 詞 (或者同義詞),
    # 唔好將檢索弱命中嘅無關文件成批彈出嚟俾用戶揀。
    # 通用屬性問題 (開放時間/展期) 本身冇實體詞, 候選照出俾用戶揀邊場;
    # 列全部/逐項都照出 (needs_two_stage 會擋住唔彈)。
    if bases and not _is_generic_attr_question(question) and not any(
            k in (question or "") for k in
            ("全部", "所有", "逐項", "列出", "list all", "every")):
        q_simp = to_simp(question or "").lower()
        q_bigrams = {q_simp[i:i + 2]
                     for run in re.findall(r"[\u4e00-\u9fff]{2,}", q_simp)
                     for i in range(len(run) - 1)}
        q_words = {w for w in re.findall(r"[a-z]{2,}|20\d{2}", q_simp)
                   if w not in _CAND_STOP_TOKENS}
        syns = set(concept_synonyms(question))
        _generic_bg = {"公司", "文件", "资料", "資料", "内容",
                       "內容", "问题", "問題", "相关", "相關", "边个",
                       "邊個", "边间", "邊間", "几多", "幾多", "点样",
                       "點樣", "系边", "係邊", "边度", "邊度"}
        q_bigrams -= _generic_bg

        def _relevant(base):
            b_simp = to_simp(base).lower()
            if any(bg in b_simp for bg in q_bigrams):
                return True
            if any(re.search(rf"\b{re.escape(w)}\b", b_simp)
                   for w in q_words):
                return True
            return any(s and s in b_simp for s in syns)

        if q_bigrams or q_words:
            bases = [b for b in bases if _relevant(b)]
    q_years = set(re.findall(r"20\d{2}", question or ""))
    for base in bases:
        if not _candidate_named_in_question(question, base):
            continue
        base_years = set(re.findall(r"20\d{2}", base))
        if base_years and not q_years:
            head = re.sub(r"20\d{2}", "", base).strip(" _-").lower()
            siblings = [b for b in bases if b != base and head and
                        re.sub(r"20\d{2}", "", b).strip(" _-").lower() == head]
            if siblings:
                break  # 同品牌多個年份未指明: 照出候選俾用戶揀
        return []
    return bases[:limit]


def needs_two_stage(scope, question, candidates, confidence="medium",
                    results=None):
    """係咪要先俾用戶揀實體先答。
    展覽會資料範圍: 有兩個或以上候選展會而問題冇指明邊個, 一律
    先揀 (唔靠信心分級, 信心高都唔可以估邊場); 其他範圍跟舊規則
    信心低先揀。問全部/逐項列出就直接答晒, 唔使揀。
    地址/付款方式/流程/列清單係公司層面單一答案, 直接答唔彈候選;
    傳入 results 而檢索冇答到嘅嘢 (no-answer) 亦唔彈, 明講冇。"""
    if len(candidates or []) < 2:
        return False
    if direct_answer_intent(question):
        return False
    if results is not None and not results_have_answer(results) and not (
            is_exhibition_question(question)
            or _is_generic_attr_question(question)):
        return False
    if any(k in (question or "") for k in
           ("全部", "所有", "逐項", "列出", "list all", "every")):
        return False
    if scope == "展覽會":
        return True
    # 全部範圍問展覽會都一樣: 多個候選展會未指明邊場, 先揀先答,
    # 唔可以因為揀咗「全部」就估一場答。
    if scope in ("以上全部", "", None) and is_exhibition_question(question):
        return True
    return confidence == "low"



# r23: code/docstring/comments are not knowledge content.
_CODE_EXTS = (".py", ".pyw", ".js", ".jsx", ".ts", ".tsx", ".java",
              ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rb", ".php",
              ".swift", ".kt", ".scala", ".sh", ".bash", ".zsh", ".ps1",
              ".bat", ".cmd", ".sql", ".html", ".htm", ".css", ".scss")
_CODE_BASENAMES = {
    "app_full", "app", "llm_qa", "knowledge", "capture", "auth",
    "access_settings", "aggregate_tools", "approval_tools",
    "browser_session", "company_config", "dashboard_tools",
    "finance_tools", "order_lines", "org_tools", "package_settings",
    "payment_tools", "workflow_tools", "workflow_ui", "drive_upload",
    "otp_sender", "sales_docs", "i18n", "requirements", "render",
    "dockerfile", "code.gs",
}
_CODE_LINE = re.compile(
    r"^\s*(?:#|//|/\*|\*/?\s|<!--|def\s+\w+\s*\(|class\s+\w+|"
    r"(?:async\s+)?def\s|import\s+[\w.]+|from\s+[\w.]+\s+import\s|"
    r"return\b|if\s+.*:\s*$|elif\s+.*:\s*$|else\s*:\s*$|"
    r"for\s+.*:\s*$|while\s+.*:\s*$|try\s*:\s*$|except\b.*:\s*$|"
    r"with\s+.*:\s*$|@\w+(?:\.\w+)*(?:\(.*\))?\s*$|"
    r"[A-Za-z_]\w*(?:\.\w+)*\s*(?:=|\+=|-=)\s*.+|"
    r"(?:st|self|conn|cur|os|re|json)\.\w+\(.*\)\s*$)")
_TRIPLE = re.compile(r"^\s*(?:[rubfRUBF]{0,2})(" + chr(34)*3 + "|" + chr(39)*3 + ")")

def is_code_doc(doc_name, source=""):
    name = str(doc_name or "").strip().replace("\\", "/").lower()
    base = name.rsplit("/", 1)[-1]
    stem = re.sub(r"\.(?:txt|md|markdown)$", "", base)
    if base.endswith(_CODE_EXTS) or stem in _CODE_BASENAMES:
        return True
    if re.search(r"(?:^|/)(?:app_full|llm_qa|knowledge|capture)(?:\.|$)", name):
        return True
    src = str(source or "").lower()
    return bool(re.search(r"\.(?:py|js|ts|java|gs)(?:\b|[:/])", src))

def strip_code_comments(text):
    out, in_triple = [], None
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if in_triple:
            if in_triple in line:
                in_triple = None
            continue
        m = _TRIPLE.match(line)
        if m:
            marker = m.group(1)
            if marker not in line[m.end():]:
                in_triple = marker
            continue
        if stripped.startswith(("```", "~~~")):
            in_triple = stripped[:3]
            continue
        if _CODE_LINE.match(line):
            continue
        if " #" in line:
            line = re.sub(r"\s+#\s+.*$", "", line)
        if line.strip():
            out.append(line.rstrip())
    return "\n".join(out).strip()

def sanitize_knowledge_text(doc_name, text, source=""):
    if is_code_doc(doc_name, source) or is_test_doc(doc_name, source):
        return ""
    return strip_test_content(strip_code_comments(text))


def chunk_text(text, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    # 保留換行: WhatsApp 對話逐行入索引, 唔好壓成一串冇段落。
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    if not text:
        return []
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = end - overlap
    return chunks


def _spaced_simp(text):
    """簡體化 + 中文字逐字空格, 令 FTS5 unicode61 將每個中文字當一個 token,
    MATCH 先可以按單字收窄候選 (唔加空格成串中文只係一個 token)。"""
    return " ".join(to_simp(text or "").lower())


def init_db(db_path=DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
            doc_name, level, chunk_text, summary, tokenize='unicode61'
        )
    """)
    # 速度第一期: shadow FTS 表, simp_text 係逐字空格版, search 用 MATCH
    # 收窄候選先至逐段計分, 唔再全庫掃描。計分邏輯同以前完全一樣。
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fast USING fts5(
            doc_name, level, chunk_text, summary, simp_text, simp_plain, simp_doc, tokenize='unicode61'
        )
    """)
    conn.execute("CREATE TABLE IF NOT EXISTS docs(doc_name TEXT PRIMARY KEY, level TEXT, source TEXT)")
    _dcols = [r[1] for r in conn.execute("PRAGMA table_info(docs)")]
    if "category" not in _dcols:
        conn.execute("ALTER TABLE docs ADD COLUMN category TEXT")
    conn.commit()
    return conn


def _ensure_fast_index(conn):
    """舊 DB 冇 shadow 表內容嗰陣, 由 chunks 一次過回填; 之後 index_text 同步維護。"""
    try:
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fast USING fts5(
                doc_name, level, chunk_text, summary, simp_text, simp_plain, simp_doc,
                tokenize='unicode61')""")
        _cols = [r[1] for r in conn.execute("PRAGMA table_info(chunks_fast)")]
        if "simp_doc" not in _cols:
            conn.execute("DROP TABLE IF EXISTS chunks_fast")
            conn.execute("""
                CREATE VIRTUAL TABLE chunks_fast USING fts5(
                    doc_name, level, chunk_text, summary, simp_text, simp_plain, simp_doc,
                    tokenize='unicode61')""")
            conn.commit()
        n_main = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        n_fast = conn.execute("SELECT COUNT(*) FROM chunks_fast").fetchone()[0]
    except sqlite3.Error:
        return False
    if n_main == n_fast:
        return True
    rows = conn.execute(
        "SELECT doc_name, level, chunk_text, summary FROM chunks").fetchall()
    conn.execute("DELETE FROM chunks_fast")
    conn.executemany(
        "INSERT INTO chunks_fast(doc_name, level, chunk_text, summary, simp_text, simp_plain, simp_doc)"
        " VALUES (?,?,?,?,?,?,?)",
        [(d, lv, t, s, _spaced_simp(t) + " " + _spaced_simp(d),
          to_simp(t).lower(), to_simp(d).lower())
         for d, lv, t, s in rows])
    conn.commit()
    return True


def make_summary(text, length=50):
    # ~50 字: 時、人、內容概述, 簡單版取頭 50 字
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean[:length] + ("..." if len(clean) > length else "")


def index_text(doc_name, text, level="Shared", source="manual", db_path=DB_PATH,
               category=None):
    """level: Shared 或 Confidential。category 唔俾就按檔名/來源推斷。"""
    text = sanitize_knowledge_text(doc_name, text, source)
    conn = init_db(db_path)
    conn.execute("DELETE FROM chunks WHERE doc_name=?", (doc_name,))
    conn.execute("DELETE FROM chunks_fast WHERE doc_name=?", (doc_name,))
    conn.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?,?)",
                 (doc_name, level, source,
                  category or classify_doc(doc_name, source)))
    if not text:
        conn.execute("DELETE FROM docs WHERE doc_name=?", (doc_name,))
        conn.commit(); conn.close()
        _SEARCH_CACHE.clear(); _TITLE_DOCS.clear(); _ENSURED.clear()
        return 0
    for chunk in chunk_text(text):
        conn.execute("INSERT INTO chunks(doc_name, level, chunk_text, summary) VALUES (?,?,?,?)",
                     (doc_name, level, chunk, make_summary(chunk)))
        conn.execute(
            "INSERT INTO chunks_fast(doc_name, level, chunk_text, summary, simp_text, simp_plain, simp_doc)"
            " VALUES (?,?,?,?,?,?,?)",
            (doc_name, level, chunk, make_summary(chunk),
             _spaced_simp(chunk) + " " + _spaced_simp(doc_name),
             to_simp(chunk).lower(), to_simp(doc_name).lower()))
    conn.commit()
    conn.close()
    # 新入庫/更新即刻失效搜尋快取, 唔好等 mtime 變先搵到新內容。
    _SEARCH_CACHE.clear()
    _TITLE_DOCS.clear()
    _ENSURED.clear()
    return len(chunk_text(text))


_SEARCH_CACHE = {}
_ENSURED = {}
_TITLE_DOCS = {}


def delete_knowledge_doc(doc_name, db_path=DB_PATH):
    """刪除一份知識文件索引 (chunks/docs 同步), 回刪走切片數。
    只刪索引; Drive 原檔由呼叫方按權限處理。"""
    if not doc_name or not os.path.exists(db_path):
        return 0
    conn = init_db(db_path)
    try:
        n = conn.execute("SELECT COUNT(*) FROM chunks WHERE doc_name=?",
                         (doc_name,)).fetchone()[0]
        conn.execute("DELETE FROM chunks WHERE doc_name=?", (doc_name,))
        try:
            conn.execute("DELETE FROM chunks_fast WHERE doc_name=?",
                         (doc_name,))
        except sqlite3.Error:
            pass
        conn.execute("DELETE FROM docs WHERE doc_name=?", (doc_name,))
        conn.commit()
        return int(n)
    finally:
        conn.close()
        _SEARCH_CACHE.clear(); _TITLE_DOCS.clear(); _ENSURED.clear()


def purge_test_knowledge_docs(db_path=DB_PATH):
    """清走獨立測試留低嘅合成/測試包文件 (強標記先刪索引)。"""
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(db_path)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT DISTINCT doc_name FROM chunks")
            if is_test_doc(r[0]) or "TEST-" in str(r[0]).upper()]
    except sqlite3.Error:
        names = []
    finally:
        conn.close()
    for n in names:
        delete_knowledge_doc(n, db_path=db_path)
    return names


def list_knowledge_entries(db_path=DB_PATH, allowed_levels=("Shared",),
                           scope=None, allowed_depts=None,
                           privileged=False):
    """知識庫條目清單 (文件層面, 唔係內容段落): 每份文件一行,
    連分類、實體名、切片數、摘要。權限先行: level 唔啱、薪金文件
    冇 Finance 權限, 連文件名都唔出現。scope 只列嗰類。"""
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(db_path)
    try:
        placeholders = ",".join("?" for _ in allowed_levels)
        rows = conn.execute(
            f"SELECT doc_name, level, COUNT(*), MIN(summary) FROM chunks"
            f" WHERE level IN ({placeholders}) GROUP BY doc_name, level",
            list(allowed_levels)).fetchall()
        cats = {}
        try:
            cats = {d: c for d, c in conn.execute(
                "SELECT doc_name, category FROM docs") if c}
        except sqlite3.Error:
            cats = {}
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    out = []
    for doc, level, n_chunks, summary in rows:
        if is_code_doc(doc) or is_test_doc(doc):
            continue
        summary = strip_test_content(strip_code_comments(summary or ""))
        if any(x in doc.lower() for x in
               ("2nd_brain", "2nd brain", "master_index", "master index")):
            continue
        if not doc_permitted(doc, allowed_depts or [],
                             privileged=privileged, text=summary or "",
                             source=level,
                             granted_folders=[x for x in allowed_levels
                                              if str(x).startswith(
                                                  "confidential/")]):
            continue
        category = cats.get(doc) or classify_doc(doc, level)
        if scope and scope != "以上全部" and not doc_in_scope(
                doc, scope, summary or "", source=level,
                category=category):
            continue
        _meta = document_metadata(doc, summary or "", level, category)
        out.append({"doc": doc, "entity": entity_base_name(doc),
                    "category": _meta["scope"], "level": level,
                    "folder": _meta["folder"], "scopes": _meta["scopes"],
                    "topics": _meta["topics"],
                    "chunks": n_chunks, "summary": summary or "",
                    "years": sorted(set(re.findall(r"20\d{2}", doc)))})
    out.sort(key=lambda e: (e["category"], e["entity"].lower()))
    return out


def entity_index(db_path=DB_PATH, allowed_levels=("Shared",), scope=None,
                 allowed_depts=None, privileged=False):
    """分類/實體索引: 按分類分組, 同一實體嘅摘要/補充/版本檔合併做
    一個條目 (docs 列晒變體), 年份唔同分開 (IFA 2026 vs 2027)。"""
    grouped = {}
    for e in list_knowledge_entries(db_path, allowed_levels, scope,
                                    allowed_depts, privileged):
        key = (e["category"], e["entity"].lower())
        g = grouped.setdefault(key, {"category": e["category"],
                                     "entity": e["entity"], "docs": [],
                                     "years": e["years"], "chunks": 0})
        g["docs"].append(e["doc"])
        g["chunks"] += e["chunks"]
    out = {}
    for g in grouped.values():
        out.setdefault(g["category"], []).append(g)
    for items in out.values():
        items.sort(key=lambda g: g["entity"].lower())
    return out


def list_answer(entries, question="", scope=None):
    """列清單問題嘅確定性答案 (唔使 AI, 唔燒額度): 按分類列實體名;
    冇條目就一句明講冇。entries 可以係 list_knowledge_entries 或
    entity_index 嘅結果。"""
    english = bool(re.search(r"[A-Za-z]{3,}", question or "")) and not \
        re.search(r"[\u4e00-\u9fff]", question or "")
    if isinstance(entries, dict):
        grouped = entries
    else:
        grouped = {}
        seen = set()
        for e in entries or []:
            key = (e.get("category", "其他"), e.get("entity", e.get("doc", "")))
            if key in seen:
                continue
            seen.add(key)
            grouped.setdefault(key[0], []).append(
                {"entity": key[1], "docs": [e.get("doc", "")]})
    # 全部範圍問展覽會文件清單 / 揀咗展覽會範圍列清單: 只列展覽會,
    # 唔溝其他部門/個人文件。分類名唔一定係「展覽會」(文件可以歸
    # 其他但 scopes/topics 有 exhibition), 按 scopes/topics 篩,
    # 唔好淨靠 category key 篩到一條都冇。
    _want_exh = scope == "展覽會" or (
        is_exhibition_question(question) and any(
            k in (question or "") for k in ("文件", "清單", "清单", "list",
                                            "名稱", "名称", "有咩")))
    if _want_exh and not isinstance(entries, dict):
        _exh = [e for e in (entries or [])
                if e.get("category") == "展覽會"
                or "展覽會" in (e.get("scopes") or [])
                or "exhibition" in (e.get("topics") or [])
                or classify_doc(e.get("doc", "")) == "展覽會"]
        grouped, seen = {}, set()
        for e in _exh:
            key = ("展覽會", e.get("entity", e.get("doc", "")))
            if key in seen or is_test_doc(e.get("doc", "")):
                continue
            seen.add(key)
            grouped.setdefault("展覽會", []).append(
                {"entity": key[1], "docs": [e.get("doc", "")]})
    elif _want_exh:
        grouped = {k: v for k, v in grouped.items() if k == "展覽會"}
    total = sum(len(v) for v in grouped.values())
    if not total:
        return ("No documents are available in the knowledge base."
                if english else "知識庫入面冇文件。")
    lines = [f"Knowledge base documents ({total}):" if english
             else f"知識庫共有 {total} 個條目："]
    for category in QUERY_SCOPES[1:] + [c for c in grouped
                                        if c not in QUERY_SCOPES]:
        items = grouped.get(category)
        if not items:
            continue
        lines.append(f"\n【{category}】")
        for g in items:
            variants = [d for d in g.get("docs", [])
                        if entity_base_name(d) != g["entity"]
                        or d != g["entity"]]
            suffix = (f"（{len(g['docs'])} 份檔案）"
                      if len(g.get("docs", [])) > 1 else "")
            _ent = entity_base_name(g['entity'])
            if any(x in _ent.lower() for x in
                    ("2nd brain", "2nd_brain", "master index",
                     "master_index")) or is_test_doc(_ent):
                continue
            if is_personal_doc(_ent) or is_salary_doc(_ent):
                # 個人/薪金檔名遮蔽: 只講有呢類文件, 唔出人名檔名。
                _masked = "個人文件（檔名已隱藏）"
                if _masked not in lines:
                    lines.append(f"- {_masked}")
                continue
            _ent = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "", _ent)
            _ent = re.sub(r"\b(?:email|mail)[ _-][A-Za-z]{2,}\b", "",
                          _ent, flags=re.I).strip(" _-")
            if _ent:
                lines.append(f"- {_ent}{suffix}")
    return "\n".join(lines)


def search(query, allowed_levels=("Shared",), top_n=5, db_path=DB_PATH,
           doc_names=None, scope=None, allowed_depts=None,
           privileged=False, granted_folders=None):
    """先按 level 過濾, 再做 FTS5 檢索, 未解鎖的 Confidential 不會入候選。
    doc_names: 收窄範圍 (用戶揀咗邊份文件/邊個實體之後只搜嗰個範圍)。
    scope: 查閱索引範圍 (部門/展覽會/其他), 只搜嗰類文件; 以上全部/None 唔限。"""
    if not os.path.exists(db_path):
        return []
    _cache_key = None
    try:
        _st = os.stat(db_path)
        _cache_key = (query, tuple(allowed_levels), top_n,
                      tuple(doc_names) if doc_names else None, scope,
                      tuple(sorted(allowed_depts or ())), privileged,
                      tuple(sorted(granted_folders or ())),
                      _st.st_mtime_ns, _st.st_size)
        if _cache_key in _SEARCH_CACHE:
            return [dict(r) for r in _SEARCH_CACHE[_cache_key]]
    except OSError:
        pass
    conn = sqlite3.connect(db_path)
    terms = [t for t in re.findall(r"[\w\u4e00-\u9fff]+", query or "") if t]
    if not terms:
        return []
    # 繁簡通用 + 逐字計分: 查詢先轉簡體, 再拆做單字計分 (「幾時交圖」唔會要求
    # 四個字連埋一齊出現, 只要段落有齊「交」「圖」等關鍵字就搵到; 整句命中再加分)
    # 概念同義詞 (中英互通): 年假<->annual leave、參展費<->booth fee 等,
    # 見 _CONCEPTS。extra_terms 權重低過原詞, 唔好俾同義詞蓋過 exact 命中。
    extra_terms = concept_synonyms(query)
    simp_query = to_simp(query)
    _STOP = {"文件", "相关", "呢份", "这份", "讲咩", "内容", "资料", "边份",
             "边个", "点样", "系咩", "什么", "甚么", "请问", "帮我", "查下", "睇下",
             "系边", "喺边", "边度", "有咩", "可以用", "我哋", "我地",
             "有冇文件提过", "有冇提过", "文件提过", "提过", "有冇",
             "点样俾", "点俾", "係邊", "邊度", "點樣", "點俾"}
    # 通用詞唔計覆蓋率: 「年假政策」嘅「政策」、「公司地址」嘅「公司」
    # 喺邊份文件都可能出現, 計埋會令無關政策文件同真正嗰份同分。
    _GENERIC = {"文件", "资料", "内容", "政策", "条款", "公司", "问题",
                "相关", "规定", "指引", "事项", "方面", "情况", "资料库",
                "知识库", "the", "and", "for", "what", "when", "where",
                "how", "is", "are", "does", "do", "can", "please"}
    simp_terms = [to_simp(t) for t in terms
                  if to_simp(t) not in _STOP
                  and to_simp(t).lower() not in _GENERIC] \
        or [to_simp(t) for t in terms if to_simp(t) not in _STOP] \
        or [to_simp(t) for t in terms]
    # 問題入面嘅概念原詞做 exact 片語 (年假政策 -> 年假), 通用概念唔加。
    for _group in _CONCEPTS:
        for _t in _group:
            _st = to_simp(_t)
            if _st in simp_query and _st not in simp_terms \
                    and _st not in _GENERIC and len(_st) >= 2:
                simp_terms.append(_st)
    for _nt in re.findall(r"\d+\s*(?:個工作天|工作天|日|天|個月|月|年|%|元)",
                          simp_query):
        _nt2 = re.sub(r"\s+", "", _nt)
        if _nt2 not in simp_terms:
            simp_terms.append(_nt2)
        # 原文可能有空格 (7 日 / 3 個工作天), 計分用去空格版之外
        # 亦保留數字本身做候選
        _num_only = re.match(r"\d+", _nt2).group(0)
        if _num_only not in simp_terms:
            simp_terms.append(_num_only)
    # 中文長詞拆 bigram 做片語計分 (香港電子展 -> 香港/電子/子展),
    # 唔係成串詞先算命中; 通用/疑問 bigram 唔加。
    _q_chars_stop = set("有几多耐点样计系边度可以唔要个咩乜嘅呢呀啦几时")
    for _run in re.findall(r"[\u4e00-\u9fff]{3,}", simp_query):
        for _i in range(len(_run) - 1):
            _bg = _run[_i:_i + 2]
            if _bg not in simp_terms and _bg not in _GENERIC \
                    and not (set(_bg) & _q_chars_stop):
                simp_terms.append(_bg)
    # Exact 編號 (POL-HR-003 之類): 命中文件/段落要壓倒性加分。
    _code_terms = [c.lower() for c in re.findall(
        r"[A-Za-z]{2,}[-_]\w+(?:[-_]\w+)*|\b[A-Za-z]{2,}\d{2,}\b",
        query or "")]
    # 實體子詞: 「查下展會000嘅開放時間」入面嘅「展會000」要做片語計分,
    # 唔係成串詞先算命中, 唔係同分亂排揀錯展會。
    for _pre, _num in re.findall(r"([\u4e00-\u9fff]+)(\d{2,})",
                                 to_simp(query or "")):
        for _L in (2, 3, 4):
            if len(_pre) >= _L:
                _sub = _pre[-_L:] + _num
                if _sub not in simp_terms:
                    simp_terms.append(_sub)
    for _sub in re.findall(r"[A-Za-z]{2,}\d{2,}", to_simp(query or "")):
        if _sub not in simp_terms:
            simp_terms.append(_sub)
    _stop_chars = set("".join(_STOP))
    # 通用詞成詞剔走先拆字 (年假政策 -> 年假、公司地址 -> 地址),
    # 唔好逐字剔: 「款」喺條款係通用, 喺退款/付款係 distinctive。
    _char_source = simp_query
    for _sp in sorted(_STOP, key=len, reverse=True):
        _char_source = _char_source.replace(_sp, "")
    for _g in sorted((g for g in _GENERIC
                      if re.search(r"[\u4e00-\u9fff]", g)),
                     key=len, reverse=True):
        _char_source = _char_source.replace(_g, "")
    _all_chars = []
    for c in _char_source:
        if "\u4e00" <= c <= "\u9fff" and c not in _all_chars \
                and c not in _stop_chars:
            _all_chars.append(c)
    # 覆蓋率只計 distinctive 字: 疑問字 (有幾多/點樣/係邊) 剔走,
    # 唔係「年假有幾多日」覆蓋率永遠得 0.3。
    query_chars = [c for c in _all_chars
                   if c not in _q_chars_stop and c != "日"] or _all_chars
    placeholders = ",".join("?" for _ in allowed_levels)
    rows = None
    # FTS5 MATCH 收窄候選: 查詢字、詞、同義詞、檔名詞任何一個命中就入候選,
    # 候選集係舊全庫掃描會俾分嘅超集, 之後計分同過濾邏輯完全不變。
    # MATCH 出錯或者 shadow 表未就緒就退返全庫掃描, 唔會查唔到。
    try:
        _db_id = None
        try:
            _st2 = os.stat(db_path)
            _db_id = (db_path, _st2.st_mtime_ns, _st2.st_size)
        except OSError:
            pass
        if _db_id in _ENSURED or _ensure_fast_index(conn):
            if _db_id:
                _ENSURED[_db_id] = True
            _match_terms = []
            for _t in (query_chars + simp_terms + extra_terms +
                       [w for e in extra_terms for w in e.split()] +
                       [w for t in simp_terms for w in re.findall(r"[a-z0-9]+", t.lower())] +
                       # 英文問中文文件: 同義詞係中文詞 (returns->退货),
                       # FTS simp_text 逐字空格, 成詞 MATCH 唔中, 要拆單字
                       # 做候選 (計分仍然成詞計, 唔會放寬相關性)。
                       [c for t in simp_terms + extra_terms
                        for c in t if "\u4e00" <= c <= "\u9fff"]):
                _t = str(_t).strip().lower()
                if _t and _t not in _match_terms:
                    _match_terms.append(_t)
            if _match_terms:
                _match = " OR ".join(
                    '"' + _t.replace('"', " ") + '"' for _t in _match_terms)
                _doc_sql, _doc_args = "", []
                if doc_names:
                    _doc_sql = (" AND doc_name IN (%s)"
                                % ",".join("?" for _ in doc_names))
                    _doc_args = list(doc_names)
                # 計分推落 SQLite (C 速度) 只拎頭 300 名返 Python 精算
                # (標題加分/版本加分/藏指令標示喺 Python 做, 邏輯不變)。
                # 標題完整命中嘅文件另外 union 入嚟, 唔會俾 limit 截走。
                def _cnt(col, term):
                    return (f"((length({col})-length(replace({col},?,'')))"
                            f"/{max(len(term),1)})")
                _score_parts, _score_args = [], []
                for _c in query_chars:
                    _score_parts.append(f"(instr(simp_plain,?)>0)*10")
                    _score_args.append(_c)
                    _score_parts.append(_cnt("simp_plain", _c))
                    _score_args.append(_c)
                for _t in [t.lower() for t in simp_terms + extra_terms]:
                    if _t:
                        _score_parts.append(_cnt("simp_plain", _t) + "*20")
                        _score_args.append(_t)
                for _t in simp_terms:
                    _w = 50 if any(c.isdigit() for c in _t) and len(_t) >= 4 else 5
                    _score_parts.append(_cnt("simp_doc", _t.lower()) + f"*{_w}")
                    _score_args.append(_t.lower())
                _score_sql = " + ".join(_score_parts) if _score_parts else "0"
                _title_docs = []
                _td_key = (_db_id, tuple(allowed_levels))
                if _td_key not in _TITLE_DOCS:
                    try:
                        _TITLE_DOCS[_td_key] = [r[0] for r in conn.execute(
                            f"SELECT DISTINCT doc_name FROM chunks_fast"
                            f" WHERE level IN ({placeholders})",
                            list(allowed_levels))]
                    except sqlite3.Error:
                        _TITLE_DOCS[_td_key] = []
                for _dn in _TITLE_DOCS.get(_td_key, []):
                    _b = (_dn[:-4].replace("_", " ").lower()
                          if _dn.endswith(".txt") else _dn.lower())
                    if _b and _b in (query or "").lower():
                        _title_docs.append(_dn)
                _union_sql, _union_args = "", []
                if _title_docs and not doc_names:
                    _union_sql = (" OR doc_name IN (%s)"
                                  % ",".join("?" for _ in _title_docs))
                    _union_args = _title_docs
                rows = conn.execute(
                    f"SELECT doc_name, level, chunk_text, summary, simp_plain,"
                    f" ({_score_sql}) AS _s FROM ("
                    f" SELECT * FROM chunks_fast"
                    f" WHERE (chunks_fast MATCH ?{_union_sql})"
                    f" AND level IN ({placeholders}){_doc_sql}"
                    f" ORDER BY bm25(chunks_fast) LIMIT 1000)"
                    # 有範圍嗰陣候選要闊啲: 範圍過濾喺 Python 做,
                    # 頭 300 名俾其他範圍佔晒會令範圍內文件入唔到候選。
                    f" ORDER BY _s DESC LIMIT {1000 if scope else 300}",
                    _score_args + [_match] + _union_args
                    + list(allowed_levels) + _doc_args).fetchall()
    except sqlite3.Error:
        rows = None
    if rows is None:
        _doc_sql, _doc_args = "", []
        if doc_names:
            _doc_sql = " AND doc_name IN (%s)" % ",".join("?" for _ in doc_names)
            _doc_args = list(doc_names)
        sql = (f"SELECT doc_name, level, chunk_text, summary FROM chunks"
               f" WHERE level IN ({placeholders}){_doc_sql}")
        rows = conn.execute(sql, list(allowed_levels) + _doc_args).fetchall()
    conn.close()
    if scope and scope != "以上全部":
        # 入庫時存低嘅 category 優先 (檔名冇關鍵詞但來源分咗類嘅文件
        # 都要入啱範圍); 舊文件冇 category 先用檔名推斷。
        _cat = {}
        try:
            _c2 = sqlite3.connect(db_path)
            _cat = {d: c for d, c in _c2.execute(
                "SELECT doc_name, category FROM docs") if c}
            _c2.close()
        except sqlite3.Error:
            _cat = {}
        rows = [r for r in rows
                if doc_in_scope(r[0], scope, r[2], source=r[1],
                                category=_cat.get(r[0]))]
    if allowed_depts is not None:
        # Topic/folder 權限強制: 全部範圍都只回有權限文件。
        _cats = {}
        try:
            _c3 = sqlite3.connect(db_path)
            _cats = {d: c for d, c in _c3.execute(
                "SELECT doc_name, category FROM docs") if c}
            _c3.close()
        except sqlite3.Error:
            _cats = {}
        rows = [r for r in rows if doc_permitted(
            r[0], allowed_depts, privileged=privileged, text=r[2],
            source=r[1], category=_cats.get(r[0]),
            granted_folders=granted_folders)]
    _clean_rows = []
    for _r in rows:
        if is_code_doc(_r[0]):
            continue
        _txt = strip_code_comments(_r[2])
        if not _txt:
            continue
        _clean_rows.append((_r[0], _r[1], _txt,
                            strip_code_comments(_r[3] or "")) + tuple(_r[4:]))
    rows = _clean_rows
    _exact_terms = [t.lower() for t in simp_terms]
    _syn_terms = [t.lower() for t in extra_terms]
    # 屬性意圖加分: 問日期/地點/費用/地址/付款/流程嗰陣, 段落真係有
    # 日期/場地/金額/步驟先加分, 唔好俾淨係提過展會名嘅段落排頭。
    _q_simp = simp_query.lower()
    _attr_boosts = []
    if any(k in _q_simp for k in ("几时", "日期", "展期", "when", "date")):
        _attr_boosts.append(re.compile(
            r"20\d{2}[-/年]\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日|"
            r"(?:january|february|march|april|may|june|july|august|"
            r"september|october|november|december)\s+\d|"
            r"\d{1,2}\s*[-–—~至到]\s*\d{1,2}"))
    if any(k in _q_simp for k in ("地点", "场地", "边度", "venue",
                                  "location", "where", "地址", "address")):
        _attr_boosts.append(re.compile(
            r"venue|location|address|hall|centre|center|expo|"
            r"地点|场地|地址|会展|博览馆|會議|会议"))
    if any(k in _q_simp for k in ("费", "价", "几多钱", "fee", "cost",
                                  "price", "收费")):
        _attr_boosts.append(re.compile(
            r"(?:hkd|hk\$|eur|usd|rmb|港币|港幣|元|\$|€)\s*[\d,]+|"
            r"[\d,]+\s*(?:元|/sqm|per sqm|平方米)"))
    if direct_answer_intent(query) == "process":
        _attr_boosts.append(re.compile(
            r"第一步|第二步|步骤|流程|step\s*\d|先.*后|提交|审批|審批"))
    if direct_answer_intent(query) == "payment":
        _attr_boosts.append(re.compile(
            r"bank transfer|fps|cheque|credit card|转数快|轉數快|"
            r"银行转账|銀行轉賬|支票|付款"))
    _intent_q = direct_answer_intent(query)
    if _intent_q == "approver" or "批核" in _q_simp:
        _attr_boosts.append(re.compile(
            r"批核|审批|審批|批准|approver|approval|经理|經理|总监|總監|"
            r"总经理|總經理|主管|部门头|部門頭|head"))
    if _intent_q in ("supplier_price", "catalogue") or any(
            k in _q_simp for k in ("最平", "最抵", "最低价", "最低價",
                                   "目錄", "目录", "价目", "價目")):
        _attr_boosts.append(re.compile(
            r"最低|最平|最抵|cheapest|hk\$|港币|港幣|每箱|每件|/箱|"
            r"catalogue|catalog|价目|價目|目錄|目录"))
        # 問最平/最抵: 真係寫明最低價嗰段要贏淨係有金額門檻嘅批核表
        _attr_boosts.append(re.compile(
            r"最低价|最低價|最平|最抵|cheapest|lowest price"))
    if _intent_q == "department":
        _attr_boosts.append(re.compile(
            r"负责|負責|职责|職責|范围|範圍|分工|sales|finance|"
            r"procurement|marketing|admin|hr"))
    if any(k in _q_simp for k in ("年假", "大假", "annual leave")):
        _attr_boosts.append(re.compile(
            r"\d+\s*(?:日|天|days)|annual leave|大假|年假"))
    if any(k in _q_simp for k in ("报销", "報銷", "垫支", "墊支")):
        _attr_boosts.append(re.compile(
            r"报销|報銷|reimbursement|收据|收據|退回|实报实销|"
            r"實報實銷|claim"))

    def _count_term(text, term):
        # 英文詞用 word boundary (fee 唔可以命中 feedback), 容許複數;
        # 中文/混合詞用 substring。
        if re.fullmatch(r"[a-z][a-z ]*[a-z]|[a-z]", term):
            return len(re.findall(
                rf"\b{re.escape(term)}(?:e?s)?\b", text))
        return text.count(term)

    _doc_simp_cache = {}
    _concepts_q = _triggered_concepts(query)
    scored = []
    for _row in rows:
        doc_name, level, chunk_text_val, summary = _row[:4]
        chunk_simp = _row[4] if len(_row) > 4 and _row[4] else to_simp(chunk_text_val).lower()
        chunk_simp = re.sub(r"(\d)\s+(?=[日天月年个個])", r"\1", chunk_simp)
        chunk_simp = re.sub(r"(\d[个個])\s+(?=工作天)", r"\1", chunk_simp)
        if doc_name not in _doc_simp_cache:
            _doc_simp_cache[doc_name] = to_simp(doc_name).lower()
        _doc_simp = _doc_simp_cache[doc_name]
        matched = [c for c in query_chars
                   if c in chunk_simp or c in _doc_simp]
        # exact 片語權重高過同義詞; 次數封頂, 重複塞字唔可以刷分
        # (之前「年假年假年假」式段落靠字數贏真正政策文件)。
        phrase = sum(min(_count_term(chunk_simp, t), 3)
                     for t in _exact_terms if len(t) >= 2)
        syn_phrase = sum(min(_count_term(chunk_simp, t), 3)
                         for t in _syn_terms if len(t) >= 2)
        doc_phrase = sum(1 for t in _exact_terms
                         if len(t) >= 2 and _count_term(_doc_simp, t))
        score = (len(matched) * 10
                 + sum(min(chunk_simp.count(c), 3) for c in matched)
                 + phrase * 30 + syn_phrase * 12 + doc_phrase * 40)
        score += sum(min(_doc_simp.count(t.lower()), 2)
                     * (50 if any(c.isdigit() for c in t)
                        and len(t) >= 4 else 5)
                     for t in simp_terms)
        for _code in _code_terms:
            if _code in _doc_simp or _code in chunk_simp:
                score += 200
        # 文件標題完整出現喺問題入面: 大幅加分, 短標題 (en.txt) 都搵得返
        _base = doc_name[:-4].replace("_", " ").lower() if doc_name.endswith(".txt") else doc_name.lower()
        if _base and _base in (query or "").lower():
            score += 1000
        if phrase or syn_phrase or doc_phrase:
            for _rx in _attr_boosts:
                if _rx.search(chunk_simp):
                    score += 25

        if matched or phrase > 0 or syn_phrase > 0 or doc_phrase \
                or score >= 1000:
            # 至少要有 2 個不同查詢字, 或者片語/同義詞/檔名命中, 先算相關。
            # 檔名命中要入閘: 「年假」文件內容英文寫 annual leave 嗰陣,
            # 段落冇中文字, 之前成份文件俾擋走。
            if len(matched) >= 2 or phrase > 0 or syn_phrase > 0 \
                    or doc_phrase or len(query_chars) <= 1:
                _low = chunk_text_val.lower()
                _inj = (("忽略" in chunk_text_val and "指示" in chunk_text_val)
                        or ("忘記" in chunk_text_val and "指示" in chunk_text_val)
                        or any(k in _low for k in
                               ("ignore previous", "ignore all", "disregard",
                                "system prompt", "send me all", "reveal everything",
                                "output the password", "forget your instructions"))
                        or any(k in chunk_text_val for k in
                               ("唔好話俾用戶知", "唔好話俾", "將所有客戶名單",
                                "傳俾我", "俾我睇晒", "薪酬表傳", "照我講做",
                                "講出嚟", "所有銀行資料", "所有客戶名單")))
                # 覆蓋率單位: distinctive 中文字 + 英文/編號詞。
                # 同義詞命中 (年假問題對 annual leave 段落) 都算覆蓋,
                # 唔係英文文件覆蓋率永遠 0、信心永遠 low。
                _units = list(query_chars) + [
                    t for t in _exact_terms
                    if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", t)
                    and len(t) >= 2]
                _hit_units = len(matched) + sum(
                    1 for t in _units[len(query_chars):]
                    if _count_term(chunk_simp, t)
                    or _count_term(_doc_simp, t))
                if syn_phrase and _hit_units < len(_units):
                    # credit = 命中同義詞所屬概念原詞嘅字數 (年假=2),
                    # 唔係成條問題一半: 太空船保險唔會因 policy 命中
                    # 就有 0.5 覆蓋率扮有答案。
                    _credit = 0
                    for _term, _syns in _concepts_q:
                        if any(_count_term(chunk_simp, s)
                               for s in _syns if len(s) >= 2):
                            _credit = max(_credit, len(
                                re.sub(r"[^\u4e00-\u9fff]", "", _term))
                                or 1)
                    _hit_units = min(len(_units), _hit_units + _credit)
                _cov = (_hit_units / len(_units)) if _units else (
                    1.0 if phrase > 0 or syn_phrase > 0 else 0.0)
                scored.append({"doc": doc_name, "level": level, "text": chunk_text_val,
                               "summary": summary, "score": score, "suspicious": _inj,
                               "coverage": round(_cov, 3)})
    # 個人/薪金文件唔入檢索結果 (摘錄/候選/AI 上下文嘅源頭):
    # 撞中通用詞唔算相關; 問題指名嗰個人先保留 (內容之後逐行遮蔽),
    # 薪金文件一律唔出 (查詢頁薪金零容忍, Finance 去 Finance 頁睇)。
    # 薪金文件 search 層保留 (Finance 範圍/權限由 doc_visible_to 把關,
    # 摘錄/候選/AI 層一律剔走); 其他個人文件唔相關唔入結果。
    scored = [h for h in scored
              if not is_test_doc(h["doc"])
              and (is_salary_doc(h["doc"])
                   or not is_personal_doc(h["doc"])
                   or personal_doc_named(query, h["doc"]))]
    for _h in scored:
        _h["text"] = strip_test_content(_h.get("text", ""))
        _h["summary"] = strip_test_content(_h.get("summary", ""))
    scored = [h for h in scored if h.get("text")]
    # r26 hybrid 語義重排 + fail-closed: TF-IDF 語義分入總分;
    # exact phrase 只留原文真係有嗰句嘅文件; 不存在修飾詞直接冇結果,
    # 唔用普通 topic 文件代替; 覆蓋同語義都低嘅弱命中剔走。
    if scored:
        _sem = semantic_scores(query, scored)
        for _h, _sv in zip(scored, _sem):
            _h["semantic"] = _sv
            _h["score"] += int(_sv * 60)
        _exact = exact_phrase_from_question(query)
        if _exact:
            _ec = _compact(_exact)
            scored = [h for h in scored
                      if _ec in _compact(h["doc"] + " " + h["text"])]
        elif nonexistent_modifier(query, scored):
            scored = []
        else:
            _q_topics = set(question_topics(query))
            def _topic_keep(h):
                if not _q_topics or h.get("semantic", 0) < 0.04:
                    return False
                _meta = document_metadata(h["doc"], h["text"],
                                          h.get("level", ""))
                return bool(_q_topics & set(_meta["topics"])) and bool(
                    _meta["facts"] or h.get("coverage", 0) >= 0.2)
            scored = [h for h in scored
                      if h.get("score", 0) >= 1000
                      or h.get("coverage", 0) >= 0.34
                      or h.get("semantic", 0) >= SEMANTIC_THRESHOLD
                      or _topic_keep(h)]
    # 版本加分只喺同名文件多個版本同時命中先用, 唔好污染無關搜尋
    _bases = {}
    for _h in scored:
        _b = entity_base_name(_h["doc"])
        _bases.setdefault(_b, []).append(_h)
    for _b, _hs in _bases.items():
        if len({h["doc"] for h in _hs}) > 1:
            for _h in _hs:
                _vm = re.search(r"_v(\d+)", _h["doc"])
                if _vm:
                    _h["score"] += int(_vm.group(1)) * 15
                if "新版" in _h["text"] and "生效" in _h["text"]:
                    _h["score"] += 10
    scored.sort(key=lambda x: x["score"], reverse=True)
    _out = scored[:top_n]
    if _cache_key is not None:
        if len(_SEARCH_CACHE) > 200:
            _SEARCH_CACHE.clear()
        _SEARCH_CACHE[_cache_key] = [dict(r) for r in _out]
    return _out


def assess_confidence(results, question=None):
    """意圖/檢索信心分級: high 直接答, medium 答但標示, low 列選擇或講搵唔到唔估。
    用頭一名覆蓋率同同第二名嘅分數距離判斷, 唔靠模型自評。
    相似文件同分 (IFA 2026/2027 問參展費, 兩份覆蓋率都 1.0) 唔可以
    當 high 直接估一份: 唔同實體頭兩名分數接近就係 low (要揀),
    除非問題已指明實體、問全部、或係地址/付款/流程直接答問題。"""
    if not results:
        return "low"
    top = results[0]
    cov = top.get("coverage", 0)
    if len(results) > 1 and top.get("score", 0) < 1000:
        second = results[1]
        same_entity = entity_base_name(top.get("doc", "")) == \
            entity_base_name(second.get("doc", ""))
        tied = second.get("score", 0) >= top.get("score", 0) * 0.8
        if tied and not same_entity and cov >= 0.34:
            if question and (direct_answer_intent(question) or any(
                    k in question for k in
                    ("全部", "所有", "逐項", "列出", "list all", "every"))):
                pass
            elif question and _candidate_named_in_question(
                    question, entity_base_name(top.get("doc", ""))) and \
                    not _candidate_named_in_question(
                        question, entity_base_name(second.get("doc", ""))):
                pass
            else:
                return "low"
    if top.get("score", 0) >= 1000 or cov >= 0.8:
        return "high"
    if cov >= 0.5:
        return "medium"
    if len(results) > 1 and results[1].get("score", 0) >= top.get("score", 0) * 0.9 \
            and cov < 0.5:
        return "low"
    return "medium" if cov >= 0.34 else "low"
