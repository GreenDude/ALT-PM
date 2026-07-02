(function () {
    const configNode = document.getElementById("recording-config");
    const toggleButton = document.getElementById("record-toggle");
    const statusNode = document.getElementById("recording-status");
    const timerNode = document.getElementById("recording-timer");
    const uploadForm = document.querySelector(".upload-form");
    const uploadTrigger = document.getElementById("recording-upload-trigger");
    const recordingInput = document.getElementById("recording-upload");

    if (!configNode || !toggleButton || !statusNode || !timerNode || !uploadForm || !uploadTrigger || !recordingInput) {
        return;
    }

    const fragmentSeconds = Number.parseInt(configNode.dataset.fragmentSeconds || "900", 10);
    const authCheckUrl = configNode.dataset.authCheckUrl;
    const uploadUrl = configNode.dataset.uploadUrl;
    const csrfTokenInput = uploadForm.querySelector("input[name='csrfmiddlewaretoken']");
    const csrfToken = csrfTokenInput ? csrfTokenInput.value : "";

    let mediaStream = null;
    let mediaRecorder = null;
    let audioChunks = [];
    let recordingSessionStartedAt = null;
    let currentFragmentStartedAt = null;
    let timerIntervalId = null;
    let rolloverTimeoutId = null;
    let shouldContinueRecording = false;
    let isStopping = false;

    const updateTimer = () => {
        if (!recordingSessionStartedAt) {
            timerNode.textContent = "00:00";
            return;
        }

        const elapsedMs = Date.now() - recordingSessionStartedAt.getTime();
        const totalSeconds = Math.max(0, Math.floor(elapsedMs / 1000));
        const minutes = String(Math.floor(totalSeconds / 60)).padStart(2, "0");
        const seconds = String(totalSeconds % 60).padStart(2, "0");
        timerNode.textContent = `${minutes}:${seconds}`;
    };

    const setIdleUi = () => {
        toggleButton.textContent = "Start recording";
        statusNode.textContent = "Idle";
        statusNode.classList.remove("is-recording");
        updateTimer();
    };

    const setRecordingUi = () => {
        toggleButton.textContent = "Stop recording";
        statusNode.textContent = "Recording";
        statusNode.classList.add("is-recording");
    };

    const redirectToLogin = (loginUrl) => {
        window.location.href = loginUrl || "/auth/login/";
    };

    // Check auth before browser side effects: microphone prompts and file picker
    // dialogs should not open after the ALT-Identity session has ended.
    const ensureAuthenticated = async () => {
        const response = await fetch(authCheckUrl, {
            headers: {
                "X-Requested-With": "XMLHttpRequest",
            },
            credentials: "same-origin",
            cache: "no-store",
        });

        if (response.ok) {
            return true;
        }

        const payload = await response.json().catch(() => ({}));
        if (response.status === 401 && payload.login_url) {
            redirectToLogin(payload.login_url);
            return false;
        }

        throw new Error(payload.error || "Authentication check failed.");
    };

    const floatTo16BitPCM = (view, offset, input) => {
        for (let index = 0; index < input.length; index += 1) {
            const sample = Math.max(-1, Math.min(1, input[index]));
            view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
            offset += 2;
        }
    };

    const writeString = (view, offset, value) => {
        for (let index = 0; index < value.length; index += 1) {
            view.setUint8(offset + index, value.charCodeAt(index));
        }
    };

    const encodeWav = (audioBuffer) => {
        const samples = audioBuffer.getChannelData(0);
        const buffer = new ArrayBuffer(44 + samples.length * 2);
        const view = new DataView(buffer);

        writeString(view, 0, "RIFF");
        view.setUint32(4, 36 + samples.length * 2, true);
        writeString(view, 8, "WAVE");
        writeString(view, 12, "fmt ");
        view.setUint32(16, 16, true);
        view.setUint16(20, 1, true);
        view.setUint16(22, 1, true);
        view.setUint32(24, audioBuffer.sampleRate, true);
        view.setUint32(28, audioBuffer.sampleRate * 2, true);
        view.setUint16(32, 2, true);
        view.setUint16(34, 16, true);
        writeString(view, 36, "data");
        view.setUint32(40, samples.length * 2, true);
        floatTo16BitPCM(view, 44, samples);

        return new Blob([view], { type: "audio/wav" });
    };

    const convertBlobToWav = async (blob) => {
        const audioContext = new AudioContext();
        try {
            const arrayBuffer = await blob.arrayBuffer();
            const decoded = await audioContext.decodeAudioData(arrayBuffer);
            return encodeWav(decoded);
        } finally {
            await audioContext.close();
        }
    };

    const uploadFragment = async (blob, startedAt, isFinalFragment) => {
        const wavBlob = await convertBlobToWav(blob);
        const formData = new FormData();
        formData.append("recording", wavBlob, "fragment.wav");
        formData.append("started_at", startedAt.toISOString());
        formData.append("is_final_fragment", isFinalFragment ? "true" : "false");

        const response = await fetch(uploadUrl, {
            method: "POST",
            headers: {
                "X-CSRFToken": csrfToken,
                "X-Requested-With": "XMLHttpRequest",
            },
            body: formData,
            credentials: "same-origin",
        });

        if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            if (response.status === 401 && payload.login_url) {
                redirectToLogin(payload.login_url);
                return;
            }
            throw new Error(payload.error || "Recording fragment upload failed.");
        }
    };

    const cleanupTimers = () => {
        if (timerIntervalId) {
            window.clearInterval(timerIntervalId);
            timerIntervalId = null;
        }
        if (rolloverTimeoutId) {
            window.clearTimeout(rolloverTimeoutId);
            rolloverTimeoutId = null;
        }
    };

    const releaseStream = () => {
        if (mediaStream) {
            mediaStream.getTracks().forEach((track) => track.stop());
            mediaStream = null;
        }
    };

    const finalizeStop = () => {
        cleanupTimers();
        releaseStream();
        mediaRecorder = null;
        audioChunks = [];
        recordingSessionStartedAt = null;
        currentFragmentStartedAt = null;
        shouldContinueRecording = false;
        isStopping = false;
        setIdleUi();
    };

    const stopLocalRecordingBeforeFinalUpload = () => {
        cleanupTimers();
        releaseStream();
        mediaRecorder = null;
        recordingSessionStartedAt = null;
        currentFragmentStartedAt = null;
        shouldContinueRecording = false;
        isStopping = false;
        setIdleUi();
        statusNode.textContent = "Processing final fragment";
        toggleButton.disabled = true;
    };

    const scheduleRollover = () => {
        rolloverTimeoutId = window.setTimeout(() => {
            if (mediaRecorder && mediaRecorder.state === "recording") {
                mediaRecorder.stop();
            }
        }, fragmentSeconds * 1000);
    };

    const startFragment = () => {
        if (!mediaStream) {
            return;
        }

        audioChunks = [];
        currentFragmentStartedAt = new Date();
        mediaRecorder = new MediaRecorder(mediaStream);

        mediaRecorder.addEventListener("dataavailable", (event) => {
            if (event.data && event.data.size > 0) {
                audioChunks.push(event.data);
            }
        });

        mediaRecorder.addEventListener("stop", async () => {
            const fragmentBlob = new Blob(audioChunks, { type: mediaRecorder.mimeType || "audio/webm" });
            const fragmentStartedAt = currentFragmentStartedAt;
            const isFinalFragment = isStopping;
            audioChunks = [];

            try {
                if (isFinalFragment) {
                    stopLocalRecordingBeforeFinalUpload();
                }
                if (fragmentBlob.size > 0 && fragmentStartedAt) {
                    await uploadFragment(fragmentBlob, fragmentStartedAt, isFinalFragment);
                }
            } catch (error) {
                console.error(error);
                statusNode.textContent = "Upload failed";
                statusNode.classList.remove("is-recording");
                toggleButton.disabled = false;
                shouldContinueRecording = false;
                finalizeStop();
                window.alert(error.message);
                return;
            }

            if (shouldContinueRecording && !isStopping) {
                startFragment();
                return;
            }

            finalizeStop();
            window.location.reload();
        });

        mediaRecorder.start();
        scheduleRollover();
    };

    const startRecording = async () => {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
            window.alert("This browser does not support microphone recording.");
            return;
        }

        toggleButton.disabled = true;

        try {
            const authenticated = await ensureAuthenticated();
            if (!authenticated) {
                return;
            }
            mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
            shouldContinueRecording = true;
            isStopping = false;
            recordingSessionStartedAt = new Date();
            timerIntervalId = window.setInterval(updateTimer, 1000);
            updateTimer();
            setRecordingUi();
            startFragment();
        } catch (error) {
            console.error(error);
            window.alert(error.message || "Microphone access was not granted.");
            finalizeStop();
        } finally {
            toggleButton.disabled = false;
        }
    };

    const stopRecording = () => {
        if (!mediaRecorder || mediaRecorder.state !== "recording") {
            return;
        }

        toggleButton.disabled = true;
        shouldContinueRecording = false;
        isStopping = true;
        cleanupTimers();
        toggleButton.textContent = "Start recording";
        statusNode.textContent = "Uploading final fragment";
        statusNode.classList.remove("is-recording");
        mediaRecorder.stop();
    };

    toggleButton.addEventListener("click", () => {
        if (mediaRecorder && mediaRecorder.state === "recording") {
            stopRecording();
            return;
        }
        startRecording();
    });

    uploadTrigger.addEventListener("click", async () => {
        uploadTrigger.disabled = true;
        try {
            const authenticated = await ensureAuthenticated();
            if (!authenticated) {
                return;
            }
            recordingInput.click();
        } catch (error) {
            console.error(error);
            window.alert(error.message || "Authentication check failed.");
        } finally {
            uploadTrigger.disabled = false;
        }
    });

    uploadForm.addEventListener("submit", async (event) => {
        if (uploadForm.dataset.authenticatedSubmit === "true") {
            delete uploadForm.dataset.authenticatedSubmit;
            return;
        }

        event.preventDefault();
        const submitter = event.submitter || null;
        try {
            const authenticated = await ensureAuthenticated();
            if (!authenticated) {
                return;
            }
            uploadForm.dataset.authenticatedSubmit = "true";
            if (typeof uploadForm.requestSubmit === "function") {
                if (submitter) {
                    uploadForm.requestSubmit(submitter);
                } else {
                    uploadForm.requestSubmit();
                }
                return;
            }
            uploadForm.submit();
        } catch (error) {
            console.error(error);
            window.alert(error.message || "Authentication check failed.");
        }
    });

    recordingInput.addEventListener("change", () => {
        if (recordingInput.files.length) {
            if (typeof uploadForm.requestSubmit === "function") {
                uploadForm.requestSubmit();
                return;
            }
            uploadForm.dispatchEvent(new Event("submit", { cancelable: true }));
        }
    });

    setIdleUi();
})();
