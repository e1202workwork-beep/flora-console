"""LLM 問答: 用意思答問題, 唔係逐隻字對。
只將最相關嗰幾段 + 問題送去模型, 唔會成份 PDF 塞入去。
API key 一定要放喺 Streamlit Secrets, 唔好放喺 repo。
支援五個 provider (按順序試):
- OpenRouter: OPENROUTER_API_KEY, 免費模型 (逐個試 deepseek-r1 / qwen-2.5-7b / llama-3.2-3b / gemma-3-4b, 唔使俾錢, 香港用到)
- Groq: GROQ_API_KEY, 模型 llama-3.3-70b-versatile (免費額度, 香港用到)
- DeepSeek: DEEPSEEK_API_KEY, 模型 deepseek-chat (香港用到, 好平)
- OpenAI: OPENAI_API_KEY, 模型 gpt-4o-mini
- Gemini: GEMINI_API_KEY, 模型 gemini-2.0-flash (Google AI Studio 唔支援香港)
冇 key 嗰陣, 呢個模組唔會被呼叫, app 照常做關鍵字搜尋。
"""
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
    try:
        import streamlit as st
        v = st.secrets.get(name)
        if v:
            return v
    except Exception:
        pass
    return os.environ.get(name)


def get_api_key():
    return (_get_secret("OPENROUTER_API_KEY") or _get_secret("GROQ_API_KEY")
            or _get_secret("DEEPSEEK_API_KEY") or _get_secret("OPENAI_API_KEY")
            or _get_secret("GEMINI_API_KEY"))


def ask_llm(question, contexts, api_key=None, lang_override=None):
    """question: 用戶問題; contexts: [{'doc': 名, 'text': 段落}, ...] (最多 10 段)。
    回傳 (answer, error): 成功就 answer, 失敗就 error 字串。"""
    parts = []
    _budget = 16000
    for c in contexts[:8]:
        _text = str(c.get('text', ''))[:4000]
        if _budget <= 0:
            break
        _text = _text[:_budget]
        _budget -= len(_text)
        parts.append(f"【來源: {c.get('doc', '')}】\n{_text}")
    import datetime
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    # 明確偵測問題語言, 用英文指令寫死回答語言 (免費模型跟中文 system prompt 會照答中文)
    import re as _re
    q = question or ""
    if _re.search(r"[\u3040-\u30ff]", q):
        lang = "Japanese"
    elif _re.search(r"[\uac00-\ud7a3]", q):
        lang = "Korean"
    elif _re.search(r"[\u0e00-\u0e7f]", q):
        lang = "Thai"
    elif len(_re.findall(r"[A-Za-z]", q)) >= 3 and \
            len(_re.findall(r"[A-Za-z]", q)) > len(_re.findall(r"[\u4e00-\u9fff]", q)):
        lang = "English"
    else:
        lang = "Traditional Chinese (Hong Kong style)"
    if lang_override:
        lang = lang_override
    prompt = (f"今日日期: {today} (香港時間)。\n\n資料段落:\n\n" + "\n\n".join(parts)
              + f"\n\n問題: {question}\n\n請根據上面資料回答。"
              + f"\n\nIMPORTANT: Write your entire answer in {lang}. "
                "Translate any relevant source content into that language; "
                "keep names, emails, dates and amounts unchanged.")
    openrouter_key = api_key or _get_secret("OPENROUTER_API_KEY")
    if openrouter_key:
        _a, _e = _ask_openrouter(prompt, openrouter_key)
        return (verify_citations(_a, contexts)[0] if _a else _a), _e
    groq_key = _get_secret("GROQ_API_KEY")
    if groq_key:
        _a, _e = _ask_openai_compatible(
            prompt, groq_key, "https://api.groq.com/openai/v1",
            "llama-3.3-70b-versatile", "Groq")
        return (verify_citations(_a, contexts)[0] if _a else _a), _e
    deepseek_key = _get_secret("DEEPSEEK_API_KEY")
    if deepseek_key:
        _a, _e = _ask_openai_compatible(
            prompt, deepseek_key, "https://api.deepseek.com", "deepseek-chat", "DeepSeek")
        return (verify_citations(_a, contexts)[0] if _a else _a), _e
    openai_key = _get_secret("OPENAI_API_KEY")
    if openai_key:
        _a, _e = _ask_openai_compatible(prompt, openai_key, None, "gpt-4o-mini", "OpenAI")
        return (verify_citations(_a, contexts)[0] if _a else _a), _e
    gemini_key = _get_secret("GEMINI_API_KEY")
    if gemini_key:
        _a, _e = _ask_gemini(prompt, gemini_key)
        return (verify_citations(_a, contexts)[0] if _a else _a), _e
    return None, "今次未能完成查詢，答案未生成。請聯絡管理員，或者用關鍵字搜尋睇返原文。"


# OpenRouter 免費模型 (唔使俾錢): 逐個試, 有邊個用到就用邊個。
# 免費模型成日會轉, 一個停咗就自動試下一個, 唔使改 code。
OPENROUTER_FREE_MODELS = [
    "google/gemma-4-26b-a4b-it:free",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "meta/muse-ember-1.1:free",
    "openrouter/free",
]


# 私隱路由: 只行唔收集/唔訓練 + 零保留 (ZDR) 端點。
# data_collection=deny 排除會儲存或用嚟訓練嘅供應商; zdr=true 只行零保留端點。
# 冇合規免費端點嗰陣寧願答唔到, 都唔靜靜 fallback 去會訓練嘅模型。
OPENROUTER_PROVIDER_PREFS = {"data_collection": "deny", "zdr": True}


