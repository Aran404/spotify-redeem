from playwright.sync_api import sync_playwright, TimeoutError
from flask import Flask, request, jsonify, Response
from typing import ClassVar, Literal, Any, Optional, Self
from playwright_stealth import Stealth
from colorama import Fore, Style, init
from dataclasses import dataclass
from datetime import datetime
from threading import Lock, Thread
import random
import time
import json
import uuid
import os
import re

init(autoreset=True)
app = Flask(__name__)


class Cycler:
    def __init__(self, iterable):
        random.shuffle(iterable)
        self.items = iterable
        self.index = 0

    def __iter__(self):
        return self

    def __next__(self):
        if len(self.items) <= 0:
            raise StopIteration("Cannot cycle an empty iterable.")

        item = self.items[self.index]
        self.index = (self.index + 1) % len(self.items)
        return item


class Logger:
    verbose: ClassVar[bool]

    @staticmethod
    def _ts():
        return f"{Style.DIM}{datetime.now().strftime('%H:%M:%S')}{Style.RESET_ALL}"

    @staticmethod
    def _kv(**kv):
        return "".join(
            [
                f" {Style.DIM}{k}={Style.RESET_ALL}{Fore.CYAN}{v}{Style.RESET_ALL}"
                for k, v in kv.items()
            ]
        )

    @staticmethod
    def info(msg, **kv) -> str:
        if not Logger.verbose:
            return msg
        print(
            f"{Logger._ts()} {Fore.BLUE}{Style.BRIGHT}INFO{Style.RESET_ALL}  {msg}{Logger._kv(**kv)}"
        )
        return msg

    @staticmethod
    def success(msg, **kv) -> str:
        print(
            f"{Logger._ts()} {Fore.GREEN}{Style.BRIGHT}OK{Style.RESET_ALL}    {msg}{Logger._kv(**kv)}"
        )
        return msg

    @staticmethod
    def waiting(msg, **kv) -> str:
        if not Logger.verbose:
            return msg
        print(
            f"{Logger._ts()} {Fore.YELLOW}{Style.BRIGHT}WAIT{Style.RESET_ALL}  {msg}{Logger._kv(**kv)}"
        )
        return msg

    @staticmethod
    def error(msg, **kv) -> str:
        print(
            f"{Logger._ts()} {Fore.RED}{Style.BRIGHT}ERR{Style.RESET_ALL}   {msg}{Logger._kv(**kv)}"
        )
        return msg


class ResourceHandler:
    COMBOS_PATH: str = "data/combos.txt"
    PROXIES_PATH: str = "data/proxies.txt"
    CONFIG_PATH: str = "data/config.json"
    CODES_PATH: str = "data/codes.txt"

    def __init__(self) -> None:
        self._lock = Lock()

        with open(self.COMBOS_PATH, "r") as f:
            self.combos = f.read().splitlines()

        with open(self.CODES_PATH, "r") as f:
            self.codes = f.read().splitlines()

        with open(self.PROXIES_PATH, "r") as f:
            self.proxies = Cycler(f.read().splitlines())

        with open(self.CONFIG_PATH, "r") as f:
            self.config = dict(json.load(f))

    def next(self, key: Literal["COMBO", "PROXY", "CODE"]) -> str:
        match key:
            case "COMBO":
                if len(self.combos) == 0:
                    return ""
                return self.combos.pop(0)
            case "PROXY":
                return next(self.proxies)
            case "CODE":
                if len(self.codes) == 0:
                    return ""
                return self.codes.pop(0)

    def delete(self, key: Literal["COMBO", "PROXY", "CODE"], *identifiers: str) -> None:
        paths = {
            "COMBO": self.COMBOS_PATH,
            "PROXY": self.PROXIES_PATH,
            "CODE": self.CODES_PATH,
        }

        path = paths.get(key)
        if not path:
            raise ValueError(f"Invalid key: {key}")

        with self._lock, open(path, "r+", encoding="utf-8") as f:
            lines = f.read().splitlines()
            filtered = [line for line in lines if line not in identifiers]

            f.seek(0)
            f.write("\n".join(filtered))
            f.truncate()


