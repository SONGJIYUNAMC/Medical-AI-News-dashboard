#!/usr/bin/env python3
"""매일 수집 결과(news/global_news/gov_news.json)를 주 단위 파일(data/weeks/YYYY-Www.json)에 누적하고
data/weeks/index.json(주별 요약 목록)을 갱신한다. 주는 월요일 시작(ISO 주차, KST 기준).
사용: python archive.py            (수집 스크립트 실행 후)
"""
import json, re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import tracked
    TRACKED = tracked.load("keywords.json")
except Exception:  # keywords.json 이 없으면 키워드 집계 생략
    TRACKED = []

try:
    import naver_news as nn
    CC = nn.compile_cfg(json.loads(Path("keywords.json").read_text(encoding="utf-8")))
except Exception:
    CC = None

KST = timezone(timedelta(hours=9))
DATA = Path("data")
WEEKS = DATA / "weeks"


def load(name):
    p = DATA / name
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def week_info(d):
    y, w, _ = d.isocalendar()
    start = d - timedelta(days=d.weekday())
    return f"{y}-W{w:02d}", start, start + timedelta(days=6)


def norm(t):
    return re.sub(r"[^0-9a-z가-힣]+", "", (t or "").lower())


def keys(it):
    return {f"{it['region']}|{it.get('originallink') or it.get('link')}", f"{it['region']}|t|{norm(it['title'])}"}


