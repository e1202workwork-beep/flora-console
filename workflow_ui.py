"""跨部門流程頁面：Procurement 入貨/出貨、HR 入職、Admin 合約、Finance 待付款。

頁面結構（專業/高效/有組織）：頂部狀態總覽 → 流程一覽 → 清單 →
下一步操作（只顯示當前狀態要做嘅一步）→ 修改詳情 / 新增。
所有表存 Drive worksheet（CSV），跟現有 Drive-save 規則；示範模式只存 session。
權限跟現有 per-email 部門 無/只讀/可編輯；老闆批核只限管理員帳戶。
"""
import datetime

from date_widgets import clearable_date_input, strip_date_times

from workflow_tools import (CONTRACT_COLS, DEPARTMENTS, INBOUND_COLS,
                            inbound_amounts,
                            ONBOARD_COLS, OUTBOUND_COLS, PAYMENT_TERMS,
                            RECEIVING_DEPTS, contract_alerts, contract_status,
                            fmt, inbound_status, num, onboard_alerts,
                            onboard_status, outbound_status, payable_rows,
                            refresh_inbound, s, today)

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


def load_sheet(ctx, name):
    st, pd = ctx["st"], ctx["pd"]
    key = f"dept_{name}"
    if key not in st.session_state or st.session_state.get(f"drive_loaded_{name}") is not True:
        st.session_state[f"drive_loaded_{name}"] = True
        drive = ctx["drive"]("get_worksheet", name)
        if drive and drive.get("csv"):
            import io
            df = pd.read_csv(io.StringIO(drive["csv"]), dtype=str).fillna("")
        else:
            df = pd.DataFrame(columns=SHEETS[name])
        for c in SHEETS[name]:
            if c not in df.columns:
                df[c] = ""
        st.session_state[key] = ctx["ensure"](df)
    return st.session_state[key]


def save_sheet(ctx, name, df, action):
    st = ctx["st"]
    df = ctx["ensure"](df)
    st.session_state[f"dept_{name}"] = df
    res = ctx["drive"]("save_worksheet", name, df.to_csv(index=False))
    ctx["log"](action, name)
    if res and res.get("ok"):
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
        vals = {}
        for c in cols:
            vals[c] = _field(ctx, c, s(df.iloc[idx].get(c)),
                             f"wf_edit_{name}_{idx}_{c}")
        c1, c2 = st.columns(2)
        if c1.button("儲存修改", key=f"wf_save_{name}_{idx}"):
            for c, v in vals.items():
                if c not in READONLY_COLS:
                    df.iloc[idx, df.columns.get_loc(c)] = v
            if refresh:
                row = refresh(df.iloc[idx].to_dict())
                for c in cols:
                    if c in row:
                        df.iloc[idx, df.columns.get_loc(c)] = row[c]
            save_sheet(ctx, name, df, f"{name} 修改一筆")
            st.success("已儲存")
            st.rerun()
        if c2.button("📋 複製成行", key=f"wf_copy_{name}_{idx}"):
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
        vals = {}
        for c in cols:
            vals[c] = _field(ctx, c, defaults.get(c, ""),
                             f"wf_add_{name}_{c}")
        if st.button("儲存新增", key=f"wf_addbtn_{name}"):
            if refresh:
                vals = refresh(vals)
            new = ctx["ensure"](pd.concat([df, pd.DataFrame([vals])],
                                           ignore_index=True))
            save_sheet(ctx, name, new, f"{name} 新增一筆")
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
                new = pd.read_csv(up, dtype=str).fillna("")
                for c in SHEETS[name]:
                    if c not in new.columns:
                        new[c] = ""
                save_sheet(ctx, name, new, f"{name} 上載 CSV 取代")
                st.success(f"{up.name}：已完全取代，共 {len(new)} 行")
                st.rerun()
            except Exception as e:
                st.error(str(e))
    c2.download_button("⬇ 下載 CSV", data=strip_date_times(df).to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{name}_{today()}.csv", mime="text/csv",
                       key=f"wf_dl_{name}")


def _apply(ctx, name, df, idx, updates, action, refresh=None):
    st = ctx["st"]
    for c, v in updates.items():
        if c not in df.columns:
            df[c] = ""
        df.iloc[idx, df.columns.get_loc(c)] = v
    if refresh:
        row = refresh(df.iloc[idx].to_dict())
        for c, v in row.items():
            if c in df.columns:
                df.iloc[idx, df.columns.get_loc(c)] = v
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
                    df.iloc[idx, df.columns.get_loc("Attachment")] = "; ".join(names)
                    save_sheet(ctx, name, df, f"{name} 上載附件")
                    st.success("已上載附件，跟住呢一筆紀錄。")
                    st.rerun()


