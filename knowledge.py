"""
知識索引: SQLite FTS5 關鍵字檢索 + 切片
原則: 入庫嗰陣做一次, 問嗰陣只查索引, 唔好重讀成份 PDF。
Confidential 內容有獨立 level 欄位, 搜尋前先按權限過濾, 未解鎖完全唔會出現。
"""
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


def init_db(db_path=DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
            doc_name, level, chunk_text, summary, tokenize='unicode61'
        )
    """)
    conn.execute("CREATE TABLE IF NOT EXISTS docs(doc_name TEXT PRIMARY KEY, level TEXT, source TEXT)")
    conn.commit()
    return conn


def make_summary(text, length=50):
    # ~50 字: 時、人、內容概述, 簡單版取頭 50 字
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean[:length] + ("..." if len(clean) > length else "")


def index_text(doc_name, text, level="Shared", source="manual", db_path=DB_PATH):
    """level: Shared 或 Confidential"""
    conn = init_db(db_path)
    conn.execute("DELETE FROM chunks WHERE doc_name=?", (doc_name,))
    conn.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?)", (doc_name, level, source))
    for chunk in chunk_text(text):
        conn.execute("INSERT INTO chunks(doc_name, level, chunk_text, summary) VALUES (?,?,?,?)",
                     (doc_name, level, chunk, make_summary(chunk)))
    conn.commit()
    conn.close()
    return len(chunk_text(text))


def search(query, allowed_levels=("Shared",), top_n=5, db_path=DB_PATH):
    """先按 level 過濾, 再做 FTS5 檢索, 未解鎖的 Confidential 不會入候選"""
    if not os.path.exists(db_path):
        return []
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
                "圖紙": ["drawing"], "交圖": ["drawing submission"]}
    extra_terms = []
    for k, vs in SYNONYMS.items():
        if k in (query or ""):
            extra_terms.extend(vs)
    simp_query = to_simp(query)
    _STOP = {"文件", "相关", "呢份", "这份", "讲咩", "内容", "资料", "边份",
             "边个", "点样", "系咩", "什么", "甚么", "请问", "帮我", "查下", "睇下"}
    simp_terms = [to_simp(t) for t in terms if to_simp(t) not in _STOP] or [to_simp(t) for t in terms]
    _stop_chars = set("".join(_STOP))
    query_chars = []
    for c in simp_query:
        if "\u4e00" <= c <= "\u9fff" and c not in query_chars and c not in _stop_chars:
            query_chars.append(c)
    placeholders = ",".join("?" for _ in allowed_levels)
    sql = f"SELECT doc_name, level, chunk_text, summary FROM chunks WHERE level IN ({placeholders})"
    rows = conn.execute(sql, list(allowed_levels)).fetchall()
    conn.close()
    scored = []
    for doc_name, level, chunk_text_val, summary in rows:
        chunk_simp = to_simp(chunk_text_val)
        matched = [c for c in query_chars if c in chunk_simp]
        phrase = sum(chunk_simp.lower().count(t.lower()) for t in simp_terms + extra_terms)
        score = len(matched) * 10 + sum(chunk_simp.count(c) for c in matched) + phrase * 20
        # 亦計 doc_name 命中
        score += sum(to_simp(doc_name).lower().count(t.lower()) * (50 if any(c.isdigit() for c in t) and len(t) >= 4 else 5) for t in simp_terms)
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
                scored.append({"doc": doc_name, "level": level, "text": chunk_text_val,
                               "summary": summary, "score": score, "suspicious": _inj})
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
    return scored[:top_n]
