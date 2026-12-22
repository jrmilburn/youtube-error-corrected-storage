"use strict";
const $ = (s) => document.querySelector(s);
const canvas = $("canvas"),
  ctx = canvas.getContext("2d"),
  video = $("video"),
  seek = $("#seek"),
  speed = $("#speed");
const profile = $("#profile"),
  playClip = $("#play-clip"),
  input = $("#file"),
  drop = $("#drop"),
  run = $("#run"),
  download = $("#download"),
  downloadOnly = $("#download-only");
let mode = "encode",
  file,
  busy = false,
  timer,
  localURL;
for (const size of [4, 8, 12, 16])
  for (const n of [1, 2, 3]) {
    const id = size + "x" + n;
    profile.add(
      new Option(
        size + " px · hold " + n + (id === "8x2" ? " (default)" : ""),
        id,
      ),
    );
  }
profile.value = "8x2";
function clock(sec) {
  return (
    Math.floor(sec / 60) + ":" + String(Math.floor(sec % 60)).padStart(2, "0")
  );
}
function paint() {
  const [cell, hold] = profile.value.split("x").map(Number);
  const w = Math.floor(1920 / cell),
    h = Math.floor(1080 / cell);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const frame = ctx.createImageData(w, h);
  let seed = Math.floor(Number(seek.value) / hold) + 718;
  for (let i = 0; i < frame.data.length; i += 4) {
    seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
    const value = seed >>> 31 ? 224 : 32;
    frame.data[i] = frame.data[i + 1] = frame.data[i + 2] = value;
    frame.data[i + 3] = 255;
  }
  ctx.putImageData(frame, 0, 0);
}
function update() {
  if (video.hidden) paint();
  seek.style.setProperty("--pos", (100 * seek.value) / seek.max + "%");
  $("#time").textContent =
    clock(seek.value / 30) + " / " + clock(seek.max / 30);
}
function playing(on) {
  $("#play").setAttribute("aria-label", on ? "Pause" : "Play");
  $("#glyph").setAttribute(
    "d",
    on ? "M6 5h4v14H6zM14 5h4v14h-4z" : "M7 4 20 12 7 20z",
  );
}
function pause() {
  video.pause();
  clearInterval(timer);
  timer = null;
  playing(false);
}
function step(n) {
  pause();
  seek.value = Number(seek.value) + n;
  if (!video.hidden) video.currentTime = seek.value / 30;
  update();
}
function toggle() {
  if (!playClip.hidden) {
    playClip.click();
    return;
  }
  if (video.controls) {
    if (video.paused) video.play().catch(playbackError);
    else video.pause();
    return;
  }
  if (timer || !video.paused) return pause();
  if (seek.value === seek.max) step(-Number(seek.max));
  if (video.hidden) {
    playing(true);
    timer = setInterval(
      () => {
        seek.stepUp();
        update();
        if (seek.value === seek.max) pause();
      },
      1000 / (30 * Number(speed.value)),
    );
  } else {
    video.playbackRate = Number(speed.value);
    video.play().catch(() => playing(false));
  }
}
function preview(url, label = "Sample static") {
  pause();
  $("#player").classList.remove("recovered");
  $("#display").style.removeProperty("--clip-ratio");
  playClip.hidden = true;
  playClip.onclick = null;
  video.controls = false;
  video.muted = true;
  if (localURL) URL.revokeObjectURL(localURL);
  localURL = url?.startsWith("blob:") ? url : null;
  video.hidden = !url;
  canvas.hidden = !!url;
  if (url) video.src = url;
  else {
    video.removeAttribute("src");
    video.load();
  }
  $("#caption").textContent = label;
  seek.max = url ? 1 : 300;
  seek.value = 0;
  update();
}
function offerClip(data) {
  // Only request the verified video following an explicit playback gesture.
  preview(null, data.name);
  $("#player").classList.add("recovered");
  canvas.hidden = true;
  playClip.hidden = false;
  const start = () => {
    if (video.controls && video.getAttribute("src") === data.preview) {
      video.currentTime = 0;
      video.play().catch(playbackError);
      return;
    }
    playClip.hidden = true;
    video.hidden = false;
    video.controls = true;
    video.muted = false;
    video.playbackRate = 1;
    video.src = data.preview;
    video.play().catch(playbackError);
  };
  playClip.onclick = start;
  download.onclick = start;
  downloadOnly.href = data.url;
  downloadOnly.download = data.name;
  downloadOnly.hidden = false;
}
function playbackError(error) {
  if (error.name === "AbortError" || !video.controls) return;
  $("#caption").textContent =
    "Playback unavailable. You can still download the verified file.";
}
video.onloadedmetadata = () => {
  if (video.controls && video.videoWidth && video.videoHeight) {
    $("#display").style.setProperty(
      "--clip-ratio",
      video.videoWidth / video.videoHeight,
    );
  }
  seek.max = Math.max(1, Math.round(video.duration * 30));
  update();
};
video.ontimeupdate = () => {
  if (!video.hidden) {
    seek.value = Math.round(video.currentTime * 30);
    update();
  }
};
video.onplay = () => playing(true);
video.onpause = () => playing(false);
video.onerror = () => {
  if (video.controls) return playbackError(video.error);
  if (!video.hidden) preview(null, "Preview unavailable in this browser");
};
$("#play").onclick = toggle;
$("#prev").onclick = () => step(-1);
$("#next").onclick = () => step(1);
seek.oninput = () => step(0);
speed.onchange = () => {
  if (timer) {
    pause();
    toggle();
  } else video.playbackRate = Number(speed.value);
};
function presentation(on) {
  document.body.classList.toggle("present", on);
  $("#present").setAttribute("aria-pressed", on);
}
$("#exit").onclick = () => presentation(false);
$("#present").onclick = () => presentation(true);
$("#display").onclick = () => {
  if (!video.controls && playClip.hidden) toggle();
};
$("#display").ondblclick = () => {
  if (!video.controls)
    presentation(!document.body.classList.contains("present"));
};
document.addEventListener("keydown", (e) => {
  if (e.altKey || e.metaKey || e.ctrlKey) return;
  if (e.key === "Escape") presentation(false);
  if (e.key.toLowerCase() === "p")
    presentation(!document.body.classList.contains("present"));
  if (e.target.matches("select,input,video")) return;
  if (e.code === "Space" && !e.target.matches("button,a")) {
    e.preventDefault();
    toggle();
  }
  if (!playClip.hidden) return;
  if (e.key === "ArrowLeft") step(-1);
  if (e.key === "ArrowRight") step(1);
});
function status(message, kind = "") {
  $("#status").className = kind;
  $("#status").textContent = message;
}
function choose(next) {
  if (busy) return;
  file = next;
  const enc = mode === "encode";
  $("#prompt").textContent = file
    ? file.name
    : enc
      ? "Drop a file here"
      : "Drop a video here";
  $("#hint").textContent = file
    ? file.size.toLocaleString() + " bytes · Choose another"
    : enc
      ? "or choose a file"
      : "or choose a video";
  download.hidden = true;
  download.onclick = null;
  downloadOnly.hidden = true;
  run.hidden = false;
  $("details").hidden = true;
  $("details").open = false;
  status("");
  if (!enc && file) preview(URL.createObjectURL(file), file.name);
  else preview();
}
function switchMode(next) {
  if (mode === next || busy) return;
  mode = next;
  for (const id of ["encode", "decode"])
    $("#" + id).setAttribute("aria-pressed", id === mode);
  $("#options").hidden = mode === "decode";
  input.accept = mode === "encode" ? "" : "video/*,.mkv,.webm";
  $("#run span").textContent = mode === "encode" ? "Encode" : "Decode";
  choose();
}
$("#encode").onclick = () => switchMode("encode");
$("#decode").onclick = () => switchMode("decode");
drop.onclick = () => input.click();
input.onchange = () => {
  if (input.files.length) choose(input.files[0]);
  input.value = "";
};
profile.onchange = () => choose(file);
$("#correction").onchange = () => choose(file);
drop.ondragover = (e) => {
  e.preventDefault();
  drop.classList.add("drag");
};
drop.ondragleave = () => drop.classList.remove("drag");
drop.ondrop = (e) => {
  e.preventDefault();
  drop.classList.remove("drag");
  if (e.dataTransfer.files.length) choose(e.dataTransfer.files[0]);
};
run.onclick = async () => {
  if (!file) return input.click();
  busy = true;
  const enc = mode === "encode";
  for (const el of $("#panel").querySelectorAll("button,select"))
    el.disabled = true;
  status(
    enc ? "Encoding video locally…" : "Recovering file and checking SHA-256…",
  );
  try {
    const response = await fetch("/" + mode, {
      method: "POST",
      headers: {
        "X-Filename": encodeURIComponent(file.name),
        "X-Profile": profile.value,
        "X-Error-Correction": $("#correction").value,
      },
      body: file,
    });
    const data = await response.json();
    $("details").hidden = false;
    $("pre").textContent = data.stats || "SHA-256\n" + data.digest;
    if (!response.ok) throw new Error(data.error);
    if (enc) preview(data.url, data.name);
    else if (data.preview) offerClip(data);
    download.href = data.url;
    download.download = data.name;
    download.textContent = enc
      ? "Download MP4"
      : data.preview
        ? "Download & play"
        : "Download recovered file";
    download.hidden = false;
    run.hidden = true;
    status(enc ? "Video ready" : "SHA-256 passed · " + data.name, "success");
  } catch (error) {
    status(error.message, "error");
  } finally {
    busy = false;
    for (const el of $("#panel").querySelectorAll("button,select"))
      el.disabled = false;
  }
};
choose();
