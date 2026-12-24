# Learnings

Situations met on real jobs and how they were solved. Read this before each job, and add an entry
whenever something new comes up. Newest at the bottom.

Format: **situation**: what was done. *(pipeline change, if any)*

## Open gaps
What the pipeline still can't do on its own, and the current workaround. Update after every job:
add new gaps, delete closed ones. A gap seen in two or more jobs is next in line for a pipeline fix.

- **OCR garbles outlined captions**: no longer matters for studio requests (the brief gives the exact
  text). Still matters for references without a brief: read the crop and set `text`.
- **Emoji named only in words in the brief** ("and a face-palm emoji"): the draft flags it; add the emoji
  by hand from the crop.
- **Draft picks a window that misses the reference's opening action** (job 6bbeed: started with her
  already in the doorway; the reference opens on the closed door). Overridden by hand, first time.
  Fix idea if it repeats: when the reference opens without her face, start the first shot's window at
  the take's earliest usable frame.
- **Draft calls a performed shot an "insert"** when its take frames were already given to another shot
  (2 of 3 jobs; again in d4db56). Partly fixed: shots of half a second or less right after a shot drafted
  from a take now continue that take *(prepare draft, "continues the previous shot's take")*. Still open
  for longer shots, and the first shot's window isn't moved to make room for the short ones (d4db56: 49
  drafted, 42/38 needed). Fix idea: assign windows to all performed shots together, in order.
- **Stills picker favours eyes-up frames** (seen on d191ed, which turned out not to be a still): it scores
  open, visible eyes, so a looking-down pose gets eye-roll candidates. Workaround: pick by pose from the
  take grid. Fix idea if a real still repeats it: score head pitch against the reference's.
- **OCR mismeasures one line of a multi-line caption** (cc2e84: line 2 read as 'he gave me', lost 'his
  jacket' over the dark jacket): the width-matched line breaks and the per-line placement both follow
  it. Workaround: set the text's line breaks by eye, and drop `style.lines` with a `center` so it's drawn
  as one centred block.
- **Caption missed on busy footage** (698d09: cream serif over a red hoodie, OCR found only 'going' for
  1 s, colours inverted): since 2026-12-23 the PP-OCRv6 detector finds the whole 2-line caption with the
  right words and timing. Its colour still comes out black: plain text is only ever white or black
  (`analyze_ref.line_from_event`), so cream needs its colour set by hand, measured on a reference frame.
- **Reference ends with her walking past the camera, the take with her walking up to it** (cc2e84):
  verify reads the walk-up as stopping the recording, so the cut ends as the jacket drops, without the
  2 s walk-off. Only fixed when the reference's own ending measures as a walk-up (see below).
- **Briefs whose overlay copy is a description** ('"Three short lines …: him: "…" / me: … / him: "…".
  Keep them on…"', d191ed): the parser finds no captions and the draft uses OCR. Read the crops.
- **Font auto-match picks too heavy a weight** (2 of 3 jobs): Open Sans Bold for a medium sans.
  Workaround: compare candidates side by side and set `font` with `axes` (variable weight). Fix idea:
  match weight by stroke width as a second step.
- **Emoji sequences join only with Apple's emoji font**: on Windows/Linux, 🤦‍♀️ still draws as 🤦 + a gap, and
  👨🏻‍💼 as three glyphs. On a plated caption, paste the reference's own emoji instead (`paste_reference`,
  job baley_ref_12): exact on any OS. Fix idea if it repeats: find the emoji's box from the caption layout
  automatically. Over video (no plate) it would carry the reference's background.
- **Two caption boxes that touch** (Instagram's per-line white boxes) are joined with a smooth inner curve in
  the reference; ours meet with square inner corners. Barely visible.
- **A fade can't start before its segment** (the reference's fade began in the previous shot; ours starts
  at the split). Close enough so far (0.1-0.2 s). fade_in now exists, and fades through white and to/from
  black are detected and drafted automatically.
- **Camera filters (dog ears and nose) in the reference** can't be drawn: the shot shows her own face.
- **Captions over a fade stay fully opaque** (the reference's caption fades with the picture). White
  text over a white fade hides it anyway; a dark caption would show.
- **One continuous take covering a reference cut**: the cut becomes two neighbouring take frames,
  so it reads as a soft cut. No fix needed unless the user minds.
- **Deliverable names stop at 80 characters**, cutting long captions mid-sentence. Set `output.path`
  if the name matters.

- **Raw take recorded narrower than 9:16 (1576×3838, cropped on the phone)**: a 9:16 crop keeps
  only 73% of the height. Set `reframe.y` around 0.15 so the head stays in frame, and move the
  caption above the head with `center` [0.5, 0.16].
- **The model turning and posing was flagged as "camera handling", so no candidates came back**:
  camera movement is now measured by tracking the background, separately from her movement.
  *(motion.camera_step, align.CAM_HANDLING)*
- **Plain white caption over busy, bright footage went undetected after the first second**: added
  a colour-based text finder that reads a clean text mask. *(textfind.propose_colour)*
- **OCR misreads: "|" for "I", "Pl"/"Pll" for "I'll", "a." for "a", "ts" for "is"**: fixed
  automatically where it's safe *(textfind.clean)*. Always read the caption crop yourself; OCR is
  only a draft.
- **One caption split into duplicate entries (a missed frame broke it up)**: lines are grouped
  across unread frames and merged by place and time. *(analyze_ref events/merge)*
- **Two-line caption ("Soon I'll finally / wear a white dress") read as one garbled line**: lines
  are now grouped into caption blocks, rendered line by line in their reference positions.
  *(analyze_ref.group_blocks, caption.render)*
- **Caption fonts: condensed sans, geometric bold, heavy outlined serif**: the font is matched
  automatically against the bundled set. The outline is detected and drawn; serif fonts were
  added. *(caption.FONTS, outline detection)*
- **Reference shot is a still photo, and the raw take is a short video (3 frames shorter than the
  shot)**: hold the best single frame. Its length doesn't matter. *(shot kind "still", frames.py,
  mode hold)*
- **Raw take shorter than a video shot**: trim the timeline start (first shot, up to 15 frames),
  retime, or pad. prepare recommends one. *(align.short_take_options, render/verify modes,
  timeline)*
- **Meme insert carries the reference's burned-in caption**: since 2026-12-24 the draft drops text shown
  only inside reference shots (the frames bring it). Kept in a plan by hand, plain text is left as burned in
  and a boxed caption is redrawn exactly over its own plate. The insert's frames are verified against
  the reference.
- **Fast-changing footage (flashing, noise, strobe) produced false cuts on every frame**: a cut
  must now stand out from the frames around it. *(analyze_ref cuts, verify cut check)*
- **FFmpeg crashed on text drawing on Windows (missing fontconfig file)**: the pipeline never uses
  ffmpeg drawtext. Labels are drawn with OpenCV and captions with Pillow.
- **Tesseract installed but not found on Windows**: it is now found automatically in its default
  install folder. The `TESSERACT_CMD` environment variable overrides that.
- **Files copied into the inbox (rather than moved) all got the same timestamp**: the sorter
  can't pair them by time, so pair them by eye in `_groups.json`. Download straight into `inbox/`
  or move files instead.
- **Test suite couldn't import Pillow/OpenCV (installed per-user; the pipeline runs Python with
  `-I`, which ignores per-user packages)**: use a project venv: `python -m venv .venv`,
  `.venv\Scripts\python -m pip install -r requirements.txt`, and run everything with
  `.venv\Scripts\python`.
