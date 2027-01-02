"""逐間公司設定 (2027-01-01 開客前硬性前置)。

一間公司一個部署, 公司身份唔寫死喺 code:
- COMPANY_ADMIN_EMAIL (Streamlit Secrets / 環境變數): 第一位管理員。
- COMPANY_KNOWLEDGE_SOURCE: "legacy-docs" 先入庫 repo knowledge_docs/
  (只限 Eric 自己 app); 新公司唔設定就唔入, 文件由自己 Drive 嚟。
- COMPANY_DRIVE_FOLDERS_JSON: 公司自己 Drive 資料夾設定 (JSON 字串)。

過渡保護: Eric 現有 app 未加新 secrets 之前, Drive 設定檔入面
Eric 本來就係 admin, 系統認得係原有部署, 照舊運作唔鎖死佢。
新公司設定檔冇 Eric admin, 就唔會俾 Eric 任何權限, 亦唔入佢文件。
"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.02-r25"
import json
import os

LEGACY_ADMIN_EMAIL = "e1202.workwork@gmail.com"


def _secret(name):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return (os.environ.get(name) or "").strip()


def company_admin_email():
    return _secret("COMPANY_ADMIN_EMAIL").lower()


def is_legacy_deployment(settings):
    """原有 Eric 部署: 未設 COMPANY_ADMIN_EMAIL, 但公司自己 Drive
    設定檔入面 Eric 已經係 admin。新公司唔符合, 唔會誤認。"""
    if company_admin_email():
        return company_admin_email() == LEGACY_ADMIN_EMAIL
    rights = (settings or {}).get(LEGACY_ADMIN_EMAIL) or {}
    return bool(rights.get("admin"))


def protected_admin_email(settings=None):
    """唔俾降級/離職撤權嘅第一位管理員。"""
    admin = company_admin_email()
    if admin:
        return admin
    if is_legacy_deployment(settings):
        return LEGACY_ADMIN_EMAIL
    return ""


def legacy_knowledge_enabled(settings=None):
    """repo knowledge_docs/ 係 Eric 個人文件, 只入 Eric app。"""
    if _secret("COMPANY_KNOWLEDGE_SOURCE").lower() == "legacy-docs":
        return True
    return is_legacy_deployment(settings)


def drive_folders():
    """公司自己 Drive 資料夾; 未設定回 {} (顯示開通指引, 唔指向任何人資料夾)。"""
    raw = _secret("COMPANY_DRIVE_FOLDERS_JSON")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


SETUP_GUIDE = (
    "呢個 AllDesk 部署未完成公司開通設定。請管理員喺 Streamlit Secrets "
    "加入 COMPANY_ADMIN_EMAIL（第一位管理員電郵）、"
    "APPS_SCRIPT_UPLOAD_URL 同 APPS_SCRIPT_UPLOAD_TOKEN（公司自己 Drive），"
    "再重新整理。未設定之前唔會載入任何公司資料。")
