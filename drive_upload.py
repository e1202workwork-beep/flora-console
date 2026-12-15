"""第 2 頁入庫寫入 Google Drive: 經 Apps Script Web App (以 Flora 本人身份執行)。

點解唔用服務帳號: Google 官方文件寫明服務帳號冇儲存配額、唔可以擁有檔案,
上載去個人 My Drive 資料夾 (就算 share 咗 Editor) 都會 403 storageQuotaExceeded;
服務帳號只可以寫入 Workspace Shared Drive, 而個人 @gmail.com 開唔到 Shared Drive。
Apps Script 以部署者本人身份執行, 檔案屬於 Flora, 個人 Gmail 都用到, 免費。

Streamlit Secrets 要加:
  APPS_SCRIPT_UPLOAD_URL = "https://script.google.com/macros/s/.../exec"
  APPS_SCRIPT_UPLOAD_TOKEN = "<同 Code.gs 入面 TOKEN 一模一樣>"
"""
import base64
import os

import requests


def _secret(name):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return (os.environ.get(name) or "").strip()


def drive_configured():
    return bool(_secret("APPS_SCRIPT_UPLOAD_URL") and _secret("APPS_SCRIPT_UPLOAD_TOKEN"))


def upload_to_drive(filename, content_bytes, level="Shared", mime="text/plain"):
    """成功回傳 (file_id, web_link), 失敗回傳 (None, 錯誤訊息)。永遠唔好整冧個 app。"""
    url = _secret("APPS_SCRIPT_UPLOAD_URL")
    token = _secret("APPS_SCRIPT_UPLOAD_TOKEN")
    if not url or not token:
        return None, "未設定 APPS_SCRIPT_UPLOAD_URL / TOKEN, 未能寫入 Drive"
    try:
        r = requests.post(
            url,
            json={
                "token": token,
                "level": level if str(level).startswith("Confidential") or str(level).startswith("confidential/") else "Shared",
                "filename": filename,
                "mime": mime,
                "content_b64": base64.b64encode(content_bytes).decode("ascii"),
            },
            timeout=60,
        )
        data = r.json()
        if data.get("ok"):
            return data.get("id"), data.get("url", "")
        return None, f"Drive 上載失敗: {data.get('error', r.text[:200])}"
    except Exception as e:
        return None, f"Drive 上載失敗: {e}"
