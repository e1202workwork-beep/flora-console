"""全 app 共用日期欄：一鍵清除，唔使逐下刪年月日。

用法：clearable_date_input(st, container, label, value=..., key=...)
- 一般頁面：日期格隔籬有「清除」掣，一撳即刻清空（範圍日期清做空範圍）。
- st.form 入面（clear_mode="form_submit"）：清除係 form submit 掣，
  只清空日期，唔會觸發儲存；其他已填欄位保留。
- clear_on_submit 表單（clear_mode="checkbox"）：勾「清除」，
  撳儲存嗰陣日期當空白，唔會洗走其他已填欄位。
"""


def _clear(st, key, empty):
    st.session_state[key] = empty


def clearable_date_input(st, container, label, value=None, key=None,
                         disabled=False, clear_mode="button"):
    empty = () if isinstance(value, tuple) else None
    cols = container.columns([4, 1])
    picked = cols[0].date_input(label, value=value, key=key,
                                disabled=disabled)
    # 按鈕值唔可以由 session_state assign (StreamlitValueAssignmentNotAllowedError):
    # 舊 snapshot 可能還原咗清除掣嘅 bool 值入嚟, 建立按鈕前清走。
    if clear_mode in ("button", "form_submit"):
        try:
            st.session_state.pop(f"{key}__clear", None)
        except Exception:
            pass
    if clear_mode == "form_submit":
        cols[1].form_submit_button(
            "清除", on_click=_clear, args=(st, key, empty),
            disabled=disabled, help="一撳清空日期")
        return picked
    if clear_mode == "checkbox":
        clear = cols[1].checkbox("清除", key=f"{key}__clear",
                                 disabled=disabled,
                                 help="勾選後儲存，日期會變空白")
        return None if clear else picked
    cols[1].button("清除", key=f"{key}__clear", on_click=_clear,
                   args=(st, key, empty), disabled=disabled,
                   help="一撳清空日期")
    return picked


import re as _re
from datetime import date as _date, datetime as _datetime

_DT_TEXT = _re.compile(
    r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})"
    r"(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")


def date_only(value):
    """日期值一律 YYYY-MM-DD，唔加時間；非日期原樣回傳。"""
    if value is None:
        return ""
    if isinstance(value, _datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, _date):
        return value.isoformat()
    text = str(value).strip()
    if text in ("", "None", "nan", "NaT"):
        return ""
    m = _DT_TEXT.match(text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return value


def strip_date_times(df):
    """成表掃：datetime 欄同 'YYYY-MM-DD HH:MM:SS' 文字值全部去時間。"""
    out = df.copy()
    for col in out.columns:
        series = out[col]
        try:
            is_dt = str(series.dtype).startswith("datetime64")
        except Exception:
            is_dt = False
        if is_dt:
            out[col] = ["" if v is None or str(v) == "NaT"
                        else date_only(v) for v in series]
        else:
            out[col] = [date_only(v) if isinstance(v, (_datetime, _date))
                        or (isinstance(v, str) and _DT_TEXT.match(v.strip()))
                        else v for v in series]
    return out
