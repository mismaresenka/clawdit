"""Build small synthetic reference/raw pairs that exercise every pipeline path. No ffmpeg drawtext
(captions are drawn with Pillow and overlaid), so this runs on any ffmpeg build.

  case_trim   one video shot with a boxed caption; the raw take is longer        -> trim
  case_still  shot 1 is a still photo with a two-line outlined caption, shot 2 is
              an insert with its own caption; the raw take is short             -> hold + reference
  case_short  one video shot; the raw take is 6 frames short                    -> trim the timeline start
              (render tests also force retime and pad on this case)
  case_letterbox  shot 1 full-frame video, shot 2 a letterboxed insert (black bars) with printed
              text on paper; one outlined caption runs across both         -> plain caption, not boxed
  extra/ref_band  a white header band with black text over the whole clip     -> kept as a plate
  extra/ref_samepal  two shots of one picture, reframed: colours barely change -> still a cut at frame 45
  extra/ref_stack  4-line white caption, dark outline, over a near-black "shirt" reaching the right
              edge (the old analysis split it and boxed 2 lines)             -> one white block, not boxed

usage: python3 -I make_fixtures.py OUT_DIR
"""
import os, sys, subprocess
from PIL import Image, ImageDraw
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from caption import load_font, FONTS

FPS = 30


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def font(name):
    return next(f for f in FONTS if f["name"] == name)


