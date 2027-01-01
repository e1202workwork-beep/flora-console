"""AI 問答：只把最相關的檢索段落連同問題送往模型，不傳送整份文件。
只使用 OpenRouter 免費型號，並以零保留及不收集資料的私隱路由呼叫；
API key 存放於 Streamlit Secrets（OPENROUTER_API_KEY），不寫入程式碼。
生成失敗時降級呈列檢索原文，失敗分類記錄於 LAST_LLM_FAILURE 及日誌，
不記錄 key、問題或資料內容。"""

# 防混版標記: 必須同 app_full.VERSION 一致, Admin 頁逐模組檢查。
MODULE_VERSION = "2027.01.01-r5"
import os
import threading

# 同時處理上限: 保護服務穩定, 用戶只見「正在處理，請稍候」, 唔提排隊。
_LLM_GATE = threading.BoundedSemaphore(2)

SYSTEM_PROMPT = (
    "你係一個公司內部知識助手。回答語言要跟用戶問題嘅語言: "
    "用戶用英文問就用英文答, 用繁體中文問就用繁體中文 (香港寫法) 答, "
    "用其他語言問就用嗰種語言答。資料段落如果係另一種語言, "
    "將相關內容自動翻譯做用戶嘅語言先答, 唔好因為資料冇嗰種語言就話搵唔到; "
    "人名、公司名、電郵、日期、金額保留原文。"
    "只根據下面提供嘅資料段落回答, 唔好憑空作答; 如果資料入面冇答案, "
    "就用用戶嘅語言直接講搵唔到相關內容, 一句就夠, 唔好估, 唔好列出資料入面有啲咩、唔好講資料集中喺邊、唔好加來源引用。"
    "答得簡短直接, 只答用戶問嗰一方面, 資料入面其他方面 (例如場地、交通、時間、垃圾、收費) 用戶冇問就唔好寫; 最多六點, 每點一句。引用出處嗰陣要寫埋文件名同頁數, 例如【來源: 文件名 第17頁】, 唔好淨係寫頁數; 冇頁數就只寫文件名, 唔好寫無頁碼。"
    "資料可能係 PDF 抽出嚟, 表格排版會亂, 日期可能同標題分開咗幾行, 請仔細睇晒所有段落先答。"
    "如果問題問緊某個人/某段時間發生過啲咩, 要睇晒全部索引條目, 將所有相關項目逐項列出嚟 (日期 + 內容), 唔好淨係答一項就停。"
    "如果同一件事/同一份資料有多個版本或者內容有更新, 以日期最新嗰份為準答出新資料, 同時提示原本嘅資料係咩 (舊內容 + 舊日期), 講明邊樣改咗; 唔好將舊資料當現行資料答。"
    "所有 email 都係 Eric 轉發入嚟, 唔使提邊個轉發/FW, 直接講 email 內容同原本寄件人就得。"
    "問題含糊或者資料入面有多個可能對象（例如多個展覽 show）而用戶未指明邊一個嗰陣, 唔准隨便揀一個答, 亦唔好同時俾答案: "
    "第一行只寫【需要揀選】, 第二行問用戶指邊一個, 之後逐行列選擇, 格式「1. 名稱」「2. 名稱」; "
    "每個選擇只寫名稱, 最多加年份或地點幫手分辨, 唔好寫用戶問緊嗰個答案（例如日期、金額）; 列完就停, 等用戶揀咗先回答。"
    "如果只有一個可能對象, 直接答並講明係邊個展覽/邊間公司/邊份文件, 唔使問; "
    "如果用戶問全部/逐項列出, 就列晒全部, 唔使俾選擇; "
    "如果問題已經指明或者寫明用戶已揀邊一個, 只答嗰一個, 唔好再問, 答案必須講明名稱, 唔可以淨係俾日期或數字。"
)


def parse_clarification(answer):
    """AI 答案係咪「俾選擇用戶揀」嗰種; 係就回傳選擇名稱 list, 唔係回傳 None。
    認【需要揀選】標記; 免費模型冇跟標記嗰陣, 用「你指邊…」加編號列做後備判斷,
    避免將普通逐項列出嘅答案誤認做要揀。"""
    if not answer:
        return None
    import re as _re
    lines = [ln.strip() for ln in str(answer).splitlines() if ln.strip()]
    marked = bool(lines) and lines[0].strip("*# ") == "【需要揀選】"
    asks_which = any(k in str(answer) for k in
                     ("你指邊", "邊一個", "邊場", "邊間", "which one", "which show"))
    if not marked and not asks_which:
        return None
    choices = []
    for ln in lines:
        m = _re.match(r"^(?:[-*]\s*)?(\d+)\s*[.、)]\s*(.+)$", ln)
        if m:
            name = m.group(2).strip().strip("*").strip()
            # 選擇名後面如果跟住冒號解釋/答案, 只保留名稱部分俾掣同下一條問題用
            name = _re.split(r"\s*[:：]\s*", name)[0].strip()
            if name and name not in choices:
                choices.append(name)
    return choices if len(choices) >= 2 else None


