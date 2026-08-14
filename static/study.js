const study = document.querySelector(".study");
if (study) {
  const level = study.dataset.level;
  const pack = study.dataset.pack;
  const mode = study.dataset.mode || "study";
  const isQuiz = mode === "quiz";
  const card = document.getElementById("card");
  const english = document.getElementById("english");
  const turkish = document.getElementById("turkish");
  const meta = document.getElementById("meta");
  const counter = document.getElementById("counter");
  const stage = document.getElementById("stage");
  const empty = document.getElementById("empty");
  const emptyText = document.getElementById("empty-text");

  let deck = [];
  let index = 0;
  let knownCount = 0;
  let unknownCount = 0;
  let busy = false;

  function setHidden(el, isHidden) {
    el.classList.toggle("hidden", isHidden);
    el.hidden = isHidden;
  }

  function current() {
    return deck[index];
  }

  function render() {
    const word = current();
    if (!word) {
      setHidden(stage, true);
      setHidden(empty, false);
      if (isQuiz) {
        emptyText.textContent = `Test bitti: ${knownCount} doğru, ${unknownCount} yanlış. Bu sonuç kaydedilmedi.`;
      } else {
        emptyText.textContent = `${knownCount} kelime bildin, ${unknownCount} kelime tekrar listesine alındı.`;
      }
      counter.textContent = isQuiz ? "Test bitti" : "Deste bitti";
      return;
    }
    setHidden(empty, true);
    setHidden(stage, false);
    card.classList.remove("flipped");
    english.textContent = word.english;
    turkish.textContent = word.turkish;
    const bits = [word.level];
    if (isQuiz) bits.push("Test");
    if (mode === "unknown") bits.push("Bilmediklerim");
    if (word.pack) bits.push(`Grup ${word.pack}`);
    if (word.pos_tr) bits.push(word.pos_tr);
    if (word.sense) bits.push(word.sense);
    meta.textContent = bits.join(" · ");
    counter.textContent = `${index + 1} / ${deck.length}`;
  }

  async function parseResponse(res) {
    if (res.status === 401) {
      window.location.href = "/giris?next=" + encodeURIComponent(window.location.pathname);
      throw new Error("auth");
    }
    if (!res.ok) {
      throw new Error("request");
    }
    return res.json();
  }

  async function answer(status) {
    const word = current();
    if (!word || busy) return;
    busy = true;
    try {
      if (!isQuiz) {
        await fetch("/api/cevap", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ word_id: word.id, status }),
        }).then(parseResponse);
      }
      if (status === "known") knownCount += 1;
      else unknownCount += 1;
      index += 1;
      render();
    } catch (_error) {
      counter.textContent = "Cevap kaydedilemedi. Tekrar dene.";
    } finally {
      busy = false;
    }
  }

  card.addEventListener("click", () => {
    card.classList.toggle("flipped");
  });
  document.getElementById("known").addEventListener("click", () => answer("known"));
  document.getElementById("unknown").addEventListener("click", () => answer("unknown"));
  document.addEventListener("keydown", (event) => {
    if (event.target.matches("input, textarea")) return;
    if (event.code === "Space") {
      event.preventDefault();
      card.classList.toggle("flipped");
    }
    if (event.key === "1") answer("known");
    if (event.key === "2") answer("unknown");
  });

  let query = `/api/destesi?level=${encodeURIComponent(level)}&mode=${encodeURIComponent(mode)}`;
  if (level !== "TEKRAR" && pack && pack !== "0") {
    query += `&pack=${encodeURIComponent(pack)}`;
  }
  fetch(query)
    .then(parseResponse)
    .then((data) => {
      deck = data.words || [];
      if (!deck.length) {
        setHidden(empty, false);
        if (level === "TEKRAR") {
          emptyText.textContent = "Bilmediğin kelime yok. Önce bir seviye çalış.";
        } else if (mode === "unknown") {
          emptyText.textContent = "Bu grupta bilmediğin kelime yok.";
        } else if (isQuiz) {
          emptyText.textContent = "Bu test için kelime bulunamadı.";
        } else {
          emptyText.textContent = "Bu gruptaki kelimeleri zaten biliyorsun.";
        }
        counter.textContent = "0 kart";
        return;
      }
      render();
    })
    .catch((error) => {
      if (error.message === "auth") return;
      counter.textContent = "Kartlar yüklenemedi. Sayfayı yenile.";
    });
}
