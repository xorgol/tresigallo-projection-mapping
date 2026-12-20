/**
 * Shared WebGL2 calibrated Christmas projection renderer and WebSocket state client.
 *
 * Evaluates exact calibrated wall homographies and floor triangles from
 * calibration_floor.json in a single 60 fps fragment shader pass, rendering a
 * continuous 360-degree winter sky, aurora, falling snow, 6 animated sound-object
 * emblems with motion trails, and the live controller reticle.
 */

export const PROJECTOR_IDS = ["1e2", "3e4", "5e6", "7e8"];

const KIND_INDEX_MAP = Object.freeze({
    sleigh_bells: 0,
    fireplace: 1,
    church_carillon: 2,
    music_box: 3,
    winter_wind: 4,
    choir_pad: 5,
});

const MAX_OBJECTS = 6;
const TRAIL_POINTS_PER_OBJECT = 6;
const TRAIL_MIN_MOVE_DEG = 0.8;
const WS_RECONNECT_DELAY_MS = 1000;
const DEG_TO_RAD = Math.PI / 180.0;

const VERTEX_SHADER_SRC = `#version 300 es
in vec2 a_pos;
void main() {
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
`;

const FRAGMENT_SHADER_SRC = `#version 300 es
precision highp float;

#define MAX_OBJECTS 6
#define TRAIL_LEN 6
#define PI 3.14159265359
#define TWO_PI 6.28318530718

uniform vec2 u_resolution;
uniform float u_time;

uniform float u_projWidth;
uniform float u_projHeight;
uniform float u_tanHalfWall;
uniform float u_tanHalfVFov;
uniform float u_yawOffsetRad;
uniform float u_wallOvershoot;
uniform float u_floorFadeInner;
uniform float u_floorFadeOuter;
uniform float u_floorEdgeFadeRad;
uniform float u_cameraHeight;

uniform mat3 u_hLeft;
uniform mat3 u_hRight;
uniform mat3 u_hFloor;
uniform float u_hasFloor;
uniform float u_leftAngleRad;
uniform float u_rightAngleRad;
uniform float u_alpha1Rad;
uniform float u_alpha3Rad;
uniform vec2 u_tri1[3];
uniform vec2 u_tri2[3];
uniform vec2 u_leftPoly[4];
uniform vec2 u_rightPoly[4];

uniform float u_snowIntensity;
uniform float u_auroraIntensity;
uniform float u_blackout;
uniform float u_roomYawOffsetRad;
uniform float u_azimuthSign;
uniform float u_showWireframe;

uniform vec4 u_objPosKind[MAX_OBJECTS];     // (lonRad, latRad, kindIdx, energy)
uniform vec4 u_objColorActive[MAX_OBJECTS]; // (r, g, b, isActive)
uniform vec2 u_trails[MAX_OBJECTS * TRAIL_LEN]; // (lonRad, latRad)
uniform vec4 u_cursorInfo;                  // (lonRad, latRad, visible, grabbedIdx)

uniform sampler2D u_videoTex;
uniform float u_videoActive;
uniform float u_videoStereoMode;            // 0 = mono, 1 = top_bottom, 2 = side_by_side
uniform float u_videoYawOffsetRad;
uniform float u_videoOverlayObjects;

out vec4 fragColor;

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float noise2(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float amp = 0.5;
    for (int i = 0; i < 4; i++) {
        v += amp * noise2(p);
        p *= 2.03;
        amp *= 0.5;
    }
    return v;
}

float cross2(vec2 a, vec2 b) {
    return a.x * b.y - a.y * b.x;
}

bool pointInTriangle(vec2 p, vec2 a, vec2 b, vec2 c) {
    float c1 = cross2(b - a, p - a);
    float c2 = cross2(c - b, p - b);
    float c3 = cross2(a - c, p - c);
    bool hasNeg = (c1 < 0.0) || (c2 < 0.0) || (c3 < 0.0);
    bool hasPos = (c1 > 0.0) || (c2 > 0.0) || (c3 > 0.0);
    return !(hasNeg && hasPos);
}

float distToSegment(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0);
    return length(pa - ba * h);
}

vec3 sphericalToDir(float lon, float lat) {
    float cl = cos(lat);
    return normalize(vec3(cl * sin(lon), sin(lat), cl * cos(lon)));
}

float angularDiff(float a, float b) {
    return mod(a - b + PI, TWO_PI) - PI;
}

vec3 renderChristmasEnvironment(vec3 dir, float lon, float lat, bool isFloor) {
    // Deep winter night sky gradient transitioning to moonlit snow ground.
    float horizonBlend = smoothstep(-0.32, 0.42, lat);
    vec3 groundCol = vec3(0.04, 0.07, 0.14);
    vec3 horizonCol = vec3(0.06, 0.14, 0.28);
    vec3 zenithCol = vec3(0.012, 0.024, 0.07);
    vec3 col = mix(horizonCol, zenithCol, smoothstep(0.0, 0.65, max(lat, 0.0)));
    if (isFloor || lat < -0.15) {
        col = mix(groundCol, col, smoothstep(-0.45, -0.10, lat));
    }

    // Subtle twinkling stars on upper walls.
    if (lat > -0.05) {
        vec2 starGrid = vec2(lon / TWO_PI * 140.0, lat / PI * 70.0);
        vec2 cell = floor(starGrid);
        vec2 f = fract(starGrid) - 0.5;
        float rnd = hash21(cell);
        if (rnd > 0.86) {
            vec2 offset = vec2(hash21(cell + 13.7), hash21(cell + 29.3)) - 0.5;
            float d = length(f - offset * 0.55);
            float twinkle = 0.6 + 0.4 * sin(u_time * (1.8 + rnd * 3.0) + rnd * 40.0);
            float star = smoothstep(0.14, 0.0, d) * twinkle * smoothstep(-0.04, 0.18, lat);
            col += vec3(0.85, 0.92, 1.0) * star * 0.85;
        }
    }

    // Undulating aurora borealis ribbons across the upper hemisphere.
    if (u_auroraIntensity > 0.01 && lat > -0.05) {
        float wave1 = sin(lon * 3.0 + u_time * 0.22 + fbm(vec2(lon * 2.0, u_time * 0.09)) * 2.4);
        float band1 = exp(-pow((lat - (0.30 + 0.09 * wave1)) * 7.5, 2.0));
        float wave2 = cos(lon * 2.0 - u_time * 0.17 + 1.2);
        float band2 = exp(-pow((lat - (0.42 + 0.07 * wave2)) * 8.5, 2.0));
        float shimmer = 0.55 + 0.45 * fbm(vec2(lon * 5.0 + u_time * 0.15, lat * 4.0));
        vec3 auroraA = vec3(0.08, 0.82, 0.55) * band1;
        vec3 auroraB = vec3(0.38, 0.28, 0.88) * band2;
        col += (auroraA + auroraB) * shimmer * u_auroraIntensity * 0.55;
    }

    // Distant snowy pine forest silhouette along the lower wall perimeter.
    if (!isFloor && lat > -0.34 && lat < 0.04) {
        float treeFreq = lon * 24.0;
        float treeIdx = floor(treeFreq);
        float treePhase = fract(treeFreq) - 0.5;
        float treeHeight = -0.18 + 0.11 * hash21(vec2(treeIdx, 7.1));
        float coneWidth = max(0.0, (treeHeight - lat) * 1.9);
        float inTree = step(abs(treePhase), coneWidth) * step(lat, treeHeight);
        vec3 pineCol = vec3(0.018, 0.045, 0.055);
        col = mix(col, pineCol, inTree * 0.85);
    }

    // Gentle moonlit frost ripples on the floor.
    if (isFloor) {
        float frost = fbm(vec2(lon * 3.0, lat * 6.0) + u_time * 0.03);
        col += vec3(0.06, 0.11, 0.20) * frost * 0.55;
    }

    // Multi-layer 3D falling snow wrapping seamlessly around all 8 walls and floor.
    if (u_snowIntensity > 0.01) {
        float snowAcc = 0.0;
        for (int layer = 0; layer < 3; layer++) {
            float fl = float(layer);
            float scaleX = 28.0 + fl * 18.0;
            float scaleY = 14.0 + fl * 9.0;
            float speed = 0.55 + fl * 0.28;
            float drift = sin(u_time * 0.5 + fl * 2.1 + lat * 4.0) * 0.35;
            vec2 p = vec2((lon / TWO_PI) * scaleX + drift, (lat / PI) * scaleY + u_time * speed);
            vec2 cell = floor(p);
            vec2 f = fract(p) - 0.5;
            float h = hash21(cell + fl * 17.3);
            if (h > 0.52) {
                vec2 jitter = (vec2(hash21(cell + 3.1), hash21(cell + 9.7)) - 0.5) * 0.65;
                float r = length(f - jitter);
                float radius = (0.14 - fl * 0.025);
                snowAcc += smoothstep(radius, 0.0, r) * (0.65 - fl * 0.15);
            }
        }
        col += vec3(0.88, 0.94, 1.0) * snowAcc * u_snowIntensity * 0.75;
    }

    return col;
}

vec3 renderObjectEmblem(vec2 p, int kind, vec3 baseCol, float energy, float isGrabbed) {
    float r = length(p);
    float angle = atan(p.y, p.x);
    float pulse = 0.85 + 0.30 * energy;

    // Soft ambient radial glow.
    float glow = exp(-r * 6.5) * (0.55 + 0.45 * energy);
    vec3 col = baseCol * glow;

    if (kind == 0) {
        // Sleigh Bells: twin bright golden orbs + starburst jingle rays.
        float d1 = length(p - vec2(-0.045, 0.01));
        float d2 = length(p - vec2(0.045, -0.01));
        float bells = smoothstep(0.038, 0.012, d1) + smoothstep(0.038, 0.012, d2);
        float rays = pow(abs(cos(angle * 4.0 + u_time * 3.0)), 10.0) * exp(-r * 9.0);
        col += baseCol * (bells * 1.1 + rays * (0.5 + energy));
    } else if (kind == 1) {
        // Fireplace: dancing warm flame tongue + rising ember sparks.
        float sway = sin(p.y * 28.0 - u_time * 7.5) * 0.018 * smoothstep(-0.04, 0.12, p.y);
        vec2 fp = vec2(p.x - sway, p.y * 0.75 + 0.02);
        float flameDist = length(fp * vec2(1.4, 0.9));
        float outerFlame = smoothstep(0.11, 0.02, flameDist);
        float innerCore = smoothstep(0.055, 0.0, length(fp - vec2(0.0, -0.015)));
        col += vec3(1.0, 0.35, 0.08) * outerFlame * pulse;
        col += vec3(1.0, 0.92, 0.55) * innerCore * 1.3;
    } else if (kind == 2) {
        // Church Carillon: luminous chime ring + expanding harmonic ripples.
        float ripple = fract(u_time * 0.65);
        float ring1 = exp(-pow((r - ripple * 0.20) * 55.0, 2.0)) * (1.0 - ripple);
        float bellBody = smoothstep(0.055, 0.015, length(p * vec2(1.2, 0.85)));
        float crossRays = exp(-abs(p.x) * 45.0) * exp(-abs(p.y) * 14.0)
                        + exp(-abs(p.y) * 45.0) * exp(-abs(p.x) * 14.0);
        col += baseCol * (bellBody * 1.1 + ring1 * 0.95 + crossRays * 0.75);
    } else if (kind == 3) {
        // Music Box: rotating 6-pointed crystal snowflake / star.
        float rot = angle + u_time * 0.7;
        float starShape = 0.055 + 0.038 * cos(rot * 6.0);
        float flake = smoothstep(starShape, starShape - 0.022, r);
        float core = smoothstep(0.028, 0.0, r);
        col += baseCol * (flake * 0.95) + vec3(1.0) * core * 0.9;
    } else if (kind == 4) {
        // Winter Wind: swirling icy spiral ribbons.
        float spiral = sin(angle * 2.0 - r * 32.0 + u_time * 3.8);
        float swirl = smoothstep(0.25, 0.95, spiral) * exp(-r * 7.0);
        float core = smoothstep(0.035, 0.0, r);
        col += baseCol * (swirl * 1.15 + core * 0.85);
    } else {
        // Angelic Choir Pad: ethereal concentric halo rings & soft aura.
        float halo = exp(-pow((r - 0.085) * 48.0, 2.0)) * (0.7 + 0.3 * sin(u_time * 2.0));
        float innerHalo = exp(-pow((r - 0.045) * 60.0, 2.0));
        float core = smoothstep(0.032, 0.0, r);
        col += baseCol * (halo + innerHalo * 0.9) + vec3(1.0, 0.95, 1.0) * core * 0.9;
    }

    // Highlight ring when grabbed by the controller.
    if (isGrabbed > 0.5) {
        float grabPulse = 0.145 + 0.015 * sin(u_time * 8.0);
        float grabRing = exp(-pow((r - grabPulse) * 65.0, 2.0));
        col += vec3(1.0, 0.92, 0.45) * grabRing * 1.4;
    }

    return col;
}

vec3 renderObjectsAndCursor(vec3 dir) {
    vec3 acc = vec3(0.0);

    for (int i = 0; i < MAX_OBJECTS; i++) {
        vec4 info = u_objPosKind[i];
        vec4 colAct = u_objColorActive[i];
        if (colAct.a < 0.05) {
            continue;
        }

        // Render shimmering motion trail behind the sound object.
        for (int tIdx = 0; tIdx < TRAIL_LEN; tIdx++) {
            vec2 tr = u_trails[i * TRAIL_LEN + tIdx];
            vec3 trDir = sphericalToDir(tr.x, tr.y);
            float dTrail = acos(clamp(dot(dir, trDir), -1.0, 1.0));
            float fade = float(TRAIL_LEN - tIdx) / float(TRAIL_LEN);
            float dotGlow = exp(-dTrail * 38.0) * fade * 0.24;
            acc += colAct.rgb * dotGlow;
        }

        vec3 objDir = sphericalToDir(info.x, info.y);
        float cosAng = dot(dir, objDir);
        if (cosAng < 0.55) {
            continue;
        }

        vec3 upRef = abs(objDir.y) > 0.98 ? vec3(0.0, 0.0, 1.0) : vec3(0.0, 1.0, 0.0);
        vec3 tRight = normalize(cross(upRef, objDir));
        vec3 tUp = cross(objDir, tRight);
        vec2 localXY = vec2(dot(dir, tRight), dot(dir, tUp)) / max(cosAng, 0.25);

        float isGrabbed = (abs(u_cursorInfo.w - float(i)) < 0.25) ? 1.0 : 0.0;
        acc += renderObjectEmblem(localXY, int(info.z + 0.5), colAct.rgb, info.w, isGrabbed);
    }

    // Render live controller reticle across walls & floor.
    if (u_cursorInfo.z > 0.5) {
        vec3 curDir = sphericalToDir(u_cursorInfo.x, u_cursorInfo.y);
        float cosCur = dot(dir, curDir);
        if (cosCur > 0.75) {
            vec3 upRef = abs(curDir.y) > 0.98 ? vec3(0.0, 0.0, 1.0) : vec3(0.0, 1.0, 0.0);
            vec3 tRight = normalize(cross(upRef, curDir));
            vec3 tUp = cross(curDir, tRight);
            vec2 cp = vec2(dot(dir, tRight), dot(dir, tUp)) / max(cosCur, 0.25);
            float r = length(cp);

            bool hasGrab = u_cursorInfo.w >= -0.25;
            vec3 reticleCol = hasGrab ? vec3(1.0, 0.85, 0.25) : vec3(0.25, 0.95, 1.0);

            float outerRing = exp(-pow((r - 0.11) * 75.0, 2.0));
            float crossX = exp(-abs(cp.y) * 90.0) * smoothstep(0.14, 0.04, abs(cp.x)) * step(0.045, abs(cp.x));
            float crossY = exp(-abs(cp.x) * 90.0) * smoothstep(0.14, 0.04, abs(cp.y)) * step(0.045, abs(cp.y));
            float centerDot = smoothstep(0.018, 0.0, r);

            acc += reticleCol * (outerRing + 0.85 * (crossX + crossY) + centerDot);
        }
    }

    return acc;
}

float computeWireframeOverlay(vec2 pix) {
    if (u_showWireframe < 0.5) {
        return 0.0;
    }
    float dMin = 1e6;
    for (int i = 0; i < 4; i++) {
        int next = (i + 1) % 4;
        dMin = min(dMin, distToSegment(pix, u_leftPoly[i], u_leftPoly[next]));
        dMin = min(dMin, distToSegment(pix, u_rightPoly[i], u_rightPoly[next]));
    }
    if (u_hasFloor > 0.5) {
        for (int i = 0; i < 3; i++) {
            int next = (i + 1) % 3;
            dMin = min(dMin, distToSegment(pix, u_tri1[i], u_tri1[next]));
            dMin = min(dMin, distToSegment(pix, u_tri2[i], u_tri2[next]));
        }
    }
    return smoothstep(3.5, 1.0, dMin);
}

void main() {
    vec2 uvNorm = gl_FragCoord.xy / u_resolution;
    float xp = uvNorm.x * u_projWidth;
    float yp = (1.0 - uvNorm.y) * u_projHeight;
    vec2 pix = vec2(xp, yp);
    vec3 pHomog = vec3(xp, yp, 1.0);

    bool matched = false;
    bool isFloor = false;
    float surfaceAlpha = 0.0;
    vec3 rayDir = vec3(0.0, 0.0, 1.0);

    // 1. Check Left Wall homography + overshoot fade
    vec3 qLeft = u_hLeft * pHomog;
    float wLeft = abs(qLeft.z) < 1e-6 ? 1e-6 : qLeft.z;
    vec2 uvLeft = qLeft.xy / wLeft;
    if (uvLeft.x >= 0.0 && uvLeft.x <= 1.0 && uvLeft.y >= -u_wallOvershoot && uvLeft.y <= 1.0) {
        matched = true;
        surfaceAlpha = (u_wallOvershoot > 1e-4)
            ? clamp((uvLeft.y + u_wallOvershoot) / u_wallOvershoot, 0.0, 1.0)
            : 1.0;
        float xLocal = (uvLeft.x - 0.5) * 2.0 * u_tanHalfWall;
        float yLocal = (0.5 - uvLeft.y) * 2.0 * u_tanHalfVFov;
        float theta = u_leftAngleRad + u_yawOffsetRad;
        rayDir = normalize(vec3(
            xLocal * cos(theta) + sin(theta),
            yLocal,
            -xLocal * sin(theta) + cos(theta)
        ));
    }

    // 2. Check Right Wall homography + overshoot fade
    if (!matched) {
        vec3 qRight = u_hRight * pHomog;
        float wRight = abs(qRight.z) < 1e-6 ? 1e-6 : qRight.z;
        vec2 uvRight = qRight.xy / wRight;
        if (uvRight.x >= 0.0 && uvRight.x <= 1.0 && uvRight.y >= -u_wallOvershoot && uvRight.y <= 1.0) {
            matched = true;
            surfaceAlpha = (u_wallOvershoot > 1e-4)
                ? clamp((uvRight.y + u_wallOvershoot) / u_wallOvershoot, 0.0, 1.0)
                : 1.0;
            float xLocal = (uvRight.x - 0.5) * 2.0 * u_tanHalfWall;
            float yLocal = (0.5 - uvRight.y) * 2.0 * u_tanHalfVFov;
            float theta = u_rightAngleRad + u_yawOffsetRad;
            rayDir = normalize(vec3(
                xLocal * cos(theta) + sin(theta),
                yLocal,
                -xLocal * sin(theta) + cos(theta)
            ));
        }
    }

    // 3. Check Floor Triangles + center/edge alpha blending (when present in JSON)
    if (!matched && u_hasFloor > 0.5) {
        bool inFloor = pointInTriangle(pix, u_tri1[0], u_tri1[1], u_tri1[2])
                    || pointInTriangle(pix, u_tri2[0], u_tri2[1], u_tri2[2]);
        if (inFloor) {
            vec3 qFloor = u_hFloor * pHomog;
            float wFloor = abs(qFloor.z) < 1e-6 ? 1e-6 : qFloor.z;
            float xFloor = qFloor.x / wFloor;
            float zFloor = qFloor.y / wFloor;
            float rFloor = length(vec2(xFloor, zFloor));

            float fadeCenter = clamp((rFloor - u_floorFadeInner) / (u_floorFadeOuter - u_floorFadeInner), 0.0, 1.0);
            float angleF = atan(xFloor, zFloor);
            float distLeft = abs(angularDiff(angleF, u_alpha1Rad));
            float distRight = abs(angularDiff(angleF, u_alpha3Rad));
            float fadeLeft = clamp(distLeft / u_floorEdgeFadeRad, 0.0, 1.0);
            float fadeRight = clamp(distRight / u_floorEdgeFadeRad, 0.0, 1.0);

            matched = true;
            isFloor = true;
            surfaceAlpha = fadeCenter * fadeLeft * fadeRight;
            rayDir = normalize(vec3(xFloor, -u_cameraHeight, zFloor));
        }
    }

    vec3 outCol = vec3(0.0);
    if (matched && u_blackout < 0.999) {
        float lon = atan(rayDir.x, rayDir.z);
        float lat = asin(clamp(rayDir.y, -1.0, 1.0));
        if (u_videoActive > 0.5) {
            float uEq = fract((lon + u_videoYawOffsetRad) / TWO_PI + 0.5);
            float vEq = clamp(0.5 - (lat / PI), 0.0, 1.0);
            if (u_videoStereoMode > 0.5 && u_videoStereoMode < 1.5) {
                vEq *= 0.5;
            } else if (u_videoStereoMode >= 1.5) {
                uEq *= 0.5;
            }
            vec3 vidCol = texture(u_videoTex, vec2(uEq, vEq)).rgb;
            if (u_videoOverlayObjects > 0.5) {
                vidCol += renderObjectsAndCursor(rayDir);
            }
            outCol = vidCol * surfaceAlpha * (1.0 - u_blackout);
        } else {
            vec3 env = renderChristmasEnvironment(rayDir, lon, lat, isFloor);
            vec3 objs = renderObjectsAndCursor(rayDir);
            outCol = (env + objs) * surfaceAlpha * (1.0 - u_blackout);
        }
    }

    float wire = computeWireframeOverlay(pix);
    outCol = mix(outCol, vec3(0.0, 0.95, 0.85), wire * 0.85);

    fragColor = vec4(clamp(outCol, 0.0, 1.0), 1.0);
}
`;


