# Stealth Hold-Key AI Assistant (Chromebook Prototype)

This prototype runs as a background process with no GUI popup.

Flow:
1. Hold a trigger key (default shown below: `Right Alt`).
2. Type your message.
3. Release the hold key.
4. The assistant sends your prompt to OpenAI and speaks the reply through system audio (headphones if selected).

## What this does
- Headless key listener (no visible app window).
- Sends prompt to OpenAI Responses API.
- Speaks response using local Linux TTS (`spd-say`, `espeak-ng`, or `espeak`).
- Optional clipboard copy of replies.

## Chromebook setup (Linux environment)
1. Open Linux terminal on your Chromebook.
2. Install dependencies:
```bash
sudo apt update
sudo apt install -y python3-pip espeak-ng
```
3. Install Python packages:
```bash
pip3 install -r requirements.txt
```
4. Set your API key:
```bash
export OPENAI_API_KEY="YOUR_API_KEY_HERE"
```
5. Run:
```bash
python3 stealth_assistant.py --hold-key alt_r
```

## Usage
- Keep the script running.
- Hold `Right Alt`, type your prompt, then release `Right Alt`.
- Audio reply plays through your current Linux audio output device.

If your headphones are connected but audio does not route to them, switch output device in ChromeOS/Linux audio settings first.

## Important notes for ChromeOS
- This is a prototype. Key suppression support depends on your Linux session.
- If suppression works, captured keys stay hidden from the focused app.
- If suppression is unavailable, the script auto-falls back to non-suppressed capture.
- You can force non-suppressed mode with:
```bash
python3 stealth_assistant.py --no-suppress
```

## Run in background
```bash
nohup python3 stealth_assistant.py --hold-key alt_r > /tmp/stealth_assistant.log 2>&1 &
```

Stop it:
```bash
pkill -f stealth_assistant.py
```

## Optional flags
- `--hold-key alt_r` (Right Alt), or `f8`, `ctrl_r`, `tab`, etc.
- `--copy-reply` to also copy answers to clipboard
- `--model gpt-4o-mini` to change model
- `--log-level DEBUG` for extra logs
