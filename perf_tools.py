"""效能統計 (Eric 2027-01-01: 每日統計佔用%/流量, 判斷要唔要開新 app)。

原則:
- 只記彙總數字 (次數/時間分佈/峰值估算), 唔記用戶問題內容、唔記電郵、
  唔記任何個人資料。session 只用隨機 ID 計同時使用數, 唔綁人。
- Streamlit 本身冇俾 app 流量/CPU/記憶體數字, 所以呢度全部係 app 自己
  量度 (查詢次數/時間/AI 呼叫) 加估算 (記憶體/並行上限), 畫面要講明估算。
- 快照存入公司 Drive 設定保留鍵 _perf (跟每日摘要 _digest 同一做法),
  保留 30 日逐日彙總。程序重啟未 flush 嘅數字會唔見, 屬可接受誤差,
  唔扮精確。
- 容量 100% 定義 (單一 Streamlit app, 2027-01-01 負荷評估實測/官方數字):
  並行查詢約 8/秒 (本地實測頂), 記憶體保守 690MB (Community Cloud 下限,
  每 session 部門表估 8MB), AI 免費模型每日 50 次 (買額度升 1,000),
  Apps Script 普通 Gmail 每日寄 100 收件人。
- 新客一律開新 app, 唔塞入現有 app; 呢度判斷嘅係現有 app 加人/加用量
  仲容唔容到, 定要分流/搬雲端。
"""
import datetime
import threading
import time

RESERVED_KEY = "_perf"
KEEP_DAYS = 30
HKT = datetime.timezone(datetime.timedelta(hours=8))

CAPACITY = {
    "concurrent_queries_per_sec": 8,      # 本地負荷實測並行頂
    "memory_mb": 690,                     # Community Cloud 官方下限 (保守)
    "mb_per_session": 8,                  # 每 session 部門表估算
    "peak_sessions": 50,                  # 同時登入常過 50 就建議搬雲端
    "ai_calls_per_day": 50,               # OpenRouter 免費每日; 買額度改 1000
    "mail_recipients_per_day": 100,       # Apps Script 普通 Gmail 每日
}

_MS_BUCKETS = ("<100ms", "100-500ms", "500ms-2s", "2-10s", ">10s")
_LOCK = threading.Lock()
_DAYS = {}          # date_str -> bucket (本程序未 flush 部分連同已 flush 基準)
_FLUSHED = {}       # date_str -> 已寫入 Drive 嘅 bucket 快照 (計 delta 用)
_ACTIVE = {}        # session 隨機 ID -> last_seen epoch (計峰值, 唔綁人)


def _today(now=None):
    return (now or datetime.datetime.now(HKT)).date()


def _empty_bucket():
    return {"queries": 0, "numeric_queries": 0, "search_queries": 0,
            "ai_calls": 0, "ai_failures": 0, "errors": 0, "logins": 0,
            "sessions_peak": 0, "query_ms_total": 0, "query_ms_count": 0,
            "ms_buckets": {b: 0 for b in _MS_BUCKETS},
            "cache_hit": 0, "cache_miss": 0,
            "hour_counts": [0] * 24}


def _bucket(day):
    return _DAYS.setdefault(day.isoformat(), _empty_bucket())


def _ms_bucket(ms):
    if ms < 100:
        return "<100ms"
    if ms < 500:
        return "100-500ms"
    if ms < 2000:
        return "500ms-2s"
    if ms < 10000:
        return "2-10s"
    return ">10s"


def record(event, ms=None, ok=True, now=None):
    """記一次事件。event: numeric/search/ai/login/error。唔收內容參數。"""
    now = now or datetime.datetime.now(HKT)
    with _LOCK:
        b = _bucket(now.date())
        if event in ("numeric", "search"):
            b["queries"] += 1
            b["numeric_queries" if event == "numeric"
              else "search_queries"] += 1
            b["hour_counts"][now.hour] += 1
            if ms is not None:
                b["query_ms_total"] += int(ms)
                b["query_ms_count"] += 1
                b["ms_buckets"][_ms_bucket(ms)] += 1
        elif event == "ai":
            b["ai_calls"] += 1
            if not ok:
                b["ai_failures"] += 1
                b["errors"] += 1
        elif event == "login":
            b["logins"] += 1
        elif event == "error":
            b["errors"] += 1


def touch_session(session_id, now=None):
    """更新同時使用峰值估算: 30 分鐘內有活動嘅 session 數。"""
    ts = (now or datetime.datetime.now(HKT)).timestamp() \
        if isinstance(now, datetime.datetime) else time.time()
    with _LOCK:
        _ACTIVE[str(session_id)] = ts
        cutoff = ts - 1800
        for k in [k for k, v in _ACTIVE.items() if v < cutoff]:
            _ACTIVE.pop(k, None)
        b = _bucket(_today())
        b["sessions_peak"] = max(b["sessions_peak"], len(_ACTIVE))
        return len(_ACTIVE)