def write_index(now, runinfo=None):
    """주별 요약 목록(data/weeks/index.json) 갱신. runinfo 가 없으면 기존 last_run 유지."""
    idx = WEEKS / "index.json"
    if runinfo is None:
        try:
            runinfo = json.loads(idx.read_text(encoding="utf-8")).get("last_run", {})
        except Exception:
            runinfo = {}
    weeks = []
    for p in sorted(WEEKS.glob("[0-9][0-9][0-9][0-9]-W[0-9][0-9].json")):
        w = json.loads(p.read_text(encoding="utf-8"))
        its = w.get("items", [])
        weeks.append({"week": w["week"], "start": w.get("start"), "end": w.get("end"), "count": len(its),
                      "by_region": dict(Counter(i["region"] for i in its)),
                      "by_category": dict(Counter(i["category"] for i in its))})
    idx.write_text(json.dumps({"generated_at": now.isoformat(), "weeks": weeks, "last_run": runinfo}, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(weeks)


def main():
    now = datetime.now(KST)
    today = now.date()
    wk, start, end = week_info(today)
    prev_wk = week_info(today - timedelta(days=7))[0]
    today_s = today.isoformat()

    incoming, order, runinfo = [], [], {}
    kr, gl, gv = load("news.json"), load("global_news.json"), load("gov_news.json")
    pr = load("press_news.json")
    if kr:
        for it in kr.get("items", []):
            incoming.append({**it, "region": "국내"})
        order += kr.get("category_order", [])
        runinfo["국내"] = {"generated_at": kr.get("generated_at"), "errors": [e["query"] for e in kr.get("errors", [])]}
    if gl:
        for it in gl.get("items", []):
            incoming.append({**it, "region": "해외", "summary": "", "originallink": it.get("link"),
                             "source_type": "global_pref" if it.get("preferred") else ""})
        order += gl.get("category_order", [])
        runinfo["해외"] = {"generated_at": gl.get("generated_at"), "errors": [e["query"] for e in gl.get("errors", [])]}
    if gv:
        for it in gv.get("items", []):
            incoming.append({**it, "region": "정부", "category": it.get("agency"), "originallink": it.get("link"),
                             "score": 0, "queries": [it.get("kind")], "source_type": ""})
        order += gv.get("category_order", [])
        runinfo["정부"] = {"generated_at": gv.get("generated_at"), "errors": [e["query"].split(" (")[0] + " - " + e.get("error", "") for e in gv.get("errors", [])],
                         "transient": len(gv.get("transient", [])),
                         "transient_ok": min((e["last_ok"] for e in gv.get("transient", [])), default="")}

    if pr:
        for it in pr.get("items", []):
            incoming.append({**it, "region": "일간지", "originallink": it.get("originallink") or it.get("link")})
        order += pr.get("category_order", [])
        runinfo["일간지"] = {"generated_at": pr.get("generated_at"), "errors": [e["query"] for e in pr.get("errors", [])]}

    WEEKS.mkdir(parents=True, exist_ok=True)
    path = WEEKS / f"{wk}.json"
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"week": wk, "items": [], "category_order": []}
    prev_path = WEEKS / f"{prev_wk}.json"
    prev_keys = set()
    if prev_path.exists():
        for it in json.loads(prev_path.read_text(encoding="utf-8")).get("items", []):
            prev_keys |= keys(it)

    dropped = set(cur.get("dropped_keys", []))
    index = {}
    for it in cur["items"]:
        for k in keys(it):
            index[k] = it
    added = updated = 0
    for it in incoming:
        ks = keys(it)
        hit = next((index[k] for k in ks if k in index), None)
        if hit:  # 이미 있는 기사: 점수·검색어만 갱신, 최초 수집일 유지
            hit["score"] = max(hit.get("score", 0), it.get("score", 0))
            hit["queries"] = list(dict.fromkeys((hit.get("queries") or []) + (it.get("queries") or [])))
            hit["similar_count"] = max(hit.get("similar_count", 0), it.get("similar_count", 0))
            updated += 1
        elif ks & prev_keys:  # 지난주 파일에 이미 있는 기사(주 경계 겹침)
            continue
        elif ks & dropped:  # 이미 같은 사안으로 합쳐 정리한 기사(다음 수집 때 다시 들어오는 것 방지)
            continue
        else:
            it["first_seen"] = today_s
            cur["items"].append(it)
            for k in ks:
                index[k] = it
            added += 1

    # 정부 발표 탭에는 기관이 직접 낸 자료만: 예전에 들어온 언론 기사(전략위 검색 결과) 정리
    before = len(cur["items"])
    cur["items"] = [it for it in cur["items"] if not (it["region"] == "정부" and it.get("via") == "gnews"
                    and it.get("agency") == "국가인공지능전략위원회" and not it.get("official"))]
    if len(cur["items"]) != before:
        print(f"정부 발표 탭 언론 기사 {before - len(cur['items'])}건 제거")

    if CC and CC.get("drop"):  # 수집 대상에서 뺀 카테고리(기타)의 기존 기사 정리(직접 등록 기사는 유지)
        n0 = len(cur["items"])
        cur["items"] = [it for it in cur["items"] if not (it.get("region") == "국내" and it.get("category") in CC["drop"] and not it.get("manual"))]
        cur["category_order"] = [c for c in cur.get("category_order", []) if c not in CC["drop"]]
        if n0 != len(cur["items"]):
            print(f"제외 카테고리 기사 {n0 - len(cur['items'])}건 정리")

    if CC:  # 같은 사안 기사를 대표 1건으로 합침(오늘 수집분 대상, 어제 기사와 겹치면 어제 기사를 대표로 유지)
        yday_s = (today - timedelta(days=1)).isoformat()
        total_drop = 0
        for region, ccx, official_first in (("국내", CC, False), ("정부", {**CC, "min_shared": 2, "bridge": True}, True)):
            pool = [it for it in cur["items"] if it["region"] == region and it.get("first_seen") in (today_s, yday_s) and not it.get("manual")]

            def rank(m, official_first=official_first):
                if official_first:  # 정부: 부처 직접 발표 > 검색(언론·재게시), 그다음 먼저 나온 순
                    return (m.get("category") == "정부 보도자료 (검색)", m.get("pubDate", ""))
                return (nn._source_rank(m.get("originallink") or "", CC), -m.get("score", 0), m.get("pubDate", ""))

            drop = set()
            for idxs in nn.group_similar(pool, ccx):
                if len(idxs) < 2:
                    continue
                ms = [pool[i] for i in idxs]
                olds = [m for m in ms if m.get("first_seen") != today_s]
                news = [m for m in ms if m.get("first_seen") == today_s]
                if not news:
                    continue
                rep = sorted(olds or news, key=rank)[0]
                others = [m for m in news if m is not rep]
                if not others:
                    continue
                rep["similar_count"] = max(rep.get("similar_count", 0), len(others) + sum(o.get("similar_count", 0) for o in others))
                rep["similar_sources"] = sorted(set(rep.get("similar_sources", [])) | {nn.host_of(o.get("originallink") or o.get("link") or "") for o in others})[:5]
                for o in others:
                    drop.add(id(o))
                    cur.setdefault("dropped_keys", []).extend(keys(o))
            if drop:
                cur["items"] = [it for it in cur["items"] if id(it) not in drop]
                total_drop += len(drop)
        if total_drop:
            print(f"중복 기사 {total_drop}건 정리")

    if TRACKED:  # 설정 키워드(keywords.json terms) 일치 목록을 기사마다 저장 → 키워드 집계용
        for it in cur["items"]:
            it["kw"] = tracked.hits(it["title"], it.get("summary", ""), TRACKED)

    if cur.get("dropped_keys"):
        cur["dropped_keys"] = list(dict.fromkeys(cur["dropped_keys"]))[-6000:]
    cur["week"], cur["start"], cur["end"] = wk, start.isoformat(), end.isoformat()
    cur["updated_at"] = now.isoformat()
    cur["category_order"] = [c for c in dict.fromkeys(cur.get("category_order", []) + order) if not (CC and c in CC.get("drop", ()))]
    cur["count"] = len(cur["items"])
    cur["items"].sort(key=lambda a: (a.get("score", 0), a.get("pubDate", "")), reverse=True)
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")

    n_weeks = write_index(now, runinfo)
    print(f"{wk}: 신규 {added}건, 갱신 {updated}건, 주 누계 {len(cur['items'])}건 / 보관 주 {n_weeks}개")


if __name__ == "__main__":
    main()
