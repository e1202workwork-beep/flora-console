"""LLM 問答 (Google Gemini): 用意思答問題, 唔係逐隻字對。
只將最相關嗰幾段 + 問題送去模型, 唔會成份 PDF 塞入去。
API key 一定要放喺 Streamlit Secrets (GEMINI_API_KEY), 唔好放喺 repo。
冇 key 嗰陣, 呢個模組唔會被呼叫, app 照常做關鍵字搜尋。
"""
import os

MODEL = "gemini-2.0-flash"

SYSTEM_PROMPT = (
    "你係一個公司內部知識助手, 用繁體中文 (香港寫法) 回答。"
    "只根據下面提供嘅資料段落回答, 唔好憑空作答; 如果資料入面冇答案, "
    "就直接講「資料入面搵唔到相關內容」, 唔好估。"
    "答得簡短直接, 講埋出處係邊份文件。"
)


def get_api_key():
    try:
        import streamlit as st
        key = st.secrets.get("GEMINI_API_KEY")
        if key:
            return key
    except Exception:
        pass
    return os.environ.get("GEMINI_API_KEY")


def ask_llm(question, contexts, api_key=None):
    """question: 用戶問題; contexts: [{'doc': 名, 'text': 段落}, ...] (最多 5 段)。
    回傳 (answer, error): 成功就 answer, 失敗就 error 字串。"""
    key = api_key or get_api_key()
    if not key:
        return None, "未設定 Gemini API key, 去 Streamlit Settings > Secrets 加 GEMINI_API_KEY 先可以用 AI 回答。"
    try:
        import google.generativeai as genai
    except ImportError:
        return None, "未安裝 google-generativeai, 請檢查 requirements.txt。"
    try:
        genai.configure(api_key=key)
        model = genai.GenerativeModel(MODEL, system_instruction=SYSTEM_PROMPT)
        parts = []
        for c in contexts[:5]:
            parts.append(f"【來源: {c.get('doc', '')}】\n{c.get('text', '')[:1200]}")
        prompt = "資料段落:\n\n" + "\n\n".join(parts) + f"\n\n問題: {question}\n\n請根據上面資料回答。"
        resp = model.generate_content(prompt)
        return (resp.text or "").strip(), None
    except Exception as e:
        return None, f"Gemini 呼叫失敗: {e}"