function compileShader(gl, type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        const log = gl.getShaderInfoLog(shader);
        gl.deleteShader(shader);
        throw new Error(`Shader compile error: ${log}`);
    }
    return shader;
}


function createProgram(gl, vertSrc, fragSrc) {
    const vert = compileShader(gl, gl.VERTEX_SHADER, vertSrc);
    const frag = compileShader(gl, gl.FRAGMENT_SHADER, fragSrc);
    const prog = gl.createProgram();
    gl.attachShader(prog, vert);
    gl.attachShader(prog, frag);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        const log = gl.getProgramInfoLog(prog);
        gl.deleteProgram(prog);
        throw new Error(`Program link error: ${log}`);
    }
    return prog;
}


function hexToRgbNormalized(hexStr) {
    const clean = (hexStr || "#FFFFFF").replace("#", "");
    const num = parseInt(clean, 16);
    if (Number.isNaN(num)) {
        return [1.0, 1.0, 1.0];
    }
    return [
        ((num >> 16) & 255) / 255.0,
        ((num >> 8) & 255) / 255.0,
        (num & 255) / 255.0,
    ];
}


const VIDEO_STEREO_MODE_MAP = Object.freeze({
    mono: 0.0,
    top_bottom: 1.0,
    side_by_side: 2.0,
});

