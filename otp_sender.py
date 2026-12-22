"""經同一個 Apps Script Web App 寄 OTP, 唔使另外開 Gmail SMTP / API。

Streamlit Secrets 沿用上載嗰兩個:
  APPS_SCRIPT_UPLOAD_URL / APPS_SCRIPT_UPLOAD_TOKEN
未設定嗰陣回傳 (False, 訊息), app 可以照舊 demo mode 顯示 code 試用;
設定好之後就真寄 email, 唔再喺畫面顯示 code。
"""
import os


def _secret(name):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return (os.environ.get(name) or "").strip()


def otp_email_configured():
    return bool(_secret("APPS_SCRIPT_UPLOAD_URL") and _secret("APPS_SCRIPT_UPLOAD_TOKEN"))


def send_otp_email(email, code, lang="繁體中文"):
    """成功回傳 (True, ''), 失敗回傳 (False, 錯誤訊息)。永遠唔好整冧個 app。"""
    url = _secret("APPS_SCRIPT_UPLOAD_URL")
    token = _secret("APPS_SCRIPT_UPLOAD_TOKEN")
    if not url or not token:
        return False, "未設定 APPS_SCRIPT_UPLOAD_URL / TOKEN, 未能寄驗證碼"
    try:
        import requests
        r = requests.post(
            url,
            json={"token": token, "action": "send_otp",
                  "email": email.strip().lower(), "code": str(code), "lang": lang},
            timeout=30,
        )
        data = r.json()
        if data.get("ok"):
            return True, ""
        return False, f"寄驗證碼失敗: {data.get('error', r.text[:200])}"
    except Exception as e:
        return False, f"寄驗證碼失敗: {e}"
