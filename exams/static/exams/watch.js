import {beacon, description, peer, signal, warnings} from "./live.js";

const video = document.querySelector("#live-video");
const status = document.querySelector("#video-status");
const camera = document.querySelector("#camera-status");
const start = document.querySelector("#watch");
const stop = document.querySelector("#stop");
const warn = document.querySelector("#warn");
const delivery = document.querySelector("#delivery");
const transfer = document.querySelector("#transfer");
const transferStatus = document.querySelector("#transfer-status");
const deviceStatus = document.querySelector("#device-status");
let connection, generation, ended = false, startedAt = 0, lastContact = Date.now();

const speak = document.querySelector("#speak");
const silence = document.querySelector("#silence");
const voiceStatus = document.querySelector("#voice-status");
let audioChannel, microphone, voiceRequest = 0;

function syncVoiceControl() {
    const connected = connection?.connectionState === "connected";
    const canSend = ["sendonly", "sendrecv"].includes(audioChannel?.currentDirection);
    speak.disabled = ended || !connected || !canSend || !silence.disabled;
    if (connected && !canSend) {
        voiceStatus.textContent = "Audio channel unavailable. Refresh both exam and monitoring tabs, then reconnect.";
    } else if (!speak.disabled && voiceStatus.textContent === "Connect live video to speak to this student.") {
        voiceStatus.textContent = "Ready for a live voice warning.";
    }
}

function stopSpeaking() {
    voiceRequest++;
    microphone?.getTracks().forEach(track => track.stop());
    microphone = null;
    audioChannel?.sender.replaceTrack(null).catch(() => {});
    silence.disabled = true;
    voiceStatus.textContent = "Microphone off.";
    syncVoiceControl();
}
silence.onclick = stopSpeaking;
speak.onclick = async () => {
    const request = ++voiceRequest;
    speak.disabled = true;
    silence.disabled = false;
    voiceStatus.textContent = "Waiting for microphone access…";
    try {
        const media = await navigator.mediaDevices.getUserMedia({audio: true, video: false});
        if (request !== voiceRequest) {
            media.getTracks().forEach(track => track.stop());
            return;
        }
        microphone = media;
        const track = media.getAudioTracks()[0];
        track.onended = stopSpeaking;
        await audioChannel.sender.replaceTrack(track);
        if (request !== voiceRequest) return;
        voiceStatus.textContent = "Microphone live. Speak now.";
        const result = await signal("warn", {message: "Live voice warning from your invigilator."});
        warnings(result.warnings);
    } catch {
        if (request !== voiceRequest) return;
        stopSpeaking();
        voiceStatus.textContent = "Voice warning interrupted. Check microphone access and connection, then retry.";
    }
};

function close() {
    stopSpeaking();
    audioChannel = null;
    speak.disabled = true;
    connection?.close();
    connection = null;
    generation = null;
    video.srcObject = null;
    start.disabled = ended;
    stop.disabled = true;
}
async function stopWatching() {
    const old = generation;
    close();
    status.textContent = "Video is off.";
    if (old) await signal("stop", {generation: old}).catch(() => {});
}
start.onclick = async () => {
    start.disabled = true;
    status.textContent = "Connecting live video…";
    try {
        connection = peer();
        connection.addTransceiver("video", {direction: "recvonly"});
        audioChannel = connection.addTransceiver("audio", {direction: "sendonly"});
        connection.onconnectionstatechange = () => {
            if (connection?.connectionState === "connected") {
                syncVoiceControl();
            } else {
                stopSpeaking();
            }
        };
        connection.ontrack = event => {
            if (event.track.kind === "video") video.srcObject = new MediaStream([event.track]);
        };
        const sdp = await description(connection, await connection.createOffer());
        generation = (await signal("offer", {sdp})).generation;
        startedAt = Date.now();
        stop.disabled = false;
    } catch (error) { close(); status.textContent = error.message; }
};
stop.onclick = stopWatching;
warn.onsubmit = async event => {
    event.preventDefault();
    const text = document.querySelector("#warning-text");
    const button = warn.querySelector("button");
    button.disabled = true;
    try {
        const result = await signal("warn", {message: text.value});
        warnings(result.warnings);
        text.value = "";
        delivery.textContent = "Warning sent.";
    } catch (error) { delivery.textContent = error.message; }
    finally { button.disabled = ended; }
};
function renderTransfers(rows) {
    const list = document.querySelector("#transfers");
    if (!list) return;
    const state = JSON.stringify(rows);
    if (list.dataset.state === state) return;
    list.dataset.state = state;
    if (!rows.length) {
        list.textContent = "No device transfers.";
        return;
    }
    list.replaceChildren(...rows.map(row => {
        const item = document.createElement("li");
        item.textContent = new Date(row.approved_at).toLocaleString() + " · " +
            row.approved_by__username + " · " + row.reason;
        return item;
    }));
}
transfer.onsubmit = async event => {
    event.preventDefault();
    const reason = document.querySelector("#transfer-reason");
    const button = transfer.querySelector("button");
    button.disabled = true;
    try {
        const result = await signal("transfer", {reason: reason.value});
        close();
        reason.value = "";
        deviceStatus.textContent = "Unlocked · next active browser will bind.";
        renderTransfers(result.transfers);
        transferStatus.textContent = "Device transfer approved. Student may open the exam on a new device.";
    } catch (error) { transferStatus.textContent = error.message; }
    finally { button.disabled = ended; }
};
async function poll() {
    try {
        const current = generation;
        const result = await signal("poll", current ? {generation: current} : {});
        lastContact = Date.now();
        const timeline = document.querySelector("#review-events");
        const latest = String(result.events[0]?.id || 0);
        if (timeline.dataset.latest !== latest) {
            const items = result.events.map(event => {
                const item = document.createElement("li");
                item.textContent = new Date(event.recorded_at).toLocaleString() +
                    " · " + (event.label || "Review alert") + " · " + event.seconds + " sec";
                return item;
            });
            timeline.replaceChildren(...items);
            if (!items.length) timeline.textContent = "No review alerts.";
            timeline.dataset.latest = latest;
        }
        camera.textContent = result.camera;
        deviceStatus.textContent = result.device_locked
            ? "Locked to active student session."
            : "Unlocked · next active browser will bind.";
        renderTransfers(result.transfers || []);
        warnings(result.warnings);
        if (current && generation === current) {
            if (result.answer && !connection.remoteDescription) {
                await connection.setRemoteDescription({type: "answer", sdp: result.answer});
            }
            if (connection.connectionState === "connected") {
                status.textContent = "Live video connected.";
                syncVoiceControl();
            }
            else if (["disconnected", "failed"].includes(connection.connectionState) || Date.now()-startedAt > 30000) {
                await stopWatching();
                status.textContent = "Video interrupted. Click Watch live video to reconnect.";
            }
        }
    } catch (error) {
        camera.textContent = error.message;
        if (error.ended) {
            ended = true;
            close();
            warn.querySelector("button").disabled = true;
            transfer.querySelector("button").disabled = true;
            status.textContent = "Live monitoring ended.";
        } else if (Date.now()-lastContact > 15000) close();
    } finally {
        if (!ended) {
            const delay = generation ? 2000 : (document.hidden ? 5000 : 2500 + Math.floor(Math.random() * 500));
            setTimeout(poll, delay);
        }
    }
}
window.addEventListener("pagehide", () => {
    ended = true;
    if (generation) beacon("stop", {generation});
    close();
});
poll();