# ---------------- Procurement 入貨 ----------------
def render_inbound(ctx):
    st = ctx["st"]
    name = "Procurement入貨"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        row = refresh_inbound(dict(r))
        for c in ("申請金額", "應付金額", "差額待下批", "流程狀態"):
            df.iloc[i, df.columns.get_loc(c)] = row.get(c, "")
    st.subheader("Procurement — 入貨流程")
    st.caption("申請 → 老闆批核 → PO → Supplier Invoice → 收貨確認（全部/部分）"
               "→ 部門 Head 批核 → 老闆批核付款 → Finance 待付款")
    rows = _rows(df)
    _summary(ctx, rows, inbound_status,
             ["待老闆批核", "待落PO", "待Supplier Invoice", "待收貨確認",
              "待部門Head批核", "待老闆批核付款", "待付款（Finance）", "已付款"])
    show = ["申請編號", "供應商", "項目", "數量", "單價", "貨幣", "申請金額",
            "收貨狀態", "應付金額", "差額待下批", "流程狀態"]
    if rows:
        st.dataframe(df[[c for c in show if c in df.columns]],
                     use_container_width=True, hide_index=True)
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
                if c2.button("不批核", key="in_boss_no"):
                    _apply(ctx, name, df, idx, {"老闆批核": "不批核"},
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
                    _apply(ctx, name, df, idx, {"部門Head批核": "已批核"},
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
                               {"老闆付款批核": "已批核", "付款方式": terms,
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
        "老闆付款批核", "付款日期", "流程狀態")],
        {"申請日期": today(), "申請人": ctx["email"](), "貨幣": "HKD",
         "收貨部門": "Admin", "付款方式": "即時"}, proc_edit, refresh_inbound)
    _csv_tools(ctx, name, df, proc_edit)


def inbound_amounts_text(row):
    from workflow_tools import inbound_amounts
    a, p, d = inbound_amounts(row)
    return fmt(a), fmt(p), fmt(d) if d else ""


