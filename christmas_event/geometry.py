"""Pure-Python 3x3 homography solver and Tresigallo room calibration loader."""

from enum import Enum
import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from config import (
    CALIBRATION_FILE_PATH,
    FLOOR_EDGE_FADE_DEG,
    FLOOR_FADE_INNER,
    FLOOR_FADE_OUTER,
    PROJECTOR_CONFIGS,
    PROJECTOR_HEIGHT,
    PROJECTOR_WIDTH,
    ProjectorCalibrationSpec,
    V_FOV_DEG,
    WALL_HALF_ANGLE_DEG,
    WALL_OVERSHOOT,
    YAW_OFFSET_DEG,
)


Point2D = Sequence[float]
Matrix3x3 = List[List[float]]

HOMOGRAPHY_MATRIX_SIZE = 8
PIVOT_EPSILON = 1e-12
IDENTITY_MATRIX: Matrix3x3 = [
    [1.0, 0.0, 0.0],
    [0.0, 1.0, 0.0],
    [0.0, 0.0, 1.0],
]
EMPTY_TRIANGLE: List[List[float]] = [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]]


class KeyVariant(Enum):
    """Selects which projector key family to read from a calibration JSON."""

    AUTO = "auto"
    NEW = "new"
    LEGACY = "legacy"