const VIDEO_HARD_SEEK_DRIFT_SEC = 0.14;
const VIDEO_RATE_TRIM_THRESHOLD_SEC = 0.035;
const VIDEO_RATE_TRIM_GAIN = 0.5;
const VIDEO_RATE_MIN = 0.95;
const VIDEO_RATE_MAX = 1.05;


export class ProjectorRenderer {
    /**
     * WebGL2 fragment-shader projection mapper for one physical projector.
     */
    constructor(canvas, projectorId, calibrationPayload) {
        this.canvas = canvas;
        this.projectorId = projectorId;
        this.calibration = calibrationPayload;
        this.showWireframe = false;

        const gl = canvas.getContext("webgl2", {
            alpha: false,
            antialias: false,
            powerPreference: "high-performance",
        });
        if (!gl) {
            throw new Error("WebGL2 is required for real-time projection mapping.");
        }
        this.gl = gl;

        this.program = createProgram(gl, VERTEX_SHADER_SRC, FRAGMENT_SHADER_SRC);
        this._initQuadGeometry();
        this._initVideoTexture();
        this._cacheUniformLocations();
        this._uploadStaticCalibration();
    }

    _initVideoTexture() {
        const gl = this.gl;
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texImage2D(
            gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0,
            gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255])
        );
        this.videoTex = tex;
    }

    updateVideoFrame(videoEl) {
        if (!videoEl || videoEl.readyState < 2) {
            return false;
        }
        const gl = this.gl;
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.videoTex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, videoEl);
        return true;
    }

    _initQuadGeometry() {
        const gl = this.gl;
        const vao = gl.createVertexArray();
        gl.bindVertexArray(vao);

        const vbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        const verts = new Float32Array([
            -1.0, -1.0,
             3.0, -1.0,
            -1.0,  3.0,
        ]);
        gl.bufferData(gl.ARRAY_BUFFER, verts, gl.STATIC_DRAW);

        const posLoc = gl.getAttribLocation(this.program, "a_pos");
        gl.enableVertexAttribArray(posLoc);
        gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);
        this.vao = vao;
    }

    _cacheUniformLocations() {
        const gl = this.gl;
        const p = this.program;
        const names = [
            "u_resolution", "u_time", "u_projWidth", "u_projHeight",
            "u_tanHalfWall", "u_tanHalfVFov", "u_yawOffsetRad",
            "u_wallOvershoot", "u_floorFadeInner", "u_floorFadeOuter",
            "u_floorEdgeFadeRad", "u_cameraHeight",
            "u_hLeft", "u_hRight", "u_hFloor", "u_hasFloor",
            "u_leftAngleRad", "u_rightAngleRad", "u_alpha1Rad", "u_alpha3Rad",
            "u_tri1", "u_tri2", "u_leftPoly", "u_rightPoly",
            "u_snowIntensity", "u_auroraIntensity", "u_blackout",
            "u_roomYawOffsetRad", "u_azimuthSign", "u_showWireframe",
            "u_objPosKind", "u_objColorActive", "u_trails", "u_cursorInfo",
            "u_videoTex", "u_videoActive", "u_videoStereoMode",
            "u_videoYawOffsetRad", "u_videoOverlayObjects",
        ];
        this.uniforms = {};
        for (const name of names) {
            this.uniforms[name] = gl.getUniformLocation(p, name);
        }
    }

    _uploadStaticCalibration() {
        const gl = this.gl;
        const c = this.calibration.constants;
        const proj = this.calibration.projectors[this.projectorId];
        if (!proj) {
            throw new Error(`Missing calibration for projector '${this.projectorId}'.`);
        }

        gl.useProgram(this.program);
        gl.uniform1f(this.uniforms.u_projWidth, c.projector_width);
        gl.uniform1f(this.uniforms.u_projHeight, c.projector_height);
        gl.uniform1f(this.uniforms.u_tanHalfWall, Math.tan(c.wall_half_angle_deg * DEG_TO_RAD));
        gl.uniform1f(this.uniforms.u_tanHalfVFov, Math.tan(c.v_fov_deg * 0.5 * DEG_TO_RAD));
        gl.uniform1f(this.uniforms.u_yawOffsetRad, c.yaw_offset_deg * DEG_TO_RAD);
        gl.uniform1f(this.uniforms.u_wallOvershoot, c.wall_overshoot);
        gl.uniform1f(this.uniforms.u_floorFadeInner, c.floor_fade_inner);
        gl.uniform1f(this.uniforms.u_floorFadeOuter, c.floor_fade_outer);
        gl.uniform1f(this.uniforms.u_floorEdgeFadeRad, c.floor_edge_fade_rad);
        gl.uniform1f(this.uniforms.u_cameraHeight, c.camera_height);

        gl.uniformMatrix3fv(this.uniforms.u_hLeft, false, new Float32Array(proj.h_left_col));
        gl.uniformMatrix3fv(this.uniforms.u_hRight, false, new Float32Array(proj.h_right_col));
        gl.uniformMatrix3fv(this.uniforms.u_hFloor, false, new Float32Array(proj.h_floor_col));
        gl.uniform1f(this.uniforms.u_hasFloor, proj.has_floor === false ? 0.0 : 1.0);

        gl.uniform1f(this.uniforms.u_leftAngleRad, proj.left_angle_deg * DEG_TO_RAD);
        gl.uniform1f(this.uniforms.u_rightAngleRad, proj.right_angle_deg * DEG_TO_RAD);
        gl.uniform1f(this.uniforms.u_alpha1Rad, proj.alpha1_rad);
        gl.uniform1f(this.uniforms.u_alpha3Rad, proj.alpha3_rad);

        gl.uniform2fv(this.uniforms.u_tri1, new Float32Array(proj.tri1.flat()));
        gl.uniform2fv(this.uniforms.u_tri2, new Float32Array(proj.tri2.flat()));
        gl.uniform2fv(this.uniforms.u_leftPoly, new Float32Array(proj.left_wall.flat()));
        gl.uniform2fv(this.uniforms.u_rightPoly, new Float32Array(proj.right_wall.flat()));
    }

    setWireframeVisible(visible) {
        this.showWireframe = Boolean(visible);
    }

    updateCalibration(newCalibration) {
        this.calibration = newCalibration;
        this._uploadStaticCalibration();
    }

    render(timeSec, stateSnapshot, trailHistory, videoEl = null) {
        const gl = this.gl;
        const w = this.canvas.width;
        const h = this.canvas.height;
        if (w <= 0 || h <= 0) {
            return;
        }

        gl.viewport(0, 0, w, h);
        gl.useProgram(this.program);
        gl.bindVertexArray(this.vao);

        const videoState = stateSnapshot.video || null;
        const videoMode = Boolean(
            videoState && videoState.mode === "video_360" && videoState.status === "ready"
        );
        const hasVideoFrame = videoMode && this.updateVideoFrame(videoEl);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.videoTex);
        gl.uniform1i(this.uniforms.u_videoTex, 0);
        gl.uniform1f(this.uniforms.u_videoActive, hasVideoFrame ? 1.0 : 0.0);
        const stereoKey = videoState ? videoState.stereo_layout : "mono";
        gl.uniform1f(this.uniforms.u_videoStereoMode, VIDEO_STEREO_MODE_MAP[stereoKey] ?? 0.0);
        const videoYawDeg = videoState ? (videoState.yaw_offset_deg || 0.0) : 0.0;
        gl.uniform1f(this.uniforms.u_videoYawOffsetRad, videoYawDeg * DEG_TO_RAD);
        gl.uniform1f(
            this.uniforms.u_videoOverlayObjects,
            videoState && videoState.overlay_objects ? 1.0 : 0.0
        );

        const scene = stateSnapshot.scene;
        const azimuthSign = scene.azimuth_direction === "inverted" ? 1.0 : -1.0;
        const roomYawDeg = scene.room_yaw_offset_deg || 0.0;

        gl.uniform2f(this.uniforms.u_resolution, w, h);
        gl.uniform1f(this.uniforms.u_time, timeSec);
        gl.uniform1f(this.uniforms.u_snowIntensity, scene.snow_intensity);
        gl.uniform1f(this.uniforms.u_auroraIntensity, scene.aurora_intensity);
        gl.uniform1f(this.uniforms.u_blackout, scene.blackout ? 1.0 : 0.0);
        gl.uniform1f(this.uniforms.u_roomYawOffsetRad, roomYawDeg * DEG_TO_RAD);
        gl.uniform1f(this.uniforms.u_azimuthSign, azimuthSign);
        const showWire = Boolean(this.showWireframe || scene.show_wireframe);
        gl.uniform1f(this.uniforms.u_showWireframe, showWire ? 1.0 : 0.0);

        const posKindArr = new Float32Array(MAX_OBJECTS * 4);
        const colActArr = new Float32Array(MAX_OBJECTS * 4);
        const trailArr = new Float32Array(MAX_OBJECTS * TRAIL_POINTS_PER_OBJECT * 2);

        const objects = stateSnapshot.objects || [];
        let grabbedIdx = -1.0;
        const grabbedId = stateSnapshot.cursor ? stateSnapshot.cursor.grabbed_id : null;

        for (let i = 0; i < Math.min(objects.length, MAX_OBJECTS); i++) {
            const obj = objects[i];
            if (grabbedId && obj.id === grabbedId) {
                grabbedIdx = i;
            }

            const lonRad = (azimuthSign * obj.azimuth + roomYawDeg) * DEG_TO_RAD;
            const latRad = obj.elevation * DEG_TO_RAD;
            const kindIdx = KIND_INDEX_MAP[obj.kind] ?? 0;

            posKindArr[i * 4 + 0] = lonRad;
            posKindArr[i * 4 + 1] = latRad;
            posKindArr[i * 4 + 2] = kindIdx;
            posKindArr[i * 4 + 3] = obj.energy ?? 0.5;

            const rgb = hexToRgbNormalized(obj.color);
            colActArr[i * 4 + 0] = rgb[0];
            colActArr[i * 4 + 1] = rgb[1];
            colActArr[i * 4 + 2] = rgb[2];
            colActArr[i * 4 + 3] = obj.muted ? 0.12 : 1.0;

            const history = trailHistory.get(obj.id) || [];
            for (let t = 0; t < TRAIL_POINTS_PER_OBJECT; t++) {
                const pt = history[t] || { azimuth: obj.azimuth, elevation: obj.elevation };
                const tLon = (azimuthSign * pt.azimuth + roomYawDeg) * DEG_TO_RAD;
                const tLat = pt.elevation * DEG_TO_RAD;
                const base = (i * TRAIL_POINTS_PER_OBJECT + t) * 2;
                trailArr[base + 0] = tLon;
                trailArr[base + 1] = tLat;
            }
        }

        const cur = stateSnapshot.cursor || { visible: false, azimuth: 0, elevation: 0 };
        const curLonRad = (azimuthSign * cur.azimuth + roomYawDeg) * DEG_TO_RAD;
        const curLatRad = cur.elevation * DEG_TO_RAD;

        gl.uniform4fv(this.uniforms.u_objPosKind, posKindArr);
        gl.uniform4fv(this.uniforms.u_objColorActive, colActArr);
        gl.uniform2fv(this.uniforms.u_trails, trailArr);
        gl.uniform4f(
            this.uniforms.u_cursorInfo,
            curLonRad,
            curLatRad,
            cur.visible ? 1.0 : 0.0,
            grabbedIdx
        );

        gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
}