- **FFmpeg 9.x removed `-vsync` ("Unrecognized option", odd exit code 2880417800)**: replaced with
  the equivalent `-fps_mode passthrough`. *(align.py, frames.py)*
- **A caption visible for the whole clip was read only in its first and last frames (Tesseract
  5.4)**: the greyscale read returned a confident fragment ("St") and skipped the clean mask read.
  The mask read is now always tried, and the fuller reading wins. *(textfind.find_text)*
- **Curly apostrophe in a caption rendered as "Iâ€™ll" (Windows read plan.json as cp1252)**:
  every JSON file is now read as UTF-8. Verify can't catch this, because it compares the render
  against the same garbled text, so always look at the rendered caption. *(json.load encoding in
  render/verify/prepare/align/sort_inbox; test "non-ASCII caption text")*
- **Job 2026-12-11_1302_ef749b: still-photo mirror selfie + meme insert ("The white dress")**: held
  the sharpest eyes-open frame for the photo; the insert reused the reference with its own
  burned-in caption. Nothing new for the pipeline beyond the UTF-8 fix.
- **Deliverable named after its captions instead of `recreated.mp4`** (user request): with no
  `output.path` in the plan, render and verify name the file from the plan's corrected caption
  texts, joined with " - ", without emoji or characters Windows forbids, at most 80 characters.
  Falls back to "<reference name> recreated.mp4" when there are no captions (was `recreated.mp4`, which
  every caption-less job shared). *(render.output_path, prepare draft)*
- **Analysis crashed (IndexError in line_from_event) on text printed on banknotes in an insert**:
  plain paper around footage text passed as a "plate", then no plate colour was found. That case
  is now treated as plain text. *(analyze_ref.line_from_event)*
- **Caption over full-frame video, then over the black bar of a letterboxed insert, was marked
  "boxed"**: the draft would have drawn a black box over her own shot. A full-width bar on a frame
  edge with a same-coloured bar on the opposite edge is a letterbox, not a plate. A full-width
  header band (white band with black text, one edge only) is still a plate. *(analyze_ref.plate_probe;
  tests case_letterbox, band)*
- **Caption with an emoji (🗣️) would have drawn an empty box**: emoji are now drawn from the system
  emoji font (Segoe UI Emoji on Windows; `CAPTION_EMOJI_FONT` overrides) and dropped when there is
  none (symbols like ° © ™ stay in the caption font). Segoe's designs and colours differ from Apple's (its 🗣 is grey, not blue), and Segoe draws
  larger than the reference's emoji. ZWJ sequences draw as separate emoji. *(caption._runs/emoji_font)*
- **On macOS, emoji silently vanished from captions** (verify still passed): Apple Color Emoji is a
  bitmap font that loads only at 20–160 px, and caption sizes almost never hit one. The emoji font
  now loads at its largest size and each emoji is scaled to the caption's size (same for Noto, 109 px).
  *(caption.emoji_font/_draw_line; test case_letterbox "emoji font loads at any caption size")*
- **Caption text with a different number of lines than the reference ran off the image** (verify
  still passed): restacked lines got the median size, so the longest line overflowed, and a line
  break added to a one-line caption made both halves full width, so they overlapped. Restacked
  lines now use the smallest size at which every line fits both the block's width and its share of
  the block's height. Matching line counts keep the median. *(caption.render; test case_letterbox
  "restacked caption fits its block")*
- **Verify flagged a cut inside an insert copied from the reference (dark, fast footage near the
  threshold)**: a jump between two output frames that both match their reference frames is the
  reference's own change and no longer counts as unplanned. *(verify unplanned cuts)*
- **OCR split a 3-line caption into pieces, missed "me:", and read white outlined text as black**:
  replaced in the plan with one caption under the id of the piece that spans the whole reel, with an
  explicit `style` (white, outline, `lines` with measured `glyph_bbox`es). Known gap, not fixed: the
  outline's black mask can win the text colour vote. *(plan-level, job 2026-12-11_1516_194f77)*

## Setup frames at the ends of a take (2026-12-11, job 2026-12-11_1516_194f77)
Takes start with her walking away from the phone after pressing record and end with her walking up to
stop it. The camera-handling detector misses this when the phone is on a stand. The user's rule is
non-negotiable: never show these frames unless the reference itself does. `frames.usable_range` uses the
face track. Head: until the face has stayed fully inside the frame for 0.5 s. Tail: from where the face
grows past its performing size or leaves the frame, minus 0.15 s. align only offers windows inside that
range, and when the range is too short it falls back to the short-take options (retime or timeline trim).
verify fails any raw segment that uses frames outside it, so a hand-edited plan can't sneak them back.
If no faces are found there is no restriction, so check those takes by eye.
Retimed (slowed) segments: render's setpts+fps chain puts source frame j on output slot floor(j*factor)
and each output frame shows the last source frame whose slot has started. verify's "floor"/"nearest"
maps were off by one at factors like x1.26, so verify now also tries that exact "ffmpeg" map.
Job 2 is now: take frames 33-128 slowed to 79%, 16/16.

## Cut between two shots with the same colours (2026-12-17, job 2026-12-17_1417_fc0f65)
The reference jumps at frame 89 from a close framing to a wider one of the same girl in front of the
same wooden wall. The colour histogram barely moved (0.32, threshold 0.35), so the analysis saw one
shot. The picture itself jumped: mean pixel difference 36.9, against about 9 on the frames around it.
A cut now also counts when the colours change by more than 0.15 and the pixel difference is above 20
and at least 3 times its neighbours'. *(analyze_ref CUT_SOFT_HIST/CUT_SOFT_DIFF, ANALYSIS_VERSION 7;
test samepal)*
Rest of the job: the take was one continuous selfie (bright room, then she turns smiling and carries the
phone into the bedroom), so shot00 = take 18-106 and shot01 = take 107-199, back to back. The draft
put shot00 mid-take and called shot01 a reference insert because "its frames were already used": wrong
when she performs every shot; check the sheets before trusting that note. The font auto-match picked
Open Sans Bold, visibly heavier than the reference; DM Sans at weight 550 matched (a plan `font` can be a
dict with `path` and `axes`, so any weight of a variable font works). *(plan-level)*

