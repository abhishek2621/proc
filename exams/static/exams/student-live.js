import {announcements, description, peer, signal, warnings} from "./live.js";

const video = document.querySelector("#live-video");
const camera = document.querySelector("#camera-status");
const status = document.querySelector("#video-status");
const retry = document.querySelector("#retry");
let stream, connection, generation, ended = false;
let lastContact = Date.now();

const audio = document.querySelector("#faculty-audio");
const enableSound = document.querySelector("#enable-sound");
async function playWarning() {
    const source = audio.srcObject;
    try {
        await audio.play();
        enableSound.hidden = true;
    } catch {
        if (source && source === audio.srcObject) enableSound.hidden = false;
    }
}
enableSound.onclick = playWarning;

function disconnect() {
    audio.pause();
    audio.srcObject = null;
    enableSound.hidden = true;
    connection?.close();
    connection = null;
    generation = null;
}
function stop() {
    window.dispatchEvent(new Event("exam-ended"));
    ended = true;
    disconnect();
    stream?.getTracks().forEach(track => track.stop());
    video.srcObject = null;
    retry.hidden = true;
}
async function openCamera() {
    retry.hidden = true;
    disconnect();
    stream?.getTracks().forEach(track => track.stop());
    try {
        const media = await navigator.mediaDevices.getUserMedia({
            video: {width: {ideal: 960}, height: {ideal: 720}, frameRate: {ideal: 12}}, audio: false
        });
        if (ended) { media.getTracks().forEach(track => track.stop()); return; }
        stream = media;
        video.srcObject = stream;
        const track = stream.getVideoTracks()[0];
        track.onmute = () => {
            camera.textContent = "Camera paused. Check the device or reconnect.";
            retry.hidden = false;
        };
        track.onunmute = () => {
            camera.textContent = "Camera on · video only";
            retry.hidden = true;
        };
        track.onended = () => {
            disconnect();
            camera.textContent = "Camera disconnected. Your exam timer is still running.";
            retry.hidden = false;
        };
        camera.textContent = "Camera on · video only";
    } catch {
        camera.textContent = "Camera unavailable. Allow camera access in site settings and retry.";
        retry.hidden = false;
    }
}
async function acknowledge(id) {
    try { warnings((await signal("ack", {warning: id})).warnings, acknowledge); }
    catch { status.textContent = "Acknowledgement pending. Please retry."; }
}
async function poll() {
    let fast = false;
    try {
        const track = stream?.getVideoTracks()[0];
        const ready = track?.readyState === "live" && !track.muted;
        const result = await signal("poll", {camera: ready ? "ready" : "off"});
        lastContact = Date.now();
        if (ended) return;
        window.dispatchEvent(new CustomEvent("exam-deadline", {detail:result.deadline_ms}));
        warnings(result.warnings, acknowledge);
        announcements(result.announcements || []);
        const call = result.call;
        if (generation !== call?.generation || !ready) disconnect();
        if (ready && call?.offer && !connection) {
            generation = call.generation;
            connection = peer();
            connection.ontrack = ({track}) => {
                if (track.kind === "audio") {
                    audio.srcObject = new MediaStream([track]);
                    playWarning();
                }
            };
            await connection.setRemoteDescription({type: "offer", sdp: call.offer});
            connection.addTrack(track, stream);
            const sdp = await description(connection, await connection.createAnswer());
            await signal("answer", {generation, sdp});
        }
        fast = Boolean(call && connection?.connectionState !== "connected");
        status.textContent = "";
    } catch (error) {
        status.textContent = error.ended ? error.message : "Monitoring connection interrupted. Reconnecting…";
        if (error.ended) stop();
        else if (Date.now() - lastContact > 15000 || connection?.connectionState !== "connected") disconnect();
    } finally {
        if (!ended) setTimeout(poll, fast ? 1500 : 3000 + Math.floor(Math.random() * 500));
    }
}
retry.onclick = openCamera;
window.addEventListener("pagehide", stop);
openCamera();
poll();
