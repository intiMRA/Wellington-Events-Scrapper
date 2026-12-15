#!/bin/zsh
# One SAGA curation cycle: search the labelled pool for the training subset the production model
# (classification.TextClassifier.fit_model) learns best from, warm-started from the subsets already
# deployed so the cycle can only move forward. 30 generations; each scores three subsets with the
# production model (~5 s each), so the surrogate's cross-validation is what the time goes on.
#
#   caffeinate -i -m ./run_saga.sh 2>&1 | tee saga_$(date +%d%b).log
#
# WARM-START (anchor + forced finalist + gen-0 injection) — the subsets protected against regression:
#   ga_output        = the deployed curation
#   ga_output_backup = the one deploy rotated out
# Each is mapped onto the current pool by description; the pool supplies the label, so rows relabelled
# since the file was written stay in. A file holding stale holdout rows is harmless here —
# build_prev_masks drops anything not in the pool. It is NOT harmless for eval_subset.py, which stops
# on such a file; re-filter before any eval.
#
# The FIRST warm-start source is the deployed curation and alone sets the recall floors. SEED-ONLY sources
# get gen-0 injection ONLY: they are not anchors and not forced finalists. Use SAGA_SEED_ONLY_FROM for
# subsets you want the search to explore FROM rather than ones you are protecting.
#
# GEN=30 IS DELIBERATE — do not cut it to save wall-clock. Across three cycles the winning generation was
# 0, then 23, then none at all. The arrival time of a winner is not predictable from the run so far.
#
# DEPLOY is gated on `replaced`: if the champion is a prev_* subset the run prints ROLLBACK CANDIDATE and
# writes nothing, because rotating a backup into place is a rollback and that is a human decision.
#
# AFTER THE RUN: the champion has to be ahead on the pool folds and not behind on the validation split, so most
# runs keep the deployed curation. Its end-of-run TEST= is the number no part of the run has seen; compare subsets with eval_subset.py (seconds each).
cd "$(dirname "$0")"
export PYTHONPATH=$PWD RICH_FEATURES=0
export SAGA_POP=${SAGA_POP:-40} SAGA_GEN=${SAGA_GEN:-30}
export SAGA_WARMSTART_FROM=${SAGA_WARMSTART_FROM:-ga_output,ga_output_backup}
export SAGA_DEPLOY=${SAGA_DEPLOY:-1}   # gated on `replaced`: a prev_* champion writes nothing; SAGA_DEPLOY=0 to decide by hand
# A dead run leaves data/training/saga_state.pkl; SAGA_RESUME=1 continues it from its last finished generation.
# Without it, run_saga.py refuses to start while that file exists rather than overwrite it.
export SAGA_RESUME=${SAGA_RESUME:-0}
# Seconds allowed for the whole run. A generation costs at most ~25 min of surrogate scoring on a busy machine
# plus under a minute of model scoring, so 30 generations fit in ~13 h; 24 h leaves about twice that.
saga_timeout=${SAGA_TIMEOUT:-86400}
echo "=== SAGA start $(date '+%d/%m %H:%M') ==="
# The run is several processes (run_saga.py plus its surrogate-scoring workers), so stopping it must stop all of
# them: a worker left behind keeps scoring for up to its idle hour and a second run would share its files. perl
# starts the run in a process group of its own and kills that whole group on the time limit (status 142), on
# INT/TERM/HUP (Ctrl-C, launchctl bootout; status 128+signal) and after a normal exit (stragglers of a crash).
perl -MPOSIX -e '
  my $limit = shift;
  my $pid = fork() // die "fork: $!";
  if ($pid == 0) { setpgrp(0, 0); exec(@ARGV) or die "exec: $!" }
  for my $name (qw(INT TERM HUP)) {
    my $num = POSIX->can("SIG$name")->();
    # TERM whatever arrived: a background job of a non-interactive shell ignores INT, so INT would stop nothing.
    $SIG{$name} = sub { kill("TERM", -$pid); waitpid($pid, 0); kill("KILL", -$pid); exit 128 + $num };
  }
  $SIG{ALRM} = sub { kill("KILL", -$pid); waitpid($pid, 0); exit 142 };
  alarm $limit;
  waitpid($pid, 0);
  my $status = $?;
  kill("KILL", -$pid);
  exit($status & 127 ? 128 + ($status & 127) : $status >> 8);
' $saga_timeout .venv/bin/python -u run_saga.py &
runner=$!
# A stop request aimed at this script (launchctl bootout signals the job, not the run's own group) is passed on
# to the runner, which stops the whole run. Waiting again until the runner is gone keeps its exit status.
trap 'kill -TERM $runner 2>/dev/null' INT TERM HUP
wait $runner
saga_status=$?
while kill -0 $runner 2>/dev/null; do
  wait $runner
  saga_status=$?
done
if (( saga_status == 142 )); then
  echo "=== SAGA TIMED OUT after ${saga_timeout}s $(date '+%d/%m %H:%M'); the last [saga] line above is where it was ==="
  exit 1
elif (( saga_status != 0 )); then
  echo "=== SAGA FAILED (exit $saga_status) $(date '+%d/%m %H:%M') ==="
  exit $saga_status
fi
echo "=== SAGA end $(date '+%d/%m %H:%M') ==="
