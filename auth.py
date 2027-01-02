"""
Confidential 閘口: Email + 6位數 OTP
原則:
- 白名單先行, 唔在名單就直接拒絕, 唔透露 folder 詳情
- OTP 只存 hash, 唔存明文; 10分鐘有效, 最多試 5 次
- 成功後發 60 分鐘 session token, 唔係靠 Streamlit session_state 扮驗證
- 所有嘗試都寫入 append-only audit log
生產環境要將 send_otp() 接 Gmail SMTP / Gmail API, 唔好用 demo mode。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r13"
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone

OTP_TTL_SECONDS = 10 * 60
OTP_MAX_ATTEMPTS = 5
SESSION_TTL_SECONDS = 60 * 60
REQUEST_LIMIT_WINDOW = 15 * 60
REQUEST_LIMIT_MAX = 3
LOCKOUT_SECONDS = 15 * 60

# 示範白名單: email -> 可以解鎖的 Confidential folder
# 正式用時由 Google Sheet / DB / 環境變數讀入, 唔好 hardcode 在 code 入面
def _whitelist():
    try:
        from access_settings import load_settings
        return {e: v.get("folders", []) for e, v in load_settings().items()}
    except Exception:
        from company_config import company_admin_email
        admin = company_admin_email()
        return ({admin: ["confidential/orders", "confidential/contracts",
                         "confidential/whatsapp"]} if admin else {})

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AUDIT_LOG = os.path.join(BASE_DIR, "audit.log.jsonl")

# 記憶體 store, 正式部署用 Redis / SQLite, 唔好只靠 dict
_otp_store = {}      # email -> {hash, expires_at, attempts, folder, requested_at}
_request_times = {}  # email -> [timestamps]
_sessions = {}       # token -> {email, folders, expires_at}
_lockout_until = {}  # email -> timestamp


def _now():
    return time.time()


def _audit(event, email, folder=None, detail=""):
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "email": email,
        "folder": folder,
        "detail": detail,
    }
    with open(AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def is_allowed(email, folder):
    return folder in _whitelist().get(email.strip().lower(), [])


def request_otp(email, folder="confidential", demo_mode=True, lang="繁體中文"):
    """Step 1-3: 核對白名單 -> 限速 -> 產生 OTP -> 寄出 (demo 時回傳 code 方便測試)"""
    email = email.strip().lower()
    now = _now()

    if email in _lockout_until and now < _lockout_until[email]:
        _audit("otp_request_denied_locked", email, folder)
        return {"ok": False, "error": "帳號暫時鎖定, 請 15 分鐘後再試"}

    if not _whitelist().get(email):
        # 唔透露 folder 是否存在, 只講無權限
        _audit("otp_request_denied_not_allowed", email, folder)
        return {"ok": False, "error": "此電郵地址沒有權限存取機密資料區"}

    times = [t for t in _request_times.get(email, []) if now - t < REQUEST_LIMIT_WINDOW]
    if len(times) >= REQUEST_LIMIT_MAX:
        _lockout_until[email] = now + LOCKOUT_SECONDS
        _audit("otp_request_denied_rate_limit", email, folder)
        return {"ok": False, "error": "請求過於頻繁，已暫時鎖定 15 分鐘"}
    times.append(now)
    _request_times[email] = times

    code = f"{secrets.randbelow(900000) + 100000:06d}"
    digest = hashlib.sha256(code.encode()).hexdigest()
    _otp_store[email] = {
        "hash": digest,
        "expires_at": now + OTP_TTL_SECONDS,
        "attempts": 0,
        "folder": folder,
        "requested_at": now,
    }
    _audit("otp_requested", email, folder, "OTP 已產生, 10 分鐘有效")

    # 經 Apps Script 用 Flora Gmail 真寄; 未設定 Secrets 先 demo 顯示
    try:
        from otp_sender import otp_email_configured, send_otp_email
        if otp_email_configured():
            sent, err = send_otp_email(email, code, lang)
            if sent:
                _audit("otp_emailed", email, folder, "驗證碼已寄去 email")
                return {"ok": True, "emailed": True,
                        "expires_in_seconds": OTP_TTL_SECONDS}
            _audit("otp_email_failed", email, folder, err)
            return {"ok": False, "error": f"驗證碼未能寄出：{err}"}
    except Exception as e:
        return {"ok": False, "error": f"驗證碼未能寄出：{e}"}
    # 安全修復 2026-12-31: 寄唔到 email 唔可以喺畫面顯示驗證碼,
    # 唔係任何人打個白名單 email 就攞到 code 解鎖 (等於後門)。
    # 只有本機開發明確設定 ALLOW_DEMO_OTP=1 先顯示, 正式部署永遠唔顯示。
    if demo_mode and os.environ.get("ALLOW_DEMO_OTP") == "1":
        return {"ok": True, "demo_code": code, "expires_in_seconds": OTP_TTL_SECONDS}
    _audit("otp_email_not_configured", email, folder, "未設定寄信, 拒絕顯示驗證碼")
    return {"ok": False, "error": "驗證碼未能寄出：寄信服務未設定，請聯絡管理員"}


def verify_otp(email, code, folder="confidential"):
    """Step 4: 核對 OTP, 成功發 session"""
    email = email.strip().lower()
    now = _now()
    rec = _otp_store.get(email)

    if not rec or rec["folder"] != folder:
        _audit("otp_verify_failed_no_request", email, folder)
        return {"ok": False, "error": "請先索取驗證碼"}

    if now > rec["expires_at"]:
        del _otp_store[email]
        _audit("otp_verify_failed_expired", email, folder)
        return {"ok": False, "error": "驗證碼已過期, 請重新索取"}

    if rec["attempts"] >= OTP_MAX_ATTEMPTS:
        del _otp_store[email]
        _lockout_until[email] = now + LOCKOUT_SECONDS
        _audit("otp_verify_failed_too_many_attempts", email, folder)
        return {"ok": False, "error": "嘗試次數過多，已暫時鎖定 15 分鐘"}

    rec["attempts"] += 1
    candidate = hashlib.sha256(str(code).strip().encode()).hexdigest()
    if not hmac.compare_digest(candidate, rec["hash"]):
        remaining = OTP_MAX_ATTEMPTS - rec["attempts"]
        _audit("otp_verify_failed_wrong_code", email, folder, f"剩 {remaining} 次")
        return {"ok": False, "error": f"驗證碼錯誤，尚餘 {remaining} 次嘗試機會"}

    del _otp_store[email]
    folders = _whitelist().get(email, [])
    expires_at = now + SESSION_TTL_SECONDS
    token = _make_token(email, expires_at)
    _sessions[token] = {"email": email, "folders": folders, "expires_at": expires_at}
    _audit("otp_verified_session_issued", email, folder, "Session 60 分鐘有效")
    return {"ok": True, "session_token": token, "email": email, "folders": folders,
            "expires_in_seconds": SESSION_TTL_SECONDS, "expires_at": expires_at}


# 安全修復 2026-12-31: 無 Secrets 時唔可以用寫死喺公開 repo 嘅字串做簽名 key,
# 唔係任何人都可以偽造 admin session token。改用每個 process 隨機產生嘅 key:
# 偽造唔到, 代價只係重啟後要重新登入 (60 分鐘 session 本身唔變)。
_PROCESS_SIGNING_KEY = secrets.token_bytes(32)


def _signing_key():
    try:
        import streamlit as st
        for n in ("APPS_SCRIPT_UPLOAD_TOKEN", "OPENROUTER_API_KEY"):
            v = st.secrets.get(n)
            if v:
                return str(v).encode()
    except Exception:
        pass
    env_key = os.environ.get("APPS_SCRIPT_UPLOAD_TOKEN")
    if env_key:
        return env_key.encode()
    return _PROCESS_SIGNING_KEY


def _make_token(email, expires_at):
    import base64
    # 2026-12-31: payload 加隨機 jti, 登出時撤銷嗰個 jti,
    # 舊 token (例如之前分享出去嘅 URL) 登出後即刻失效。
    # 舊格式 token (無 jti) 一律拒絕, 等於全部舊 URL 登入作廢。
    payload = f"{email}|{int(expires_at)}|{secrets.token_hex(8)}"
    sig = hmac.new(_signing_key(), payload.encode(), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + sig


def _token_parts(token):
    """驗簽名後拆 token: (email, expires_at, jti), 唔合格回 None。
    舊格式 (無 jti) 一律拒絕。"""
    import base64
    try:
        b, sig = str(token).split(".", 1)
        payload = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode()
        expect = hmac.new(_signing_key(), payload.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expect):
            return None
        email, exp, jti = payload.rsplit("|", 2)
        return email, float(exp), jti
    except Exception:
        return None


def _parse_token(token):
    parts = _token_parts(token)
    if not parts:
        return None
    email, exp, jti = parts
    if _is_revoked(jti):
        return None
    return {"email": email, "folders": _whitelist().get(email, []),
            "expires_at": exp, "jti": jti}


def check_session(token, folder=None):
    if not token:
        return {"ok": False, "error": "未登入 Confidential 區"}
    # 撤銷檢查唔可以俾 _sessions 快取繞過: 登出撤銷咗嘅 token
    # 就算仲喺記憶體 dict 都即刻失效 (登出保證)。
    parts = _token_parts(token)
    if not parts or _is_revoked(parts[2]):
        _sessions.pop(token, None)
        return {"ok": False, "error": "未登入 Confidential 區"}
    sess = _sessions.get(token)
    if not sess:
        # refresh 還原嘅 token 入返快取, 唔好每次 check 都重讀白名單
        sess = _parse_token(token)
        if sess:
            _sessions[token] = sess
    if not sess:
        return {"ok": False, "error": "未登入 Confidential 區"}
    if _now() > sess["expires_at"]:
        _sessions.pop(token, None)
        return {"ok": False, "error": "Session 已過期, 請重新驗證"}
    if folder and folder not in sess["folders"]:
        return {"ok": False, "error": "無權限存取該 folder"}
    return {"ok": True, "email": sess["email"], "folders": sess["folders"],
            "seconds_left": int(sess["expires_at"] - _now())}


# 登出撤銷名單: jti -> 到期時間。記憶體 + 本地檔案雙寫,
# refresh/rerun 後仍然失效; 重新部署檔案可能被清, 殘餘風險只限
# 登出後 60 分鐘內又撞正重新部署, 之後 token 本身到期。
_REVOKED_FILE = os.path.join(BASE_DIR, "revoked_sessions.json")
_revoked = {}
_revoked_file_mtime = None


def _load_revoked():
    """合併檔案入記憶體, 唔准覆寫: 檔案寫入失敗 (唯讀 fs) 時
    記憶體嗰份係唯一撤銷紀錄, 覆寫會令已登出 token 復活。
    mtime 未變唔重讀, check_session 每次 rerun 叫好多次。"""
    global _revoked, _revoked_file_mtime
    try:
        mtime = os.path.getmtime(_REVOKED_FILE)
    except Exception:
        return _revoked
    if mtime == _revoked_file_mtime:
        return _revoked
    _revoked_file_mtime = mtime
    try:
        with open(_REVOKED_FILE, encoding="utf-8") as f:
            data = json.load(f)
        now = _now()
        merged = {k: v for k, v in data.items() if v > now}
        merged.update({k: v for k, v in _revoked.items() if v > now})
        _revoked = merged
    except Exception:
        pass
    return _revoked


def _is_revoked(jti):
    if jti in _revoked:
        return True
    return jti in _load_revoked()


def logout(token):
    global _revoked_file_mtime
    _sessions.pop(token, None)
    # 之前 logout 只清記憶體 dict, stateless 簽名 token 仍然有效,
    # 舊 URL 仲入到。而家撤銷 jti, 登出即刻失效; cookie 清唔清得走
    # 都唔影響: refresh 讀返舊 cookie 都會俾撤銷擋住。
    parts = _token_parts(token)
    if not parts:
        return
    _email, exp, jti = parts
    _load_revoked()
    _revoked[jti] = exp
    try:
        # 原子寫入: 寫一半冧機唔好整爛成個撤銷檔
        tmp = _REVOKED_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_revoked, f)
        os.replace(tmp, _REVOKED_FILE)
        _revoked_file_mtime = os.path.getmtime(_REVOKED_FILE)
    except Exception:
        pass
    _audit("logout_session_revoked", _email, None, "登出, session 已撤銷")
