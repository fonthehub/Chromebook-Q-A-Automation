#!/usr/bin/env python3
"""Headless hold-key AI assistant with spoken replies."""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Optional, Union

import requests
from pynput import keyboard

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_SYSTEM_PROMPT = (
    "You are a concise assistant. Reply clearly in 1-4 short sentences unless asked for more."
)
API_URL = "https://api.openai.com/v1/responses"


HOLD_KEY_ALIASES: dict[str, keyboard.Key] = {
    "alt_r": keyboard.Key.alt_r,
    "alt_l": keyboard.Key.alt_l,
    "alt": keyboard.Key.alt,
    "ctrl_r": keyboard.Key.ctrl_r,
    "ctrl_l": keyboard.Key.ctrl_l,
    "ctrl": keyboard.Key.ctrl,
    "cmd": keyboard.Key.cmd,
    "cmd_r": keyboard.Key.cmd_r,
    "cmd_l": keyboard.Key.cmd_l,
    "shift_r": keyboard.Key.shift_r,
    "shift_l": keyboard.Key.shift_l,
    "shift": keyboard.Key.shift,
    "caps_lock": keyboard.Key.caps_lock,
    "tab": keyboard.Key.tab,
}


def parse_hold_key(raw: str) -> Union[keyboard.Key, keyboard.KeyCode]:
    value = raw.strip().lower()
    if value in HOLD_KEY_ALIASES:
        return HOLD_KEY_ALIASES[value]
    if value.startswith("key."):
        value = value[4:]
    dynamic = getattr(keyboard.Key, value, None)
    if isinstance(dynamic, keyboard.Key):
        return dynamic
    if len(value) == 1:
        return keyboard.KeyCode.from_char(value)
    raise ValueError(
        f"Unsupported hold key '{raw}'. Use names like f8, alt_r, ctrl_r, tab, or a single character."
    )


def key_matches(
    incoming: Union[keyboard.Key, keyboard.KeyCode, None],
    expected: Union[keyboard.Key, keyboard.KeyCode],
) -> bool:
    if incoming is None:
        return False
    if isinstance(expected, keyboard.KeyCode):
        return isinstance(incoming, keyboard.KeyCode) and incoming.char == expected.char
    return incoming == expected


def extract_response_text(payload: dict) -> str:
    parts: list[str] = []
    for item in payload.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            ctype = content.get("type")
            if ctype in {"output_text", "text"}:
                text = content.get("text")
                if text:
                    parts.append(text)
    if parts:
        return "\n".join(parts).strip()

    fallback = payload.get("output_text")
    if isinstance(fallback, str) and fallback.strip():
        return fallback.strip()
    return ""


def copy_to_clipboard(text: str) -> bool:
    if not text:
        return False

    if shutil.which("wl-copy"):
        subprocess.run(["wl-copy"], input=text, text=True, check=False)
        return True
    if shutil.which("xclip"):
        subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, check=False)
        return True
    if shutil.which("xsel"):
        subprocess.run(["xsel", "--clipboard", "--input"], input=text, text=True, check=False)
        return True
    return False


@dataclass
class OpenAIClient:
    api_key: str
    model: str = DEFAULT_MODEL
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    timeout_seconds: int = 60

    def ask(self, user_text: str) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "input": [
                {"role": "system", "content": [{"type": "text", "text": self.system_prompt}]},
                {"role": "user", "content": [{"type": "text", "text": user_text}]},
            ],
        }
        response = requests.post(
            API_URL,
            headers=headers,
            data=json.dumps(payload),
            timeout=self.timeout_seconds,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"OpenAI request failed ({response.status_code}): {response.text}")
        body = response.json()
        text = extract_response_text(body)
        if not text:
            raise RuntimeError("OpenAI response did not include output text.")
        return text


class Speaker:
    def __init__(self) -> None:
        self.backend = self._resolve_backend()
        if self.backend is None:
            raise RuntimeError(
                "No TTS backend found. Install one of: speech-dispatcher, espeak-ng, or espeak."
            )

    @staticmethod
    def _resolve_backend() -> Optional[str]:
        for cmd in ("spd-say", "espeak-ng", "espeak"):
            if shutil.which(cmd):
                return cmd
        return None

    def speak(self, text: str) -> None:
        if not text:
            return

        if self.backend == "spd-say":
            subprocess.run(["spd-say", "--wait", text], check=False)
            return

        if self.backend in {"espeak-ng", "espeak"}:
            subprocess.run([self.backend, text], check=False)
            return


