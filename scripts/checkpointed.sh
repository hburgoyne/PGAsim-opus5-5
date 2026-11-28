#!/usr/bin/env bash
# Run a long, resumable command and commit + push data/ every N minutes while it runs, so an
# interrupted cloud session loses at most N minutes of work. All fetchers in this repo resume from
# their cache, so after an interruption just run the same command again.
#
# usage: scripts/checkpointed.sh <minutes> <command...>
#   e.g. scripts/checkpointed.sh 10 python3 -m scripts.fetch_kalshi candles 60 winner
set -u
every=${1:?minutes}; shift
cd "$(dirname "$0")/.."
log="data/tmp_checkpointed.log"
"$@" >>"$log" 2>&1 &
pid=$!

checkpoint() {
  git add data/ >/dev/null 2>&1
  if ! git diff --cached --quiet; then
    git commit -qm "Checkpoint data: $*" -m "Automatic checkpoint from scripts/checkpointed.sh" \
      && for i in 1 2 3 4; do git push -q && break; sleep $((2 ** i)); done
  fi
}

while kill -0 "$pid" 2>/dev/null; do
  for _ in $(seq $((every * 6))); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 10
  done
  checkpoint "$@"
done
wait "$pid"; status=$?
checkpoint "$@"
echo "finished with status $status" >>"$log"
exit $status
