document.addEventListener("DOMContentLoaded", () => {
    // 1. External Document Upload with Progress Indicator
    const uploadForm = document.getElementById("externalUploadForm");
    if (uploadForm) {
        const progressBox = document.getElementById("uploadProgressContainer");
        const progressBar = document.getElementById("uploadProgressBar");
        const progressStatus = document.getElementById("uploadProgressStatus");
        const uploadErrorAlert = document.getElementById("uploadClientError");
        const submitBtn = document.getElementById("uploadSubmitBtn");
        const fileInput = document.getElementById("report_file");
        const stepNodes = {
            upload: document.getElementById("stepUpload"),
            extract: document.getElementById("stepExtract"),
            summarize: document.getElementById("stepSummarize"),
            index: document.getElementById("stepIndex"),
        };

        const setStep = (activeKey, doneKeys = []) => {
            Object.entries(stepNodes).forEach(([key, el]) => {
                if (!el) return;
                el.classList.remove("active", "done");
                if (doneKeys.includes(key)) el.classList.add("done");
                else if (key === activeKey) el.classList.add("active");
            });
        };

        const showUploadError = (msg) => {
            if (uploadErrorAlert) {
                uploadErrorAlert.textContent = msg;
                uploadErrorAlert.classList.remove("d-none");
            }
        };

        uploadForm.addEventListener("submit", (event) => {
            event.preventDefault();
            if (uploadErrorAlert) uploadErrorAlert.classList.add("d-none");

            const file = fileInput && fileInput.files ? fileInput.files[0] : null;
            if (!file) {
                showUploadError("Please select a PDF or medical image file before uploading.");
                return;
            }
            if (file.size === 0) {
                showUploadError("The selected file is empty.");
                return;
            }
            if (file.size > 10 * 1024 * 1024) {
                showUploadError("File exceeds the 10 MB size limit.");
                return;
            }

            const formData = new FormData(uploadForm);
            if (progressBox) progressBox.classList.remove("d-none");
            if (submitBtn) {
                submitBtn.disabled = true;
                submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Processing...';
            }
            setStep("upload");

            const xhr = new XMLHttpRequest();
            xhr.open("POST", uploadForm.action, true);
            xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");

            xhr.upload.addEventListener("progress", (e) => {
                if (e.lengthComputable && progressBar && progressStatus) {
                    const pct = Math.min(45, Math.round((e.loaded / e.total) * 45));
                    progressBar.style.width = `${pct}%`;
                    progressBar.textContent = `${pct}%`;
                    progressStatus.textContent = "Uploading document securely...";
                }
            });

            xhr.upload.addEventListener("load", () => {
                if (progressBar && progressStatus) {
                    progressBar.style.width = "65%";
                    progressBar.textContent = "65%";
                    progressStatus.textContent = "Extracting text / running OCR, NLP summarization & indexing...";
                }
                setStep("extract", ["upload"]);
            });

            xhr.addEventListener("load", () => {
                let payload = {};
                try {
                    payload = JSON.parse(xhr.responseText || "{}");
                } catch (_) {
                    payload = {};
                }

                if (xhr.status >= 200 && xhr.status < 300 && payload.success) {
                    setStep("index", ["upload", "extract", "summarize", "index"]);
                    if (progressBar && progressStatus) {
                        progressBar.style.width = "100%";
                        progressBar.textContent = "100%";
                        progressBar.classList.remove("progress-bar-animated");
                        progressBar.classList.add("bg-success");
                        progressStatus.textContent = payload.message || "Completed! Redirecting...";
                    }
                    window.location.href = payload.redirect_url;
                    return;
                }

                if (submitBtn) {
                    submitBtn.disabled = false;
                    submitBtn.innerHTML = '<i class="bi bi-cloud-upload me-1"></i>Upload & Process Document';
                }
                if (progressBox) progressBox.classList.add("d-none");

                const errMsgs = payload.errors ? Object.values(payload.errors).join(" ") : "Upload failed. Please verify your inputs.";
                showUploadError(errMsgs);
            });

            xhr.addEventListener("error", () => {
                if (submitBtn) {
                    submitBtn.disabled = false;
                    submitBtn.innerHTML = '<i class="bi bi-cloud-upload me-1"></i>Upload & Process Document';
                }
                if (progressBox) progressBox.classList.add("d-none");
                showUploadError("Network error occurred while uploading the document.");
            });

            xhr.send(formData);
        });
    }

    // 2. Interactive RAG Q&A Chat
    const qaForm = document.getElementById("qaChatForm");
    const chatHistory = document.getElementById("chatHistory");
    const qaInput = document.getElementById("qaQuestionInput");
    const qaSubmitBtn = document.getElementById("qaSubmitBtn");
    const qaLoading = document.getElementById("qaLoadingIndicator");
    const qaError = document.getElementById("qaErrorAlert");
    const qaSessionInput = document.getElementById("qaSessionIdInput");
    const qaReportInput = document.getElementById("qaReportIdInput");

    if (chatHistory) {
        chatHistory.scrollTop = chatHistory.scrollHeight;
    }

    document.querySelectorAll(".quick-question-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            if (qaInput) {
                qaInput.value = btn.dataset.question || btn.textContent.trim();
                qaInput.focus();
            }
        });
    });

    const appendChatBubble = (role, text, citations = []) => {
        if (!chatHistory) return;
        const emptyState = document.getElementById("qaEmptyState");
        if (emptyState) emptyState.remove();

        const wrapper = document.createElement("div");
        wrapper.className = `mb-3 d-flex ${role === "user" ? "justify-content-end" : "justify-content-start"}`;

        const bubble = document.createElement("div");
        bubble.className = `p-3 shadow-sm small chat-bubble ${role === "user" ? "bg-primary-clinical text-white" : "bg-white border"}`;

        const title = document.createElement("div");
        title.className = "fw-bold mb-1";
        title.style.fontSize = "0.75rem";
        title.textContent = role === "user" ? "You" : "MediDoc Assistant";

        const body = document.createElement("div");
        body.style.whiteSpace = "pre-wrap";
        body.textContent = text;

        bubble.appendChild(title);
        bubble.appendChild(body);

        if (role === "assistant" && Array.isArray(citations) && citations.length > 0) {
            const refBar = document.createElement("div");
            refBar.className = "mt-2 pt-2 border-top text-muted";
            refBar.style.fontSize = "0.75rem";
            const strong = document.createElement("strong");
            strong.textContent = "References: ";
            refBar.appendChild(strong);
            citations.forEach((c) => {
                const badge = document.createElement("span");
                badge.className = "badge bg-light text-dark border me-1";
                badge.textContent = `${c.report_code} · Page ${c.page_number}`;
                refBar.appendChild(badge);
            });
            bubble.appendChild(refBar);
        }

        wrapper.appendChild(bubble);
        chatHistory.appendChild(wrapper);
        chatHistory.scrollTop = chatHistory.scrollHeight;
    };

    if (qaForm) {
        qaForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            if (qaError) qaError.classList.add("d-none");

            const question = (qaInput ? qaInput.value : "").trim();
            if (!question) return;

            appendChatBubble("user", question);
            if (qaInput) qaInput.value = "";
            if (qaSubmitBtn) qaSubmitBtn.disabled = true;
            if (qaLoading) qaLoading.classList.remove("d-none");

            try {
                const response = await fetch(qaForm.action, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-Requested-With": "XMLHttpRequest",
                    },
                    body: JSON.stringify({
                        report_id: qaReportInput ? qaReportInput.value : "",
                        session_id: qaSessionInput ? qaSessionInput.value : "",
                        question,
                    }),
                });
                const data = await response.json();
                if (!response.ok) {
                    throw new Error(data.error || "Unable to get an answer.");
                }
                if (qaSessionInput && data.session_id) {
                    qaSessionInput.value = data.session_id;
                }
                appendChatBubble("assistant", data.answer, data.citations || []);
            } catch (err) {
                if (qaError) {
                    qaError.textContent = err.message || "Error communicating with Q&A service.";
                    qaError.classList.remove("d-none");
                }
            } finally {
                if (qaSubmitBtn) qaSubmitBtn.disabled = false;
                if (qaLoading) qaLoading.classList.add("d-none");
                if (qaInput) qaInput.focus();
            }
        });
    }
});
