"""每日待處理電郵摘要 (Eric 2027-01-01 要求: 所有要處理事項每日 email 提醒一次)。

架構 (Streamlit 冇定時任務, 唔扮有 cron):
- AllDesk (Python, 單一邏輯來源) 用 workflow_tools.build_alerts 按每人權限計待處理,
  生成每人摘要快照, 存入 Drive 設定檔保留鍵 _digest (經現有 Apps Script
  get/save_settings, 唔使新部署就存到)。
- Apps Script 時間觸發器 (每小時檢查一次) 到設定時間先寄快照入面嘅摘要,
  每人每日最多一封, 冇待處理唔寄, 寄送紀錄寫返 _digest.log。
  Code.gs 未更新/觸發器未建立之前, 唔會寄任何電郵 (站內 alert 照舊)。
- 電郵內容最少化: 金額遮走, 只留編號/項目/等咗幾耐認到邊筆, 詳情登入睇。
  只寄本人, 唔 Cc 任何人。Confidential 內容唔入摘要。
"""
import hashlib
import json
import os
import re
import datetime

APP_URL = "https://flora-console.streamlit.app/"
DEFAULT_CONFIG = {"enabled": True, "hour": 8, "minute": 30,
                  "stagger_window_minutes": 30}
RESERVED_KEY = "_digest"

_AMOUNT_RE = re.compile(
    r"(HK\$|HKD|USD|CNY|RMB|EUR|JPY|GBP|\$)\s*[\d,]+(\.\d+)?"
    r"|(應付|金額|差額|Quotation金額)\s*[:：]?\s*[\d,]+(\.\d+)?")


def sanitize_detail(text):
    """電郵最少化: 遮金額數字, 留編號/項目認到邊筆。"""
    out = _AMOUNT_RE.sub(lambda m: (m.group(3) + "（登入睇）") if m.group(3)
                         else "（金額登入睇）", str(text or ""))
    return out.strip()


def user_depts(settings, email):
    """用戶有權部門 (只讀或可編輯); admin 全部。跟 sidebar alert 同一口徑。"""
    from access_settings import WORKBENCH_DEPTS, _migrate
    raw = dict(settings.get(email, {}))
    if raw.get("admin"):
        return list(WORKBENCH_DEPTS), True
    # 已有 dept_pages 就直接用, 唔好俾舊格式遷移覆寫
    rights = raw if raw.get("dept_pages") else _migrate(raw)
    dept_pages = rights.get("dept_pages", {})
    depts = [d for d in WORKBENCH_DEPTS if dept_pages.get(d, "無") != "無"]
    # Finance 做賬權 / HR Head 標權限: 同 app 顯示口徑一致
    if rights.get("pages", {}).get("做賬", "無") != "無" and "Finance" not in depts:
        depts.append("Finance")
    return depts, False


def build_user_digest(email, settings, inbound, onboard, contracts,
                      quality_pending=None, on=None, dept_labels=None):
    """回傳 {subject, body, count} 或 None (冇待處理/已退訂)。"""
    rights = settings.get(email, {})
    if rights.get("digest_opt_out") or rights.get("status") == "已離職":
        return None
    depts, admin = user_depts(settings, email)
    from workflow_tools import build_alerts
    groups = build_alerts(inbound, onboard, contracts, depts,
                          admin=admin, email=email, on=on)
    lines, count = [], 0
    for g in groups:
        title = re.sub(r"^🔔\s*", "", g["title"])
        lines.append(f"【{title}】")
        for it in g["items"]:
            lines.append("・" + sanitize_detail(it["detail"]))
            count += 1
        lines.append("")
    if admin and quality_pending:
        lines.append(f"【文件質量待處理：{len(quality_pending)} 份】")
        for q in quality_pending[:20]:
            # 只俾檔名同級別, 唔俾內容; Confidential 文件名都唔出
            if str(q.get("level", "")).lower().startswith("confidential"):
                lines.append("・（Confidential 文件，登入睇）")
            else:
                lines.append(f"・{q.get('文件', '')}（{q.get('質量', '')}）")
            count += 1
        lines.append("")
    if not count:
        return None
    if dept_labels:
        from org_tools import apply_labels_text as _alt
        lines = [_alt(x, dept_labels) for x in lines]
    on = on or datetime.date.today()
    subject = f"AllDesk 待處理提醒（{on.isoformat()}）：共 {count} 項"
    body = ("以下係你今日要處理嘅事項，詳情同金額請登入 AllDesk 睇：\n\n"
            + "\n".join(lines).rstrip()
            + f"\n\n登入處理：{APP_URL}\n"
            + "（每日最多一封；唔想再收，可喺 AllDesk 左邊欄關閉每日電郵提醒。）")
    return {"subject": subject, "body": body, "count": count}


