"""CSV 下載公式注入防護 (2026-12-31)。

Excel / Google Sheets 開 CSV 時, 以 = + - @ 開頭嘅格會當公式行。
下載時喺危險文字前面加單引號 ', Excel 只顯示文字唔行公式;
上載返嚟時自動剝走嗰個 ', 原值不變, 來回多次唔積累。

點分「防護加嘅 '」同「用戶自己打嘅 '」:
- 下載: 原值只要剝走前置空白/tab/CR 後以 = + - @ 開頭 (且唔係真數字),
  就無條件加多個 '。用戶原值本身以 ' 開頭都照加。
- 上載: 只喺「' 後面跟住嘅內容本身係危險開頭」時先剝走一個 '。
  所以 '=abc (用戶打) 下載變 ''=abc, 上載剝一個還原 '=abc;
  'hello (用戶打) 下載唔變, 上載亦唔剝。逐格可逆。
"""
import re

_DANGEROUS = ("=", "+", "-", "@")
# 真數字: 負數/小數/千分位/百分比/科學記數, Excel 當數字啱嘅, 唔加防護
_NUMERIC = re.compile(
    r"^[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?%?$|^[+-]?\.\d+%?$|"
    r"^[+-]?\d+(\.\d+)?[eE][+-]?\d+$")
# 電話: +85212345678 類, 純數字但 Excel 會食咗個 + 號, 要當文字保護
_PHONE = re.compile(r"^\+\d{8,15}$")


def _is_dangerous(text):
    stripped = text.lstrip(" \t\r\n")
    if not stripped or stripped[0] not in _DANGEROUS:
        return False
    core = stripped.strip()
    if _PHONE.match(core):
        return True
    if _NUMERIC.match(core):
        return False
    return True


def _is_guarded(value):
    # 下載防護嘅形態: ' + (危險開頭, 或本身已係防護形態)
    return (value.startswith("'")
            and (_is_dangerous(value[1:]) or _is_guarded(value[1:])))


def guard_cell(value):
    if isinstance(value, str) and (_is_dangerous(value) or _is_guarded(value)):
        return "'" + value
    return value


def unguard_cell(value):
    if isinstance(value, str) and _is_guarded(value):
        return value[1:]
    return value


def guard_df(df):
    """回傳加咗防護嘅副本 (格 + 欄名), 原 df 唔郁。"""
    out = df.copy()
    out.columns = [guard_cell(c) if isinstance(c, str) else c for c in out.columns]
    for col in out.columns:
        if out[col].dtype == object:
            out[col] = out[col].map(guard_cell)
    return out


def unguard_df(df):
    """上載還原: 剝走下載時加嘅防護 ' (格 + 欄名)。"""
    out = df.copy()
    out.columns = [unguard_cell(c) if isinstance(c, str) else c for c in out.columns]
    for col in out.columns:
        if out[col].dtype == object:
            out[col] = out[col].map(unguard_cell)
    return out


def csv_download_bytes(df):
    """所有俾用戶下載嘅 CSV 統一經呢度: 加防護 + utf-8-sig (Excel 開唔亂碼)。"""
    return guard_df(df).to_csv(index=False).encode("utf-8-sig")
