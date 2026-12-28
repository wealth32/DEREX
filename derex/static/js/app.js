document.addEventListener("DOMContentLoaded", () => {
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
      avatar.className = "comment-avatar";
      avatar.textContent = message.sender?.charAt(0) || "?";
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
