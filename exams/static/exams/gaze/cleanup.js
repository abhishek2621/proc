const data = document.querySelector("#gaze-cleanup").dataset;
try {
    sessionStorage.removeItem(data.key);
    sessionStorage.removeItem("gaze-events:/attempts/" + data.attempt + "/events");
    sessionStorage.removeItem("proctor-events:/attempts/" + data.attempt + "/events");
    localStorage.removeItem("attempt-draft:" + data.attempt);
} catch {}
