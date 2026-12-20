/**
 * Interactive Touch + Gamepad + Web Audio 3D HRTF controller for the
 * Tresigallo Christmas soundscape and real-time 4-projector mapping.
 */

import { ProjectorStateClient } from "/shared_projection.js";

const DEG_TO_RAD = Math.PI / 180.0;
const RAD_TO_DEG = 180.0 / Math.PI;
const WALL_COUNT = 8;
const MIN_ELEVATION_DEG = -65.0;
const MAX_ELEVATION_DEG = 55.0;
const RADAR_INNER_RATIO = 0.20;
const RADAR_OUTER_RATIO = 0.86;
const PICK_RADIUS_PX = 28.0;
const GAMEPAD_DEADZONE = 0.16;
const GAMEPAD_AZ_SPEED_DEG_S = 115.0;
const GAMEPAD_EL_SPEED_DEG_S = 75.0;
const GAMEPAD_GAIN_SPEED_DB_S = 22.0;

const ICON_SYMBOL = Object.freeze({
    sleigh_bells: "🔔",
    fireplace: "🔥",
    church_carillon: "✨",
    music_box: "❄️",
    winter_wind: "🌬️",
    choir_pad: "👼",
});

const dom = {
    wsStatus: document.getElementById("wsStatus"),
    gpStatus: document.getElementById("gpStatus"),
    audioPreviewBtn: document.getElementById("audioPreviewBtn"),
    radarCanvas: document.getElementById("radarCanvas"),
    selectedTitle: document.getElementById("selectedTitle"),
    selElSlider: document.getElementById("selElSlider"),
    selElVal: document.getElementById("selElVal"),
    selGainSlider: document.getElementById("selGainSlider"),
    selGainVal: document.getElementById("selGainVal"),
    selSpeedSlider: document.getElementById("selSpeedSlider"),
    selSpeedVal: document.getElementById("selSpeedVal"),
    selMuteBtn: document.getElementById("selMuteBtn"),
    selSoloBtn: document.getElementById("selSoloBtn"),
    selOrbitBtn: document.getElementById("selOrbitBtn"),
    objectsGrid: document.getElementById("objectsGrid"),
    presetsRow: document.getElementById("presetsRow"),
    snowSlider: document.getElementById("snowSlider"),
    snowVal: document.getElementById("snowVal"),
    auroraSlider: document.getElementById("auroraSlider"),
    auroraVal: document.getElementById("auroraVal"),
    blackoutBtn: document.getElementById("blackoutBtn"),
    yawSlider: document.getElementById("yawSlider"),
    yawVal: document.getElementById("yawVal"),
    azDirSelect: document.getElementById("azDirSelect"),
    oscIpInput: document.getElementById("oscIpInput"),
    oscPortInput: document.getElementById("oscPortInput"),
    oscFmtSelect: document.getElementById("oscFmtSelect"),
    applyOscBtn: document.getElementById("applyOscBtn"),
    calProjTabs: document.getElementById("calProjTabs"),
    calLinkSeam: document.getElementById("calLinkSeam"),
    calWireBtn: document.getElementById("calWireBtn"),
    calResetBtn: document.getElementById("calResetBtn"),
    calCanvas: document.getElementById("calCanvas"),
    calCornerLabel: document.getElementById("calCornerLabel"),
    calXInput: document.getElementById("calXInput"),
    calYInput: document.getElementById("calYInput"),
    calSourceFile: document.getElementById("calSourceFile"),
    calSaveName: document.getElementById("calSaveName"),
    calSaveBtn: document.getElementById("calSaveBtn"),
    calSaveStatus: document.getElementById("calSaveStatus"),
    calFileSelect: document.getElementById("calFileSelect"),
    calLoadBtn: document.getElementById("calLoadBtn"),
    modeChristmasBtn: document.getElementById("modeChristmasBtn"),
    modeVideoBtn: document.getElementById("modeVideoBtn"),
    videoStatusBanner: document.getElementById("videoStatusBanner"),
    videoStatusText: document.getElementById("videoStatusText"),
    videoMetaText: document.getElementById("videoMetaText"),
    videoDropzone: document.getElementById("videoDropzone"),
    videoFileInput: document.getElementById("videoFileInput"),
    videoUploadWrap: document.getElementById("videoUploadWrap"),
    videoUploadLabel: document.getElementById("videoUploadLabel"),
    videoUploadPct: document.getElementById("videoUploadPct"),
    videoUploadFill: document.getElementById("videoUploadFill"),
    videoLibrarySelect: document.getElementById("videoLibrarySelect"),
    videoPathInput: document.getElementById("videoPathInput"),
    videoLoadBtn: document.getElementById("videoLoadBtn"),
    videoRefreshBtn: document.getElementById("videoRefreshBtn"),
    allraLayoutSelect: document.getElementById("allraLayoutSelect"),
    biduleOrderSelect: document.getElementById("biduleOrderSelect"),
    audioDeviceSelect: document.getElementById("audioDeviceSelect"),
    audioOffsetInput: document.getElementById("audioOffsetInput"),
    audioCustomWrap: document.getElementById("audioCustomWrap"),
    audioCustomInput: document.getElementById("audioCustomInput"),
    biduleOscIpInput: document.getElementById("biduleOscIpInput"),
    biduleOscPortInput: document.getElementById("biduleOscPortInput"),
    videoAutoLaunchChk: document.getElementById("videoAutoLaunchChk"),
    launchBiduleBtn: document.getElementById("launchBiduleBtn"),
    biduleFileReadout: document.getElementById("biduleFileReadout"),
    videoPlayBtn: document.getElementById("videoPlayBtn"),
    videoPauseBtn: document.getElementById("videoPauseBtn"),
    videoRestartBtn: document.getElementById("videoRestartBtn"),
    videoStopBtn: document.getElementById("videoStopBtn"),
    videoLoopBtn: document.getElementById("videoLoopBtn"),
    videoTimeLabel: document.getElementById("videoTimeLabel"),
    videoSeekSlider: document.getElementById("videoSeekSlider"),
    videoStereoSelect: document.getElementById("videoStereoSelect"),
    videoYawSlider: document.getElementById("videoYawSlider"),
    videoYawVal: document.getElementById("videoYawVal"),
    videoOverlayChk: document.getElementById("videoOverlayChk"),
};

let client = null;
let selectedId = "sleigh_bells";
let draggingPointerId = null;
let presetsRendered = false;
let cardsRendered = false;
let oscFieldsSynced = false;
let videoFieldsSynced = false;
let isSeekingVideo = false;
const cardElements = new Map();

// Gamepad & Keyboard reticle state
let reticleAz = 0.0;
let reticleEl = 10.0;
const prevGamepadButtons = {};
const heldKeys = new Set();


class LocalSpatialAudioPreview {
    /**
     * Web Audio API HRTF 3D spatial preview playing the 6 looping Christmas WAV stems.
     */
    constructor() {
        this.ctx = null;
        this.nodes = new Map();
        this.enabled = false;
        this.loading = false;
    }

    async toggle(objects) {
        if (this.loading) {
            return;
        }

        if (this.enabled && this.ctx) {
            await this.ctx.suspend();
            this.enabled = false;
            dom.audioPreviewBtn.textContent = "Enable 3D Audio Preview";
            dom.audioPreviewBtn.classList.remove("active");
            return;
        }

        if (this.ctx && this.ctx.state === "suspended") {
            await this.ctx.resume();
            this.enabled = true;
            dom.audioPreviewBtn.textContent = "3D Audio Preview: ON";
            dom.audioPreviewBtn.classList.add("active");
            return;
        }

        this.loading = true;
        dom.audioPreviewBtn.textContent = "Loading 6 WAV Stems…";

        try {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            this.ctx = new AudioCtx();
            if (this.ctx.listener.positionX) {
                this.ctx.listener.positionX.value = 0;
                this.ctx.listener.positionY.value = 0;
                this.ctx.listener.positionZ.value = 0;
                this.ctx.listener.forwardX.value = 0;
                this.ctx.listener.forwardY.value = 0;
                this.ctx.listener.forwardZ.value = -1;
                this.ctx.listener.upX.value = 0;
                this.ctx.listener.upY.value = 1;
                this.ctx.listener.upZ.value = 0;
            }

            await Promise.all(objects.map((obj) => this._loadStem(obj)));
            this.enabled = true;
            this.updatePositions(objects);
            dom.audioPreviewBtn.textContent = "3D Audio Preview: ON";
            dom.audioPreviewBtn.classList.add("active");
        } catch (err) {
            dom.audioPreviewBtn.textContent = `Audio Error (${err.message})`;
        } finally {
            this.loading = false;
        }
    }

