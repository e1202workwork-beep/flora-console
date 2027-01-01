"""
知識索引: SQLite FTS5 關鍵字檢索 + 切片
原則: 入庫嗰陣做一次, 問嗰陣只查索引, 唔好重讀成份 PDF。
Confidential 內容有獨立 level 欄位, 搜尋前先按權限過濾, 未解鎖完全唔會出現。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.01-r6"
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
    ("展覽會", ("展覽", "展会", "展會", "exhibition", "expo", "trade fair",
                "booth", "攤位", "展台", "ifa", "messe", "fair_")),
    # 薪金/出糧歸 Finance (payroll 只俾 Finance, 見權限規則), 唔好跌入
    # HR 或「其他」俾冇權限嘅人喺全部範圍搜到。
    ("Finance", ("finance", "財務", "财务", "invoice", "收款", "付款",
                 "bank", "銀行", "银行", "做賬", "做账", "accounting",
                 "付款方式", "付款條款", "payment method",
                 "payment terms", "薪金", "薪酬", "工資", "工资",
                 "人工", "salary", "payroll", "出糧", "出粮")),
    ("HR", ("hr_", "hr/", "人力", "員工", "员工", "考勤", "假期",
            "mpf", "強積金", "强积金", "入職", "入职")),
    ("Procurement", ("procurement", "採購", "采购", "入貨", "入货",
                     "出貨", "出货", "supplier", "供應商", "供应商")),
    ("Marketing", ("marketing", "市場推廣", "市场推广", "宣傳", "宣传",
                   "campaign", "廣告", "广告")),
    ("Admin", ("admin", "行政", "合約", "合约", "contract", "租約", "租约",
               "公司地址", "辦公室地址", "办公室地址", "company address",
               "office address")),
    ("Sales", ("sales", "銷售", "销售", "crm", "訂單", "订单", "客戶",
               "客户", "quotation", "報價", "报价")),
]


def classify_doc(doc_name, source=""):
    """文件歸邊個查閱範圍。檔名/來源有關鍵詞先歸類, 冇就「其他」。"""
    hay = to_simp(f"{doc_name or ''} {source or ''}").lower()
    for scope, kws in _SCOPE_KEYWORDS:
        if any(to_simp(k).lower() in hay for k in kws):
            return scope
    return "其他"


def scope_options(allowed_depts):
    """俾用戶揀嘅範圍清單: 以上全部 + 有權限部門 + 展覽會 + 其他。
    冇權限部門唔出現, 唔洩露存在。"""
    allowed = set(allowed_depts or [])
    return (["以上全部"] + [d for d in QUERY_DEPTS if d in allowed]
            + ["展覽會", "其他"])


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


def doc_visible_to(doc_name, allowed_depts, privileged=False):
    """薪金/出糧文件只俾 Finance (或管理員/示範) 睇, 其他文件照舊。
    全部範圍搜尋都要過呢關, 唔可以靠範圍選單隱藏就算。"""
    if privileged or not is_salary_doc(doc_name):
        return True
    return "Finance" in set(allowed_depts or [])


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
    return any(k in q for k in ("展覽", "展览", "展會", "展会",
                                "exhibition", "expo", "trade fair"))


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
    """同一實體嘅摘要/補充檔歸返同一個候選名, 唔好俾用戶揀兩次同一樣。"""
    base = str(name or "").strip()
    if base.lower().endswith(".txt"):
        base = base[:-4]
    for suf in _CAND_SUFFIXES:
        if base.endswith(suf):
            base = base[: -len(suf)]
    return base.strip(" _-")


def _candidate_named_in_question(question, candidate):
    q = (question or "").lower()
    cand = (candidate or "").lower()
    if cand and cand in q:
        return True
    tokens = [t for t in re.findall(r"[a-z]{2,}", cand)
              if t not in _CAND_STOP_TOKENS]
    # 問題寫咗候選嘅 distinctive 英文詞 (例如 IFA) 就算已指明;
    # 中文候選要成串或者頭 4 字出現先算, 避免「展覽」呢類通用詞誤判。
    if tokens and any(t in q for t in tokens):
        return True
    cn = re.sub(r"[^\u4e00-\u9fff]", "", candidate or "")
    return len(cn) >= 4 and cn[:4] in (question or "")


def entity_candidates(question, names, limit=6):
    """兩段式候選實體: 去重 (摘要/補充檔合併)。
    問題已經指明其中一個候選就回空清單 (唔使再揀, 直接答嗰個),
    唔好剩低其他候選又逼用戶揀。"""
    out, seen = [], set()
    for name in names or []:
        base = entity_base_name(name)
        key = base.lower()
        if not base or key in seen:
            continue
        seen.add(key)
        if _candidate_named_in_question(question, base):
            return []
        out.append(base)
        if len(out) >= limit:
            break
    return out


def needs_two_stage(scope, question, candidates, confidence="medium"):
    """係咪要先俾用戶揀實體先答。
    展覽會資料範圍: 有兩個或以上候選展會而問題冇指明邊個, 一律
    先揀 (唔靠信心分級, 信心高都唔可以估邊場); 其他範圍跟舊規則
    信心低先揀。問全部/逐項列出就直接答晒, 唔使揀。"""
    if len(candidates or []) < 2:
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


def chunk_text(text, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    text = re.sub(r"\s+", " ", text or "").strip()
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
    conn = init_db(db_path)
    conn.execute("DELETE FROM chunks WHERE doc_name=?", (doc_name,))
    conn.execute("DELETE FROM chunks_fast WHERE doc_name=?", (doc_name,))
    conn.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?,?)",
                 (doc_name, level, source,
                  category or classify_doc(doc_name, source)))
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


def search(query, allowed_levels=("Shared",), top_n=5, db_path=DB_PATH,
           doc_names=None, scope=None):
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
    SYNONYMS = {"高度": ["height", "maximum booth height"], "展台": ["booth", "stand"],
                "攤位": ["booth", "stand"], "搭建": ["construction", "custom-built"],
                "電力": ["electrical", "electricity"], "電": ["electrical"],
                "按金": ["deposit"], "截止": ["deadline", "before"],
                "高度限制": ["maximum height"], "牆": ["wall"], "封閉牆": ["closed wall"],
                "圖紙": ["drawing"], "交圖": ["drawing submission"],
                # 公司地址/付款方式: 文件可能英文寫, 中文問都要搵到
                "地址": ["address"], "公司地址": ["company address",
                "office address", "address"], "辦公室": ["office"],
                "付款方式": ["payment method", "payment terms",
                "付款條款", "how to pay"], "付款": ["payment"],
                "點樣付款": ["payment method", "how to pay",
                "payment instructions"], "轉賬": ["bank transfer"],
                "支票": ["cheque", "check"], "信用卡": ["credit card"]}
    extra_terms = []
    for k, vs in SYNONYMS.items():
        if k in (query or ""):
            extra_terms.extend(vs)
    simp_query = to_simp(query)
    _STOP = {"文件", "相关", "呢份", "这份", "讲咩", "内容", "资料", "边份",
             "边个", "点样", "系咩", "什么", "甚么", "请问", "帮我", "查下", "睇下",
             "系边", "喺边", "边度", "有咩", "可以用", "我哋", "我地",
             "点样俾", "点俾", "係邊", "邊度", "點樣", "點俾"}
    simp_terms = [to_simp(t) for t in terms if to_simp(t) not in _STOP] or [to_simp(t) for t in terms]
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
    query_chars = []
    for c in simp_query:
        if "\u4e00" <= c <= "\u9fff" and c not in query_chars and c not in _stop_chars:
            query_chars.append(c)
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
                       [w for t in simp_terms for w in re.findall(r"[a-z0-9]+", t.lower())]):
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
                if (_cat.get(r[0]) or classify_doc(r[0])) == scope]
    _phrase_terms = [t.lower() for t in simp_terms + extra_terms]
    _doc_simp_cache = {}
    scored = []
    for _row in rows:
        doc_name, level, chunk_text_val, summary = _row[:4]
        chunk_simp = _row[4] if len(_row) > 4 and _row[4] else to_simp(chunk_text_val).lower()
        matched = [c for c in query_chars if c in chunk_simp]
        phrase = sum(chunk_simp.count(t) for t in _phrase_terms)
        score = len(matched) * 10 + sum(chunk_simp.count(c) for c in matched) + phrase * 20
        # 亦計 doc_name 命中
        if doc_name not in _doc_simp_cache:
            _doc_simp_cache[doc_name] = to_simp(doc_name).lower()
        _doc_simp = _doc_simp_cache[doc_name]
        score += sum(_doc_simp.count(t.lower()) * (50 if any(c.isdigit() for c in t) and len(t) >= 4 else 5) for t in simp_terms)
        # 文件標題完整出現喺問題入面: 大幅加分, 短標題 (en.txt) 都搵得返
        _base = doc_name[:-4].replace("_", " ").lower() if doc_name.endswith(".txt") else doc_name.lower()
        if _base and _base in (query or "").lower():
            score += 1000

        if matched or phrase > 0 or score >= 1000:
            # 至少要有 2 個不同查詢字, 或者整句命中, 先算相關 (避免一個「的」字就中晒)
            if len(matched) >= 2 or phrase > 0 or len(query_chars) <= 1:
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
                _cov = (len(matched) / len(query_chars)) if query_chars else (
                    1.0 if phrase > 0 else 0.0)
                scored.append({"doc": doc_name, "level": level, "text": chunk_text_val,
                               "summary": summary, "score": score, "suspicious": _inj,
                               "coverage": round(_cov, 3)})
    # 版本加分只喺同名文件多個版本同時命中先用, 唔好污染無關搜尋
    _bases = {}
    for _h in scored:
        _b = re.sub(r"_v\d+", "", _h["doc"])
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


def assess_confidence(results):
    """意圖/檢索信心分級: high 直接答, medium 答但標示, low 列選擇或講搵唔到唔估。
    用頭一名覆蓋率同同第二名嘅分數距離判斷, 唔靠模型自評。"""
    if not results:
        return "low"
    top = results[0]
    cov = top.get("coverage", 0)
    if top.get("score", 0) >= 1000 or cov >= 0.8:
        return "high"
    if cov >= 0.5:
        return "medium"
    if len(results) > 1 and results[1].get("score", 0) >= top.get("score", 0) * 0.9 \
            and cov < 0.5:
        return "low"
    return "medium" if cov >= 0.34 else "low"