# ---------------- Procurement 出貨 ----------------
def render_outbound(ctx):
    st, pd = ctx["st"], ctx["pd"]
    name = "Procurement出貨"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        df.iloc[i, df.columns.get_loc("流程狀態")] = outbound_status(r)
    st.subheader("Procurement — 出貨備貨")
    st.caption("Sales 大單喺度建立備貨/出貨通知，同入貨分開跟進。")
    rows = _rows(df)
    _summary(ctx, rows, outbound_status, ["待備貨", "備貨中", "已出貨"])
    if rows:
        st.dataframe(df[[c for c in OUTBOUND_COLS if c in df.columns]],
                     use_container_width=True, hide_index=True)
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
    st = ctx["st"]
    name = "HR入職"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        df.iloc[i, df.columns.get_loc("流程狀態")] = onboard_status(r)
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
        show = ["員工姓名", "部門", "職位", "到位日期", "所需Access Right",
                "HR開權限狀態", "Cleaning安排", "Stationery安排",
                "Training安排", "流程狀態"]
        if hr_view or admin_view:
            vdf = df
        else:
            vdf = df[[s(r.get("部門")) in my_depts and bool(s(r.get("員工姓名")))
                      for r in df.to_dict("records")]]
        st.dataframe(vdf[[c for c in show if c in vdf.columns]],
                     use_container_width=True, hide_index=True)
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
    st = ctx["st"]
    name = "Admin合約"
    df = load_sheet(ctx, name)
    for i, r in enumerate(df.to_dict("records")):
        df.iloc[i, df.columns.get_loc("流程狀態")] = contract_status(r)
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
        show = ["合約編號", "事項/合約名稱", "供應商", "到期日", "續約決定",
                "需要Quotation", "Quotation金額", "應付金額", "貨幣",
                "付款方式", "流程狀態"]
        vdf = df[[s(r.get("需要Quotation")) == "是"
                  for r in df.to_dict("records")]] if quotation_view else df
        st.dataframe(vdf[[c for c in show if c in vdf.columns]],
                     use_container_width=True, hide_index=True)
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
    st.dataframe(view, use_container_width=True, hide_index=True)
    st.download_button("⬇ 下載待付款 CSV",
                       data=strip_date_times(view).to_csv(index=False).encode("utf-8-sig"),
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
    """登入後 sidebar 跨部門提醒：每筆列明類型/金額/申請人/日期，
    撳落去跳去相關頁面嗰筆紀錄處理。"""
    st = ctx["st"]
    try:
        onboard = _rows(load_sheet(ctx, "HR入職"))
        contracts = _rows(load_sheet(ctx, "Admin合約"))
        inbound = _rows(load_sheet(ctx, "Procurement入貨"))
    except Exception:
        return
    my_depts = _my_depts(ctx)
    groups = []  # (標題, [(詳情文字, dept, sub_key, sub_value, sheet, row)])
    mine = [r for r in onboard_alerts(onboard) if s(r.get("部門")) in my_depts]
    if mine and not ctx["admin"]:
        groups.append((f"🔔 HR入職待確認 Access Right：{len(mine)} 位", [
            (f"入職｜{s(r.get('員工姓名'))}（{s(r.get('部門'))} {s(r.get('職位'))}）"
             f"｜到位 {s(r.get('到位日期')) or '未定'}"
             f"｜Head {s(r.get('部門Head')) or '—'}",
             "HR", "hr_page", "入職流程", "HR入職", r) for r in mine]))
    if ctx["dept_perm"]("Admin") != "無" or ctx["admin"]:
        exp = contract_alerts(contracts)
        if exp:
            groups.append((f"🔔 Admin合約到期：{len(exp)} 張", [
                (f"合約到期｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                 f"｜{s(r.get('供應商'))}｜{_amt(r, '應付金額', 'Quotation金額') or '金額未定'}"
                 f"｜負責人 {s(r.get('負責人')) or '—'}｜到期 {s(r.get('到期日'))}",
                 "Admin", "admin_page", "合約管理", "Admin合約", r) for r in exp]))
        admin_tasks = [r for r in onboard
                       if onboard_status(r).startswith("待Admin")]
        if admin_tasks:
            groups.append((f"🔔 新員工到位待 Admin 安排：{len(admin_tasks)} 位", [
                (f"到位安排｜{s(r.get('員工姓名'))}（{s(r.get('部門'))} {s(r.get('職位'))}）"
                 f"｜到位 {s(r.get('到位日期')) or '未定'}",
                 "Admin", "admin_page", "新員工到位安排", "HR入職", r)
                for r in admin_tasks]))
    if ctx["dept_perm"]("Procurement") != "無" or ctx["admin"]:
        quotes = [r for r in contracts
                  if contract_status(r) == "待Procurement拎Quotation"]
        if quotes:
            groups.append((f"🔔 合約 Quotation 待拎報價：{len(quotes)} 項", [
                (f"Quotation｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
                 f"｜{s(r.get('供應商'))}｜負責人 {s(r.get('負責人')) or '—'}"
                 f"｜到期 {s(r.get('到期日')) or '未定'}",
                 "Procurement", "proc_page", "合約Quotation", "Admin合約", r)
                for r in quotes]))
    if ctx["dept_perm"]("Finance") != "無" or ctx["admin"]:
        pays = payable_rows(inbound, contracts)
        if pays:
            src = {s(r.get("Transaction ID")): r for r in inbound + contracts}
            groups.append((f"🔔 Finance待付款：{len(pays)} 筆", [
                (f"待付款（{p['來源']}）｜{p['編號']} {p['項目']}｜{p['對象']}"
                 f"｜{p['貨幣']} {p['應付金額']}｜{p['付款方式']}"
                 f"｜到期 {p['付款到期/里程碑'] or '—'}",
                 "Finance", "fin_page", "待付款", "Finance待付款",
                 src.get(p["_tx"], {"Transaction ID": p["_tx"]}))
                for p in pays]))
    if ctx["admin"]:
        boss_in = [r for r in inbound if inbound_status(r) == "待老闆批核"]
        boss_pay = [r for r in inbound if inbound_status(r) == "待老闆批核付款"]
        boss_con = [r for r in contracts if contract_status(r) == "待老闆Approval"]
        items = [
            (f"入貨申請批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
             f"｜{s(r.get('供應商'))}｜{s(r.get('貨幣')) or 'HKD'} "
             f"{fmt(inbound_amounts(r)[0]) if inbound_amounts(r)[0] else '金額未定'}"
             f"｜申請人 {s(r.get('申請人')) or '—'}（{s(r.get('申請部門'))}）"
             f"｜申請日期 {s(r.get('申請日期')) or '—'}",
             "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
            for r in boss_in] + [
            (f"入貨付款批核｜{s(r.get('申請編號'))} {s(r.get('項目'))}"
             f"｜{s(r.get('供應商'))}｜應付 {_amt(r, '應付金額', 'Invoice金額') or '金額未定'}"
             f"｜申請人 {s(r.get('申請人')) or '—'}（{s(r.get('申請部門'))}）"
             f"｜收貨 {s(r.get('收貨日期')) or '—'}",
             "Procurement", "proc_page", "入貨流程", "Procurement入貨", r)
            for r in boss_pay] + [
            (f"合約批核｜{s(r.get('合約編號'))} {s(r.get('事項/合約名稱'))}"
             f"｜{s(r.get('供應商')) or s(r.get('Quotation供應商'))}"
             f"｜{_amt(r, '應付金額', 'Quotation金額') or '金額未定'}"
             f"｜負責人 {s(r.get('負責人')) or '—'}｜到期 {s(r.get('到期日')) or '—'}",
             "Admin", "admin_page", "合約管理", "Admin合約", r)
            for r in boss_con]
        if items:
            groups.append((f"🔔 待老闆批核：{len(items)} 筆（撳入去批核）", items))
    for gi, (title, items) in enumerate(groups):
        st.sidebar.warning(title)
        for ii, (detail, dept, sub_key, sub_value, sheet, row) in enumerate(items):
            st.sidebar.button(
                f"👉 {detail}", key=f"wf_alert_{gi}_{ii}",
                use_container_width=True,
                help="撳入去處理呢筆",
                on_click=_jump(ctx, dept, sub_key, sub_value, sheet, row))
