"""每個 verified email 嘅 access right, 存喺 Flora Drive (經 Apps Script)。
格式: {email: {"folders": ["confidential/orders", ...], "admin": bool}}
未設定 / 讀唔到嗰陣用預設值。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r10"
import os
import time

def _default_settings():
    """空白新公司: 只認 COMPANY_ADMIN_EMAIL 指定嘅第一位管理員,
    唔寫死任何人。未設定就冇預設帳戶 (顯示開通指引)。"""
    from company_config import company_admin_email
    admin = company_admin_email()
    if not admin:
        return {}
    return {admin: {
        "folders": ["confidential/orders", "confidential/contracts",
                    "confidential/whatsapp"],
        "admin": True, "steps": [1, 2, 3], "dept": "全部"}}


DEFAULT_SETTINGS = {}  # 保留名稱兼容舊引用; 實際預設用 _default_settings()

_cache = {"ts": 0, "data": None, "reserved": {}}
# 保留鍵 (例如 _digest 每日電郵摘要設定/快照/紀錄) 同用戶權限存同一設定檔,
# 但唔係用戶: load 時分開, save 時自動合併返, 唔會俾 Admin 儲存權限嗰陣抹走。


def _secret(name):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return (os.environ.get(name) or "").strip()


def _parse_settings_payload(payload):
    """Apps Script 回應可能係 dict、JSON 字串、空回應或截斷內容。
    解析唔到一律回 None（用預設/快取），唔好俾 EOFError/JSON 錯誤
    令 Admin 設定頁成頁爆。"""
    import json as _json
    if isinstance(payload, (bytes, str)):
        text = payload.decode("utf-8", "ignore") if isinstance(payload, bytes) \
            else payload
        if not text.strip():
            return None
        try:
            payload = _json.loads(text)
        except Exception:
            return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    settings = payload.get("settings")
    if isinstance(settings, str):
        if not settings.strip():
            return None
        try:
            settings = _json.loads(settings)
        except Exception:
            return None
    return settings if isinstance(settings, dict) and settings else None


def load_settings(force=False):
    if not force and _cache["data"] is not None and time.time() - _cache["ts"] < 60:
        return _cache["data"]
    data = None
    url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
    if url and token:
        try:
            import requests
            r = requests.post(url, json={"token": token, "action": "get_settings"},
                              timeout=20)
            try:
                payload = r.json()
            except Exception:
                payload = getattr(r, "text", "")
            data = _parse_settings_payload(payload)
        except Exception:
            data = None
    if data is None and _cache["data"] is not None:
        # 讀取失敗（空/截斷回應等）用返上次成功快取，唔好跌去預設
        # 令 Admin 以為權限冇晒、再儲存覆寫真設定。
        return _cache["data"]
    _from_drive = bool(data)
    if not data:
        data = {k: {"folders": list(v["folders"]), "admin": v["admin"], "steps": v.get("steps",[1,2,3]), "dept": v.get("dept","全部")}
                for k, v in _default_settings().items()}
    # 保留鍵分開存, 唔當用戶
    reserved = {k: v for k, v in data.items()
                if isinstance(k, str) and k.startswith("_")}
    data = {k: v for k, v in data.items()
            if not (isinstance(k, str) and k.startswith("_"))}
    # 電郵一律小寫, 避免 Eric.see1202@ 同 eric.see1202@ 當兩個帳戶
    data = {(k or "").strip().lower(): dict(v) for k, v in data.items()
            if isinstance(v, dict) and isinstance(k, str) and k.strip()}
    for _rights in data.values():
        # 舊/壞設定檔型別唔啱（folders 係字串、pages 係 list 等）先正規化，
        # 唔好喺 Admin 頁逐人顯示嗰陣先爆。
        if not isinstance(_rights.get("folders"), (list, tuple, set)):
            _rights["folders"] = []
        _rights["folders"] = [str(f) for f in _rights["folders"]]
        for _k in ("pages", "dept_pages"):
            if _k in _rights and not isinstance(_rights[_k], dict):
                del _rights[_k]
    # 預設全權限帳戶唔可以俾 Drive 舊設定檔降回基本權限:
    # 舊設定檔存在時 DEFAULT_SETTINGS 原本完全唔會用, 喺度強制合併返。
    # 第一位管理員保護: COMPANY_ADMIN_EMAIL 指定嗰位唔俾降級。
    # 過渡: Eric 原有部署未加 secret, 但 Drive 設定檔入面佢本來係 admin,
    # 認得係原有部署先保護; 新公司設定冇佢, 唔會俾佢任何權限。
    from company_config import protected_admin_email
    _protected = protected_admin_email(data if _from_drive else None)
    if _protected:
        rights = data.setdefault(_protected, {})
        rights["admin"] = True
        rights["steps"] = [1, 2, 3]
        rights["dept"] = "全部"
        rights["folders"] = sorted(set(rights.get("folders", [])) | {
            "confidential/orders", "confidential/contracts",
            "confidential/whatsapp"})
    for rights in data.values():
        if rights.get("admin"):
            rights["folders"] = sorted(set(rights.get("folders", [])) | {
                "confidential/orders", "confidential/contracts",
                "confidential/whatsapp"})
    for _r in data.values():
        _migrate(_r) if "_migrate" in globals() else None
    _cache.update(ts=time.time(), data=data, reserved=reserved)
    return data


def load_reserved():
    load_settings()
    return dict(_cache.get("reserved") or {})


def save_reserved(key, value):
    """更新一個保留鍵 (例如 _digest), 用戶權限原封不動。"""
    settings = load_settings()
    reserved = load_reserved()
    reserved[key] = value
    return save_settings(settings, reserved=reserved)


def save_settings(settings, reserved=None):
    """成功回傳 (True, ''), 失敗 (False, 訊息)。
    保留鍵自動合併返, Admin 儲存權限唔會抹走 _digest 設定/快照/紀錄。"""
    url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
    if not url or not token:
        return False, "未設定 Apps Script, 未能儲存"
    if not isinstance(settings, dict):
        return False, "設定格式唔啱，未儲存"
    if reserved is None:
        reserved = load_reserved()
    merged = dict(settings)
    merged.update(reserved or {})
    try:
        import requests
        r = requests.post(url, json={"token": token, "action": "save_settings",
                                     "settings": merged}, timeout=30)
        try:
            payload = r.json()
        except Exception:
            return False, "儲存回應唔完整（空/截斷），未確認存入，請再試"
        if not isinstance(payload, dict):
            return False, "儲存回應唔完整（空/截斷），未確認存入，請再試"
        if payload.get("ok"):
            _cache.update(ts=time.time(), data=settings,
                          reserved=dict(reserved or {}))
            return True, ""
        return False, str(payload.get("error") or "儲存失敗")
    except Exception as e:
        return False, str(e)


def folders_for(email):
    return load_settings().get((email or "").strip().lower(), {}).get("folders", [])


def is_admin(email):
    return bool(load_settings().get((email or "").strip().lower(), {}).get("admin"))


DEPARTMENTS = ["全部", "Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]

def rights_for(email):
    return load_settings().get((email or "").strip().lower(), {})

def steps_for(email):
    r = rights_for(email)
    if r.get("admin"):
        return [1, 2, 3]
    return r.get("steps", [1])

def dept_for(email):
    r = rights_for(email)
    return "全部" if r.get("admin") else r.get("dept", "全部")


PAGES = ["查詢", "增加知識", "查詢訂單", "Dashboard", "做賬"]
WORKBENCH_DEPTS = ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"]
PERM_NONE, PERM_READ, PERM_EDIT = "無", "只讀", "可編輯"

def _migrate(rights):
    """舊 steps+dept 轉新 pages+dept_pages, 已有新格式就唔郁。"""
    if not isinstance(rights, dict):
        rights = {}
    for _k in ("pages", "dept_pages"):
        if _k in rights and not isinstance(rights[_k], dict):
            del rights[_k]
    if rights.get("admin"):
        rights["pages"] = {pg: PERM_EDIT for pg in PAGES}
        rights["dept_pages"] = {d: PERM_EDIT for d in WORKBENCH_DEPTS}
        return rights
    if "pages" in rights and "dept_pages" in rights and "做賬" not in rights["pages"]:
        # 做賬新頁: 現有用戶跟返 Finance 部門權限, 唔會突然冇咗; 之後 Admin 可獨立改
        rights["pages"]["做賬"] = rights["dept_pages"].get("Finance", PERM_NONE)
    if "pages" not in rights or "dept_pages" not in rights:
        steps = rights.get("steps", [1]); dept = rights.get("dept", "全部")
        rights["pages"] = {
            "查詢": PERM_EDIT if 1 in steps else PERM_NONE,
            "增加知識": PERM_EDIT if 1 in steps else PERM_NONE,
            "查詢訂單": PERM_EDIT if 2 in steps else PERM_NONE,
            "Dashboard": PERM_READ if 3 in steps else PERM_NONE,
            "做賬": PERM_EDIT if (2 in steps and "Finance" in (WORKBENCH_DEPTS if dept == "全部" else [dept])) else PERM_NONE}
        depts = WORKBENCH_DEPTS if dept == "全部" else [dept]
        rights["dept_pages"] = {d: (PERM_EDIT if (2 in steps and d in depts) else PERM_NONE)
                                for d in WORKBENCH_DEPTS}
    return rights

def pages_for(email):
    return _migrate(rights_for(email)).get("pages", {})

def dept_pages_for(email):
    return _migrate(rights_for(email)).get("dept_pages", {})
