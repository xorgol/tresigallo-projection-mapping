import cv2
import numpy as np
import json
import os
import sys

# ==========================================
# CONFIGURATION
# ==========================================

# Your 360 video file path
INPUT_VIDEO = "input_360_video.mp4" 

# Adjust this to change how much vertical video is shown on the walls. 
# 60 degrees is a good starting point.
V_FOV_DEG = 80.0  

# Rotate the 360 video (in degrees) if the "front" of the video 
# doesn't line up with the room exactly how you want.
YAW_OFFSET = -157.5  

# Output resolution (should match the projector resolution and PNGs)
PROJECTOR_RES = (1920, 1080)

# The configuration for the 4 projectors
SIDES = [
    # Left wall is centered at 22.5°, Right wall at 67.5°
    {'img': '1e2_new.png', 'angles': [22.5, 67.5], 'out': 'output_proj_1e2_campanini.mp4'},     
    {'img': '3e4_new.png', 'angles': [112.5, 157.5], 'out': 'output_proj_3e4_campanini.mp4'},   
    {'img': '5e6_new.png', 'angles': [202.5, 247.5], 'out': 'output_proj_5e6_campanini.mp4'},   
    {'img': '7e8_new.png', 'angles': [292.5, 337.5], 'out': 'output_proj_7e8_campanini.mp4'}    
]

# ==========================================
# CALIBRATION GUI (Clicking Corners)
# ==========================================

clicks = []
def mouse_callback(event, x, y, flags, param):
    if event == cv2.EVENT_LBUTTONDOWN:
        clicks.append((x, y))
        print(f"Clicked: ({x}, {y})")

def run_calibration():
    mapping = {}
    print("========================================")
    print("           CALIBRATION MODE")
    print("========================================")
    print("For each image, you need to click the 4 corners of the LEFT wall,")
    print("followed by the 4 corners of the RIGHT wall.")
    print("Click Order: Top-Left -> Top-Right -> Bottom-Right -> Bottom-Left")
    print("Press ESC to skip an image (if already calibrated).")
    
    for side in SIDES:
        img_name = side['img']
        if not os.path.exists(img_name):
            print(f"Error: {img_name} not found! Please ensure it's in the same folder.")
            continue
            
        img = cv2.imread(img_name)
        cv2.namedWindow(img_name, cv2.WINDOW_NORMAL)
        cv2.setMouseCallback(img_name, mouse_callback)
        
        clicks.clear()
        print(f"\nWaiting for clicks on {img_name}...")
        
        while len(clicks) < 8:
            display_img = img.copy()
            # Draw clicks and lines
            for i, p in enumerate(clicks):
                cv2.circle(display_img, p, 5, (0, 0, 255), -1)
                cv2.putText(display_img, str(i), (p[0]+10, p[1]-10), cv2.FONT_HERSHEY_SIMPLEX, 1, (0,255,255), 2)
                if i > 0 and i != 4:
                    cv2.line(display_img, clicks[i-1], clicks[i], (0, 255, 255), 2)
                if i == 3:
                    cv2.line(display_img, clicks[3], clicks[0], (0, 255, 255), 2)
                if i == 7:
                    cv2.line(display_img, clicks[7], clicks[4], (0, 255, 255), 2)
                    
            cv2.imshow(img_name, display_img)
            
            # Press ESC to skip/abort
            if cv2.waitKey(20) & 0xFF == 27: 
                break
                
        cv2.destroyAllWindows()
        
        if len(clicks) == 8:
            mapping[img_name] = {
                'left_wall': clicks[0:4],
                'right_wall': clicks[4:8]
            }
            print(f"-> Successfully saved corners for {img_name}")
        else:
            print(f"-> Skipped {img_name}")
            
    if len(mapping) > 0:
        # Load existing if any, to merge
        if os.path.exists('mapping.json'):
            with open('mapping.json', 'r') as f:
                existing = json.load(f)
                existing.update(mapping)
                mapping = existing
                
        with open('mapping.json', 'w') as f:
            json.dump(mapping, f, indent=4)
        print("\nCalibration saved to mapping.json!")
    else:
        print("\nNo new calibrations were saved.")

# ==========================================
# HOMOGRAPHY & PIXEL MAPPING
# ==========================================

