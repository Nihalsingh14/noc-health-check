const runButton = document.querySelector("#run-check");
const runState = document.querySelector("#run-state");
const deviceRows = document.querySelector("#device-rows");
const findingRows = document.querySelector("#finding-rows");
const emptyState = document.querySelector("#findings-empty");
const modeButtons = [...document.querySelectorAll("[data-mode]")];
let demoData;
let currentMode = "baseline";

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

function renderDevices() {
  const devices = demoData.devices.map((device) => {
    if (currentMode === "post" && device.hostname === "NOKIA-PE1") {
      return { ...device, status: "ALERT", alerts: device.alerts + 2 };
    }
    return device;
  });
  const alertCount = devices.reduce((total, device) => total + device.alerts, 0);
  const healthyCount = devices.filter((device) => device.status === "PASS").length;

  document.querySelector("#device-count").textContent = devices.length;
  document.querySelector("#healthy-count").textContent = healthyCount;
  document.querySelector("#alert-count").textContent = alertCount;
  document.querySelector("#fleet-status").textContent = alertCount ? "Attention needed" : "All clear";
  document.querySelector("#fleet-status").className = `status-pill ${alertCount ? "status-alert" : "status-pass"}`;

  deviceRows.innerHTML = devices.map((device) => `
    <tr>
      <td><div class="device-name">${escapeHtml(device.hostname)}</div><div class="device-ip">${escapeHtml(device.ip)}</div></td>
      <td class="platform-cell">${escapeHtml(device.platform)}</td>
      <td>${escapeHtml(device.cpu)}</td>
      <td class="${device.alerts ? "alert-count" : "clear-count"}">${device.alerts}</td>
      <td><span class="row-status ${device.status === "PASS" ? "pass" : "alert"}">${device.status === "PASS" ? "Healthy" : "Alert"}</span></td>
    </tr>
  `).join("");
}

function renderFindings() {
  const isPostChange = currentMode === "post";
  const findings = isPostChange ? demoData.postChangeFindings : demoData.baselineFindings;
  document.querySelector("#findings-title").textContent = isPostChange ? "Post-change findings" : "Sample alerts";
  modeButtons.forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.mode === currentMode));
  });
  emptyState.hidden = findings.length > 0;
  findingRows.innerHTML = findings.map((finding) => `
    <tr>
      <td class="device-name">${escapeHtml(finding.device)}</td>
      <td>${escapeHtml(finding.check)}</td>
      <td>${escapeHtml(finding.item)}</td>
      <td>${escapeHtml(finding.value)}${finding.change ? `<span class="change-label">${escapeHtml(finding.change)}</span>` : ""}</td>
      <td><span class="row-status ${finding.status === "PASS" ? "pass" : "alert"}">${escapeHtml(finding.status)}</span></td>
    </tr>
  `).join("");
}

async function loadDemo() {
  runButton.disabled = true;
  runState.textContent = "Loading built-in mock results…";
  try {
    const response = await fetch("demo-data.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`Demo data request failed (${response.status})`);
    demoData = await response.json();
    renderDevices();
    renderFindings();
    runState.textContent = "Mock check complete · no network devices contacted";
  } catch (error) {
    runState.textContent = "Unable to load demo results. Refresh to try again.";
    console.error(error);
  } finally {
    runButton.disabled = false;
  }
}

runButton.addEventListener("click", () => {
  currentMode = "baseline";
  loadDemo();
});

modeButtons.forEach((button) => {
  button.addEventListener("click", () => {
    currentMode = button.dataset.mode;
    renderDevices();
    renderFindings();
    runState.textContent = currentMode === "post"
      ? "Simulated maintenance regression · mock data only"
      : "Showing built-in sample results";
  });
});

document.querySelector("#dismiss-notice").addEventListener("click", () => {
  document.querySelector(".demo-notice").classList.add("dismissed");
});

loadDemo();