def stagger_offset_minutes(email, on, window_minutes):
    """錯峰: 按電郵+日期散佈喺窗口內, 同一人每日時間相近但唔同分鐘,
    避免全公司同一時間寄爆配額/負荷。窗口 0 = 唔錯峰。"""
    window = int(window_minutes or 0)
    if window <= 0:
        return 0
    h = hashlib.sha256(f"{email.strip().lower()}|{on}".encode()).hexdigest()
    return int(h[:8], 16) % (window + 1)


def build_snapshot(settings, inbound, onboard, contracts,
                   quality_pending=None, on=None, now=None, dept_labels=None,
                   stagger_window_minutes=30):
    """全公司快照: 只含已退訂以外、有待處理用戶嘅摘要。
    每人附 offset_minutes, Apps Script 喺設定時間+offset 先寄 (錯峰)。"""
    digests = {}
    _on = on or datetime.date.today()
    for email in sorted(settings):
        if not isinstance(settings.get(email), dict) or email.startswith("_"):
            continue
        d = build_user_digest(email, settings, inbound, onboard, contracts,
                              quality_pending=quality_pending, on=on, dept_labels=dept_labels)
        if d:
            d["offset_minutes"] = stagger_offset_minutes(
                email, _on.isoformat(), stagger_window_minutes)
            digests[email] = d
    now = now or datetime.datetime.now(datetime.timezone.utc)
    snap = {"generated_at": now.isoformat(), "digests": digests}
    snap["hash"] = hashlib.sha256(
        json.dumps(digests, ensure_ascii=False, sort_keys=True)
        .encode("utf-8")).hexdigest()
    return snap


def get_config(reserved):
    cfg = dict(DEFAULT_CONFIG)
    cfg.update((reserved or {}).get("config") or {})
    cfg["hour"] = min(max(int(cfg.get("hour", 8)), 0), 23)
    cfg["minute"] = min(max(int(cfg.get("minute", 30)), 0), 59)
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["stagger_window_minutes"] = min(
        max(int(cfg.get("stagger_window_minutes", 30)), 0), 120)
    return cfg


def _secret(name):
    try:
        import streamlit as st
        value = st.secrets.get(name)
        if value:
            return str(value).strip()
    except Exception:
        pass
    return (os.environ.get(name) or "").strip()


def send_test_email(email):
    """Admin 撳測試: 經 Apps Script 寄測試摘要俾自己。
    Code.gs 未更新 (冇 send_digest_test action) 會回失敗訊息, 唔扮寄咗。"""
    url, token = _secret("APPS_SCRIPT_UPLOAD_URL"), _secret("APPS_SCRIPT_UPLOAD_TOKEN")
    if not url or not token:
        return False, "未設定 Apps Script，未能寄測試電郵"
    try:
        import requests
        r = requests.post(url, json={"token": token,
                                     "action": "send_digest_test",
                                     "email": email.strip().lower()},
                          timeout=30)
        data = r.json()
        if data.get("ok"):
            return True, ""
        return False, str(data.get("error") or "寄測試電郵失敗（Code.gs 可能未更新）")
    except Exception as e:
        return False, f"寄測試電郵失敗: {e}"
