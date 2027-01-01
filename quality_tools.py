"""上載後資料質量檢查: 原生抽取質量、重複/版本、分類、缺欄位。
原則: 只俾報告同建議, 刪除/覆蓋/搬移要人逐項批准, 唔自動做。
低質量文字先經零保留 AI 還原 (Confidential 唔經 AI), 原文保留,
AI 文字只幫搜尋, 答案引用來源。冇合規模型就明講, 唔靜靜用會訓練嘅。
"""
import hashlib
import json
import os
import re
import sqlite3
import time

from knowledge import DB_PATH, classify_doc

_GARBLED_RE = re.compile(r"[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]")
_WEIRD_RE = re.compile(r"[^\w\s\u4e00-\u9fff.,;:!?()\[\]{}'\"/@#$%^&*+\-=<>|~`，。、；：？！（）【】「」『』《》〈〉—…·%$]")
_AMOUNT_RE = re.compile(r"(HK\$|HKD|USD|CNY|RMB|\$|金額|总额|總額|total)\s*[:：]?\s*[\d,]+(\.\d+)?", re.I)
_DATE_RE = re.compile(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}")


def content_hash(text):
    norm = re.sub(r"\s+", " ", (text or "")).strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _base_name(name):
    b = os.path.splitext(os.path.basename(name or ""))[0]
    b = re.sub(r"(_v\d+|_final|_new|_old|_copy|\(\d+\)|_\d{8,}.*)$", "", b, flags=re.I)
    return b.strip().lower()


def assess_document(doc_name, text, level="Shared", existing=None):
    text = text or ""
    issues, suggestions = [], []
    n = len(text.strip())
    garbled = len(_GARBLED_RE.findall(text)) + len(_WEIRD_RE.findall(text))
    garbled_ratio = min(garbled / n, 1.0) if n else 1.0
    category = classify_doc(doc_name)
    if n == 0:
        issues.append("抽唔到文字（疑似掃描件/圖片 PDF）")
        suggestions.append("需要 OCR 先查得到；上載前先確認係咪掃描件")
    elif n < 50:
        issues.append(f"文字好少（{n} 字），疑似掃描件或抽取失敗")
    if n and garbled_ratio > 0.15:
        issues.append(f"亂碼比例高（{garbled_ratio:.0%}）")
        suggestions.append("建議 AI 文字還原或重新上載清晰版本")
    elif garbled_ratio > 0.05:
        issues.append(f"有少量亂碼（{garbled_ratio:.0%}）")
    low_name = (doc_name or "").lower()
    if any(k in low_name for k in ("invoice", "發票", "发票", "單據", "单据")):
        if not _AMOUNT_RE.search(text):
            issues.append("疑似 invoice 但搵唔到金額")
        if not _DATE_RE.search(text):
            issues.append("疑似 invoice 但搵唔到日期")
    h = content_hash(text) if n else ""
    dup_of, version_of = [], []
    for e in (existing or []):
        if e.get("doc_name") == doc_name:
            continue
        if h and e.get("hash") == h:
            dup_of.append(e["doc_name"])
        elif _base_name(e.get("doc_name")) == _base_name(doc_name) and _base_name(doc_name):
            version_of.append(e["doc_name"])
    if dup_of:
        issues.append("內容同已入庫文件完全相同：" + "、".join(dup_of[:3]))
        suggestions.append("建議保留一份；刪除要管理員批准，系統唔會自動刪")
    if version_of:
        issues.append("疑似新舊版本並存：" + "、".join(version_of[:3]))
        suggestions.append("建議確認邊份係最新版，舊版加版本標示")
    if category == "其他":
        suggestions.append("分類推斷唔到，歸「其他」；檔名加部門/展覽會關鍵詞會分得準啲")
    if n == 0 or garbled_ratio > 0.15 or dup_of:
        grade = "red"
    elif issues:
        grade = "yellow"
    else:
        grade = "green"
    return {"doc_name": doc_name, "level": level, "grade": grade,
            "chars": n, "garbled_ratio": round(garbled_ratio, 4),
            "category": category, "hash": h, "issues": issues,
            "suggestions": suggestions, "duplicates": dup_of,
            "versions": version_of,
            "needs_ai": bool(n == 0 or garbled_ratio > 0.05)}


def _conn(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS quality_reports(
        doc_name TEXT, level TEXT, grade TEXT, hash TEXT, category TEXT,
        issues TEXT, suggestions TEXT, created REAL, status TEXT,
        PRIMARY KEY(doc_name, level))""")
    return conn


def existing_docs(db_path=DB_PATH, level="Shared"):
    if not os.path.exists(db_path):
        return []
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT doc_name, hash FROM quality_reports WHERE level=?",
            (level,)).fetchall()
    except sqlite3.Error:
        rows = []
    conn.close()
    return [{"doc_name": r[0], "hash": r[1]} for r in rows]


def store_report(report, db_path=DB_PATH):
    conn = _conn(db_path)
    conn.execute(
        "INSERT OR REPLACE INTO quality_reports VALUES (?,?,?,?,?,?,?,?,?)",
        (report["doc_name"], report["level"], report["grade"], report["hash"],
         report["category"], json.dumps(report["issues"], ensure_ascii=False),
         json.dumps(report["suggestions"], ensure_ascii=False),
         time.time(), "待處理" if report["grade"] != "green" else "正常"))
    conn.commit()
    conn.close()


def list_pending(db_path=DB_PATH):
    if not os.path.exists(db_path):
        return []
    conn = _conn(db_path)
    try:
        rows = conn.execute(
            "SELECT doc_name, level, grade, category, issues, suggestions, status"
            " FROM quality_reports WHERE grade!='green' ORDER BY created DESC").fetchall()
    except sqlite3.Error:
        rows = []
    conn.close()
    return [{"文件": r[0], "級別": r[1],
             "質量": {"red": "🔴", "yellow": "🟡"}.get(r[2], r[2]),
             "分類": r[3], "問題": "；".join(json.loads(r[4] or "[]")),
             "建議": "；".join(json.loads(r[5] or "[]")), "狀態": r[6]}
            for r in rows]


def ai_restore_text(doc_name, text, level="Shared"):
    """低質量文字經零保留 AI 還原。Confidential 一律唔經 AI。"""
    if str(level).lower().startswith("confidential"):
        return None, "Confidential 文件唔經 AI 處理，請人手核對原文。"
    if not (text or "").strip():
        return None, "抽唔到文字（疑似掃描圖片），文字還原做唔到，需要 OCR 服務或上載文字版。"
    try:
        from llm_qa import _ask_openrouter, _get_secret
    except Exception as e:
        return None, f"AI 還原不可用：{e}"
    key = _get_secret("OPENROUTER_API_KEY")
    if not key:
        return None, "未設定零保留 AI 模型，唔會改用會訓練嘅模型；請人手核對。"
    prompt = ("以下係文件抽取後嘅亂碼文字。請還原成可讀文字，唔好加冇嘅內容，"
              "數字、人名、日期唔肯定就保留原樣並加 [?]。只回還原文字。\n\n"
              + text[:8000])
    out, err = _ask_openrouter(prompt, key)
    if not out:
        return None, err or "AI 還原失敗，請人手核對。"
    return out, "AI 還原完成（零保留模型），原文保留，數字請對照來源核對。"
