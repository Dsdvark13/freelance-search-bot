"""Временный HTTPS для локального запуска Mini App через официальный cloudflared."""
import asyncio
import hashlib
import io
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import tarfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

from .config import ConfigError, ROOT


LOGGER = logging.getLogger(__name__)
BINARY = ROOT / ".tools" / "cloudflared"
RELEASE_API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"


def _edge_addresses() -> list:
    # DNS-over-HTTPS нужен, в частности, на Mac с VPN, где Go не может сделать SRV-запрос по UDP.
    def lookup(name, record_type):
        url = "https://cloudflare-dns.com/dns-query?" + urlencode({"name": name, "type": record_type})
        with urlopen(Request(url, headers={"Accept": "application/dns-json"}), timeout=8) as response:
            return json.load(response).get("Answer", [])
    addresses = []
    try:
        services = lookup("_v2-origintunneld._tcp.argotunnel.com", "SRV")
        targets = []
        for item in services:
            parts = item.get("data", "").split()
            if item.get("type") == 33 and len(parts) == 4 and parts[3].rstrip(".").endswith(".argotunnel.com"):
                targets.append((parts[3].rstrip("."), int(parts[2])))
        for target, port in targets[:2]:
            if not 1 <= port <= 65535:
                continue
            for item in lookup(target, "A"):
                if item.get("type") == 1:
                    address = ipaddress.ip_address(item.get("data", ""))
                    if address.version == 4 and address.is_global:
                        addresses.append("{}:{}".format(address, port))
        return list(dict.fromkeys(addresses))[:4]
    except (URLError, OSError, ValueError, TypeError, AttributeError):
        return []


def install_cloudflared() -> Path:
    system = platform.system().lower()
    arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(platform.machine().lower())
    if system not in ("darwin", "linux") or not arch:
        raise ConfigError("Установи официальный cloudflared для своей системы и добавь его в PATH.")
    name = "cloudflared-{}-{}".format(system, arch) + (".tgz" if system == "darwin" else "")
    headers = {"User-Agent": "FreelanceRadar/0.3", "Accept": "application/vnd.github+json"}
    try:
        with urlopen(Request(RELEASE_API, headers=headers), timeout=30) as response:
            release = json.load(response)
        asset = next((item for item in release.get("assets", []) if item.get("name") == name), None)
        if not asset:
            raise ConfigError("В официальном релизе cloudflared нет сборки для этой системы.")
        url = asset.get("browser_download_url", "")
        if not url.startswith("https://github.com/cloudflare/cloudflared/releases/download/"):
            raise ConfigError("Официальный адрес загрузки cloudflared не подтверждён.")
        digest = asset.get("digest", "")
        if not digest.startswith("sha256:") or len(digest) != 71:
            raise ConfigError("GitHub не сообщил SHA256 для этой сборки cloudflared.")
        print("Загружаю официальный cloudflared {}…".format(release.get("tag_name", "")), flush=True)
        with urlopen(Request(url, headers={"User-Agent": "FreelanceRadar/0.3"}), timeout=60) as response:
            data = response.read(96 * 1024 * 1024 + 1)
        if len(data) > 96 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != digest[7:]:
            raise ConfigError("Проверка SHA256 cloudflared не прошла; файл не установлен.")
        if system == "darwin":
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                member = next((item for item in archive.getmembers() if item.isfile() and Path(item.name).name == "cloudflared"), None)
                if member is None:
                    raise ConfigError("В архиве отсутствует cloudflared.")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ConfigError("Не удалось прочитать cloudflared.")
                data = stream.read(96 * 1024 * 1024 + 1)
        BINARY.parent.mkdir(parents=True, exist_ok=True)
        temporary = BINARY.with_suffix(".download")
        temporary.write_bytes(data)
        temporary.chmod(0o700)
        os.replace(temporary, BINARY)
        print("cloudflared установлен в .tools/cloudflared; SHA256 проверен.", flush=True)
        return BINARY
    except ConfigError:
        raise
    except (URLError, OSError, ValueError, tarfile.TarError) as exc:
        raise ConfigError("Не удалось установить cloudflared: {}. Проверь доступ к GitHub.".format(type(exc).__name__)) from None


class Tunnel:
    def __init__(self, process, url: str, stream=None) -> None:
        self.process = process
        self.url = url
        self.stream = stream or process.stderr
        self._drain_task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while True:
            line = await self.stream.readline()
            if not line:
                break
            message = line.decode(errors="replace").strip()
            if " ERR " in message and "error=" in message:
                LOGGER.warning("HTTPS-туннель: %s", message[:600])

    async def watch(self) -> None:
        await self.process.wait()
        raise ConfigError("Временное HTTPS-подключение остановилось. Перезапусти команду --telegram.")

    async def close(self) -> None:
        self._drain_task.cancel()
        if self.process.returncode is None:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except asyncio.TimeoutError:
                self.process.kill()
                await self.process.wait()
        await asyncio.gather(self._drain_task, return_exceptions=True)


