const $ = (id) => document.getElementById(id);
let metadata = null;
let eventSource = null;

function showNotice(message, isError = true) {
  $("notice").textContent = message;
  $("notice").style.color = isError ? "#ffffff" : "#ff4f00";
}

function formatBytes(value) {
  if (!value) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function formatDuration(seconds) {
  if (!seconds) return "Duration unavailable";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return h ? `${h}:${String(m).padStart(2,"0")}:${String(s).padStart(2,"0")}` : `${m}:${String(s).padStart(2,"0")}`;
}

$("inspect").addEventListener("click", async () => {
  const url = $("url").value.trim();
  if (!url) return showNotice("Enter a YouTube URL.");
  $("inspect").disabled = true;
  showNotice("Inspecting...");
  try {
    const response = await fetch("/api/info", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({url})});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to inspect video.");
    metadata = data;
    $("thumbnail").src = data.thumbnail || "";
    $("title").textContent = data.title;
    $("duration").textContent = formatDuration(data.duration);
    $("format").replaceChildren(...data.formats.map((fmt) => {
      const option = document.createElement("option");
      option.value = fmt.format_id;
      const kind = fmt.has_video ? (fmt.has_audio ? "A/V" : "Video") : "Audio";
      option.textContent = `${fmt.label} · ${fmt.extension || "?"} · ${kind} · ${fmt.codec || "unknown"}`;
      return option;
    }));
    $("preview").hidden = false;
    showNotice("Ready to download.", false);
  } catch (error) {
    $("preview").hidden = true;
    showNotice(error.message);
  } finally {
    $("inspect").disabled = false;
  }
});

$("download").addEventListener("click", async () => {
  $("download").disabled = true;
  showNotice("Starting download...");
  try {
    const response = await fetch("/api/jobs", {method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify({url:$("url").value.trim(), format_id:$("format").value})});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Unable to start download.");
    $("progressPanel").hidden = false;
    eventSource?.close();
    eventSource = new EventSource(`/api/progress/${data.job_id}`);
    eventSource.onmessage = (event) => {
      const progress = JSON.parse(event.data);
      $("progressPercent").textContent = `${Math.round(progress.progress)}%`;
      $("progressBar").style.width = `${progress.progress}%`;
      $("progressStatus").textContent = progress.status === "complete" ? "Complete" : progress.status === "failed" ? "Failed" : "Downloading";
      const speed = progress.speed ? `${formatBytes(progress.speed)}/s` : "";
      const eta = progress.eta != null ? ` · ${Math.round(progress.eta)}s remaining` : "";
      $("progressDetails").textContent = `${formatBytes(progress.downloaded)} / ${formatBytes(progress.total)}${speed ? ` · ${speed}` : ""}${eta}`;
      if (progress.status === "complete") {
        eventSource.close();
        showNotice("Download complete.", false);
        window.location.assign(`/api/download/${data.job_id}`);
      }
      if (progress.status === "failed") {
        eventSource.close();
        showNotice(progress.error || "Download failed.");
      }
    };
  } catch (error) {
    showNotice(error.message);
  } finally {
    $("download").disabled = false;
  }
});
