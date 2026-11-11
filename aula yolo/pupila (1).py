from pupil_apriltags import Detector
import cv2 as cv
import numpy as np
import glob

camera = cv.VideoCapture(0)
cv.namedWindow("grazt")
cv.resizeWindow("grazt", 780, 640)
tag_size = 0.04

img_counter = 0

mtx=np.array([[915.45513862,   0,         355.10126585],
 [  0,         918.20334934, 237.10073577],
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

dist_coeffs = np.array([[0,0,0,0]])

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