"""Session token 存瀏覽器 cookie, 唔再放 URL (2026-12-31)。

之前 token 放 ?s= 網址參數: 分享登入後條 link 等於分享登入。
改用自己寫嘅 Streamlit component (components/session_cookie) 讀寫 cookie,
唔引入第三方套件。cookie 唔係 HttpOnly (JS 寫入), 但唔會出現喺網址、
瀏覽紀錄同截圖入面; token 本身簽名 + 60 分鐘到期 + 登出撤銷。

降級設計: component 載入唔到/cookie 被拒時, app 照行,
只係 refresh 後要重新 OTP 登入, 唔會鎖死用戶。
"""
import os
from urllib.parse import unquote

COOKIE_NAME = "alldesk_session"
_COMPONENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "components", "session_cookie")
_component = None
_component_failed = False


def _get_component():
    global _component, _component_failed
    if _component is None and not _component_failed:
        try:
            import streamlit.components.v1 as components
            _component = components.declare_component(
                "alldesk_session_cookie", path=_COMPONENT_DIR)
        except Exception:
            _component_failed = True
    return _component


def cookie_from_request():
    """同步讀: st.context.cookies (WebSocket 握手帶嘅 cookie)。
    Community Cloud proxy 有機會剝走, 讀唔到就靠 component 非同步補讀。"""
    try:
        import streamlit as st
        raw = st.context.cookies.get(COOKIE_NAME)
        return unquote(raw) if raw else None
    except Exception:
        return None


def render_cookie_bridge(action="read", token=None, max_age=3600):
    """渲染 bridge component, 回傳 cookie 現值 (首次未載入完回傳 None)。
    action: read / set / clear。失敗回傳 None, 唔好令成個 app 爆。"""
    comp = _get_component()
    if comp is None:
        return None
    try:
        return comp(action=action, token=token or "", max_age=int(max_age),
                    key="alldesk_session_cookie", default=None)
    except Exception:
        return None