    async _loadStem(obj) {
        const resp = await fetch(`/audio/${obj.audio_file}`);
        const arrayBuf = await resp.arrayBuffer();
        const audioBuf = await this.ctx.decodeAudioData(arrayBuf);

        const source = this.ctx.createBufferSource();
        source.buffer = audioBuf;
        source.loop = true;

        const gainNode = this.ctx.createGain();
        const panner = this.ctx.createPanner();
        panner.panningModel = "HRTF";
        panner.distanceModel = "inverse";
        panner.refDistance = 1.0;

        source.connect(gainNode);
        gainNode.connect(panner);
        panner.connect(this.ctx.destination);
        source.start(0);

        this.nodes.set(obj.id, { gainNode, panner });
    }

    updatePositions(objects) {
        if (!this.ctx || !this.enabled) {
            return;
        }
        const now = this.ctx.currentTime;
        for (const obj of objects) {
            const entry = this.nodes.get(obj.id);
            if (!entry) {
                continue;
            }
            const az = obj.azimuth * DEG_TO_RAD;
            const el = obj.elevation * DEG_TO_RAD;
            const cosEl = Math.cos(el);
            // IEM +az = Left -> Web Audio -X = Left, -Z = Front, +Y = Up.
            const x = -cosEl * Math.sin(az);
            const y = Math.sin(el);
            const z = -cosEl * Math.cos(az);

            if (entry.panner.positionX) {
                entry.panner.positionX.setTargetAtTime(x, now, 0.03);
                entry.panner.positionY.setTargetAtTime(y, now, 0.03);
                entry.panner.positionZ.setTargetAtTime(z, now, 0.03);
            } else {
                entry.panner.setPosition(x, y, z);
            }

            const linGain = obj.muted ? 0.0 : Math.pow(10.0, obj.gain_db / 20.0) * 0.45;
            entry.gainNode.gain.setTargetAtTime(linGain, now, 0.03);
        }
    }
}

const audioPreview = new LocalSpatialAudioPreview();


function wrapAzimuth(deg) {
    return ((deg + 180.0) % 360.0 + 360.0) % 360.0 - 180.0;
}

function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
}

function radarGeometry() {
    const size = dom.radarCanvas.width;
    const cx = size * 0.5;
    const cy = size * 0.5;
    const maxR = size * 0.46;
    return { size, cx, cy, maxR };
}

function sphericalToRadarXY(azDeg, elDeg, azimuthDirection) {
    const { cx, cy, maxR } = radarGeometry();
    // Map elevation [MAX_EL..MIN_EL] linearly to radius [INNER..OUTER] so floor is outer ring.
    const elNorm = 1.0 - (elDeg - MIN_ELEVATION_DEG) / (MAX_ELEVATION_DEG - MIN_ELEVATION_DEG);
    const rRatio = RADAR_INNER_RATIO + clamp(elNorm, 0.0, 1.0) * (RADAR_OUTER_RATIO - RADAR_INNER_RATIO);
    const r = rRatio * maxR;

    // On radar: top (up) = Front 0 deg. Standard IEM +az is Left (counter-clockwise).
    const sign = azimuthDirection === "inverted" ? 1.0 : -1.0;
    const angle = sign * azDeg * DEG_TO_RAD;
    return {
        x: cx + r * Math.sin(angle),
        y: cy - r * Math.cos(angle),
    };
}

function radarXYToSpherical(px, py, azimuthDirection) {
    const { cx, cy, maxR } = radarGeometry();
    const dx = px - cx;
    const dy = py - cy;
    const r = Math.hypot(dx, dy);
    const angle = Math.atan2(dx, -dy);
    const sign = azimuthDirection === "inverted" ? 1.0 : -1.0;
    const azDeg = wrapAzimuth(sign * angle * RAD_TO_DEG);

    const rRatio = clamp(r / maxR, RADAR_INNER_RATIO, RADAR_OUTER_RATIO);
    const elNorm = (rRatio - RADAR_INNER_RATIO) / (RADAR_OUTER_RATIO - RADAR_INNER_RATIO);
    const elDeg = MIN_ELEVATION_DEG + (1.0 - elNorm) * (MAX_ELEVATION_DEG - MIN_ELEVATION_DEG);
    return { azimuth: azDeg, elevation: elDeg };
}

function drawRadar(state) {
    const canvas = dom.radarCanvas;
    const ctx = canvas.getContext("2d");
    const { size, cx, cy, maxR } = radarGeometry();

    ctx.clearRect(0, 0, size, size);

    // Subtle radial night-sky glow
    const bgGrad = ctx.createRadialGradient(cx, cy, 8, cx, cy, maxR);
    bgGrad.addColorStop(0, "#10203d");
    bgGrad.addColorStop(1, "#060912");
    ctx.fillStyle = bgGrad;
    ctx.beginPath();
    ctx.arc(cx, cy, maxR * 1.03, 0, Math.PI * 2);
    ctx.fill();

    // Octagonal 8-wall perimeter (walls centered every 45 deg, seams at +-22.5)
    ctx.strokeStyle = "#2b426b";
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let i = 0; i <= WALL_COUNT; i++) {
        const theta = (i * 45.0 - 22.5) * DEG_TO_RAD;
        const x = cx + maxR * 0.94 * Math.sin(theta);
        const y = cy - maxR * 0.94 * Math.cos(theta);
        if (i === 0) {
            ctx.moveTo(x, y);
        } else {
            ctx.lineTo(x, y);
        }
    }
    ctx.stroke();

    // Wall sector spokes and W1..W8 labels
    ctx.font = "600 11px -apple-system, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let i = 0; i < WALL_COUNT; i++) {
        const seamAngle = (i * 45.0 - 22.5) * DEG_TO_RAD;
        ctx.strokeStyle = "rgba(72, 202, 228, 0.16)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(cx + maxR * 0.94 * Math.sin(seamAngle), cy - maxR * 0.94 * Math.cos(seamAngle));
        ctx.stroke();

        const labelAngle = i * 45.0 * DEG_TO_RAD;
        const lx = cx + maxR * 1.01 * Math.sin(labelAngle);
        const ly = cy - maxR * 1.01 * Math.cos(labelAngle);
        ctx.fillStyle = i === 0 ? "#ffd166" : "#718bb5";
        ctx.fillText(i === 0 ? "FRONT 0°" : `W${i + 1}`, lx, ly);
    }

    // Elevation reference rings (+30°, 0° Horizon, -30°)
    const azDir = state.scene.azimuth_direction;
    for (const [elMark, label] of [[30, "+30°"], [0, "0° Wall"], [-30, "-30° Floor"]]) {
        const elNorm = 1.0 - (elMark - MIN_ELEVATION_DEG) / (MAX_ELEVATION_DEG - MIN_ELEVATION_DEG);
        const r = (RADAR_INNER_RATIO + elNorm * (RADAR_OUTER_RATIO - RADAR_INNER_RATIO)) * maxR;
        ctx.strokeStyle = elMark === 0 ? "rgba(255, 209, 102, 0.25)" : "rgba(130, 160, 210, 0.15)";
        ctx.setLineDash(elMark === 0 ? [] : [4, 4]);
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = "rgba(155, 180, 215, 0.65)";
        ctx.fillText(label, cx, cy - r + 9);
    }

    // Draw live controller reticle if visible
    const cur = state.cursor;
    if (cur && cur.visible) {
        const cpt = sphericalToRadarXY(cur.azimuth, cur.elevation, azDir);
        ctx.strokeStyle = cur.grabbed_id ? "#ffd166" : "#48cae4";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(cpt.x, cpt.y, 18, 0, Math.PI * 2);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(cpt.x - 24, cpt.y);
        ctx.lineTo(cpt.x + 24, cpt.y);
        ctx.moveTo(cpt.x, cpt.y - 24);
        ctx.lineTo(cpt.x, cpt.y + 24);
        ctx.stroke();
    }

    // Draw sound object tokens
    for (const obj of state.objects || []) {
        const pt = sphericalToRadarXY(obj.azimuth, obj.elevation, azDir);
        const isSel = obj.id === selectedId;
        const isGrab = cur && cur.grabbed_id === obj.id;
        const radius = isSel ? 17 : 14;

        ctx.save();
        ctx.globalAlpha = obj.muted ? 0.38 : 1.0;

        // Glow halo
        ctx.fillStyle = obj.color;
        ctx.shadowColor = obj.color;
        ctx.shadowBlur = isGrab ? 20 : 12;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;

        if (isSel || isGrab) {
            ctx.strokeStyle = isGrab ? "#fff" : "#ffd166";
            ctx.lineWidth = 2.5;
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, radius + 4, 0, Math.PI * 2);
            ctx.stroke();
        }

        ctx.fillStyle = "#080b14";
        ctx.font = "bold 12px -apple-system, sans-serif";
        ctx.fillText(String(obj.channel), pt.x, pt.y + 0.5);

        ctx.fillStyle = "#e6eef8";
        ctx.font = "600 10px -apple-system, sans-serif";
        ctx.fillText(obj.name.split(" ")[0], pt.x, pt.y + radius + 11);
        ctx.restore();
    }
}


