from ultralytics import YOLO
from pupil_apriltags import Detector
import cv2 as cv
import numpy as np
from PIL import Image
import glob

camera = cv.VideoCapture(0)
model = YOLO("yolo26n-seg.pt")

# aceita todos os formatos - image/dir/Path/URL/video/PIL/ndarray. 0 para webcam
#results = model.predict(source="0")

tag_size = 0.04

# calibração da Pi Camera v2 do robô no vídeo 640x480 (visao/calibrar_camera.py, 11/11/2026)
mtx=np.array([[495.6677,   0,         339.691],
 [  0,         496.4814, 256.1663],
 [  0,           0,           1        ]])

at_detector = Detector(
   families="tag25h9",
   nthreads=1,
   quad_decimate=1.0,
   quad_sigma=0.0,
   refine_edges=1,
   decode_sharpening=0.25,
   debug=0
)

camera_params = (
    mtx[0,0],
    mtx[1,1],
    mtx[0,2],
    mtx[1,2]
)

dist_coeffs = np.array([[0.1932, -0.3182, 0.0107, 0.0141, 0.1336]])  # k1, k2, p1, p2, k3


while camera.isOpened():
    success, frame = camera.read()
    if not success:
        break
    frame = cv.resize(frame, (780, 640), fx=0, fy=0, interpolation=cv.INTER_AREA)
    # Realiza a predição no frame atual
    results = model.predict(source=frame,iou=0.5,conf=0.67,retina_masks=True,verbose=False)
   
    # Visualiza o resultado na tela
    annotated_frame = results[0].plot()
    #################################
    
    frameU = cv.undistort(annotated_frame, mtx, dist_coeffs, None)
    gray = cv.cvtColor(frameU, cv.COLOR_BGR2GRAY)
    points = at_detector.detect(gray,estimate_tag_pose=True,camera_params=camera_params,tag_size=tag_size)

    for point in points:
        #print(point)
        p1 = (int(point.corners[0][0]), int(point.corners[0][1]))
        p2 = (int(point.corners[1][0]), int(point.corners[1][1]))
        cv.line(frameU, p1, p2, (0, 255, 0), 5)

        gray=cv.line(frameU, (int(point.corners[0][0]),int(point.corners[0][1])),(int(point.corners[1][0]),int(point.corners[1][1])),(0,255,0),5)
        x, y, z = point.pose_t[0][0], point.pose_t[1][0], point.pose_t[2][0]
        dist = np.sqrt(x**2 + y**2 + z**2)
        cv.putText(frameU, f"Dist: {dist:.2f}m", (p1[0], p1[1] - 10), 
                   cv.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        print("Distância: ", dist)
        print("Distância: ", dist)

    
    cv.imshow('YOLO Webcam', frameU)
    
    if not success:
        break
    # Pressione 'q' para sair
    if cv.waitKey(1) & 0xFF == ord('q'):
        break

camera.release()
cv.destroyAllWindows()


'''
cv.namedWindow("grazt")
cv.resizeWindow("grazt", 780, 640)
tag_size = 0.04

img_counter = 0

# calibração da Pi Camera v2 do robô no vídeo 640x480 (visao/calibrar_camera.py, 11/11/2026)
mtx=np.array([[495.6677,   0,         339.691],
 [  0,         496.4814, 256.1663],
 [  0,           0,           1        ]])

at_detector = Detector(
   families="tag25h9",
   nthreads=1,
   quad_decimate=1.0,
   quad_sigma=0.0,
   refine_edges=1,
   decode_sharpening=0.25,
   debug=0
)

camera_params = (
    mtx[0,0],
    mtx[1,1],
    mtx[0,2],
    mtx[1,2]
)

dist_coeffs = np.array([[0.1932, -0.3182, 0.0107, 0.0141, 0.1336]])  # k1, k2, p1, p2, k3

while True:
    ret, frame = camera.read()
    frame = cv.resize(frame, (780, 640), fx=0, fy=0, interpolation=cv.INTER_AREA)
    frameU = cv.undistort(frame, mtx, dist_coeffs, None)
    gray = cv.cvtColor(frameU, cv.COLOR_BGR2GRAY)
    points = at_detector.detect(gray,estimate_tag_pose=True,camera_params=camera_params,tag_size=tag_size)

    
    for point in points:
        #print(point)
        gray=cv.line(frameU, (int(point.corners[0][0]),int(point.corners[0][1])),(int(point.corners[1][0]),int(point.corners[1][1])),(0,255,0),5)
        x, y, z = point.pose_t[0][0], point.pose_t[1][0], point.pose_t[2][0]
        dist = np.sqrt(x**2 + y**2 + z**2)
        print(dist)

    if not ret:
        break

 

    cv.imshow('grazt', frameU)
    cv.waitKey(1)
    

camera.release()
cv.destroyAllWindows()
'''