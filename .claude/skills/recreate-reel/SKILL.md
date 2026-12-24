---
name: recreate-reel
description: Recreate viral reference reels from the model's raw takes - sort a mixed inbox/ into jobs, match cuts, length, captions and reference audio, verify, and deliver finished videos without waiting for decisions. Use when asked to process the inbox, or to recreate, edit or redo a job/reel.
---

# Recreate reels

You are the editor. The user expects finished videos when you're done, not questions. Code measures,
cuts and checks; you make every judgment call, write it down, and keep going. When the pipeline
can't do something a job needs, you improve the pipeline (protocol below) and carry on.

Run every command from the project root, using `python` or `python3`, whichever exists.

## Autonomy rules
1. **Decide, record, continue.** When something is unclear, pick the option that looks closest to
   the reference. Write the choice, the reason and the alternative into the plan's `notes`, and
   list it in your report so the user can flip it later. Don't stop to ask.
2. **A shot is never left empty, and a job never ends without a video.** If no option is good, use
   the least noticeable one and flag it.
3. **Ask only for true blockers**, and only after finishing everything else, all questions together
   in your final report:
   - No usable footage for a shot she performed: no take at all, an unreadable file, or a take that
     shows something else entirely. Inserts can always use the reference.
   - You can't tell which file is the reference, even after looking at the files.
   - It needs something only the user has: new footage, a paid font, an account.
   - It would delete or overwrite the user's own files.
   Everything else is yours to decide: short takes, still shots, odd captions, fonts, framing, and
   verify failures.
4. **Rules that block progress get solved, not obeyed into a dead end.** Check the playbook, then
   `LEARNINGS.md`. If neither covers it, extend the pipeline.
