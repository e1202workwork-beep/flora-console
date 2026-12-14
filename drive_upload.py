"""入庫寫返入 Google Drive: 用服務帳號 (service account) 經 Drive API 上載。

設定 (一次):
1. Google Cloud 開服務帳號, 下載 JSON key
2. 將 Shared 入庫資料夾同 Confidential 資料夾 share 俾服務帳號 email (Editor)
3. JSON key 全文放 Streamlit Secrets, 名 GOOGLE_SERVICE_ACCOUNT_JSON
冇設定嗰陣 upload_to_drive 回傳錯誤訊息, app 會照存 local 索引, 唔會冧。
"""
import json
import os

import requests

# Shared 入庫去 2ndBrain_Attachments_ToProcess, 之後自動同步會入知識庫
SHARED_INBOX_FOLDER = "1SZg6WTFpxeKnsDie7qcg4LDY2NChXonz"
CONFIDENTIAL_FOLDER = "1TEYtO_FLgYLJVN5F1NOEdHuzkT7724jL"


def _service_account_info():
    raw = None
    try:
        import streamlit as st
        raw = st.secrets.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    except Exception:
        raw = None
    if not raw:
        raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not raw:
        return None
    try:
        if isinstance(raw, str):
            raw = raw.strip()
            # 貼入 Secrets 嗰陣可能黐住前後雜字, 抽返 { ... } 出嚟
            start, end = raw.find("{"), raw.rfind("}")
            if start >= 0 and end > start:
                raw = raw[start:end + 1]
            return json.loads(raw)
        return dict(raw)
    except Exception:
        return None


def drive_configured():
    return _service_account_info() is not None


def upload_to_drive(filename, content_bytes, level="Shared", mime="text/plain"):
    """上載去 Drive, 成功回傳 (file_id, web_link), 失敗回傳 (None, 錯誤訊息)。"""
    info = _service_account_info()
    if not info:
        return None, "未設定 GOOGLE_SERVICE_ACCOUNT_JSON, 未能寫入 Drive"
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request as GARequest
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/drive.file"])
        creds.refresh(GARequest())
        folder = CONFIDENTIAL_FOLDER if level == "Confidential" else SHARED_INBOX_FOLDER
        metadata = {"name": filename, "parents": [folder]}
        files = {
            "metadata": (None, json.dumps(metadata), "application/json"),
            "file": (filename, content_bytes, mime),
        }
        r = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files"
            "?uploadType=multipart&fields=id,webViewLink",
            headers={"Authorization": f"Bearer {creds.token}"},
            files=files, timeout=60)
        if r.status_code not in (200, 201):
            return None, f"Drive 上載失敗 ({r.status_code}): {r.text[:200]}"
        data = r.json()
        return data.get("id"), data.get("webViewLink", "")
    except Exception as e:
        return None, f"Drive 上載失敗: {e}"
