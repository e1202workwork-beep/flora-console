"""表格顯示一致性：欄位選擇器、表格、垂直表單同一套欄位。

規則（Eric 2026-12-30）：下面表單加到咩，上面表格就要睇到咩。
- canonical_columns：去重、保序，必需欄補齊（明細欄唔可以唔見）。
- 顯示欄位選擇器預設全部欄，用戶自己先至隱藏。
- 表頭標籤同選擇器／表單同一套 label，唔好上面中文、下面英文。
- 日期欄用 TextColumn 顯示 YYYY-MM-DD 文字，唔俾 Streamlit
  自動轉成 11/3/2026 呢類地區格式。
"""
from date_widgets import strip_date_times

_DATE_HINTS = ("date", "日期", "due", "到期", "到位", "開始日")


def is_date_col(col):
    name = str(col).lower()
    return any(h in name for h in _DATE_HINTS)


def canonical_columns(columns, required=()):
    """去重保序 + 補必需欄（補喺 Attachment 之前）。"""
    cols = []
    for c in columns or []:
        if c not in cols:
            cols.append(c)
    for c in required or ():
        if c not in cols:
            if "Attachment" in cols:
                cols.insert(cols.index("Attachment"), c)
            else:
                cols.append(c)
    return cols


def ensure_columns(df, required=()):
    """DataFrame 補齊必需欄並按 canonical 欄序排，去重複欄。"""
    out = df.loc[:, ~df.columns.duplicated()].copy()
    cols = canonical_columns(list(out.columns), required)
    for c in cols:
        if c not in out.columns:
            out[c] = ""
    return out[cols]


def column_config(st, columns, label_fn=None):
    """表頭標籤跟選擇器／表單一致；日期欄鎖定 YYYY-MM-DD 文字。"""
    cfg = {}
    for c in columns or []:
        label = label_fn(c) if label_fn else str(c)
        if is_date_col(c):
            cfg[c] = st.column_config.TextColumn(label)
        else:
            cfg[c] = st.column_config.Column(label)
    return cfg


def display_df(st, df, label_fn=None, **kwargs):
    """st.dataframe 包裝：去時間、去重複欄、表頭標籤、日期格式鎖定。"""
    out = strip_date_times(df.loc[:, ~df.columns.duplicated()].copy())
    for c in out.columns:
        if is_date_col(c):
            out[c] = out[c].fillna("").astype(str).replace(
                {"None": "", "nan": "", "NaT": ""})
    kwargs.setdefault("use_container_width", True)
    kwargs.setdefault("hide_index", True)
    return st.dataframe(
        out, column_config=column_config(st, list(out.columns), label_fn),
        **kwargs)


def show_table(st, df, key, label_fn=None, required=(), select=False):
    """顯示欄位選擇器（預設全部）+ 表格，同一套 canonical 欄位。

    回傳 (已選欄位, dataframe event 或 None)。
    """
    out = ensure_columns(df, required)
    cols = list(out.columns)
    # label_fn 冇俾（workflow 採購/HR/Admin 頁）唔可以傳 format_func=None
    # 俾 st.multiselect: Streamlit 會拎 None 去 format 每個選項 -> TypeError
    # 成頁冧（採購批核撳入去即爆）。冇 label_fn 就用 str。
    shown = st.multiselect(
        "顯示欄位", cols, default=cols,
        key=f"showcols_{key}_{abs(hash(tuple(cols))) % 999999}",
        format_func=label_fn if callable(label_fn) else str) if cols else []
    view = out[shown] if shown else out
    if select:
        event = display_df(st, view, label_fn=label_fn,
                           on_select="rerun", selection_mode="single-row",
                           key=f"table_{key}")
        return shown, event
    display_df(st, view, label_fn=label_fn)
    return shown, None
