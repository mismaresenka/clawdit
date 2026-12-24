# Reel studio

Recreates viral reference reels from the model's raw takes. The output matches the reference's
cuts, length, on-screen captions and original audio, and every render is checked automatically.
Claude Code runs it end to end, makes the editing decisions itself, and improves the pipeline when
it meets a situation the pipeline can't handle yet.

## One-time setup
1. Install FFmpeg and Tesseract:
   - macOS: `brew install ffmpeg tesseract`
   - Windows: `winget install Gyan.FFmpeg`, plus the Tesseract installer from UB Mannheim (found
     automatically in its default folder).
   - Linux: `sudo apt install ffmpeg tesseract-ocr`
2. Run `pip install -r requirements.txt`, then `python -m playwright install chromium` (for the studio site)
3. Set your browser's download folder to `reel-studio/inbox`, or move files there; don't copy.
4. Optional but recommended: run `git init && git add -A && git commit -m baseline`, so every
   pipeline improvement Claude makes can be undone.
5. Check the install: `python pipeline/tests/run_tests.py` should end with all tests passed.

## Daily use
Download references and raw clips into `inbox/` without renaming them, then tell Claude Code
`process the inbox`. Every job's results land in two folders, one for all jobs: `final/studio/` or `final/inbox/<captions>.mp4`
(the finished video, named after its caption texts, e.g. `Soon I’ll finally wear a white dress.mp4`; set
`output.path` in the plan to choose a name), and `output/<captions>_review.mp4` (reference and video side
by side, for checking), and nothing else. Working files (plans, sheets, JSON) stay out of sight in each job's
hidden `.work/` folder, and once a job is delivered only its `plan.json` (a few KB, every decision)
is kept there, so the job can still be redone or tweaked. The report lists every decision it
made and how to change it.

**Synced clips** (already cut to the reference's audio, only captions and memes missing): put the
references in `references/` and the clips in `inbox/`. Each clip is paired with its reference by
sound and becomes its own job; `references/` keeps its files.

## What it handles
- **Pairing:** references and raw takes paired by download page and time, with a visual check;
  synced clips paired with a file in `references/` by their audio.
- **Shots:** each shot is matched to the stretch of the take that follows it.
- **Still-photo shots:** the best single frame is held. It must be sharp, with eyes open, no
  blur, and the face in frame.
- **Short takes:** the timeline start is trimmed, the take is slowed down, or its last frame is
  held, whichever is least noticeable.
- **Inserts and memes:** the reference's own frames are reused, burned-in captions included.
- **Captions:** single or multi-line, boxed or plain, with outlines and shadows. The font is
  matched automatically against 21 bundled open-licence fonts.
- **Framing:** narrow takes are reframed, and captions stay clear of Instagram's header.
- **Checks:** frame-exact length, the reference audio, each shot's source frames, cuts and caption
  timing.

## When something new comes up
Claude follows the improvement protocol in `.claude/skills/recreate-reel/SKILL.md`:
1. Write a general fix.
2. Add a test that reproduces the situation.
3. Run the whole suite, which must pass.
4. Commit, and note it in `LEARNINGS.md`.
5. Finish the job.

It asks you only about true blockers (no usable footage, a file it can't identify, or something
only you can provide), at the end, after delivering everything else.

## Running it by hand
```
python pipeline/sort_inbox.py [--apply]          # group the inbox into jobs
python pipeline/prepare.py jobs/<job>            # analyze, choose fills, write .work/plan.draft.json
python pipeline/render.py jobs/<job>/.work/plan.json
python pipeline/verify.py jobs/<job>/.work/plan.json
python pipeline/clean.py jobs/<job>              # after delivery: keep only .work/plan.json
python pipeline/tests/run_tests.py               # regression suite (deletes its results when all pass)
```

Fonts: SIL Open Font License (`pipeline/fonts/licenses/`). Face model: OpenCV YuNet, MIT
(`pipeline/models/`). Caption reader and text detector: PP-OCRv6 medium rec + small det (PaddlePaddle,
Apache-2.0), downloaded into `pipeline/models/` on first use (87 MB, checksum-verified; run by OpenCV DNN, tested with opencv-python 5.1;
without it captions are read by Tesseract alone).
