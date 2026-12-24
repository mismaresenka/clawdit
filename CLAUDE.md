# Reel studio

Recreates viral reference reels from the model's raw takes.

- `inbox/`: references and raw takes from many jobs, mixed together, with whatever file names they
  came with.
- `references/`: references the user supplies for synced clips (raw clips already cut to the
  reference's audio, needing only captions and memes). `sort_inbox.py` pairs each inbox clip with one by
  sound, one job per clip; the reference is copied, never moved out.
- `jobs/<name>/`: one folder per video, created by `pipeline/sort_inbox.py --apply`. It shows only
  the reference and raw takes: every working file (plan, sheets, JSON, caption images) goes in its
  hidden `jobs/<name>/.work/`, which `pipeline/clean.py` empties down to `plan.json` once the job is
  delivered.
- `final/`: every job's finished video and nothing else, in `final/studio/` (requests pulled from the studio) and
  `final/inbox/` (clips given directly in the inbox); `output/`: every job's `_review.mp4` comparison
  (reference and video side by side) and nothing else (user's rule, 2026-12-24). Never leave working files in
  `jobs/<name>/`, `inbox/`, `final/` or `output/`.
- `pipeline/`: the scripts. `pipeline/tests/run_tests.py` is the regression suite.
- `pipeline/run.py`: requests (or the inbox) to verified videos in one command, with a summary of what to
  look at. `pipeline/studio.py login` signs in again with the emailed code when the session expires.
- Studio site (studio.elevatedlife.management): `pipeline/studio.py pull` downloads the assigned requests
  as jobs (with the brief's exact captions); `pipeline/studio.py push` uploads approved videos. A request
  with several raw clips must have its extra files archived first, leaving one, before the upload
  (studio limitation; push does it).
  (the user approves by watching the comparisons in `output/`; never upload before that). Sign-in lives in the browser
  profile `~/.cache/clawdit-playwright-profile`, outside the repo; its links carry a session token,
  so never log or commit them.
- `LEARNINGS.md`: situations already solved. Read it before a job and add to it after.

To process the inbox or recreate a reel, follow `.claude/skills/recreate-reel/SKILL.md`.

Work autonomously. The user expects finished videos, not questions. Make the judgment calls,
record them in the plan notes and the report, and only ask about true blockers, as defined in the
skill, at the end. When the pipeline can't handle a situation, improve it following the skill's
protocol (tests must pass, changes committed, `LEARNINGS.md` updated) and carry on.

## How the user wants this to evolve (standing rules)
- The pipeline is not perfect and the user can't foresee every problem a clip will bring. Every new
  reference is a chance to improve it: when something goes wrong, fix it in the pipeline (general fix +
  test) rather than only patching the plan, unless a plan-level fix is clearly enough.
- When a 1:1 copy is impractical (an unusual text layout, an effect the pipeline can't draw, footage
  that doesn't exist), deliver the closest alternative instead of stalling, and say exactly what differs
  and what would make it exact.
- After every output, report the new problems met and how each was solved (or approximated), and
  any decision worth revisiting. Say plainly when you were stuck and what would unblock you.
- Speed is a main goal: deliver as fast as possible at the same quality. Prefer shortcuts that keep
  the result identical (parallel work, reuse, skipping repeated work) and make the pipeline produce what
  you would otherwise build by hand (grids, comparison sheets). Note in the report anything that was
  slow and how it could be faster; never trade a check or the output's quality for speed.
- Pipeline first: the pipeline makes the video; the agent checks it and improves the pipeline, without
  replacing it by hand work. Accept the draft unless it is wrong. Log every change to it as an
  `OVERRIDE` in the plan notes and report the count per job; an override that repeats becomes a
  pipeline fix. Keep the pipeline lean: add rules for problems likely to recur, check thresholds
  against every past reference, and flag uncertainty instead of deciding silently. Reading the
  caption crops and one look at the result stay with the agent, because verify can pass a wrong video.
- Keep the knowledge cumulative: every new problem, solution, alternative and open gap goes into
  `LEARNINGS.md`, so later jobs start from what earlier ones learned.
