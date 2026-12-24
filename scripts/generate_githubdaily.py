#!/usr/bin/env python3
"""Regenerate githubdaily/index.html from github.com/trending.

Keeps the existing page (design + interactions) as the template: only the
`var DATA=...;` payload, the title date and the snapshot line are replaced.
Chinese intros: if LLM_API_KEY is set (repo secret), call an OpenAI-compatible
endpoint (LLM_BASE_URL / LLM_MODEL overridable); otherwise fall back to a
templated intro built from the repo description, clearly less detailed.
"""
import html, json, os, re, sys, urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
PAGE = os.path.join(os.path.dirname(__file__), "..", "githubdaily", "index.html")
PERIODS = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def parse(html):
    repos = []
    for row in re.split(r'<article class="Box-row">', html)[1:]:
        m = re.search(r'href="/([\w.-]+/[\w.-]+)"', row)
        if not m:
            continue
        desc = re.search(r'<p class="col-9[^"]*">(.*?)</p>', row, re.S)
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', row)
        stars = re.search(r'href="/[^"]+/stargazers"[^>]*>(.*?)</a>', row, re.S)
        forks = re.search(r'href="/[^"]+/forks"[^>]*>(.*?)</a>', row, re.S)
        gained = re.search(r'([\d,]+) stars (?:today|this week|this month)', row)
        def num(x):
            return int(clean(x.group(1)).replace(",", "")) if x else 0
        s_n, f_n, g_n = num(stars), num(forks), num(gained)
        repos.append({
            "repo": m.group(1),
            "desc": clean(desc.group(1)) if desc else "",
            "lang": clean(lang.group(1)) if lang else "",
            "stars": f"{s_n:,}", "forks": f"{f_n:,}", "gained": f"{g_n:,}",
            "stars_n": s_n, "forks_n": f_n, "gained_n": g_n,
        })
    return repos


def llm_intros(repos):
    """One batched call; returns {repo: (zh, detail)} or {} on any failure."""
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return {}
    base = os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1"
    model = os.environ.get("LLM_MODEL") or "gpt-4o-mini"
    listing = "\n".join(f"- {r['repo']} | {r['lang']} | {r['desc']}" for r in repos)
    prompt = ("为下面每个 GitHub 仓库写中文介绍，只输出 JSON 对象，键为仓库全名，"
              "值为 {\"zh\": \"100-180字中文摘要\", \"detail\": \"400-700字中文详细介绍\", \"highlights\": [\"3-4条亮点\"], \"use\": \"适用场景一句话\"}。"
              "只根据给出的描述写作，不要编造未提供的信息。\n" + listing)
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "response_format": {"type": "json_object"}}).encode()
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        out = json.loads(urllib.request.urlopen(req, timeout=300).read())
        data = json.loads(out["choices"][0]["message"]["content"])
        return {k: (v.get("zh", ""), v.get("detail", ""), v.get("highlights", []), v.get("use", "")) for k, v in data.items()}
    except Exception as e:
        print(f"LLM intros failed, using fallback: {e}", file=sys.stderr)
        return {}


def insights(data):
    """Deterministic sidebar from today's data, so it never goes stale."""
    labels={"daily":"今日","weekly":"本周","monthly":"本月"}
    items=[]
    for period in ("daily","weekly","monthly"):
        repos=sorted(data[period],key=lambda r:r["gained_n"],reverse=True)[:3]
        tops="，".join(f"{html.escape(r['repo'])} 新增 {r['gained']} 星" for r in repos)
        items.append(f"<li><b>{labels[period]}增星前三：</b>{tops}；榜单第 1 名是 {html.escape(data[period][0]['repo'])}。</li>")
    langs=Counter(r["lang"] for r in data["daily"] if r["lang"]).most_common(3)
    if langs:
        items.append("<li><b>今日语言分布：</b>"+"，".join(f"{html.escape(k)} {v} 个" for k,v in langs)+"。</li>")
    return '<ul class="insight">'+"".join(items)+"</ul>"


