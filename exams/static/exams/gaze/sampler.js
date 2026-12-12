import {defaults} from "./estimate.js?v=gaze-5";

// At most one bitmap/inference in flight. Generation checks discard obsolete observations.
export function sampleVideo(video, observe, failed, debug = false, onReady = () => {}, progress = () => {}) {
    const maxFrameAge = debug ? defaults.calibrationFrameAgeMs : defaults.staleMs;
    let worker, interval, watchdog, fallback = false, ready = false, busy = false, closed = false;
    let epoch = 0, capturedEpoch, capturedAt, source, lastMediaTime = -1, fresh = performance.now();
    let lastTrack, frameCallback, presented = -1;
    function presentedFrame(_, metadata) {
        presented = metadata.mediaTime;
        frameCallback = video.requestVideoFrameCallback(presentedFrame);
    }
    function attachTrack(track) {
        for (const event of ["mute","unmute","ended"]) {
            lastTrack?.removeEventListener(event, reset);
            track?.addEventListener(event, reset);
        }
        lastTrack = track;
        reset();
    }
    function reset() {
        epoch++;
        lastMediaTime = -1;
        observe(null, performance.now(), []);
    }
    function stop() {
        if (closed) return;
        closed = true;
        clearTimeout(watchdog);
        clearInterval(interval);
        if (frameCallback !== undefined) video.cancelVideoFrameCallback(frameCallback);
        for (const event of ["mute","unmute","ended"]) lastTrack?.removeEventListener(event, reset);
        worker?.terminate();
        document.removeEventListener("visibilitychange", reset);
        for (const event of ["pause","emptied","waiting","playing"]) video.removeEventListener(event, reset);
        window.removeEventListener("pagehide", stop);
    }
    function recover(reason) {
        if (closed) return;
        if (fallback) {
            stop();
            failed(reason + " Reconnect your camera or retry in a standalone browser.");
            return;
        }
        fallback = true;
        worker?.terminate();
        busy = ready = false;
        reset();
        progress("Restarting the tracker in compatibility mode…");
        launch();
    }
    function deadline(reason, ms) {
        clearTimeout(watchdog);
        watchdog = setTimeout(() => recover(reason), ms);
    }
    function launch() {
        try {
            const active = new Worker(new URL("./worker.js?v=gaze-5", import.meta.url));
            worker = active;
            const current = () => !closed && active === worker;
            active.onerror = () => { if (current()) recover("The gaze worker could not start."); };
            active.onmessageerror = () => { if (current()) recover("The gaze worker response could not be read."); };
            active.onmessage = ({data}) => {
                if (!current()) return;
                if (data.error) { recover("Gaze tracker: " + data.error); return; }
                if (data.stage) { progress(data.stage); return; }
                if (data.ready) {
                    clearTimeout(watchdog);
                    ready = true;
                    onReady();
                    return;
                }
                if (!ready || !busy || !Array.isArray(data.points) || !("sample" in data)) {
                    recover("The gaze worker returned an unexpected response.");
                    return;
                }
                clearTimeout(watchdog);
                busy = false;
                if (capturedEpoch === epoch && !document.hidden && source === video.srcObject &&
                        performance.now()-capturedAt <= maxFrameAge) {
                    observe(data.sample, capturedAt, data.points, true, data.faceCount);
                } else observe(null, performance.now(), []);
            };
            deadline("The gaze model took too long to load.", 20000);
            active.postMessage({init: true, fallback});
        } catch { recover("This browser could not create the gaze worker."); }
    }
    launch();
    if (closed) return stop;
    async function tick() {
        const now = performance.now();
        const track = video.srcObject?.getVideoTracks()[0];
        if (track !== lastTrack) attachTrack(track);
        if (!ready) return;
        if (document.hidden || !track || track.muted || track.readyState !== "live" ||
            video.readyState < 2 || video.paused) { reset(); return; }
        if (source !== video.srcObject) { reset(); source = video.srcObject; }
        const frameTime = video.requestVideoFrameCallback ? presented : video.currentTime;
        if (frameTime < 0 || frameTime === lastMediaTime || busy) {
            if (now-fresh > maxFrameAge) { epoch++; observe(null, now, []); }
            return;
        }
        lastMediaTime = frameTime;
        capturedEpoch = epoch;
        capturedAt = fresh = now;
        busy = true;
        const active = worker;
        deadline("The tracker stopped responding to camera frames.", 8000);
        try {
            const scale = Math.min(1, 960/video.videoWidth);
            const frame = await createImageBitmap(video, {resizeWidth: Math.round(video.videoWidth*scale),
                resizeHeight: Math.max(1, Math.round(video.videoHeight*scale))});
            if (closed || worker !== active) { frame.close(); return; }
            worker.postMessage({frame, time: now, debug}, [frame]);
        } catch { if (!closed && worker === active) recover("The camera frame could not be processed."); }
    }
    document.addEventListener("visibilitychange", reset);
    for (const event of ["pause","emptied","waiting","playing"]) video.addEventListener(event, reset);
    window.addEventListener("pagehide", stop);
    if (video.requestVideoFrameCallback) frameCallback = video.requestVideoFrameCallback(presentedFrame);
    interval = setInterval(tick, defaults.sampleMs);
    return stop;
}