def generate_maps(left_pts, right_pts, left_angle, right_angle, equi_shape):
    equi_h, equi_w = equi_shape[:2]
    
    # These arrays will store which X, Y coordinate in the 360 video each projector pixel reads from
    map_x = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.float32)
    map_y = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.float32)
    mask = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.uint8)
    
    # Meshgrid of all projector pixels
    Yp, Xp = np.mgrid[0:PROJECTOR_RES[1], 0:PROJECTOR_RES[0]]
    
    # UV corners for a perfectly flat rectilinear wall (0 to 1)
    wall_corners = np.array([[0,0], [1,0], [1,1], [0,1]], dtype=np.float32)
    
    for pts, angle in [(left_pts, left_angle), (right_pts, right_angle)]:
        pts = np.array(pts, dtype=np.float32)
        
        # Add this polygon to the visibility mask
        cv2.fillPoly(mask, [pts.astype(np.int32)], 255)
        
        # Calculate perspective warp from Projector Pixels -> Wall UV Coordinates
        H, _ = cv2.findHomography(pts, wall_corners)
        
        # Apply Homography equation to the entire grid
        denom = H[2,0]*Xp + H[2,1]*Yp + H[2,2]
        denom[denom == 0] = 1e-6 # prevent division by zero
        U = (H[0,0]*Xp + H[0,1]*Yp + H[0,2]) / denom
        V = (H[1,0]*Xp + H[1,1]*Yp + H[1,2]) / denom
        
        # Convert UV to a 3D ray on a flat wall
        # 22.5 deg is half of the 45 deg width of an octagonal wall
        x_local = (U - 0.5) * 2 * np.tan(np.radians(22.5))
        y_local = (0.5 - V) * 2 * np.tan(np.radians(V_FOV_DEG / 2))
        z_local = np.ones_like(U)
        
        # Rotate the ray based on which wall we are computing
        theta = np.radians(angle + YAW_OFFSET)
        x_global = x_local * np.cos(theta) + z_local * np.sin(theta)
        y_global = y_local
        z_global = -x_local * np.sin(theta) + z_local * np.cos(theta)
        
        # Convert 3D ray to Longitude / Latitude
        lon = np.arctan2(x_global, z_global)
        r = np.sqrt(x_global**2 + z_global**2)
        lat = np.arctan2(y_global, r)
        
        # Convert Lon/Lat to Equirectangular Pixel Coordinates
        pixel_x = ((lon / (2 * np.pi)) + 0.5) * equi_w
        pixel_y = (0.5 - (lat / np.pi)) * equi_h
        
        # We only apply these calculated coordinates INSIDE the wall's polygon
        poly_mask = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.uint8)
        cv2.fillPoly(poly_mask, [pts.astype(np.int32)], 1)
        
        idx = poly_mask == 1
        map_x[idx] = pixel_x[idx]
        map_y[idx] = pixel_y[idx]

    return map_x, map_y, mask

# ==========================================
# VIDEO PROCESSING
# ==========================================

def process_video():
    if not os.path.exists('mapping.json'):
        print("Error: mapping.json not found! Please run the script in calibration mode first.")
        return
        
    if not os.path.exists(INPUT_VIDEO):
        print(f"Error: Could not find 360 video '{INPUT_VIDEO}'. Please check the path.")
        return

    with open('mapping.json', 'r') as f:
        mapping = json.load(f)

    # Open the 360 video
    cap = cv2.VideoCapture(INPUT_VIDEO)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    equi_shape = (height, width, 3)
    
    print(f"Opened 360 Video: {width}x{height} @ {fps}fps")

    # Generate the mapping arrays for all 4 projectors
    print("Pre-computing GPU mappings for all projectors... (This takes a few seconds)")
    projectors = []
    for side in SIDES:
        img_name = side['img']
        if img_name not in mapping:
            print(f"Warning: {img_name} not found in mapping.json. Skipping.")
            continue
            
        pts_left = mapping[img_name]['left_wall']
        pts_right = mapping[img_name]['right_wall']
        angle_left, angle_right = side['angles']
        
        # Compute map_x, map_y, and the black mask
        map_x, map_y, mask = generate_maps(pts_left, pts_right, angle_left, angle_right, equi_shape)
        
        # Setup Video Writer
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out_vid = cv2.VideoWriter(side['out'], fourcc, fps, PROJECTOR_RES)
        
        projectors.append({
            'name': img_name,
            'map_x': map_x,
            'map_y': map_y,
            'mask': mask,
            'writer': out_vid
        })
        
    if not projectors:
        print("No projectors configured. Exiting.")
        return

    # Process Frame by Frame
    print(f"Processing {total_frames} frames...")
    frame_idx = 0
    
    while True:
        ret, frame = cap.read()
        if not ret:
            break
            
        for proj in projectors:
            # cv2.remap instantly warps the 360 video according to the pre-calculated math!
            warped = cv2.remap(frame, proj['map_x'], proj['map_y'], cv2.INTER_LINEAR)
            
            # Apply the black mask to eliminate overlap outside the walls
            final_frame = cv2.bitwise_and(warped, warped, mask=proj['mask'])
            
            proj['writer'].write(final_frame)
            
        frame_idx += 1
        if frame_idx % 30 == 0:
            print(f"Processed {frame_idx}/{total_frames} frames...")

    # Cleanup
    cap.release()
    for proj in projectors:
        proj['writer'].release()
        
    print("Processing Complete! The mapped videos are ready.")

# ==========================================
# MAIN EXECUTION
# ==========================================

if __name__ == "__main__":
    print("1. Calibrate Corners (GUI)")
    print("2. Process 360 Video")
    choice = input("Enter choice (1 or 2): ").strip()
    
    if choice == '1':
        run_calibration()
    elif choice == '2':
        process_video()
    else:
        print("Invalid choice.")