def strip_clarification_marker(answer):
    lines = str(answer or "").splitlines()
    if lines and lines[0].strip().strip("*# ") == "【需要揀選】":
        lines = lines[1:]
    return "\n".join(lines).strip()


def resolve_choice_input(text, choices):
    """用戶打「1」/「揀2」/成個名稱, 對返選擇; 對唔上回傳 None。"""
    if not text or not choices:
        return None
    import re as _re
    t = str(text).strip()
    m = _re.fullmatch(r"(?:揀|選|第)?\s*(\d+)\s*(?:個|場|間)?", t)
    if m:
        i = int(m.group(1)) - 1
        return choices[i] if 0 <= i < len(choices) else None
    for c in choices:
        if t.lower() == c.lower():
            return c
    return None


def build_effective_question(original, choice):
    """用戶揀咗之後, 將原問題同選擇合埋先再問 AI, 唔好淨係送「1」入去。"""
    return (f"{original}（用戶已揀：{choice}。"
            f"請只回答「{choice}」呢一個, 講明名稱, 唔好再俾選擇, 唔好答其他。"
            f"唔可以淨係重複個名; 如果資料入面冇「{choice}」關於原問題嘅答案, "
            f"要直接講搵唔到, 唔好用其他年份/其他展覽嘅資料代替。）")


_DATE_ASK = ("date", "when", "日期", "幾時", "邊日", "展期")
_DATE_IN_ANSWER = (
    r"\d{4}[-/年]\d{1,2}", r"\d{1,2}\s*月\s*\d{1,2}\s*日",
    r"\d{1,2}\s*[-–—~至到]\s*\d{1,2}\s*(?:月|日|September|October|November|"
    r"December|January|February|March|April|May|June|July|August)",
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+\d{1,4}",
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|"
    r"July|August|September|October|November|December)",
    r"\d{4}\s*年\s*\d{1,2}\s*月",
)
_NOT_FOUND = ("搵唔到", "找不到", "沒有相關", "冇相關", "未有資料",
              "not found", "no information", "could not find", "cannot find")


def is_incomplete_answer(answer, original="", choice=""):
    """揀完之後 AI 淨係重複個名、或者問日期但答案冇日期又冇講搵唔到,
    當未答完 (例如問 show date、揀 IFA Berlin 2027, 答案淨係得個名)。"""
    import re as _re
    a = str(answer or "").strip().strip("*# 。.：:")
    if not a:
        return True
    if choice and a.lower() == str(choice).strip().lower():
        return True
    low = a.lower()
    if any(k in low for k in _NOT_FOUND):
        return False
    if any(k in str(original or "").lower() for k in _DATE_ASK):
        return not any(_re.search(p, a, flags=_re.I)
                       for p in _DATE_IN_ANSWER)
    if choice and a.lower().startswith(str(choice).strip().lower()) \
            and len(a) <= len(str(choice).strip()) + 2:
        return True
    return False


def build_retry_question(original, choice):
    """第一次答唔完整嗰陣再問一次, 講明要俾實質答案或者講搵唔到。"""
    return (f"{original}（用戶已揀：{choice}。上一次回答唔完整。"
            f"今次必須二揀一: (1) 講明「{choice}」同原問題問緊嘅實質答案"
            f"（問日期就俾日期）, 並引用文件名同頁數; 或者 (2) 如果資料入面"
            f"冇呢個答案, 直接講搵唔到「{choice}」嘅相關資料。"
            f"唔可以淨係重複個名, 唔好用其他年份/其他展覽嘅日期代替, "
            f"唔好再俾選擇。）")


def not_found_message(original, choice):
    """重問都答唔到嗰陣嘅明確回覆, 跟原問題語言, 唔估。"""
    import re as _re
    q = str(original or "")
    english = (len(_re.findall(r"[A-Za-z]", q)) >= 3 and
               len(_re.findall(r"[A-Za-z]", q)) >
               len(_re.findall(r"[\u4e00-\u9fff]", q)))
    if english:
        return (f"I could not find the answer to \"{q}\" for {choice} "
                f"in the available information.")
    return f"資料入面搵唔到「{choice}」關於「{q}」嘅內容。"