function syncUiFromState(state) {
    drawRadar(state);
    audioPreview.updatePositions(state.objects || []);

    const objects = state.objects || [];
    if (!objects.some((o) => o.id === selectedId) && objects.length > 0) {
        selectedId = objects[0].id;
    }

    // Render presets once
    if (!presetsRendered && state.presets) {
        presetsRendered = true;
        dom.presetsRow.innerHTML = "";
        for (const p of state.presets) {
            const btn = document.createElement("button");
            btn.className = "btn";
            btn.textContent = p.label;
            btn.addEventListener("click", () => {
                client.sendCommand({ action: "apply_preset", preset_id: p.id });
            });
            dom.presetsRow.appendChild(btn);
        }
    }

    // Create sound object cards once, then update values in-place to preserve click targets at 60 Hz.
    if (!cardsRendered && objects.length > 0) {
        cardsRendered = true;
        dom.objectsGrid.innerHTML = "";
        for (const obj of objects) {
            const card = document.createElement("div");
            card.className = "obj-card";
            card.innerHTML = `
                <div class="obj-head">
                    <span class="obj-title">
                        <span class="swatch" style="background:${obj.color}"></span>
                        ${ICON_SYMBOL[obj.kind] || "•"} Ch${obj.channel}: ${obj.name}
                    </span>
                </div>
                <div class="obj-coords"></div>
                <div class="obj-actions">
                    <button class="mini-btn" data-act="mute">Mute</button>
                    <button class="mini-btn" data-act="solo">Solo</button>
                    <button class="mini-btn" data-act="orbit">Orbit</button>
                </div>
            `;

            card.addEventListener("click", (e) => {
                const actBtn = e.target.closest("[data-act]");
                selectedId = obj.id;
                const liveObj = client.latestState?.objects?.find((o) => o.id === obj.id);
                if (!actBtn || !liveObj) {
                    if (client.latestState) {
                        syncUiFromState(client.latestState);
                    }
                    return;
                }
                const act = actBtn.dataset.act;
                if (act === "mute") {
                    client.sendCommand({ action: "update_object", id: obj.id, muted: !liveObj.muted });
                } else if (act === "solo") {
                    client.sendCommand({ action: "solo_object", id: obj.id });
                } else if (act === "orbit") {
                    client.sendCommand({ action: "update_object", id: obj.id, auto_orbit: !liveObj.auto_orbit });
                }
            });

            dom.objectsGrid.appendChild(card);
            cardElements.set(obj.id, {
                card,
                coords: card.querySelector(".obj-coords"),
                muteBtn: card.querySelector('[data-act="mute"]'),
                orbitBtn: card.querySelector('[data-act="orbit"]'),
            });
        }
    }

    for (const obj of objects) {
        const refs = cardElements.get(obj.id);
        if (!refs) {
            continue;
        }
        refs.card.className = `obj-card${obj.id === selectedId ? " selected" : ""}${obj.muted ? " muted" : ""}`;
        refs.coords.textContent = `Az ${obj.azimuth.toFixed(1)}° | El ${obj.elevation.toFixed(1)}° | ${obj.gain_db.toFixed(1)} dB`;
        refs.muteBtn.className = `mini-btn ${obj.muted ? "mute-on" : ""}`;
        refs.muteBtn.textContent = obj.muted ? "MUTED" : "Mute";
        refs.orbitBtn.className = `mini-btn ${obj.auto_orbit ? "on" : ""}`;
    }

    // Update selected object sliders when not actively dragging slider
    const sel = objects.find((o) => o.id === selectedId);
    if (sel) {
        dom.selectedTitle.textContent = `Ch ${sel.channel}: ${sel.name} (Az ${sel.azimuth.toFixed(1)}°, El ${sel.elevation.toFixed(1)}°)`;
        if (document.activeElement !== dom.selElSlider) {
            dom.selElSlider.value = sel.elevation;
        }
        dom.selElVal.textContent = `${Math.round(sel.elevation)}°`;

        if (document.activeElement !== dom.selGainSlider) {
            dom.selGainSlider.value = sel.gain_db;
        }
        dom.selGainVal.textContent = `${sel.gain_db.toFixed(1)} dB`;

        if (document.activeElement !== dom.selSpeedSlider) {
            dom.selSpeedSlider.value = sel.orbit_speed;
        }
        dom.selSpeedVal.textContent = `${Math.round(sel.orbit_speed)}°/s`;

        dom.selMuteBtn.classList.toggle("danger", sel.muted);
        dom.selMuteBtn.textContent = sel.muted ? "Unmute" : "Mute";
        dom.selOrbitBtn.classList.toggle("active", sel.auto_orbit);
    }

    // Update scene controls
    const sc = state.scene;
    if (document.activeElement !== dom.snowSlider) {
        dom.snowSlider.value = sc.snow_intensity;
    }
    dom.snowVal.textContent = `${Math.round(sc.snow_intensity * 100)}%`;

    if (document.activeElement !== dom.auroraSlider) {
        dom.auroraSlider.value = sc.aurora_intensity;
    }
    dom.auroraVal.textContent = `${Math.round(sc.aurora_intensity * 100)}%`;

    if (document.activeElement !== dom.yawSlider) {
        dom.yawSlider.value = sc.room_yaw_offset_deg;
    }
    dom.yawVal.textContent = `${Math.round(sc.room_yaw_offset_deg)}°`;
    dom.azDirSelect.value = sc.azimuth_direction;

    dom.blackoutBtn.textContent = sc.blackout ? "Restore Projection (BLACKOUT ON)" : "Blackout Projectors";
    dom.blackoutBtn.classList.toggle("gold", sc.blackout);

    if (!oscFieldsSynced && state.osc) {
        oscFieldsSynced = true;
        dom.oscIpInput.value = state.osc.ip;
        dom.oscPortInput.value = state.osc.port;
        dom.oscFmtSelect.value = state.osc.format;
    }

    if (state.video) {
        syncVideoUiFromState(state.video);
    }
}


