import cv2
import numpy as np
import json
import os
import sys
import argparse

# ==========================================
# CONFIGURATION
# ==========================================

V_FOV_DEG = 80.0  
YAW_OFFSET = -157.5  
PROJECTOR_RES = (1920, 1080)

SIDES = [
    {'img': '1e2_20260927.png', 'angles': [22.5, 67.5]},     
    {'img': '3e4_20260927_2.png', 'angles': [112.5, 157.5]},   
    {'img': '5e6_20260927.png', 'angles': [202.5, 247.5]},   
    {'img': '7e8_20260927.png', 'angles': [292.5, 337.5]}    
]

# ==========================================
# CALIBRATION GUI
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
    print("For each image, you need 9 clicks total:")
    print("1-4: LEFT wall (Top-Left, Top-Right, Bottom-Right, Bottom-Left)")
    print("5-8: RIGHT wall (Top-Left, Top-Right, Bottom-Right, Bottom-Left)")
    print("9:   FLOOR center (The furthest point reached on the center floor seam)")
    print("Press ESC to skip an image.")
    
    for side in SIDES:
        img_name = side['img']
        if not os.path.exists(img_name):
            print(f"Error: {img_name} not found!")
            continue
            
        img = cv2.imread(img_name)
        cv2.namedWindow(img_name, cv2.WINDOW_NORMAL)
        cv2.setMouseCallback(img_name, mouse_callback)
        
        clicks.clear()
        print(f"\nWaiting for 9 clicks on {img_name}...")
        
        while len(clicks) < 9:
            display_img = img.copy()
            for i, p in enumerate(clicks):
                cv2.circle(display_img, p, 5, (0, 0, 255), -1)
                cv2.putText(display_img, str(i), (p[0]+10, p[1]-10), cv2.FONT_HERSHEY_SIMPLEX, 1, (0,255,255), 2)
                if i > 0 and i != 4 and i != 8:
                    cv2.line(display_img, clicks[i-1], clicks[i], (0, 255, 255), 2)
                if i == 3:
                    cv2.line(display_img, clicks[3], clicks[0], (0, 255, 255), 2)
                if i == 7:
                    cv2.line(display_img, clicks[7], clicks[4], (0, 255, 255), 2)
                # Draw floor triangles if center is clicked
                if i == 8:
                    cv2.line(display_img, clicks[8], clicks[3], (255, 0, 255), 2) 
                    cv2.line(display_img, clicks[8], clicks[2], (255, 0, 255), 2) 
                    cv2.line(display_img, clicks[8], clicks[7], (255, 0, 255), 2) 
                    cv2.line(display_img, clicks[8], clicks[6], (255, 0, 255), 2) 
                    
            cv2.imshow(img_name, display_img)
            if cv2.waitKey(20) & 0xFF == 27: 
                break
                
        cv2.destroyAllWindows()
        cv2.waitKey(1) # macOS fix to actually close the window
        
        if len(clicks) == 9:
            mapping[img_name] = {
                'left_wall': clicks[0:4],
                'right_wall': clicks[4:8],
                'center_floor': clicks[8]
            }
            print(f"-> Saved corners & floor for {img_name}")
        else:
            print(f"-> Skipped {img_name}")
            
    print("\n[Debug] Finished looping through all images.", flush=True)
    if len(mapping) > 0:
        print("[Debug] Attempting to open calibration_floor.json for writing...", flush=True)
        try:
            with open('calibration_floor.json', 'w') as f:
                json.dump(mapping, f, indent=4)
            print("\nCalibration saved to calibration_floor.json!", flush=True)
        except Exception as e:
            print(f"[Debug] Failed to save mapping: {e}")
    else:
        print("[Debug] No mapping to save.")
    
    print("[Debug] Calling sys.exit(0)...", flush=True)
    # Force script to end here since calibration is done
    os._exit(0)

# ==========================================
# HOMOGRAPHY & PIXEL MAPPING
# ==========================================