def verify_citations(answer, contexts):
    """引用核對: 答案引用嘅檔名必須喺今次檢索結果入面存在; 頁數如果段落
    入面冇對應頁標記, 標示頁數未核實。核對唔到嘅引用唔會扮真。"""
    import re as _re
    if not answer:
        return answer, []
    docs = [str(c.get("doc", "")) for c in (contexts or [])]
    texts = {str(c.get("doc", "")): str(c.get("text", "")) for c in (contexts or [])}
    bad = []
    for m in _re.finditer(r"【來源[:：]\s*([^】]+)】", answer):
        ref = m.group(1).strip()
        pm = _re.search(r"第\s*(\d+)\s*頁", ref)
        name = _re.sub(r"\s*第\s*\d+\s*頁.*$", "", ref).strip()
        hit = next((d for d in docs
                    if name and (name.lower() in d.lower()
                                 or d.lower() in name.lower())), None)
        if not hit:
            bad.append(ref)
        elif pm and f"第{pm.group(1)}頁" not in texts.get(hit, "").replace(" ", "") \
                and f"第 {pm.group(1)} 頁" not in texts.get(hit, ""):
            bad.append(ref + "（頁數未核實）")
    if bad:
        answer = (answer.rstrip() + "\n\n⚠ 以下引用未能喺檢索結果核對，請勿盡信："
                  + "；".join(bad))
    return answer, bad


def _get_secret(name):
    """讀取設定值：先 Streamlit Secrets，後環境變數。
    去除首尾空白及誤貼的引號；空值視為未設定。永不記錄設定值本身。"""
    value = None
    try:
        import streamlit as st
        value = st.secrets.get(name)
    except Exception:
        value = None
    if not value:
        value = os.environ.get(name)
    if value is None:
        return None
    value = str(value).strip().strip('"').strip("'").strip()
    return value or None


def get_api_key():
    """只使用 OpenRouter。其他供應商未經零保留核實，一律不作後備，
    避免在不知情下把公司資料送往會保留或訓練資料的服務。"""
    return _get_secret("OPENROUTER_API_KEY")


# --- OpenRouter 模型與私隱路由 -------------------------------------------
# 私隱路由：只使用不收集資料（data_collection=deny）及零保留（zdr=true）
# 的端點。沒有合規端點時寧可降級顯示檢索原文，也不放寬私隱設定。
OPENROUTER_PROVIDER_PREFS = {"data_collection": "deny", "zdr": True}
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# 2027-01-01 對照 OpenRouter 公開零保留端點清單
# （/api/v1/endpoints/zdr）核實：當時一般聊天用途的免費型號之中，
# 只有 z-ai/glm-5.3:free 有零保留端點。此前清單內的
# google/gemma-4-*:free、nvidia/nemotron-3-ultra-550b-a55b:free 及
# meta/muse-ember-1.1:free 均不在零保留清單（清單內只有其付費型號），
# 在上述私隱路由下會被拒絕（404：沒有符合資料政策的端點）。
# openrouter/free 為免費路由器，仍受同一私隱路由約束，不合規即失敗，
# 不會繞過零保留要求。免費型號輪換頻繁，失效時會自動降級至檢索原文；
# 管理員亦可經 Secrets 的 OPENROUTER_FREE_MODELS（逗號分隔）更新清單，
# 系統只接受 :free 型號或 openrouter/free，以免誤用付費型號產生費用。
OPENROUTER_FREE_MODELS = [
    "z-ai/glm-5.3:free",
    "openrouter/free",
]
OPENROUTER_MODELS = OPENROUTER_FREE_MODELS

# 單次嘗試及整體時限（秒）：短超時，失敗即降級顯示檢索原文，
# 唔好逐個型號串行等待至逾時疊加，用戶等幾十秒先見到原文。
_ATTEMPT_TIMEOUT = 15.0
_TOTAL_TIMEOUT = 20.0
_GATE_TIMEOUT = 5.0
# 帳戶/供應商層面的失敗短期內重試只會重複失敗並消耗免費額度
# （免費型號每日上限低，逐題試兩個型號好快用晒），故設冷卻期，
# 期間直接降級顯示檢索原文，唔再打供應商。
_COOLDOWN_SECONDS = {"auth": 300.0, "credits": 300.0,
                     "no_compliant_endpoint": 300.0,
                     "model_not_found": 300.0,
                     "rate_limited": 60.0,
                     "provider_unavailable": 60.0,
                     "timeout": 30.0, "network": 30.0,
                     "empty_response": 30.0}