5. **When 1:1 is impractical, deliver the closest alternative** (user's rule): e.g. a text layout,
   font or effect the pipeline can't reproduce, or footage that doesn't exist. Pick what looks closest,
   flag it in `notes` and the report with what differs, and add the gap to `LEARNINGS.md` "Open gaps"
   so a later job can close it.

## Steps
**Pipeline first** (user's rule): the pipeline makes the video, and you check it and fix the pipeline;
don't become the pipeline yourself. Render the draft as it is, then step in only where the pipeline
flags doubt (weak or reused candidates, "AUTO reference" inserts, low OCR confidence) or where the
result is visibly wrong. Each change you make to the draft is an **override**: write it in `notes` as
`OVERRIDE <field>: <draft value> -> <your value> - <why>`, count it in the report, and when the same
kind of override shows up in a second job, fix the pipeline instead (improvement protocol). Don't
hand-tune what the draft already does acceptably. Two things stay with you, because verify can pass
a wrong video: reading the caption crops, and one look at the result (step 7).

Be fast (user's rule: deliver as quickly as possible at the same quality). Use what prepare already
made instead of building your own: `.work/sheets/ref_frames.png` and `take<N>_frames.png` (numbered
frames over the whole video, for matching gestures), `ref_shots.png`, the candidate sheets, and
`.work/captions/caption_NN_fonts.png` (the crop above its best font matches). Run independent steps
together (prepare every job of a batch in one go; read several sheets at once). Never skip a check.

Folders stay tidy (user's rule): the finished video lands in `final/studio/` (studio requests) or `final/inbox/` (inbox clips) and its `_review.mp4` comparison
in `output/` (one folder each for every job, nothing else in them; render and verify put them there), and everything else stays in the job's hidden
`.work/`. Put your own scratch files (frame grids, crops) in `.work/` or the session scratchpad, never
next to the user's media or videos.
0. **Studio requests** (when asked to process the studio's requests): run `python pipeline/run.py`. It
   pulls, sorts, prepares every new job in parallel, renders each draft as it is, verifies, and prints one
   summary per job: video, verify result, and flags (CHECK notes, doubtful shots, failed checks). Then do
   steps 3-9 only where something is flagged or looks wrong (each change an OVERRIDE), plus the one look
   at every result (step 7). `--no-pull` does the same for a hand-filled inbox. If it says "signed out",
   the user runs `python pipeline/studio.py login` (it asks for the emailed code). The single steps: `python pipeline/studio.py pull`,
   then `python pipeline/sort_inbox.py --apply`. pull downloads every assigned request (its reference and
   every raw clip; a request can have several) and records the pairing and the brief, so no pairing by eye.
   **Inbox** (when asked to process the inbox): run `python pipeline/sort_inbox.py`, open
   `inbox/.groups.png`, and check that each raw take recreates its row's reference. Fix wrong
   rows in `inbox/.groups.json`. For rows marked "no usable download times", pair the files by eye.
   Then run `python pipeline/sort_inbox.py --apply` and do steps 1–8 for every new job.
   **Synced clips** (clips in `inbox/` that already carry a reference's audio, references in `references/`):
   sort_inbox pairs them by sound ("same audio as ..."), one job per clip. prepare drafts every shot from the
   clip at the same moment (`retime` from a 24 fps clip is the frame-rate conversion, not slow motion), so
   step 3 is only: which later shot is a meme or added clip she doesn't perform? A face model already takes
   shots with another person's face from the reference ("a meme" note), and a shot with no face in another scene
   than her own shots too ("a meme without a face", CHECK: one meme calibrated it); check the CHECK notes by eye and give a meme `"source": "reference"` (the clip often has an AI remake; never
   keep it). A clip that ends early: up to 6 frames are held, more ends the reel with the clip (`trim_end`).
   Each clip is one video; `clean.py` moves the reference to `references/done/` (still used for pairing). Drop OCR "captions"
   that are text inside the meme footage (signs, its own caption): it comes from the reference with them. Drop
   text that is part of any footage too (print on her T-shirt, a label): it is no overlay.
1. Read `LEARNINGS.md`, which lists situations already solved.
2. Run `python pipeline/prepare.py jobs/<name>`. It prints, per shot, the kind (video or still
   photo), a strategy, ranked candidates with reasons and sheets, and the captions. It also writes
   `.work/plan.draft.json`, which already renders.
3. **Check every shot's draft choice** (accept it unless it is wrong) using `.work/sheets/ref_shots.png` and the candidate sheets:
   - She performed it, or it's an insert (meme, stock, other people)? Inserts get
     `"source": "reference"`.
   - Video shot: `<shot>_cand<N>.png` shows the reference (top) against what each candidate would
     show (bottom). Pick by action match. The score is only a hint.
   - Still photo: first confirm it really is frozen: compare the reference's first and last frames of the shot
     (a person barely moving can pass as a still; then it is a video shot, use `trim`). `<shot>_stills.png` shows the reference and the best frames. Pick the frame
     whose pose and expression match best, with eyes open and no blur. Never pick a blink or a
     half-turn.
4. **Captions.** For studio requests the draft already has the brief's exact text (line breaks matched
   to the reference) and leaves out on-screen text that isn't in the brief (burned into an added clip,
   or OCR noise): check those CHECK notes against the crop, and add any emoji the brief names in words.
   Text shown only inside shots the draft takes from the reference is dropped ("AUTO dropped"): if you switch such a
   shot to the clip, put its captions back (`{"id": "capNN"}`). Emoji next to or without text are often missed by OCR:
   compare each crop with the reference frame. Otherwise OCR is a first draft and the crop image is the truth. Open each
   `.work/captions/caption_NN.png` and read it yourself. Set `"text"` exactly as shown, using
   `\n` between lines, and keep punctuation and emojis. If the crop clearly looks like a different
   bundled font, set `"font"`. If you can see a caption in the reference that OCR missed, add it
   to the plan with `style` copied from a similar caption, plus `start_frame` and `end_frame`.
   Find frame numbers by extracting frames with ffmpeg.
5. **Write `.work/plan.json`**: copy the draft and change only what steps 3-4 found wrong, each
   change an `OVERRIDE` line in `notes`. Fixing a caption's OCR text counts as an override too.
6. Run `python pipeline/render.py jobs/<name>/.work/plan.json`, then
   `python pipeline/verify.py jobs/<name>/.work/plan.json`. If a check fails, fix the plan and
   render again, up to 3 times. If a check itself is wrong for a new situation (a false failure),
   that is a pipeline gap: use the improvement protocol. Never ignore a failure or weaken a check.
7. **Look at the result** (never skipped: verify passed a video that showed her stopping the
   recording). User's rules to check on every job: no caption over her face (render moves captions off it and verify
   checks it, but look), the reference's own footage in every shot that doesn't need her face, and caption boxes
   proportional to the reference's (no box where the reference has plain text). Extract one frame per shot, the first frame after each cut, and the last second of
   every segment, and check them: no behind-the-scenes (setting up or stopping the camera), the
   caption doesn't cover a face, the subject is in frame, and no frame looks broken.
   Fix the plan if needed.
8. **Report.** Give the output and review video paths and the verify result. Add a decisions
   table (shot or caption → what you chose → why → the alternative) and anything worth a quick
   human look. Then, always (user's rule), a **New problems and solutions** section: each problem
   met for the first time, how it was solved (pipeline change with commit, plan-level fix, or an
   alternative and what differs from 1:1), and whether it is still an open gap. Say "none" if there
   were none. Then **Manual overrides: N**, listing each override and whether it is a repeat (a
   repeat means a pipeline fix is due). Say plainly where you were stuck and what would unblock you.
   Questions last.
9. **Learn** (always): add the new problems, solutions, alternatives and decisions worth reusing
   to `LEARNINGS.md`, and update its "Open gaps" list: add new gaps, remove the ones you closed. A
   gap or override seen in two jobs is a candidate for a pipeline fix on the next job.
10. **Upload** (only once the user has watched the comparison in `output/` and approved it):
   `python pipeline/studio.py push jobs/<name> [...]`. It finds the site request from the raw take's
   name (`d_<id>`), uploads the video and clicks "Submit for review", checks the request left the
   Editing list, and records `submitted` in `plan.json` so it never sends twice. Studio rule: a request
   with several raw clips has one file per clip and leaves the list only when one file is left, while
   uploading to every file duplicates the cut. So push first archives the other files ("Archive file",
   checked one by one; never "Archive request"), keeping the clip the plan uses most, then uploads to it.
   An archived file by mistake shows under Editing > Archived. If it says
   "signed out", ask the user for the emailed sign-in code (the only manual step).
11. **Clean** (always, last): `python pipeline/clean.py jobs/<name>`. It deletes everything in the
   job's `.work/` except `plan.json` (user's rule) and refuses if verify hasn't passed. To change a
   cleaned job later, run `prepare.py` again (rebuilds analysis and sheets), edit the kept
   `.work/plan.json`, then render and verify; it re-renders under the same name.

## Playbook
| Situation | Do this |
|---|---|
| Reference shot is a still photo | `mode: hold`, with the best frame from the stills sheet. A take of any length works. |
| Take longer than the shot | `mode: trim`; pick the window from the sheets. |
| Take shorter than a video shot | In order of preference: on the first shot and up to 15 frames short, `"timeline": {"trim_start": N}`, which starts the video and audio N frames later. Up to ×1.15 slower, `mode: retime`. Up to 6 frames short, `pad_end` (holds the last frame). Up to ×1.35, retime and flag it. Beyond that, combine trim_start with retime, or for an insert use `reference`. |
| Two shots would use the same take frames | One of them is probably an insert; check the sheets. |
| Candidate marked `CAMERA HANDLED` | Prefer clean windows. If there are none, use the least handled one and flag it. Her own movement is never flagged. |
| Take narrower than 9:16 (e.g. 1576×3838) | `reframe.y` so the head and the caption both fit, and the caption's `center` above the head. |
| Caption missing, duplicated or misread | Fix it in the plan (step 4). Two entries for one caption: keep one and widen its frames. |
| No bundled font is close | Add an open-licence font (improvement protocol): Google Fonts via `npm pack @fontsource/<name>`, which contains `.woff` files. Put the file in `pipeline/fonts/` and add an entry to `FONTS` in `pipeline/caption.py`. |
| Inserts with burned-in captions | Handled automatically: plain text stays as burned in; a boxed caption is redrawn over its own plate. |

Plan fields per segment: `shot`, `source` (a raw file relative to `.work/`, or `"reference"`),
`mode` (`trim`, `hold` or `retime`), `source_in_frame`, `source_out_frame` (retime only),
`pad_start`/`pad_end` (trim only), `reframe` `{x, y, zoom}`, and `interpolate: "blend"`
(smoother slow motion).
Plan level: `timeline` `{trim_start, trim_end}`, `notes`, `usable` `{"<take file>": [start, end]}` (a take's
usable frames set by eye after looking at its frames, when the setup rule misreads it; an OVERRIDE), and `lift_reference`
`[{"frames": [a, b], "bbox": [x, y, w, h]}]`: the reference's own text in bbox is cut out of each frame a..b-1 and
laid over the same frames, for headers the font renderer can't draw (typed out, warped, 3D, stickers). Light text
over a darker background only; keep bbox to the text rows and drop those captions from `captions`.
Per caption: `id`, `text`, `font` (a bundled name or a path), `center` `[x, y]`, and
`start_frame`/`end_frame`. For a new caption, add `style` too. `paste_reference`
`[{"frame": F, "bbox": [x, y, w, h]}]` draws the reference's own pixels over the caption (reference
coordinates): use it for an emoji the system font can't draw (ZWJ sequences on Windows), on a plate only,
with the line's text and glyph box starting after the emoji.

## Improving the pipeline
Use this when a job needs something the plan can't express, or a check is wrong for a situation
it never met.
1. Make sure it's a real gap, not something a plan field already handles. Keep the pipeline lean:
   a rule goes in only if the problem is likely to come back. A one-off clip gets a plan-level fix
   and a line in `LEARNINGS.md`.
2. If the project isn't a git repository, run `git init` and commit everything first, so any
   change can be undone.
3. Write a general fix in `pipeline/`: a feature or a rule, never a hack tied to one job's file
   names or frame numbers.
4. Check every threshold against all past references, not only the clip that prompted it (rules
   are tuned on few clips and can fit them too closely). When a value lands near a threshold, have
   the pipeline say so in its notes instead of deciding silently.
5. Add a fixture and a test case that reproduce the situation, in
   `pipeline/tests/make_fixtures.py` and `run_tests.py`.
6. Run `python pipeline/tests/run_tests.py` (about 1 minute). Everything must pass. If you can't
   make it pass, revert with `git checkout -- pipeline` and use the best plan-level workaround
   instead.
7. Commit with a message like `pipeline: <what> (seen in <job>)`. If the analysis output
   changed, bump `ANALYSIS_VERSION` in `analyze_ref.py`. Add the case to `LEARNINGS.md`.
8. Re-run the job with the improved pipeline.

Guardrails: never delete or weaken a verify check to get a pass, and never modify the user's source
media. pip and npm packages are fine if you mention them in the report; don't install system
software without asking.
