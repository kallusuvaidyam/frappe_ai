/**
 * frappe_ai_architect / public / js / ai_conversation.js
 * ────────────────────────────────────────────────────────
 * AI Conversation ka desk form ab sirf frontend chat (/ai-chat) par
 * redirect karta hai. Purana desk chat UI (~1200 lines) git history
 * mein hai (commit a923d07) — zaroorat pade to wahan se milega.
 */

frappe.ui.form.on("AI Conversation", {
	onload(frm) {
		// Har conversation (nayi ya purani) frontend chat page par khulti hai.
		// replace() se back-button redirect-loop mein nahi phansta.
		const target = frm.is_new()
			? "/ai-chat"
			: "/ai-chat?conversation=" + encodeURIComponent(frm.doc.name);
		window.location.replace(target);
	},
	refresh() {
		// onload redirect kar raha hai — yahan kuch render nahi karna
	},
});