def generate_maps(left_pts, right_pts, center_pt, left_angle, right_angle, equi_shape):
    equi_h, equi_w = equi_shape[:2]
    map_x = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.float32)
    map_y = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.float32)
    mask = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.uint8)
    
    Yp, Xp = np.mgrid[0:PROJECTOR_RES[1], 0:PROJECTOR_RES[0]]
    wall_corners = np.array([[0,0], [1,0], [1,1], [0,1]], dtype=np.float32)
    
    # 1. PROCESS WALLS
    for pts, angle in [(left_pts, left_angle), (right_pts, right_angle)]:
        pts = np.array(pts, dtype=np.float32)
        
        H, _ = cv2.findHomography(pts, wall_corners)
        denom = H[2,0]*Xp + H[2,1]*Yp + H[2,2]
        denom[denom == 0] = 1e-6 
        U = (H[0,0]*Xp + H[0,1]*Yp + H[0,2]) / denom
        V = (H[1,0]*Xp + H[1,1]*Yp + H[1,2]) / denom
        
        x_local = (U - 0.5) * 2 * np.tan(np.radians(22.5))
        y_local = (0.5 - V) * 2 * np.tan(np.radians(V_FOV_DEG / 2))
        z_local = np.ones_like(U)
        
        theta = np.radians(angle + YAW_OFFSET)
        x_global = x_local * np.cos(theta) + z_local * np.sin(theta)
        y_global = y_local
        z_global = -x_local * np.sin(theta) + z_local * np.cos(theta)
        
        lon = np.arctan2(x_global, z_global)
        r = np.sqrt(x_global**2 + z_global**2)
        lat = np.arctan2(y_global, r)
        
        pixel_x = ((lon / (2 * np.pi)) + 0.5) * equi_w
        pixel_y = (0.5 - (lat / np.pi)) * equi_h
        
        # --- WALL OVERSHOOT & ALPHA BLENDING ---
        OVERSHOOT = 0.3  # Projects 30% higher than the top corners you clicked
        
        wall_mask_bool = (U >= 0) & (U <= 1) & (V >= -OVERSHOOT) & (V <= 1)
        
        # 1. Fade the top overshoot (V goes from 0 down to -OVERSHOOT)
        fade_top = np.clip((V + OVERSHOOT) / OVERSHOOT, 0, 1)
        
        wall_alpha = fade_top
        
        idx = wall_mask_bool
        map_x[idx] = pixel_x[idx]
        map_y[idx] = pixel_y[idx]
        
        mask[idx] = (wall_alpha[idx] * 255).astype(np.uint8)

    # 2. PROCESS FLOOR TRIANGLES
    if center_pt:
        camera_height = np.tan(np.radians(V_FOV_DEG / 2))
        
        alpha1 = np.radians(left_angle - 22.5 + YAW_OFFSET)
        alpha2 = np.radians(left_angle + 22.5 + YAW_OFFSET)
        alpha3 = np.radians(right_angle + 22.5 + YAW_OFFSET)
        
        P1_phys = [np.sin(alpha1), np.cos(alpha1)]
        P2_phys = [np.sin(alpha2), np.cos(alpha2)]
        P3_phys = [np.sin(alpha3), np.cos(alpha3)]
        P0_phys = [0, 0] 
        
        floor_phys = np.array([P1_phys, P2_phys, P3_phys, P0_phys], dtype=np.float32)
        floor_pix = np.array([left_pts[3], left_pts[2], right_pts[2], center_pt], dtype=np.float32)
        
        H_floor, _ = cv2.findHomography(floor_pix, floor_phys)
        
        denom_f = H_floor[2,0]*Xp + H_floor[2,1]*Yp + H_floor[2,2]
        denom_f[denom_f == 0] = 1e-6
        X_floor = (H_floor[0,0]*Xp + H_floor[0,1]*Yp + H_floor[0,2]) / denom_f
        Z_floor = (H_floor[1,0]*Xp + H_floor[1,1]*Yp + H_floor[1,2]) / denom_f
        
        Y_floor = -camera_height * np.ones_like(X_floor)
        
        lon_f = np.arctan2(X_floor, Z_floor)
        r_f = np.sqrt(X_floor**2 + Z_floor**2)
        lat_f = np.arctan2(Y_floor, r_f)
        
        pixel_x_f = ((lon_f / (2 * np.pi)) + 0.5) * equi_w
        pixel_y_f = (0.5 - (lat_f / np.pi)) * equi_h
        
        # --- FLOOR ALPHA BLENDING ---
        fade_center = np.clip((r_f - 0.3) / (0.8 - 0.3), 0, 1)
        
        def angular_diff(a, b):
            return (a - b + np.pi) % (2 * np.pi) - np.pi
            
        angle_f = np.arctan2(X_floor, Z_floor)
        dist_left = np.abs(angular_diff(angle_f, alpha1))
        dist_right = np.abs(angular_diff(angle_f, alpha3))
        
        EDGE_FADE_RAD = np.radians(8.0)
        fade_left = np.clip(dist_left / EDGE_FADE_RAD, 0, 1)
        fade_right = np.clip(dist_right / EDGE_FADE_RAD, 0, 1)
        
        floor_alpha = fade_center * fade_left * fade_right
        
        poly_mask_f = np.zeros((PROJECTOR_RES[1], PROJECTOR_RES[0]), dtype=np.uint8)
        tri1 = np.array([center_pt, left_pts[3], left_pts[2]], dtype=np.int32)
        tri2 = np.array([center_pt, right_pts[3], right_pts[2]], dtype=np.int32)
        cv2.fillPoly(poly_mask_f, [tri1, tri2], 1)
        
        idx_f = poly_mask_f == 1
        map_x[idx_f] = pixel_x_f[idx_f]
        map_y[idx_f] = pixel_y_f[idx_f]
        
        floor_alpha_255 = (floor_alpha * 255).astype(np.uint8)
        mask[idx_f] = floor_alpha_255[idx_f]

    return map_x, map_y, mask

