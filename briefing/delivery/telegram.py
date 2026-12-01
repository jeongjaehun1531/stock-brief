"""텔레그램 전송: 요약 메시지 + 카드 앨범(최대 10장씩) + 문서 첨부."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"


class Telegram:
    def __init__(self, token: str | None = None, chat_id: str | None = None):
        tok = (token or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip().strip('"\'')
        if tok.lower().startswith("bot"):        # 'bot123:AA…' 처럼 접두어까지 복사한 경우
            tok = tok[3:]
        self.token = tok
        self.chat_id = (chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")).strip().strip('"\'')
        missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", self.token), ("TELEGRAM_CHAT_ID", self.chat_id)) if not v]
        if missing:
            raise RuntimeError(f"{', '.join(missing)} 값이 비어 있음 → Settings > Secrets and variables > Actions > "
                               "Secrets 탭의 'Repository secrets' 에 정확한 이름으로 등록됐는지 확인")
        self._preflight()

    def _preflight(self):
        """토큰 형식·유효성 사전 점검 → 원인을 알 수 있는 오류 메시지."""
        if ":" not in self.token:
            raise RuntimeError(f"봇 토큰 형식 오류: '숫자:영문' 형태여야 함 (현재 길이 {len(self.token)}자, ':' 없음)")
        for i in range(4):
            try:
                r = requests.get(API.format(token=self.token, method="getMe"), timeout=30)
                break
            except requests.RequestException as e:
                log.warning("텔레그램 연결 확인 실패 (%d/4): %s", i + 1, e)
                if i == 3:
                    raise
                time.sleep(5 * (i + 1))
        if r.status_code in (401, 404):
            raise RuntimeError(f"봇 토큰이 유효하지 않음 (HTTP {r.status_code}). BotFather 토큰을 다시 복사해 등록하세요. "
                               f"(길이 {len(self.token)}자, 앞부분 {self.token.split(':')[0][:4]}…)")
        log.info("텔레그램 봇 확인: @%s", r.json().get("result", {}).get("username"))

    def _call(self, method: str, data=None, files=None, retries=5):
        """files: {key: (filename, bytes)} — bytes 라서 재시도 때 그대로 다시 보낼 수 있음.
        HTTP 오류뿐 아니라 연결 끊김·타임아웃도 점점 길게 기다리며 재시도."""
        url = API.format(token=self.token, method=method)
        last = ""
        for i in range(retries):
            wait = min(5 * 2 ** i, 60)          # 5, 10, 20, 40, 60초
            try:
                r = requests.post(url, data=data, files=files, timeout=(15, 120))
            except requests.RequestException as e:
                last = f"{type(e).__name__}: {e}"
                log.warning("Telegram %s 연결 오류 (%d/%d): %s → %d초 후 재시도", method, i + 1, retries, last[:150], wait)
                time.sleep(wait)
                continue
            if r.ok:
                return r.json()
            last = f"HTTP {r.status_code} {r.text[:200]}"
            if r.status_code == 429:  # flood control
                wait = r.json().get("parameters", {}).get("retry_after", wait) + 1
            elif r.status_code == 400 and "chat not found" in r.text:
                raise RuntimeError("TELEGRAM_CHAT_ID 가 올바르지 않음: 봇에게 먼저 메시지를 보냈는지, getUpdates 의 chat.id 숫자인지 확인")
            elif 400 <= r.status_code < 500:
                raise RuntimeError(f"Telegram {method} 요청 오류: {last}")
            log.warning("Telegram %s 실패 (%d/%d): %s → %d초 후 재시도", method, i + 1, retries, last, wait)
            time.sleep(wait)
        raise RuntimeError(f"Telegram {method} 전송 실패 ({retries}회 시도): {last}")

    def send_text(self, text: str):
        return self._call("sendMessage", data={
            "chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        })

    def send_album(self, images: list[Path], caption: str | None = None):
        """sendMediaGroup: 한 번에 2~10장. 스와이프로 넘겨보기 좋음."""
        for start in range(0, len(images), 10):
            chunk = images[start:start + 10]
            if len(chunk) == 1:
                self._call("sendPhoto", data={"chat_id": self.chat_id},
                           files={"photo": (chunk[0].name, chunk[0].read_bytes())})
                continue
            media, files = [], {}
            for i, p in enumerate(chunk):
                key = f"f{i}"
                item = {"type": "photo", "media": f"attach://{key}"}
                if i == 0 and start == 0 and caption:
                    item |= {"caption": caption, "parse_mode": "HTML"}
                media.append(item)
                files[key] = (p.name, p.read_bytes())
            self._call("sendMediaGroup", data={"chat_id": self.chat_id, "media": json.dumps(media)}, files=files)

    def send_document(self, path: Path, caption: str = ""):
        return self._call("sendDocument", data={"chat_id": self.chat_id, "caption": caption},
                          files={"document": (path.name, path.read_bytes())})
