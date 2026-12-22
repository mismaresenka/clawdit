"""Motion-energy curve of a video region, sampled at the video's own fps.
Frames are decoded by ffmpeg (handles rotation), downscaled, then Farneback optical flow."""
import subprocess, json, numpy as np, cv2

def probe(path):
    out = subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
        "stream=width,height,r_frame_rate,nb_frames:stream_side_data=rotation:format=duration",
        "-of","json",path],capture_output=True,text=True,check=True).stdout
    j=json.loads(out); s=j["streams"][0]
    num,den=map(int,s["r_frame_rate"].split("/"))
    rot=0
    for sd in s.get("side_data_list",[]) or []:
        if "rotation" in sd: rot=int(sd["rotation"])
    w,h=s["width"],s["height"]
    if abs(rot)%180==90: w,h=h,w
    n=int(s.get("nb_frames") or 0) or int(round(float(j["format"]["duration"])*num/den))
    return dict(width=w,height=h,fps=num/den,duration=float(j["format"]["duration"]),rotation=rot,frames=n)

def frames(path, crop=None, width=160):
    """Yield grayscale frames, optionally cropped (x,y,w,h in display pixels)."""
    p=probe(path); vf=[]
    if crop: vf.append("crop=%d:%d:%d:%d"%(crop[2],crop[3],crop[0],crop[1])); W,H=crop[2],crop[3]
    else: W,H=p["width"],p["height"]
    h=int(round(H*width/W/2)*2); vf.append("scale=%d:%d"%(width,h)); vf.append("format=gray")
    proc=subprocess.Popen(["ffmpeg","-v","error","-i",path,"-vf",",".join(vf),"-f","rawvideo","-"],stdout=subprocess.PIPE)
    n=width*h
    while True:
        b=proc.stdout.read(n)
        if len(b)<n: break
        yield np.frombuffer(b,np.uint8).reshape(h,width)
    proc.wait()

def camera_step(prev, g):
    """How far the camera itself moved between two frames (% of frame width): a similarity transform
    fitted with RANSAC to tracked corner features, so a person moving in front of a still background
    counts as an outlier, not as camera motion."""
    p0 = cv2.goodFeaturesToTrack(prev, 400, 0.01, 8)
    if p0 is None or len(p0) < 12: return 0.0
    p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, p0, None, winSize=(21, 21), maxLevel=3)
    ok = st.ravel() == 1
    if ok.sum() < 12: return 0.0
    M, inl = cv2.estimateAffinePartial2D(p0[ok], p1[ok], method=cv2.RANSAC, ransacReprojThreshold=1.5)
    if M is None: return 0.0
    h, w = g.shape; c = np.array([[0, 0], [w, 0], [0, h], [w, h]], np.float32)
    return float(np.linalg.norm(c @ M[:, :2].T + M[:, 2] - c, axis=1).mean()) / w * 100


def motion_curves(path, width=320):
    """(subject motion, camera motion) per frame for a raw take, from one decode.
    Subject motion matches motion_curve() (flow at 160 px); camera motion uses camera_step()."""
    subj, cam, prev = [], [], None
    for g in frames(path, width=width):
        if prev is None:
            subj.append(0.0); cam.append(0.0); prev = g; continue
        a = cv2.resize(prev, (160, int(round(prev.shape[0] * 160 / prev.shape[1] / 2) * 2)), interpolation=cv2.INTER_AREA)
        b = cv2.resize(g, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
        flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        subj.append(float(np.linalg.norm(flow, axis=2).mean()) / 160 * 100)
        cam.append(camera_step(prev, g)); prev = g
    return np.array(subj), np.array(cam)


def motion_curve(path, crop=None, mask_rects=(), width=160):
    """Per-frame mean optical-flow magnitude (normalised by frame width). mask_rects are
    (x,y,w,h) fractions of the analysed area to ignore (e.g. caption boxes)."""
    vals=[]; prev=None
    for g in frames(path,crop,width):
        m=np.ones_like(g,bool)
        for (fx,fy,fw,fh) in mask_rects:
            H,W=g.shape; m[int(fy*H):int((fy+fh)*H), int(fx*W):int((fx+fw)*W)]=False
        if prev is not None:
            flow=cv2.calcOpticalFlowFarneback(prev,g,None,0.5,3,15,3,5,1.2,0)
            mag=np.linalg.norm(flow,axis=2)
            vals.append(float(mag[m].mean())/g.shape[1]*100)
        else: vals.append(0.0)
        prev=g
    return np.array(vals)
