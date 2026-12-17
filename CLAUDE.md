# Reel studio

Recreates viral reference reels from the model's raw takes.

- `inbox/`: references and raw takes from many jobs, mixed together, with whatever file names they
  came with.
- `jobs/<name>/`: one folder per video, created by `pipeline/sort_inbox.py --apply`. It shows only
  the reference and raw takes: every working file (plan, sheets, JSON, caption images) goes in its
  hidden `jobs/<name>/.work/`, which `pipeline/clean.py` empties down to `plan.json` once the job is
  delivered.
- `output/`: every job's finished video and its `_review.mp4` comparison, all in this one folder and
  nothing else (user's rule). Never leave working files in `jobs/<name>/`, `inbox/` or `output/`.
- `pipeline/`: the scripts. `pipeline/tests/run_tests.py` is the regression suite.
- `LEARNINGS.md`: situations already solved. Read it before a job and add to it after.

To process the inbox or recreate a reel, follow `.claude/skills/recreate-reel/SKILL.md`.

Work autonomously. The user expects finished videos, not questions. Make the judgment calls,
record them in the plan notes and the report, and only ask about true blockers, as defined in the
skill, at the end. When the pipeline can't handle a situation, improve it following the skill's
protocol (tests must pass, changes committed, `LEARNINGS.md` updated) and carry on.