def process_video(input_path, label):
    if not os.path.exists('calibration_floor.json'):
        print("Error: calibration_floor.json not found! Run calibration mode first.")
        return
        
    if not os.path.exists(input_path):
        print(f"Error: Input video '{input_path}' not found!")
        return
        
    with open('calibration_floor.json', 'r') as f:
        mapping = json.load(f)

    cap = cv2.VideoCapture(input_path)
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    equi_shape = (height, width, 3)
    
    projectors = []
    print("Pre-computing mathematical mappings (this takes a few seconds)...")
    for side in SIDES:
        img_name = side['img']
        if img_name not in mapping:
            continue
            
        print(f" -> Mapping {img_name}...")
        pts_left = mapping[img_name]['left_wall']
        pts_right = mapping[img_name]['right_wall']
        center_pt = mapping[img_name].get('center_floor')
        angle_left, angle_right = side['angles']
        
        map_x, map_y, mask = generate_maps(pts_left, pts_right, center_pt, angle_left, angle_right, equi_shape)
        
        # Dynamically generate output filename
        base_name = img_name.split('_')[0] # e.g. '1e2'
        out_filename = f"output_proj_{base_name}_{label}.mp4"
        
        out_vid = cv2.VideoWriter(out_filename, cv2.VideoWriter_fourcc(*'mp4v'), fps, PROJECTOR_RES)
        projectors.append({'writer': out_vid, 'map_x': map_x, 'map_y': map_y, 'mask': mask, 'name': out_filename})
        
    print(f"\nProcessing {input_path} into {len(projectors)} projector views...")
    frame_count = 0
    while True:
        ret, frame = cap.read()
        if not ret: break
        for proj in projectors:
            warped = cv2.remap(frame, proj['map_x'], proj['map_y'], cv2.INTER_LINEAR)
            
            alpha = (proj['mask'] / 255.0).astype(np.float32)
            alpha_3ch = cv2.merge([alpha, alpha, alpha])
            
            final_frame = (warped.astype(np.float32) * alpha_3ch).astype(np.uint8)
            proj['writer'].write(final_frame)
            
        frame_count += 1
        if frame_count % 10 == 0 or frame_count == total_frames:
            percent = (frame_count / total_frames) * 100
            print(f"\rRendering Video: {frame_count} / {total_frames} frames ({percent:.1f}%)", end="", flush=True)
            
    cap.release()
    for proj in projectors: proj['writer'].release()
    print("\nDone! Mapped videos are ready.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Projection Mapper with Floor")
    parser.add_argument("action", nargs="?", choices=['calibrate', 'process'], help="Action to perform: calibrate or process")
    parser.add_argument("-i", "--input", type=str, help="Path to input 360 video (required for processing)")
    parser.add_argument("-l", "--label", type=str, help="Label to append to output files (required for processing)")
    
    args = parser.parse_args()
    
    if args.action is None:
        choice = input("1. Calibrate Floor + Walls\n2. Process Video\nChoice: ").strip()
        if choice == '1':
            args.action = 'calibrate'
        elif choice == '2':
            args.action = 'process'
            args.input = input("Enter path to input 360 video: ").strip()
            args.label = input("Enter label to append to output files: ").strip()
        else:
            print("Invalid choice.")
            sys.exit(1)
            
    if args.action == "calibrate":
        run_calibration()
    elif args.action == "process":
        if not args.input or not args.label:
            print("Error: --input and --label are required for processing.")
            sys.exit(1)
        process_video(args.input, args.label)