function formatDuration(sec) {
    const safe = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(safe / 60);
    const s = safe % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
}


function syncVideoUiFromState(video) {
    const isVideoMode = video.mode === "video_360";
    dom.modeChristmasBtn.classList.toggle("active", !isVideoMode);
    dom.modeVideoBtn.classList.toggle("active", isVideoMode);

    dom.videoStatusBanner.className = `status-banner ${video.status === "ready" || video.status === "preparing" || video.status === "error" ? video.status : ""}`;
    dom.videoStatusText.textContent = video.status_message || "No 360° video loaded.";

    if (video.status === "ready") {
        const orderLabel = video.ambisonic_order > 0
            ? `${video.ambisonic_order}OA (${video.audio_channels}ch)`
            : `${video.audio_channels}ch`;
        dom.videoMetaText.textContent = `${video.width}×${video.height} • ${orderLabel} • ${formatDuration(video.duration_sec)}`;
    } else {
        dom.videoMetaText.textContent = video.status.toUpperCase();
    }

    dom.biduleFileReadout.textContent = video.bidule_name
        ? `Bidule patch: ${video.bidule_name} (${video.bidule_launched ? "launched" : "generated"})`
        : "Bidule patch: —";

    dom.videoPlayBtn.classList.toggle("active", Boolean(video.playing));
    dom.videoPauseBtn.classList.toggle("active", video.status === "ready" && !video.playing && video.position_sec > 0.05);
    dom.videoLoopBtn.classList.toggle("active", Boolean(video.loop));
    dom.videoLoopBtn.textContent = video.loop ? "Loop: ON" : "Loop: OFF";

    const dur = Math.max(0, video.duration_sec || 0);
    const pos = Math.max(0, Math.min(dur || video.position_sec || 0, video.position_sec || 0));
    dom.videoTimeLabel.textContent = `${formatDuration(pos)} / ${formatDuration(dur)}`;
    if (!isSeekingVideo) {
        dom.videoSeekSlider.max = dur > 0 ? dur : 100;
        dom.videoSeekSlider.value = pos;
    }

    if (document.activeElement !== dom.videoStereoSelect) {
        dom.videoStereoSelect.value = video.stereo_layout || "mono";
    }
    if (document.activeElement !== dom.videoYawSlider) {
        dom.videoYawSlider.value = video.yaw_offset_deg || 0;
    }
    dom.videoYawVal.textContent = `${Math.round(video.yaw_offset_deg || 0)}°`;
    dom.videoOverlayChk.checked = Boolean(video.overlay_objects);

    if (!videoFieldsSynced) {
        videoFieldsSynced = true;
        dom.biduleOscIpInput.value = video.bidule_osc_ip || "127.0.0.1";
        dom.biduleOscPortInput.value = video.bidule_osc_port || 8000;
        dom.audioDeviceSelect.value = video.audio_device_preset || "madiface_xt";
        dom.audioCustomInput.value = video.audio_device_custom || "";
        dom.audioOffsetInput.value = video.audio_channel_offset || 0;
        dom.biduleOrderSelect.value = String(video.decoder_order || 0);
        dom.audioCustomWrap.style.display = dom.audioDeviceSelect.value === "custom" ? "flex" : "none";
    }
}


function setupRadarPointerHandlers() {
    const canvas = dom.radarCanvas;

    const getCanvasPos = (evt) => {
        const rect = canvas.getBoundingClientRect();
        return {
            x: ((evt.clientX - rect.left) / rect.width) * canvas.width,
            y: ((evt.clientY - rect.top) / rect.height) * canvas.height,
        };
    };

    canvas.addEventListener("pointerdown", (evt) => {
        if (!client || !client.latestState) {
            return;
        }
        const pos = getCanvasPos(evt);
        const azDir = client.latestState.scene.azimuth_direction;

        // Pick closest object within PICK_RADIUS_PX
        let best = null;
        let bestDist = PICK_RADIUS_PX;
        for (const obj of client.latestState.objects || []) {
            const pt = sphericalToRadarXY(obj.azimuth, obj.elevation, azDir);
            const d = Math.hypot(pos.x - pt.x, pos.y - pt.y);
            if (d <= bestDist) {
                bestDist = d;
                best = obj;
            }
        }

        if (best) {
            selectedId = best.id;
            draggingPointerId = evt.pointerId;
            canvas.setPointerCapture(evt.pointerId);
            client.sendCommand({ action: "grab_object", id: best.id });
            return;
        }

        // Tapping empty space moves the currently selected object there
        const coords = radarXYToSpherical(pos.x, pos.y, azDir);
        draggingPointerId = evt.pointerId;
        canvas.setPointerCapture(evt.pointerId);
        client.sendCommand({ action: "grab_object", id: selectedId });
        client.sendCommand({
            action: "move_object",
            id: selectedId,
            azimuth: coords.azimuth,
            elevation: coords.elevation,
        });
    });

    canvas.addEventListener("pointermove", (evt) => {
        if (draggingPointerId !== evt.pointerId || !client || !client.latestState) {
            return;
        }
        const pos = getCanvasPos(evt);
        const azDir = client.latestState.scene.azimuth_direction;
        const coords = radarXYToSpherical(pos.x, pos.y, azDir);

        client.sendCommand({
            action: "set_cursor",
            visible: true,
            azimuth: coords.azimuth,
            elevation: coords.elevation,
            source: "touch",
        });
        client.sendCommand({
            action: "move_object",
            id: selectedId,
            azimuth: coords.azimuth,
            elevation: coords.elevation,
        });
    });

    const releasePointer = (evt) => {
        if (draggingPointerId !== evt.pointerId) {
            return;
        }
        draggingPointerId = null;
        if (client) {
            client.sendCommand({ action: "release_object" });
        }
    };
    canvas.addEventListener("pointerup", releasePointer);
    canvas.addEventListener("pointercancel", releasePointer);
}