import logging as _logging
import time as _time

_log = _logging.getLogger("alldesk.llm_qa")

# 最近一次失敗的分類紀錄，供管理員診斷。只記錄分類、型號、HTTP 狀態、
# 嘗試次數與耗時；不記錄 API key、問題內容、檢索原文或供應商原始錯誤訊息。
LAST_LLM_FAILURE = None
LAST_LLM_SUCCESS = None
_cooldown_until = 0.0
_cooldown_category = None


def _reset_llm_state():
    """清除冷卻及診斷紀錄（供測試及管理員手動重設）。"""
    global LAST_LLM_FAILURE, LAST_LLM_SUCCESS
    global _cooldown_until, _cooldown_category
    LAST_LLM_FAILURE = None
    LAST_LLM_SUCCESS = None
    _cooldown_until = 0.0
    _cooldown_category = None


def _record_failure(category, model=None, status=None, attempts=0,
                    elapsed_ms=None, extend_cooldown=True):
    global LAST_LLM_FAILURE, _cooldown_until, _cooldown_category
    LAST_LLM_FAILURE = {
        "category": category,
        "model": model,
        "status": status,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
        "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _log.warning(
        "llm_qa failure category=%s model=%s status=%s attempts=%s "
        "elapsed_ms=%s", category, model, status, attempts, elapsed_ms)
    cooldown = _COOLDOWN_SECONDS.get(category) if extend_cooldown else None
    if cooldown:
        _cooldown_until = _time.monotonic() + cooldown
        _cooldown_category = category
    return LAST_LLM_FAILURE


