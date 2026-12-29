#!/usr/bin/env bash
# 수집 결과를 커밋하고 올린다. 그 사이 main 이 바뀌었으면 JSON 을 줄 단위로 병합하지 않고(반드시 충돌함),
# 최신 main 위에 이번 수집분을 다시 누적(archive.py)해서 올린다.
# main() 으로 감싼 이유: 도중에 git reset 으로 이 파일이 바뀌어도 이미 읽은 내용으로 끝까지 실행되도록.
set -euo pipefail

main() {
  local raw=(data/news.json data/global_news.json data/gov_news.json data/press_news.json)
  local tmp f i
  tmp=$(mktemp -d)
  git config user.name "github-actions"
  git config user.email "actions@users.noreply.github.com"

  # 이번 실행에서 실제로 새로 받은 파일만 따로 보관(수집에 실패한 파일로 남의 새 결과를 덮지 않도록)
  for f in "${raw[@]}"; do
    if [ -f "$f" ] && [ -n "$(git status --porcelain -- "$f")" ]; then cp "$f" "$tmp/"; fi
  done

  for i in 1 2 3 4 5 6; do
    git add data
    if git diff --staged --quiet; then echo "변경 사항 없음 - 커밋 생략"; return 0; fi
    git commit -q -m "chore: update news data"
    if git push origin HEAD:main; then echo "푸시 완료 (시도 $i)"; return 0; fi
    echo "main 이 먼저 바뀌었습니다 - 최신 상태에 다시 누적합니다 ($i)"
    sleep $((i * ${PUSH_WAIT:-5}))
    git fetch -q origin main
    git reset -q --hard origin/main
    for f in "$tmp"/*.json; do [ -e "$f" ] && cp "$f" data/; done
    python archive.py
    python monthly.py
  done
  echo "푸시 실패"; return 1
}
main "$@"; exit