function setupControlHandlers() {
    dom.audioPreviewBtn.addEventListener("click", () => {
        if (client && client.latestState) {
            audioPreview.toggle(client.latestState.objects || []);
        }
    });

    dom.selElSlider.addEventListener("input", () => {
        const el = parseFloat(dom.selElSlider.value);
        dom.selElVal.textContent = `${Math.round(el)}°`;
        client.sendCommand({ action: "move_object", id: selectedId, elevation: el });
    });

    dom.selGainSlider.addEventListener("input", () => {
        const gainDb = parseFloat(dom.selGainSlider.value);
        dom.selGainVal.textContent = `${gainDb.toFixed(1)} dB`;
        client.sendCommand({ action: "update_object", id: selectedId, gain_db: gainDb });
    });

    dom.selSpeedSlider.addEventListener("input", () => {
        const speed = parseFloat(dom.selSpeedSlider.value);
        dom.selSpeedVal.textContent = `${Math.round(speed)}°/s`;
        client.sendCommand({ action: "update_object", id: selectedId, orbit_speed: speed });
    });

    dom.selMuteBtn.addEventListener("click", () => {
        const obj = client.latestState?.objects?.find((o) => o.id === selectedId);
        if (obj) {
            client.sendCommand({ action: "update_object", id: obj.id, muted: !obj.muted });
        }
    });

    dom.selSoloBtn.addEventListener("click", () => {
        client.sendCommand({ action: "solo_object", id: selectedId });
    });

    dom.selOrbitBtn.addEventListener("click", () => {
        const obj = client.latestState?.objects?.find((o) => o.id === selectedId);
        if (obj) {
            client.sendCommand({ action: "update_object", id: obj.id, auto_orbit: !obj.auto_orbit });
        }
    });

    dom.snowSlider.addEventListener("input", () => {
        client.sendCommand({ action: "update_scene", snow_intensity: parseFloat(dom.snowSlider.value) });
    });

    dom.auroraSlider.addEventListener("input", () => {
        client.sendCommand({ action: "update_scene", aurora_intensity: parseFloat(dom.auroraSlider.value) });
    });

    dom.blackoutBtn.addEventListener("click", () => {
        const isBlack = Boolean(client.latestState?.scene?.blackout);
        client.sendCommand({ action: "update_scene", blackout: !isBlack });
    });

    dom.yawSlider.addEventListener("input", () => {
        client.sendCommand({ action: "update_scene", room_yaw_offset_deg: parseFloat(dom.yawSlider.value) });
    });

    dom.azDirSelect.addEventListener("change", () => {
        client.sendCommand({ action: "update_scene", azimuth_direction: dom.azDirSelect.value });
    });

    dom.applyOscBtn.addEventListener("click", () => {
        client.sendCommand({
            action: "update_osc",
            ip: dom.oscIpInput.value.trim(),
            port: parseInt(dom.oscPortInput.value, 10) || 9002,
            format: dom.oscFmtSelect.value,
        });
    });

    // Keyboard fallback for reticle control without a physical gamepad
    window.addEventListener("keydown", (e) => {
        if (["INPUT", "SELECT"].includes(document.activeElement?.tagName)) {
            return;
        }
        if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", " "].includes(e.key)) {
            e.preventDefault();
        }
        heldKeys.add(e.key);

        if (e.key === " " && client?.latestState) {
            const grabbed = client.latestState.cursor?.grabbed_id;
            client.sendCommand({ action: grabbed ? "release_object" : "grab_nearest" });
        } else if (e.key === "Tab" && client?.latestState) {
            e.preventDefault();
            const objs = client.latestState.objects || [];
            if (objs.length > 0) {
                const idx = objs.findIndex((o) => o.id === selectedId);
                const next = objs[(idx + 1) % objs.length];
                selectedId = next.id;
                reticleAz = next.azimuth;
                reticleEl = next.elevation;
                client.sendCommand({ action: "grab_object", id: next.id });
            }
        } else if (e.key.toLowerCase() === "m" && client?.latestState) {
            const obj = client.latestState.objects?.find((o) => o.id === selectedId);
            if (obj) {
                client.sendCommand({ action: "update_object", id: obj.id, muted: !obj.muted });
            }
        }
    });

    window.addEventListener("keyup", (e) => {
        heldKeys.delete(e.key);
    });
}


function stepHardwareAndKeyboard(dt) {
    if (!client || !client.latestState) {
        return;
    }

    let dx = 0.0;
    let dy = 0.0;
    if (heldKeys.has("ArrowLeft")) dx -= 1.0;
    if (heldKeys.has("ArrowRight")) dx += 1.0;
    if (heldKeys.has("ArrowUp")) dy -= 1.0;
    if (heldKeys.has("ArrowDown")) dy += 1.0;

    const pads = navigator.getGamepads ? navigator.getGamepads() : [];
    const gp = pads.find((p) => p && p.connected);
    if (gp) {
        dom.gpStatus.textContent = `Gamepad: ${gp.id.slice(0, 24)}`;
        dom.gpStatus.classList.add("gp-on");

        const ax0 = Math.abs(gp.axes[0] || 0) > GAMEPAD_DEADZONE ? gp.axes[0] : 0;
        const ax1 = Math.abs(gp.axes[1] || 0) > GAMEPAD_DEADZONE ? gp.axes[1] : 0;
        dx += ax0;
        dy += ax1;

        const pressedOnce = (idx) => {
            const now = Boolean(gp.buttons[idx] && gp.buttons[idx].pressed);
            const was = Boolean(prevGamepadButtons[idx]);
            prevGamepadButtons[idx] = now;
            return now && !was;
        };

        if (pressedOnce(0)) {
            const grabbed = client.latestState.cursor?.grabbed_id;
            client.sendCommand({ action: grabbed ? "release_object" : "grab_nearest" });
        }
        if (pressedOnce(1)) {
            client.sendCommand({ action: "release_object" });
        }
        if (pressedOnce(2)) {
            const objs = client.latestState.objects || [];
            if (objs.length > 0) {
                const idx = objs.findIndex((o) => o.id === selectedId);
                const next = objs[(idx + 1) % objs.length];
                selectedId = next.id;
                reticleAz = next.azimuth;
                reticleEl = next.elevation;
                client.sendCommand({ action: "grab_object", id: next.id });
            }
        }
        if (pressedOnce(3)) {
            const targetId = client.latestState.cursor?.grabbed_id || selectedId;
            const obj = client.latestState.objects?.find((o) => o.id === targetId);
            if (obj) {
                client.sendCommand({ action: "update_object", id: obj.id, muted: !obj.muted });
            }
        }
        if (pressedOnce(9)) {
            const targetId = client.latestState.cursor?.grabbed_id || selectedId;
            const obj = client.latestState.objects?.find((o) => o.id === targetId);
            if (obj) {
                client.sendCommand({ action: "update_object", id: obj.id, auto_orbit: !obj.auto_orbit });
            }
        }

        // Right stick Y adjusts gain of grabbed/selected object
        const rStickY = Math.abs(gp.axes[3] || 0) > GAMEPAD_DEADZONE ? gp.axes[3] : 0;
        if (rStickY !== 0) {
            const targetId = client.latestState.cursor?.grabbed_id || selectedId;
            const obj = client.latestState.objects?.find((o) => o.id === targetId);
            if (obj) {
                const newGain = clamp(obj.gain_db - rStickY * GAMEPAD_GAIN_SPEED_DB_S * dt, -48.0, 6.0);
                client.sendCommand({ action: "update_object", id: obj.id, gain_db: newGain });
            }
        }
    } else {
        dom.gpStatus.textContent = "Gamepad: None";
        dom.gpStatus.classList.remove("gp-on");
    }

    if (dx !== 0.0 || dy !== 0.0) {
        reticleAz = wrapAzimuth(reticleAz - dx * GAMEPAD_AZ_SPEED_DEG_S * dt);
        reticleEl = clamp(reticleEl - dy * GAMEPAD_EL_SPEED_DEG_S * dt, MIN_ELEVATION_DEG, MAX_ELEVATION_DEG);
        const grabbedId = client.latestState.cursor?.grabbed_id;
        if (grabbedId) {
            selectedId = grabbedId;
        }
        client.sendCommand({
            action: "set_cursor",
            visible: true,
            azimuth: reticleAz,
            elevation: reticleEl,
            source: gp ? "gamepad" : "keyboard",
        });
    }
}


// Live corner calibration editor state
const CAL_WIDTH = 1920;
const CAL_HEIGHT = 1080;
const CAL_HIT_RADIUS_PX = 20;
let calData = null;
let calInitialBackup = null;
let activeCalProj = "1e2";
let selectedCalHandle = { wall: "left_wall", index: 0 };
let calDragPointerId = null;
let calPendingSend = false;


function cloneJson(obj) {
    return JSON.parse(JSON.stringify(obj));
}


function getActiveCalProjector() {
    if (!calData || !calData.projectors) {
        return null;
    }
    return calData.projectors[activeCalProj] || null;
}


function calHandlesForProjector(proj) {
    const handles = [];
    for (let i = 0; i < 4; i++) {
        handles.push({ wall: "left_wall", index: i, label: `L${i}`, color: "#48cae4", pt: proj.left_wall[i] });
    }
    for (let i = 0; i < 4; i++) {
        handles.push({ wall: "right_wall", index: i, label: `R${i}`, color: "#ffd166", pt: proj.right_wall[i] });
    }
    if (proj.has_floor && proj.center_floor) {
        handles.push({ wall: "center_floor", index: 0, label: "CF", color: "#ff66cc", pt: proj.center_floor });
    }
    return handles;
}


