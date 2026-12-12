const paperForm = document.querySelector("#answers");
const palette = document.querySelector(".palette");
const questionLinks = [...palette.querySelectorAll("a")];

function updatePalette() {
    let answered = 0;
    for (const link of questionLinks) {
        const question = document.getElementById(link.hash.slice(1));
        const selected = Boolean(question.querySelector("input[type=radio]:checked, input[type=checkbox][name^='question-']:checked"));
        if (selected) answered++;
        link.dataset.answered = String(selected);
        const flagged = question.querySelector("[name=flagged]").checked;
        link.dataset.flagged = String(flagged);
        link.setAttribute("aria-label", "Question " + link.textContent + ", " + (selected ? "answered" : "unanswered") + (flagged ? ", flagged for review" : ""));
    }
    document.querySelector("#answered-count").textContent = answered;
    document.querySelector("#unanswered-count").textContent = questionLinks.length - answered;
}

if (matchMedia("(max-width: 700px)").matches) palette.open = false;
paperForm.addEventListener("change", updatePalette);
window.addEventListener("pageshow", updatePalette);
updatePalette();