async def _start_cloudflare(port: int) -> Tunnel:
    binary = shutil.which("cloudflared") or (str(BINARY) if BINARY.is_file() else None)
    if not binary:
        raise ConfigError("Сначала выполни python3 -m freelance_bot --install-tunnel, затем --telegram.")
    addresses = await asyncio.to_thread(_edge_addresses)
    edge_flags = [part for address in addresses for part in ("--edge", address)]
    if addresses:
        LOGGER.info("Адреса Cloudflare подтверждены через DNS-over-HTTPS.")
    process = await asyncio.create_subprocess_exec(
        binary, "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:{}".format(port),
        "--protocol", "http2", *edge_flags, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    deadline = asyncio.get_running_loop().time() + 60
    try:
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise ConfigError("Не удалось получить временный HTTPS-адрес за минуту.")
            line = await asyncio.wait_for(process.stderr.readline(), remaining)
            if not line:
                raise ConfigError("cloudflared не смог создать HTTPS-подключение. Проверь сеть.")
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line.decode(errors="replace"))
            if match:
                return Tunnel(process, match.group(0))
    except BaseException:
        if process.returncode is None:
            process.terminate()
            await process.wait()
        raise


async def _start_localhost(port: int) -> Tunnel:
    ssh = shutil.which("ssh")
    if not ssh:
        raise ConfigError("В системе не найден SSH-клиент для временного HTTPS.")
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    process = await asyncio.create_subprocess_exec(
        ssh, "-4", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=12",
        "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=" + str(BINARY.parent / "localhost_known_hosts"),
        "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=none", "-o", "ForwardAgent=no",
        "-o", "ServerAliveInterval=30", "-o", "ExitOnForwardFailure=yes",
        "-R", "80:127.0.0.1:{}".format(port), "nokey@localhost.run", "--", "--output", "json",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        deadline = asyncio.get_running_loop().time() + 40
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise ConfigError("Сервис временного HTTPS не ответил вовремя.")
            line = await asyncio.wait_for(process.stdout.readline(), remaining)
            if not line:
                raise ConfigError("Не удалось подключиться к сервису временного HTTPS.")
            url = _localhost_event_url(line.decode(errors="replace"))
            if url:
                return Tunnel(process, url, stream=process.stdout)
    except BaseException:
        if process.returncode is None:
            process.terminate()
            await process.wait()
        raise


def _localhost_event_url(line: str):
    try:
        event = json.loads(line)
        if not isinstance(event, dict) or not str(event.get("type", "")).startswith("run.localhost.tunnel."):
            return None
        host = event.get("subject", "").lower().strip()
        allowed = host.endswith((".lhr.life", ".lhr.rocks", ".localhost.run"))
        if (not allowed or host in ("app.lhr.life", "admin.localhost.run", "www.localhost.run")
                or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split("."))):
            return None
        return "https://" + host
    except (ValueError, AttributeError):
        return None


async def start_tunnel(port: int, provider: str = "localhost") -> Tunnel:
    # SSH использует системное разрешение имён на Mac и не требует установки или передачи ключа.
    providers = [("localhost.run", _start_localhost)] if provider == "localhost" else [("Cloudflare", _start_cloudflare)]
    for name, starter in providers:
        tunnel = None
        try:
            LOGGER.info("Проверяю временный HTTPS через %s…", name)
            tunnel = await starter(port)
            LOGGER.info("Получен временный HTTPS: %s", tunnel.url)
            await wait_for_https(tunnel.url)
            return tunnel
        except (ConfigError, asyncio.TimeoutError) as exc:
            if tunnel:
                await tunnel.close()
            LOGGER.warning("%s: %s", name, str(exc) or "истекло время подключения")
        except BaseException:
            if tunnel:
                await tunnel.close()
            raise
    raise ConfigError("Временное HTTPS-подключение недоступно в этой сети. Нужен доступ к localhost.run или постоянный WEBAPP_URL.")


def _health(url: str) -> tuple:
    try:
        with urlopen(Request(url + "/health", headers={"User-Agent": "FreelanceRadar/0.3"}), timeout=8) as response:
            result = json.load(response)
            ready = result.get("ok") is True and result.get("service") == "freelance-radar-miniapp"
            return ready, "неподтверждённый ответ приложения" if not ready else ""
    except HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read(1000)).get("error", "")
        except (ValueError, AttributeError):
            pass
        return False, "HTTP {} {}".format(exc.code, str(detail)[:120]).strip()
    except URLError as exc:
        return False, type(exc.reason).__name__
    except (OSError, ValueError, AttributeError) as exc:
        return False, type(exc).__name__


async def wait_for_https(url: str) -> None:
    deadline = time.monotonic() + 60
    last_error = None
    while time.monotonic() < deadline:
        ready, error = await asyncio.to_thread(_health, url)
        if ready:
            return
        if error != last_error:
            LOGGER.info("Проверка HTTPS: %s", error)
            last_error = error
        await asyncio.sleep(1)
    raise ConfigError("Mini App ещё не доступен через HTTPS. Кнопка Telegram не изменена; проверь сеть и перезапусти --telegram.")
