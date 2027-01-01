"""Session token 存瀏覽器 cookie, 唔再放 URL (2026-12-31, r6 改橋)。

r6: 棄用 declare_component 自訂 component。Community Cloud 載入
component 前端檔案慢/逾時會出黃色技術警告俾客見到, 而且載入失敗
cookie 根本寫唔到。改用內置 components.html 執行 JS 寫/清 cookie
(唔經自訂 component 註冊, 冇警告), 讀取靠 st.context.cookies
(WebSocket 握手帶嘅 cookie) 同步讀。降級: cookie 被拒時 app 照行,
只係 refresh 後要重新 OTP 登入, 唔會鎖死用戶。
"""
import json
from urllib.parse import unquote

MODULE_VERSION = "2027.01.01-r6"
COOKIE_NAME = "alldesk_session"


def cookie_from_request():
    """同步讀: st.context.cookies (WebSocket 握手帶嘅 cookie)。"""
    try:
        import streamlit as st
        raw = st.context.cookies.get(COOKIE_NAME)
        return unquote(raw) if raw else None
    except Exception:
        return None


def render_cookie_bridge(action="read", token=None, max_age=3600):
    """set/clear: 用內置 html component 寫 cookie; read: 同步讀回傳。
    失敗回傳 None, 唔好令成個 app 爆, 唔出任何技術警告俾客。"""
    if action == "read":
        return cookie_from_request()
    try:
        import streamlit.components.v1 as components
        if action == "set" and token:
            value = json.dumps(token)
            age = int(max_age)
        else:
            value = json.dumps("")
            age = 0
        components.html(
            "<script>(function(){try{"
            f"var v={value};"
            "var c='alldesk_session='+encodeURIComponent(v)"
            f"+'; path=/; max-age={age}; SameSite=Lax; Secure';"
            "document.cookie=c;"
            "try{window.parent.document.cookie=c;}catch(e){}"
            "}catch(e){}})();</script>",
            height=0, scrolling=False)
    except Exception:
        pass
    return None
