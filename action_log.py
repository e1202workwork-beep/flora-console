"""每個人嘅操作紀錄 (邊個 email、幾時、做咗咩)。

紀錄先寫伺服器 action.log.jsonl, 再定期合併備份去公司 Drive
「操作紀錄」工作頁 (app 層 _flush_audit_to_drive); Drive 嗰份
restart/redeploy 唔會清空。未 flush 嘅尾段仍只喺伺服器暫存。
紀錄檔唔可以入 GitHub (.gitignore 已加 action.log.jsonl)。
"""
import csv
import io
import json
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

HK_TZ = ZoneInfo("Asia/Hong_Kong")
MAX_DETAIL = 500
_SIX_DIGIT = re.compile(r"\b\d{6}\b")


def clean_detail(detail):
    """截短、去換行、遮住疑似 6 位驗證碼, 避免紀錄入面出現敏感碼。"""
    text = " ".join(str(detail or "").split())
    text = _SIX_DIGIT.sub("******", text)
    return text[:MAX_DETAIL]


def make_record(email, action, detail="", now=None):
    moment = now or datetime.now(HK_TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=HK_TZ)
    return {
        "time": moment.astimezone(HK_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "email": (str(email).strip().lower() if email else "未登入"),
        "action": str(action).strip(),
        "detail": clean_detail(detail),
    }


def append_record(path, record):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def read_records(path, limit=500, email=None):
    """最新喺最前。壞行跳過; email 俾咗就只出嗰個人。"""
    if not os.path.exists(path):
        return []
    records = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or "action" not in rec:
                continue
            if email and rec.get("email") != email:
                continue
            records.append({
                "time": rec.get("time", ""),
                "email": rec.get("email", ""),
                "action": rec.get("action", ""),
                "detail": rec.get("detail", ""),
            })
    records.reverse()
    return records[:limit] if limit else records


def count_cell_changes(old_rows, new_rows):
    """比較兩個 list-of-lists, 數改咗幾多格 (加/刪行都計)。唔記錄實際數值。"""
    changes = 0
    for i in range(max(len(old_rows), len(new_rows))):
        old = old_rows[i] if i < len(old_rows) else []
        new = new_rows[i] if i < len(new_rows) else []
        for j in range(max(len(old), len(new))):
            old_v = "" if j >= len(old) or old[j] is None else str(old[j])
            new_v = "" if j >= len(new) or new[j] is None else str(new[j])
            if old_v != new_v:
                changes += 1
    return changes


FIELDS = ("time", "email", "action", "detail")
def _key(r):
    return tuple(str(r.get(f,"")) for f in FIELDS)
def merge_records(*groups):
    """合併多份紀錄去重, 按時間舊->新。"""
    seen, out = set(), []
    for g in groups:
        for r in g or []:
            if not isinstance(r, dict) or not r.get("action"):
                continue
            rec={f:str(r.get(f,"")) for f in FIELDS}
            if _key(rec) in seen: continue
            seen.add(_key(rec)); out.append(rec)
    return sorted(out, key=lambda r:(r["time"],r["email"],r["action"],r["detail"]))
def records_to_csv(records):
    buf=io.StringIO(); w=csv.DictWriter(buf, fieldnames=list(FIELDS)); w.writeheader()
    for r in merge_records(records): w.writerow(r)
    return buf.getvalue()
def records_from_csv(text):
    if not str(text or "").strip(): return []
    try:
        return merge_records(list(csv.DictReader(io.StringIO(text))))
    except Exception:
        return []