class Browser:
    _minimum_waiting_time: ClassVar[float] = 0.5
    _minimum_timeout: ClassVar[float] = 30000
    _session_file: str = "./sessions.json"
    _slp = lambda self: time.sleep(self._minimum_waiting_time)

    def __init__(
        self, email: str, password: str, proxy: str, code: str, *, headless: bool = True
    ) -> None:
        self._main_controller = Stealth().use_sync(sync_playwright())
        self._k = self._main_controller.__enter__()

        self.headless = headless
        self.email = email
        self.password = password
        self.code = code
        self.proxy = proxy

        self._proxy = {}
        if self.proxy:
            semi_part, deci_part = self.proxy.split("@", 1)
            username, password = semi_part.split(":", 1)
            self._proxy = {
                "server": f"http://{deci_part}",
                "username": username,
                "password": password,
            }

    def __enter__(self) -> Self:
        instance = self._k.firefox.launch(
            headless=self.headless,
        )
        self.ctx = instance.new_context(
            proxy=None if self.proxy == "" else self._proxy,  # type: ignore
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:147.0) Gecko/20100101 Firefox/147.0",
        )
        self.page = self.ctx.new_page()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.ctx.close()
        self._main_controller.__exit__(exc_type, exc, tb)

    def _grab_and_set_cookies(self) -> None:
        sp_dc = None
        attempts = 0
        while not sp_dc and attempts < 10:
            cookies = self.ctx.cookies()
            sp_dc = next((c for c in cookies if c["name"] == "sp_dc"), None)  # type: ignore
            if not sp_dc:
                time.sleep(1)
                attempts += 1

        self.cookies = self.ctx.cookies()

    def _save_session(self) -> bool:
        if not any(c["name"] == "sp_dc" for c in self.cookies):  # type: ignore
            Logger.info("No sp_dc cookie was found, not saving session.")
            return False

        try:
            with open(self._session_file, "r") as f:
                previous = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            previous = {}

        previous[self.email] = self.cookies

        with open(self._session_file, "w") as f:
            json.dump(previous, f, indent=4)

        return True

    def _login(self) -> None:
        self.page.goto("https://www.spotify.com/login", timeout=self._minimum_timeout)

        self.page.wait_for_load_state("domcontentloaded", timeout=self._minimum_timeout)
        self.page.fill('//*[@id="username"]', self.email)
        self.page.wait_for_selector(
            '//*[@id="__next"]/main/section/div/div/form/button/span',
            timeout=self._minimum_timeout,
        )
        self._slp()
        self.page.click('//*[@id="__next"]/main/section/div/div/form/button/span')

        self.page.wait_for_load_state("domcontentloaded", timeout=self._minimum_timeout)
        self.page.wait_for_selector(
            '//*[@id="encore-web-main-content"]/div[2]/div/div/div/form/div[2]/section/button',
            timeout=self._minimum_timeout,
        )
        self._slp()
        self.page.click(
            '//*[@id="encore-web-main-content"]/div[2]/div/div/div/form/div[2]/section/button'
        )

        self.page.wait_for_load_state("domcontentloaded", timeout=self._minimum_timeout)
        self.page.wait_for_selector(
            '//*[@id="password"]', timeout=self._minimum_timeout
        )
        self._slp()
        self._slp()
        self.page.fill('//*[@id="password"]', self.password)
        self._slp()

        self.page.click('//*[@id="__next"]/main/section/div/div/form/button/span')
        self.page.wait_for_url("**/account/overview**", timeout=self._minimum_timeout)

    def _change_country(self) -> None:
        self.page.wait_for_selector(
            '//*[@id="menu-group-account"]/ul/div[2]/a/div[1]',
            timeout=self._minimum_timeout,
        )
        self._slp()
        self.page.click('//*[@id="menu-group-account"]/ul/div[2]/a/div[1]')
        self.page.wait_for_load_state("domcontentloaded", timeout=self._minimum_timeout)

        self.page.wait_for_selector("#country", timeout=self._minimum_timeout)
        options = self.page.locator("#country option")
        if options.count() > 1:
            self.page.select_option("#country", index=1)

        self.page.get_by_role("button", name="Save profile").click()

    def _redeem(self) -> bool:
        self.page.goto("https://spotify.com/redeem", timeout=self._minimum_timeout)
        self.page.wait_for_load_state("domcontentloaded", timeout=self._minimum_timeout)
        self._slp()

        cookie_button = self.page.get_by_role(
            "button", name=re.compile(r"accept|allow|agree|ok", re.IGNORECASE)
        )

        if cookie_button.is_visible():
            cookie_button.click()

        code_field = self.page.locator('//*[@id="code"]')
        code_field.click()
        code_field.type(self.code, delay=random.randint(50, 150))

        time.sleep(random.uniform(1, 3))
        self.page.get_by_role("button", name="Continue").click()

        try:
            # Wait for red banner
            self.page.wait_for_selector(
                "#__next > div.sc-6f155874-0.iqglVA > div.sc-d2ead7b5-0.gCvEuz > div > main > div:nth-child(4) > div",
                timeout=3000,
            )
            Logger.info(
                "Premium code not valid",
                code=self.code,
                email=self.email,
            )
            return False
        except TimeoutError:
            self.page.get_by_role("button", name="Redeem code").click()
            return True

    def _instructions(self) -> str:
        self._login()
        Logger.waiting("Polling for auth cookie")
        self._grab_and_set_cookies()
        self._change_country()

        if not self._save_session():
            return Logger.error("Failed to login to Spotify", email=self.email)

        Logger.success("Login successful and session saved", email=self.email)

        if self._redeem():

            return Logger.success(
                "Premium code redeemed", code=self.code, email=self.email
            )
        else:
            return Logger.error(
                "Premium code not redeemed", code=self.code, email=self.email
            )

    def run(self) -> str:
        try:
            return self._instructions()
        except TimeoutError:
            return Logger.error("Login failed", reason="Timeout", email=self.email)


