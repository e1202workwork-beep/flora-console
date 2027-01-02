"""In-platform problem reporting: pure logic, storage via Drive worksheet 問題報告."""
from datetime import datetime, timezone, timedelta

COLUMNS = ["時間", "用戶", "頁面／部門", "問題描述", "聯絡方法", "狀態"]
STATUSES = ["待處理", "處理中", "已解決"]
PAGES = ["查詢", "增加知識", "查詢訂單", "Sales", "Finance", "做賬",
         "Marketing", "Procurement", "HR", "Admin", "Dashboard", "其他"]


def hk_now():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def make_report(email, page, description, contact="", when=None):
    """回傳 (row, error)。描述必填。"""
    desc = str(description or "").strip()
    if not desc:
        return None, "請填寫問題描述，先可以提交。"
    row = {"時間": when or hk_now(),
           "用戶": str(email or "").strip() or "未登入",
           "頁面／部門": str(page or "其他").strip() or "其他",
           "問題描述": desc,
           "聯絡方法": str(contact or "").strip(),
           "狀態": "待處理"}
    return row, ""


def normalize_rows(rows):
    out = []
    for r in rows or []:
        row = {c: str((r or {}).get(c, "") or "") for c in COLUMNS}
        if row["狀態"] not in STATUSES:
            row["狀態"] = "待處理"
        # 空白問題報告唔計: 只有時間/狀態/頁面等預設欄、描述空白
        # 嘅 worksheet 空行唔係真報告, 唔入清單唔入待處理數。
        if row["問題描述"].strip().lower() not in ("", "nan", "none", "null"):
            out.append(row)
    return out


def append_report(rows, new_row):
    return normalize_rows(rows) + normalize_rows([new_row])


def update_status(rows, index, status):
    """回傳 (rows, error)。index 係 normalize 後嘅位置。"""
    rows = normalize_rows(rows)
    if status not in STATUSES:
        return rows, "狀態唔正確。"
    if not isinstance(index, int) or index < 0 or index >= len(rows):
        return rows, "搵唔到呢個報告。"
    rows[index]["狀態"] = status
    return rows, ""


def pending_count(rows):
    return sum(1 for r in normalize_rows(rows) if r["狀態"] == "待處理")