def main():
    today = datetime.now(CST).strftime("%Y-%m-%d")
    data, seen = {}, {}
    for period, since in PERIODS.items():
        repos = parse(fetch(f"https://github.com/trending?since={since}"))
        if not repos:
            sys.exit(f"no repos parsed for {period}; aborting, page unchanged")
        data[period] = repos
        for r in repos:
            seen[r["repo"]] = r
    intros = llm_intros(list(seen.values()))
    for repos in data.values():
        for r in repos:
            zh, detail, highlights, use = intros.get(r["repo"], ("", "", [], ""))
            r["zh"] = zh or (f"{r['repo']}：{r['desc']}" if r["desc"] else r["repo"])
            r["detail"] = detail or r["zh"]
            r["highlights"] = highlights or ([r["desc"]] if r["desc"] else [])
            r["use"] = use
    page = open(PAGE, encoding="utf-8").read()
    payload = "var DATA=" + json.dumps(data, ensure_ascii=False) + ";\n"
    page, n = re.subn(r"var DATA=\{.*?\};\n", lambda m: payload, page, count=1, flags=re.S)
    if n != 1:
        sys.exit("DATA payload not found in existing page; aborting")
    page = re.sub(r"GitHub 每日热榜 · \d{4}-\d{2}-\d{2}", f"GitHub 每日热榜 · {today}", page)
    now = datetime.now(CST)
    weekdays = "一二三四五六日"
    page = re.sub(r'<div class="date">[^<]*</div>',
                  f'<div class="date">{now.year} 年 {now.month} 月 {now.day} 日 · 星期{weekdays[now.weekday()]}</div>', page, count=1)
    top = max(data["daily"], key=lambda r: r["gained_n"])
    first = data["daily"][0]
    sub = (f"今日、本周、本月 GitHub Trending 全部上榜仓库，逐个配上中文简介。"
           f"今日榜单第 1 名是 {first['repo']}（新增 {first['gained']} 星）；"
           f"增星第一的是 {top['repo']}，新增 {top['gained']} 星。")
    page = re.sub(r'<p class="sub">.*?</p>', lambda m: f'<p class="sub">{sub}</p>', page, count=1, flags=re.S)
    page = re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}[^<]*?（Asia/Shanghai）",
                  f"{today} {datetime.now(CST).strftime('%H:%M')}（Asia/Shanghai）", page, count=1)
    sidebar = insights(data)
    page, n = re.subn(r'<ul class="insight">.*?</ul>', lambda m: sidebar, page, count=1, flags=re.S)
    if n != 1:
        print("insight sidebar not found; leaving it unchanged", file=sys.stderr)
    # Persist favorites in the visitor's browser (localStorage), so they
    # survive refreshes and the next day's edition. Idempotent: the page is
    # its own template, so only inject when the markers are absent.
    if "githubdaily-favs" not in page:
        page, n = re.subn(
            r"var favs=\{\}, compare=\[\];",
            'var favs={};try{favs=JSON.parse(localStorage.getItem("githubdaily-favs")||"{}")}catch(e){} var compare=[];',
            page, count=1)
        if n != 1:
            print("favorites state not found; favorites stay session-only", file=sys.stderr)
        page, n = re.subn(
            r"if\(!favs\[repo\]\)delete favs\[repo\];render\(\);",
            'if(!favs[repo])delete favs[repo];'
            'try{localStorage.setItem("githubdaily-favs",JSON.stringify(favs))}catch(e){}render();',
            page, count=1)
        if n != 1:
            print("favorites toggle not found; favorites stay session-only", file=sys.stderr)
    if not intros:
        page = page.replace("逐个配上中文简介", "简介为仓库原文描述")
        page = page.replace("中文简介为编辑整理，原文简介保留在仓库详情中（榜单未提供者除外）；",
                            "未配置大模型密钥时简介为仓库原文描述；")
    open(PAGE, "w", encoding="utf-8").write(page)
    print({k: len(v) for k, v in data.items()}, "llm_intros:", len(intros))


if __name__ == "__main__":
    main()