def _merge_delta(stored, current, flushed):
    """stored + (current - flushed), 逐欄; peak 取 max。"""
    out = dict(stored or _empty_bucket())
    for k, v in current.items():
        if k == "sessions_peak":
            out[k] = max(out.get(k, 0), v)
        elif k == "ms_buckets":
            mb = dict(out.get(k) or {b: 0 for b in _MS_BUCKETS})
            for bk, bv in v.items():
                mb[bk] = mb.get(bk, 0) + bv - (flushed.get(k) or {}).get(bk, 0)
            out[k] = mb
        elif k == "hour_counts":
            hc = list(out.get(k) or [0] * 24)
            fh = flushed.get(k) or [0] * 24
            out[k] = [hc[i] + v[i] - fh[i] for i in range(24)]
        else:
            out[k] = out.get(k, 0) + v - flushed.get(k, 0)
    return out


def flush_into(reserved, cache_stats=None, today=None):
    """將本程序數字 delta 合併入 _perf 保留鍵內容, 回傳新內容。
    cache_stats: aggregate_tools.agg_cache_stats() 嘅累計 hit/miss。"""
    today = today or _today()
    with _LOCK:
        if cache_stats:
            b = _bucket(today)
            # 累計值直接覆寫本程序 bucket, delta 機制會處理重複 flush
            b["cache_hit"] = int(cache_stats.get("hit", 0))
            b["cache_miss"] = int(cache_stats.get("miss", 0))
        days = dict((reserved or {}).get("days") or {})
        for day_str, cur in _DAYS.items():
            days[day_str] = _merge_delta(days.get(day_str), cur,
                                         _FLUSHED.get(day_str) or _empty_bucket())
            _FLUSHED[day_str] = {k: (dict(v) if isinstance(v, dict)
                                      else list(v) if isinstance(v, list) else v)
                                  for k, v in cur.items()}
        cutoff = (today - datetime.timedelta(days=KEEP_DAYS - 1)).isoformat()
        days = {d: v for d, v in days.items() if d >= cutoff}
        return {"days": days,
                "updated_at": datetime.datetime.now(HKT).isoformat()}


def _sum_days(days, day_strs):
    total = _empty_bucket()
    for d in day_strs:
        b = days.get(d)
        if not b:
            continue
        for k, v in b.items():
            if k == "sessions_peak":
                total[k] = max(total[k], v)
            elif k == "ms_buckets":
                for bk, bv in v.items():
                    total[k][bk] = total[k].get(bk, 0) + bv
            elif k == "hour_counts":
                total[k] = [total[k][i] + v[i] for i in range(24)]
            else:
                total[k] += v
    return total


def capacity_report(reserved, today=None, mail_recipients_today=None,
                    capacity=None):
    """今日/尋日/過去7日 + 佔用百分比 + 建議。百分比係估算, 唔扮精確。"""
    today = today or _today()
    cap = dict(CAPACITY)
    cap.update(capacity or {})
    days = (reserved or {}).get("days") or {}
    fmt = lambda d: d.isoformat()
    today_b = _sum_days(days, [fmt(today)])
    yday_b = _sum_days(days, [fmt(today - datetime.timedelta(days=1))])
    week_b = _sum_days(days, [fmt(today - datetime.timedelta(days=i))
                              for i in range(7)])
    peak_hour_q = max(today_b["hour_counts"] or [0])
    pct = {
        "ai_quota": round(100 * today_b["ai_calls"]
                          / max(cap["ai_calls_per_day"], 1), 1),
        "sessions": round(100 * today_b["sessions_peak"]
                          / max(cap["peak_sessions"], 1), 1),
        "memory_est": round(100 * today_b["sessions_peak"]
                            * cap["mb_per_session"] / cap["memory_mb"], 1),
        # 最高峰一小時平均每秒查詢 vs 並行頂; 峰值分鐘會再高, 只作下限估算
        "query_throughput": round(100 * (peak_hour_q / 3600)
                                  / cap["concurrent_queries_per_sec"], 1),
    }
    if mail_recipients_today is not None:
        pct["mail_quota"] = round(100 * mail_recipients_today
                                  / cap["mail_recipients_per_day"], 1)
    worst_key = max(pct, key=lambda k: pct[k])
    worst = pct[worst_key]
    if worst >= 80:
        advice = ("要分流：現有 app 已接近上限，新客開新 app 之餘，"
                  "現有公司要考慮搬雲端或加額度。")
        level = "要處理"
    elif worst >= 50:
        advice = "留意：最緊指標過半，繼續每日睇趨勢，新客照開新 app。"
        level = "留意"
    else:
        advice = "夠用：現有 app 仲有空間，新客照開新 app 唔塞入嚟。"
        level = "夠用"
    def _avg(b):
        return round(b["query_ms_total"] / b["query_ms_count"]) \
            if b["query_ms_count"] else None
    def _hit_rate(b):
        t = b["cache_hit"] + b["cache_miss"]
        return round(100 * b["cache_hit"] / t, 1) if t else None
    return {"today": today_b, "yesterday": yday_b, "week": week_b,
            "today_avg_ms": _avg(today_b), "week_avg_ms": _avg(week_b),
            "cache_hit_rate_today": _hit_rate(today_b),
            "cache_hit_rate_week": _hit_rate(week_b),
            "pct": pct, "worst_key": worst_key, "worst_pct": worst,
            "level": level, "advice": advice, "capacity": cap}