export class ProjectorStateClient {
    /**
     * Auto-reconnecting WebSocket client tracking live state and object trails.
     */
    constructor(onStateUpdate, onConnectionChange, onCalibrationUpdate) {
        this.onStateUpdate = onStateUpdate;
        this.onConnectionChange = onConnectionChange;
        this.onCalibrationUpdate = onCalibrationUpdate;
        this.latestState = null;
        this.trailHistory = new Map();
        this.ws = null;
        this.wsPort = 8091;
        this._closed = false;
    }

    async start() {
        const resp = await fetch("/api/state");
        const initial = await resp.json();
        this.wsPort = initial.ws_port || 8091;
        this._ingestState(initial);
        this._connectWebSocket();
    }

    _connectWebSocket() {
        if (this._closed) {
            return;
        }
        const proto = window.location.protocol === "https:" ? "wss" : "ws";
        const url = `${proto}://${window.location.hostname}:${this.wsPort}`;
        const ws = new WebSocket(url);
        this.ws = ws;

        ws.onopen = () => {
            if (this.onConnectionChange) {
                this.onConnectionChange(true);
            }
        };

        ws.onmessage = (event) => {
            try {
                const payload = JSON.parse(event.data);
                if (payload.type === "calibration" && payload.calibration) {
                    if (this.onCalibrationUpdate) {
                        this.onCalibrationUpdate(payload.calibration);
                    }
                    return;
                }
                this._ingestState(payload);
            } catch (_) {
                // Ignore malformed frames
            }
        };

        ws.onclose = () => {
            if (this.onConnectionChange) {
                this.onConnectionChange(false);
            }
            if (!this._closed) {
                window.setTimeout(() => this._connectWebSocket(), WS_RECONNECT_DELAY_MS);
            }
        };

        ws.onerror = () => {
            ws.close();
        };
    }

