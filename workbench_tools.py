"""部門工作台純邏輯: 每筆 transaction 穩定 ID + 附件綁定。

附件唔可以用行號做 key: 排序、save-append、重新 import 之後行號會變,
invoice/receipt 會掛去另一筆 transaction。改用 Transaction ID 綁定,
排序/移動欄/隱藏欄都唔影響。CSV 保留 Transaction ID, 之後駁 Drive
持久化嗰陣可以靠 ID 搵返附件。
"""
import hashlib
import uuid

import pandas as pd

TX_ID = "Transaction ID"
ATTACHMENT = "Attachment"
NO = "No."
MANAGED_COLS = (NO, TX_ID, ATTACHMENT)


def _new_id():
    return uuid.uuid4().hex[:12]


def ensure_workbench(df):
    """補齊 No.（最前）/ Transaction ID / Attachment（最後）, ID 唯一, 行號重排。"""
    out = df.copy()
    for col in MANAGED_COLS:
        if col not in out.columns:
            out[col] = ""
    seen = set()
    ids = []
    for value in out[TX_ID].astype(object):
        tx = "" if pd.isna(value) else str(value).strip()
        if not tx or tx in seen:
            tx = _new_id()
        seen.add(tx)
        ids.append(tx)
    out[TX_ID] = ids
    out[ATTACHMENT] = out[ATTACHMENT].fillna("").astype(object)
    cols = [NO] + [c for c in out.columns if c not in MANAGED_COLS] + [TX_ID, ATTACHMENT]
    out = out[cols]
    out[NO] = range(1, len(out) + 1)
    return out


def pad_rows(df, n):
    """用戶揀第 n 行加附件但表未有嗰行: 補空白行到 n（上限防打錯大數）。"""
    out = ensure_workbench(df)
    n = min(int(n), len(out) + 100)
    if len(out) >= n:
        return out
    blank = pd.DataFrame([{c: "" for c in out.columns}] * (n - len(out)))
    return ensure_workbench(pd.concat([out, blank], ignore_index=True))


def file_key(name, content):
    return hashlib.sha256(name.encode("utf-8") + b"\0" + content).hexdigest()


def merge_attachments(existing, new_files):
    """existing/new_files: [(filename, bytes)]; 同名同內容唔重複加。回傳 (merged, added)。"""
    merged = list(existing or [])
    known = {file_key(name, content) for name, content in merged}
    added = 0
    for name, content in new_files or []:
        key = file_key(name, content)
        if key not in known:
            merged.append((name, content))
            known.add(key)
            added += 1
    return merged, added


def attachment_names(files):
    return "; ".join(name for name, _ in files or [])


def sync_editor(old, edited):
    """data_editor 只顯示部分欄嗰陣, 將隱藏欄按 index 駁返, 新增/刪除行都啱。"""
    out = edited.copy()
    for col in old.columns:
        if col not in out.columns:
            out[col] = old[col].reindex(out.index)
    out = out.fillna("")
    return ensure_workbench(out)


def append_saved(saved, current):
    """Save-append: 已 save 過嘅 Transaction ID 唔重複入。回傳 (combined, added, skipped)。"""
    current = ensure_workbench(current)
    if saved is None or len(saved) == 0:
        return current.copy(), len(current), 0
    saved = ensure_workbench(saved)
    known = set(saved[TX_ID])
    fresh = current[~current[TX_ID].isin(known)]
    combined = ensure_workbench(pd.concat([saved, fresh], ignore_index=True))
    return combined, len(fresh), len(current) - len(fresh)


def _nonblank_rows(df):
    """剔走完全空白行（No./Transaction ID/Attachment 唔計內容）。"""
    out = ensure_workbench(df)
    content_cols = [c for c in out.columns if c not in MANAGED_COLS]
    if not content_cols:
        return out.iloc[0:0].copy(), len(out)
    mask = out[content_cols].fillna("").astype(str).apply(
        lambda row: any(v.strip() for v in row), axis=1)
    kept = ensure_workbench(out[mask].reset_index(drop=True))
    return kept, int((~mask).sum())


def save_snapshot(current):
    """儲存此工作頁：已儲存版本 = 而家張表（空白行剔走）。
    回傳 (saved, blank_skipped)。修改、刪除都會反映。"""
    return _nonblank_rows(current)


def upsert_saved(saved, current):
    """加入已儲存紀錄之後：新 Transaction ID 順序加入原本紀錄之後，
    已存在嘅 ID 更新內容（唔再跳過，改完再儲存唔會唔見）。
    唔會刪除已儲存但而家張表冇嘅行（例如再 import 新 bank statement）。
    回傳 (combined, added, updated, blank_skipped)。"""
    current, blank = _nonblank_rows(current)
    if saved is None or len(saved) == 0:
        return current.copy(), len(current), 0, blank
    saved, _ = _nonblank_rows(saved)
    cols = list(saved.columns) + [c for c in current.columns
                                  if c not in saved.columns]
    saved = saved.reindex(columns=cols, fill_value="")
    current = current.reindex(columns=cols, fill_value="")
    pos = {tx: i for i, tx in enumerate(saved[TX_ID])}
    added = updated = 0
    new_rows = []
    for _, row in current.iterrows():
        tx = row[TX_ID]
        if tx in pos:
            i = pos[tx]
            if any(str(saved.at[i, c]) != str(row[c])
                   for c in cols if c != NO):
                for c in cols:
                    if c != NO:
                        saved.at[i, c] = row[c]
                updated += 1
        else:
            new_rows.append(row)
            added += 1
    if new_rows:
        saved = pd.concat([saved, pd.DataFrame(new_rows)],
                          ignore_index=True)
    return ensure_workbench(saved), added, updated, blank
