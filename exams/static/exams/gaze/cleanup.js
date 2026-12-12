const data = document.querySelector("#gaze-cleanup").dataset;
try {
    sessionStorage.removeItem(data.key);
    sessionStorage.removeItem("gaze-events:/attempts/" + data.attempt + "/events");
} catch {}