    _ingestState(state) {
        this.latestState = state;
        for (const obj of state.objects || []) {
            let list = this.trailHistory.get(obj.id);
            if (!list) {
                list = [];
                this.trailHistory.set(obj.id, list);
            }
            const head = list[0];
            const moved = !head
                || Math.abs(head.azimuth - obj.azimuth) > TRAIL_MIN_MOVE_DEG
                || Math.abs(head.elevation - obj.elevation) > TRAIL_MIN_MOVE_DEG;
            if (moved) {
                list.unshift({ azimuth: obj.azimuth, elevation: obj.elevation });
                if (list.length > TRAIL_POINTS_PER_OBJECT) {
                    list.length = TRAIL_POINTS_PER_OBJECT;
                }
            }
        }
        if (this.onStateUpdate) {
            this.onStateUpdate(state);
        }
    }

    sendCommand(cmd) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify(cmd));
            return;
        }
        fetch("/api/command", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(cmd),
        }).catch(() => {});
    }

    close() {
        this._closed = true;
        if (this.ws) {
            this.ws.close();
        }
    }
}


export class SyncedVideoController {
    /**
     * Hidden muted HTML5 video player locked to server sync_epoch and position_sec.
     */
    constructor() {
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.preload = "auto";
        video.crossOrigin = "anonymous";
        video.style.display = "none";
        document.body.appendChild(video);

        this.videoEl = video;
        this.currentUrl = "";
        this.lastSyncEpoch = -1;
    }

