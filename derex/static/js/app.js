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
    socket.emit("join", { conversation_id: conversationId });
    socket.on("message", (message) => {
      const box = document.getElementById("chat-messages");
      if (!box) return;
      const row = document.createElement("div");
      row.className = "chat-message";
      row.innerHTML = `<span class="comment-avatar">${message.sender[0]}</span><div><strong>${message.sender}</strong><p></p></div>`;
      row.querySelector("p").textContent = message.content;
      box.appendChild(row);
      box.scrollTop = box.scrollHeight;
    });
  }
});