def _ask_openrouter(prompt, key):
    if not _LLM_GATE.acquire(timeout=45):
        return None, "今次未能完成查詢，答案未生成。請稍候再試一次。"
    try:
        return _ask_openrouter_inner(prompt, key)
    finally:
        _LLM_GATE.release()


def _ask_openrouter_inner(prompt, key):
    if not _LLM_GATE.acquire(timeout=45):
        yield "⚠ 今次未能完成查詢，答案未生成。請稍候再試一次。"
        return
    try:
        yield from _ask_llm_stream_inner(prompt)
    finally:
        _LLM_GATE.release()


def _ask_llm_stream_inner(prompt):
    last_err = None
    for model in OPENROUTER_FREE_MODELS:
        answer, err = _ask_openai_compatible(
            prompt, key, "https://openrouter.ai/api/v1", model, "OpenRouter",
            extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS)})
        if answer:
            return answer, None
        last_err = err
    # 對客講法專業簡潔: 唔提額度/排隊/技術錯誤, 講明未完成+可重試。
    # 私隱路由不變: 冇合規端點寧願唔答, 唔改用會保留/訓練資料嘅模型。
    return None, ("今次未能完成查詢，答案未生成。請稍候再試一次，"
                  "或者用關鍵字搜尋睇返原文。")


def _ask_openai_compatible(prompt, key, base_url, model, label, extra_body=None):
    try:
        from openai import OpenAI
    except ImportError:
        return None, "未安裝 openai, 請檢查 requirements.txt。"
    try:
        client = (OpenAI(api_key=key, base_url=base_url, timeout=20.0, max_retries=0)
                  if base_url else OpenAI(api_key=key, timeout=20.0, max_retries=0))
        kwargs = {}
        if extra_body:
            kwargs["extra_body"] = extra_body
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0,
            **kwargs,
        )
        return (resp.choices[0].message.content or "").strip(), None
    except Exception as e:
        return None, f"{label} 呼叫失敗: {e}"


def _ask_gemini(prompt, key):
    try:
        from google import genai
    except ImportError:
        return None, "未安裝 google-genai, 請檢查 requirements.txt。"
    try:
        client = genai.Client(api_key=key)
        resp = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=prompt,
            config={"system_instruction": SYSTEM_PROMPT,
                    "http_options": {"timeout": 20000}},
        )
        return (resp.text or "").strip(), None
    except Exception as e:
        return None, f"Gemini 呼叫失敗: {e}"


def ask_llm_stream(question, contexts, api_key=None, lang_override=None):
    """串流版: 逐段 yield 答案文字, 用戶唔使等成段生成先見到嘢。
    只串流 OpenRouter (零保留路由不變); 其他 provider 一次過 yield 全文。
    失敗嗰陣 yield 一段以「⚠」開頭嘅錯誤訊息, 呼叫方照顯示。"""
    # 重用 ask_llm 嘅 prompt 組裝: 抽出嚟太 invasive, 串流路徑自己組一次
    import datetime, re as _re
    parts, _budget = [], 16000
    for c in (contexts or [])[:8]:
        _text = str(c.get("text", ""))[:4000][:_budget]
        if _budget <= 0:
            break
        _budget -= len(_text)
        parts.append(f"【來源: {c.get('doc', '')}】\n{_text}")
    today = datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    q = question or ""
    if _re.search(r"[\u3040-\u30ff]", q):
        lang = "Japanese"
    elif len(_re.findall(r"[A-Za-z]", q)) >= 3 and \
            len(_re.findall(r"[A-Za-z]", q)) > len(_re.findall(r"[\u4e00-\u9fff]", q)):
        lang = "English"
    else:
        lang = "Traditional Chinese (Hong Kong style)"
    if lang_override:
        lang = lang_override
    prompt = (f"今日日期: {today} (香港時間)。\n\n資料段落:\n\n" + "\n\n".join(parts)
              + f"\n\n問題: {question}\n\n請根據上面資料回答。"
              + f"\n\nIMPORTANT: Write your entire answer in {lang}. "
                "Translate any relevant source content into that language; "
                "keep names, emails, dates and amounts unchanged.")
    key = api_key or _get_secret("OPENROUTER_API_KEY")
    if not key:
        _a, _e = ask_llm(question, contexts, api_key=api_key,
                         lang_override=lang_override)
        yield _a or ("⚠ " + (_e or "AI 暫時不可用"))
        return
    try:
        from openai import OpenAI
    except ImportError:
        yield "⚠ 今次未能完成查詢，答案未生成。請再試一次。"
        return
    if not _LLM_GATE.acquire(timeout=45):
        yield "⚠ 今次未能完成查詢，答案未生成。請稍候再試一次。"
        return
    try:
        yield from _ask_llm_stream_inner(prompt)
    finally:
        _LLM_GATE.release()


def _ask_llm_stream_inner(prompt):
    last_err = None
    for model in OPENROUTER_FREE_MODELS:
        yielded = False
        try:
            client = OpenAI(api_key=key, base_url="https://openrouter.ai/api/v1",
                            timeout=20.0, max_retries=0)
            stream = client.chat.completions.create(
                model=model, stream=True, temperature=0,
                messages=[{"role": "system", "content": SYSTEM_PROMPT},
                          {"role": "user", "content": prompt}],
                extra_body={"provider": dict(OPENROUTER_PROVIDER_PREFS)})
            for chunk in stream:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yielded = True
                    yield delta
            if yielded:
                return
            last_err = "模型回傳空答案"
        except Exception as e:
            last_err = str(e)
            if yielded:
                yield "\n⚠ 今次未能完成查詢，答案未生成。請再試一次。"
                return
    yield "⚠ 今次未能完成查詢，答案未生成。請稍候再試一次，或者用關鍵字搜尋睇返原文。"
