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
    # FTS5 query: 將 query 拆字, 用 OR 連接, 支援中文單字
    terms = [t for t in re.findall(r"[\w\u4e00-\u9fff]+", query or "") if t]
    if not terms:
        return []
    # 簡單做法: 用 LIKE 做後備 + FTS5, 確保中文都搵到
    placeholders = ",".join("?" for _ in allowed_levels)
    sql = f"SELECT doc_name, level, chunk_text, summary FROM chunks WHERE level IN ({placeholders})"
    rows = conn.execute(sql, list(allowed_levels)).fetchall()
    conn.close()
    scored = []
    for doc_name, level, chunk_text_val, summary in rows:
        score = sum(chunk_text_val.count(t) for t in terms)
        # 亦計 doc_name 命中
        score += sum(doc_name.count(t) * 2 for t in terms)
        if score > 0:
            scored.append({"doc": doc_name, "level": level, "text": chunk_text_val,
                           "summary": summary, "score": score})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_n]