def _solve_linear_system(matrix: List[List[float]], rhs: List[float]) -> List[float]:
    """Solve an NxN linear system via Gaussian elimination with partial pivoting."""
    n = len(rhs)
    augmented = [list(matrix[row]) + [float(rhs[row])] for row in range(n)]

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(augmented[r][col]))
        if abs(augmented[pivot_row][col]) < PIVOT_EPSILON:
            raise ValueError("Singular point configuration in homography calculation.")

        if pivot_row != col:
            augmented[col], augmented[pivot_row] = augmented[pivot_row], augmented[col]

        pivot_val = augmented[col][col]
        for j in range(col, n + 1):
            augmented[col][j] /= pivot_val

        for row in range(n):
            if row == col:
                continue
            factor = augmented[row][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                augmented[row][j] -= factor * augmented[col][j]

    return [augmented[row][n] for row in range(n)]


def compute_homography(
    src_pts: Sequence[Point2D], dst_pts: Sequence[Point2D]
) -> Matrix3x3:
    """Compute a row-major 3x3 projective homography mapping src_pts -> dst_pts."""
    if len(src_pts) != 4 or len(dst_pts) != 4:
        raise ValueError("Homography requires exactly 4 source and 4 destination points.")

    rows: List[List[float]] = []
    rhs: List[float] = []

    for (x, y), (u, v) in zip(src_pts, dst_pts):
        xf, yf = float(x), float(y)
        uf, vf = float(u), float(v)
        rows.append([xf, yf, 1.0, 0.0, 0.0, 0.0, -uf * xf, -uf * yf])
        rhs.append(uf)
        rows.append([0.0, 0.0, 0.0, xf, yf, 1.0, -vf * xf, -vf * yf])
        rhs.append(vf)

    h_vec = _solve_linear_system(rows, rhs)
    return [
        [h_vec[0], h_vec[1], h_vec[2]],
        [h_vec[3], h_vec[4], h_vec[5]],
        [h_vec[6], h_vec[7], 1.0],
    ]


def to_column_major(mat: Matrix3x3) -> List[float]:
    """Flatten a 3x3 row-major matrix into column-major order for WebGL mat3 uniforms."""
    return [
        mat[0][0], mat[1][0], mat[2][0],
        mat[0][1], mat[1][1], mat[2][1],
        mat[0][2], mat[1][2], mat[2][2],
    ]


def apply_homography(mat: Matrix3x3, pt: Point2D) -> Tuple[float, float]:
    """Project a 2D point through a row-major 3x3 homography matrix."""
    x, y = float(pt[0]), float(pt[1])
    w = mat[2][0] * x + mat[2][1] * y + mat[2][2]
    if abs(w) < PIVOT_EPSILON:
        w = PIVOT_EPSILON
    u = (mat[0][0] * x + mat[0][1] * y + mat[0][2]) / w
    v = (mat[1][0] * x + mat[1][1] * y + mat[1][2]) / w
    return u, v


def _build_floor_homography(
    left_pts: Sequence[Point2D],
    right_pts: Sequence[Point2D],
    center_pt: Point2D,
    left_angle_deg: float,
    right_angle_deg: float,
) -> Tuple[Matrix3x3, float, float]:
    """Compute projector-to-floor-XZ homography matching projection_mapper_with_floor.py."""
    alpha1 = math.radians(left_angle_deg - WALL_HALF_ANGLE_DEG + YAW_OFFSET_DEG)
    alpha2 = math.radians(left_angle_deg + WALL_HALF_ANGLE_DEG + YAW_OFFSET_DEG)
    alpha3 = math.radians(right_angle_deg + WALL_HALF_ANGLE_DEG + YAW_OFFSET_DEG)

    p1_phys = (math.sin(alpha1), math.cos(alpha1))
    p2_phys = (math.sin(alpha2), math.cos(alpha2))
    p3_phys = (math.sin(alpha3), math.cos(alpha3))
    p0_phys = (0.0, 0.0)

    floor_phys = [p1_phys, p2_phys, p3_phys, p0_phys]
    floor_pix = [left_pts[3], left_pts[2], right_pts[2], center_pt]
    h_floor = compute_homography(floor_pix, floor_phys)

    return h_floor, alpha1, alpha3


def _resolve_entry_key(
    raw_mapping: Dict,
    spec: ProjectorCalibrationSpec,
    variant: KeyVariant,
) -> str:
    """Resolve the JSON key matching a projector id and requested key variant."""
    pid = spec.projector_id.value

    if variant == KeyVariant.NEW:
        candidates = [f"{pid}_new.png"]
    elif variant == KeyVariant.LEGACY:
        candidates = [f"{pid}.png"]
    else:
        candidates = [spec.calibration_key, f"{pid}_new.png", f"{pid}.png"]

    for key in candidates:
        if key in raw_mapping:
            return key

    # Last-resort prefix match only in AUTO mode for custom filenames.
    if variant == KeyVariant.AUTO:
        for key in raw_mapping:
            if key.startswith(pid):
                return key

    raise KeyError(
        f"No key found for projector '{pid}' (variant='{variant.value}'). "
        f"Available keys: {list(raw_mapping.keys())}"
    )


def _build_projector_entry(
    spec: ProjectorCalibrationSpec,
    entry_key: str,
    left_pts: Sequence[Point2D],
    right_pts: Sequence[Point2D],
    center_pt: Optional[Point2D],
) -> Dict:
    """Compute WebGL-ready homographies and metadata for a single projector."""
    wall_uv_corners = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]
    has_floor = center_pt is not None

    norm_left = [[float(p[0]), float(p[1])] for p in left_pts]
    norm_right = [[float(p[0]), float(p[1])] for p in right_pts]
    h_left = compute_homography(norm_left, wall_uv_corners)
    h_right = compute_homography(norm_right, wall_uv_corners)

    if has_floor and center_pt is not None:
        norm_center = [float(center_pt[0]), float(center_pt[1])]
        h_floor, alpha1, alpha3 = _build_floor_homography(
            norm_left,
            norm_right,
            norm_center,
            spec.left_angle_deg,
            spec.right_angle_deg,
        )
        # Floor polygons replicate tri1 and tri2 from projection_mapper_with_floor.py.
        tri1 = [norm_center, norm_left[3], norm_left[2]]
        tri2 = [norm_center, norm_right[3], norm_right[2]]
    else:
        norm_center = [0.0, 0.0]
        h_floor = IDENTITY_MATRIX
        alpha1 = 0.0
        alpha3 = 0.0
        tri1 = EMPTY_TRIANGLE
        tri2 = EMPTY_TRIANGLE

    return {
        "id": spec.projector_id.value,
        "calibration_key": entry_key,
        "has_floor": has_floor,
        "left_angle_deg": spec.left_angle_deg,
        "right_angle_deg": spec.right_angle_deg,
        "left_wall": norm_left,
        "right_wall": norm_right,
        "center_floor": norm_center,
        "tri1": tri1,
        "tri2": tri2,
        "alpha1_rad": alpha1,
        "alpha3_rad": alpha3,
        "h_left": h_left,
        "h_right": h_right,
        "h_floor": h_floor,
        "h_left_col": to_column_major(h_left),
        "h_right_col": to_column_major(h_right),
        "h_floor_col": to_column_major(h_floor),
    }