## Tidy folders (user's rule, 2026-12-17)
The user wants to see only results: `output/` (next to `jobs/`) holds every job's deliverable and its
`_review.mp4`, nothing else; each job folder shows only the reference and raw takes, with all working
files in a hidden `jobs/<job>/.work/`; the inbox preview is `inbox/.groups.png/.json`. A caption-derived
name already taken in `output/` by another job gets ` (<job>)` added, so jobs never overwrite each other.
*(render.output_path/sidecar, verify, prepare, sort_inbox; tests "only the video and review in output/",
"a name another job took")*
Cleaning (user's rule): the last step of every job is `pipeline/clean.py jobs/<job>`, which keeps only
`.work/plan.json` and pins its `output.path` to the delivered video, so a redo (prepare, edit plan, render)
overwrites that video rather than adding a "(job)" copy. The test suite deletes `pipeline/tests/_work/`
when everything passes. *(clean.py; tests "clean: ...")*

## Flash transition into a meme (2026-12-17, job 2026-12-17_1415_852450)
The reference fades her into white over frames 90-95, holds white, and the meme (game footage) comes
out of the white. Reusing the reference for the whole shot would have shown the reference girl inside
the fade. New plan features: `"split": {"shot01": [96]}` cuts a reference shot into shot01a/shot01b, and
a segment's `"fade_out": {"frames": N, "color": [r,g,b]}` ramps its last N frames toward the colour, so
shot01a = her take fading to white and shot01b = the reference flash. verify expects the faded frames
and counts a jump inside a planned fade as planned. The same reference repeats every third frame
(frame-rate conversion); those zero differences made a quick head move look like a cut, so the cut rule
now ignores repeated frames. OCR split the 4-line caption into 3 pieces (one marked boxed): rebuilt as
one caption with the measured line boxes. *(render plan_shots/fade_factors, verify, analyze_ref.find_cuts
ANALYSIS_VERSION 8; tests case_trim/flash, "cuts: ...")*

## Emoji sequences (2026-12-17, job 2026-12-17_1416_2149cb)
The caption ends in 🤦‍♀️ (woman facepalming). Without a shaping engine it drew the generic grey 🤦 and
a gap. Multi-part emoji (ZWJ sequences, skin tones, flags) are now looked up in Apple Color Emoji by glyph
name with fontTools (u1F926.0.W, u1F44D.3, u1F3F3_u1F308, flag pairs) and drawn in one emoji's cell; other
emoji fonts (Segoe, Noto) still draw the parts separately. The 3-line caption was split by OCR (first line
misread and missing for 36 frames): rebuilt as one block. Take window chosen by gestures (finger at lip,
hand at collar for her shoulder sniff), not the top-scored candidate. *(caption._clusters/_emoji_glyph,
requirements fonttools; test "emoji: ZWJ ...")*

## Caption splitting fixed (2026-12-17, pipeline change)
All three references of 2026-12-17 had their multi-line caption split into pieces. Three causes:
1. A thick dark outline over a dark background outvoted the white letters, so lines came out "black".
   The text colour is now the one ringed by the other (2-px ring: 0.60-0.70 around the letters vs
   0.39-0.59 around the outline on real frames); when the outline matches the background exactly
   and the rings tie, the letters are the minority colour.
2. A dark shirt behind a line passed as a caption plate. A plate must hug its text (no side more than
   1.2 line-heights beyond it), unless it spans the full width (meme header bands).
3. Lines grouped only if they started and ended within 6 frames; a line OCR missed for its first
   second fell out. Lines now group when most of the shorter one's time overlaps.
*(analyze_ref.ring_of, line_from_event, group_blocks, ANALYSIS_VERSION 9; tests stack)*

## Speed (user's rule, 2026-12-17)
Analysis spent 97% of its time in Tesseract (1,125 calls for a 12 s reel, each using OpenMP threads).
OCR now runs on all cores with one thread per call: 100 s -> 16 s, output byte-identical. prepare also
makes the numbered frame grids (`sheets/ref_frames.png`, `take<N>_frames.png`, in the background while
takes are matched) and caption font sheets (`captions/caption_NN_fonts.png`) that every job needed by
hand. Cold prepare for a 12 s reel: ~2 min -> 23 s; render 5 s; verify 8 s. Next candidates if needed:
take matching (11 s: face track, motion, candidate sheets) could run per take in parallel.

## Stop attempt at the end of a take on a stand (job 2026-12-17_1416_2149cb, user feedback, pipeline change)
The user saw her reach for the phone to stop the recording at the end of the delivered video. The take
was shot on a stand: her face stays the same size and in frame, so the face rule (grows or leaves)
missed it, and the plan used take frames up to 399 while she flipped the phone at the lens from 349.
Rule now (frames.stop_burst): in the last 3 s, a burst of subject motion above 5x the take's median and
2x its 90th percentile ends the usable range where the motion first rose, minus 0.15 s. Measured: 8.7-12.4x
on this take, at most 1.7x on the two handheld takes (unchanged). When the clean part is shorter than the
shot, retime it slower (user: even if very slow); here x1.049. verify's no-setup check uses the same range.
*(frames.stop_burst, usable_range(subj=), align.take_range; tests setup)*

## Studio site upload (2026-12-17)
- Each request's raw take is named after it (`d_<id>.mov` = `/pipeline?deliverable=d_<id>`), so jobs map
  to requests with no lookup. The brief on the request page has the exact caption text ("[Text Overlay]
  Exact English audience copy: ..."), which would replace retyping captions from OCR (next: pull it).
- The file is sent only on "Submit for review". After that the request page still offers "Choose edit
  file" and "No file yet.", so it can't tell you a cut was sent: the request leaving the Editing list
  is the proof. studio.py checks that before and after, and records `submitted` in plan.json.
- The Submitted list shows times as if local time were UTC ("sent 8 hours ago" right after sending,
  from UTC+8). Ignore it.
- Lightpanda was tested as a lighter browser and rejected: the site never got past "Loading...", the
  upload peaked at 1.1 GB (Playwright sends the file over CDP) against 230-360 MB in Chromium, and its
  sign-in doesn't survive a restart.

## Five studio requests (2026-12-17, jobs 96f68e, 6bbeed, 0a45d6, 8bfcdd, b956c7; pipeline changes)
- **studio.py pull**: downloads need the browser's cookies (plain urllib gets 403; links are relative).
  A request can hold several files, one raw clip each, sharing one reference (puppy request: 2).
- **Multi-part briefs** ('Part 1: "I asked the universe "what door..."" in the middle...'): the caption
  text ends at the last quote followed by where it goes. *(studio.brief_captions)*
- **Captions split into pieces again (3 of 5 jobs)**: outlined text over changing footage read in other
  colours, rows re-read later, burned-in text of added clips. With the brief's texts, lines that are
  parts of one brief caption, stacked and on screen together, form one block; a row read twice keeps
  its widest reading; on-screen text not in the brief is left out with a CHECK note.
  *(analyze_ref.group_blocks/dedupe_rows/brief_of, prepare.brief_texts)*
- **Line breaks for the brief's text**: OCR's characters per line misled (dropped words); measured
  pixel widths alone misled (characters differ in width). Measuring candidate splits in the matched
  font against the reference's line widths got all 7 captions right. *(prepare.wrap_like)*
- **Added clips framed on black taken for her performance** ("REQUEST TO JOIN" bar, 4 clips under "the
  videos:"): shots where under 60% of the frame is picture are added clips (measured 8-31%; her shots
  97-100%). *(analyze_ref.picture_share, shot "picture")*
- **Take that opens like the reference (closed door, she walks in) was cut as setup**: when the
  reference itself opens without her face for N frames, the take may too. *(align.take_range/faces)*
- **Flash between two raw clips** (fade to white, cut at the white frame, fade from white) wasn't a cut:
  now detected, split, and drafted as fade_out + fade_in on the takes. Fade to black before an added
  clip: detected and drafted the same way. *(analyze_ref.find_flashes/fade_to_black, render fade_in)*
- **Take at 30 fps in a 29.19 fps reel drifted 2 frames, and a reference segment lost its last frame**:
  render resampled by time with fps= up front. Frames now map one to one (setpts=N/(fps*TB)), as the
  plan, analysis and verify count them; a 30 fps take plays 2.7% slower (unnoticeable, audio is the
  reference's). verify pads a short output so it reports instead of crashing.
- **clean.py keeps only plan.json**, so the brief now also lives in plan.json ("studio").
- Don't run two test suites at once: each clears tests/_work/output at start.

## Studio upload, multi-file request (2026-12-17, puppy request)
- "Archive file" acts on the open (selected) file and asks on the page, not in a browser dialog:
  "Archive 1 selected file?" with a prefilled reason, then "Confirm archive" / "Cancel". The first run
  clicked only "Archive file", so nothing was archived; push saw the count unchanged and stopped before
  uploading (as designed). Now it checks the prompt says 1 file, then confirms.
- After "Choose edit file" the site processes the video first ("Working...", "Selected file - not saved")
  before "Submit for review" appears: 30 s was too short for a 17 s video. push now waits up to 15 min.
- Reruns: push skips archiving when only one file is left, and skips jobs already submitted.

## run.py and studio.py login (2026-12-17, user request)
- `run.py` chains pull, sort, prepare (up to 4 jobs at once), the draft rendered as is, and verify, then
  prints per job: video, verify result, flags. It stops before applying a hand-filled inbox whose pairing
  isn't "high" confidence. A job counts as new while it has no .work/plan.json.
- `studio.py login` keeps the browser open while the user reads the emailed code, because the site
  wants the code in the tab that requested it. The email comes from the argument, STUDIO_EMAIL, or a prompt
  (never stored in the repo).

## Windows setup (2026-12-19, pipeline change)
- **`prepare` failed on Windows with WinError 32 on `caption_00_fonts.png.tmp.png`**: the font sheet
  deleted its temp PNG while Pillow still held it open (allowed on macOS/Linux, not on Windows).
  Read and close the image before deleting it. *(prepare.py `font_sheet`; the existing suite
  reproduces it on Windows: 6 tests failed before, 64/64 pass after)*
- Windows install: FFmpeg via winget, Tesseract in `C:\Program Files\Tesseract-OCR`,
  `pip install -r requirements.txt`, then `python -m playwright install chromium` for `studio.py`
  (not in the README's steps before).

## Five studio requests (2026-12-19, jobs d1c5c0, cc2e84, d4db56, d191ed, 698d09; pipeline changes)
- **Windows console**: `studio.py pull` crashed printing an emoji title (cp1252), and a rerun then skipped
  the requests already downloaded (raws in `inbox/` counted as pulled) without grouping them. Now:
  stdout never crashes on emoji, run.py's children print UTF-8, and only sorted jobs count as pulled.
  A title with `'` and `/` broke Playwright's regex locator: plain-string name match. *(studio.py, run.py)*
- **Words popping up one at a time under the main caption** (d1c5c0: "palm oil", "microplastics", …
  "sugar", listed in quotes in the brief's overlay section) were dropped as "not in the brief": an OCR
  caption that matches another quoted string in `[Text Overlay]` is now kept with the brief's spelling;
  noise ('WSS') still isn't. *(prepare.brief_texts)*
- **Reference insert keeps its own burned-in caption where the plan has none** (698d09: "me after
  eating" read as two entries with an OCR gap between): verify called the reference's own text an
  unplanned caption. Outside a caption's planned frames, text over reference frames is now left to the
  segment check. *(verify caption check)*
- **Slap into the lens at the end** (d4db56): the reference cuts at 6.0 and 6.13 s are motion blur from her
  hand, not new shots: the whole thing is one move, from one take. When the reference itself ends with
  her walking up to the lens, as many frames of the take's walk-up are kept *(align.take_range)*, and
  the 4-frame blur shots continue the previous shot's take *(prepare draft)*.
- **Still frame chosen by eye** (d191ed): hold frames 63/64 are near-identical (she barely moves), so the
  segment check found the neighbour best at 64; 63 passes. Pick a frame in a still stretch.
- **Added clips from the reference** (cash counting framed on black; dancing dolls) were drafted as
  `reference` automatically, as the briefs ask ("not filmed by you").
- Speed: the slow part was by-eye work the draft didn't do (5 jobs, ~25 overrides). Windows: ffmpeg
  `drawtext` has no font here, so frame numbers on ad-hoc grids don't work; use the job's sheets.
- **User feedback on the first delivery (2026-12-19):**
  - *Unwanted text at the bottom for a moment* (d1c5c0, 2.1-2.4 s): OCR read something at the bottom as
    'ey Ii', and its letters all occur in the brief's caption, so it was drawn as a second, tiny copy of
    the main caption. Now a reading that overlaps in time with a whole reading of the same brief caption
    is left out with a CHECK note (two rows of one caption, neither whole, both stay). *(prepare.brief_texts)*
  - *The Christmas reference wasn't a still photo* (d191ed): she barely moves, so frame-to-frame
    difference (95th pct 0.48) fell under STILL_DIFF 0.5 and the draft held one frame. A shot is now a
    still only if its frames also stay close to its first one (75th-percentile drift under 2.0; this shot
    drifted 6.0, a real photo ~0.1); near the threshold the draft says CHECK. *(analyze_ref STILL_DRIFT,
    analysis v14)* Lesson: a low motion number is not a photo; look at the shot before holding a frame.
  - *A caption smaller than the others* (d191ed): captions given another caption's `style` are drawn to
    that style's measured box (width and height), so a longer or 2-line text shrinks. When copying a
    style, set `glyph_bbox` to this caption's own reference size (whole block, all lines).
- **Push failed before uploading anything** (2026-12-19, all five jobs): `studio.py push` read the video
  only from `output.path`, which plans named from their captions don't set (verify and clean already
  used render's `output_path`). Now push uses `output_path` too; after clean.py the path is pinned in
  plan.json. Two-clip requests archived their extra file as expected. *(studio.job_upload)*

## Synced clips (2026-12-22, new kind of job; pipeline change)
The user now also supplies AI-made clips (`ErosMaxH3_..._000NN_.mp4`, 1152×2000, 24 fps) that already recreate a
whole reference to its own audio: only the captions and the real meme are missing. References come in a new
`references/` folder (any file names, e.g. `bailey_ref_13.mp4`); several clips can share one reference.
- **Pairing by sound**: the audio's loudness changes every 10 ms, cross-correlated. All 12 clips matched their
  reference at 0.93-1.00 (offset +0.00 s), every other pair at 0.15 or less; threshold 0.5. Each clip is its own
  job (it is a complete video), named `<date>_<reference name>`, `-2` for a second clip; the reference is copied
  so `references/` keeps it. prepare now takes the reference from what sort_inbox recorded (these names don't
  start with `ref_` and both files have audio and no camera tag, so `classify` couldn't tell).
  *(sort_inbox.group_by_audio, prepare)*
- **24 fps clip in a 30 fps reel**: frames map one to one in render, which would play the clip 25% slow and out of
  sync. The synced draft maps by time instead: `retime` of clip frames `round(t × 24)` per shot (×1.25, a
  frame-rate conversion, not slow motion). No take windows are searched and verify skips the setup-frames check
  (nobody walks to a phone in a generated clip). *(prepare.synced_draft, verify, test case_synced)*
- **The clip's own cut comes later than the reference's** (3.65 s vs 3.20 s in both baley_ref_12 clips): cutting at
  the reference's time keeps the AI remake of the meme out; the meme comes from the reference (its "Me" burned in).
- **OCR read the restaurant's wall signs in the meme as captions** (6 entries): dropped, the meme brings them.
- **Hook caption on Instagram's white per-line boxes, read as two pieces** (one "plain outlined", one "boxed"):
  rebuilt as one 2-line caption with boxes measured on a reference frame, Roboto Medium. Its emoji 👨🏻‍💼 is a ZWJ
  sequence (three glyphs on Windows): pasted from the reference frame instead (`paste_reference`), with line 1's
  text and glyph box starting at the colon so nothing pokes out.
- **Clip shorter than its reference** (00027 ends 0.78 s before ref_17; 00031, 00045, 00046 by 2-3 frames): stretching
  it to fill the shot drifts it out of sync with the audio. The draft keeps the exact time mapping, splits the shot
  where the clip ends and holds its last frame. User left the choice to me: up to 6 frames short (0.2 s) the
  last frame is held (nobody sees it); longer, `timeline.trim_end` ends the reel with the clip, audio too
  (ref_17: 23 frames, a 0.77 s held face would show). *(prepare.synced_draft HOLD_MAX; test case_synced)*
- **A held frame from a 24 fps source lasted 25% too long** (93 frames instead of 90): `tpad` spaces its clones at
  the source's frame rate, so render now sets timestamps after it (hold, and trim's pad_start/pad_end too). Earlier
  phone takes at ~30 fps hid it. *(render; test case_synced/short)*

- **Memes found by face (user asked for a face model)**: OpenCV SFace (38 MB, Apache-2.0) is downloaded on first use to
  `pipeline/models/` (git-ignored). Each later shot's faces are compared with the first shot that has one: cosine
  below 0.2 = another person, the shot comes from the reference ("a meme"); 0.2-0.363 or no face = CHECK.
  Measured: ref_12 meme -0.01, ref_14 the creator in other outfits 0.73-0.75. *(frames.face_ids/likeness,
  prepare.synced_draft; test case_synced uses baley_ref_12 when present)*
- **Two clips of one reference rendered in parallel wrote the same caption-named file** (ref_16, ref_19: one video
  corrupted, one overwritten). run.py now runs the jobs of one reference one after another (different references
  still in parallel), so the second one sees the first's name and appends " (job)". *(run.py)*
- **Fixing a caption's text renamed the video and left the old one in output/** (5 stale drafts removed by hand):
  render now deletes this job's earlier video, review and sidecars under an old name. *(render.drop_renamed; test
  "a renamed job's old video leaves output/")*
- **White captions read as black (4 of 9 references: ref_13, 15, 16, 18)**: white text with a thin dark outline or
  soft shadow over light/busy footage; the outline outvoted the letters. No black plain caption has been seen yet (all
  28 plain lines of the 9 new references and every styled one in older plans are white or cream), and black text
  over video has no pure-white pixels. Rule: a "black" vote whose
  crop has 3%+ pure white (min channel > 235) is read as white, noted CHECK; the 9 references held 5-33% pure
  white. When no outline band is found, a soft shadow (offset 2) is added. *(analyze_ref.plain_colour; test
  case_colour)*
- **Centred lines of one caption drawn up to 16 px apart** (ref_15: OCR's box for one line was off by a speck or
  a cut letter): centred, unboxed lines now share the median centre when they are within 6% of the widest line
  (a bigger offset is a deliberate stagger). *(caption.centred; test case_colour)*
- **OCR text errors keep coming in every job** (`askingISanta`, `melgetting formy`, a phantom "do you" second
  reading, split box captions). Reading the crops stays with the agent; 7 of 10 jobs needed a text fix. Misreadings
  are now mostly fixed by the PP-OCRv6 re-read (section "Caption reader" below); missed and split lines are not.
- **ref_14 header: typed out, arc-warped, 3D shadows, ornament stickers** -> lifted from the reference (user approved):
  plan-level `lift_reference` [{frames, bbox}] cuts the text out of each reference frame and overlays it at the same
  place. Mask: light letter cores (V>225, S<70, no specks) + dark outline / coloured shadow within 7 px of them +
  small compact coloured stickers. The reference's background was a plain grey ceiling (V~150), so it separated
  cleanly; keep the bbox to the text rows (a white cabinet below lifted too). Limits: letter counters are see-through,
  a letter fading in is lifted half-transparent, a light wall behind the text would lift. verify checks the lifted
  pixels are on screen (diff 15 of 28 on ref_14). *(caption.lift_mask, render, verify; tests case_trim/lift,
  "lift: cream text...")* The 15 lyric captions were timed by hand from the text band (OCR missed 2): a band-change
  detector for one-phrase-at-a-time lyrics would make that automatic.
- **Memes without a face (user asked for a scene check)**: a later shot with no face is compared with her nearest own
  shot (a face matching the creator's): colour distance (Bhattacharyya, HSV 32x32, 8 frames per shot) above 0.52 is
  another scene, so it comes from the reference (CHECK). Measured: her faceless shots 0.29 and 0.45 (ref_16: her back,
  sweater -> dress), the meme 0.58 (ref_12). Against the first shot only, her outfit change scored 0.52 (no margin),
  so the nearest own shot it is. One meme calibrates it: recheck the threshold with every new meme.
  *(frames.scene_distance, prepare.synced_draft; tests in case_synced)*
- **Emoji drawn by Segoe on Windows** (😩 ref_13, ✨ ref_20) look different from Apple's in the reference.
  `paste_reference` can copy them when it matters.
- **Slow**: 10 jobs took 6m24s in run.py; most of the remaining time was by-hand caption fixes (ref_14 alone).
- **An outline over moving footage isn't found** (ref_18: thick dark outline, but the band isn't the same across
  frames over a moving pink top), so the draft gets only the soft-shadow fallback. Outline added in the plan; if it
  repeats, measure the outline on the single best frame when the stable band is empty.
- **Redoing a cleaned job: keep `output.path`** from the cleaned plan.json when rebuilding the plan from
  plan.draft.json, or the render takes the old name for another job's and writes "<name> (job).mp4" beside it.

## Studio pull, 2026-12-22 evening: bulk requests, a revision, two-part takes
- **The site's "Open file N" buttons now carry the file code** ("Open file 1ELM-EKHEJ"): pull timed out on an exact
  name. It matches `^Open file N(?!\d)` now. *(studio.pull)*
- **"Bulk edit request"**: one Editing entry holding several videos' files (files 1-3: three takes of concept 1,
  file 4: concept 6), each file with its own reference and brief. pull groups a request's files by reference, one job
  per reference, titled by the file's [Concept]. A normal request (one reference, several takes) is unchanged.
  push opens each job's own file and archives only that job's extra takes (files 2, 3 of concept 1 went fine,
  4 -> 3 -> 2 active). Submitting a bulk file moves that file out of the bulk request into Final QA at once (the
  bulk entry splits: the other concept became its own one-file request), so it can't be opened again: the first
  push (2026-12-22 21:02) DID upload and submit the girls cut (upload_after.png: "Submitted for final review"),
  then crashed re-opening the file and never wrote plan "submitted". I then misread the site as "moved to Final QA
  with no cut" and told the user so; it was sent back ("re edit", our cut attached) and resubmitted as a
  revision. Lessons: a bulk submit is confirmed by the "Submitted for final review" notice, not by re-opening the
  file *(studio.push)*; before telling the user what happened on the site, check the job's upload_before/after.png.
  "Cut · sent 8 hours ago" on Submitted showed even for minutes-old uploads: likely the site's clock shifted by
  our UTC+8 offset, not a real age. push now records "submitted" before its after-checks.
- **pull listed "edit saved" as a request**: a file button ("Open file 1 · edit saved") passed the title filter.
  Requests are only cards showing "N files · M saved edits". *(studio.request_titles)*
- **A request sent back with "What to change"** (d4db56: "change font color"): its "original source" is then our own
  submitted cut (byte-identical), not a raw take. pull now reports "REVISION <title> -> <job>: <feedback>" and
  downloads nothing; redo the old job (prepare keeps plan.json), render, verify; push later must REPLACE the edit
  ("Replace edit file" button; plan's earlier `submitted` kept as `submitted_before`): push does it, checking the
  file's title matches and that the page still shows "What to change". Pushed fine.
  This one was the white-read-as-black caption bug fixed earlier today: re-analysis alone fixed it. *(studio.revision)*
- **Two-part brief, one take per part** (girls/guys waking up: 2 takes of part 1, 1 of part 2): the matcher gave
  part 2's only take to part 1 (score 0.75, she lies down in both) and then sent part 2 to the reference ("its
  take frames are already used ... an insert") - the original creator in her video. Fixed in the plan. If it
  repeats: assign takes across shots jointly, and never fall back to the reference for a shot a take covers.
- **Setup rule read a slow lean-in as walking up to the phone** (d_56da: face 0.10 -> 0.18 of the frame over 4 s while
  she sits up and performs; usable 0-96 instead of 0-205). Real walk-ups on 6 takes: the cut tail (end -> last face
  inside) lasted 34-57 frames; this one 123. Growth speed doesn't separate them (a real walk-up grew 1.10x per 0.5 s,
  this lean-in 1.19x). A tail cap alone (2 s) still leaves 156 < 160 frames. Plan field `usable` {take: [a, b]} sets
  a take's usable frames by eye (verify names it; an OVERRIDE). Measure more takes before changing the rule.
- **Caption on a soft dark glow** (sleeper build): the analysis found no outline/shadow. Shadow now takes `blur`
  (offset 0, blur 4 = a halo). *(caption.render)*

## Caption reader and detector: PP-OCRv6 (2026-12-22/23, from the user's ComfyUI workflow; pipeline change)
The user's tested ComfyUI workflow (PixText English AutoDetect, `ATH-MaaS/PixText` `comfyui/ocr.py`) finds words
with CRAFT (EasyOCR's detector, needs torch) and reads them with PP-OCRv6 medium (ONNX). Its image generator
(PixText-MeanFlow) rewrites text in pictures and isn't relevant. Adopted the reader, then (user asked) PP-OCRv6's own
detector instead of CRAFT:
- **How:** OpenCV DNN runs the ONNX file, so there's no new dependency. 77 MB, downloaded once into `pipeline/models/`,
  pinned to PixText's revision and SHA-256. Apache-2.0. Preprocessing is ported exactly: BGR, height 48, width
  capped at 3200 and padded to 320, (x/255-0.5)/0.5, CTC with repeats collapsed before blanks. Its dictionary is
  read without PyYAML (a 10-line parser, identical on all 18,708 entries).
- **Where:** Tesseract still finds where and when text is. `analyze_ref.line_from_event` re-reads each final caption
  line on up to 3 of its frames from the colour crop, not a mask *(textfind.reread)*.
- **Benchmark** (15 references, delivered text as truth, same boxes for both readers):
  - Line reads exact: Tesseract 84/114, PP 102/114. The ref_14 lyrics tie at 45/45.
  - Captions with the right words end to end: 17/27 → 23/27.
  - Analysis time: about +2–3 s per reel (ref_16: 44 → 46 s, run back to back; cc2e84: 81 → 81 s). ~110 ms per line read on 12 cores.
  - Fixed: askingISanta / hakeeps™, melgetting formy / da itelin, what. want, dih in along, areal, me: a book x.
- **PP's weaknesses and the rules for them:**
  - It drops spaces, even on clean bold sans: "formy" at 0.98, "me:abook", "him:"what". So `respace` adds
    Tesseract's space wherever the two readings line up character for character, with quote shapes treated as equal.
    On 115 line reads it added 4 right spaces and no wrong one.
  - It reads curly quotes as straight. So with the same letters and no more spaces, Tesseract's text is kept. When
    PP's text wins it gets phone-style curly quotes *(textfind.smart)*.
  - PP reads under 0.9 confidence are ignored, and so are reads with non-Latin letters. The model also knows
    Chinese and Japanese; none showed up in 64 captions, but a read like "我的" would otherwise replace Tesseract's
    text.
  - If the model can't be downloaded or loaded (offline, failed checksum, an OpenCV too old for the file), it warns
    once and the captions stay Tesseract's *(textfind.pp_model)*. The first run downloads it in about 12 s.
  - It reads what is on screen: cc2e84's reference really says "istead" (the brief says "instead").
- **Detector added (user asked, 2026-12-23):** PaddlePaddle's `PP-OCRv6_small_det_onnx` (Apache-2.0, 10 MB,
  revision 28fe5895, SHA-256 pinned) runs every 15th frame (`DET_EVERY`, twice a second) at 640 px long side:
  0.05 s a frame. It found the same lines as the medium model (62 MB) at full size, which takes 0.97 s.
  DB post-processing uses the model's settings: probability 0.2, box score 0.45, unclip 1.4, ImageNet mean/std
  on BGR.
  - **What it adds:** a box no Tesseract line spans (60% of its width and half its height) is read by PP-OCR
    and added as a hit (`reader="pp"`) *(textfind.det_hits)*. Half the box's own height, not the shorter
    box's: ref_14's tall curved header line overlaps "favorite holiday?" by a third of its height and was
    taken as read.
  - **Fixed:** 698d09's cream serif over the red hoodie (one 2-line caption now) and d191ed's first line.
    Captions with the right words: 23/27 → 25/27. The two left are cc2e84 (the reference's own "istead") and
    ref_12's hook (its two boxed lines come out as two captions, a grouping gap).
  - **Rules it needed:**
    - A line seen only by the detector must be seen twice, must keep its letters still across its frames (an
      overlay does, signs in a panning shot and T-shirt print don't), and be at least 16 px tall.
    - Boxes touching the frame's edge are skipped (cut-off signs: "VELCOM", "or peop").
    - A line inside a wider one at the same time that reads as a piece of it is dropped
      *(analyze_ref.drop_fragments)*.
    - A line's text prefers a fuller reading that contains the voted one and is seen 3+ times. The detector's
      sightings bridged cc2e84's line 2 into one event over the whole clip, and Tesseract's confident fragment
      "his jacket" then won the vote over "he gave me his jacket".
    - Lines whose glyph boxes touch by up to 15% of a line's height still stack into one block.
  - **Still comes through** (text that really is on screen; the agent drops it, as the skill says):
    - 5 more sign fragments in ref_12's restaurant meme (6 were there before);
    - 0.6 s of 56a63d's T-shirt print ("noun) / weird h").
  - **Time** (profiled, per reel): the detector adds 3.5 s (ref_16) to 10 s (cc2e84), the line re-reads 2-4 s.
    The slow part is PP reading each new box (about 0.13 s each, 60 on cc2e84), not the detector (0.08 s a
    frame). Faster if needed: read a box that sits where the previous detector frame's box was only once.
    Whole runs can't show it on this machine: identical runs differed by 20 s with 1-2 GB free (one
    background run was stopped for memory). Our analysis peaks at 330 MB (266 MB without PP).
  - **Still open:**
    - Cream text comes out black (see "Caption missed on busy footage").
    - ref_12's hook: its two boxed lines are two captions.
    - ref_14's header comes out as two captions ("men over 40, what's your / mine comes with hallmark /
      movies and eggnog" and "favorite holiday?"), with "moviesandeggnog" unspaced. The header is lifted
      from the reference anyway.
    - Sign text in a meme: proposed fix, drop captions whose whole time lies inside a shot the draft takes
      from the reference (not built: one reference with a sign-filled meme so far).
    - The fuller-reading rule has no regression test of its own (the cc2e84 benchmark covers it).


## Synced batch of 8 (2026-12-24, refs 4, 6, 10, 13, 14, 15, 19, 20; inbox, no studio brief)
- **Two references on one sound** (4 and 20, "You're the only girl I talk to" / "His following list"): sort_inbox
  flagged "audio matches two references" (0.95-0.97 vs 0.71-0.72). Pairing by eye was clear (table + palms vs forehead +
  staircase): each clip remakes its own reference. run.py stops on such a flag until the pairing is confirmed in .groups.json.
- **Crowd memes kept from the clip** (refs 4, 20: face likeness 0.21/0.26, between "same" and "other person"): the clip
  only has an AI remake of a crowd. A shot with >= 5 faces in every sampled frame now comes from the reference.
  Measured: crowds 18-71 faces; her own shots 1-3 across all 16 references. *(frames.face_count/CROWD,
  prepare.synced_draft; only when the face isn't hers; test case_stack on ref 4 when present)*
- **Text inside shots taken from the reference read as captions** (ref 10: 49 Google/Reddit screenshot lines; ref 6: chat
  bubbles; ref 14: the hamster meme's caption; ref 19: "his way of being:" over 3 reference shots). They come with those
  frames, so the draft drops them (runs of consecutive reference shots count as one). A caption that runs into one of her
  shots is kept. This also stopped the flag flood that cut the top off run.py's summary. Side effect: the file name no
  longer includes an insert's burned-in caption. *(prepare.drop_inside_reference; test case_still)*
- **Instagram per-line white boxes split into 3 captions, again** (ref 14; ref_12 was fixed by hand before, so this time
  it's a pipeline fix): plates that touch now join one block. A line under such a box, read as "white text" in the box's own
  colour, is a box the plate finder missed: it gets the box. Each line's glyph box is trimmed to its own band of ink rows,
  because a tall crop took in the next line's edge (line boxes 57 px for 40 px letters), which skewed size and font
  (Barlow Condensed -> DM Sans Bold). *(analyze_ref.per_line_plates/own_rows, ANALYSIS_VERSION 20;
  test case_stack with ref 14's measured rows; no past reference has per-line boxes, so none changed)*
- **verify failed reference shots that are still pictures** (crowd photos: motion 0.00-0.01 per frame): every offset matched
  alike (1.68 at 0 and +1), so "best offset" came out +1/+2. Offset 0 now passes when tied with the best within 0.05; a real
  1-frame shift costs >= 0.5. A test checks that a 2-frame shift still fails. *(verify.at_zero; test case_trim)*
- **Output name kept a skin-tone mark** ("🏼 “You’re…"): emoji were stripped, not their modifiers. *(render.output_path)*
- **Body close-ups taken for memes** (ref 15, "Tattoos I want from Him"): the creator's own neck close-ups have no face
  and another colour than her room (scene distance 0.54-0.85 > 0.52), so the draft took the reference's (another
  woman's skin). The clip performs them on the model. Override; open gap below.
- **The clip's cuts don't match the reference's** (ref 15: the clip cuts to the close-ups ~1 s later, and has 3 close-ups for
  4): same-moment mapping showed her face in the first close-up. Override: each close-up retimed from the clip's own shot
  (cuts found by frame difference at 117, 138, 162), the last one shared by two shots, 0.47-0.8x speed, full length kept.
- **Emoji-only caption** (💋✨ under every close-up, ref 15): OCR never sees it. Added by hand with its measured box.
- Overrides (8): ref 4: 2 (emoji + text, 'roms' noise removed); 14: 1 (curly apostrophes); 15: 3 (sources, timeline,
  emoji); 19: 1 (emoji); 20: 1 (OCR text); 6, 10, 13: none.
- **Emoji missed by OCR is a repeat override** (refs 4, 15, 19 here; ref_12 and the shower job before): a pipeline fix is
  due (idea: a saturated colour blob next to or under caption text, or alone, gets a CHECK note with its box).

## Open gaps (2026-12-24)
- Faceless close-ups of the creator vs memes: scene distance can't tell them apart (ref 15). Idea if it repeats: when the clip
  at that moment shows skin/close-up content too (a remake), and the caption speaks about her ("I", "Him"), keep the clip.
- Synced clips whose own cuts differ from the reference's: snap each reference shot to the clip's nearest own shot (cuts by
  frame difference) when the same-moment frame lies in a different shot. One case so far.
- Emoji with no text next to them aren't found by OCR. Idea: look for small saturated blobs that stay in place across shots.

## Two clips of one reference, and a race on output names (2026-12-24, "Video by sophiebuunnysaage")
- Two clips remaking the same reference are two jobs (synced: one per clip), so two videos with the same captions: the
  second gets its job's name added ("Him Let's go to the cinema (2026-12-24_1556_…).mp4").
- **Rendered at the same time, both took the same file**: output_path checks whether a name is taken before rendering, and
  two renders at once both found it free. run.py now renders one job at a time (prepare and verify stay parallel; render
  is a few seconds). Rendering jobs by hand: one after the other. *(run.RENDER; test case_run, which fails without it)*
- OCR text fixed from the crops: a straight apostrophe read as curly (both cinema jobs); "Watchthis2-5timestofix / your
  algorith" (spaces lost in a tight condensed font). 3 overrides, no other changes.

## User feedback on the synced batch (2026-12-24): her face, reference footage, a box that wasn't there
- **A caption must never hide her face (user's rule, check every job).** The reference's caption place lands on her face
  when the clip frames her bigger or higher than the creator (the AI clips usually do). render now finds her face in the
  take frames under each caption (8 frames, YuNet, mapped through the fill/reframe) and, when the caption covers more than
  10% of it in a quarter of those frames, moves it above her face (into Instagram's header area if need be), else below,
  else 85%/72% size. verify checks "caption clear of her face". Fixed in 9 of 14 synced jobs (above: Tattoos, Men: Women's
  standards, both cinema; below: What made you fall, Watch this 2-5 times, Trying to figure out, both No revenge) and 1 of
  8 earlier studio jobs (skinny tall boy, 25%: already uploaded). A plan can pin a caption with "center" or "keep_place".
  *(render.face_boxes/covers/clear_of_face, verify; test case_stack)*
- **The reference's own footage wherever her face isn't needed (user's rule)**, even when the clip remakes the shot well
  (ref 15's neck close-ups, ref 13's hands holding the bodysuit). Synced drafts now take every shot without a face from
  the reference (scene distance only names it in the note). When the shots past the clip's end all come from the
  reference, the reel keeps its full length (no trim_end: refs 4, 6, 14, 20 regained 10-12 frames). *(prepare.synced_draft)*
- **A dark top taken for a full-width black caption box** (ref 20: a 720x330 "plate" behind one line of plain text):
  full-width bands are plates only if solid, at least 92% their colour (a header band 96%, her top with hair and
  blanket 82.5%). *(analyze_ref plate check, ANALYSIS_VERSION 22)*
- **Then a thick black outline that isn't there**: around white text on a dark top the "outline" ring stays dark to 18 px
  (refs 19, 20); real outlines end 3-4 px out (refs 10, the pink video). Dark 7-12 px out = background, no outline.
  The ref_stack fixture (white text over a dark shirt) now reads as plain text too. *(analyze_ref outline; tests case_stack)*
- **Overrides this round**: job 15's three are gone (the draft does it now); text fixes re-applied on 4, 14, 19, 20, both
  cinema jobs, lucy (OCR: 8 total, all caption text or emoji).
- **Redoing a cleaned job from a new draft: keep the plan's output.path.** clean.py pins it to the delivered video; I rebuilt
  8 plans from their drafts without it, so their re-renders took "(job)" names and the old videos stayed in output/. Fixed by
  hand (new renders renamed to the old names, stale files deleted). Copy `output` from the old plan when replacing a plan.

## Batch of 4 (2026-12-24 17:1x: valebellaa x2, 09avaxo, _.n_a_t_k._)
- **The clip's own cut a frame before the reference's** (n_a_t_k: clip cuts at its frame 112 = output frame 140, the
  reference at 141): one frame of the clip's remake of the insert showed; verify caught it as an unplanned cut. Second case
  of clip cuts not matching (after ref 15), so a pipeline fix: a clip segment ends (or starts) at the clip's own cut when
  it lies within 6 clip frames inside the segment, retimed to keep its length. Checked on all 18 synced jobs: only
  n_a_t_k snaps. *(frames.clip_cuts, prepare.snap_to_clip_cuts; test case_stack)*
- Captions moved off her face: valebellaa x2 (above), n_a_t_k (above). Emoji fixed from crops: 💀 (OCR read "@"), 🗣️.
  Overrides: 2 (both caption text). "Video by ashleyy.adamsxx" came without a clip: left in references/.

## Folders (user's rule, 2026-12-24): finished videos in final/, comparisons in output/
- render names the video `final/<captions>.mp4`; verify writes its comparison to `output/<captions>_review.mp4`
  (render.review_path: next to the video when a plan sends it anywhere else). Plans pinned before the change pointed
  into output/: all 26 were repointed when the videos moved. studio push finds the video through the plan, unchanged.
- **final/ split by origin (user's rule, 2026-12-24)**: `final/studio/` for studio requests (raw take named d_<id>, as pull
  names it), `final/inbox/` for clips given in the inbox. output/ stays one flat folder of comparisons, so a caption name
  counts as taken when its comparison exists there too. 28 plans repointed (10 studio, 18 inbox).

## Captions moved off her face: as little as possible (user feedback on the water video, 2026-12-24)
- The water caption landed at 80% height, far from the reference's top place: one false face (a 292 px box in a corner, 1 of
  7 frames) set "below her face". render now drops a detection over 2 face heights from the median face, and takes the clear
  spot (just above her head / just under her chin) nearest the caption's own place. Checked on all 28 jobs: only the water
  video moves (now just under her chin). *(render.stray_faces_dropped, clear_of_face; tests case_stack, case_still)*
