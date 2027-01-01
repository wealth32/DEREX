document.addEventListener("DOMContentLoaded", () => {
  const realtimeSocket = window.io
    ? window.io({ reconnection: true, reconnectionDelay: 500, reconnectionDelayMax: 5000 })
    : null;
  const seenNotificationIds = new Set();
  const notificationSettings = window.DEREX_NOTIFICATION_SETTINGS || {};

  function updateUnreadCount(value) {
    const count = Math.max(0, Number(value) || 0);
    document.querySelectorAll("[data-unread-badge]").forEach((badge) => {
      badge.hidden = count === 0;
      badge.textContent = count > 99 ? "99+" : String(count);
    });
    document.querySelectorAll(".notify-link").forEach((link) => {
      link.setAttribute("aria-label", `Notifications${count ? `, ${count} unread` : ""}`);
    });
    document.querySelectorAll("[data-unread-label]").forEach((label) => {
      label.textContent = `Notifications${count ? ` (${count})` : ""}`;
    });
  }

  function playNotificationSound() {
    if (!notificationSettings.soundEnabled) return;
    try {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (!AudioContextClass) return;
      const context = new AudioContextClass();
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = 740;
      gain.gain.setValueAtTime(0.0001, context.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.08, context.currentTime + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.16);
      oscillator.connect(gain);
      gain.connect(context.destination);
      oscillator.start();
      oscillator.stop(context.currentTime + 0.17);
      oscillator.addEventListener("ended", () => context.close(), { once: true });
    } catch (error) {
      console.warn("Could not play the message notification sound.", error);
    }
  }

  function showRealtimeNotification(notification) {
    if (!notification || notification.id == null || seenNotificationIds.has(String(notification.id))) {
      return;
    }
    seenNotificationIds.add(String(notification.id));
    if (seenNotificationIds.size > 200) {
      seenNotificationIds.delete(seenNotificationIds.values().next().value);
    }
    const stack = document.getElementById("realtime-toast-stack");
    if (!stack) return;
    const toast = document.createElement("a");
    toast.className = "realtime-notification";
    toast.href = notification.link || "/messages";
    toast.dataset.notificationId = String(notification.id);

    const avatar = document.createElement("span");
    avatar.className = "realtime-notification-avatar";
    avatar.textContent = (notification.sender || "F").slice(0, 1);
    if (notification.avatar_url) {
      const image = document.createElement("img");
      image.src = notification.avatar_url;
      image.alt = "";
      image.addEventListener("error", () => image.remove(), { once: true });
      avatar.append(image);
    }
    const copy = document.createElement("span");
    copy.className = "realtime-notification-copy";
    const sender = document.createElement("strong");
    sender.textContent = notification.sender || "Friend Hub";
    const preview = document.createElement("small");
    preview.textContent = notification.preview || "Sent you a message";
    copy.append(sender, preview);
    toast.append(avatar, copy);
    stack.prepend(toast);
    playNotificationSound();
    window.setTimeout(() => {
      toast.classList.add("leaving");
      window.setTimeout(() => toast.remove(), 220);
    }, 5200);
  }

  if (realtimeSocket) {
    realtimeSocket.on("notification:new", (notification) => {
      updateUnreadCount(notification.unread_count);
      showRealtimeNotification(notification);
    });
    realtimeSocket.on("notification:count", (event) => {
      updateUnreadCount(event?.unread_count);
    });
  }

  const pushButton = document.querySelector("[data-enable-push]");
  const pushStatus = document.querySelector("[data-push-status]");
  const pushSettingsForm = document.querySelector("[data-notification-settings]");
  const browserPushInput = pushSettingsForm?.querySelector('input[name="browser_push"]');
  const pushCsrfToken = pushSettingsForm?.querySelector('input[name="csrf_token"]')?.value
    || notificationSettings.csrfToken;

  function setPushStatus(message) {
    if (pushStatus) pushStatus.textContent = message;
  }

  function decodeApplicationServerKey(value) {
    const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");
    return Uint8Array.from(window.atob(padded), (character) => character.charCodeAt(0));
  }

  pushButton?.addEventListener("click", async () => {
    if (!("serviceWorker" in navigator) || !("Notification" in window)
      || !("PushManager" in window)) {
      setPushStatus("This browser does not support web push notifications.");
      return;
    }
    if (Notification.permission === "denied") {
      setPushStatus("Notifications are blocked in browser settings. Change that setting to enable them.");
      return;
    }
    try {
      let permission = Notification.permission;
      if (permission === "default") permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setPushStatus("Permission was not granted. Friend Hub will not ask again automatically.");
        return;
      }

      const keyResponse = await fetch("/api/push/public-key", { credentials: "same-origin" });
      const keyData = await keyResponse.json();
      if (!keyResponse.ok || !keyData.enabled || !keyData.public_key) {
        setPushStatus("Browser push is not configured on this server yet.");
        return;
      }
      const registration = await navigator.serviceWorker.register("/service-worker.js");
      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: decodeApplicationServerKey(keyData.public_key),
        });
      }
      const response = await fetch("/api/push-subscriptions", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": pushCsrfToken,
        },
        body: JSON.stringify(subscription.toJSON()),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not save this browser subscription.");
      if (browserPushInput) browserPushInput.checked = true;
      setPushStatus("Browser notifications are enabled for this device.");
    } catch (error) {
      console.error("Could not enable browser push notifications.", error);
      setPushStatus(error.message || "Could not enable browser notifications.");
    }
  });

  pushSettingsForm?.addEventListener("submit", async (event) => {
    if (browserPushInput?.checked) return;
    event.preventDefault();
    try {
      const response = await fetch("/api/push-subscriptions/disable", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": pushCsrfToken },
      });
      if (!response.ok) throw new Error("Could not disable browser notifications.");
      pushSettingsForm.submit();
    } catch (error) {
      console.error("Could not disable browser push notifications.", error);
      setPushStatus(error.message);
    }
  });

  document.querySelectorAll(".notification-item[data-notification-id]").forEach((link) => {
    link.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        const response = await fetch(
          `/api/notifications/${encodeURIComponent(link.dataset.notificationId)}/read`,
          {
            method: "POST",
            credentials: "same-origin",
            headers: { "X-CSRFToken": notificationSettings.csrfToken },
          },
        );
        if (response.ok) {
          const result = await response.json();
          updateUnreadCount(result.unread_count);
        }
      } catch (error) {
        console.warn("Could not mark this notification as read.", error);
      }
      window.location.assign(link.href);
    });
  });

  const avatarInput = document.getElementById("avatar-upload");
  const avatarPreview = document.querySelector(".avatar-editor .avatar");
  let previewUrl = "";

  avatarInput?.addEventListener("change", () => {
    const file = avatarInput.files?.[0];
    if (!file || !avatarPreview) return;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    let image = avatarPreview.querySelector(".avatar-photo");
    if (!image) {
      image = document.createElement("img");
      image.className = "avatar-photo";
      image.alt = "";
      avatarPreview.append(image);
    }
    image.src = previewUrl;
  });

  document.querySelectorAll("[data-composer-field]").forEach((button) => {
    button.addEventListener("click", () => {
      const field = document.querySelector(
        `[data-composer-input="${button.dataset.composerField}"]`,
      );
      if (!field) return;
      field.hidden = !field.hidden;
      button.setAttribute("aria-expanded", String(!field.hidden));
      if (!field.hidden) field.focus();
    });
  });

  document.querySelectorAll("[data-view-target]").forEach((button) => {
    button.addEventListener("click", () => {
      const views = button.closest("main")?.querySelectorAll(".tab-view") || [];
      views.forEach((view) => {
        view.hidden = view.id !== button.dataset.viewTarget;
      });
      button.parentElement.querySelectorAll("[data-view-target]").forEach((tab) => {
        const selected = tab === button;
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
      });
    });
  });

  document.querySelectorAll("[data-results-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      const selectedCategory = button.dataset.resultsFilter;
      document.querySelectorAll("[data-results-category]").forEach((section) => {
        section.hidden = selectedCategory !== "all"
          && section.dataset.resultsCategory !== selectedCategory;
      });
      button.parentElement.querySelectorAll("[data-results-filter]").forEach((tab) => {
        const selected = tab === button;
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
      });
    });
  });

  const storyDialogs = Array.from(document.querySelectorAll("[data-story-group]"));
  let activeStoryDialog = null;
  let storyTimer = 0;
  const storyForm = document.getElementById("story-form");
  document.querySelectorAll("[data-open-story-form]").forEach((button) => {
    button.addEventListener("click", () => {
      if (storyForm instanceof HTMLDialogElement) storyForm.showModal();
    });
  });

  function showStory(groupIndex, slideIndex) {
    const dialog = storyDialogs[groupIndex];
    if (!dialog) {
      activeStoryDialog?.close();
      activeStoryDialog = null;
      return;
    }
    const slides = Array.from(dialog.querySelectorAll("[data-story-slide]"));
    if (slideIndex < 0) {
      showStory(groupIndex - 1, storyDialogs[groupIndex - 1]
        ? storyDialogs[groupIndex - 1].querySelectorAll("[data-story-slide]").length - 1 : 0);
      return;
    }
    if (slideIndex >= slides.length) {
      showStory(groupIndex + 1, 0);
      return;
    }
    if (activeStoryDialog && activeStoryDialog !== dialog) activeStoryDialog.close();
    activeStoryDialog = dialog;
    if (!dialog.open) dialog.showModal();
    window.clearTimeout(storyTimer);
    const currentSlide = slides[slideIndex];
    const video = currentSlide.querySelector("video");
    const duration = video
      ? (Number.isFinite(video.duration) && video.duration > 0
        ? Math.min(Math.max(video.duration * 1000, 5500), 30000) : 15000)
      : 5500;
    dialog.dataset.currentSlide = String(slideIndex);
    slides.forEach((slide, index) => {
      slide.hidden = index !== slideIndex;
      slide.querySelectorAll("video").forEach((video) => {
        if (index !== slideIndex) {
          video.pause();
          video.currentTime = 0;
        }
      });
    });
    dialog.querySelectorAll("[data-story-progress]").forEach((segment, index) => {
      const fill = segment.querySelector("i");
      segment.classList.toggle("is-complete", index < slideIndex);
      segment.classList.toggle("is-current", index === slideIndex);
      if (fill) {
        fill.style.animation = "none";
        if (index === slideIndex) {
          void fill.offsetWidth;
          fill.style.animation = `story-progress-fill ${duration}ms linear forwards`;
        }
      }
    });
    const timeLabel = dialog.querySelector("[data-story-timestamp]");
    const storyDate = new Date(`${currentSlide.dataset.storyTime}Z`);
    if (timeLabel && !Number.isNaN(storyDate.getTime())) {
      timeLabel.textContent = `Shared ${storyDate.toLocaleString([], {
        month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
      })}`;
    }
    const status = dialog.querySelector(".story-viewer-status");
    if (status) status.textContent = "";
    video?.addEventListener("ended", () => {
      if (activeStoryDialog === dialog) showStory(groupIndex, slideIndex + 1);
    }, { once: true });
    storyTimer = window.setTimeout(() => showStory(groupIndex, slideIndex + 1), duration);
    const token = storyForm?.querySelector('input[name="csrf_token"]')?.value;
    if (currentSlide.dataset.storyId && token) {
      fetch(`/stories/${currentSlide.dataset.storyId}/view`, {
        method: "POST",
        headers: { "X-CSRFToken": token },
        credentials: "same-origin",
      }).then((response) => {
        if (!response.ok && status) status.textContent = "Could not record this story view.";
      }).catch(() => {
        if (status) status.textContent = "Could not record this story view.";
      });
    }
  }

  function moveStory(step) {
    if (!activeStoryDialog) return;
    const groupIndex = storyDialogs.indexOf(activeStoryDialog);
    showStory(groupIndex, Number(activeStoryDialog.dataset.currentSlide || 0) + step);
  }

  document.querySelectorAll("[data-story-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.storyOpen);
      if (!(dialog instanceof HTMLDialogElement)) return;
      showStory(storyDialogs.indexOf(dialog), 0);
    });
  });
  const storyTrigger = document.getElementById(window.location.hash.slice(1));
  if (storyTrigger?.dataset.storyOpen) {
    const dialog = document.getElementById(storyTrigger.dataset.storyOpen);
    if (dialog instanceof HTMLDialogElement) showStory(storyDialogs.indexOf(dialog), 0);
  }
  document.querySelectorAll("[data-story-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("[data-close-story-form]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("[data-story-next]").forEach((button) => {
    button.addEventListener("click", () => moveStory(1));
  });
  document.querySelectorAll("[data-story-previous]").forEach((button) => {
    button.addEventListener("click", () => moveStory(-1));
  });
  document.addEventListener("keydown", (event) => {
    if (!activeStoryDialog) return;
    if (event.key === "ArrowRight") moveStory(1);
    if (event.key === "ArrowLeft") moveStory(-1);
  });
  document.querySelectorAll(".story-dialog").forEach((dialog) => {
    dialog.addEventListener("close", () => {
      window.clearTimeout(storyTimer);
      dialog.querySelectorAll("video").forEach((video) => {
        video.pause();
        video.currentTime = 0;
      });
      if (activeStoryDialog === dialog) activeStoryDialog = null;
    });
    let touchStartX = 0;
    dialog.addEventListener("touchstart", (event) => {
      touchStartX = event.changedTouches[0].clientX;
    }, { passive: true });
    dialog.addEventListener("touchend", (event) => {
      const distance = event.changedTouches[0].clientX - touchStartX;
      if (Math.abs(distance) > 60) moveStory(distance < 0 ? 1 : -1);
    }, { passive: true });
  });
  document.querySelectorAll(".story-tile-media, .story-preview-media").forEach((image) => {
    image.addEventListener("error", () => image.remove(), { once: true });
    if (image.complete && image.naturalWidth === 0) image.remove();
  });
  document.querySelectorAll(".story-slide img, .story-slide video").forEach((media) => {
    const showUnavailable = () => {
      const notice = document.createElement("p");
      notice.className = "story-media-unavailable";
      notice.textContent = "This story media is no longer available. New stories are saved securely.";
      media.replaceWith(notice);
    };
    media.addEventListener("error", showUnavailable, { once: true });
    if ((media instanceof HTMLImageElement && media.complete && media.naturalWidth === 0)
      || (media instanceof HTMLVideoElement && media.error)) {
      showUnavailable();
    }
  });

  const postMediaInput = document.getElementById("post-media");
  const mediaGuidance = document.getElementById("media-guidance");
  postMediaInput?.addEventListener("change", () => {
    const file = postMediaInput.files?.[0];
    if (file && mediaGuidance) {
      const sizeInMb = (file.size / (1024 * 1024)).toFixed(1);
      mediaGuidance.textContent = `${file.name} · ${sizeInMb} MB selected`;
    }
  });

  const eventForm = document.querySelector("[data-event-form]");
  eventForm?.addEventListener("submit", () => {
    const localInput = eventForm.querySelector('input[name="starts_at_local"]');
    const utcInput = eventForm.querySelector('input[name="starts_at_utc"]');
    if (!localInput?.value || !utcInput) return;
    const instant = new Date(localInput.value);
    if (!Number.isNaN(instant.getTime())) utcInput.value = instant.toISOString();
  });
  document.querySelectorAll("[data-event-utc]").forEach((time) => {
    const instant = new Date(time.dataset.eventUtc);
    if (!Number.isNaN(instant.getTime())) {
      time.textContent = instant.toLocaleString([], {
        weekday: "short", month: "short", day: "numeric",
        year: "numeric", hour: "numeric", minute: "2-digit",
      });
    }
  });
  const eventDialog = document.getElementById("event-form");
  document.querySelectorAll("[data-open-event-form]").forEach((button) => {
    button.addEventListener("click", () => {
      if (eventDialog instanceof HTMLDialogElement) eventDialog.showModal();
    });
  });
  document.querySelectorAll("[data-close-event-form]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });

  document.querySelectorAll(".post-media").forEach((media) => {
    const showUnavailable = () => {
      const message = document.createElement("p");
      message.className = "media-unavailable";
      message.textContent = "This upload is unavailable. Please create a new post to share it again.";
      media.replaceWith(message);
    };
    media.addEventListener("error", showUnavailable, { once: true });
    if (media instanceof HTMLImageElement && media.complete && media.naturalWidth === 0) {
      showUnavailable();
    } else if (media instanceof HTMLVideoElement && media.error) {
      showUnavailable();
    }
  });

  async function copyPostLink(button) {
    const url = button.dataset.shareUrl;
    if (!url) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
      } else {
        window.prompt("Copy this post link", url);
      }
      button.textContent = "Link copied";
    } catch (error) {
      if (error.name !== "AbortError") button.textContent = "Could not copy link";
      return;
    }
    window.setTimeout(() => {
      button.textContent = button.dataset.originalLabel;
    }, 1800);
  }

  document.querySelectorAll(".copy-post-link, .share-post").forEach((button) => {
    button.dataset.originalLabel = button.textContent.trim();
    button.addEventListener("click", async () => {
      if (button.classList.contains("share-post") && navigator.share) {
        try {
          await navigator.share({ title: "Friend Hub post", url: button.dataset.shareUrl });
          button.textContent = "Shared";
          window.setTimeout(() => {
            button.textContent = button.dataset.originalLabel;
          }, 1800);
          return;
        } catch (error) {
          if (error.name === "AbortError") return;
        }
      }
      await copyPostLink(button);
    });
  });

  document.querySelectorAll(".password-toggle").forEach((button) => {
    button.addEventListener("click", () => {
      const input = document.getElementById(button.getAttribute("aria-controls"))
        || button.parentElement.querySelector("input");
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      button.textContent = show ? "Hide" : "Show";
      button.setAttribute("aria-label", `${show ? "Hide" : "Show"} ${button.dataset.passwordLabel || "password"}`);
      button.setAttribute("aria-pressed", String(show));
    });
  });

  const signupPassword = document.getElementById("register-password");
  const signupConfirmation = document.getElementById("register-confirm-password");
  const passwordMatchFeedback = document.querySelector("[data-password-match]");
  if (signupPassword && signupConfirmation && passwordMatchFeedback) {
    function updatePasswordMatch() {
      const hasConfirmation = signupConfirmation.value.length > 0;
      const passwordsMatch = signupPassword.value === signupConfirmation.value;
      signupConfirmation.setCustomValidity(
        hasConfirmation && !passwordsMatch ? "Passwords do not match." : "",
      );
      signupConfirmation.setAttribute("aria-invalid", String(hasConfirmation && !passwordsMatch));
      passwordMatchFeedback.textContent = !hasConfirmation
        ? ""
        : passwordsMatch ? "Passwords match." : "Passwords do not match.";
      passwordMatchFeedback.classList.toggle("is-valid", hasConfirmation && passwordsMatch);
      passwordMatchFeedback.classList.toggle("is-invalid", hasConfirmation && !passwordsMatch);
    }

    signupPassword.addEventListener("input", updatePasswordMatch);
    signupConfirmation.addEventListener("input", updatePasswordMatch);
  }

  document.querySelectorAll(".toast").forEach((toast) => {
    setTimeout(() => toast.classList.add("leaving"), 3800);
  });

  document.querySelectorAll(".chat-composer textarea[name='content']").forEach((input) => {
    const form = input.closest("form");
    const sendButton = form?.querySelector('button[type="submit"]');
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = `${Math.min(input.scrollHeight, 132)}px`;
    });
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      form?.requestSubmit(sendButton);
    });
  });

  const attachmentInput = document.getElementById("chat-attachment");
  const attachmentName = document.getElementById("chat-attachment-name");
  const clearAttachment = document.getElementById("chat-attachment-clear");
  function updateAttachmentSelection() {
    const file = attachmentInput?.files?.[0];
    if (attachmentName) attachmentName.textContent = file?.name || "";
    if (clearAttachment) clearAttachment.hidden = !file;
  }
  attachmentInput?.addEventListener("change", updateAttachmentSelection);
  clearAttachment?.addEventListener("click", () => {
    if (attachmentInput) attachmentInput.value = "";
    updateAttachmentSelection();
    attachmentInput?.focus();
  });

  if (realtimeSocket && window.DEREX_CONVERSATION) {
    const socket = realtimeSocket;
    const conversationId = window.DEREX_CONVERSATION;
    const box = document.getElementById("chat-messages");
    const form = document.querySelector(".chat-composer");
    const input = form?.querySelector('textarea[name="content"]');
    const sendButton = form?.querySelector('button[type="submit"]');
    const status = document.getElementById("chat-status");
    const typingStatus = document.getElementById("chat-typing");
    const typingDots = document.getElementById("typing-dots");
    const isSelfChat = window.DEREX_IS_SELF_CHAT === true;
    const isGroupChat = window.DEREX_IS_GROUP_CHAT === true;
    const defaultTypingLabel = typingStatus?.textContent.trim() || "";
    let remoteTypingTimeout;
    let localTypingTimeout;
    let isTyping = false;
    let lastTypingSignalAt = 0;

    function resetTypingIndicator() {
      if (remoteTypingTimeout) window.clearTimeout(remoteTypingTimeout);
      if (typingStatus) {
        typingStatus.textContent = defaultTypingLabel;
        typingStatus.classList.remove("is-typing");
      }
      if (typingDots) typingDots.hidden = true;
    }

    function stopTyping() {
      if (localTypingTimeout) window.clearTimeout(localTypingTimeout);
      if (!isTyping || !socket.connected) return;
      socket.emit("typing", { conversation_id: conversationId, is_typing: false });
      isTyping = false;
      lastTypingSignalAt = 0;
    }

    function startTyping() {
      if (!socket.connected) return;
      const now = Date.now();
      if (!isTyping || now - lastTypingSignalAt >= 1000) {
        socket.emit("typing", { conversation_id: conversationId, is_typing: true });
        isTyping = true;
        lastTypingSignalAt = now;
      }
    }

    function notifyRead(messageIds) {
      if (!socket.connected || isSelfChat || document.visibilityState !== "visible") return false;
      socket.emit("read", { conversation_id: conversationId, message_ids: messageIds });
      return true;
    }

    function appendMessage(message) {
      if (!box || !message || message.id == null) return;
      const messageId = String(message.id);
      if (Array.from(box.children).some((row) => row.dataset.messageId === messageId)) return;

      box.querySelector(".chat-empty")?.remove();
      const row = document.createElement("div");
      const isOwnMessage = Number(message.sender_id) === Number(window.DEREX_USER_ID);
      row.className = `chat-message${isOwnMessage ? " own" : ""}`;
      row.dataset.messageId = messageId;
      row.dataset.senderId = String(message.sender_id);
      row.dataset.isRead = String(Boolean(message.is_read));

      const avatar = document.createElement("span");
      avatar.className = "comment-avatar avatar";
      avatar.textContent = message.sender?.charAt(0) || "?";
      if (message.avatar_url) {
        const image = document.createElement("img");
        image.className = "avatar-photo";
        image.src = message.avatar_url;
        image.alt = "";
        avatar.append(image);
      }
      const details = document.createElement("div");
      details.className = "chat-bubble";
      if (isGroupChat && !isOwnMessage) {
        const sender = document.createElement("strong");
        sender.textContent = message.sender || "Member";
        details.append(sender);
      }
      const content = document.createElement("p");
      content.textContent = message.content;
      if (message.content) details.append(content);
      if (message.attachment?.url) {
        let media;
        if (message.attachment.content_type?.startsWith("video/")) {
          media = document.createElement("video");
          media.controls = true;
          media.preload = "metadata";
        } else {
          media = document.createElement("img");
          media.alt = message.attachment.name || "Chat attachment";
          media.loading = "lazy";
        }
        media.className = "chat-attachment";
        media.src = message.attachment.url;
        details.append(media);
      }
      const meta = document.createElement("small");
      meta.className = "chat-message-meta";
      const timestamp = document.createElement("time");
      const date = new Date(message.created_at);
      if (!Number.isNaN(date.getTime())) {
        timestamp.dateTime = date.toISOString();
        timestamp.textContent = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      }
      meta.append(timestamp);
      if (isOwnMessage && !isSelfChat) {
        const statusText = message.is_read || message.delivery_status === "read"
          ? "Read"
          : message.delivery_status === "delivered" ? "Delivered" : "Sent";
        const receipt = document.createElement("span");
        receipt.className = `message-receipt${statusText === "Read" ? " is-read" : ""}`;
        receipt.dataset.messageReceipt = "";
        receipt.textContent = statusText;
        meta.append(receipt);
      }

      details.append(meta);
      row.append(avatar, details);
      box.appendChild(row);
      box.scrollTop = box.scrollHeight;
    }

    function markMessagesAsRead() {
      if (!box || isSelfChat || document.visibilityState !== "visible") return;
      const unreadIds = Array.from(box.querySelectorAll('.chat-message[data-is-read="false"]'))
        .filter((row) => Number(row.dataset.senderId) !== Number(window.DEREX_USER_ID))
        .map((row) => Number(row.dataset.messageId));
      for (let offset = 0; offset < unreadIds.length; offset += 100) {
        const batch = unreadIds.slice(offset, offset + 100);
        if (!notifyRead(batch)) return;
        const batchIds = new Set(batch.map(String));
        box.querySelectorAll('.chat-message[data-is-read="false"]').forEach((row) => {
          if (batchIds.has(row.dataset.messageId)) row.dataset.isRead = "true";
        });
      }
    }

    socket.on("connect", () => {
      socket.emit("join", { conversation_id: conversationId });
      if (status) status.textContent = "";
      if (input?.value.trim()) startTyping();
      markMessagesAsRead();
    });
    socket.on("connect_error", () => {
      if (status) status.textContent = "Reconnecting. You can still send a message.";
    });
    socket.on("disconnect", () => {
      isTyping = false;
      lastTypingSignalAt = 0;
      if (status) status.textContent = "Reconnecting. You can still send a message.";
    });
    socket.on("message", (message) => {
      appendMessage(message);
      resetTypingIndicator();
      if (Number(message.sender_id) !== Number(window.DEREX_USER_ID) && message.id != null) {
        socket.emit("delivered", {
          conversation_id: conversationId,
          message_ids: [Number(message.id)],
        });
      }
      if (Number(message.sender_id) !== Number(window.DEREX_USER_ID) && message.id != null
        && notifyRead([Number(message.id)])) {
        const row = Array.from(box?.querySelectorAll(".chat-message") || [])
          .find((item) => item.dataset.messageId === String(message.id));
        if (row) row.dataset.isRead = "true";
      }
    });
    socket.on("delivered", (event) => {
      if (!box || Number(event.conversation_id) !== Number(conversationId)) return;
      const deliveredIds = new Set((event.message_ids || []).map(String));
      box.querySelectorAll(".chat-message.own[data-message-id]").forEach((row) => {
        if (!deliveredIds.has(row.dataset.messageId)) return;
        const receipt = row.querySelector("[data-message-receipt]");
        if (receipt && receipt.textContent !== "Read") receipt.textContent = "Delivered";
      });
    });
    socket.on("typing", (event) => {
      if (!typingStatus || Number(event.conversation_id) !== Number(conversationId)) return;
      if (!event.is_typing) {
        resetTypingIndicator();
        return;
      }
      if (remoteTypingTimeout) window.clearTimeout(remoteTypingTimeout);
      typingStatus.textContent = `${event.display_name || event.username} is typing`;
      typingStatus.classList.add("is-typing");
      if (typingDots) typingDots.hidden = false;
      remoteTypingTimeout = window.setTimeout(resetTypingIndicator, 2800);
    });
    socket.on("read", (event) => {
      if (!box || Number(event.conversation_id) !== Number(conversationId)) return;
      const readIds = new Set((event.message_ids || []).map(String));
      box.querySelectorAll(".chat-message.own[data-message-id]").forEach((row) => {
        if (!readIds.has(row.dataset.messageId)) return;
        row.dataset.isRead = "true";
        const receipt = row.querySelector("[data-message-receipt]");
        if (receipt) {
          receipt.textContent = "Read";
          receipt.classList.add("is-read");
        }
      });
    });

    form?.addEventListener("submit", (event) => {
      if (!input || !sendButton) return;
      const content = input.value.trim();
      const hasAttachment = Boolean(attachmentInput?.files?.length);
      if (!content && !hasAttachment) {
        event.preventDefault();
        if (status) status.textContent = "Write a message or attach a photo or video.";
        return;
      }

      if (hasAttachment) {
        event.preventDefault();
        stopTyping();
        sendButton.disabled = true;
        if (status) status.textContent = "Uploading attachment…";
        fetch(form.action, {
          method: "POST",
          headers: { Accept: "application/json" },
          body: new FormData(form),
        }).then(async (response) => {
          const result = await response.json().catch(() => ({}));
          if (!response.ok || !result.ok) {
            throw new Error(result.error || "Attachment could not be sent. Please try again.");
          }
          input.value = "";
          input.style.height = "auto";
          if (attachmentInput) attachmentInput.value = "";
          updateAttachmentSelection();
          if (status) status.textContent = "";
          appendMessage(result.message);
          input.focus();
        }).catch((error) => {
          if (status) status.textContent = error.message || "Attachment could not be sent. Please try again.";
        }).finally(() => {
          sendButton.disabled = false;
        });
        return;
      }

      if (!socket.connected) return;

      event.preventDefault();
      stopTyping();
      sendButton.disabled = true;
      if (status) status.textContent = "Sending…";
      socket.timeout(8000).emit(
        "message",
        { conversation_id: conversationId, content },
        (error, response) => {
          sendButton.disabled = false;
          if (error || !response?.ok) {
            if (status) status.textContent = "Message not sent. Please try again.";
            return;
          }
          input.value = "";
          input.style.height = "auto";
          if (status) status.textContent = "";
          appendMessage(response.message);
          input.focus();
        },
      );
    });

    input?.addEventListener("input", () => {
      if (!input.value.trim()) {
        stopTyping();
        return;
      }
      startTyping();
      if (localTypingTimeout) window.clearTimeout(localTypingTimeout);
      localTypingTimeout = window.setTimeout(stopTyping, 1200);
    });
    document.addEventListener("visibilitychange", markMessagesAsRead);
  }
});