def _find_projector_spec(projector_id: str) -> ProjectorCalibrationSpec:
    """Look up ProjectorCalibrationSpec by string projector ID."""
    for spec in PROJECTOR_CONFIGS:
        if spec.projector_id.value == projector_id:
            return spec
    raise KeyError(f"Unknown projector ID: '{projector_id}'")


def update_projector_corners(
    calibration_data: Dict[str, Dict],
    projector_id: str,
    left_wall: Sequence[Point2D],
    right_wall: Sequence[Point2D],
    center_floor: Optional[Point2D] = None,
) -> Dict[str, Dict]:
    """Recompute homographies for one projector after live corner tweaks."""
    spec = _find_projector_spec(projector_id)
    existing = calibration_data["projectors"][projector_id]

    effective_center = center_floor
    if effective_center is None and existing.get("has_floor"):
        effective_center = existing.get("center_floor")

    updated_entry = _build_projector_entry(
        spec=spec,
        entry_key=existing["calibration_key"],
        left_pts=left_wall,
        right_pts=right_wall,
        center_pt=effective_center,
    )
    calibration_data["projectors"][projector_id] = updated_entry
    return calibration_data


def save_calibration_json(
    calibration_data: Dict[str, Dict],
    output_path: Path,
) -> Path:
    """Export current live corners to a standard calibration JSON file."""
    export_dict: Dict[str, Dict] = {}
    for spec in PROJECTOR_CONFIGS:
        pid = spec.projector_id.value
        proj = calibration_data["projectors"][pid]
        entry: Dict[str, object] = {
            "left_wall": [[round(p[0]), round(p[1])] for p in proj["left_wall"]],
            "right_wall": [[round(p[0]), round(p[1])] for p in proj["right_wall"]],
        }
        if proj.get("has_floor"):
            cf = proj["center_floor"]
            entry["center_floor"] = [round(cf[0]), round(cf[1])]
        export_dict[proj["calibration_key"]] = entry

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(export_dict, fh, indent=4)

    return output_path


def load_projector_calibrations(
    calibration_path: Path = CALIBRATION_FILE_PATH,
    variant: KeyVariant = KeyVariant.AUTO,
    wall_overshoot: Optional[float] = None,
) -> Dict[str, Dict]:
    """Load a calibration JSON (walls+floor or walls-only) into WebGL-ready data."""
    if not calibration_path.exists():
        raise FileNotFoundError(f"Calibration file not found: {calibration_path}")

    with calibration_path.open("r", encoding="utf-8") as cal_file:
        raw_mapping = json.load(cal_file)

    projectors: Dict[str, Dict] = {}
    for spec in PROJECTOR_CONFIGS:
        entry_key = _resolve_entry_key(raw_mapping, spec, variant)
        entry = raw_mapping[entry_key]
        projectors[spec.projector_id.value] = _build_projector_entry(
            spec=spec,
            entry_key=entry_key,
            left_pts=entry["left_wall"],
            right_pts=entry["right_wall"],
            center_pt=entry.get("center_floor"),
        )

    any_floor = any(proj["has_floor"] for proj in projectors.values())
    effective_overshoot = (
        float(wall_overshoot)
        if wall_overshoot is not None
        else (WALL_OVERSHOOT if any_floor else 0.0)
    )

    return {
        "calibration_file": str(calibration_path.name),
        "key_variant": variant.value,
        "constants": {
            "projector_width": PROJECTOR_WIDTH,
            "projector_height": PROJECTOR_HEIGHT,
            "v_fov_deg": V_FOV_DEG,
            "yaw_offset_deg": YAW_OFFSET_DEG,
            "wall_half_angle_deg": WALL_HALF_ANGLE_DEG,
            "wall_overshoot": effective_overshoot,
            "floor_fade_inner": FLOOR_FADE_INNER,
            "floor_fade_outer": FLOOR_FADE_OUTER,
            "floor_edge_fade_rad": math.radians(FLOOR_EDGE_FADE_DEG),
            "camera_height": math.tan(math.radians(V_FOV_DEG / 2.0)),
        },
        "projectors": projectors,
    }