function drawCalCanvas() {
    const canvas = dom.calCanvas;
    const ctx = canvas.getContext("2d");
    const cw = canvas.width;
    const ch = canvas.height;
    const sx = cw / CAL_WIDTH;
    const sy = ch / CAL_HEIGHT;

    ctx.clearRect(0, 0, cw, ch);
    ctx.fillStyle = "#05070d";
    ctx.fillRect(0, 0, cw, ch);

    // Subtle 10% alignment grid
    ctx.strokeStyle = "rgba(120, 150, 200, 0.12)";
    ctx.lineWidth = 1;
    for (let i = 1; i < 10; i++) {
        const gx = (cw * i) / 10;
        const gy = (ch * i) / 10;
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, ch);
        ctx.moveTo(0, gy);
        ctx.lineTo(cw, gy);
        ctx.stroke();
    }

    const proj = getActiveCalProjector();
    if (!proj) {
        return;
    }

    const drawQuad = (pts, stroke, fill) => {
        ctx.beginPath();
        pts.forEach((p, idx) => {
            const x = p[0] * sx;
            const y = p[1] * sy;
            if (idx === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.closePath();
        ctx.fillStyle = fill;
        ctx.fill();
        ctx.strokeStyle = stroke;
        ctx.lineWidth = 2;
        ctx.stroke();
    };

    drawQuad(proj.left_wall, "#48cae4", "rgba(72, 202, 228, 0.14)");
    drawQuad(proj.right_wall, "#ffd166", "rgba(255, 209, 102, 0.14)");

    if (proj.has_floor && proj.center_floor) {
        const cf = proj.center_floor;
        const drawTri = (a, b, c) => {
            ctx.beginPath();
            ctx.moveTo(a[0] * sx, a[1] * sy);
            ctx.lineTo(b[0] * sx, b[1] * sy);
            ctx.lineTo(c[0] * sx, c[1] * sy);
            ctx.closePath();
            ctx.fillStyle = "rgba(255, 102, 204, 0.10)";
            ctx.fill();
            ctx.strokeStyle = "rgba(255, 102, 204, 0.7)";
            ctx.lineWidth = 1.5;
            ctx.stroke();
        };
        drawTri(cf, proj.left_wall[3], proj.left_wall[2]);
        drawTri(cf, proj.right_wall[3], proj.right_wall[2]);
    }

    // Draw corner handles
    const handles = calHandlesForProjector(proj);
    ctx.font = "bold 11px ui-monospace, Menlo, monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const h of handles) {
        const x = h.pt[0] * sx;
        const y = h.pt[1] * sy;
        const isSel = selectedCalHandle.wall === h.wall && selectedCalHandle.index === h.index;

        ctx.beginPath();
        ctx.arc(x, y, isSel ? 12 : 9, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? "#ffffff" : h.color;
        ctx.fill();
        ctx.strokeStyle = isSel ? h.color : "#080b14";
        ctx.lineWidth = 2.5;
        ctx.stroke();

        ctx.fillStyle = "#080b14";
        ctx.fillText(h.label, x, y + 0.5);
    }

    syncCalInputs();
}


function syncCalInputs() {
    const proj = getActiveCalProjector();
    if (!proj) {
        return;
    }

    const pt = selectedCalHandle.wall === "center_floor"
        ? proj.center_floor
        : proj[selectedCalHandle.wall][selectedCalHandle.index];
    if (!pt) {
        return;
    }

    const tag = selectedCalHandle.wall === "center_floor"
        ? "CF (Floor Center)"
        : `${selectedCalHandle.wall === "left_wall" ? "L" : "R"}${selectedCalHandle.index}`;
    dom.calCornerLabel.textContent = `Projector ${activeCalProj} — Corner ${tag}`;
    if (document.activeElement !== dom.calXInput) {
        dom.calXInput.value = Math.round(pt[0]);
    }
    if (document.activeElement !== dom.calYInput) {
        dom.calYInput.value = Math.round(pt[1]);
    }
    dom.calSourceFile.textContent = calData.calibration_file || "—";
}


function applyCalCornerValue(proj, wall, index, x, y) {
    const nx = Math.round(clamp(x, -200, 2120));
    const ny = Math.round(clamp(y, -200, 1280));

    if (wall === "center_floor") {
        proj.center_floor = [nx, ny];
        return;
    }

    proj[wall][index] = [nx, ny];
    if (!dom.calLinkSeam.checked) {
        return;
    }
    // Keep the shared inner corner seam locked across both walls.
    if (wall === "left_wall" && index === 1) {
        proj.right_wall[0] = [nx, ny];
    } else if (wall === "right_wall" && index === 0) {
        proj.left_wall[1] = [nx, ny];
    } else if (wall === "left_wall" && index === 2) {
        proj.right_wall[3] = [nx, ny];
    } else if (wall === "right_wall" && index === 3) {
        proj.left_wall[2] = [nx, ny];
    }
}


function flushCalUpdateToServer() {
    if (calPendingSend) {
        return;
    }
    calPendingSend = true;
    requestAnimationFrame(async () => {
        calPendingSend = false;
        const proj = getActiveCalProjector();
        if (!proj) {
            return;
        }
        const body = {
            projector_id: activeCalProj,
            left_wall: proj.left_wall,
            right_wall: proj.right_wall,
        };
        if (proj.has_floor) {
            body.center_floor = proj.center_floor;
        }
        try {
            const resp = await fetch("/api/calibration/update", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const res = await resp.json();
            if (!res.ok) {
                dom.calSaveStatus.textContent = `Update error: ${res.error}`;
                dom.calSaveStatus.style.color = "#ff8080";
            }
        } catch (err) {
            dom.calSaveStatus.textContent = `Network error: ${err.message}`;
            dom.calSaveStatus.style.color = "#ff8080";
        }
    });
}


function setupCalibrationEditor() {
    dom.calProjTabs.addEventListener("click", (evt) => {
        const btn = evt.target.closest("[data-proj]");
        if (!btn) {
            return;
        }
        activeCalProj = btn.dataset.proj;
        for (const el of dom.calProjTabs.querySelectorAll("[data-proj]")) {
            el.classList.toggle("active", el === btn);
        }
        selectedCalHandle = { wall: "left_wall", index: 0 };
        drawCalCanvas();
    });

    dom.calWireBtn.addEventListener("click", () => {
        const next = !Boolean(client?.latestState?.scene?.show_wireframe);
        client.sendCommand({ action: "update_scene", show_wireframe: next });
        dom.calWireBtn.classList.toggle("active", next);
        dom.calWireBtn.textContent = next ? "Hide Wireframe on Projectors" : "Show Wireframe on Projectors";
    });

    dom.calResetBtn.addEventListener("click", () => {
        if (!calInitialBackup || !calData) {
            return;
        }
        calData.projectors[activeCalProj] = cloneJson(calInitialBackup.projectors[activeCalProj]);
        drawCalCanvas();
        flushCalUpdateToServer();
        dom.calSaveStatus.textContent = `Reset projector ${activeCalProj} to loaded coordinates.`;
        dom.calSaveStatus.style.color = "#8ea4c8";
    });

    const getCanvasPixelPos = (evt) => {
        const rect = dom.calCanvas.getBoundingClientRect();
        return {
            cx: ((evt.clientX - rect.left) / rect.width) * dom.calCanvas.width,
            cy: ((evt.clientY - rect.top) / rect.height) * dom.calCanvas.height,
        };
    };

    dom.calCanvas.addEventListener("pointerdown", (evt) => {
        const proj = getActiveCalProjector();
        if (!proj) {
            return;
        }
        const { cx, cy } = getCanvasPixelPos(evt);
        const sx = dom.calCanvas.width / CAL_WIDTH;
        const sy = dom.calCanvas.height / CAL_HEIGHT;

        let best = null;
        let bestDist = CAL_HIT_RADIUS_PX;
        for (const h of calHandlesForProjector(proj)) {
            const d = Math.hypot(cx - h.pt[0] * sx, cy - h.pt[1] * sy);
            if (d <= bestDist) {
                bestDist = d;
                best = h;
            }
        }
        if (!best) {
            return;
        }
        selectedCalHandle = { wall: best.wall, index: best.index };
        calDragPointerId = evt.pointerId;
        dom.calCanvas.setPointerCapture(evt.pointerId);
        drawCalCanvas();
    });

    dom.calCanvas.addEventListener("pointermove", (evt) => {
        if (calDragPointerId !== evt.pointerId) {
            return;
        }
        const proj = getActiveCalProjector();
        if (!proj) {
            return;
        }
        const { cx, cy } = getCanvasPixelPos(evt);
        const px = (cx / dom.calCanvas.width) * CAL_WIDTH;
        const py = (cy / dom.calCanvas.height) * CAL_HEIGHT;
        applyCalCornerValue(proj, selectedCalHandle.wall, selectedCalHandle.index, px, py);
        drawCalCanvas();
        flushCalUpdateToServer();
    });

    const endDrag = (evt) => {
        if (calDragPointerId === evt.pointerId) {
            calDragPointerId = null;
        }
    };
    dom.calCanvas.addEventListener("pointerup", endDrag);
    dom.calCanvas.addEventListener("pointercancel", endDrag);

    const onNumericInput = () => {
        const proj = getActiveCalProjector();
        if (!proj) {
            return;
        }
        const x = parseFloat(dom.calXInput.value);
        const y = parseFloat(dom.calYInput.value);
        if (Number.isNaN(x) || Number.isNaN(y)) {
            return;
        }
        applyCalCornerValue(proj, selectedCalHandle.wall, selectedCalHandle.index, x, y);
        drawCalCanvas();
        flushCalUpdateToServer();
    };
    dom.calXInput.addEventListener("input", onNumericInput);
    dom.calYInput.addEventListener("input", onNumericInput);

    for (const btn of document.querySelectorAll("[data-nudge]")) {
        btn.addEventListener("click", () => {
            const proj = getActiveCalProjector();
            if (!proj) {
                return;
            }
            const [dx, dy] = btn.dataset.nudge.split(",").map(Number);
            const cur = selectedCalHandle.wall === "center_floor"
                ? proj.center_floor
                : proj[selectedCalHandle.wall][selectedCalHandle.index];
            applyCalCornerValue(proj, selectedCalHandle.wall, selectedCalHandle.index, cur[0] + dx, cur[1] + dy);
            drawCalCanvas();
            flushCalUpdateToServer();
        });
    }

    dom.calSaveBtn.addEventListener("click", async () => {
        const filename = dom.calSaveName.value.trim() || "calibration_tuned.json";
        dom.calSaveStatus.textContent = "Saving…";
        dom.calSaveStatus.style.color = "#8ea4c8";
        try {
            const resp = await fetch("/api/calibration/save", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ filename }),
            });
            const res = await resp.json();
            if (res.ok) {
                dom.calSaveStatus.textContent = `Saved ${res.filename} to project root.`;
                dom.calSaveStatus.style.color = "#7ef7d4";
            } else {
                dom.calSaveStatus.textContent = `Save error: ${res.error}`;
                dom.calSaveStatus.style.color = "#ff8080";
            }
        } catch (err) {
            dom.calSaveStatus.textContent = `Network error: ${err.message}`;
            dom.calSaveStatus.style.color = "#ff8080";
        }
    });
}


