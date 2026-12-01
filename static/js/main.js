document.addEventListener("DOMContentLoaded", () => {
    const checkBtn = document.getElementById("checkHealthBtn");
    const healthBadge = document.getElementById("healthBadge");
    const appStatus = document.getElementById("appStatus");
    const dbStatus = document.getElementById("dbStatus");
    const envStatus = document.getElementById("envStatus");

    async function refreshHealthStatus() {
        if (!healthBadge) return;

        healthBadge.className = "badge bg-secondary";
        healthBadge.textContent = "Checking...";

        try {
            const response = await fetch("/health");
            const data = await response.json();

            if (response.ok && data.status === "healthy") {
                healthBadge.className = "badge bg-success";
                healthBadge.textContent = "Healthy";
            } else {
                healthBadge.className = "badge bg-warning text-dark";
                healthBadge.textContent = "Degraded";
            }

            appStatus.textContent = data.application || "unknown";
            dbStatus.textContent = data.database || "unknown";
            envStatus.textContent = data.environment || "unknown";
        } catch (error) {
            healthBadge.className = "badge bg-danger";
            healthBadge.textContent = "Offline";
            appStatus.textContent = "unreachable";
            dbStatus.textContent = "unknown";
            envStatus.textContent = "unknown";
        }
    }

    if (checkBtn) {
        checkBtn.addEventListener("click", refreshHealthStatus);
    }

    refreshHealthStatus();
});
