"""跨部門流程頁面：Procurement 入貨/出貨、HR 入職、Admin 合約、Finance 待付款。

頁面結構（專業/高效/有組織）：頂部狀態總覽 → 流程一覽 → 清單 →
下一步操作（只顯示當前狀態要做嘅一步）→ 修改詳情 / 新增。
所有表存 Drive worksheet（CSV），跟現有 Drive-save 規則；示範模式只存 session。
權限跟現有 per-email 部門 無/只讀/可編輯；老闆批核只限管理員帳戶。
"""
import datetime
import importlib as _importlib

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.03-r28"
DEGRADED = []  # 缺模組/函式清單; 頁面頂部顯示警告, 唔靜默降級

def _imp(mod, name, fallback):
    try:
        return getattr(_importlib.import_module(mod), name)
    except Exception:
        tag = f"{mod}.{name}"
        if tag not in DEGRADED:
            DEGRADED.append(tag)
        return fallback

def _s(v):
    return "" if v is None else str(v).strip()

def _num(v):
    try:
        return float(str(v or "").replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0

# ctx 容錯: email/admin/dept_perm/demo 傳 callable 或值都得。
# 之前假設全部 callable，傳咗字串/bool 就 TypeError 成頁冧，
# 批核人又寫唔入。統一經呢度拎，拎唔到俾安全預設唔爆。
def _ctx_call(ctx, key, default=None, *args):
    v = (ctx or {}).get(key, default) if isinstance(ctx, dict) else default
    if not callable(v):
        return v
    try:
        return v(*args)
    except TypeError:
        # callable 參數數目唔啱 (例如 dept_perm=lambda: "可編輯"):
        # 試唔帶參數, 唔好成頁 TypeError 冧
        try:
            return v()
        except Exception:
            return default
    except Exception:
        return default

def _ctx_email(ctx):
    email = _s(_ctx_call(ctx, "email", ""))
    if email and email != "未登入":
        return email
    return "示範用戶" if _ctx_demo(ctx) else (email or "未登入")

def _ctx_admin(ctx):
    return bool(_ctx_call(ctx, "admin", False))

def _ctx_demo(ctx):
    return bool(_ctx_call(ctx, "demo", False))

def _ctx_perm(ctx, dept):
    return _s(_ctx_call(ctx, "dept_perm", "無", dept)) or "無"

def _approver_stamp(ctx):
    """批核人/日期蓋章: 永遠有值，唔好批完先發現批核人空白。"""
    return f"{_ctx_email(ctx)} {today()}"

# 批核欄 -> 批核人/日期欄: 任何路徑改批核狀態都要連批核人一齊寫
APPROVER_COLS = {
    "老闆批核": "批核人/日期",
    "部門Head批核": "部門Head批核人/日期",
    "老闆付款批核": "老闆付款批核人/日期",
    "Admin Review": "Admin Review人/日期",
    "老闆Approval": "老闆Approval人/日期",
}
APPROVED_VALUES = {"已批核", "不批核", "已Review"}

def _norm_ctx(ctx):
    """ctx 型別統一: email/demo/dept_perm 一律 callable、admin 一律
    bool。邊個 caller 傳值邊個傳函式都唔會 TypeError。"""
    ctx = dict(ctx) if isinstance(ctx, dict) else {}
    _email, _admin = _ctx_email(ctx), _ctx_admin(ctx)
    _demo, _perm = _ctx_demo(ctx), ctx.get("dept_perm")
    ctx["email"] = lambda: _email
    ctx["admin"] = _admin
    ctx["demo"] = lambda: _demo
    if callable(_perm):
        ctx["dept_perm"] = lambda d: _s(
            _ctx_call({"dept_perm": _perm}, "dept_perm", "無", d)) or "無"
    elif isinstance(_perm, dict):
        ctx["dept_perm"] = lambda d: _s(_perm.get(d)) or "無"
    elif isinstance(_perm, str) and _perm:
        ctx["dept_perm"] = lambda d: _perm
    else:
        ctx["dept_perm"] = lambda d: "無"
    # 其餘 ctx callable 缺失/非 callable 都俾安全預設, 批核路徑唔爆
    if not callable(ctx.get("ensure")):
        ctx["ensure"] = lambda df: df
    if not callable(ctx.get("drive")):
        ctx["drive"] = lambda *a, **k: None
    if not callable(ctx.get("log")):
        ctx["log"] = lambda *a, **k: None
    if not callable(ctx.get("duplicate")):
        ctx["duplicate"] = lambda df, idx: (df, -1)
    if not callable(ctx.get("load_dept")):
        ctx["load_dept"] = lambda *a, **k: None
    if not callable(ctx.get("ws_version")):
        ctx.pop("ws_version", None)
    if not isinstance(ctx.get("dept_labels"), dict):
        ctx["dept_labels"] = {}
    return ctx

clearable_date_input = _imp(
    "date_widgets", "clearable_date_input",
    lambda st, parent, label, value=None, **k: parent.date_input(
        label, value=value, key=k.get("key")))
strip_date_times = _imp("date_widgets", "strip_date_times", lambda x: x)
csv_download_bytes = _imp(
    "csv_safety", "csv_download_bytes",
    lambda df, *a, **k: df.to_csv(index=False).encode("utf-8-sig"))
unguard_df = _imp("csv_safety", "unguard_df", lambda x: x)
display_df = _imp("table_display", "display_df", lambda st, df, **k: st.dataframe(df))
show_table = _imp("table_display", "show_table",
                  lambda st, df, *a, **k: st.dataframe(df))

# workflow_tools 缺/舊版: 欄位用最小集補齊 (唔 KeyError), 狀態函式回
# 「版本不一致」而唔係亂估狀態; 批核/找數呢啲寫入動作喺降級時停用
# (見 _degraded_banner + 各 render 嘅 DEGRADED 檢查)。
CONTRACT_COLS = _imp("workflow_tools", "CONTRACT_COLS", ["合約編號", "事項/合約名稱", "供應商", "到期日", "流程狀態"])
DEPARTMENTS = _imp("workflow_tools", "DEPARTMENTS",
                   ["Sales", "Marketing", "Finance", "Procurement", "HR", "Admin"])
INBOUND_COLS = _imp("workflow_tools", "INBOUND_COLS",
                    ["申請編號", "申請部門", "申請人", "供應商", "項目", "數量",
                     "收貨部門", "貨幣", "申請金額", "應付金額", "差額待下批",
                     "老闆批核", "流程狀態"])
ONBOARD_COLS = _imp("workflow_tools", "ONBOARD_COLS",
                    ["員工姓名", "部門", "職位", "到位日期", "流程狀態"])
OUTBOUND_COLS = _imp("workflow_tools", "OUTBOUND_COLS",
                     ["Sales訂單/Invoice No.", "客戶", "項目", "備貨狀態", "流程狀態"])
PAYMENT_TERMS = _imp("workflow_tools", "PAYMENT_TERMS", ["即時", "30日", "60日"])
RECEIVING_DEPTS = _imp("workflow_tools", "RECEIVING_DEPTS", DEPARTMENTS)
contract_alerts = _imp("workflow_tools", "contract_alerts", lambda *a, **k: [])
contract_status = _imp("workflow_tools", "contract_status",
                       lambda r, on=None: _s((r or {}).get("流程狀態")) or "版本不一致")
fmt = _imp("workflow_tools", "fmt", lambda v: f"{_num(v):,.2f}")
inbound_status = _imp("workflow_tools", "inbound_status",
                      lambda r: _s((r or {}).get("流程狀態")) or "版本不一致")
num = _imp("workflow_tools", "num", _num)
onboard_alerts = _imp("workflow_tools", "onboard_alerts", lambda *a, **k: [])
onboard_status = _imp("workflow_tools", "onboard_status",
                      lambda r: _s((r or {}).get("流程狀態")) or "版本不一致")
outbound_status = _imp("workflow_tools", "outbound_status",
                       lambda r: _s((r or {}).get("備貨狀態")) or "版本不一致")
payable_rows = _imp("workflow_tools", "payable_rows", lambda *a, **k: [])
refresh_inbound = _imp("workflow_tools", "refresh_inbound", lambda r: dict(r or {}))
s = _imp("workflow_tools", "s", _s)
today = _imp("workflow_tools", "today",
             lambda: datetime.date.today().isoformat())

def _degraded_banner(ctx):
    """混版警告: 顯示俾用戶睇, 唔靜默降級。回 True 表示降級中。"""
    if not DEGRADED:
        return False
    ctx["st"].error(
        "⚠ 版本不一致：以下模組/函式未能載入（部署快取混版），"
        "相關流程已降級顯示、寫入動作停用以保護數據，"
        "請等部署完成後重新整理：" + "、".join(DEGRADED))
    return True

SHEETS = {"Procurement入貨": INBOUND_COLS, "Procurement出貨": OUTBOUND_COLS,
          "HR入職": ONBOARD_COLS, "Admin合約": CONTRACT_COLS}

ENUMS = {
    "申請部門": DEPARTMENTS, "部門": DEPARTMENTS, "收貨部門": RECEIVING_DEPTS,
    "貨幣": ["HKD", "USD", "RMB", "JPY", "EUR"],
    "收貨狀態": ["未收貨", "全部收到", "部分收到"],
    "改單方式": ["", "Revised Invoice", "Credit Note"],
    "付款方式": PAYMENT_TERMS,
    "備貨狀態": ["待備貨", "備貨中", "已出貨"],
    "Head通知狀態": ["未通知", "已通知"], "Admin通知狀態": ["未通知", "已通知"],
    "HR開權限狀態": ["未開", "已開"],
    "續約決定": ["未決定", "續約", "不續約"], "需要Quotation": ["否", "是"],
    "類別": ["租約", "服務合約", "設備/保養", "保險", "軟件/訂閱", "其他"],
}
DATE_COLS = {"申請日期", "PO日期", "收貨日期", "付款日期", "要求出貨日期",
             "出貨日期", "到位日期", "Head確認日期", "開權限日期",
             "開始日", "到期日", "Quotation日期"}
READONLY_COLS = {"流程狀態", "申請金額", "應付金額", "差額待下批"}


def _ensure_sheet_cols(ctx, name, df):
    """補齊呢張表應有欄位（唔刪用戶自加欄）。
    session 入面可能係舊版 schema / 上載取代後嘅子集表 / 其他頁
    load_dept_df 先載入嘅表，缺衍生欄（申請金額/流程狀態等）嗰陣
    直接 df.columns.get_loc(c) 會 KeyError，要喺用之前補返。"""
    import pandas as _pd
    if df is None or not isinstance(df, _pd.DataFrame):
        df = _pd.DataFrame(columns=SHEETS.get(name, []))
    df = df.loc[:, ~df.columns.duplicated()].copy()
    for c in SHEETS.get(name, []):
        if c not in df.columns:
            df[c] = ""
    _ensure = ctx.get("ensure") if isinstance(ctx, dict) else None
    return _ensure(df) if callable(_ensure) else df


def _set_cell(df, idx, col, value):
    if col not in df.columns:
        df[col] = ""
    # 數字欄寫字串（金額 "1,200.00"/批核人）喺新 pandas 會
    # LossySetitemError: 寫入前將該欄轉 object，值原樣保留。
    if str(df[col].dtype) != "object":
        df[col] = df[col].astype(object)
    df.iloc[idx, df.columns.get_loc(col)] = value


def load_sheet(ctx, name):
    st, pd = ctx["st"], ctx["pd"]
    key = f"dept_{name}"
    if not isinstance(st.session_state.get(key), pd.DataFrame):
        st.session_state.pop(key, None)
        st.session_state.pop(f"drive_loaded_{name}", None)
    # 版本失效: 其他頁/用戶 save 咗（bump 版本），session 舊表唔好再用
    _ver = _ctx_call(ctx, "ws_version", None, name)
    if (_ver is not None and key in st.session_state
            and st.session_state.get(f"_dept_ver_{name}", -1) != _ver):
        st.session_state.pop(key, None)
        st.session_state.pop(f"drive_loaded_{name}", None)
    if key not in st.session_state or st.session_state.get(f"drive_loaded_{name}") is not True:
        st.session_state[f"drive_loaded_{name}"] = True
        drive = _ctx_call(ctx, "drive", None, "get_worksheet", name)
        if isinstance(drive, dict) and drive.get("csv"):
            import io
            df = pd.read_csv(io.StringIO(drive["csv"]), dtype=str).fillna("")
        else:
            df = pd.DataFrame(columns=SHEETS.get(name, []))
        st.session_state[key] = _ensure_sheet_cols(ctx, name, df)
        if _ver is not None:
            st.session_state[f"_dept_ver_{name}"] = _ver
    else:
        # 已載入都要再補欄：舊 session / 其他頁改過張表都唔可以缺欄爆 KeyError
        st.session_state[key] = _ensure_sheet_cols(
            ctx, name, st.session_state[key])
    return st.session_state[key]


def save_sheet(ctx, name, df, action):
    st = ctx["st"]
    if DEGRADED:
        # 混版降級: 停寫入保護數據, 唔好用舊邏輯覆寫 Drive
        st.error("⚠ 版本不一致，寫入已停用，未儲存。請等部署完成後"
                 "重新整理再試：" + "、".join(DEGRADED))
        return False
    _ensure = ctx.get("ensure") if isinstance(ctx, dict) else None
    df = _ensure(df) if callable(_ensure) else df
    st.session_state[f"dept_{name}"] = df
    res = _ctx_call(ctx, "drive", None, "save_worksheet", name,
                    df.to_csv(index=False))
    # save 即 bump 版本（app _drive_worksheet 做），session 版本跟返，
    # 唔好俾自己啱啱儲存嘅表俾版本檢查當舊表清走。
    _ver = _ctx_call(ctx, "ws_version", None, name)
    if _ver is not None:
        st.session_state[f"_dept_ver_{name}"] = _ver
        st.session_state[f"drive_loaded_{name}"] = True
    _ctx_call(ctx, "log", None, action, name)
    if isinstance(res, dict) and res.get("ok"):
        return True
    st.warning("已更新畫面，但未確認存入 Drive，請再儲存一次。")
    return False


def _rows(df):
    return [r for r in df.to_dict("records")
            if any(s(v) for k, v in r.items()
                   if k not in ("No.", "Transaction ID", "Attachment"))]


def _summary(ctx, rows, status_fn, order):
    st = ctx["st"]
    counts = {}
    for r in rows:
        counts[status_fn(r)] = counts.get(status_fn(r), 0) + 1
    shown = [k for k in order if counts.get(k)] + \
            [k for k in counts if k not in order]
    if not shown:
        st.info("暫時未有紀錄，喺下面「新增」開始。")
        return
    cols = st.columns(min(len(shown), 5))
    for i, k in enumerate(shown[:5]):
        cols[i].metric(k, counts[k])
    if len(shown) > 5:
        st.caption("其他狀態：" + "、".join(f"{k} {counts[k]}" for k in shown[5:]))


def _apply_focus(ctx, sheet, df, labels, key):
    """Sidebar alert 跳轉：預選嗰筆紀錄（用一次即清，唔阻之後自己揀）。"""
    st = ctx["st"]
    focus = st.session_state.get("wf_focus") or {}
    if focus.get("sheet") != sheet:
        return
    for label, i in labels.items():
        r = df.iloc[i].to_dict()
        if (focus.get("tx") and s(r.get("Transaction ID")) == focus["tx"]) or \
                (focus.get("code") and focus["code"] in
                 [s(r.get(c)) for c in ("申請編號", "合約編號", "員工姓名",
                                        "事項/合約名稱", "Sales訂單/Invoice No.")]):
            st.session_state[key] = label
            st.session_state.pop("wf_focus", None)
            return


def _picker(ctx, df, label_fn, key, sheet=None):
    st = ctx["st"]
    idxs = [i for i, r in enumerate(df.to_dict("records"))
            if any(s(v) for k, v in r.items()
                   if k not in ("No.", "Transaction ID", "Attachment"))]
    if not idxs:
        return None
    labels = {f"No. {i + 1}｜{label_fn(df.iloc[i].to_dict())}": i for i in idxs}
    if sheet:
        _apply_focus(ctx, sheet, df, labels, key)
    pick = st.selectbox("揀一筆處理", list(labels), key=key)
    return labels[pick]


def _field(ctx, col, cur, key):
    st, pd = ctx["st"], ctx["pd"]
    if col in ENUMS:
        opts = ENUMS[col]
        if cur and cur not in opts:
            opts = [cur] + opts
        return st.selectbox(col, opts, index=opts.index(cur) if cur in opts else 0,
                            key=key)
    if col in DATE_COLS:
        dv = pd.to_datetime(cur, errors="coerce")
        picked = clearable_date_input(st, st, col, value=None if pd.isna(dv) else dv.date(), key=key)
        return picked.isoformat() if picked else ""
    return st.text_input(col, value=cur, key=key,
                         disabled=col in READONLY_COLS)


def _edit_expander(ctx, name, df, idx, cols, can_edit, refresh=None):
    st = ctx["st"]
    if idx is None or not can_edit:
        return
    with st.expander("修改詳情（垂直填寫，改完撳儲存）", expanded=False):
        # widget key 綁 Transaction ID，唔淨係行號：排序/刪除後同一行號
        # 換咗另一筆，舊 widget 值（尤其到期日）唔會黐住新嗰筆儲存。
        _tx = s(df.iloc[idx].get("Transaction ID")) or str(idx)
        # 同表格同一套欄位: 管理欄都顯示（只讀）
        for c in ("No.", "Transaction ID", "Attachment"):
            if c in df.columns:
                st.text_input(c, value=s(df.iloc[idx].get(c)),
                              key=f"wf_edit_ro_{name}_{_tx}_{c}", disabled=True)
        vals = {}
        for c in cols:
            vals[c] = _field(ctx, c, s(df.iloc[idx].get(c)),
                             f"wf_edit_{name}_{_tx}_{c}")
        c1, c2 = st.columns(2)
        if c1.button("儲存修改", key=f"wf_save_{name}_{_tx}"):
            # 人手喺表單改批核狀態: 批核人空白/未改就自動蓋章，
            # 唔好出現「已批核但冇批核人」。
            for _col, _who in APPROVER_COLS.items():
                if _col in vals and _who in vals \
                        and _s(vals.get(_col)) in APPROVED_VALUES \
                        and _s(vals.get(_col)) != s(df.iloc[idx].get(_col)) \
                        and _s(vals.get(_who)) == s(df.iloc[idx].get(_who)):
                    vals[_who] = _approver_stamp(ctx)
            for c, v in vals.items():
                if c not in READONLY_COLS:
                    _set_cell(df, idx, c, v)
            if refresh:
                row = refresh(df.iloc[idx].to_dict())
                for c in cols:
                    if c in row:
                        _set_cell(df, idx, c, row[c])
            save_sheet(ctx, name, df, f"{name} 修改一筆")
            st.success("已儲存")
            st.rerun()
        if c2.button("📋 複製成行", key=f"wf_copy_{name}_{_tx}"):
            copied, new_idx = ctx["duplicate"](df, idx)
            if new_idx >= 0:
                save_sheet(ctx, name, copied, f"{name} 複製成行")
                st.success(f"已複製做第 {new_idx + 1} 行，入去改完儲存。")
                st.rerun()


def _add_expander(ctx, name, df, cols, defaults, can_edit, refresh=None):
    st, pd = ctx["st"], ctx["pd"]
    if not can_edit:
        return
    with st.expander("＋ 新增一筆", expanded=not len(_rows(df))):
        st.caption("No. / Transaction ID / Attachment 儲存時自動生成，"
                   "同表格同一套欄位。")
        vals = {}
        for c in cols:
            vals[c] = _field(ctx, c, defaults.get(c, ""),
                             f"wf_add_{name}_{c}")
        if st.button("儲存新增", key=f"wf_addbtn_{name}"):
            # defaults 入面唔喺表單欄嘅值（續約決定/需要Quotation/付款方式等）
            # 都要存入，唔好靜靜雞唔見。
            for _k, _v in (defaults or {}).items():
                vals.setdefault(_k, _v)
            if refresh:
                vals = refresh(vals)
            new = ctx["ensure"](pd.concat([df, pd.DataFrame([vals])],
                                           ignore_index=True))
            save_sheet(ctx, name, new, f"{name} 新增一筆")
            # 清走新增表單 widget 值，下一筆唔好黐住上一筆嘅到期日等欄位
            for _k in [k for k in list(st.session_state.keys())
                       if k.startswith(f"wf_add_{name}_")]:
                st.session_state.pop(_k, None)
            st.success("已新增")
            st.rerun()


def _csv_tools(ctx, name, df, can_edit):
    st, pd = ctx["st"], ctx["pd"]
    c1, c2 = st.columns(2)
    if can_edit and not ctx["demo"]():
        up = c1.file_uploader("上載 CSV（完全取代呢張表）", type=["csv"],
                              key=f"wf_up_{name}")
        if up is not None and st.session_state.get(f"wf_upseen_{name}") != (up.name, up.size):
            st.session_state[f"wf_upseen_{name}"] = (up.name, up.size)
            try:
                new = unguard_df(pd.read_csv(up, dtype=str).fillna(""))
                for c in SHEETS[name]:
                    if c not in new.columns:
                        new[c] = ""
                save_sheet(ctx, name, new, f"{name} 上載 CSV 取代")
                st.success(f"{up.name}：已完全取代，共 {len(new)} 行")
                st.rerun()
            except Exception as e:
                st.error(str(e))
    c2.download_button("⬇ 下載 CSV", data=csv_download_bytes(strip_date_times(df)),
                       file_name=f"{name}_{today()}.csv", mime="text/csv",
                       key=f"wf_dl_{name}")


def _apply(ctx, name, df, idx, updates, action, refresh=None):
    st = ctx["st"]
    updates = dict(updates or {})
    # 批核狀態一改，批核人/日期自動蓋章（呼叫方冇俾都唔會空白）
    for _col, _who in APPROVER_COLS.items():
        if _s(updates.get(_col)) in APPROVED_VALUES \
                and not _s(updates.get(_who)):
            updates[_who] = _approver_stamp(ctx)
    for c, v in updates.items():
        if c not in df.columns:
            df[c] = ""
        _set_cell(df, idx, c, v)
    if refresh:
        row = refresh(df.iloc[idx].to_dict())
        for c, v in row.items():
            if c in df.columns:
                _set_cell(df, idx, c, v)
    save_sheet(ctx, name, df, action)
    st.success(action + " — 已儲存")
    st.rerun()


def _attachments(ctx, name, df, idx, can_edit, label):
    """附件跟單：supplier invoice / 合約文件綁 Transaction ID 存 Drive。"""
    st = ctx["st"]
    if idx is None or "attachment" not in ctx:
        return
    row = df.iloc[idx].to_dict()
    tx = s(row.get("Transaction ID"))
    with st.expander(f"📎 {label}", expanded=False):
        if "att_downloads" in ctx:
            ctx["att_downloads"](name, row, f"wf_att_{name}_{idx}")
        if can_edit and not ctx["demo"]():
            files = st.file_uploader("上載附件（可多份，任何檔案類型）",
                                     accept_multiple_files=True,
                                     key=f"wf_att_up_{name}_{tx}")
            if files:
                import base64 as b64
                done = st.session_state.setdefault(f"wf_att_done_{name}_{tx}", set())
                fresh = [f for f in files if (f.name, f.size) not in done]
                for f in fresh:
                    done.add((f.name, f.size))
                    ctx["attachment"]("upload_tx_attachment", name, tx,
                                      filename=f.name,
                                      content_b64=b64.b64encode(
                                          f.getvalue()).decode())
                if fresh:
                    names = [n.strip() for n in
                             s(row.get("Attachment")).split(";") if n.strip()]
                    names += [f.name for f in fresh if f.name not in names]
                    _set_cell(df, idx, "Attachment", "; ".join(names))
                    save_sheet(ctx, name, df, f"{name} 上載附件")
                    st.success("已上載附件，跟住呢一筆紀錄。")
                    st.rerun()


# ---------------- Procurement 入貨 ----------------
def render_inbound(ctx):
    ctx = _norm_ctx(ctx)
    _degraded_banner(ctx)
    st = ctx["st"]
    name = "Procurement入貨"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        row = refresh_inbound(dict(r))
        for c in ("申請金額", "應付金額", "差額待下批", "流程狀態"):
            _set_cell(df, i, c, row.get(c, ""))
    st.subheader("Procurement — 入貨流程")
    st.caption("申請 → 老闆批核 → PO → Supplier Invoice → 收貨確認（全部/部分）"
               "→ 部門 Head 批核 → 老闆批核付款 → Finance 待付款")
    rows = _rows(df)
    _summary(ctx, rows, inbound_status,
             ["待老闆批核", "待落PO", "待Supplier Invoice", "待收貨確認",
              "待部門Head批核", "待老闆批核付款", "待付款（Finance）", "已付款"])
    if rows:
        # 同下面表單同一套欄位: 選擇器預設全部
        show_table(st, df, "wf_inbound", required=INBOUND_COLS)
    idx = _picker(ctx, df, lambda r: f"{s(r.get('申請編號')) or s(r.get('供應商'))}"
                  f"｜{s(r.get('項目'))}｜{inbound_status(r)}", "wf_pick_in", sheet=name)
    proc_edit = ctx["dept_perm"]("Procurement") == "可編輯" or ctx["admin"]
    if idx is not None:
        row = df.iloc[idx].to_dict()
        status = inbound_status(row)
        st.markdown(f"**下一步：{status}**")
        recv_dept = s(row.get("收貨部門")) or "Admin"
        recv_edit = ctx["admin"] or ctx["dept_perm"](recv_dept) == "可編輯"
        if status == "待老闆批核":
            if ctx["admin"]:
                c1, c2 = st.columns(2)
                if c1.button("老闆批核", key="in_boss_ok"):
                    _apply(ctx, name, df, idx,
                           {"老闆批核": "已批核",
                            "批核人/日期": f"{ctx['email']()} {today()}"},
                           "入貨老闆批核", refresh_inbound)
                _reason = st.text_input("不批核理由（通知申請人）", key="in_boss_reason")
                # 理由未填: 訊息存 session 並喺同一頁同一申請顯示,
                # rerun/切換都唔會唔見, 狀態唔變、唔跳頁。
                _reject_err = st.session_state.get("in_boss_reject_error")
                if _reject_err:
                    st.error(_reject_err)
                if c2.button("不批核", key="in_boss_no"):
                    try:
                        from approval_tools import validate_rejection
                        _err = validate_rejection(_reason)
                    except Exception:
                        _err = ("" if _reason.strip() else
                                "請填寫不批核理由，申請人先知點改再交。未不批核，仲喺呢頁。")
                    if _err:
                        st.session_state["in_boss_reject_error"] = _err
                        st.error(_err)
                    else:
                        st.session_state.pop("in_boss_reject_error", None)
                        _apply(ctx, name, df, idx,
                               {"老闆批核": "不批核", "批核理由": _reason.strip(),
                                "批核人/日期": f"{ctx['email']()} {today()}"},
                               "入貨老闆不批核", refresh_inbound)
            else:
                st.caption("等老闆（管理員帳戶）批核，先可以落 PO。")
        elif status == "待落PO" and proc_edit:
            with st.form("in_po_form"):
                po = st.text_input("PO編號")
                po_date = clearable_date_input(st, st, "PO日期", value=datetime.date.today(), key=f"in_po_date_{idx}", clear_mode="form_submit")
                if st.form_submit_button("落 PO"):
                    _apply(ctx, name, df, idx,
                           {"PO編號": po.strip(), "PO日期": po_date.isoformat() if po_date else ""},
                           "入貨落 PO", refresh_inbound)
        elif status == "待Supplier Invoice" and proc_edit:
            with st.form("in_inv_form"):
                inv_no = st.text_input("Supplier Invoice No.")
                inv_amt = st.text_input("Invoice金額", value=s(row.get("申請金額")))
                if st.form_submit_button("登記 Supplier Invoice"):
                    _apply(ctx, name, df, idx,
                           {"Supplier Invoice No.": inv_no.strip(),
                            "Invoice金額": inv_amt.strip()},
                           "入貨登記 Supplier Invoice", refresh_inbound)
        elif status == "待收貨確認":
            if recv_edit:
                st.caption(f"收貨部門：{recv_dept}。部分收貨按實際數量計應付，"
                           "差額等下批，唔使 supplier 改單；真係冇貨先改單。")
                with st.form("in_recv_form"):
                    c1, c2, c3 = st.columns(3)
                    recv_status = c1.selectbox("收貨狀態", ["全部收到", "部分收到"])
                    recv_qty = c2.text_input("收貨數量", value=s(row.get("數量")))
                    recv_date = clearable_date_input(
                        st, c3, "收貨日期", value=datetime.date.today(),
                        key=f"in_recv_date_{idx}", clear_mode="form_submit")
                    no_stock = st.checkbox("真係冇貨，要改單")
                    amend = st.selectbox("改單方式",
                                         ["Revised Invoice", "Credit Note"]) \
                        if no_stock else ""
                    amend_no = st.text_input("Revised/Credit Note No.") \
                        if no_stock else ""
                    amend_amt = st.text_input("改單後 Invoice金額") if no_stock else ""
                    if st.form_submit_button("確認收貨"):
                        upd = {"收貨狀態": recv_status,
                               "收貨數量": recv_qty.strip(),
                               "收貨日期": recv_date.isoformat() if recv_date else ""}
                        if no_stock:
                            upd.update({"改單方式": amend,
                                        "Revised/Credit Note No.": amend_no.strip()})
                            if amend_amt.strip():
                                upd["Invoice金額"] = amend_amt.strip()
                        _apply(ctx, name, df, idx, upd, "入貨確認收貨",
                               refresh_inbound)
            else:
                st.caption(f"等收貨部門（{recv_dept}）確認收貨。")
        elif status.startswith("待改單") and proc_edit:
            with st.form("in_amend_form"):
                amend_no = st.text_input("Revised/Credit Note No.")
                amend_amt = st.text_input("改單後 Invoice金額",
                                          value=s(row.get("Invoice金額")))
                if st.form_submit_button("登記改單"):
                    _apply(ctx, name, df, idx,
                           {"Revised/Credit Note No.": amend_no.strip(),
                            "Invoice金額": amend_amt.strip()},
                           "入貨登記改單", refresh_inbound)
        elif status == "待部門Head批核":
            applied, payable, diff = inbound_amounts_text(row)
            st.caption(f"應付 {s(row.get('貨幣')) or 'HKD'} {payable}"
                       + (f"，差額待下批 {diff}" if diff else ""))
            if recv_edit:
                if st.button(f"{recv_dept} Head 批核找錢", key="in_head_ok"):
                    _apply(ctx, name, df, idx,
                           {"部門Head批核": "已批核",
                            "部門Head批核人/日期": f"{ctx['email']()} {today()}"},
                           "入貨部門Head批核", refresh_inbound)
            else:
                st.caption(f"等 {recv_dept} Head 批核。")
        elif status == "待老闆批核付款":
            if ctx["admin"]:
                with st.form("in_payapprove_form"):
                    c1, c2 = st.columns(2)
                    terms = c1.selectbox("付款方式", PAYMENT_TERMS,
                                         index=PAYMENT_TERMS.index(
                                             s(row.get("付款方式")))
                                         if s(row.get("付款方式")) in PAYMENT_TERMS else 0)
                    due = c2.text_input("付款到期/里程碑",
                                        value=s(row.get("付款到期/里程碑")))
                    if st.form_submit_button("老闆批核付款（去 Finance 待付款）"):
                        _apply(ctx, name, df, idx,
                               {"老闆付款批核": "已批核",
                                "老闆付款批核人/日期": f"{ctx['email']()} {today()}",
                                "付款方式": terms,
                                "付款到期/里程碑": due.strip()},
                               "入貨老闆批核付款", refresh_inbound)
            else:
                st.caption("等老闆批核付款，之後自動出現喺 Finance「待付款」。")
        elif status == "待付款（Finance）":
            st.caption("已喺 Finance「待付款」排隊，Finance 找數後自動變已付款。")
    _attachments(ctx, name, df, idx, proc_edit, "附件（Supplier Invoice / 收貨文件）")
    _edit_expander(ctx, name, df, idx, INBOUND_COLS, proc_edit, refresh_inbound)
    _add_expander(ctx, name, df, [c for c in INBOUND_COLS if c not in (
        "老闆批核", "批核人/日期", "PO編號", "PO日期", "Supplier Invoice No.",
        "Invoice金額", "收貨日期", "收貨數量", "收貨狀態", "應付金額",
        "差額待下批", "改單方式", "Revised/Credit Note No.", "部門Head批核",
        "部門Head批核人/日期", "老闆付款批核", "老闆付款批核人/日期",
        "付款日期", "流程狀態")],
        {"申請日期": today(), "申請人": ctx["email"](), "貨幣": "HKD",
         "收貨部門": "Admin", "付款方式": "即時"}, proc_edit, refresh_inbound)
    _csv_tools(ctx, name, df, proc_edit)


def inbound_amounts_text(row):
    inbound_amounts = _imp("workflow_tools", "inbound_amounts",
                           lambda r: (0, 0, 0))
    a, p, d = inbound_amounts(row)
    return fmt(a), fmt(p), fmt(d) if d else ""


# ---------------- Procurement 出貨 ----------------
def render_outbound(ctx):
    ctx = _norm_ctx(ctx)
    _degraded_banner(ctx)
    st, pd = ctx["st"], ctx["pd"]
    name = "Procurement出貨"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        _set_cell(df, i, "流程狀態", outbound_status(r))
    st.subheader("Procurement — 出貨備貨")
    st.caption("Sales 大單喺度建立備貨/出貨通知，同入貨分開跟進。")
    rows = _rows(df)
    _summary(ctx, rows, outbound_status, ["待備貨", "備貨中", "已出貨"])
    if rows:
        show_table(st, df, "wf_outbound", required=OUTBOUND_COLS)
    proc_edit = ctx["dept_perm"]("Procurement") == "可編輯" or ctx["admin"]
    if proc_edit:
        with st.expander("由 Sales 訂單帶入備貨通知", expanded=not rows):
            try:
                sales = ctx["load_dept"]("Sales")
            except Exception:
                sales = pd.DataFrame()
            opts = {}
            if len(sales):
                existing = {s(r.get("Sales訂單/Invoice No."))
                            for r in rows}
                for r in sales.to_dict("records"):
                    inv = s(r.get("Invoice No."))
                    if inv and inv not in existing:
                        opts[f"{inv}｜{s(r.get('Customer'))}｜{s(r.get('Item'))}"
                             f"｜Qty {s(r.get('Qty'))}"] = r
            if opts:
                pick = st.selectbox("揀 Sales 訂單", list(opts), key="out_sales_pick")
                if st.button("建立備貨通知", key="out_sales_add"):
                    r = opts[pick]
                    new_row = {"Sales訂單/Invoice No.": s(r.get("Invoice No.")),
                               "客戶": s(r.get("Customer")),
                               "項目": s(r.get("Item")) or s(r.get("Description")),
                               "數量": s(r.get("Qty")), "備貨狀態": "待備貨",
                               "流程狀態": "待備貨"}
                    save_sheet(ctx, name, ctx["ensure"](pd.concat(
                        [df, pd.DataFrame([new_row])], ignore_index=True)),
                        "出貨建立備貨通知")
                    st.success("已建立備貨通知")
                    st.rerun()
            else:
                st.caption("未有未帶入嘅 Sales 訂單（或 Sales 表未有單號）。")
    idx = _picker(ctx, df, lambda r: f"{s(r.get('Sales訂單/Invoice No.'))}"
                  f"｜{s(r.get('客戶'))}｜{outbound_status(r)}", "wf_pick_out", sheet=name)
    if idx is not None and proc_edit:
        row = df.iloc[idx].to_dict()
        status = outbound_status(row)
        st.markdown(f"**下一步：{status}**")
        c1, c2 = st.columns(2)
        if status == "待備貨" and c1.button("開始備貨", key="out_start"):
            _apply(ctx, name, df, idx, {"備貨狀態": "備貨中"}, "出貨開始備貨")
        if status in ("待備貨", "備貨中") and c2.button("確認出貨", key="out_ship"):
            _apply(ctx, name, df, idx,
                   {"備貨狀態": "已出貨", "出貨日期": today()}, "出貨確認出貨")
    _edit_expander(ctx, name, df, idx, OUTBOUND_COLS, proc_edit)
    _add_expander(ctx, name, df, [c for c in OUTBOUND_COLS if c != "流程狀態"],
                  {"備貨狀態": "待備貨"}, proc_edit)
    _csv_tools(ctx, name, df, proc_edit)


# ---------------- HR 入職 ----------------
def _my_depts(ctx):
    return [d for d in DEPARTMENTS if ctx["dept_perm"](d) != "無"]


def render_onboard(ctx, admin_view=False):
    ctx = _norm_ctx(ctx)
    _degraded_banner(ctx)
    st = ctx["st"]
    name = "HR入職"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        _set_cell(df, i, "流程狀態", onboard_status(r))
    hr_edit = ctx["dept_perm"]("HR") == "可編輯" or ctx["admin"]
    hr_view = ctx["dept_perm"]("HR") != "無" or ctx["admin"]
    admin_edit = ctx["dept_perm"]("Admin") == "可編輯" or ctx["admin"]
    my_depts = _my_depts(ctx)
    st.subheader("Admin — 新員工到位安排" if admin_view else "HR — 入職流程")
    st.caption("部門 Head 只睇自己部門、mark 所需 Access Right → HR 開權限 → "
               "Admin 按到位日期安排 Cleaning / Stationery / Training")
    rows = _rows(df)
    if admin_view:
        visible = rows
    elif hr_view:
        visible = rows
    else:
        visible = [r for r in rows if s(r.get("部門")) in my_depts]
        alerts = onboard_alerts(rows)
        mine = [r for r in alerts if s(r.get("部門")) in my_depts]
        if mine:
            st.warning("🔔 你部門有新員工待確認 Access Right："
                       + "、".join(f"{s(r.get('員工姓名'))}（{s(r.get('部門'))}，"
                                   f"到位 {s(r.get('到位日期')) or '未定'}）"
                                   for r in mine))
    _summary(ctx, visible, onboard_status,
             ["待部門Head確認Access Right", "待HR開權限",
              "待Admin安排（Cleaning/Stationery/Training）", "入職安排完成"])
    if visible:
        if hr_view or admin_view:
            vdf = df
        else:
            vdf = df[[s(r.get("部門")) in my_depts and bool(s(r.get("員工姓名")))
                      for r in df.to_dict("records")]]
        show_table(st, vdf, f"wf_onboard_{admin_view}", required=ONBOARD_COLS)
    # 只俾揀自己有權處理嘅行
    def _can_touch(r):
        return (hr_view or admin_view or s(r.get("部門")) in my_depts)
    idxs = [i for i, r in enumerate(df.to_dict("records"))
            if s(r.get("員工姓名")) and _can_touch(r)]
    idx = None
    if idxs:
        labels = {f"No. {i + 1}｜{s(df.iloc[i].get('員工姓名'))}"
                  f"｜{s(df.iloc[i].get('部門'))}｜{onboard_status(df.iloc[i].to_dict())}": i
                  for i in idxs}
        _apply_focus(ctx, name, df, labels, f"wf_pick_onb_{admin_view}")
        idx = labels[st.selectbox("揀一位新員工處理", list(labels),
                                  key=f"wf_pick_onb_{admin_view}")]
    if idx is not None:
        row = df.iloc[idx].to_dict()
        status = onboard_status(row)
        st.markdown(f"**下一步：{status}**（到位日期：{s(row.get('到位日期')) or '未定'}）")
        head_can = ctx["admin"] or s(row.get("部門")) in my_depts
        if not s(row.get("所需Access Right")) and head_can and not admin_view:
            with st.form(f"onb_access_{admin_view}"):
                access = st.text_area(
                    "所需 Access Right（例：Sales 可編輯、查詢訂單 只讀）")
                if st.form_submit_button("確認 Access Right（通知 HR 開權限）"):
                    _apply(ctx, name, df, idx,
                           {"所需Access Right": access.strip(),
                            "Head通知狀態": "已通知",
                            "Head確認日期": today(),
                            "Admin通知狀態": "已通知"},
                           "入職部門Head確認Access Right")
        if s(row.get("所需Access Right")) and \
                s(row.get("HR開權限狀態")) != "已開" and hr_edit and not admin_view:
            st.caption(f"所需 Access Right：{s(row.get('所需Access Right'))}")
            if st.button("HR 已開權限", key="onb_hr_open"):
                _apply(ctx, name, df, idx,
                       {"HR開權限狀態": "已開", "開權限日期": today()},
                       "入職HR開權限")
        if admin_edit:
            with st.form(f"onb_admin_{admin_view}"):
                c1, c2, c3 = st.columns(3)
                cleaning = c1.text_input("Cleaning安排",
                                         value=s(row.get("Cleaning安排")))
                stationery = c2.text_input("Stationery安排",
                                           value=s(row.get("Stationery安排")))
                training = c3.text_input("Training安排",
                                         value=s(row.get("Training安排")))
                if st.form_submit_button("儲存 Admin 安排"):
                    _apply(ctx, name, df, idx,
                           {"Cleaning安排": cleaning.strip(),
                            "Stationery安排": stationery.strip(),
                            "Training安排": training.strip(),
                            "Admin通知狀態": "已通知"},
                           "入職Admin安排")
    if not admin_view:
        _edit_expander(ctx, name, df, idx, ONBOARD_COLS, hr_edit)
        _add_expander(ctx, name, df,
                      ["員工姓名", "部門", "職位", "到位日期", "部門Head", "備註"],
                      {"部門": my_depts[0] if len(my_depts) == 1 else "Sales"},
                      hr_edit)
        _csv_tools(ctx, name, df, hr_edit)


# ---------------- Admin 合約 + Procurement Quotation ----------------
def render_contracts(ctx, quotation_view=False):
    ctx = _norm_ctx(ctx)
    _degraded_banner(ctx)
    st = ctx["st"]
    name = "Admin合約"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        _set_cell(df, i, "流程狀態", contract_status(r))
    admin_edit = ctx["dept_perm"]("Admin") == "可編輯" or ctx["admin"]
    proc_edit = ctx["dept_perm"]("Procurement") == "可編輯" or ctx["admin"]
    rows = _rows(df)
    if quotation_view:
        st.subheader("Procurement — 合約 Quotation")
        st.caption("Admin 合約需要報價嘅事項喺度拎 quotation，填完自動返 Admin review。")
        rows = [r for r in rows if s(r.get("需要Quotation")) == "是"]
    else:
        st.subheader("Admin — 合約管理")
        st.caption("到期先提醒 Admin → 續約或經 Procurement 拎 quotation → "
                   "Admin review → 老闆 approval → Finance 找錢")
        alerts = contract_alerts(rows)
        if alerts:
            st.warning("🔔 合約到期提醒（Admin）："
                       + "、".join(f"{s(r.get('事項/合約名稱'))}"
                                   f"（到期 {s(r.get('到期日'))}）" for r in alerts))
    _summary(ctx, rows, contract_status,
             ["30日內到期（提醒Admin）", "已到期（待Admin決定）",
              "待Procurement拎Quotation", "待Admin Review Quotation",
              "待老闆Approval", "待付款（Finance）", "已付款", "生效中"])
    if rows:
        vdf = df[[s(r.get("需要Quotation")) == "是"
                  for r in df.to_dict("records")]] if quotation_view else df
        show_table(st, vdf, f"wf_contract_{quotation_view}",
                   required=CONTRACT_COLS)
    idxs = [i for i, r in enumerate(df.to_dict("records"))
            if s(r.get("事項/合約名稱"))
            and (not quotation_view or s(r.get("需要Quotation")) == "是")]
    idx = None
    if idxs:
        labels = {f"No. {i + 1}｜{s(df.iloc[i].get('事項/合約名稱'))}"
                  f"｜到期 {s(df.iloc[i].get('到期日')) or '未定'}"
                  f"｜{contract_status(df.iloc[i].to_dict())}": i for i in idxs}
        _apply_focus(ctx, name, df, labels, f"wf_pick_con_{quotation_view}")
        idx = labels[st.selectbox("揀一張合約處理", list(labels),
                                  key=f"wf_pick_con_{quotation_view}")]
    if idx is not None:
        row = df.iloc[idx].to_dict()
        status = contract_status(row)
        st.markdown(f"**下一步：{status}**")
        if quotation_view:
            if proc_edit and not s(row.get("Quotation金額")):
                with st.form("con_quote_form"):
                    c1, c2, c3 = st.columns(3)
                    q_sup = c1.text_input("Quotation供應商")
                    q_amt = c2.text_input("Quotation金額")
                    q_date = clearable_date_input(
                        st, c3, "Quotation日期", value=datetime.date.today(),
                        key=f"con_quote_date_{idx}", clear_mode="form_submit")
                    if st.form_submit_button("交 Quotation 俾 Admin Review"):
                        _apply(ctx, name, df, idx,
                               {"Quotation供應商": q_sup.strip(),
                                "Quotation金額": q_amt.strip(),
                                "Quotation日期": q_date.isoformat() if q_date else ""},
                               "合約Procurement交Quotation")
            elif s(row.get("Quotation金額")):
                st.caption(f"Quotation：{s(row.get('Quotation供應商'))} "
                           f"{s(row.get('貨幣')) or 'HKD'} {s(row.get('Quotation金額'))}"
                           "，等 Admin review。")
        else:
            if admin_edit and s(row.get("續約決定")) in ("", "未決定"):
                c1, c2, c3 = st.columns(3)
                if c1.button("決定續約", key="con_renew"):
                    _apply(ctx, name, df, idx, {"續約決定": "續約"},
                           "合約Admin決定續約")
                if c2.button("唔續約", key="con_no_renew"):
                    _apply(ctx, name, df, idx, {"續約決定": "不續約"},
                           "合約Admin決定不續約")
                if c3.button("搵 Procurement 拎 Quotation", key="con_ask_quote"):
                    _apply(ctx, name, df, idx,
                           {"續約決定": "續約", "需要Quotation": "是"},
                           "合約Admin要求Quotation")
            if admin_edit and status in ("待Admin Review", "待Admin Review Quotation"):
                if s(row.get("Quotation金額")):
                    st.caption(f"Quotation：{s(row.get('Quotation供應商'))} "
                               f"{s(row.get('貨幣')) or 'HKD'} "
                               f"{s(row.get('Quotation金額'))}")
                with st.form("con_review_form"):
                    amt = st.text_input(
                        "應付金額", value=s(row.get("應付金額"))
                        or s(row.get("Quotation金額")))
                    if st.form_submit_button("Admin Review 完成（交老闆 Approval）"):
                        _apply(ctx, name, df, idx,
                               {"Admin Review": "已Review",
                                "Admin Review人/日期": f"{ctx['email']()} {today()}",
                                "應付金額": amt.strip()},
                               "合約Admin Review")
            if status == "待老闆Approval":
                if ctx["admin"]:
                    with st.form("con_boss_form"):
                        c1, c2 = st.columns(2)
                        terms = c1.selectbox(
                            "付款方式", PAYMENT_TERMS,
                            index=PAYMENT_TERMS.index(s(row.get("付款方式")))
                            if s(row.get("付款方式")) in PAYMENT_TERMS else 0)
                        due = c2.text_input("付款到期/里程碑",
                                            value=s(row.get("付款到期/里程碑")))
                        if st.form_submit_button("老闆 Approval（去 Finance 待付款）"):
                            _apply(ctx, name, df, idx,
                                   {"老闆Approval": "已批核",
                                    "老闆Approval人/日期": f"{ctx['email']()} {today()}",
                                    "付款方式": terms,
                                    "付款到期/里程碑": due.strip()},
                                   "合約老闆Approval")
                else:
                    st.caption("等老闆 approval，之後自動出現喺 Finance「待付款」。")
            if status == "待付款（Finance）":
                st.caption("已喺 Finance「待付款」排隊，Finance 找數後自動變已付款。")
    if not quotation_view:
        _attachments(ctx, name, df, idx, admin_edit, "附件（合約 / Quotation 文件）")
        _edit_expander(ctx, name, df, idx, CONTRACT_COLS, admin_edit)
        _add_expander(ctx, name, df,
                      ["合約編號", "事項/合約名稱", "供應商", "類別", "開始日",
                       "到期日", "負責人", "應付金額", "貨幣", "備註"],
                      {"續約決定": "未決定", "需要Quotation": "否",
                       "貨幣": "HKD", "付款方式": "即時"}, admin_edit)
        _csv_tools(ctx, name, df, admin_edit)


# ---------------- Finance 待付款 ----------------
def render_payables(ctx):
    ctx = _norm_ctx(ctx)
    _degraded_banner(ctx)
    st, pd = ctx["st"], ctx["pd"]
    inbound = load_sheet(ctx, "Procurement入貨")
    contracts = load_sheet(ctx, "Admin合約")
    payables = payable_rows(inbound.to_dict("records"),
                            contracts.to_dict("records"))
    st.subheader("Finance — 待付款")
    st.caption("由 Procurement 入貨同 Admin 合約經老闆批核後自動彙集，"
               "唔使人手抄；找數唔等客俾錢，照排。")
    fin_edit = ctx["dept_perm"]("Finance") == "可編輯" or ctx["admin"]
    if not payables:
        st.info("暫時未有待付款。入貨/合約經部門 Head 同老闆批核後會自動出現喺度。")
        return
    total = sum(num(p["應付金額"]) for p in payables)
    c1, c2 = st.columns(2)
    c1.metric("待付款筆數", len(payables))
    c2.metric("待付款總額（各貨幣合計）", fmt(total))
    view = pd.DataFrame([{k: v for k, v in p.items() if not k.startswith("_")}
                         for p in payables])
    show_table(st, view, "wf_payables")
    st.download_button("⬇ 下載待付款 CSV",
                       data=csv_download_bytes(strip_date_times(view)),
                       file_name=f"payables_{today()}.csv", mime="text/csv",
                       key="wf_dl_payables")
    if fin_edit:
        labels = {f"{p['來源']}｜{p['編號']}｜{p['對象']}｜{p['貨幣']} "
                  f"{p['應付金額']}｜{p['付款方式']}": p for p in payables}
        _focus = st.session_state.get("wf_focus") or {}
        if _focus.get("sheet") == "Finance待付款":
            for _lab, _p in labels.items():
                if _focus.get("tx") and _p.get("_tx") == _focus["tx"]:
                    st.session_state["wf_pick_pay"] = _lab
                    st.session_state.pop("wf_focus", None)
                    break
        pick = st.selectbox("揀一筆找數", list(labels), key="wf_pick_pay")
        chosen = labels[pick]
        with st.form("pay_form"):
            pay_date = clearable_date_input(st, st, "付款日期", value=datetime.date.today(), key=f"wf_pay_date_{chosen['_tx']}", clear_mode="form_submit")
            _pay_submit = st.form_submit_button("確認已付款")
            if _pay_submit and not pay_date:
                st.error("付款日期已清除，請揀返日期先確認付款。")
            elif _pay_submit:
                sheet = "Procurement入貨" if chosen["來源"] == "Procurement入貨" \
                    else "Admin合約"
                df = load_sheet(ctx, sheet)
                for i, r in enumerate(df.to_dict("records")):
                    if s(r.get("Transaction ID")) == chosen["_tx"]:
                        _apply(ctx, sheet, df, i,
                               {"付款日期": pay_date.isoformat()},
                               f"Finance待付款找數（{chosen['來源']} {chosen['編號']}）",
                               refresh_inbound if sheet == "Procurement入貨" else None)
                st.error("搵唔到來源紀錄，未找數。請重新整理再試。")


# ---------------- Sidebar alerts ----------------
def _jump(ctx, dept, sub_key, sub_value, sheet, row):
    """Alert 撳落去：跳去啱部門/子頁，預選嗰筆紀錄。"""
    st = ctx["st"]
    def _go():
        st.session_state["dept_view"] = dept
        st.session_state["active_page"] = 7
        if sub_key:
            st.session_state[sub_key] = sub_value
        st.session_state["wf_focus"] = {
            "sheet": sheet, "tx": s(row.get("Transaction ID")),
            "code": s(row.get("申請編號")) or s(row.get("合約編號"))
                    or s(row.get("員工姓名")) or s(row.get("事項/合約名稱"))}
    return _go


def _amt(row, *cols):
    for c in cols:
        if num(row.get(c)):
            return f"{s(row.get('貨幣')) or 'HKD'} {fmt(num(row.get(c)))}"
    return ""


def sidebar_alerts(ctx):
    """登入後 sidebar 跨部門提醒 (第一批 alert 補齊 + 催辦):
    只俾有權處理嘅人, 撳入去嗰筆紀錄, 處理完狀態變咗自動消失。"""
    ctx = _norm_ctx(ctx)
    st = ctx["st"]
    try:
        onboard = _rows(load_sheet(ctx, "HR入職"))
        contracts = _rows(load_sheet(ctx, "Admin合約"))
        inbound = _rows(load_sheet(ctx, "Procurement入貨"))
    except Exception:
        return
    build_alerts = _imp("workflow_tools", "build_alerts",
                        lambda *a, **k: [])
    try:
        email = ctx["email"]() or ""
    except Exception:
        email = ""
    try:
        _demo_ctx = ctx.get("demo")
        _is_demo = _demo_ctx() if callable(_demo_ctx) else bool(_demo_ctx)
    except Exception:
        _is_demo = False
    if not _is_demo:
        from dashboard_tools import is_demo_row as _is_demo_row
        inbound = [r for r in inbound if not _is_demo_row(r)]
        onboard = [r for r in onboard if not _is_demo_row(r)]
        contracts = [r for r in contracts if not _is_demo_row(r)]
    groups = build_alerts(inbound, onboard, contracts, _my_depts(ctx),
                          admin=ctx["admin"], email=email)
    from org_tools import apply_labels_text as _alt
    _labels = ctx.get("dept_labels") or {}
    for gi, g in enumerate(groups):
        st.sidebar.warning(_alt(g["title"], _labels))
        for ii, it in enumerate(g["items"]):
            st.sidebar.button(
                f"👉 {_alt(it['detail'], _labels)}", key=f"wf_alert_{gi}_{ii}",
                use_container_width=True, help="撳入去處理呢筆",
                on_click=_jump(ctx, it["dept"], it["sub_key"],
                               it["sub_value"], it["sheet"], it["row"]))
