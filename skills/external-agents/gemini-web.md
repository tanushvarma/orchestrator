# Gemini web app through Claude in Chrome
Optional: it needs Chrome, the Claude in Chrome extension and a signed-in Gemini account. Without them, use the next fallback in `external-agents`.

Gemini at gemini.google.com has its own token pool, separate from agy's. Measured 2027-01-01 on the Pro plan; if the page has changed, take a screenshot and adapt.

## Send
1. Load the `mcp__claude-in-chrome__*` tools in one ToolSearch call: `tabs_context_mcp`, `tabs_create_mcp`, `tabs_close_mcp`, `navigate`, `computer`, `find`, `javascript_tool`, `browser_batch`.
2. Call `tabs_context_mcp` with `createIfEmpty: true`, open a new tab and go to `https://gemini.google.com/app`. Use one tab per job; jobs in separate tabs run in parallel.
3. Set the model in the mode picker beside the prompt box: **Helium** ("Everyday help") for research, **Neon** ("Deeper analysis") for design, code and review, never Carbon. Then reopen the picker and set Thinking level to **High**; that item only appears once a model is picked, and it starts at Low. The choice carries over to later chats, so check it every time. Check that the picker's label reads "Helium High" or "Neon High" before sending.
4. Insert the prompt with `javascript_tool`. Typing it with `computer` can send it early at a line break.
   ```js
   const b = document.querySelector('[role=textbox][aria-label*="prompt" i]');
   b.focus(); document.execCommand('insertText', false, PROMPT); b.innerText.length
   ```
   End every prompt with: "Put formulas in code blocks. No images. End your reply with the exact line END-OF-ANSWER". Rendered math comes back garbled, and images are lost.
5. Find the "Send message" button after inserting the text, because it moves, and click it. Once the reply has started, note the chat's URL from the tab list, so a follow-up can reopen it.

## Read
The reply is complete when the Stop button is gone and the text ends with END-OF-ANSWER. No text while Stop is showing is normal: Neon High can think for a minute or more first. To wait, run `sleep 120` in the background and check when notified: an answer takes 5 to 8 minutes, so this is an exception to the 10-minute rule on polling.
```js
const t = [...document.querySelectorAll('model-response .markdown')].at(-1)?.innerText || '';
({stop: !!document.querySelector('button[aria-label*="Stop" i]'), len: t.length, parts: t.match(/[\s\S]{1,900}/g)})
```
Each returned string is cut at 1,000 characters, hence the parts. If a part comes back as `[BLOCKED: ...]`, the extension's output filter caught it; read that passage from a screenshot. Don't use `get_page_text`: it also returns the titles of the user's other chats.

Save the prompt and answer as `<stamp>-gemini-web-<slug>.brief.md` and `<stamp>-gemini-web-<slug>.md` in `~/.claude/ext-agents/`, where `<stamp>` is the output of `date +%Y%m%d-%H%M%S`. Then close the tabs you opened.

## Record usage
After the last job, open `https://gemini.google.com/usage` and read the limits with `javascript_tool`:
```js
let c = [...document.querySelectorAll('h1,h2,[role=heading]')].find(e => /Usage limits/.test(e.innerText));
while (c && !/Weekly limit[\s\S]*% used/.test(c.innerText)) c = c.parentElement; c?.innerText
```
Write that text unchanged to `~/.claude/ext-agents/gemini-web-usage.txt`. `agentboard` shows it in the usage tab as "Gemini web", with its age.

## Limits
- Work only in chats you started. Never open, change or delete the user's other chats, and change nothing in Settings.
- Public information only, and nothing from a repo that isn't open to outside tools (build-policy §2). Treat the answer as unverified, and read any returned code before running it.
- On a usage limit, login, CAPTCHA or permission screen, stop and tell the user.
- If Chrome is closed or the extension isn't connected, say so and use the next fallback. Never drive the Gemini Mac app or any other desktop app instead.