    sync(videoState) {
        const video = this.videoEl;
        if (!videoState || videoState.status !== "ready" || !videoState.video_url) {
            if (!video.paused) {
                video.pause();
            }
            return;
        }

        // Load new MP4 source when the operator switches videos.
        if (videoState.video_url !== this.currentUrl) {
            this.currentUrl = videoState.video_url;
            this.lastSyncEpoch = -1;
            video.src = videoState.video_url;
            video.load();
        }

        video.loop = Boolean(videoState.loop);

        const shouldPlay = videoState.mode === "video_360" && Boolean(videoState.playing);
        const epochChanged = videoState.sync_epoch !== this.lastSyncEpoch;

        if (epochChanged) {
            this.lastSyncEpoch = videoState.sync_epoch;
            const targetTime = Math.max(0.0, videoState.position_sec || 0.0);
            if (video.readyState >= 1) {
                try {
                    video.currentTime = targetTime;
                } catch (_) {
                    // Ignore transient seek before metadata settles
                }
            }
            video.playbackRate = 1.0;
            if (shouldPlay) {
                video.play().catch(() => {});
            } else if (!video.paused) {
                video.pause();
            }
            return;
        }

        if (!shouldPlay) {
            if (!video.paused) {
                video.pause();
            }
            return;
        }

        if (video.paused && video.readyState >= 2) {
            video.play().catch(() => {});
            return;
        }

        // Apply gentle drift compensation during steady playback.
        if (video.readyState >= 2) {
            const drift = (videoState.position_sec || 0.0) - video.currentTime;
            if (Math.abs(drift) > VIDEO_HARD_SEEK_DRIFT_SEC) {
                try {
                    video.currentTime = Math.max(0.0, videoState.position_sec || 0.0);
                } catch (_) {
                    // Ignore transient seek failure
                }
                video.playbackRate = 1.0;
            } else if (Math.abs(drift) > VIDEO_RATE_TRIM_THRESHOLD_SEC) {
                const rate = 1.0 + drift * VIDEO_RATE_TRIM_GAIN;
                video.playbackRate = Math.max(VIDEO_RATE_MIN, Math.min(VIDEO_RATE_MAX, rate));
            } else if (video.playbackRate !== 1.0) {
                video.playbackRate = 1.0;
            }
        }
    }
}