def _record_success(model, attempts, elapsed_ms):
    global LAST_LLM_SUCCESS
    LAST_LLM_SUCCESS = {
        "model": model,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
        "at": _time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _log.info("llm_qa success model=%s attempts=%s elapsed_ms=%s",
              model, attempts, elapsed_ms)


def _classify_error(exc):
    """把供應商錯誤分類為 (category, http_status)。
    只讀取狀態碼及錯誤訊息的關鍵字作分類，原始訊息不外傳、不記錄。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    text = str(exc).lower()
    name = type(exc).__name__.lower()
    # 私隱路由冇合規端點可以係 403/404, 要喺 auth 之前分, 唔好誤報 key 問題。
    if "no endpoints found" in text or "data policy" in text \
            or "zero data retention" in text or "zdr" in text \
            or "guardrail" in text:
        return "no_compliant_endpoint", status
    if status == 402 or "insufficient credits" in text \
            or "negative credit" in text or "credit balance" in text:
        return "credits", status
    if status in (401, 403) or "authentication" in name \
            or "invalid api key" in text or "unauthorized" in text:
        return "auth", status
    if status == 429 or "rate limit" in text or "rate_limit" in text \
            or "too many requests" in text \
            or "provider returned error" in text and status == 429:
        return "rate_limited", status
    if status == 404 or "model not found" in text \
            or "not a valid model" in text:
        return "model_not_found", status
    if "timeout" in name or "timed out" in text or status == 408:
        return "timeout", status
    if status is not None and status >= 500:
        return "provider_unavailable", status
    if status in (400, 409, 422):
        return "bad_request", status
    if "connection" in name or "network" in text \
            or "connection error" in text:
        return "network", status
    return "unknown", status


# 只有型號本身唔存在/冇合規端點，先值得試下一個型號（路由器）。
# 供應商暫時不可用、限流、逾時、驗證、額度問題換型號多數都係
# 同一結局，逐個試只會燒免費每日額度同拉長等待，即時降級原文。
_RETRY_NEXT_MODEL = {"model_not_found", "no_compliant_endpoint"}
_STOP_CATEGORIES = {"auth", "rate_limited", "bad_request", "credits",
                    "provider_unavailable", "timeout", "network",
                    "empty_response", "unknown"}


def _models_to_try():
    override = _get_secret("OPENROUTER_FREE_MODELS")
    if override:
        models = [m.strip() for m in override.split(",") if m.strip()]
        models = [m for m in models
                  if m.endswith(":free") or m == "openrouter/free"]
        models = list(dict.fromkeys(models))[:3]
        if models:
            return models
        _log.warning("llm_qa OPENROUTER_FREE_MODELS override ignored: "
                     "no free model id")
    return list(OPENROUTER_FREE_MODELS)


def is_retrieval_fallback(answer):
    """答案係咪 AI 失敗降級嘅檢索原文 (唔好快取, 下次要俾機會重試 AI)。"""
    a = str(answer or "").lstrip()
    return a.startswith(("今次未能生成 AI 答案",
                         "The AI answer could not be generated"))


def diagnose_llm_config():
    """管理員診斷: 只回設定狀態同失敗分類, 永不回 key 本身或其片段。
    key_format_ok 只係格式提示 (OpenRouter key 一般 sk-or- 開頭),
    格式唔啱多數係貼錯咗其他服務嘅 key 入 Secrets。"""
    key = get_api_key()
    remaining = max(0.0, _cooldown_until - _time.monotonic())
    return {
        "key_configured": bool(key),
        "key_format_ok": bool(key) and key.startswith("sk-or-"),
        "models": _models_to_try(),
        "provider_prefs": dict(OPENROUTER_PROVIDER_PREFS),
        "attempt_timeout_s": _ATTEMPT_TIMEOUT,
        "total_timeout_s": _TOTAL_TIMEOUT,
        "cooldown_category": _cooldown_category if remaining else None,
        "cooldown_remaining_s": round(remaining, 1),
        "last_failure": dict(LAST_LLM_FAILURE) if LAST_LLM_FAILURE else None,
        "last_success": dict(LAST_LLM_SUCCESS) if LAST_LLM_SUCCESS else None,
    }


def _detect_language(question, lang_override=None):
    import re as _re
    q = question or ""
    if _re.search(r"[\u3040-\u30ff]", q):
        lang = "Japanese"
    elif _re.search(r"[\uac00-\ud7a3]", q):
        lang = "Korean"
    elif _re.search(r"[\u0e00-\u0e7f]", q):
        lang = "Thai"
    elif len(_re.findall(r"[A-Za-z]", q)) >= 3 and \
            len(_re.findall(r"[A-Za-z]", q)) > \
            len(_re.findall(r"[\u4e00-\u9fff]", q)):
        lang = "English"
    else:
        lang = "Traditional Chinese (Hong Kong style)"
    return lang_override or lang


def filter_contexts_for_ai(question, contexts):
    """送 AI / 降級顯示之前過濾無關個人資料: 電郵、電話、身份證
    號碼一律遮蔽; 薪金/證件行成行剔走。查詢頁本身拒絕呢啲問題,
    片段入面順帶出現都唔可以俾模型/用戶睇到。業務內容照保留。"""
    import re as _re
    out = []
    for c in contexts or []:
        text = str(c.get("text", "") or "")
        kept = []
        for line in text.splitlines() or [text]:
            low = line.lower()
            if any(k in low for k in ("薪金", "薪酬", "工資", "工资",
                                      "出糧", "出粮", "糧單", "salary",
                                      "payroll", "身份證", "身分證",
                                      "身份证", "證件號碼", "hkid")):
                continue
            line = _re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+",
                           "[電郵已隱藏]", line)
            line = _re.sub(r"\b[A-Za-z]{1,2}\d{6}\(?[0-9A]\)?\b",
                           "[身份證已隱藏]", line)
            line = _re.sub(r"(?<!\d)(?:\+852[-\s]?)?[235689]\d{3}"
                           r"[-\s]?\d{4}(?!\d)", "[電話已隱藏]", line)
            kept.append(line)
        nc = dict(c)
        nc["text"] = "\n".join(kept).strip()
        if nc["text"]:
            out.append(nc)
    return out


def _build_prompt(question, contexts, lang_override=None):
    import datetime
    contexts = filter_contexts_for_ai(question, contexts)
    parts, budget = [], 16000
    for c in (contexts or [])[:8]:
        if budget <= 0:
            break
        text = str(c.get("text", ""))[:4000][:budget]
        budget -= len(text)
        parts.append(f"【來源: {c.get('doc', '')}】\n{text}")
    today = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    lang = _detect_language(question, lang_override)
    return (f"今日日期: {today} (香港時間)。\n\n資料段落:\n\n"
            + "\n\n".join(parts)
            + f"\n\n問題: {question}\n\n請根據上面資料回答。"
            + f"\n\nIMPORTANT: Write your entire answer in {lang}. "
              "Translate any relevant source content into that language; "
              "keep names, emails, dates and amounts unchanged.")


def build_retrieval_fallback(question, contexts, lang_override=None):
    """AI 生成失敗時的降級回覆：直接呈列最相關的檢索原文，
    講明未經 AI 改寫，不會留白，亦不會把原文冒充 AI 答案。"""
    lang = _detect_language(question, lang_override)
    english = lang == "English"
    contexts = filter_contexts_for_ai(question, contexts)
    seen, snippets = set(), []
    for c in (contexts or []):
        doc = str(c.get("doc", "")).strip()
        text = str(c.get("text", "")).strip()
        if not text or (doc, text[:200]) in seen:
            continue
        seen.add((doc, text[:200]))
        excerpt = text[:600].rstrip()
        if len(text) > 600:
            excerpt += "……"
        snippets.append((doc, excerpt))
        if len(snippets) >= 3:
            break
    if not snippets:
        if english:
            return ("The AI answer could not be generated this time, and "
                    "no matching source text was found. Please try again "
                    "shortly, or adjust your keywords and search again.")
        return ("今次未能生成 AI 答案，檢索亦未找到相關原文。"
                "請稍後再試，或調整關鍵字後重新搜尋。")
    if english:
        lines = ["The AI answer could not be generated this time. "
                 "The most relevant source excerpts are shown below for "
                 "immediate reference; they have not been rewritten by AI, "
                 "so please rely on the source documents."]
    else:
        lines = ["今次未能生成 AI 答案。以下為與問題最相關的檢索原文，"
                 "供即時查閱；原文未經 AI 改寫，請以來源文件為準。"]
    for doc, excerpt in snippets:
        lines.append(f"\n【來源：{doc}】\n{excerpt}" if doc
                     else f"\n{excerpt}")
    return "\n".join(lines)


_PROFESSIONAL_ERROR = ("今次未能完成查詢，答案未生成。"
                       "請稍候再試一次，或者用關鍵字搜尋查閱原文。")


def _openrouter_client(key, timeout):
    from openai import OpenAI
    return OpenAI(api_key=key, base_url=OPENROUTER_BASE_URL,
                  timeout=timeout, max_retries=0)


def _call_model(prompt, key, model, timeout, stream=False):
    client = _openrouter_client(key, timeout)
    return client.chat.completions.create(
        model=model, stream=stream, temperature=0, max_tokens=900,
        messages=[{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": prompt}],
        extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS),
                    # 推理型號預設諗好耐先出字, 查詢問答唔需要深推理;
                    # 低推理 + 唔回傳推理內容, 首字快啲、逾時少啲。
                    "reasoning": {"effort": "low", "exclude": True}})


def _ask_openrouter(prompt, key):
    """非串流呼叫。回傳 (answer, error)；失敗分類見 LAST_LLM_FAILURE。
    對外錯誤訊息一律使用專業講法，不披露供應商原始錯誤或設定內容。"""
    started = _time.monotonic()
    if not key:
        _record_failure("no_api_key")
        return None, _PROFESSIONAL_ERROR
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return None, _PROFESSIONAL_ERROR
    if not _LLM_GATE.acquire(timeout=_GATE_TIMEOUT):
        _record_failure("busy", attempts=0,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
        return None, _PROFESSIONAL_ERROR
    attempts, last_category, last_status, last_model = 0, "unknown", None, None
    try:
        for model in _models_to_try():
            remaining = _TOTAL_TIMEOUT - (_time.monotonic() - started)
            if remaining <= 1:
                last_category, last_model = "timeout", model
                break
            attempts += 1
            last_model = model
            try:
                resp = _call_model(prompt, key, model,
                                   timeout=min(_ATTEMPT_TIMEOUT, remaining))
            except ImportError:
                last_category = "sdk_missing"
                break
            except Exception as exc:
                last_category, last_status = _classify_error(exc)
                if last_category not in _RETRY_NEXT_MODEL:
                    break
                continue
            choices = getattr(resp, "choices", None) or []
            content = ""
            if choices:
                content = getattr(choices[0].message, "content", "") or ""
            answer = str(content).strip()
            if answer:
                _record_success(
                    model, attempts,
                    int((_time.monotonic() - started) * 1000))
                return answer, None
            last_category, last_status = "empty_response", None
            break  # 空回覆唔再試下一個型號燒額度, 直接降級原文
    finally:
        _LLM_GATE.release()
    _record_failure(last_category, model=last_model, status=last_status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))
    return None, _PROFESSIONAL_ERROR


def ask_llm(question, contexts, api_key=None, lang_override=None):
    """question: 用戶問題；contexts: [{'doc': 名, 'text': 段落}, ...]。
    成功回傳 (AI 答案, None)。生成失敗時回傳 (檢索原文降級回覆, None)，
    讓呼叫方照常顯示內容而非留白；失敗分類記錄於 LAST_LLM_FAILURE
    及日誌（不含 key 或資料內容），供管理員跟進。"""
    prompt = _build_prompt(question, contexts, lang_override)
    key = api_key or get_api_key()
    answer, _error = _ask_openrouter(prompt, key)
    if answer:
        return verify_citations(answer, contexts)[0], None
    return build_retrieval_fallback(question, contexts, lang_override), None


def _stream_openrouter(prompt, key):
    """串流產生器：逐段 yield 答案；全數失敗時 yield 空字串作結，
    由呼叫方改為顯示檢索原文。失敗分類記錄方式與非串流相同。"""
    started = _time.monotonic()
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return
    if not _LLM_GATE.acquire(timeout=_GATE_TIMEOUT):
        _record_failure("busy", attempts=0,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
        return
    attempts, last_category, last_status, last_model = 0, "unknown", None, None
    try:
        for model in _models_to_try():
            remaining = _TOTAL_TIMEOUT - (_time.monotonic() - started)
            if remaining <= 1:
                last_category, last_model = "timeout", model
                break
            attempts += 1
            last_model = model
            yielded = False
            try:
                stream = _call_model(
                    prompt, key, model,
                    timeout=min(_ATTEMPT_TIMEOUT, remaining), stream=True)
                for chunk in stream:
                    choices = getattr(chunk, "choices", None) or []
                    delta = (getattr(choices[0].delta, "content", None)
                             if choices else None)
                    if delta:
                        yielded = yielded or bool(str(delta).strip())
                        yield delta
            except ImportError:
                last_category = "sdk_missing"
                break
            except Exception as exc:
                last_category, last_status = _classify_error(exc)
                if yielded:
                    _record_failure(
                        last_category, model=model, status=last_status,
                        attempts=attempts,
                        elapsed_ms=int((_time.monotonic() - started) * 1000))
                    yield ("\n\n（生成中途未能完成，以上為已生成的部分；"
                           "請對照來源原文核實。）")
                    return
                if last_category not in _RETRY_NEXT_MODEL:
                    break
                continue
            if yielded:
                _record_success(
                    model, attempts,
                    int((_time.monotonic() - started) * 1000))
                return
            last_category, last_status = "empty_response", None
            break  # 空回覆唔再試下一個型號燒額度, 直接降級原文
    finally:
        _LLM_GATE.release()
    _record_failure(last_category, model=last_model, status=last_status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))


def ask_llm_stream(question, contexts, api_key=None, lang_override=None):
    """串流版 ask_llm：逐段 yield 答案文字。
    生成失敗時 yield 檢索原文降級回覆，不會留白，亦不以錯誤訊息代替內容。"""
    key = api_key or get_api_key()
    if not key:
        _record_failure("no_api_key")
        yield build_retrieval_fallback(question, contexts, lang_override)
        return
    prompt = _build_prompt(question, contexts, lang_override)
    produced = False
    for piece in _stream_openrouter(prompt, key):
        if piece and piece.strip():
            produced = True
        yield piece
    if not produced:
        yield build_retrieval_fallback(question, contexts, lang_override)


# --- 路二 AI 理解: 只抽結構化意圖, 唔掂金額/數據 ---------------------------
# 規則認唔出先由 app 叫呢度: 只送問題文字 (唔送訂單/金額/客戶名單),
# 零保留私隱路由同一套; 每題只打一個模型、短超時、失敗入冷卻降級澄清,
# 唔串行試多個模型燒額度。回傳未驗證 dict, 白名單驗證喺
# aggregate_tools.validate_structured_query 做, AI 講咩都唔可以直接執行。
_INTENT_SYSTEM_PROMPT = (
    "You convert a Hong Kong SME user's question into a structured query. "
    "Output ONLY one JSON object, no markdown, no explanation. "
    "Schema: {\"intent\": str, \"metric\": str|null, \"customer\": str|null, "
    "\"customers\": [str]|null, \"product\": str|null, "
    "\"department\": str|null, \"date_from\": \"YYYY-MM-DD\"|null, "
    "\"date_to\": \"YYYY-MM-DD\"|null, \"group_by\": str|null, "
    "\"limit\": int|null, \"rank\": int|null}. "
    "intent must be one of: orders_total, customer_ranking, "
    "compare_customers, single_order_max, single_order_min, recent_orders, "
    "collection_rate, net_cashflow, summary, expense_total, product_sales, "
    "staff_count, customer_lookup, slowest_payer, longest_overdue, "
    "dormant_customer, settled_check, status_count, expense_category, "
    "best_month, unknown. "
    "metric must be one of: invoiced, received, outstanding, settled, "
    "overdue, partial, expense, count, null. "
    "group_by must be one of: month, customer, department, status, null. "
    "Colloquial concepts: slowest to pay / average collection days = "
    "slowest_payer; owes us the most = customer_ranking metric "
    "outstanding; has X settled yet = settled_check with customer X; "
    "longest-dragging order = longest_overdue; best business month = "
    "best_month; where is expense spent most = expense_category; "
    "has not bought for longest = dormant_customer; second/third "
    "largest customer = customer_ranking with rank 2/3; count by "
    "paid/unpaid status = status_count metric settled/outstanding. "
    "Rules: copy customer/product/department names exactly as the user "
    "wrote them; never invent a name the user did not mention; never output "
    "any amount, total or answer number (dates, limit and rank only); "
    "document/policy/exhibition/company-address/payment-method/"
    "general-knowledge questions and anything you cannot map "
    "confidently must be intent unknown; salary/phone/password/"
    "customer-email/ID-card questions must be intent unknown."
)
_INTENT_CACHE = {}
_INTENT_CACHE_MAX = 256


def _call_model_messages(messages, key, model, timeout, max_tokens):
    client = _openrouter_client(key, timeout)
    return client.chat.completions.create(
        model=model, stream=False, temperature=0, max_tokens=max_tokens,
        messages=messages,
        extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS),
                    "reasoning": {"effort": "low", "exclude": True}})


def extract_query_intent(question, api_key=None, timeout=8.0):
    """問題 -> 結構化查詢 dict (未驗證) 或 None (失敗/冷卻/冇 key)。

    只送問題文字; timeout 上限 10 秒; 同一問題快取結構結果唔重打;
    失敗分類同冷卻跟 ask_llm 同一套, 唔記錄問題內容。診斷: 之前
    每題只打第一個免費模型, 嗰個模型不存在/冇零保留端點就全線
    「未能理解」入冷卻; 而家呢兩類先試第二個 (路由器), 限流/額度/
    逾時就即停入冷卻, 唔串行燒免費額度。
    """
    q = str(question or "").strip()
    if not q or len(q) > 500:
        return None
    cache_key = " ".join(q.lower().split())
    if cache_key in _INTENT_CACHE:
        return dict(_INTENT_CACHE[cache_key])
    key = api_key or get_api_key()
    if not key:
        _record_failure("no_api_key", attempts=0)
        return None
    if _time.monotonic() < _cooldown_until:
        _record_failure(_cooldown_category or "rate_limited", attempts=0,
                        extend_cooldown=False)
        return None
    if not _LLM_GATE.acquire(timeout=2.0):
        _record_failure("busy", attempts=0)
        return None
    started = _time.monotonic()
    resp, model, attempts = None, None, 0
    try:
        for model in _models_to_try()[:2]:
            attempts += 1
            try:
                resp = _call_model_messages(
                    [{"role": "system", "content": _INTENT_SYSTEM_PROMPT},
                     {"role": "user", "content": q}],
                    key, model,
                    timeout=min(max(float(timeout), 1.0), 10.0),
                    max_tokens=220)
                break
            except ImportError:
                _record_failure("sdk_missing", model=model,
                                attempts=attempts)
                return None
            except Exception as exc:
                category, status = _classify_error(exc)
                if category in _RETRY_NEXT_MODEL and attempts < 2:
                    continue  # 模型不存在/冇合規端點先值得試路由器
                _record_failure(
                    category, model=model, status=status,
                    attempts=attempts,
                    elapsed_ms=int((_time.monotonic() - started) * 1000))
                return None
    finally:
        _LLM_GATE.release()
    choices = getattr(resp, "choices", None) or []
    content = ""
    if choices:
        content = getattr(choices[0].message, "content", "") or ""
    import json as _json
    import re as _re
    m = _re.search(r"\{.*\}", str(content), flags=_re.S)
    if not m:
        _record_failure("empty_response", model=model, attempts=attempts)
        return None
    try:
        spec = _json.loads(m.group(0))
    except Exception:
        _record_failure("bad_request", model=model, attempts=attempts)
        return None
    if not isinstance(spec, dict):
        _record_failure("bad_request", model=model, attempts=attempts)
        return None
    _record_success(model, attempts, int((_time.monotonic() - started) * 1000))
    if len(_INTENT_CACHE) >= _INTENT_CACHE_MAX:
        _INTENT_CACHE.pop(next(iter(_INTENT_CACHE)))
    _INTENT_CACHE[cache_key] = dict(spec)
    return spec
