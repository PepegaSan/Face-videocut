import cv2
from cvzone.FaceDetectionModule import FaceDetector
import csv
import os
import tkinter as tk
from tkinter import filedialog, messagebox

def find_faces_for_losslesscut():
    root = tk.Tk()
    root.withdraw()
    video_path = filedialog.askopenfilename(title="Video wählen")
    if not video_path: return

    # Initialisierung des Detektors
    detector = FaceDetector(minDetectionCon=0.5)
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0: return

    segments = []
    is_face_present = False
    start_time = 0
    frame_count = 0
    SMOOTHING_GAP = 0.5 
    last_seen_time = 0

    print(f"Analysiere: {os.path.basename(video_path)}...")

    while cap.isOpened():
        ret, frame = cap.read()
        if not ret: break
        
        if frame_count % 5 == 0:
            current_time = frame_count / fps
            img, bboxs = detector.findFaces(frame, draw=False)
            found_now = len(bboxs) > 0

            if found_now:
                if not is_face_present:
                    start_time = current_time
                    is_face_present = True
                last_seen_time = current_time
            elif is_face_present:
                if (current_time - last_seen_time) > SMOOTHING_GAP:
                    segments.append((start_time, last_seen_time))
                    is_face_present = False

        frame_count += 1
        if frame_count % 500 == 0:
            print(f"Sekunde {int(frame_count/fps)} verarbeitet...")

    if is_face_present:
        segments.append((start_time, last_seen_time))

    cap.release()
    output_csv = video_path + ".faces.csv"
    with open(output_csv, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        for s, e in segments:
            writer.writerow([round(s, 3), round(e, 3), "Gesicht"])
    
    messagebox.showinfo("Fertig", f"CSV erstellt!\nDatei: {os.path.basename(output_csv)}")

if __name__ == "__main__":
    find_faces_for_losslesscut()
