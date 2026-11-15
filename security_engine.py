import cv2
import threading
import time
import json
import os
import subprocess
import datetime
import shared
import people_engine
import numpy as np

PRESENCE_SCORE = float(os.getenv("FACE_PRESENCE_SCORE", "0.6"))   # this confident it's a face: someone is at the desk
IDENTITY_SCORE = float(os.getenv("FACE_IDENTITY_SCORE", "0.9"))   # this confident: clear enough to say whose face it is
NO_FACE_CHECKS_BEFORE_GONE = 3                                     # empty checks in a row (one every ~3 s) before "gone"

FACE_DETECTION_MODEL = os.path.join(os.path.dirname(__file__), "face_detection_yunet_2023mar.onnx")
FACE_RECOGNITION_MODEL = os.path.join(os.path.dirname(__file__), "face_recognition_sface_2021dec.onnx")
AUTHORIZED_FACE_FILE = os.path.join(os.path.dirname(__file__), "authorized_face.json")

_latest_frame = None
_running = False
_unauthorized_strikes = 0
_frame_lock = threading.Lock()
_daemon_thread = None

def get_latest_frame():
    with _frame_lock:
        return _latest_frame.copy() if _latest_frame is not None else None

def is_running():
    """Returns True if the security daemon is active."""
    return _running

def stop_security_daemon():
    """Gracefully stops the security daemon and releases the camera."""
    global _running
    _running = False
    if _daemon_thread and _daemon_thread.is_alive():
        _daemon_thread.join(timeout=10)
    print("[System] Security Engine stopping — camera will be released.")

def start_security_daemon():
    global _running, _daemon_thread
    if _running: return
    _running = True
    _daemon_thread = threading.Thread(target=_security_loop, daemon=True, name="SecurityEngine")
    _daemon_thread.start()
    print("[System] Security Engine (Facial Verification) started.")

