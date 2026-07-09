(function () {
	let currentConversation = null;
	let pendingConfirmation = null;
	// Confirm par original message dobara bhejna padta hai (input tab tak clear ho chuka hota hai)
	let lastUserMessage = null;

	// DOM elements
	const chatMessages = document.getElementById("chat-messages");
	const chatInput = document.getElementById("chat-input");
	const sendBtn = document.getElementById("send-btn");
	const newChatBtn = document.getElementById("new-chat-btn");
	const convList = document.getElementById("conversation-list");
	const chatTitle = document.getElementById("chat-title");
	const welcomeMsg = document.getElementById("welcome-message");
	const confirmBanner = document.getElementById("confirmation-banner");
	const confirmMsg = document.getElementById("confirmation-message");
	const confirmBtn = document.getElementById("confirm-btn");
	const cancelBtn = document.getElementById("cancel-btn");
	const toggleSidebar = document.getElementById("toggle-sidebar");
	const sidebar = document.getElementById("ai-sidebar");
	const sidebarToggle = document.getElementById("sidebar-toggle");
	let showSidebar = true;

	// Init
	loadConversations();

	sidebarToggle.addEventListener("click", () => {
		showSidebar = !showSidebar;
		// Width inline set karne ki jagah class — CSS transition + content hide sambhalta hai
		sidebar.classList.toggle("collapsed", !showSidebar);
	});

	// Event listeners
	// sendMessage ko seedha handler mat banao — browser event object ko
	// pehla arg (overrideMessage) bana deta hai
	sendBtn.addEventListener("click", function () {
		sendMessage();
	});
	chatInput.addEventListener("keydown", function (e) {
		if (e.key === "Enter" && !e.shiftKey) {
			e.preventDefault();
			sendMessage();
		}
	});

	// Auto-resize textarea
	chatInput.addEventListener("input", function (e) {
		this.style.height = "auto";
		this.style.height = Math.min(this.scrollHeight, 120) + "px";
	});

	newChatBtn.addEventListener("click", function () {
		currentConversation = null;
		chatMessages.innerHTML = "";
		window.location.href = "/ai-chat";
		if (welcomeMsg) welcomeMsg.style.display = "block";
		chatTitle.textContent = "AI Architect";
		document.querySelectorAll(".conv-item").forEach((el) => el.classList.remove("active"));
	});

	confirmBtn.addEventListener("click", function () {
		if (pendingConfirmation) {
			sendMessage(lastUserMessage, [pendingConfirmation.tool]);
			pendingConfirmation = null;
			confirmBanner.style.display = "none";
		}
	});

	cancelBtn.addEventListener("click", function () {
		pendingConfirmation = null;
		confirmBanner.style.display = "none";
		addMessage("assistant", "Operation cancelled.");
	});

	// Quick actions
	document.querySelectorAll(".quick-action").forEach((btn) => {
		btn.addEventListener("click", function () {
			chatInput.value = this.dataset.message;
			sendMessage();
		});
	});

	// Search conversations
	document.getElementById("search-conversations").addEventListener("input", function () {
		const query = this.value.toLowerCase();
		document.querySelectorAll(".conv-item").forEach((el) => {
			el.style.display = el.textContent.toLowerCase().includes(query) ? "" : "none";
		});
	});

	function loadConversations() {
		frappe.call({
			method: "frappe_ai_architect.apis.api.get_conversations",
			args: { limit: 50 },
			callback: function (r) {
				convList.innerHTML = "";
				(r.message || []).forEach(function (conv) {
					const el = document.createElement("div");
					el.className =
						"conv-item" + (conv.name === currentConversation ? " active" : "");
					el.dataset.name = conv.name;
					el.innerHTML = `
						<div class="conv-title">${frappe.utils.escape_html(conv.title)}</div>
						<div class="conv-date">${frappe.datetime.prettyDate(conv.modified)}</div>
					`;
					el.addEventListener("click", function () {
						// Page navigate hota hai — yahan ajax-load ki zaroorat nahi
						window.location.href = `/ai-chat?conversation=${encodeURIComponent(conv.name)}`;
					});
					convList.appendChild(el);
				});

				// Desk se redirect ?conversation=<name> ke saath aata hai —
				// wo chat seedha khol do (sirf pehli baar, user ki apni list se match karke)
				const urlConv = new URLSearchParams(window.location.search).get("conversation");
				if (urlConv && !currentConversation) {
					const match = (r.message || []).find(function (c) {
						return c.name === urlConv;
					});
					if (match) loadConversation(match.name, match.title);
				}
			},
		});
	}

	function loadConversation(name, title) {
		currentConversation = name;
		chatTitle.textContent = title || "Chat";
		if (welcomeMsg) welcomeMsg.style.display = "none";

		document.querySelectorAll(".conv-item").forEach((el) => {
			// Naam se match karo, title se nahi — same-title chats par bhi sahi highlight
			el.classList.toggle("active", el.dataset.name === name);
		});

		frappe.call({
			method: "frappe_ai_architect.apis.api.get_conversation_messages",
			args: { conversation_name: name },
			callback: function (r) {
				chatMessages.innerHTML = "";
				(r.message || []).forEach(function (msg) {
					addMessage(msg.role.toLowerCase(), msg.content);
				});
				chatMessages.scrollTop = chatMessages.scrollHeight;
			},
		});
	}

	function sendMessage(overrideMessage, confirmedTools) {
		const message = overrideMessage || chatInput.value.trim();
		console.log("overrideMessage", overrideMessage);
		console.log("chatInput.value.trim()", chatInput.value.trim());

		if (!message) return;
		lastUserMessage = message;
		// !!:-The double exclamation mark converts any value into a boolean.
		const isConfirmResend = !!(confirmedTools && confirmedTools.length);

		if (welcomeMsg) welcomeMsg.style.display = "none";
		chatInput.value = "";
		chatInput.style.height = "auto";

		// Confirm-resend par user ka bubble dobara mat dikhao (wahi message hai)
		if (!isConfirmResend) addMessage("user", message);
		const typingEl = showTyping();

		frappe.call({
			method: "frappe_ai_architect.apis.api.chat",
			args: {
				message: message,
				conversation_name: currentConversation || "",
				confirmed_tools: (confirmedTools || []).join(","),
			},
			callback: function (r) {
				removeTyping(typingEl);
				const data = r.message;
				if (!data) return;

				currentConversation = data.conversation_name;

				if (data.requires_confirmation && data.confirmation_payload) {
					pendingConfirmation = data.confirmation_payload;
					confirmMsg.textContent = data.response || "Confirm this action?";
					confirmBanner.style.display = "flex";
				}

				if (data.response) {
					addMessage("assistant", data.response, data.tools_used);
				}

				if (data.conversation_name && !currentConversation) {
					loadConversations();
				}

				chatMessages.scrollTop = chatMessages.scrollHeight;
			},
			error: function (err) {
				removeTyping(typingEl);
				addMessage("assistant", "An error occurred. Please try again.");
			},
		});

		loadConversations();
	}

	function addMessage(role, content, toolsUsed) {
		const div = document.createElement("div");
		div.className = `message ${role}`;

		let html = `<div class="message-bubble">${formatContent(content)}`;
		if (toolsUsed && toolsUsed.length) {
			html += `<div class="tools-badge">Tools: ${toolsUsed.join(", ")}</div>`;
		}
		html += "</div>";
		div.innerHTML = html;

		chatMessages.appendChild(div);
		chatMessages.scrollTop = chatMessages.scrollHeight;
	}

	function formatContent(text) {
		if (!text) return "";
		// Basic markdown: code blocks, tables, bold, inline code
		let html = frappe.utils.escape_html(text);
		// Code blocks
		html = html.replace(/```(\w*)\n([\s\S]*?)```/g, "<pre><code>$2</code></pre>");
		// Markdown tables (newline replacement se PEHLE — line structure chahiye)
		html = renderMarkdownTables(html);
		// Inline code
		html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
		// Bold
		html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
		// Newlines
		html = html.replace(/\n/g, "<br>");
		return html;
	}

	function renderMarkdownTables(text) {
		const isRow = (l) => /^\s*\|.*\|\s*$/.test(l);
		const isSeparator = (l) => /^\s*\|[\s\-:|]+\|\s*$/.test(l);
		const splitRow = (l) =>
			l
				.trim()
				.replace(/^\|/, "")
				.replace(/\|$/, "")
				.split("|")
				.map((c) => c.trim());

		const lines = text.split("\n");
		const out = [];
		let i = 0;
		while (i < lines.length) {
			if (isRow(lines[i]) && i + 1 < lines.length && isSeparator(lines[i + 1])) {
				let table = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
				splitRow(lines[i]).forEach((h) => (table += `<th>${h}</th>`));
				table += "</tr></thead><tbody>";
				i += 2;
				while (i < lines.length && isRow(lines[i])) {
					table += "<tr>";
					splitRow(lines[i]).forEach((c) => (table += `<td>${c}</td>`));
					table += "</tr>";
					i++;
				}
				table += "</tbody></table></div>";
				out.push(table);
			} else {
				out.push(lines[i]);
				i++;
			}
		}
		return out.join("\n");
	}

	function showTyping() {
		const div = document.createElement("div");
		div.className = "message assistant";
		div.innerHTML = `
			<div class="message-bubble">
				<div class="typing-indicator">
					<span></span><span></span><span></span>
				</div>
			</div>`;
		chatMessages.appendChild(div);
		chatMessages.scrollTop = chatMessages.scrollHeight;
		return div;
	}

	function removeTyping(el) {
		if (el && el.parentNode) el.parentNode.removeChild(el);
	}
})();