class StealthAssistant:
    def __init__(
        self,
        hold_key: Union[keyboard.Key, keyboard.KeyCode],
        ai_client: OpenAIClient,
        speaker: Speaker,
        suppress_keys: bool,
        copy_reply: bool,
    ) -> None:
        self.hold_key = hold_key
        self.ai_client = ai_client
        self.speaker = speaker
        self.suppress_keys = suppress_keys
        self.copy_reply = copy_reply

        self.capture_lock = threading.Lock()
        self.capture_active = False
        self.buffer: list[str] = []

        self.jobs: "queue.Queue[str]" = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

    def _worker_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                prompt = self.jobs.get(timeout=0.2)
            except queue.Empty:
                continue

            try:
                logging.info("Sending prompt (%d chars) to model %s", len(prompt), self.ai_client.model)
                answer = self.ai_client.ask(prompt)
                logging.info("Assistant reply: %s", answer.replace("\n", " "))
                if self.copy_reply:
                    copied = copy_to_clipboard(answer)
                    if copied:
                        logging.info("Copied response to clipboard.")
                    else:
                        logging.warning("Clipboard copy requested but no clipboard utility found.")
                self.speaker.speak(answer)
            except Exception as exc:  # pylint: disable=broad-except
                logging.error("Request failed: %s", exc)
                self.speaker.speak("Sorry, I could not get an answer right now.")
            finally:
                self.jobs.task_done()

    def _append_key(self, key: Union[keyboard.Key, keyboard.KeyCode]) -> None:
        if key == keyboard.Key.space:
            self.buffer.append(" ")
            return
        if key == keyboard.Key.enter:
            self.buffer.append("\n")
            return
        if key == keyboard.Key.backspace:
            if self.buffer:
                self.buffer.pop()
            return

        if isinstance(key, keyboard.KeyCode) and key.char is not None:
            self.buffer.append(key.char)

    def on_press(self, key: Union[keyboard.Key, keyboard.KeyCode, None]) -> None:
        if key_matches(key, self.hold_key):
            with self.capture_lock:
                if not self.capture_active:
                    self.capture_active = True
                    self.buffer = []
                    logging.info("Capture started. Hold key + type your prompt.")
            return

        with self.capture_lock:
            if not self.capture_active or key is None:
                return
            self._append_key(key)

    def on_release(self, key: Union[keyboard.Key, keyboard.KeyCode, None]) -> None:
        if not key_matches(key, self.hold_key):
            return

        with self.capture_lock:
            if not self.capture_active:
                return
            prompt = "".join(self.buffer).strip()
            self.capture_active = False
            self.buffer = []

        if not prompt:
            logging.info("Capture ended with empty prompt; nothing sent.")
            return

        self.jobs.put(prompt)
        logging.info("Capture ended. Prompt queued.")

    def run(self) -> None:
        listener = None
        try:
            try:
                listener = keyboard.Listener(
                    on_press=self.on_press,
                    on_release=self.on_release,
                    suppress=self.suppress_keys,
                )
                listener.start()
            except Exception as exc:  # pylint: disable=broad-except
                if not self.suppress_keys:
                    raise
                logging.warning(
                    "Suppression mode unavailable (%s). Continuing without suppression.",
                    exc,
                )
                listener = keyboard.Listener(
                    on_press=self.on_press,
                    on_release=self.on_release,
                    suppress=False,
                )
                listener.start()

            logging.info("Assistant is running in background mode. Press Ctrl+C to stop.")
            while listener.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            logging.info("Stopping...")
        finally:
            self.stop_event.set()
            if listener is not None:
                listener.stop()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Hold-key AI assistant (headless) with spoken responses.",
    )
    parser.add_argument(
        "--hold-key",
        default=os.getenv("HOLD_KEY", "alt_r"),
        help="Hold key to start/stop prompt capture (default: alt_r).",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
        help=f"OpenAI model (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--system-prompt",
        default=os.getenv("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT),
        help="System prompt for assistant behavior.",
    )
    parser.add_argument(
        "--no-suppress",
        action="store_true",
        help="Disable key suppression while capturing.",
    )
    parser.add_argument(
        "--copy-reply",
        action="store_true",
        help="Also copy assistant replies to clipboard.",
    )
    parser.add_argument(
        "--log-level",
        default=os.getenv("LOG_LEVEL", "INFO"),
        help="Logging level (DEBUG, INFO, WARNING, ERROR).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        logging.error("Missing OPENAI_API_KEY environment variable.")
        return 1

    try:
        hold_key = parse_hold_key(args.hold_key)
    except ValueError as exc:
        logging.error(str(exc))
        return 1

    try:
        speaker = Speaker()
    except RuntimeError as exc:
        logging.error(str(exc))
        return 1

    client = OpenAIClient(
        api_key=api_key,
        model=args.model,
        system_prompt=args.system_prompt,
    )

    app = StealthAssistant(
        hold_key=hold_key,
        ai_client=client,
        speaker=speaker,
        suppress_keys=not args.no_suppress,
        copy_reply=args.copy_reply,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
