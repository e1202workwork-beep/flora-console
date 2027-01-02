"""Session token 存瀏覽器 cookie, refresh 後 60 分鐘內保持登入。

寫入: 內置 components.html 執行 JS 寫/清 cookie (唔經自訂 component
註冊, 冇黃色技術警告俾客見到)。讀取: st.context.cookies
(WebSocket 握手帶嘅 cookie) 同步讀。

點解要寫兩個 cookie (2027-01-02 refresh 登出診斷):
- alldesk_session (SameSite=Lax): 直接開 *.streamlit.app 時用。
- alldesk_session_p (SameSite=None; Secure; Partitioned): app 被
  嵌入其他網站 iframe (例如 share.streamlit.io) 時, Lax cookie
  喺跨站 iframe 唔會寫入/唔會隨握手送出, refresh 即刻變未登入;
  Partitioned (CHIPS) 俾跨站 iframe 合法存自己 partition 嘅
  cookie, 同一個嵌入環境 refresh 仍然讀得返。
兩個 cookie 同值同到期, 清除時兩個一齊清。讀取先 Lax 後
Partitioned, 邊個環境邊個有值就用邊個。

降級: cookie 被瀏覽器拒絕時 app 照行, 只係 refresh 後要重新
OTP 登入, 唔會鎖死用戶, 唔出任何技術警告。
"""
import json
from urllib.parse import unquote

MODULE_VERSION = "2027.01.02-r22"
COOKIE_NAME = "alldesk_session"
COOKIE_NAME_PARTITIONED = "alldesk_session_p"
COOKIE_NAMES = (COOKIE_NAME, COOKIE_NAME_PARTITIONED)


def _pick_cookie(cookies):
    """由 cookie mapping 揀 session token (純函式, 方便測試)。
    先 Lax 後 Partitioned; 空值當冇。"""
    if not cookies:
        return None
    for name in COOKIE_NAMES:
        try:
            raw = cookies.get(name)
        except Exception:
            return None
        if raw:
            return unquote(str(raw))
    return None


def cookie_from_request():
    """同步讀: st.context.cookies (WebSocket 握手帶嘅 cookie)。
    注意: 呢個係握手嗰刻嘅快照, 同一 session 內 JS 之後寫/清
    cookie 唔會反映喺度; refresh 新握手先讀到新值。"""
    try:
        import streamlit as st
        return _pick_cookie(st.context.cookies)
    except Exception:
        return None


def build_bridge_html(action="set", token=None, max_age=3600):
    """砌寫/清 cookie 嘅 JS (純函式, 方便測試)。
    set: 兩個 cookie 一齊寫, max-age 跟 token 剩餘秒數, 唔延長
    60 分鐘。clear: max-age=0, 屬性要同寫入時一致先清得走
    Partitioned 嗰個。Secure 只喺 https/localhost 加 (http 開發
    環境加 Secure 會被拒, SameSite=None 冇 Secure 亦會被拒,
    所以 http 時只寫 Lax 嗰個)。"""
    if action == "set" and token:
        value = json.dumps(str(token))
        age = max(0, int(max_age))
    else:
        value = json.dumps("")
        age = 0
    return (
        "<script>(function(){try{"
        f"var v={value};var age={age};"
        "var secure=true;"
        "try{var loc=window.parent.location;"
        "secure=(loc.protocol==='https:'||loc.hostname==='localhost'"
        "||loc.hostname==='127.0.0.1');}catch(e){secure=true;}"
        "var base='='+encodeURIComponent(v)+'; path=/; max-age='+age"
        "+(age===0?'; expires=Thu, 01 Jan 1970 00:00:00 GMT':'');"
        "var list=['alldesk_session'+base+'; SameSite=Lax'"
        "+(secure?'; Secure':'')];"
        "if(secure){list.push('alldesk_session_p'+base"
        "+'; SameSite=None; Secure; Partitioned');}"
        "for(var i=0;i<list.length;i++){"
        "try{document.cookie=list[i];}catch(e){}"
        "try{window.parent.document.cookie=list[i];}catch(e){}}"
        "}catch(e){}})();</script>")


def render_cookie_bridge(action="read", token=None, max_age=3600):
    """set/clear: 用內置 html component 寫 cookie; read: 同步讀回傳。
    失敗回傳 None, 唔好令成個 app 爆, 唔出任何技術警告俾客。
    呼叫方要喺登入期間每一次 rerun 都 render set (max_age 用
    剩餘秒數): 只寫一次嘅話, iframe 未載入就 refresh/rerun
    換走元素, JS 永遠唔執行, cookie 冇寫過, refresh 即登出。"""
    if action == "read":
        return cookie_from_request()
    try:
        import streamlit.components.v1 as components
        components.html(build_bridge_html(action, token, max_age),
                        height=0, scrolling=False)
    except Exception:
        pass
    return None


# ---- r8: v2 inline component bridge ----
# Root cause r7: Streamlit Cloud proxy filters cookies from websocket
# handshake, so st.context.cookies never sees app-set cookie (official
# forum). components.html JS also runs in isolated iframe. V2 inline JS
# runs in app page DOM, can read/write document.cookie+localStorage and
# return value via setStateValue. No token in URL.
_BRIDGE_JS = """
export default function(component) {
  const {data, setStateValue} = component;
  const names = ["alldesk_session", "alldesk_session_p"];
  function readCookie(n){var ps=document.cookie?document.cookie.split(";"):[];
    for(var i=0;i<ps.length;i++){var p=ps[i].trim();
      if(p.indexOf(n+"=")===0){try{return decodeURIComponent(p.substring(n.length+1));}catch(e){return p.substring(n.length+1);}}}return "";}
  function write(v, age){
    var secure = location.protocol==="https:" || location.hostname==="localhost";
    var base="="+encodeURIComponent(v)+"; path=/; max-age="+age+(age===0?"; expires=Thu, 01 Jan 1970 00:00:00 GMT":"");
    try{document.cookie="alldesk_session"+base+"; SameSite=Lax"+(secure?"; Secure":"");}catch(e){}
    if(secure){try{document.cookie="alldesk_session_p"+base+"; SameSite=None; Secure; Partitioned";}catch(e){}}
    try{if(v&&age>0){localStorage.setItem("alldesk_session",v);}else{localStorage.removeItem("alldesk_session");}}catch(e){}
  }
  var action=(data&&data.action)||"read", token=(data&&data.token)||"", exp=(data&&data.exp)||0;
  if(action==="set"&&token){write(token, Math.max(1, Math.floor(exp-Date.now()/1000)));}
  else if(action==="clear"){write("",0);}
  var val=readCookie("alldesk_session")||readCookie("alldesk_session_p");
  if(!val){try{val=localStorage.getItem("alldesk_session")||"";}catch(e){}}
  setStateValue("token", val||"");
}
"""
_bridge_component = None

def render_bridge_v2(action="read", token=None, exp=0):
    """Mount v2 bridge; returns cookie token string, '' if none, None if
    component not yet returned / v2 unavailable (caller falls back)."""
    global _bridge_component
    try:
        import streamlit as st
        if _bridge_component is None:
            _bridge_component = st.components.v2.component(
                "alldesk_session_bridge", js=_BRIDGE_JS,
                html="<span style='display:none'></span>")
        result = _bridge_component(
            key="alldesk_session_bridge",
            data={"action": action, "token": token or "", "exp": int(exp or 0)},
            on_token_change=lambda: None)
        val = getattr(result, "token", None)
        return val
    except Exception:
        return None
