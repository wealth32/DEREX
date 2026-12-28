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

  if (window.io && window.DEREX_CONVERSATION) {
    const socket = io();
    const conversationId = window.DEREX_CONVERSATION;
    const box = document.getElementById("chat-messages");
    const form = document.querySelector(".chat-composer");
    const input = form?.querySelector('input[name="content"]');
    const sendButton = form?.querySelector('button[type="submit"]');
    const status = document.getElementById("chat-status");
    let typingTimeout;

    function appendMessage(message) {
      if (!box || !message || message.id == null) return;
      const messageId = String(message.id);
      if (Array.from(box.children).some((row) => row.dataset.messageId === messageId)) return;

      box.querySelector(".chat-empty")?.remove();
      const row = document.createElement("div");
      row.className = `chat-message${Number(message.sender_id) === Number(window.DEREX_USER_ID) ? " own" : ""}`;
      row.dataset.messageId = messageId;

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
      const sender = document.createElement("strong");
      sender.textContent = message.sender || "Member";
      const content = document.createElement("p");
      content.textContent = message.content;
      const timestamp = document.createElement("small");
      const date = new Date(message.created_at);
      timestamp.textContent = Number.isNaN(date.getTime())
        ? ""
        : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

      details.append(sender, content, timestamp);
      row.append(avatar, details);
      box.appendChild(row);
      box.scrollTop = box.scrollHeight;
    }

    socket.on("connect", () => {
      socket.emit("join", { conversation_id: conversationId });
      if (status) status.textContent = "";
    });
    socket.on("connect_error", () => {
      if (status) status.textContent = "Live chat is reconnecting. You can still send with the form.";
    });
    socket.on("message", appendMessage);
    socket.on("typing", (event) => {
      if (!status || Number(event.conversation_id) !== Number(conversationId)) return;
      status.textContent = `${event.username} is typing…`;
      window.clearTimeout(typingTimeout);
      typingTimeout = window.setTimeout(() => {
        status.textContent = "";
      }, 1800);
    });

    form?.addEventListener("submit", (event) => {
      if (!socket.connected || !input || !sendButton) return;
      const content = input.value.trim();
      if (!content) return;

      event.preventDefault();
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
          if (status) status.textContent = "";
          appendMessage(response.message);
          input.focus();
        },
      );
    });

    input?.addEventListener("input", () => {
      if (socket.connected && input.value.trim()) {
        socket.emit("typing", { conversation_id: conversationId });
      }
    });
  }
});
