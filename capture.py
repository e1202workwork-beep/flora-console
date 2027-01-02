"""
快速入庫: 文字 Notes / 檔案上傳 -> 寫入目標資料夾 -> 抽文字 -> 切片 -> 寫入索引
語音: Streamlit 用 st.audio_input 錄音, 正式接 faster-whisper / Whisper API 轉字,
呢個原型先留 interface, 無 API key 時用文字輸入代替, 唔會扮轉到。
"""
import os
from datetime import datetime

from knowledge import index_text, sanitize_knowledge_text

BASE = os.path.dirname(os.path.abspath(__file__))


def save_note(title, text, level="Shared", target="local"):
    """target: local / Work Drive / Personal Drive / OneDrive (原型先寫 local inbox, 正式接 API)"""
    text = sanitize_knowledge_text(f"{title}.txt", text)
    safe_title = "".join(c for c in title if c.isalnum() or c in (" ", "-", "_")).strip() or "note"
    folder = os.path.join(BASE, "inbox", level.lower(), target.replace(" ", "_"))
    os.makedirs(folder, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder, f"{ts}_{safe_title}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    n_chunks = index_text(f"{safe_title}.txt", text, level=level, source=f"capture:{target}")
    return {"path": path, "chunks": n_chunks, "summary": text[:50]}


def extract_text_from_upload(uploaded_file):
    name = uploaded_file.name.lower()
    data = uploaded_file.read()
    if name.endswith(".txt"):
        return data.decode("utf-8", errors="ignore")
    if name.endswith(".csv"):
        return data.decode("utf-8", errors="ignore")
    if name.endswith(".docx"):
        from docx import Document
        import io
        doc = Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs)
    if name.endswith(".xlsx"):
        import pandas as pd
        import io
        df = pd.read_excel(io.BytesIO(data))
        return df.to_string()
    # PDF 要 PyPDF2 / pypdf, 原型先提示
    return ""
