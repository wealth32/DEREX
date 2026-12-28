document.addEventListener("DOMContentLoaded", () => {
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

  document.querySelectorAll("[data-story-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.storyOpen);
      if (dialog instanceof HTMLDialogElement) dialog.showModal();
    });
  });
  const storyTrigger = document.getElementById(window.location.hash.slice(1));
  if (storyTrigger?.dataset.storyOpen) {
    const dialog = document.getElementById(storyTrigger.dataset.storyOpen);
    if (dialog instanceof HTMLDialogElement) dialog.showModal();
  }
  document.querySelectorAll("[data-story-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll(".story-dialog").forEach((dialog) => {
    dialog.addEventListener("close", () => {
      dialog.querySelectorAll("video").forEach((video) => {
        video.pause();
        video.currentTime = 0;
      });
    });
  });
  document.querySelectorAll(".story-tile-media, .story-preview-media").forEach((image) => {
    image.addEventListener("error", () => image.remove(), { once: true });
    if (image.complete && image.naturalWidth === 0) image.remove();
  });
  document.querySelectorAll(".story-viewer-content > img, .story-viewer-content > video").forEach((media) => {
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
      const input = button.parentElement.querySelector("input");
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      button.textContent = show ? "Hide" : "Show";
    });
  });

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

  if (window.io && window.DEREX_CONVERSATION) {
    const socket = io();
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
        const receipt = document.createElement("span");
        receipt.className = `message-receipt${message.is_read ? " is-read" : ""}`;
        receipt.dataset.messageReceipt = "";
        receipt.textContent = message.is_read ? "Read" : "Sent";
        meta.append(receipt);
      }

      details.append(content, meta);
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
      if (Number(message.sender_id) !== Number(window.DEREX_USER_ID) && message.id != null
        && notifyRead([Number(message.id)])) {
        const row = Array.from(box?.querySelectorAll(".chat-message") || [])
          .find((item) => item.dataset.messageId === String(message.id));
        if (row) row.dataset.isRead = "true";
      }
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
      if (!socket.connected || !input || !sendButton) return;
      const content = input.value.trim();
      if (!content) return;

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