def _security_loop():
    global _latest_frame, _running, _unauthorized_strikes
    
    if not os.path.exists(FACE_DETECTION_MODEL) or not os.path.exists(FACE_RECOGNITION_MODEL):
        print("[Security Engine] Face models missing. Daemon disabled.")
        return
        
    authorized_vector = None
    if os.path.exists(AUTHORIZED_FACE_FILE):
        try:
            with open(AUTHORIZED_FACE_FILE, 'r') as f:
                data = json.load(f)
                authorized_vector = data.get("face_vector")
        except Exception as e:
            print(f"[Security Engine] Error loading authorized face: {e}")

    cap = None
    no_face_checks = 0
    try:
        try:
            # Detect generously, identify strictly. At 0.9 a face that is looking down, half lit or
            # leaning on a hand is "no face", and Alfred decided you had left the room. Anything
            # over PRESENCE_SCORE counts as someone being here; only faces over IDENTITY_SCORE are
            # matched against the owner (and can raise an intruder strike), exactly as before.
            detector = cv2.FaceDetectorYN.create(FACE_DETECTION_MODEL, "", (320, 320), PRESENCE_SCORE, 0.3, 5000)
            recognizer = cv2.FaceRecognizerSF.create(FACE_RECOGNITION_MODEL, "")
        except Exception as e:
            print(f"[Security Engine] Error initializing OpenCV Face Recognizer: {e}")
            return

        while _running:
            # ── HALTED: pause camera processing but keep thread alive ──
            if getattr(shared, 'alfred_halted', False):
                if cap is not None:
                    cap.release()
                    cap = None
                    print("[Security Engine] Camera released while halted.")
                # Clear the latest frame so the camera feed goes dark in the UI
                with _frame_lock:
                    _latest_frame = None
                time.sleep(0.5)
                continue

            if cap is None:
                cap = cv2.VideoCapture(0)
                if not cap.isOpened():
                    print("[Security Engine] Webcam unavailable, retrying in 2s...")
                    cap = None
                    time.sleep(2)
                    continue
                print("[Security Engine] Camera acquired.")


            ret, frame = cap.read()
            if not ret:
                time.sleep(1)
                continue
                
            with _frame_lock:
                _latest_frame = frame.copy()
            
            # We process the face every ~3 seconds to save CPU
            time.sleep(3)
            
            # Re-read a fresh frame after sleeping (avoid processing a stale 3-second-old frame)
            ret, frame = cap.read()
            if not ret:
                continue
            
            with _frame_lock:
                _latest_frame = frame.copy()
            
            height, width, _ = frame.shape
            detector.setInputSize((width, height))
            _, faces = detector.detect(frame)

            if faces is not None and len(faces) > 0:
                shared.face_last_seen = time.time()
                no_face_checks = 0
                faces = [f for f in faces if f[14] >= IDENTITY_SCORE]   # column 14 is the detector's confidence
                if not faces:
                    # Someone is there, but not clearly enough to say who: no strikes, and no "gone" either
                    try:
                        import room_awareness
                        room_awareness.observe(frame, [])
                    except Exception as e:
                        print(f"[Security Engine] Room awareness error: {e}")
                    continue

            if faces is not None and len(faces) > 0:
                # Identify every face, not just the first: a friend sitting closer
                # to the camera must not count as an intruder while the owner is here.
                identities = []
                owner_face = None
                for face in faces:
                    try:
                        feature = recognizer.feature(recognizer.alignCrop(frame, face))
                        ident = people_engine.identify(feature)
                    except Exception:
                        continue
                    identities.append(ident)
                    if ident["kind"] == "owner" and owner_face is None:
                        owner_face = face
                try:
                    import room_awareness
                    room_awareness.observe(frame, identities)
                except Exception as e:
                    print(f"[Security Engine] Room awareness error: {e}")

                face = owner_face if owner_face is not None else faces[0]
                # Calculate gaze / head pose orientation relative to webcam
                try:
                    re_x, le_x, nose_x = face[4], face[6], face[8]
                    eye_dist = abs(le_x - re_x)
                    if eye_dist > 5:
                        offset_ratio = (nose_x - (re_x + le_x) / 2.0) / eye_dist
                        shared.user_facing_camera = bool(abs(offset_ratio) < 0.22)
                    else:
                        shared.user_facing_camera = True
                except Exception:
                    shared.user_facing_camera = True

                if authorized_vector:
                    owner_here = owner_face is not None
                    shared.camera_checked_at = time.time()
                    if owner_here:
                        shared.owner_seen_at = time.time()
                    only_known = bool(identities) and all(i["kind"] == "known" for i in identities)
                    best = max((i["score"] for i in identities), default=0.0)
                    print(f"[Security Engine] Faces: {len(identities)}, owner {'present' if owner_here else 'absent'} (best {best:.3f})")

                    if owner_here:
                        shared.face_present = True
                        _unauthorized_strikes = 0  # Reset strikes
                    else:
                        _unauthorized_strikes += 1
                        print(f"[Security Engine] Owner not in view ({_unauthorized_strikes}/3 strikes)")

                        # People the owner introduced don't get intruder snapshots
                        if _unauthorized_strikes == 1 and not only_known:
                            # Take snapshot on first strike
                            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                            incident_dir = os.path.join(os.path.dirname(__file__), "assets", "incidents")
                            os.makedirs(incident_dir, exist_ok=True)
                            img_path = os.path.join(incident_dir, f"incident_{timestamp}.jpg")
                            cv2.imwrite(img_path, frame.copy())
                            
                            # Add to unseen incidents list as just the filename for frontend fetching
                            filename = f"incident_{timestamp}.jpg"
                            if filename not in shared.unseen_incidents:
                                shared.unseen_incidents.append(filename)
                                shared.push_sentry_state()
                                print(f"[Security Engine] Intruder snapshot saved: {filename}")
                                
                        if _unauthorized_strikes >= 3:
                            shared.face_present = False
                            
                            # Security Lock Logic
                            print(f"\n[Security] Unauthorized face confirmed! Locking PC.")
                            subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], check=False)
                            
                            # Sleep a bit longer after locking
                            time.sleep(10)
            else:
                try:
                    import room_awareness
                    room_awareness.observe(frame, [])  # lets departures register
                except Exception as e:
                    print(f"[Security Engine] Room awareness error: {e}")
                # One empty frame is a blink, a yawn or a glance at the phone. Only several in a row
                # (about ten seconds) mean the chair is empty.
                no_face_checks += 1
                shared.camera_checked_at = time.time()
                if no_face_checks >= NO_FACE_CHECKS_BEFORE_GONE:
                    shared.face_present = False
                    shared.user_facing_camera = False
                _unauthorized_strikes = 0 # If no face is detected at all, don't increase strikes (user walked away)
    finally:
        if cap is not None:
            cap.release()
            print("[Security Engine] Camera released.")

import atexit
atexit.register(stop_security_daemon)

