"""Build small synthetic reference/raw pairs that exercise every pipeline path. No ffmpeg drawtext
(captions are drawn with Pillow and overlaid), so this runs on any ffmpeg build.

  case_trim   one video shot with a boxed caption; the raw take is longer        -> trim
  case_still  shot 1 is a still photo with a two-line outlined caption, shot 2 is
              an insert with its own caption; the raw take is short             -> hold + reference
  case_short  one video shot; the raw take is 6 frames short                    -> trim the timeline start
              (render tests also force retime and pad on this case)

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
    print("fixtures in", out)


if __name__ == "__main__":
    main(sys.argv[1])
