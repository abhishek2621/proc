const root = document.querySelector("#live");
const token = document.querySelector("[name=csrfmiddlewaretoken]").value;

export async function signal(action, fields = {}) {
    const response = await fetch(root.dataset.endpoint, {
        method: "POST", headers: {"X-CSRFToken": token},
        body: new URLSearchParams({action, ...fields}), signal: AbortSignal.timeout(9000)
    });
    if (response.redirected || [403, 404, 410].includes(response.status)) {
        throw Object.assign(new Error("Monitoring ended or access expired."), {ended: true});
    }
    const result = await response.json();
    if (!response.ok) {
        if (result.locked) throw Object.assign(new Error(result.error || "Attempt locked to another device."), {ended: true, locked: true});
        throw new Error(result.error || "Monitoring request failed.");
    }
    return result;
}

export function beacon(action, fields = {}) {
    const body = new FormData();
    body.append("action", action);
    body.append("csrfmiddlewaretoken", token);
    for (const [key, value] of Object.entries(fields)) body.append(key, value);
    navigator.sendBeacon?.(root.dataset.endpoint, body);
}

export function peer() {
    return new RTCPeerConnection({iceServers: JSON.parse(document.querySelector("#ice").textContent)});
}

// Send one complete SDP including ICE candidates, avoiding a separate trickle channel.
export async function description(connection, initial) {
    await connection.setLocalDescription(initial);
    if (connection.iceGatheringState !== "complete") {
        await new Promise(resolve => {
            const timeout = setTimeout(done, 6000);
            function done() {
                clearTimeout(timeout);
                connection.removeEventListener("icegatheringstatechange", check);
                resolve();
            }
            function check() { if (connection.iceGatheringState === "complete") done(); }
            connection.addEventListener("icegatheringstatechange", check);
            check();
        });
    }
    return connection.localDescription.sdp;
}

export function warnings(rows, acknowledge) {
    const list = document.querySelector("#warnings");
    const state = JSON.stringify(rows);
    if (list.dataset.state === state) return;
    list.dataset.state = state;
    list.replaceChildren();
    if (!rows.length) list.textContent = "No warnings.";
    for (const warning of rows) {
        const item = document.createElement(acknowledge ? "p" : "li");
        const time = new Date(warning.sent_at).toLocaleTimeString();
        item.textContent = time + " · " + warning.reviewer__username + " · " + warning.message;
        if (warning.acknowledged_at) item.append(" · Acknowledged");
        else if (acknowledge) {
            const button = document.createElement("button");
            button.textContent = "Acknowledge";
            button.onclick = () => acknowledge(warning.id);
            item.append(button);
        } else item.append(" · Awaiting acknowledgement");
        list.append(item);
    }
}

export function announcements(rows) {
    const list = document.querySelector("#announcements");
    if (!list) return;
    const state = JSON.stringify(rows);
    if (list.dataset.state === state) return;
    list.dataset.state = state;
    list.replaceChildren();
    if (!rows.length) {
        list.textContent = "No announcements.";
        return;
    }
    for (const row of rows) {
        const item = document.createElement("p");
        const time = new Date(row.sent_at).toLocaleTimeString();
        item.textContent = time + " · " + row.author__username + " · " + row.message;
        list.append(item);
    }
}