async function refreshVideoLibrary() {
    try {
        const resp = await fetch("/api/video/library");
        const data = await resp.json();

        const prevVid = dom.videoLibrarySelect.value;
        dom.videoLibrarySelect.innerHTML = '<option value="">— Select a local 360° video —</option>';
        for (const v of data.videos || []) {
            const opt = document.createElement("option");
            opt.value = v.path;
            const cachedTag = v.cached ? " [cached]" : "";
            opt.textContent = `[${v.folder}] ${v.label} (${v.size_mb} MB)${cachedTag}`;
            dom.videoLibrarySelect.appendChild(opt);
        }
        if (prevVid) {
            dom.videoLibrarySelect.value = prevVid;
        }

        const prevLayout = dom.allraLayoutSelect.value;
        dom.allraLayoutSelect.innerHTML = "";
        for (const layout of data.layouts || []) {
            const opt = document.createElement("option");
            opt.value = layout.filename;
            opt.textContent = `${layout.filename} (${layout.real_speakers} real spk, O${layout.decoder_order})`;
            dom.allraLayoutSelect.appendChild(opt);
        }
        if (prevLayout) {
            dom.allraLayoutSelect.value = prevLayout;
        }

        const prevCal = dom.calFileSelect.value;
        dom.calFileSelect.innerHTML = "";
        for (const cal of data.calibrations || []) {
            const opt = document.createElement("option");
            opt.value = cal.filename;
            opt.textContent = `${cal.filename} (${cal.folder})`;
            dom.calFileSelect.appendChild(opt);
        }
        if (prevCal) {
            dom.calFileSelect.value = prevCal;
        } else if (calData?.calibration_file) {
            dom.calFileSelect.value = calData.calibration_file;
        }
    } catch (err) {
        dom.videoStatusText.textContent = `Failed to load library: ${err.message}`;
    }
}


function collectBiduleSettings() {
    return {
        allra_layout_file: dom.allraLayoutSelect.value || "RCF-all-3-rings-decoder.json",
        audio_device_preset: dom.audioDeviceSelect.value || "madiface_xt",
        audio_device_custom: dom.audioCustomInput.value.trim(),
        audio_channel_offset: parseInt(dom.audioOffsetInput.value, 10) || 0,
        decoder_order: parseInt(dom.biduleOrderSelect.value, 10) || 0,
        bidule_osc_ip: dom.biduleOscIpInput.value.trim() || "127.0.0.1",
        bidule_osc_port: parseInt(dom.biduleOscPortInput.value, 10) || 8000,
    };
}


async function requestVideoLoad(sourcePath) {
    const cleanPath = (sourcePath || "").trim();
    if (!cleanPath) {
        dom.videoStatusBanner.className = "status-banner error";
        dom.videoStatusText.textContent = "Select a local video, upload one, or paste a file path.";
        return;
    }

    const biduleCfg = collectBiduleSettings();
    client?.sendCommand({ action: "video_settings", ...biduleCfg });

    dom.videoStatusBanner.className = "status-banner preparing";
    dom.videoStatusText.textContent = "Starting video preparation…";
    try {
        const resp = await fetch("/api/video/load", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                path: cleanPath,
                ...biduleCfg,
                auto_launch_bidule: Boolean(dom.videoAutoLaunchChk.checked),
            }),
        });
        const res = await resp.json();
        if (!res.ok) {
            dom.videoStatusBanner.className = "status-banner error";
            dom.videoStatusText.textContent = res.error || "Failed to load video.";
        }
    } catch (err) {
        dom.videoStatusBanner.className = "status-banner error";
        dom.videoStatusText.textContent = `Load error: ${err.message}`;
    }
}


function uploadVideoFile(file) {
    if (!file) {
        return;
    }
    dom.videoUploadWrap.style.display = "block";
    dom.videoUploadLabel.textContent = `Uploading ${file.name}…`;
    dom.videoUploadPct.textContent = "0%";
    dom.videoUploadFill.style.width = "0%";

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/video/upload", true);
    xhr.setRequestHeader("X-Filename", file.name);

    xhr.upload.onprogress = (evt) => {
        if (!evt.lengthComputable) {
            return;
        }
        const pct = Math.round((evt.loaded / evt.total) * 100);
        dom.videoUploadPct.textContent = `${pct}%`;
        dom.videoUploadFill.style.width = `${pct}%`;
    };

    xhr.onload = () => {
        try {
            const res = JSON.parse(xhr.responseText);
            if (!res.ok) {
                dom.videoUploadLabel.textContent = `Upload failed: ${res.error}`;
                return;
            }
            dom.videoUploadLabel.textContent = `Uploaded ${res.filename}`;
            dom.videoPathInput.value = res.path;
            refreshVideoLibrary();
            requestVideoLoad(res.path);
        } catch (err) {
            dom.videoUploadLabel.textContent = `Upload parse error: ${err.message}`;
        }
    };

    xhr.onerror = () => {
        dom.videoUploadLabel.textContent = "Network error during upload.";
    };

    xhr.send(file);
}