@dataclass
class RedeemContext:
    request_id: str
    email: str
    password: str
    code: str
    proxy: str
    headless: bool
    started_at: float
    finished_at: Optional[float] = None
    success: Optional[bool] = None
    message: Optional[str] = None


class Singleton:
    def __init__(self) -> None:
        self.rh = ResourceHandler()
        self.config = self.rh.config
        Logger.verbose = bool(self.config["verbose"])

    def _build_context(
        self, email: str, password: str, code: str, proxy: str
    ) -> RedeemContext:
        return RedeemContext(
            request_id=str(uuid.uuid4()),
            email=email,
            password=password,
            code=code,
            proxy=proxy,
            headless=bool(self.config["headless"]),
            started_at=time.time(),
        )

    def _before_execute(self, ctx: RedeemContext) -> None:
        Logger.info(
            "Dispatching redeem task",
            request_id=ctx.request_id,
            email=ctx.email,
        )

    def _after_execute(self, ctx: RedeemContext) -> None:
        ctx.finished_at = time.time()
        duration = round(ctx.finished_at - ctx.started_at, 2)

        if ctx.success:
            Logger.success(
                "Redeem completed",
                request_id=ctx.request_id,
                duration=f"{duration}s",
            )
        else:
            Logger.error(
                "Redeem failed",
                request_id=ctx.request_id,
                duration=f"{duration}s",
            )

    def _execute_browser(self, ctx: RedeemContext) -> None:
        try:
            browser = Browser(
                ctx.email,
                ctx.password,
                ctx.proxy,
                ctx.code,
                headless=ctx.headless,
            )
            ctx.message = browser.run()
            ctx.success = True
            browser.__exit__(None, None, None)
        except Exception as e:
            ctx.success = False
            ctx.message = str(e)

    def _orchestrate(self, ctx: RedeemContext) -> dict[str, Any]:
        self._before_execute(ctx)
        self._execute_browser(ctx)
        self._after_execute(ctx)

        return {
            "request_id": ctx.request_id,
            "success": ctx.success,
            "message": ctx.message,
            "duration": round((ctx.finished_at or time.time()) - ctx.started_at, 2),
        }

    def redeem_task(
        self,
        email: str,
        password: str,
        code: str,
        proxy: str,
    ) -> dict[str, Any]:
        ctx = self._build_context(email, password, code, proxy)
        return self._orchestrate(ctx)

    def _validate_payload(self, data: dict) -> tuple[bool, Optional[str]]:
        required = ["email", "password", "code"]

        for field in required:
            if not data.get(field):
                return False, f"{field} is required"

        return True, None

    def _schedule(self, ctx_data: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}

        def target():
            nonlocal result
            result = self.redeem_task(
                ctx_data["email"],
                ctx_data["password"],
                ctx_data["code"],
                ctx_data.get("proxy", ""),
            )

        t = Thread(target=target)
        t.start()
        t.join()
        return result

    @app.route("/redeem", methods=["POST"])
    def redeem(self) -> Response | tuple[Response, int]:
        data = request.json

        if not data:
            return jsonify({"error": "Missing JSON body"}), 400

        valid, error = self._validate_payload(data)
        if not valid:
            return jsonify({"error": error}), 400

        result = self._schedule(data)
        return jsonify(result)

    def thread(self) -> None:
        code = self.rh.next("CODE")
        if not code:
            return

        proxy = self.rh.next("PROXY")
        if not bool(self.config["use_proxy"]):
            proxy = ""

        combo = self.rh.next("COMBO")

        if not combo:
            return

        if ":" not in combo:
            Logger.error("Combo format is email:password")
            return

        email, password = combo.split(":", 1)
        try:
            with Browser(
                email, password, proxy, code, headless=bool(self.config["headless"])
            ) as b:
                if b.run() == "Premium code redeemed":
                    self.rh.delete("COMBO", combo)
                    self.rh.delete("CODE", code)
        except Exception as e:
            Logger.error(str(e))

    def run(self) -> None:
        if self.config["server_mode_only"]:
            return

        max_threads = int(self.config["max_threads"])
        threads = set()

        while self.rh.combos and self.rh.codes:
            while len(threads) < max_threads and self.rh.combos and self.rh.codes:
                t = Thread(target=self.thread)
                t.start()
                threads.add(t)

            finished = {t for t in threads if not t.is_alive()}
            threads -= finished

        for t in threads:
            t.join()


if __name__ == "__main__":
    os.system("cls" if os.name == "nt" else "clear")
    os.system("title Spotify Redeem")
    s = Singleton()
    Thread(
        target=app.run,
        args=(
            "0.0.0.0",
            6913,
        ),
        daemon=True,
    ).start()
    Logger.info("Running Flask server on 127.0.0.1:6913")
    s.run()