def caption_png(path, lines, fontname, size, plate=None, outline=0, W=720, H=1280, y=0.4):
    """Full-frame transparent PNG with the caption drawn as Instagram would."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(img)
    f = load_font(font(fontname), size)
    cy = int(H * y)
    for i, t in enumerate(lines):
        l, tp, r, b = f.getbbox(t, anchor="ls"); tw = r - l
        base = cy + i * int(size * 1.05)
        if plate:
            pad = int(size * 0.45)
            d.rounded_rectangle([W / 2 - tw / 2 - pad, base + tp - pad, W / 2 + tw / 2 + pad, base + b + pad], radius=int(size * 0.35), fill=plate)
        d.text((W / 2 - tw / 2 - l, base), t, font=f, fill=(255, 255, 255, 255), anchor="ls",
               stroke_width=outline, stroke_fill=(15, 12, 10, 255))
    img.save(path)


def main(out):
    os.makedirs(out, exist_ok=True)
    tmp = os.path.join(out, "_tmp"); os.makedirs(tmp, exist_ok=True)

    # ---- case_trim: 4 s reference, testsrc2 motion, boxed caption all along; raw take 6 s
    d = os.path.join(out, "case_trim"); os.makedirs(d, exist_ok=True)
    caption_png(os.path.join(tmp, "cap_trim.png"), ["Hello there friends"], "Barlow Condensed Regular", 44, plate=(5, 5, 5, 255))
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=4", "-i", os.path.join(tmp, "cap_trim.png"),
       "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
       "-filter_complex", "[0:v][1:v]overlay=0:0[v]", "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-shortest", os.path.join(d, "ref_trim.full.creator-preview.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(d, "d_trimtake.mov"))

    # ---- case_still: shot 1 = 2 s still photo + two-line outlined serif caption; shot 2 = 2 s video insert
    d = os.path.join(out, "case_still"); os.makedirs(d, exist_ok=True)
    caption_png(os.path.join(tmp, "cap_still.png"), ["Soon I will finally", "wear a white dress"], "Fraunces Black", 46, outline=3, y=0.6)
    caption_png(os.path.join(tmp, "cap_insert.png"), ["The white dress"], "Fraunces Black", 46, outline=3, y=0.62)
    ff("-f", "lavfi", "-i", "mandelbrot=s=720x1280:r=30", "-frames:v", "1", os.path.join(tmp, "photo.png"))
    ff("-loop", "1", "-r", "30", "-t", "2", "-i", os.path.join(tmp, "photo.png"), "-i", os.path.join(tmp, "cap_still.png"),
       "-filter_complex", "[0:v][1:v]overlay=0:0,format=yuv420p[v]", "-map", "[v]", "-c:v", "libx264", os.path.join(tmp, "still.mp4"))
    ff("-f", "lavfi", "-i", "life=s=720x1280:r=30:mold=10:ratio=0.5:death_color=#203040:life_color=#c0ffa0,format=yuv420p",
       "-i", os.path.join(tmp, "cap_insert.png"), "-t", "2",
       "-filter_complex", "[0:v][1:v]overlay=0:0,format=yuv420p[v]", "-map", "[v]", "-c:v", "libx264", os.path.join(tmp, "insert.mp4"))
    ff("-i", os.path.join(tmp, "still.mp4"), "-i", os.path.join(tmp, "insert.mp4"), "-f", "lavfi", "-i", "sine=frequency=330:duration=4",
       "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-shortest", os.path.join(d, "ref_still.full.creator-preview.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(d, "d_stilltake.mov"))

    # ---- case_short: 3 s reference (one shot); raw take 6 frames shorter
    d = os.path.join(out, "case_short"); os.makedirs(d, exist_ok=True)
    caption_png(os.path.join(tmp, "cap_short.png"), ["Short take test"], "DM Sans Bold", 44, y=0.3)
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=3", "-i", os.path.join(tmp, "cap_short.png"),
       "-f", "lavfi", "-i", "sine=frequency=550:duration=3",
       "-filter_complex", "[0:v]hue=h=90[b];[b][1:v]overlay=0:0[v]", "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-shortest", os.path.join(d, "ref_short.full.creator-preview.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30", "-frames:v", str(3 * FPS - 6), "-c:v", "libx264", "-pix_fmt", "yuv420p",
       os.path.join(d, "d_shorttake.mov"))
    # ---- case_letterbox: 2 s full-frame video, then a 2 s insert letterboxed in black with a strip of
    # "paper" carrying printed dark text; one white outlined caption sits over both (on the bar in the insert)
    d = os.path.join(out, "case_letterbox"); os.makedirs(d, exist_ok=True)
    caption_png(os.path.join(tmp, "cap_lb.png"), ["what do you want for", "Christmas???"], "DM Sans Bold", 40, outline=2, y=0.2)
    paper = Image.new("RGB", (720, 405), (40, 60, 40)); dp = ImageDraw.Draw(paper)
    dp.rectangle([60, 150, 660, 250], fill=(225, 222, 210))
    dp.text((360, 215), "FEDERAL RESERVE NOTE", font=load_font(font("Roboto Bold"), 44), fill=(30, 30, 30), anchor="ms")
    paper.save(os.path.join(tmp, "paper.png"))
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=2", "-vf", "hue=h=200", "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(tmp, "lb1.mp4"))
    ff("-loop", "1", "-r", "30", "-t", "2", "-i", os.path.join(tmp, "paper.png"), "-f", "lavfi", "-i", "testsrc2=s=720x405:r=30:d=2",
       "-filter_complex", "[1:v]scale=200:112[t];[0:v][t]overlay=x='20+t*200':y=10[m];[m]pad=720:1280:0:437:black,format=yuv420p[v]",
       "-map", "[v]", "-c:v", "libx264", os.path.join(tmp, "lb2.mp4"))
    ff("-i", os.path.join(tmp, "lb1.mp4"), "-i", os.path.join(tmp, "lb2.mp4"), "-i", os.path.join(tmp, "cap_lb.png"),
       "-f", "lavfi", "-i", "sine=frequency=620:duration=4",
       "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[c];[c][2:v]overlay=0:0[v]", "-map", "[v]", "-map", "3:a",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", os.path.join(d, "ref_letterbox.full.creator-preview.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(d, "d_lbtake.mov"))
    # ---- extra/ref_band: meme header band (full width, top edge, white) - a plate, not a letterbox
    d = os.path.join(out, "extra"); os.makedirs(d, exist_ok=True)
    band = Image.new("RGBA", (720, 1280), (0, 0, 0, 0)); db = ImageDraw.Draw(band)
    db.rectangle([0, 0, 719, 299], fill=(255, 255, 255, 255))
    db.text((360, 170), "when the band stays on top", font=load_font(font("Inter Bold"), 46), fill=(0, 0, 0, 255), anchor="ms")
    band.save(os.path.join(tmp, "band.png"))
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=3", "-i", os.path.join(tmp, "band.png"),
       "-filter_complex", "[0:v][1:v]overlay=0:0,format=yuv420p", "-c:v", "libx264", os.path.join(d, "ref_band.mp4"))
    # ---- extra/ref_samepal: the same picture panned, then cut to another framing of it at 1.5 s
    ff("-f", "lavfi", "-i", "mandelbrot=s=1080x1600:r=30", "-frames:v", "1", os.path.join(tmp, "photo_big.png"))
    ff("-loop", "1", "-r", "30", "-t", "3", "-i", os.path.join(tmp, "photo_big.png"), "-filter_complex",
       "[0:v]split[a][b];[a]crop=720:1280:x='60+t*30':y=100,trim=0:1.5[s1];[b]crop=720:1280:x='330-t*30':y=260,trim=1.5:3,"
       "setpts=PTS-STARTPTS[s2];[s1][s2]concat=n=2:v=1:a=0,format=yuv420p", "-c:v", "libx264", os.path.join(d, "ref_samepal.mp4"))
    # ---- extra/ref_stack: white outlined 3-line caption over a moving scene with a dark shirt-like region
    caption_png(os.path.join(tmp, "cap_stack.png"), ["When he asks me if it's pink", "but I pull my pants down and",
                "it's literally the gaping", "dragon:"], "Inter Bold", 34, outline=2, y=0.5)
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=3", "-i", os.path.join(tmp, "cap_stack.png"), "-filter_complex",
       "[0:v]drawbox=x=170:y=560:w=550:h=720:color=0x18120f:t=fill[b];[b][1:v]overlay=0:0,format=yuv420p",
       "-c:v", "libx264", os.path.join(d, "ref_stack.mp4"))
    # ---- extra/ref_slowdrift: 5 s of a photo slowly turning into a shifted copy of itself: tiny change per
    # frame (like a person barely moving), large change over the shot - video, not a still photo
    ff("-loop", "1", "-r", "30", "-t", "5", "-i", os.path.join(tmp, "photo.png"), "-loop", "1", "-r", "30", "-t", "5", "-i", os.path.join(tmp, "photo.png"),
       "-filter_complex", "[1:v]crop=700:1260:20:20,scale=720:1280[b];[0:v][b]blend=all_expr='A*(1-T/5)+B*(T/5)',format=yuv420p",
       "-c:v", "libx264", os.path.join(out, "extra", "ref_slowdrift.mp4"))
    # ---- case_blur: 2 s of motion, then two 4-frame "shots" of a hand over the lens (flat colours), one move in the take
    d = os.path.join(out, "case_blur"); os.makedirs(d, exist_ok=True)
    ff("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=2", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=0.1334,hue=h=270:s=0.4,boxblur=30",
       "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=0.1334,negate,hue=s=0.3,boxblur=30", "-f", "lavfi", "-i", "sine=frequency=700:duration=2.27",
       "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p[v]", "-map", "[v]", "-map", "3:a",
       "-c:v", "libx264", "-c:a", "aac", "-shortest", os.path.join(d, "ref_blur.full.creator-preview.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", os.path.join(d, "d_blurtake.mov"))
    print("fixtures in", out)


if __name__ == "__main__":
    main(sys.argv[1])