function setupVideoControls() {
    dom.modeChristmasBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "set_playback_mode", mode: "christmas" });
    });
    dom.modeVideoBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "set_playback_mode", mode: "video_360" });
    });

    dom.videoDropzone.addEventListener("click", () => dom.videoFileInput.click());
    dom.videoFileInput.addEventListener("change", () => {
        if (dom.videoFileInput.files && dom.videoFileInput.files[0]) {
            uploadVideoFile(dom.videoFileInput.files[0]);
        }
    });
    dom.videoDropzone.addEventListener("dragover", (evt) => {
        evt.preventDefault();
        dom.videoDropzone.classList.add("dragover");
    });
    dom.videoDropzone.addEventListener("dragleave", () => {
        dom.videoDropzone.classList.remove("dragover");
    });
    dom.videoDropzone.addEventListener("drop", (evt) => {
        evt.preventDefault();
        dom.videoDropzone.classList.remove("dragover");
        const file = evt.dataTransfer?.files?.[0];
        if (file) {
            uploadVideoFile(file);
        }
    });

    dom.videoLibrarySelect.addEventListener("change", () => {
        if (dom.videoLibrarySelect.value) {
            dom.videoPathInput.value = dom.videoLibrarySelect.value;
        }
    });
    dom.videoLoadBtn.addEventListener("click", () => {
        requestVideoLoad(dom.videoPathInput.value || dom.videoLibrarySelect.value);
    });
    dom.videoRefreshBtn.addEventListener("click", () => refreshVideoLibrary());

    dom.audioDeviceSelect.addEventListener("change", () => {
        dom.audioCustomWrap.style.display = dom.audioDeviceSelect.value === "custom" ? "flex" : "none";
        client?.sendCommand({ action: "video_settings", ...collectBiduleSettings() });
    });
    for (const el of [dom.allraLayoutSelect, dom.biduleOrderSelect, dom.audioOffsetInput, dom.audioCustomInput, dom.biduleOscIpInput, dom.biduleOscPortInput]) {
        el.addEventListener("change", () => {
            client?.sendCommand({ action: "video_settings", ...collectBiduleSettings() });
        });
    }

    dom.launchBiduleBtn.addEventListener("click", async () => {
        const cfg = collectBiduleSettings();
        dom.biduleFileReadout.textContent = "Generating Bidule patch…";
        try {
            const resp = await fetch("/api/video/launch_bidule", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ ...cfg, launch: true }),
            });
            const res = await resp.json();
            if (res.ok) {
                dom.biduleFileReadout.textContent = `Bidule patch: ${res.bidule_name} (${res.message})`;
            } else {
                dom.biduleFileReadout.textContent = `Bidule error: ${res.error}`;
            }
        } catch (err) {
            dom.biduleFileReadout.textContent = `Bidule network error: ${err.message}`;
        }
    });

    dom.videoPlayBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "video_transport", transport: "play" });
    });
    dom.videoPauseBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "video_transport", transport: "pause" });
    });
    dom.videoRestartBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "video_transport", transport: "restart" });
    });
    dom.videoStopBtn.addEventListener("click", () => {
        client?.sendCommand({ action: "video_transport", transport: "stop" });
    });
    dom.videoLoopBtn.addEventListener("click", () => {
        const nextLoop = !Boolean(client?.latestState?.video?.loop);
        client?.sendCommand({ action: "video_settings", loop: nextLoop });
    });

    dom.videoSeekSlider.addEventListener("pointerdown", () => { isSeekingVideo = true; });
    dom.videoSeekSlider.addEventListener("input", () => {
        const target = parseFloat(dom.videoSeekSlider.value) || 0;
        const dur = client?.latestState?.video?.duration_sec || 0;
        dom.videoTimeLabel.textContent = `${formatDuration(target)} / ${formatDuration(dur)}`;
    });
    dom.videoSeekSlider.addEventListener("change", () => {
        const target = parseFloat(dom.videoSeekSlider.value) || 0;
        isSeekingVideo = false;
        client?.sendCommand({ action: "video_transport", transport: "seek", position_sec: target });
    });
    dom.videoSeekSlider.addEventListener("pointerup", () => { isSeekingVideo = false; });

    dom.videoStereoSelect.addEventListener("change", () => {
        client?.sendCommand({ action: "video_settings", stereo_layout: dom.videoStereoSelect.value });
    });
    dom.videoYawSlider.addEventListener("input", () => {
        const yaw = parseFloat(dom.videoYawSlider.value) || 0;
        dom.videoYawVal.textContent = `${Math.round(yaw)}°`;
        client?.sendCommand({ action: "video_settings", yaw_offset_deg: yaw });
    });
    dom.videoOverlayChk.addEventListener("change", () => {
        client?.sendCommand({ action: "video_settings", overlay_objects: Boolean(dom.videoOverlayChk.checked) });
    });

    dom.calLoadBtn.addEventListener("click", async () => {
        const filename = dom.calFileSelect.value;
        if (!filename) {
            return;
        }
        dom.calSaveStatus.textContent = `Loading ${filename}…`;
        dom.calSaveStatus.style.color = "#8ea4c8";
        try {
            const resp = await fetch("/api/calibration/load", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ filename }),
            });
            const res = await resp.json();
            if (res.ok && res.calibration) {
                calData = res.calibration;
                calInitialBackup = cloneJson(res.calibration);
                drawCalCanvas();
                dom.calSaveStatus.textContent = `Loaded ${filename} across all projectors.`;
                dom.calSaveStatus.style.color = "#7ef7d4";
            } else {
                dom.calSaveStatus.textContent = `Load error: ${res.error}`;
                dom.calSaveStatus.style.color = "#ff8080";
            }
        } catch (err) {
            dom.calSaveStatus.textContent = `Network error: ${err.message}`;
            dom.calSaveStatus.style.color = "#ff8080";
        }
    });
}


async function init() {
    setupRadarPointerHandlers();
    setupControlHandlers();
    setupCalibrationEditor();
    setupVideoControls();

    const calResp = await fetch("/api/calibration");
    calData = await calResp.json();
    calInitialBackup = cloneJson(calData);
    drawCalCanvas();
    await refreshVideoLibrary();

    client = new ProjectorStateClient(
        (state) => {
            if (state.cursor?.grabbed_id) {
                selectedId = state.cursor.grabbed_id;
            }
            syncUiFromState(state);
            const wireOn = Boolean(state.scene?.show_wireframe);
            dom.calWireBtn.classList.toggle("active", wireOn);
            dom.calWireBtn.textContent = wireOn ? "Hide Wireframe on Projectors" : "Show Wireframe on Projectors";
        },
        (connected) => {
            dom.wsStatus.textContent = connected ? "WS: LIVE" : "WS: Reconnecting…";
            dom.wsStatus.className = `pill ${connected ? "live" : "err"}`;
        },
        (updatedCal) => {
            if (calDragPointerId === null) {
                calData = updatedCal;
                drawCalCanvas();
            }
        }
    );
    await client.start();

    let lastMs = performance.now();
    function tick(nowMs) {
        const dt = Math.min(0.05, (nowMs - lastMs) * 0.001);
        lastMs = nowMs;
        stepHardwareAndKeyboard(dt);
        requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
}

init();
